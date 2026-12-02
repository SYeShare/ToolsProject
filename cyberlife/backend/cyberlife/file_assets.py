"""Bounded immutable local file objects. Never parse or execute uploaded content."""
import hashlib
import os
import re
import stat
from pathlib import Path
from uuid import UUID
from .storage import OWNER,now,uid

MAX_FILE=32*1024*1024
MAX_TOTAL=256*1024*1024
MAX_OBJECTS=1024
CHUNK=1024*1024

def safe_name(name):
    return isinstance(name,str) and 1<=len(name)<=160 and name not in (".","..") and not any(ord(c)<32 or ord(c)==127 or c in '/\\:<>"|?*' for c in name) and not name.endswith((" ","."))

def plain(path, directory=False):
    s=path.lstat()
    if stat.S_ISLNK(s.st_mode) or getattr(s,"st_file_attributes",0)&1024 or not (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode)):
        raise RuntimeError("Unsafe file asset path")
    return s

def objects(root,create=False):
    p=Path(root)/"file-assets"
    if create:p.mkdir(exist_ok=True)
    if p.exists() or p.is_symlink():plain(p,True)
    return p

def asset_path(root,aid):
    if str(UUID(aid))!=aid:raise RuntimeError("Invalid file asset id")
    return objects(root)/(aid+".bin")

def inventory(root):
    p=objects(root)
    if not p.exists():return 0,0
    size=count=0
    for f in p.iterdir():
        # Incomplete temporary files remain for explicit maintenance.
        if not re.fullmatch(r"[0-9a-f-]{36}\.(bin|tmp)",f.name):raise RuntimeError("Unknown file asset entry")
        count+=1;size+=plain(f).st_size
    return count,size

def verify(path,size,digest):
    if not isinstance(size,int) or not 1<=size<=MAX_FILE or not isinstance(digest,str) or not re.fullmatch("[0-9a-f]{64}",digest):
        raise RuntimeError("Invalid file asset metadata")
    if plain(path).st_size!=size:raise RuntimeError("File asset size mismatch")
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(CHUNK),b""):h.update(b)
    if h.hexdigest()!=digest:raise RuntimeError("File asset hash mismatch")

def records(db):
    rows=db.execute("SELECT id,owner_id,name,bytes,sha256,created_at FROM file_assets ORDER BY id").fetchall()
    if len(rows)>MAX_OBJECTS or sum(r[3] for r in rows)>MAX_TOTAL:raise RuntimeError("File assets exceed limit")
    result=[]
    for aid,owner,name,size,digest,created in rows:
        if str(UUID(aid))!=aid or owner!=OWNER or not safe_name(name) or not 1<=size<=MAX_FILE or not re.fullmatch("[0-9a-f]{64}",digest):raise RuntimeError("Invalid file asset metadata")
        result.append((aid,size,digest))
    return result

def check_files(db,root):
    count,size=inventory(root)
    if count>MAX_OBJECTS or size>MAX_TOTAL:raise RuntimeError("File asset storage exceeds limit")
    for aid,n,d in records(db):verify(asset_path(root,aid),n,d)

def publish(root,aid,temp,size,digest):
    verify(temp,size,digest)
    objects(root,True)
    final=asset_path(root,aid)
    if final.exists() or final.is_symlink():
        verify(final,size,digest)
    else:
        count,total=inventory(root)
        # Temp may be in the object directory and already counted.
        if temp.parent!=final.parent and (count>=MAX_OBJECTS or total+size>MAX_TOTAL):
            raise RuntimeError("File asset storage exceeds limit")
        os.rename(temp,final)
    return final

class Files:
    def __init__(self,svc):
        self.svc=svc;self.db=svc.db;self.root=svc.settings.data_dir

    def listing(self):
        count,size=inventory(self.root)
        rows=self.db.all("SELECT id,name,bytes,sha256,created_at FROM file_assets WHERE owner_id=? ORDER BY created_at DESC,id DESC",(OWNER,))
        return {"items":rows,"physical_bytes":size,"physical_count":count,"limit_bytes":MAX_TOTAL,"max_file_bytes":MAX_FILE,"unindexed_bytes":size-sum(r["bytes"] for r in rows)}

    def add(self,name,data):
        from .service import Problem
        from .media import Media
        Media(self.svc).check()
        if not safe_name(name) or not 1<=len(data)<=MAX_FILE:raise Problem("INVALID_ARGUMENT","文件名称或大小不符合限制",400)
        count,total=inventory(self.root)
        if count>=MAX_OBJECTS or total+len(data)>MAX_TOTAL:raise Problem("STORAGE_LIMIT","文件资产容量不足",409)
        aid=uid();digest=hashlib.sha256(data).hexdigest()
        temp=objects(self.root,True)/(aid+".tmp")
        try:
            with temp.open("xb") as f:
                f.write(data);f.flush();os.fsync(f.fileno())
            publish(self.root,aid,temp,len(data),digest)
            with self.db.tx():
                self.db.execute("INSERT INTO file_assets VALUES(?,?,?,?,?,?)",(aid,OWNER,name,len(data),digest,now()))
        finally:
            temp.unlink(missing_ok=True)
        return self.row(aid)

    def row(self,aid):
        from .service import require
        return require(self.db.one("SELECT id,name,bytes,sha256,created_at FROM file_assets WHERE owner_id=? AND id=?",(OWNER,aid)))

    def content(self,aid):
        from .service import Problem
        row=self.row(aid)
        try:
            path=asset_path(self.root,aid);verify(path,row["bytes"],row["sha256"])
            data=path.read_bytes()
            if len(data)!=row["bytes"] or hashlib.sha256(data).hexdigest()!=row["sha256"]:raise RuntimeError("File changed")
            return row,data
        except (OSError,RuntimeError,ValueError):raise Problem("ASSET_INVALID","文件缺失或校验失败",409) from None
