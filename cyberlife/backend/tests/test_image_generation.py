import hashlib
import sqlite3
from uuid import uuid4
from contextlib import closing
import pytest
from cyberlife.image_assets import decode_png
from cyberlife.maintenance import backup_database,restore_database
from test_local import client,setup,history
from test_media import auth

P="/api/v1/media/image-generation"
def enable(c,limit=5,enabled=True):
    s=c.get(P+"/settings").json()
    return c.patch(P+"/settings",json={"enabled":enabled,"daily_limit":limit,"expected_revision":s["revision"]})
def preview(c,prompt="蓝色几何图",size=256,key=None):
    return c.post(P+"/preview",json={"prompt":prompt,"size":size,"client_key":key or str(uuid4())})
def submit(c,prompt="蓝色几何图",size=256,token=None):
    return c.post(P+"/jobs",json={"prompt":prompt,"size":size,"approval_token":token or "invalid"})
def generate(c,prompt="蓝色几何图",size=256):
    p=preview(c,prompt,size);assert p.status_code==200,p.text
    r=submit(c,prompt,size,p.json()["approval_token"]);assert r.status_code==200,r.text
    return r.json()

def test_generation_approval_and_explicit_save(tmp_path):
    with client(tmp_path) as c:
        assert c.get(P+"/settings").status_code==401
        ch,cid=setup(c)
        s=c.get(P+"/settings").json()
        assert not s["enabled"] and s["daily_limit"]==5
        assert preview(c).status_code==403
        assert enable(c,2).status_code==200
        p=preview(c);assert p.status_code==200,p.text
        t=p.json()["approval_token"]
        assert p.json()["external_cost"] is False
        assert c.get(P+"/settings").json()["used"]==0
        assert submit(c,token="invalid").status_code==403
        assert submit(c,"changed",256,t).status_code==403
        assert submit(c,size=512,token=t).status_code==403
        r=submit(c,token=t);assert r.status_code==200,r.text
        j=r.json();jid=j["id"];path=P+"/jobs/"+jid
        assert j["state"]=="completed" and j["preview_available"] and not j["asset_id"]
        assert submit(c,token=t).json()["id"]==jid
        assert c.get(P+"/settings").json()["used"]==1
        data=c.get(path+"/preview").content
        assert decode_png(data)[:2]==(256,256)
        assert hashlib.sha256(data).hexdigest()==j["sha256"]
        assert c.get("/api/v1/media/images").json()["items"]==[]
        assert c.post(path+"/save",json={"confirm":False}).status_code==400
        saved=c.post(path+"/save",json={"confirm":True})
        assert saved.status_code==200,saved.text
        aid=saved.json()["asset_id"]
        assert c.post(path+"/save",json={"confirm":True}).json()["asset_id"]==aid
        assert c.get(path+"/preview").status_code==404
        assert c.get("/api/v1/media/images/"+aid+"/original").content==data
        assert c.get("/api/v1/media/images").json()["items"][0]["generated"]==1
        assert not history(c,cid)
        assert c.get("/api/v1/characters/"+ch["id"]+"/avatar").json()["asset"] is None
        assert c.post("/api/v1/characters/"+ch["id"]+"/avatar-select",json={"asset_id":aid,"expected_revision":1}).status_code==200
        assert c.request("DELETE","/api/v1/media/images/"+aid,json={"confirm":True}).status_code==409
        assert c.request("DELETE","/api/v1/characters/"+ch["id"]+"/avatar",json={"expected_revision":2}).status_code==200
        assert c.request("DELETE","/api/v1/media/images/"+aid,json={"confirm":True}).status_code==200
        assert c.post(path+"/save",json={"confirm":True}).status_code==409
        assert c.get(P+"/settings").json()["used"]==1
        assert c.get(P+"/jobs").json()["items"][0]["saved_at"]

