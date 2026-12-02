import asyncio
import json
import shutil
import sqlite3
import time
from contextlib import closing
from uuid import uuid4

from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.providers import ModelEvent
from cyberlife.storage import Store, MOCK


class RecordingMock:
    def __init__(self, fail_on=None, slow_on=None):
        self.requests=[]
        self.fail_on=fail_on
        self.slow_on=slow_on

    async def stream(self,request):
        self.requests.append(request)
        index=len(self.requests)
        yield ModelEvent("delta",request.character["name"]+"回复")
        if index==self.slow_on:
            await asyncio.sleep(10)
        if index!=self.fail_on:
            yield ModelEvent("finish")


def client(tmp_path,provider,**settings):
    return TestClient(create_app(Settings(tmp_path,**settings),provider),base_url="http://127.0.0.1:8765")


def roles(c,count=3):
    c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
    return [c.post("/api/v1/characters",json={"name":name}).json()["id"] for name in ["A","B","C","D"][:count]]


def create(c,ids,kind="group"):
    r=c.post("/api/v1/conversations",json={"kind":kind,"title":"测试会话","member_ids":ids})
    assert r.status_code==201,r.text
    return r.json()


def send(c,cid,content="群聊输入",turns=None,mention=None,key=None):
    body={"client_message_id":key or str(uuid4()),"content":content}
    if turns is not None:
        body["max_turns"]=turns
    if mention is not None:
        body["mention_ids"]=[mention]
    return c.post(f"/api/v1/conversations/{cid}/messages",json=body)


def finish(c,result):
    assert result.status_code==202,result.text
    rid=result.json()["run_id"]
    events=c.get(f"/api/v1/runs/{rid}/events").text
    return c.get(f"/api/v1/runs/{rid}").json(),events


def history(c,cid):
    return c.get(f"/api/v1/conversations/{cid}/messages").json()["items"]


def member_patch(c,conv,ids,revision=None):
    return c.patch("/api/v1/conversations/"+conv["id"]+"/members",json={"member_ids":ids,"expected_revision":conv["revision"] if revision is None else revision})


def test_order_mention_limit_idempotency(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        conv=create(c,[a,b,d]);cid=conv["id"]
        key=str(uuid4())
        result=send(c,cid,mention=b,key=key)
        assert result.json()["max_turns"]==3
        snap,events=finish(c,result)
        assert snap["status"]=="completed" and snap["completed_turns"]==3
        assert [r.character["id"] for r in provider.requests]==[b,d,a]
        assert "B回复" in json.dumps(provider.requests[1].history,ensure_ascii=False)
        assert [m["turn_index"] for m in history(c,cid)]==[None,1,2,3]
        assert events.count("event: message.committed")==3
        assert send(c,cid,mention=b,key=key).json()["run_id"]==snap["id"]
        assert send(c,cid,mention=b,turns=2,key=key).status_code==409
        assert send(c,cid,mention=d,key=key).status_code==409
        assert send(c,cid,turns=11).status_code==400
        assert send(c,cid,mention=str(uuid4())).status_code==400
        snap,_=finish(c,send(c,cid,turns=10))
        assert snap["status"]=="completed" and snap["completed_turns"]==10
        assert [r.character["id"] for r in provider.requests[3:]]==[b,d,a,b,d,a,b,d,a,b]
        assert len(history(c,cid))==15
        listed=c.get("/api/v1/conversations").json()["items"]
        assert listed[0]["member_ids"]==[a,b,d]


def test_group_members_and_context_isolation(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        private=create(c,[d],"private")
        finish(c,send(c,private["id"],"PRIVATE_TEST_SENTINEL"))
        conv=create(c,[a,b]);cid=conv["id"]
        finish(c,send(c,cid,"OLD_GROUP_SENTINEL",turns=2))
        result=member_patch(c,conv,[d,b,a])
        assert result.status_code==200
        assert result.json()["member_ids"]==[d,b,a]
        assert member_patch(c,conv,[a,b],revision=1).status_code==409
        assert member_patch(c,result.json(),[d,d]).status_code==400
        finish(c,send(c,cid,"NEW_GROUP_SENTINEL",turns=2,mention=d))
        fresh=provider.requests[-2]
        old=provider.requests[-1]
        assert fresh.character["id"]==d and old.character["id"]==b
        assert [m["content"] for m in fresh.history]==["NEW_GROUP_SENTINEL"]
        assert "OLD_GROUP_SENTINEL" in json.dumps(old.history)
        assert all("PRIVATE_TEST_SENTINEL" not in json.dumps(r.history) for r in provider.requests[1:])


def test_cancel_after_first_commit(tmp_path):
    provider=RecordingMock(slow_on=2)
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);conv=create(c,[a,b,d]);cid=conv["id"]
        rid=send(c,cid).json()["run_id"]
        end=time.monotonic()+3
        while time.monotonic()<end:
            snap=c.get("/api/v1/runs/"+rid).json()
            if snap["current_turn"]==2:
                break
            time.sleep(.02)
        assert snap["current_turn"]==2 and snap["completed_turns"]==1
        assert member_patch(c,conv,[a,b]).status_code==409
        assert send(c,cid).status_code==409
        result=c.post("/api/v1/runs/"+rid+"/cancel",json={}).json()
        assert result["status"]=="cancelled" and result["completed_turns"]==1
        assert len(history(c,cid))==2
        assert len(provider.requests)==2


def test_retry_remaining_turns_only(tmp_path):
    provider=RecordingMock(fail_on=2)
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a,b,d])["id"]
        failed,_=finish(c,send(c,cid))
        assert failed["status"]=="failed" and failed["completed_turns"]==1
        assert len(history(c,cid))==2
        path="/api/v1/runs/"+failed["id"]+"/retry"
        key=str(uuid4())
        result=c.post(path,json={"client_request_id":key})
        retry,_=finish(c,result)
        assert retry["status"]=="completed" and retry["max_turns"]==2
        assert [r.character["id"] for r in provider.requests]==[a,b,b,d]
        assert [m["display_name_snapshot"] for m in history(c,cid)]==["我","A","B","C"]
        assert c.post(path,json={"client_request_id":key}).json()["run_id"]==retry["id"]
        assert c.post(path,json={"client_request_id":str(uuid4())}).status_code==409
    with client(tmp_path,RecordingMock()) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert len(history(c,cid))==4


