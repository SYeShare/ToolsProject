import json
import shutil
import sqlite3
from contextlib import closing
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from cyberlife.channels import XAdapter
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.storage import Store
from test_scheduler import auth

def client(path,adapter=None):
    # Inject an adapter even in offline tests: a real network request is a test failure.
    adapter=adapter or XAdapter(httpx.MockTransport(lambda r: (_ for _ in ()).throw(AssertionError("unexpected network"))),lambda:"mock")
    return TestClient(create_app(Settings(path),channel_adapter=adapter),base_url="http://127.0.0.1:8765")

def channel(c,**kw):
    cfg={"platform":"qq","mode":"mock","label":"测试渠道","account_id":"mock-bot","destination":"target","enabled":True,"allow_read":True,"allow_write":True,**kw}
    body={"id":str(uuid4()),"config":cfg}
    r=c.post("/api/v1/channels",json=body)
    assert r.status_code==201,r.text
    return r.json(),body

def event(c,ch,**kw):
    return c.post("/api/v1/channels/"+ch["id"]+"/mock-event",json={"event_id":"test-event","actor_id":"test-actor","destination":ch["destination"],"content":"测试收件",**kw})

def draft(c,ch,source=None,**kw):
    body={"id":str(uuid4()),"channel_id":ch["id"],"title":"测试","content":"测试草稿","source_id":source,**kw}
    r=c.post("/api/v1/outbox",json=body)
    assert r.status_code==201,r.text
    return r.json()

def review(c,d,decision="approve"):
    return c.post("/api/v1/outbox/"+d["id"]+"/review",json={"expected_revision":d["revision"],"decision":decision,"review_digest":d["review_digest"]})

def send(c,d,**kw):
    return c.post("/api/v1/outbox/"+d["id"]+"/send",json={"expected_revision":d["revision"],"confirm":True,**kw})

def test_qq_mock_binding_and_review(tmp_path):
    with client(tmp_path) as c:
        assert c.get("/api/v1/channels").status_code==401
        auth(c)
        ch,body=channel(c)
        assert c.post("/api/v1/channels",json=body).json()["id"]==ch["id"]
        assert c.post("/api/v1/channels",json={**body,"config":{**body["config"],"destination":"different"}}).status_code==409
        assert event(c,ch,destination="not-bound").status_code==403
        e=event(c,ch).json()
        assert e["source"]=="mock" and event(c,ch).json()["id"]==e["id"]
        assert event(c,ch,content="changed").status_code==409
        assert len(c.get("/api/v1/channels/"+ch["id"]+"/inbox").json()["items"])==1
        assert c.post("/api/v1/outbox",json={"id":str(uuid4()),"channel_id":ch["id"],"content":"no source"}).status_code==400
        other,_=channel(c,destination="other")
        assert c.post("/api/v1/outbox",json={"id":str(uuid4()),"channel_id":other["id"],"content":"wrong source","source_id":e["id"]}).status_code==404
        d=draft(c,ch,e["id"])
        assert send(c,d).status_code==409
        assert c.post("/api/v1/outbox/"+d["id"]+"/review",json={"expected_revision":d["revision"],"decision":"approve","review_digest":"0"*64}).status_code==409
        approved=review(c,d).json()
        changed=c.patch("/api/v1/outbox/"+d["id"],json={"expected_revision":approved["revision"],"title":"新标题","content":"已修改"}).json()
        assert changed["status"]=="pending" and send(c,approved).status_code==409
        assert review(c,changed).status_code==200
        approved=c.get("/api/v1/outbox").json()["items"][0]
        r=send(c,approved)
        assert r.status_code==200,r.text
        assert r.json()["status"]=="sent" and r.json()["external_id"].startswith("mock-")
        assert send(c,approved).status_code==409
        assert c.get("/api/v1/conversations").json()["items"]==[]

def test_revocation_expired_source_and_unknown(tmp_path):
    with client(tmp_path) as c:
        auth(c)
        ch,body=channel(c)
        e=event(c,ch).json()
        d=draft(c,ch,e["id"])
        approved=review(c,d).json()
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert send(c,approved).status_code==409
        c.post("/api/v1/runtime/pause",json={"paused":False})
        changed=c.patch("/api/v1/channels/"+ch["id"],json={"expected_revision":ch["revision"],"config":{**body["config"],"enabled":False}})
        assert changed.status_code==200
        assert send(c,approved).status_code==409
        ch2,_=channel(c,destination="second")
        e2=event(c,ch2).json()
        d2=draft(c,ch2,e2["id"])
        a2=review(c,d2).json()
        unknown=send(c,a2,mock_outcome="unknown").json()
        assert unknown["status"]=="unknown" and send(c,unknown).status_code==409
        resolved=c.post("/api/v1/outbox/"+d2["id"]+"/resolve",json={"expected_revision":unknown["revision"],"decision":"confirmed_failed","note":"模拟人工核实"}).json()
        assert resolved["status"]=="confirmed_failed" and send(c,resolved).status_code==409
        e3=event(c,ch2,event_id="expired-event").json()
        d3=draft(c,ch2,e3["id"])
        async def expire():
            c.app.state.chat.db.execute("UPDATE inbound_events SET received_at='2000-01-01T00:00:00+00:00' WHERE id=?",(e3["id"],))
        c.portal.call(expire)
        assert review(c,d3).status_code==409

