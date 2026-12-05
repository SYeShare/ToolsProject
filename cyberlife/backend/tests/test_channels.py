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
    # Keep protocol regression in the isolated adapter; public API is intentionally
    # blocked until verified identity/scopes and the live budget are implemented.
    import asyncio
    adapter=XAdapter(httpx.MockTransport(handler),lambda:"fixture")
    async def exercise():
        token=await adapter.identity("123")
        assert (await adapter.lookup("456",token))["id"]=="456"
        assert await adapter.publish("[AI辅助] 测试草稿",token)=="999"
    asyncio.run(exercise())
    assert calls==[("GET","/2/users/me"),("GET","/2/tweets/456"),("POST","/2/tweets")]
    calls.clear()
    with client(tmp_path,adapter) as c:
        auth(c)
        ch,body=channel(c,platform="x",mode="x_api",account_id="123",destination="public",enabled=False)
        assert c.patch("/api/v1/channels/"+ch["id"],json={"expected_revision":ch["revision"],"config":{**body["config"],"enabled":True}}).status_code==409
        read={"post_id":"456","expected_revision":ch["revision"],"confirm":True}
        assert c.post("/api/v1/channels/"+ch["id"]+"/read-x",json=read).status_code==409
        d=draft(c,ch)
        assert review(c,d).status_code==409 and send(c,d).status_code==409
        assert not calls


def test_x_identity_and_unknown_response(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.method)
        if req.method=="GET":
            return httpx.Response(200,json={"data":{"id":"123"}})
        raise httpx.ReadTimeout("fixture timeout",request=req)
    import asyncio,pytest
    from cyberlife.channels import ChannelError
    adapter=XAdapter(httpx.MockTransport(handler),lambda:"fixture")
    async def exercise():
        with pytest.raises(ChannelError) as mismatch:await adapter.identity("999")
        assert mismatch.value.code=="ACCOUNT_MISMATCH"
        token=await adapter.identity("123")
        with pytest.raises(ChannelError) as failure:await adapter.publish("fixture",token)
        assert failure.value.unknown
    asyncio.run(exercise())
    assert calls==["GET","GET","POST"]
    # Existing outbox interrupted-state recovery remains covered through Mock.
    with client(tmp_path) as c:
        auth(c)
        good,_=channel(c,platform="x",mode="mock",account_id="123",destination="public")
        d2=draft(c,good)
        async def claim():
            c.app.state.chat.db.execute("UPDATE outbox SET status='sending' WHERE id=?",(d2["id"],))
        c.portal.call(claim)
    with client(tmp_path) as c:
        auth(c)
        recovered=next(r for r in c.get("/api/v1/outbox").json()["items"] if r["id"]==d2["id"])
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
    assert db.one("PRAGMA user_version")["user_version"]==46
    assert not db.all("PRAGMA foreign_key_check") and not db.all("SELECT * FROM channels")
    db.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v9-*.sqlite3")))) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0]==9


def account(c,external="mock-bot"):
    return next(a for a in c.get("/api/v1/channel-accounts").json()["items"] if a["external_account_id"]==external)

def policy(c,a,**changes):
    b={k:a[k] for k in ("enabled","allow_read","allow_write","daily_read","daily_write")}
    for k in ("enabled","allow_read","allow_write"):b[k]=bool(b[k])
    return c.patch("/api/v1/channel-accounts/"+a["id"],json={**b,"expected_revision":a["revision"],**changes})

