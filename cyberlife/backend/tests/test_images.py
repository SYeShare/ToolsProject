from pathlib import Path
from contextlib import closing
import sqlite3
import struct
import zlib
import hashlib
import pytest
from cyberlife.image_assets import SIGNATURE, chunk, encode_png, decode_png, avatar_png
from cyberlife.assets import AssetError
from cyberlife.maintenance import backup_database,restore_database
from test_local import client,setup,send,run_events,history
from test_media import auth

def fixture():
    return encode_png(4,2,bytes([255,0,0,255,0,255,0,255,0,0,255,255,255,255,255,255])*2)

def endpoint(rid):return "/api/v1/characters/"+rid+"/avatar"
def upload(c,rid,rev,data=None,crop=""):
    return c.post(endpoint(rid)+"?expected_revision="+str(rev)+crop,content=fixture() if data is None else data,headers={"Content-Type":"image/png"})

def test_png_decode_crop_and_strip_metadata():
    raw=fixture()
    modified=raw[:33]+chunk(b"tEXt",b"secret\0private")+raw[33:]
    a=avatar_png(modified,1,0,2)
    assert a["data"]==raw and b"private" not in a["data"]
    assert decode_png(a["thumbnail"])==(2,2,bytes([0,255,0,255,0,0,255,255])*2)
    for invalid in (b"fake",raw[:-1],raw+b"x",raw[:40]+b"bad"+raw[43:],raw[:33]+chunk(b"acTL",b"12345678")+raw[33:]):
        with pytest.raises(AssetError):decode_png(invalid)
    with pytest.raises(AssetError):avatar_png(raw,3,0,2)
    bomb=SIGNATURE+chunk(b"IHDR",struct.pack(">IIBBBBB",1,1,8,6,0,0,0))+chunk(b"IDAT",zlib.compress(b"\0"*1000))+chunk(b"IEND",b"")
    with pytest.raises(AssetError):decode_png(bomb)

def test_avatar_scope_revision_and_restore(tmp_path):
    with client(tmp_path) as c:
        assert c.get(endpoint("00000000-0000-0000-0000-000000000001")).status_code==401
        ch,cid=setup(c);rid=ch["id"]
        assert c.get(endpoint(rid)).json()["asset"] is None
        assert upload(c,rid,1,b"not png").status_code==400
        assert upload(c,rid,1,crop="&x=1").status_code==400
        a=upload(c,rid,1,crop="&x=1&y=0&size=2")
        assert a.status_code==200,a.text
        v=a.json();assert v["revision"]==2 and v["asset"]["width"]==4
        assert c.get(endpoint(rid)+"/thumbnail").content==avatar_png(fixture(),1,0,2)["thumbnail"]
        assert c.get(endpoint(rid)+"/original").headers["cache-control"]=="no-store"
        assert upload(c,rid,1).status_code==409
        ch2,_=setup(c)
        assert c.get(endpoint(ch2["id"])+"/thumbnail").status_code==404
        assert c.get("/api/v1/characters").json()["items"][0].get("avatar_asset_id") in (None,v["asset"]["id"])
        run=send(c,cid).json()["run_id"];run_events(c,run)
        assert len(history(c,cid))==2
        asset_id=v["asset"]["id"];saved=c.get(endpoint(rid)+"/original").content
    old=list((tmp_path/"backups").glob("schema-v22-*.sqlite3"))
    assert len(old)==1
    with closing(sqlite3.connect(old[0])) as db:assert db.execute("PRAGMA user_version").fetchone()[0]==22
    backup=backup_database(tmp_path)
    with client(tmp_path) as c:
        auth(c)
        assert c.get(endpoint(rid)).json()["asset"]["id"]==asset_id
        assert c.request("DELETE",endpoint(rid),json={"expected_revision":2}).status_code==200
        assert c.get(endpoint(rid)+"/original").status_code==404
        assert len(history(c,cid))==2
    restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c)
        assert c.get(endpoint(rid)+"/original").content==saved
        assert len(history(c,cid))==2

def test_avatar_limit_and_archive(tmp_path,monkeypatch):
    from cyberlife import image_assets
    with client(tmp_path) as c:
        ch,cid=setup(c);rid=ch["id"]
        monkeypatch.setattr(image_assets,"MAX_TOTAL",1)
        assert upload(c,rid,1).status_code==409
        monkeypatch.setattr(image_assets,"MAX_TOTAL",32*1024*1024)
        assert upload(c,rid,1).status_code==200
        assert c.request("DELETE","/api/v1/characters/"+rid,json={"expected_revision":2}).status_code==200
        assert upload(c,rid,3).status_code==403
        assert c.get(endpoint(rid)+"/thumbnail").status_code==200



