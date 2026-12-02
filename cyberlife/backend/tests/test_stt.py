import json
import sqlite3
from uuid import uuid4
import httpx
import pytest
from cyberlife.media_providers import fixture_wav
from cyberlife.stt import check_audio, ENDPOINT, MODEL, KEY_ENV
from cyberlife.maintenance import backup_database, restore_database
from cyberlife.storage import Store, now
from test_local import client, setup, history
from test_gateway import client as external_client
from test_media import auth, change, quota

P="/api/v1/media/stt-settings"

def config(c,**kwargs):
    s=c.get(P).json()
    return c.patch(P,json={"expected_revision":s["revision"],"enabled":True,"daily_calls":2,"daily_seconds":1,"daily_budget_micros":150,**kwargs})

def payload(data=None,provider="mock",pid=None,**kw):
    d=fixture_wav() if data is None else data
    m=check_audio(d)
    return {"provider":provider,"profile_id":pid or ("mock-stt" if provider=="mock" else "openai-stt"),"client_key":str(uuid4()),"sha256":m["sha256"],"bytes":m["bytes"],"duration_ms":m["duration_ms"],**kw}

def prev(c,cid,**kw):
    return c.post("/api/v1/conversations/"+cid+"/stt-preview",json=payload(**kw))

def execute(c,cid,p,data=None):
    return c.post("/api/v1/conversations/"+cid+"/stt-transcribe",content=fixture_wav() if data is None else data,headers={"Content-Type":"audio/wav","X-Media-Approval":p})

def test_mock_scope_idempotency_and_no_history(tmp_path):
    with client(tmp_path) as c:
        assert c.get(P).status_code==401
        _,cid=setup(c)
        assert prev(c,cid).status_code==403
        change(c,"mock-stt");quota(c,stt=1)
        r=prev(c,cid);assert r.status_code==200,r.text
        token=r.json()["approval_token"]
        assert execute(c,cid,token+"x").status_code==403
        _,other=setup(c)
        assert execute(c,other,token).status_code==403
        tampered=bytearray(fixture_wav());tampered[-2]=2
        assert execute(c,cid,token,bytes(tampered)).status_code==403
        assert c.get(P).json()["mock_used"]==0
        r=execute(c,cid,token);assert r.status_code==200,r.text
        a=r.json();assert a["simulated"] and a["text"] and not a["replayed"]
        b=execute(c,cid,token).json()
        assert b["id"]==a["id"] and b["replayed"] and b["text"] is None
        assert prev(c,cid).status_code==429
        assert c.get(P).json()["mock_used"]==1
        assert history(c,cid)==[]
        records=c.get("/api/v1/media/stt-requests").json()["items"]
        assert len(records)==1 and "text" not in records[0]
        assert not (tmp_path/"assets").exists()

def test_real_disabled_missing_key_and_cas(tmp_path,monkeypatch):
    monkeypatch.delenv(KEY_ENV,raising=False)
    with client(tmp_path) as c:
        _,cid=setup(c)
        assert not c.get(P).json()["enabled"]
        assert prev(c,cid,provider="openai").status_code==403
        assert config(c).json()["error"]["code"]=="MEDIA_KEY_MISSING"
        monkeypatch.setenv(KEY_ENV,"test-stt-only")
        assert config(c,daily_calls=0).status_code==400
        assert config(c,daily_budget_micros=0).status_code==400
        assert config(c).status_code==200
        r=prev(c,cid,provider="openai");assert r.status_code==200,r.text
        token=r.json()["approval_token"]
        assert config(c,enabled=False).status_code==200
        assert execute(c,cid,token).status_code==403
        assert not c.get("/api/v1/media/stt-requests").json()["items"]