def test_generation_limits_revocation_and_discard(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        auth(c)
        assert enable(c,0).status_code==400
        assert enable(c,1).status_code==200
        assert preview(c,"   ").status_code==400
        assert preview(c,size=1024).status_code==400
        p=preview(c).json()
        assert enable(c,2).status_code==200
        assert submit(c,token=p["approval_token"]).status_code==403
        j=generate(c,size=512);assert j["state"]=="completed"
        path=P+"/jobs/"+j["id"]
        assert c.post(path+"/discard",json={"confirm":True}).status_code==200
        assert c.post(path+"/discard",json={"confirm":True}).status_code==200
        assert c.post(path+"/save",json={"confirm":True}).status_code==409
        assert c.get(P+"/settings").json()["preview_count"]==0
        from cyberlife import image_generation
        def bad(*args):return b"bad png"
        monkeypatch.setattr(image_generation,"mock_image",bad)
        j=generate(c)
        assert j["state"]=="failed" and not j["preview_available"]
        assert preview(c).status_code==429
        assert c.get(P+"/settings").json()["used"]==2
        assert len(c.get(P+"/jobs").json()["items"])==2

def test_generation_backup_and_recovery(tmp_path):
    with client(tmp_path) as c:
        auth(c);assert enable(c).status_code==200
        j=generate(c);saved=generate(c,size=512)
        aid=c.post(P+"/jobs/"+saved["id"]+"/save",json={"confirm":True}).json()["asset_id"]
        data=c.get(P+"/jobs/"+j["id"]+"/preview").content
    old,=list((tmp_path/"backups").glob("schema-v25-*.sqlite3"))
    with closing(sqlite3.connect(old)) as db:assert db.execute("PRAGMA user_version").fetchone()[0]==25
    backup=backup_database(tmp_path)
    restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c);assert not c.get(P+"/settings").json()["enabled"]
        assert c.get(P+"/jobs/"+j["id"]+"/preview").content==data
        assert c.get("/api/v1/media/images/"+aid+"/original").status_code==200
        assert len(c.get(P+"/jobs").json()["items"])==2
    from cyberlife.storage import Store
    db=Store(tmp_path/"data")
    db.execute("UPDATE image_generation_jobs SET sha256=? WHERE id=?",("0"*64,j["id"]))
    db.close()
    with pytest.raises(RuntimeError,match="Invalid generation preview"):backup_database(tmp_path)


def test_generation_preview_capacity_and_attachment_reuse(tmp_path,monkeypatch):
    from cyberlife import image_generation
    from test_vision import toggle,body,preview as vision_preview,submit as vision_submit
    from test_local import run_events
    with client(tmp_path) as c:
        ch,cid=setup(c)
        assert enable(c).status_code==200
        monkeypatch.setattr(image_generation,"MAX_PREVIEWS",1)
        j=generate(c)
        assert preview(c).status_code==409
        saved=c.post(P+"/jobs/"+j["id"]+"/save",json={"confirm":True})
        assert saved.status_code==200,saved.text
        aid=saved.json()["asset_id"]
        assert preview(c).status_code==200
        cap="/api/v1/models/"+ch["model_profile_id"]+"/vision-capability"
        assert toggle(c,cap).status_code==200
        b=body([aid])
        v=vision_preview(c,cid,b);assert v.status_code==200,v.text
        b["vision_approval"]=v.json()["approval_token"]
        r=vision_submit(c,cid,b);assert r.status_code==202,r.text
        assert "run.completed" in run_events(c,r.json()["run_id"])
        assert history(c,cid)[0]["attachments"][0]["asset_id"]==aid
        assert c.request("DELETE","/api/v1/media/images/"+aid,json={"confirm":True}).status_code==409

def test_generation_restart_interrupted_no_retry(tmp_path):
    from cyberlife.storage import Store,now,uid
    with client(tmp_path) as c:
        auth(c);assert enable(c).status_code==200
    db=Store(tmp_path/"data")
    jid=uid();stamp=now()
    db.execute("INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at) VALUES(?,?,?,?,?,?,'running',?,?)",(jid,"local",uid(),"a"*64,256,1,stamp[:10],stamp))
    db.close()
    with client(tmp_path) as c:
        auth(c)
        rows=c.get(P+"/jobs").json()["items"]
        assert len(rows)==1 and rows[0]["id"]==jid and rows[0]["state"]=="unknown" and rows[0]["error_code"]=="INTERRUPTED"
        assert c.get(P+"/settings").json()["used"]==1
        assert c.get(P+"/jobs/"+jid+"/preview").status_code==404