def test_library_reference_snapshot_and_delete(tmp_path):
    with client(tmp_path) as c:
        ch,cid=setup(c);rid=ch["id"]
        p="/api/v1/media/images"
        assert c.get(p).json()["items"]==[]
        a=c.post(p,content=fixture(),headers={"Content-Type":"image/png"})
        assert a.status_code==200,a.text
        aid=a.json()["id"]
        assert c.get(p+"/"+aid+"/original").content==fixture()
        assert c.get(p+"?library_only=true").json()["items"][0]["id"]==aid
        select="/api/v1/characters/"+rid+"/avatar-select"
        r=c.post(select,json={"asset_id":aid,"expected_revision":1})
        assert r.status_code==200,r.text
        assert r.json()["asset"]["id"]==aid
        assert c.request("DELETE",p+"/"+aid,json={"confirm":True}).status_code==409
        run=send(c,cid).json()["run_id"];run_events(c,run)
        msg=history(c,cid)[-1]
        assert msg["avatar_asset_id"]==aid
        replacement=upload(c,rid,2)
        assert replacement.status_code==200,replacement.text
        assert replacement.json()["asset"]["id"]!=aid
        assert history(c,cid)[-1]["avatar_asset_id"]==aid
        assert c.request("DELETE",p+"/"+aid,json={"confirm":True}).status_code==409
        assert c.get(p+"/"+aid+"/thumbnail").status_code==200
        role_asset=replacement.json()["asset"]["id"]
        other,_=setup(c)
        assert c.post("/api/v1/characters/"+other["id"]+"/avatar-select",json={"asset_id":role_asset,"expected_revision":1}).status_code==400
        assert c.request("DELETE",endpoint(rid),json={"expected_revision":3}).status_code==200
        assert c.get(p+"/"+role_asset+"/original").status_code==404
        unreferenced=c.post(p,content=fixture(),headers={"Content-Type":"image/png"}).json()["id"]
        assert c.request("DELETE",p+"/"+unreferenced,json={"confirm":True}).status_code==200
        assert c.get(p+"/"+unreferenced+"/original").status_code==404
        assert len(c.get(p).json()["items"])==1
    backup=backup_database(tmp_path)
    restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c)
        assert history(c,cid)[-1]["avatar_asset_id"]==aid
        assert c.get(p+"/"+aid+"/thumbnail").status_code==200
        assert c.get(p).json()["items"][0]["messages"]==1


def test_populated_schema23_avatar_migration(tmp_path):
    import shutil
    from cyberlife.storage import Store
    from uuid import uuid4
    with client(tmp_path/"new") as c:
        ch,_=setup(c)
        rid=ch["id"]
    old,=list((tmp_path/"new"/"backups").glob("schema-v23-*.sqlite3"))
    target=tmp_path/"legacy"/"data"
    target.mkdir(parents=True)
    shutil.copy2(old,target/"cyberlife.sqlite3")
    aid=str(uuid4())
    a=avatar_png(fixture())
    with closing(sqlite3.connect(target/"cyberlife.sqlite3")) as db:
        model=db.execute("SELECT id FROM model_profiles WHERE provider='mock'").fetchone()[0]
        stamp="2026-01-01T00:00:00Z"
        db.execute("INSERT INTO characters VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(rid,"local","Legacy avatar","","","","",model,1,None,2,stamp,stamp))
        db.execute("INSERT INTO avatar_assets VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(aid,"local",rid,a["width"],a["height"],a["thumb_side"],a["data"],a["thumbnail"],a["bytes"],a["sha256"],a["thumbnail_sha256"],stamp))
        db.commit()
    with client(tmp_path/"legacy") as c:
        auth(c)
        assert c.get(endpoint(rid)).json()["asset"]["id"]==aid
        assert c.get(endpoint(rid)+"/original").content==a["data"]
        assert c.get("/api/v1/media/images").json()["items"][0]["roles"]==1

def test_corrupt_image_backup_rejected(tmp_path):
    with client(tmp_path) as c:
        ch,_=setup(c)
        assert upload(c,ch["id"],1).status_code==200
    from cyberlife.storage import Store
    db=Store(tmp_path/"data")
    db.execute("UPDATE image_resources SET thumbnail_sha256=?",("0"*64,))
    db.close()
    with pytest.raises(RuntimeError,match="Invalid saved image"):
        backup_database(tmp_path)
