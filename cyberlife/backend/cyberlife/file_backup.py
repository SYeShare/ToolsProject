"""Portable, bounded backup of a database snapshot and its referenced immutable files."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import sqlite3
import zipfile
from .file_assets import records,check_files,asset_path,verify,MAX_FILE,MAX_TOTAL,MAX_OBJECTS,CHUNK,require_space
from .storage import uid

MAX_DB=512*1024*1024
MANIFEST="manifest.json"
DB="cyberlife.sqlite3"

def digest_file(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(CHUNK),b""):h.update(b)
    return h.hexdigest()

def create_bundle(db,root,target,copy_db):
    if target.exists():raise FileExistsError(target)
    rows=records(db)
    db_size=db.execute("PRAGMA page_count").fetchone()[0]*db.execute("PRAGMA page_size").fetchone()[0]
    if db_size>MAX_DB:raise RuntimeError("Database exceeds bundle limit")
    # Snapshot, uncompressed ZIP, and verification extraction coexist.
    require_space(target.parent,3*db_size+2*sum(n for _,n,_ in rows)+2*1024*1024)
    with TemporaryDirectory(prefix="bundle-",dir=target.parent) as d:
        stage=Path(d);snapshot=copy_db(db,stage/DB)
        if snapshot.stat().st_size>MAX_DB:raise RuntimeError("Database exceeds bundle limit")
        with closing(sqlite3.connect(snapshot)) as con:
            check_files(con,root);rows=records(con)
        manifest={"format":1,"database_sha256":digest_file(snapshot),"files":[{"id":i,"bytes":n,"sha256":h} for i,n,h in rows]}
        temp=stage/"backup.zip"
        with zipfile.ZipFile(temp,"x",compression=zipfile.ZIP_STORED) as z:
            z.writestr(MANIFEST,json.dumps(manifest,sort_keys=True,separators=(",",":")))
            z.write(snapshot,DB)
            for i,n,h in rows:z.write(asset_path(root,i),"files/"+i+".bin")
        # Verify the actual archive before publishing.
        extract_bundle(temp,stage/"verified",lambda db:None)
        with temp.open("r+b") as f:os.fsync(f.fileno())
        os.rename(temp,target)
    return target

def extract_entry(z,info,path,limit):
    if info.compress_type!=zipfile.ZIP_STORED or not 0<info.file_size<=limit or info.flag_bits&1 or info.is_dir():
        raise RuntimeError("Invalid backup entry")
    with z.open(info) as src,path.open("xb") as dst:
        total=0
        while True:
            b=src.read(CHUNK)
            if not b:break
            total+=len(b)
            if total>limit:raise RuntimeError("Backup entry exceeds limit")
            dst.write(b)
        dst.flush();os.fsync(dst.fileno())
    if total!=info.file_size:raise RuntimeError("Backup entry size mismatch")

def extract_bundle(source,stage,check_db):
    size=source.stat().st_size
    if size>MAX_DB+MAX_TOTAL+2*1024*1024:raise RuntimeError("Backup exceeds bundle limit")
    require_space(stage.parent,size)
    stage.mkdir()
    try:
        with zipfile.ZipFile(source) as z:
            infos=z.infolist();names=[i.filename for i in infos]
            if len(names)!=len(set(names)) or len(names)>MAX_OBJECTS+2 or MANIFEST not in names or DB not in names:
                raise RuntimeError("Invalid backup entries")
            info=z.getinfo(MANIFEST)
            if info.compress_type!=zipfile.ZIP_STORED or not 0<info.file_size<=512*1024 or info.flag_bits&1:raise RuntimeError("Invalid backup manifest")
            m=json.loads(z.read(info))
            if not isinstance(m,dict) or m.get("format")!=1:raise RuntimeError("Invalid backup manifest")
            dbpath=stage/DB;extract_entry(z,z.getinfo(DB),dbpath,MAX_DB)
            if digest_file(dbpath)!=m.get("database_sha256"):raise RuntimeError("Backup database hash mismatch")
            with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                check_db(db);rows=records(db)
            if m.get("files")!=[{"id":i,"bytes":n,"sha256":h} for i,n,h in rows]:raise RuntimeError("Backup manifest mismatch")
            if set(names)!={MANIFEST,DB,*("files/"+i+".bin" for i,n,h in rows)}:raise RuntimeError("Unexpected backup entry")
            dest=stage/"file-assets";dest.mkdir()
            for i,n,h in rows:
                p=dest/(i+".bin")
                extract_entry(z,z.getinfo("files/"+i+".bin"),p,min(n,MAX_FILE))
                verify(p,n,h)
            return dbpath,rows
    except (zipfile.BadZipFile,KeyError,ValueError,TypeError,sqlite3.Error) as exc:raise RuntimeError("Invalid file asset backup") from exc