def test_group_budget_checked_per_turn(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider,daily_token_limit=3000) as c:
        cid=create(c,roles(c))["id"]
        snap,events=finish(c,send(c,cid))
        assert snap["status"]=="failed" and snap["completed_turns"]==1
        assert "BUDGET_EXCEEDED" in events
        assert len(provider.requests)==1 and len(history(c,cid))==2


def test_group_external_model_requires_plan(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        conv=create(c,[a,b])
        cfg={"label":"测试接口","model_name":"dummy-model","base_url":"https://provider.example.com/v1","secret_ref":""}
        m=c.post("/api/v1/models",json=cfg).json()
        m=c.patch("/api/v1/models/"+m["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
        assert c.patch("/api/v1/characters/"+b,json={"expected_revision":1,"changed_fields":{"model_profile_id":m["id"]}}).status_code==200
        assert send(c,conv["id"]).status_code==403
        assert c.post("/api/v1/conversations",json={"kind":"group","title":"外部测试","member_ids":[b,d]}).status_code==201
        assert not provider.requests and not history(c,conv["id"])


def test_v2_backup_preserves_private_history(tmp_path):
    original=Store(tmp_path/"original"/"data")
    original.close()
    fixture=next((tmp_path/"original"/"backups").glob("schema-v2-*.sqlite3"))
    target=tmp_path/"upgrade"/"data";target.mkdir(parents=True)
    shutil.copyfile(fixture,target/"cyberlife.sqlite3")
    with closing(sqlite3.connect(target/"cyberlife.sqlite3")) as db:
        db.execute("INSERT INTO characters VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",("old","local","旧角色","","","","",MOCK,1,None,1,"now","now"))
        db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?)",("old-chat","local","private","旧会话","now",None,1))
        db.execute("INSERT INTO members VALUES(?,?,?,?,NULL)",("old-chat","old","now",1))
        db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",("old-message","old-chat",1,"user",None,"我","旧历史","committed",None,None,"now"))
        db.commit()
    upgraded=Store(target)
    assert upgraded.one("PRAGMA user_version")["user_version"]==30
    assert upgraded.one("SELECT content FROM messages")["content"]=="旧历史"
    assert upgraded.one("SELECT history_from_seq,position FROM members")=={"history_from_seq":1,"position":0}
    assert not upgraded.all("PRAGMA foreign_key_check")
    upgraded.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v2-*.sqlite3")))) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==2
        assert db.execute("SELECT content FROM messages").fetchone()[0]=="旧历史"