def test_x_api_read_publish_and_no_retry(tmp_path):
    calls=[]
    def handler(req):
        assert req.url.host=="api.x.com"
        calls.append((req.method,req.url.path))
        assert req.headers["authorization"]=="Bearer fixture"
        if req.url.path=="/2/users/me":
            return httpx.Response(200,json={"data":{"id":"123","username":"fixture"}})
        if req.method=="GET":
            return httpx.Response(200,json={"data":{"id":"456","author_id":"789","text":"公开测试帖子"}})
        assert json.loads(req.content)=={"text":"[AI辅助] 测试草稿"}
        return httpx.Response(201,json={"data":{"id":"999"}})
    with client(tmp_path,XAdapter(httpx.MockTransport(handler),lambda:"fixture")) as c:
        auth(c)
        ch,_=channel(c,platform="x",mode="x_api",account_id="123",destination="public")
        read={"post_id":"456","expected_revision":ch["revision"],"confirm":True}
        assert c.post("/api/v1/channels/"+ch["id"]+"/read-x",json={**read,"confirm":False}).status_code==400
        e=c.post("/api/v1/channels/"+ch["id"]+"/read-x",json=read)
        assert e.status_code==200,e.text
        assert e.json()["source"]=="x_api"
        assert c.post("/api/v1/channels/"+ch["id"]+"/read-x",json=read).json()["id"]==e.json()["id"]
        assert calls==[("GET","/2/users/me"),("GET","/2/tweets/456")]
        d=draft(c,ch,e.json()["id"])
        assert send(c,d).status_code==409 and len(calls)==2
        approved=review(c,d).json()
        assert send(c,approved).json()["external_id"]=="999"
        assert calls[-2:]==[("GET","/2/users/me"),("POST","/2/tweets")]
        assert send(c,approved).status_code==409 and len(calls)==4

def test_x_identity_and_unknown_response(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.method)
        if req.method=="GET":
            return httpx.Response(200,json={"data":{"id":"123"}})
        raise httpx.ReadTimeout("fixture timeout",request=req)
    with client(tmp_path,XAdapter(httpx.MockTransport(handler),lambda:"fixture")) as c:
        auth(c)
        ch,_=channel(c,platform="x",mode="x_api",account_id="999",destination="public")
        d=review(c,draft(c,ch)).json()
        r=send(c,d).json()
        assert r["status"]=="failed" and r["error_code"]=="ACCOUNT_MISMATCH" and calls==["GET"]
        good,_=channel(c,platform="x",mode="x_api",account_id="123",destination="public")
        d=review(c,draft(c,good)).json()
        r=send(c,d).json()
        assert r["status"]=="unknown" and calls==["GET","GET","POST"]
        assert send(c,r).status_code==409 and len(calls)==3
        # Simulate a crash after claim in the isolated test database.
        d2=draft(c,good)
        async def claim():
            c.app.state.chat.db.execute("UPDATE outbox SET status='sending' WHERE id=?",(d2["id"],))
        c.portal.call(claim)
    with client(tmp_path) as c:
        auth(c)
        rows=c.get("/api/v1/outbox").json()["items"]
        recovered=next(r for r in rows if r["id"]==d2["id"])
        assert recovered["status"]=="unknown" and recovered["error_code"]=="INTERRUPTED"
        assert send(c,recovered).status_code==409

def test_bilibili_manual_and_migration(tmp_path):
    with client(tmp_path/"manual") as c:
        auth(c)
        ch,_=channel(c,platform="bilibili",mode="manual",allow_read=False,destination="public")
        d=draft(c,ch)
        assert review(c,d).status_code==400
        edited=c.patch("/api/v1/outbox/"+d["id"],json={"expected_revision":d["revision"],"title":"文章","content":"测试正文"*60}).json()
        a=review(c,edited).json()
        assert a["status"]=="approved" and send(c,a).status_code==409
        resolved=c.post("/api/v1/outbox/"+a["id"]+"/resolve",json={"expected_revision":a["revision"],"decision":"manual_done","note":"仅测试手工提交标记"}).json()
        assert resolved["status"]=="manual_done" and resolved["external_id"] is None
    db=Store(tmp_path/"first"/"data");db.close()
    source=next((tmp_path/"first"/"backups").glob("schema-v9-*.sqlite3"))
    target=tmp_path/"restored"/"data";target.mkdir(parents=True)
    shutil.copyfile(source,target/"cyberlife.sqlite3")
    db=Store(target)
    assert db.one("PRAGMA user_version")["user_version"]==30
    assert not db.all("PRAGMA foreign_key_check") and not db.all("SELECT * FROM channels")
    db.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v9-*.sqlite3")))) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0]==9
