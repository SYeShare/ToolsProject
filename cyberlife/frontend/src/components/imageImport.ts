// Browser-only conversion: check container type/dimensions before invoking a decoder.
// All persisted images still pass the server's strict PNG validator.
export const IMAGE_ACCEPT='image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp'
const MAX=5*1048576
const bounded=(w:number,h:number)=>Number.isInteger(w)&&Number.isInteger(h)&&w>0&&h>0&&w<=1024&&h<=1024
const four=(a:Uint8Array,i:number)=>String.fromCharCode(...a.subarray(i,i+4))
function dimensions(a:Uint8Array,mime:string):[number,number]{
 const v=new DataView(a.buffer,a.byteOffset,a.byteLength)
 if(mime==='image/jpeg'){
  if(a.length<4||a[0]!==255||a[1]!==216||a[a.length-2]!==255||a[a.length-1]!==217)throw Error('JPEG 格式无效')
  let i=2
  while(i+4<=a.length){
   if(a[i++]!==255)break
   while(i<a.length&&a[i]===255)i++
   const marker=a[i++]
   if(marker===0xda||marker===0xd9||i+2>a.length)break
   const size=v.getUint16(i);if(size<2||i+size>a.length)break
   if([0xc0,0xc1,0xc2].includes(marker)){
    if(size<8||a[i+2]!==8)break
    return [v.getUint16(i+5),v.getUint16(i+3)]
   }
   i+=size
  }
  throw Error('仅支持8位常规/渐进JPEG')
 }
 if(mime==='image/webp'){
  if(a.length<20||four(a,0)!=='RIFF'||four(a,8)!=='WEBP'||v.getUint32(4,true)+8!==a.length)throw Error('WebP 格式无效')
  let i=12,canvas:[number,number]|null=null,frame:[number,number]|null=null
  while(i+8<=a.length){
   const kind=four(a,i),size=v.getUint32(i+4,true),p=i+8,end=p+size
   if(end+(size%2)>a.length)throw Error('WebP 数据块无效')
   if(kind==='ANIM'||kind==='ANMF')throw Error('不支持动画WebP')
   if(kind==='VP8X'){
    if(canvas||size!==10||(a[p]&2))throw Error('不支持动画或损坏WebP')
    canvas=[1+a[p+4]+256*a[p+5]+65536*a[p+6],1+a[p+7]+256*a[p+8]+65536*a[p+9]]
    if(!bounded(...canvas))throw Error('图片最长边不能超过1024像素')
   }else if(kind==='VP8 '){
    if(frame||size<10||a[p]&1||a[p+3]!==157||a[p+4]!==1||a[p+5]!==42)throw Error('WebP 帧无效')
    frame=[v.getUint16(p+6,true)&16383,v.getUint16(p+8,true)&16383]
   }else if(kind==='VP8L'){
    if(frame||size<5||a[p]!==47)throw Error('WebP 帧无效')
    const bits=v.getUint32(p+1,true)
    frame=[1+(bits&16383),1+((bits>>>14)&16383)]
   }
   i=end+(size%2)
  }
  if(i!==a.length||!frame||!bounded(...frame)||(canvas&&(canvas[0]!==frame[0]||canvas[1]!==frame[1])))throw Error('WebP 尺寸或帧无效')
  return frame
 }
 throw Error('仅支持PNG、JPEG、静态WebP')
}
export async function normalizeImage(file:File,signal?:AbortSignal):Promise<File>{
 if(file.size<=0||file.size>MAX)throw Error('图片最大5MiB')
 if(signal?.aborted)throw new DOMException('Aborted','AbortError')
 if(file.type==='image/png')return file
 const a=new Uint8Array(await file.arrayBuffer())
 const [w,h]=dimensions(a,file.type)
 if(!bounded(w,h))throw Error('图片最长边不能超过1024像素')
 if(signal?.aborted)throw new DOMException('Aborted','AbortError')
 const image=await createImageBitmap(file)
 try{
  if(!bounded(image.width,image.height)||!((image.width===w&&image.height===h)||(image.width===h&&image.height===w)))throw Error('图片实际尺寸不匹配')
  if(signal?.aborted)throw new DOMException('Aborted','AbortError')
  const canvas=document.createElement('canvas');canvas.width=image.width;canvas.height=image.height
  const ctx=canvas.getContext('2d');if(!ctx)throw Error('本地图片转换不可用')
  ctx.drawImage(image,0,0)
  const blob=await new Promise<Blob|null>(resolve=>canvas.toBlob(resolve,'image/png'))
  if(!blob||blob.type!=='image/png'||blob.size>MAX)throw Error('转换后的PNG超过5MiB或转换失败')
  if(signal?.aborted)throw new DOMException('Aborted','AbortError')
  return new File([blob],file.name.replace(/\.[^.]+$/,'')+'.png',{type:'image/png'})
 }finally{image.close()}
}
