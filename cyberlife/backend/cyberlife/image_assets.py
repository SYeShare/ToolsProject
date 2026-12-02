"""Small bounded PNG codec for local avatar assets. No general image decoder.
Only non-interlaced 8-bit RGB/RGBA PNG is accepted. Re-encoding strips metadata.
"""
import struct
import zlib
import hashlib
from .assets import AssetError

SIGNATURE=b"\x89PNG\r\n\x1a\n"
MAX_UPLOAD=5*1024*1024
MAX_SIDE=1024
MAX_TOTAL=32*1024*1024

def chunk(kind,data):
    return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)

def encode_png(width,height,pixels):
    stride=width*4
    if len(pixels)!=stride*height:raise AssetError("Invalid pixel count")
    raw=b"".join(b"\0"+pixels[y*stride:(y+1)*stride] for y in range(height))
    return SIGNATURE+chunk(b"IHDR",struct.pack(">IIBBBBB",width,height,8,6,0,0,0))+chunk(b"IDAT",zlib.compress(raw,6))+chunk(b"IEND",b"")

def paeth(a,b,c):
    p=a+b-c;pa,pb,pc=abs(p-a),abs(p-b),abs(p-c)
    return a if pa<=pb and pa<=pc else b if pb<=pc else c

def decode_png(data):
    if not isinstance(data,bytes) or len(data)>MAX_UPLOAD or not data.startswith(SIGNATURE):
        raise AssetError("Only bounded PNG is supported")
    pos=8;header=None;parts=[];ended=False;idat_closed=False;count=0
    while pos<len(data):
        count+=1
        if count>2048 or pos+12>len(data):raise AssetError("Invalid PNG chunk")
        size=struct.unpack_from(">I",data,pos)[0];kind=data[pos+4:pos+8]
        end=pos+12+size
        if end>len(data) or not all(65<=c<=90 or 97<=c<=122 for c in kind):raise AssetError("Invalid PNG chunk")
        payload=data[pos+8:pos+8+size]
        if zlib.crc32(kind+payload)&0xffffffff!=struct.unpack_from(">I",data,pos+8+size)[0]:raise AssetError("Invalid PNG CRC")
        pos=end
        if header is None and kind!=b"IHDR":raise AssetError("Missing PNG header")
        if kind==b"IHDR":
            if header is not None or size!=13:raise AssetError("Invalid PNG header")
            w,h,depth,color,comp,filt,interlace=struct.unpack(">IIBBBBB",payload)
            if not 1<=w<=MAX_SIDE or not 1<=h<=MAX_SIDE or (depth,color,comp,filt,interlace) not in ((8,2,0,0,0),(8,6,0,0,0)):
                raise AssetError("Unsupported PNG dimensions or color mode")
            header=(w,h,3 if color==2 else 4)
        elif kind==b"IDAT":
            if idat_closed:raise AssetError("Nonconsecutive image data")
            parts.append(payload)
        elif kind==b"IEND":
            if size or not parts or pos!=len(data):raise AssetError("Invalid PNG end")
            ended=True;break
        else:
            if parts:idat_closed=True
            # Reject animation and transparency semantics we do not implement.
            if kind in (b"acTL",b"fcTL",b"fdAT",b"tRNS") or 65<=kind[0]<=90:
                raise AssetError("Unsupported PNG chunk")
    if not ended or not header:raise AssetError("Incomplete PNG")
    w,h,bpp=header;stride=w*bpp;expected=(stride+1)*h
    try:
        dec=zlib.decompressobj()
        raw=dec.decompress(b"".join(parts),expected+1)
        if len(raw)!=expected or not dec.eof or dec.unused_data or dec.unconsumed_tail:
            raise AssetError("Invalid compressed PNG data")
    except zlib.error as exc:raise AssetError("Invalid compressed PNG data") from exc
    prev=bytearray(stride);out=bytearray(w*h*4)
    for y in range(h):
        offset=y*(stride+1);f=raw[offset];row=bytearray(raw[offset+1:offset+1+stride])
        if f>4:raise AssetError("Invalid PNG filter")
        if f:
            for i in range(stride):
                a=row[i-bpp] if i>=bpp else 0;b=prev[i];c=prev[i-bpp] if i>=bpp else 0
                pred=a if f==1 else b if f==2 else (a+b)//2 if f==3 else paeth(a,b,c)
                row[i]=(row[i]+pred)&255
        start=y*w*4
        if bpp==4:out[start:start+w*4]=row
        else:
            out[start:start+w*4:4]=row[0::3]
            out[start+1:start+w*4:4]=row[1::3]
            out[start+2:start+w*4:4]=row[2::3]
            out[start+3:start+w*4:4]=b"\xff"*w
        prev=row
    return w,h,bytes(out)

def avatar_png(data,x=None,y=None,size=None):
    w,h,pixels=decode_png(data)
    if size is None:
        size=min(w,h);x=(w-size)//2;y=(h-size)//2
    if not all(type(v) is int for v in (x,y,size)) or size<1 or x<0 or y<0 or x+size>w or y+size>h:
        raise AssetError("Invalid square crop")
    # Preserve normalized original and a bounded, explicit square crop.
    original=encode_png(w,h,pixels)
    side=min(size,256)
    thumb=bytearray(side*side*4)
    for j in range(side):
        for i in range(side):
            src=((y+j*size//side)*w+x+i*size//side)*4
            dst=(j*side+i)*4;thumb[dst:dst+4]=pixels[src:src+4]
    thumbnail=encode_png(side,side,bytes(thumb))
    return {"width":w,"height":h,"thumb_side":side,"data":original,"thumbnail":thumbnail,"bytes":len(original)+len(thumbnail),"sha256":hashlib.sha256(original).hexdigest(),"thumbnail_sha256":hashlib.sha256(thumbnail).hexdigest()}