def test_shared_account_permissions_and_limits(tmp_path):
    with client(tmp_path) as c:
        assert c.get("/api/v1/channel-accounts").status_code==401
        auth(c)
        cap=c.get("/api/v1/channels/capabilities").json()["items"]
        assert all(x["state"]=="blocked" for x in cap if x["mode"] in ("official","x_api"))
        first,_=channel(c);second,_=channel(c,destination="other")
        a=account(c);assert len(c.get("/api/v1/channel-accounts").json()["items"])==1
        assert policy(c,a,daily_read=2,daily_write=1).status_code==200
        assert policy(c,a,enabled=False).status_code==409
        e=event(c,first).json();assert event(c,first).json()["id"]==e["id"]
        e2=event(c,second).json()
        assert account(c)["reads"]==2
        assert event(c,second,event_id="extra").status_code==429
        one=review(c,draft(c,first,e["id"])).json()
        two=review(c,draft(c,second,e2["id"])).json()
        assert send(c,one,mock_outcome="unknown").json()["status"]=="unknown"
        assert send(c,two).status_code==429
        assert account(c)["writes"]==1
        assert policy(c,account(c),enabled=False).status_code==200
        assert event(c,first,event_id="blocked").status_code==409
        assert send(c,two).status_code==409
        assert next(d for d in c.get("/api/v1/outbox").json()["items"] if d["id"]==two["id"])["status"]=="pending"

def test_role_binding_and_account_revocation(tmp_path):
    with client(tmp_path) as c:
        auth(c)
        ch,_=channel(c,platform="x",mode="mock",destination="public")
        d=review(c,draft(c,ch)).json()
        role=c.post("/api/v1/characters",json={"name":"绑定角色"}).json()
        path="/api/v1/channels/"+ch["id"]+"/binding"
        bind=c.patch(path,json={"expected_revision":ch["revision"],"character_id":role["id"]})
        assert bind.status_code==200,bind.text
        assert bind.json()["binding"]["character_revision"]==role["revision"]
        assert send(c,d).status_code==409
        assert c.patch(path,json={"expected_revision":ch["revision"],"character_id":None}).status_code==409
        d=review(c,draft(c,ch)).json()
        async def mutate():
            c.app.state.chat.db.execute("UPDATE characters SET revision=revision+1 WHERE id=?",(role["id"],))
        c.portal.call(mutate)
        assert send(c,d).status_code==409
        assert event(c,ch).status_code==409
        assert c.patch(path,json={"expected_revision":bind.json()["channel_revision"],"character_id":None}).status_code==200
        assert event(c,ch).status_code==200
    from cyberlife.maintenance import backup_database,restore_database
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c)
        assert not account(c)["enabled"] and account(c)["reads"]==1
        assert not c.get("/api/v1/channels").json()["items"][0]["enabled"]

def test_populated_schema30_migration_revokes_legacy_channel(tmp_path):
    # Start with the schema30 migration backup generated before v31.
    with client(tmp_path/"fixture") as c:auth(c)
    old,=list((tmp_path/"fixture"/"backups").glob("schema-v30-*.sqlite3"))
    dst=tmp_path/"legacy"/"data";dst.mkdir(parents=True)
    shutil.copyfile(old,dst/"cyberlife.sqlite3")
    cid=str(uuid4());oid=str(uuid4())
    from cyberlife.storage import now
    stamp=now()
    with closing(sqlite3.connect(dst/"cyberlife.sqlite3")) as db:
        db.execute("INSERT INTO channels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(cid,"local","x","x_api","旧账号","123","public",1,1,1,1,stamp,stamp))
        db.execute("INSERT INTO outbox(id,channel_id,channel_revision,platform,mode,account_id,destination,title,content,status,revision,approved_digest,approved_until,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'approved',1,?,?,?,?)",(oid,cid,1,"x","x_api","123","public","","fixture","a"*64,"2099-01-01",stamp,stamp))
        db.commit()
    with client(tmp_path/"legacy") as c:
        auth(c);a=account(c,"123");assert str(__import__("uuid").UUID(a["id"]))==a["id"]
        assert a["auth_state"]=="blocked" and not a["enabled"]
        assert policy(c,a,enabled=True).status_code==409
        ch=c.get("/api/v1/channels").json()["items"][0];assert not ch["enabled"]
        d=c.get("/api/v1/outbox").json()["items"][0];assert d["status"]=="pending" and d["approved_digest"] is None
