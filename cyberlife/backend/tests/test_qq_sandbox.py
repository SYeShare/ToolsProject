from datetime import datetime,timedelta,timezone
import hashlib
import time
import pytest
from cyberlife import qq_protocol as qq
from test_channels import client,channel,draft,review,send,account,auth

def payload(ch,**changes):
    return {"expected_revision":ch["revision"],"kind":"group","message_id":"fixture-1!","actor_id":"test-member","destination":ch["destination"],"content":"测试群消息","event_at":datetime.now(timezone.utc).isoformat(),**changes}

def ingest(c,ch,b):
    return c.post("/api/v1/channels/"+ch["id"]+"/qq-sandbox",json=b)

def test_signature_boundary_and_normalization():
    clock=time.time();stamp=str(int(clock));key=b"local-test-fixture"
    raw=qq.fixture("private","fixture-1!","alice","alice","test",datetime.fromtimestamp(clock,timezone.utc).isoformat())
    signature=qq.sign_simulation(key,stamp,raw)
    qq.verify_simulation(key,stamp,raw,signature,clock)
    for s,b,sig in ((stamp,raw+b" ",signature),(stamp,raw,"0"*64),(str(int(clock)-600),raw,signature)):
        with pytest.raises(qq.QQProtocolError):qq.verify_simulation(key,s,b,sig,clock)
    data=qq.normalize(raw,clock)
    assert data["destination"]==data["actor"]=="alice"
    assert qq.reply(data,"[AI辅助] test")["path"]=="/v2/users/alice/messages"
    assert qq.reply(data,"test")["body"]=={"content":"test","msg_type":0,"msg_id":"fixture-1!","msg_seq":1}
    for b in (b'{"op":0,"op":0,"t":"C2C_MESSAGE_CREATE","d":{}}',b'{"op":13,"d":{}}',b"x"*32769,raw.replace(b'"content":"test"',b'"content":"test","attachments":[{}]')):
        with pytest.raises(qq.QQProtocolError):qq.normalize(b,clock)

def test_official_verifier_fail_closed_without_dependency(monkeypatch):
    import builtins
    original=builtins.__import__
    def guarded(name,*a,**kw):
        if name.startswith("cryptography"):raise ImportError("fixture unavailable")
        return original(name,*a,**kw)
    monkeypatch.setattr(builtins,"__import__",guarded)
    with pytest.raises(qq.QQProtocolError,match="Ed25519"):
        qq.verify_official(b"not-a-real-secret",str(int(time.time())),b"{}", "0"*128,time.time())

def test_signed_sandbox_dedup_and_reply(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch,_=channel(c)
        b=payload(ch)
        for scenario in ("tampered","stale_signature"):
            assert ingest(c,ch,{**b,"scenario":scenario}).status_code==400
        assert ingest(c,ch,{**b,"destination":"wrong"}).status_code==403
        assert ingest(c,ch,{**b,"kind":"private"}).status_code==403
        assert ingest(c,ch,{**b,"event_at":"2000-01-01T00:00:00+00:00"}).status_code==400
        assert account(c)["reads"]==0
        res=ingest(c,ch,b);assert res.status_code==200,res.text
        e=res.json()
        assert e["simulation"] and not e["duplicate"]
        assert ingest(c,ch,b).json()["duplicate"]
        assert ingest(c,ch,{**b,"content":"changed"}).status_code==409
        other,_=channel(c,destination="other")
        assert ingest(c,other,{**b,"expected_revision":other["revision"],"destination":"other"}).status_code==409
        assert account(c)["reads"]==1
        inbox=c.get("/api/v1/channels/"+ch["id"]+"/inbox").json()["items"]
        assert inbox[0]["source"]=="qq_sandbox" and inbox[0]["qq_message_id"]==b["message_id"]
        d=draft(c,ch,e["id"])
        assert d["qq_reply_preview"]["path"]=="/v2/groups/target/messages"
        assert d["qq_reply_preview"]["body"]["msg_id"]==b["message_id"]
        assert send(c,d).status_code==409
        a=review(c,d).json()
        assert a["approved_until"]==e["expires_at"]
        assert send(c,a).json()["external_id"].startswith("mock-")
        assert send(c,a).status_code==409
        assert account(c)["writes"]==1

def test_private_expiry_restore_and_pause(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        auth(c);ch,_=channel(c,destination="alice")
        b=payload(ch,kind="private",actor_id="alice")
        e=ingest(c,ch,b).json()
        d=draft(c,ch,e["id"]);a=review(c,d).json()
        assert d["qq_reply_preview"]["path"]=="/v2/users/alice/messages"
        async def expire():
            c.app.state.chat.db.execute("UPDATE qq_sandbox_events SET expires_at='2000-01-01T00:00:00+00:00' WHERE inbound_id=?",(e["id"],))
        c.portal.call(expire)
        assert send(c,a).status_code==409
        assert account(c)["writes"]==0
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert ingest(c,ch,{**b,"message_id":"another"}).status_code==409
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c)
        assert not account(c)["enabled"]
        assert account(c)["reads"]==1
        assert c.get("/api/v1/channels/"+ch["id"]+"/inbox").json()["items"][0]["qq_message_id"]==b["message_id"]
        assert send(c,a).status_code==409