def test_official_protocol_budget_and_unknown(tmp_path,monkeypatch):
    monkeypatch.setenv(KEY_ENV,"test-stt-secret")
    requests=[]
    def handler(req):
        requests.append(req)
        assert str(req.url)==ENDPOINT and req.method=="POST"
        assert req.headers["Authorization"]=="Bearer test-stt-secret"
        data=req.content
        assert MODEL.encode() in data and b"recording.wav" in data and fixture_wav() in data
        assert b"PRIVATE_FIXTURE" not in data
        if len(requests)==1:return httpx.Response(200,json={"text":"识别测试文本"})
        return httpx.Response(503,text="do not expose test-stt-secret")
    with external_client(tmp_path,handler) as c:
        _,cid=setup(c)
        assert config(c).status_code==200
        r=prev(c,cid,provider="openai");assert r.status_code==200,r.text
        p=r.json();assert p["estimated_micros"]==75 and p["model"]==MODEL
        assert "test-stt-secret" not in str(p)
        assert not requests
        a=execute(c,cid,p["approval_token"]);assert a.status_code==200,a.text
        assert a.json()["text"]=="识别测试文本" and not a.json()["simulated"]
        assert execute(c,cid,p["approval_token"]).json()["replayed"]
        assert len(requests)==1
        p2=prev(c,cid,provider="openai").json()
        bad=execute(c,cid,p2["approval_token"])
        assert bad.status_code==502 and "test-stt-secret" not in bad.text
        assert execute(c,cid,p2["approval_token"]).json()["state"]=="unknown"
        assert len(requests)==2
        assert prev(c,cid,provider="openai").status_code==429
        assert c.get(P).json()["used"]=={"calls":2,"ms":200,"micros":150}
        assert history(c,cid)==[]
        records=c.get("/api/v1/media/stt-requests").json()
        assert "识别测试文本" not in str(records) and "test-stt-secret" not in str(records)
    with external_client(tmp_path,lambda _:pytest.fail("unexpected request")) as c:
        auth(c)
        assert c.get(P).json()["used"]["calls"]==2

def test_reject_noncanonical_and_expired_and_revision(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        _,cid=setup(c);change(c,"mock-stt")
        p=prev(c,cid).json()
        assert execute(c,cid,p["approval_token"],b"x"*len(fixture_wav())).status_code==400
        assert execute(c,cid,p["approval_token"],fixture_wav()+b"x").status_code==400
        change(c,"mock-stt",label="更新")
        assert execute(c,cid,p["approval_token"]).status_code==409
        p=prev(c,cid).json()
        import cyberlife.stt as stt
        from time import time
        monkeypatch.setattr(stt,"time",lambda:time()+180)
        assert execute(c,cid,p["approval_token"]).status_code==403
        assert c.get(P).json()["mock_used"]==0

def test_migration_and_restore(tmp_path,monkeypatch):
    monkeypatch.setenv(KEY_ENV,"test-only")
    with client(tmp_path) as c:
        _,cid=setup(c)
        assert config(c).status_code==200
    old=list((tmp_path/"backups").glob("schema-v18-*.sqlite3"))
    assert len(old)==1
    with sqlite3.connect(old[0]) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==18
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='stt_requests'").fetchone()
    db=Store(tmp_path/"data")
    stamp=now()
    with db.tx():
        db.execute("INSERT INTO stt_requests(id,owner_id,conversation_id,provider,profile_id,client_key,request_hash,state,day_utc,duration_ms,estimated_micros,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(str(uuid4()),"local",cid,"openai","openai-stt",str(uuid4()),"hash","running",stamp[:10],100,75,stamp))
    db.close()
    with client(tmp_path) as c:
        auth(c)
        assert c.get("/api/v1/media/stt-requests").json()["items"][0]["state"]=="unknown"
    path=backup_database(tmp_path)
    restore_database(tmp_path,path)
    with client(tmp_path) as c:
        auth(c);assert not c.get(P).json()["enabled"]
        assert c.get(P).json()["used"]["calls"]==1


def test_revoked_during_external_call(tmp_path,monkeypatch):
    monkeypatch.setenv(KEY_ENV,"first-key")
    calls=[]
    def handler(req):
        calls.append(req)
        monkeypatch.setenv(KEY_ENV,"changed-key")
        return httpx.Response(200,json={"text":"discard this stale transcript"})
    with external_client(tmp_path,handler) as c:
        _,cid=setup(c)
        assert config(c).status_code==200
        approval=prev(c,cid,provider="openai").json()["approval_token"]
        r=execute(c,cid,approval)
        assert r.status_code==502 and r.json()["error"]["code"]=="MEDIA_APPROVAL_REVOKED"
        assert "discard this stale transcript" not in r.text
        assert len(calls)==1
        assert execute(c,cid,approval).json()["state"]=="unknown"
        assert len(calls)==1 and c.get(P).json()["used"]["calls"]==1
