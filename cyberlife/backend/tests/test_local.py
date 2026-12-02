import asyncio
from uuid import uuid4
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.providers import ModelEvent


class FastMock:
    async def stream(self,request):
        yield ModelEvent("delta","模拟回复")
        yield ModelEvent("finish")


class SlowMock:
    async def stream(self,request):
        yield ModelEvent("delta","未完成")
        await asyncio.sleep(10)
        yield ModelEvent("finish")


class BrokenMock:
    async def stream(self,request):
        yield ModelEvent("delta","部分输出")


def client(tmp_path,provider=FastMock(),**settings):
    return TestClient(create_app(Settings(tmp_path,**settings),provider),base_url="http://127.0.0.1:8765")


def setup(c):
    c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
    ch=c.post("/api/v1/characters",json={"name":"角色A","persona":"测试人格"}).json()
    conv=c.post("/api/v1/conversations",json={"title":"私聊","member_ids":[ch["id"]]}).json()
    return ch,conv["id"]


def send(c,cid,text="你好",key=None):
    return c.post(f"/api/v1/conversations/{cid}/messages",json={"content":text,"client_message_id":key or str(uuid4())})


def run_events(c,rid,headers=None):
    return c.get(f"/api/v1/runs/{rid}/events",headers=headers or {}).text


def history(c,cid):
    return c.get(f"/api/v1/conversations/{cid}/messages").json()["items"]


def test_auth_and_revision(tmp_path):
    with client(tmp_path) as c:
        assert c.get("/api/v1/health").json()["db_schema"]==28
        assert c.get("/api/v1/characters").status_code==401
        assert c.get("/api/v1/session",headers={"Origin":"https://evil.example"}).status_code==403
        ch,cid=setup(c)
        patch={"expected_revision":1,"changed_fields":{"name":"角色B"}}
        assert c.patch("/api/v1/characters/"+ch["id"],json=patch).json()["revision"]==2
        assert c.patch("/api/v1/characters/"+ch["id"],json=patch).status_code==409


def test_idempotency_and_restart(tmp_path):
    key=str(uuid4())
    with client(tmp_path) as c:
        _,cid=setup(c)
        first=send(c,cid,key=key)
        assert first.status_code==202
        rid=first.json()["run_id"]
        assert send(c,cid,key=key).json()["run_id"]==rid
        assert send(c,cid,text="不同",key=key).status_code==409
        stream=run_events(c,rid)
        assert "event: message.delta" in stream and "event: run.completed" in stream
        assert len(history(c,cid))==2
        assert "message.delta" not in run_events(c,rid,{"Last-Event-ID":"999"})
    with client(tmp_path) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert len(history(c,cid))==2
        assert c.get("/api/v1/runs/"+rid).json()["status"]=="completed"


def test_cancel_no_committed_reply(tmp_path):
    with client(tmp_path,SlowMock()) as c:
        _,cid=setup(c)
        rid=send(c,cid).json()["run_id"]
        assert c.post(f"/api/v1/runs/{rid}/cancel",json={}).json()["status"]=="cancelled"
        assert "run.cancelled" in run_events(c,rid)
        assert len(history(c,cid))==1


def test_failed_retry_keeps_user_message(tmp_path):
    with client(tmp_path,BrokenMock()) as c:
        _,cid=setup(c)
        rid=send(c,cid).json()["run_id"]
        assert "run.failed" in run_events(c,rid)
        key=str(uuid4())
        new=c.post(f"/api/v1/runs/{rid}/retry",json={"client_request_id":key}).json()["run_id"]
        assert new!=rid
        assert "run.failed" in run_events(c,new)
        assert len(history(c,cid))==1


def test_budget_rejects_before_model(tmp_path):
    with client(tmp_path,daily_token_limit=1) as c:
        _,cid=setup(c)
        rid=send(c,cid).json()["run_id"]
        assert "BUDGET_EXCEEDED" in run_events(c,rid)
        assert len(history(c,cid))==1


def test_conversation_detail_for_ui(tmp_path):
    with client(tmp_path) as c:
        ch,cid=setup(c)
        detail=c.get(f"/api/v1/conversations/{cid}").json()
        assert detail["member_ids"]==[ch["id"]]
        assert detail["latest_run"] is None
        listed=c.get("/api/v1/conversations").json()["items"]
        assert next(x for x in listed if x["id"]==cid)["member_ids"]==[ch["id"]]
        rid=send(c,cid).json()["run_id"]
        assert "run.completed" in run_events(c,rid)
        detail=c.get(f"/api/v1/conversations/{cid}").json()
        assert detail["latest_run"]["id"]==rid
        assert detail["latest_run"]["status"]=="completed"
        assert "execution_token" not in detail["latest_run"]
        assert c.get(f"/api/v1/conversations/{uuid4()}").status_code==404
