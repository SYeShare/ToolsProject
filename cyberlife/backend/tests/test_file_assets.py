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


@pytest.mark.parametrize("missing",[True,False])
def test_damaged_asset_can_recover_to_clean_root(tmp_path,missing):
    source=tmp_path/"source"
    with client(source) as c:
        auth(c)
        aid=add(c).json()["id"]
    bundle=backup_database(source)
    original=asset_path(source,aid)
    if missing:
        original.rename(source/"detached.bin")
    else:
        original.write_bytes(b"x"*len(DATA))
    before=(source/"data"/"cyberlife.sqlite3").read_bytes()
    error=FileNotFoundError if missing else RuntimeError
    with pytest.raises(error):
        restore_database(source,bundle)
    assert (source/"data"/"cyberlife.sqlite3").read_bytes()==before
    clean=tmp_path/"clean"
    assert restore_database(clean,bundle) is None
    with client(clean) as c:
        auth(c)
        assert c.get(P+"/"+aid).content==DATA
        assert c.get("/api/v1/runtime").json()["paused"]
    assert not original.exists() if missing else original.read_bytes()==b"x"*len(DATA)


def test_bundle_limit_preserves_existing_recovery_point(tmp_path,monkeypatch):
    from cyberlife import file_backup
    with client(tmp_path) as c:
        auth(c)
        aid=add(c).json()["id"]
    assert file_backup.MAX_DB==512*1024*1024
    db_size=(tmp_path/"data"/"cyberlife.sqlite3").stat().st_size
    # 用夹具库的实际大小模拟临界点，不创建数百兆的测试数据。
    monkeypatch.setattr(file_backup,"MAX_DB",db_size)
    good=backup_database(tmp_path)
    monkeypatch.setattr(file_backup,"MAX_DB",db_size-1)
    with pytest.raises(RuntimeError,match="Database exceeds bundle limit"):
        backup_database(tmp_path)
    assert good.is_file() and asset_path(tmp_path,aid).read_bytes()==DATA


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


def test_file_delete_and_restore_from_existing_backup(tmp_path):
    with client(tmp_path) as c:
        auth(c);a=add(c).json()
    backup=backup_database(tmp_path)
    with client(tmp_path) as c:
        auth(c)
        endpoint=P+"/"+a["id"]
        assert c.request("DELETE",endpoint,json={"confirm":False,"expected_sha256":a["sha256"]}).status_code==400
        assert c.request("DELETE",endpoint,json={"confirm":True,"expected_sha256":"0"*64}).status_code==409
        r=c.request("DELETE",endpoint,json={"confirm":True,"expected_sha256":a["sha256"]})
        assert r.status_code==200,r.text
        assert r.json()["file_removed"] and r.json()["released_bytes"]==len(DATA)
        assert c.get(endpoint).status_code==404
        assert not asset_path(tmp_path,a["id"]).exists()
        assert c.get(P).json()["physical_bytes"]==0
    assert backup.is_file()
    restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c);assert c.get(P+"/"+a["id"]).content==DATA

def test_orphan_cleanup_signed_plan_and_age(tmp_path):
    import os,time
    from uuid import uuid4
    with client(tmp_path) as c:
        auth(c);a=add(c).json()
        root=tmp_path/"file-assets"
        old=root/(str(uuid4())+".bin");old.write_bytes(b"orphan")
        partial=root/(str(uuid4())+".tmp");partial.write_bytes(b"partial")
        fresh=root/(str(uuid4())+".bin");fresh.write_bytes(b"fresh")
        for path in (old,partial,asset_path(tmp_path,a["id"])):
            os.utime(path,(time.time()-90000,)*2)
        def plan():
            res=c.post(P+"/orphans/preview",json={})
            assert res.status_code==200,res.text
            return res.json()
        p=plan()
        assert {i["name"] for i in p["items"]}=={old.name,partial.name}
        old.write_bytes(b"modified")
        os.utime(old,(time.time()-90000,)*2)
        assert c.post(P+"/orphans/cleanup",json={"approval_token":p["approval_token"],"confirm":True}).status_code==409
        assert old.exists() and partial.exists()
        p=plan()
        assert c.post(P+"/orphans/cleanup",json={"approval_token":p["approval_token"],"confirm":False}).status_code==400
        res=c.post(P+"/orphans/cleanup",json={"approval_token":p["approval_token"],"confirm":True})
        assert res.status_code==200,res.text
        assert res.json()=={"count":2,"bytes":15,"failed":[]}
        assert not old.exists() and not partial.exists() and fresh.exists()
        assert c.get(P+"/"+a["id"]).content==DATA
        assert c.get(P).json()["unindexed_bytes"]==5

def test_file_unlink_failure_reports_remaining_orphan(tmp_path,monkeypatch):
    from pathlib import Path
    with client(tmp_path) as c:
        auth(c);a=add(c).json()
        target=asset_path(tmp_path,a["id"])
        original=Path.unlink
        def fail(self,*args,**kwargs):
            if self==target:raise PermissionError("fixture")
            return original(self,*args,**kwargs)
        with monkeypatch.context() as m:
            m.setattr(Path,"unlink",fail)
            res=c.request("DELETE",P+"/"+a["id"],json={"confirm":True,"expected_sha256":a["sha256"]})
        assert res.status_code==200,res.text
        assert res.json()["file_removed"] is False and res.json()["released_bytes"]==0
        assert target.read_bytes()==DATA
        assert c.get(P+"/"+a["id"]).status_code==404
        assert c.get(P).json()["unindexed_bytes"]==len(DATA)

def test_file_space_checks_preserve_database_and_objects(tmp_path,monkeypatch):
    from cyberlife import file_assets
    from collections import namedtuple
    Usage=namedtuple("Usage","total used free")
    with client(tmp_path) as c:
        auth(c);a=add(c).json()
        with monkeypatch.context() as m:
            m.setattr(file_assets.shutil,"disk_usage",lambda _:Usage(100,99,1))
            assert add(c).status_code==409
        assert c.get(P+"/"+a["id"]).content==DATA
    bundle=backup_database(tmp_path)
    dbpath=tmp_path/"data"/"cyberlife.sqlite3"
    before=dbpath.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(file_assets.shutil,"disk_usage",lambda _:Usage(100,99,1))
        with pytest.raises(RuntimeError,match="Insufficient disk space"):backup_database(tmp_path)
        with pytest.raises(RuntimeError,match="Insufficient disk space"):restore_database(tmp_path,bundle)
    assert dbpath.read_bytes()==before
    assert asset_path(tmp_path,a["id"]).read_bytes()==DATA and bundle.exists()
