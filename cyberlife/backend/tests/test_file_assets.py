import hashlib
import sqlite3
import zipfile
from contextlib import closing
import pytest
from cyberlife.maintenance import backup_database,restore_database
from cyberlife.file_assets import asset_path
from test_local import client
from test_media import auth

P="/api/v1/media/files"
DATA=b"sample,fixture\n1,2\n"
def add(c,name="测试数据.csv",data=DATA):
    return c.post(P,params={"name":name},content=data,headers={"Content-Type":"application/octet-stream"})

def test_local_file_import_download_and_migration(tmp_path):
    with client(tmp_path) as c:
        assert c.get(P).status_code==401
        auth(c)
        for name in ("../evil","a/b","a\\b","C:bad","bad."):
            assert add(c,name).status_code==400
        assert add(c,data=b"").status_code==400
        r=add(c);assert r.status_code==200,r.text
        a=r.json();assert a["name"]=="测试数据.csv" and a["sha256"]==hashlib.sha256(DATA).hexdigest()
        assert asset_path(tmp_path,a["id"]).read_bytes()==DATA
        r=c.get(P+"/"+a["id"]);assert r.content==DATA and r.headers["content-type"]=="application/octet-stream"
        assert r.headers["content-disposition"].startswith("attachment;")
        p=c.get(P).json();assert p["physical_bytes"]==len(DATA) and p["unindexed_bytes"]==0
    old,=list((tmp_path/"backups").glob("schema-v29-*.sqlite3"))
    with closing(sqlite3.connect(old)) as db:assert db.execute("PRAGMA user_version").fetchone()[0]==29
    backup=backup_database(tmp_path);assert backup.suffix==".zip"
    new=tmp_path/"new"
    restore_database(new,backup)
    with client(new) as c:
        auth(c);assert c.get(P+"/"+a["id"]).content==DATA
        assert c.get(P).json()["items"]==[a]
        assert add(c).status_code==403

def test_bundle_rejects_corruption_extra_entries_and_bare_database(tmp_path):
    with client(tmp_path) as c:
        auth(c);a=add(c).json()
    source=backup_database(tmp_path);dest=tmp_path/"dest"
    for mode in ("extra","corrupt","missing"):
        target=tmp_path/(mode+".zip")
        with zipfile.ZipFile(source) as src,zipfile.ZipFile(target,"w") as out:
            for name in src.namelist():
                if name.startswith("files/") and mode=="missing":continue
                out.writestr(name,b"x"*len(DATA) if mode=="corrupt" and name.startswith("files/") else src.read(name))
            if mode=="extra":out.writestr("../escape",b"bad")
        with pytest.raises(RuntimeError):restore_database(dest,target)
        assert not (dest/"data"/"cyberlife.sqlite3").exists()
        assert not (dest/"escape").exists()
    bare=tmp_path/"bare.sqlite3"
    with zipfile.ZipFile(source) as z:bare.write_bytes(z.read("cyberlife.sqlite3"))
    with pytest.raises(RuntimeError,match="portable ZIP"):restore_database(dest,bare)
    restore_database(dest,source)
    with client(dest) as c:
        auth(c);assert c.get(P+"/"+a["id"]).content==DATA
    assert restore_database(dest,source).suffix==".zip"

def test_physical_limit_and_corruption(tmp_path,monkeypatch):
    from cyberlife import file_assets
    with client(tmp_path) as c:
        auth(c)
        monkeypatch.setattr(file_assets,"MAX_TOTAL",len(DATA))
        r=add(c);assert r.status_code==200,r.text
        a=r.json()
        assert add(c).status_code==409
        path=asset_path(tmp_path,a["id"]);path.write_bytes(b"x"*len(DATA))
        assert c.get(P+"/"+a["id"]).status_code==409
    with pytest.raises(RuntimeError,match="hash mismatch"):backup_database(tmp_path)


def test_restore_preserves_old_files_and_refuses_collision(tmp_path):
    source=tmp_path/"source";dest=tmp_path/"dest"
    with client(source) as c:
        auth(c);new=add(c,"incoming.txt",b"incoming").json()
    incoming=backup_database(source)
    with client(dest) as c:
        auth(c);old=add(c,"existing.txt",b"old data").json()
    # Conflicting unindexed object must not overwrite existing bytes or DB.
    conflict=asset_path(dest,new["id"])
    conflict.write_bytes(b"conflict")
    with pytest.raises(RuntimeError):restore_database(dest,incoming)
    assert conflict.read_bytes()==b"conflict"
    with client(dest) as c:
        auth(c);assert c.get(P+"/"+old["id"]).content==b"old data"
    conflict.unlink()
    prior=restore_database(dest,incoming)
    assert prior.suffix==".zip"
    assert asset_path(dest,old["id"]).read_bytes()==b"old data"
    with client(dest) as c:
        auth(c)
        assert c.get(P+"/"+new["id"]).content==b"incoming"
        assert c.get(P+"/"+old["id"]).status_code==404
        assert c.get(P).json()["unindexed_bytes"]==len(b"old data")
    restore_database(dest,prior)
    with client(dest) as c:
        auth(c);assert c.get(P+"/"+old["id"]).content==b"old data"
