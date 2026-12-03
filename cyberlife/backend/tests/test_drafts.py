import asyncio
import json
import shutil
import sqlite3
from contextlib import closing
from uuid import uuid4
import httpx
from cyberlife.storage import Store
from cyberlife.providers import ModelEvent
from test_context import setup,body,root,submit,add_memory
from test_group_gateway import client,response
from test_gateway import sse
from test_group import finish,history,create,send,RecordingMock
from test_runtime import wait_for

def draft_body(kind="memory"):
    return {"kind":kind,"request_key":str(uuid4())}

def draft_preview(c,cid,b):
    r=c.post(root(cid)+"/drafts/preview",json=b)
    assert r.status_code==200,r.text
    return r.json()

def draft_start(c,cid,b,p):
    r=c.post(root(cid)+"/drafts",json={**b,"approval_token":p["approval_token"]})
    assert r.status_code==202,r.text
    return r.json()["id"]

def end(c,rid):
    events=c.get("/api/v1/runs/"+rid+"/events").text
    assert "event: message.committed" not in events
    return c.get("/api/v1/runs/"+rid).json()

def text_response(text):
    return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(
        {"choices":[{"delta":{"content":text},"finish_reason":None}]},
        {"choices":[{"delta":{},"finish_reason":"stop"}]},
        {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":5}},"[DONE]"))

def test_draft_memory_diary_scope_approval_and_idempotency(tmp_path):
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append(data)
        system=data["messages"][0]["content"]
        if "仅从下面这条用户消息" in system:
            return text_response("用户喜欢羽毛球")
        if "虚构角色日记" in system:
            return text_response("今天交流了羽毛球爱好。")
        return text_response("我们聊了羽毛球。")
    with client(tmp_path,handler) as c:
        cid,a,b,m=setup(c)
        old=body(m,content="PRIVATE_OLD_SENTINEL")
        finish(c,submit(c,cid,old))
        data=body(m,content="我喜欢羽毛球")
        normal,_=finish(c,submit(c,cid,data))
        add_memory(c,cid,"MEMORY_SENTINEL")
        other=create(c,[a],"private")["id"]
        add_memory(c,other,"OTHER_SENTINEL")
        key=draft_body();p=draft_preview(c,cid,key)
        assert p["source_text"]=="我喜欢羽毛球"
        assert len(calls)==2
        assert c.post(root(cid)+"/drafts",json=key).status_code==403
        assert c.post(root(cid)+"/drafts",json={**key,"request_key":str(uuid4()),"approval_token":p["approval_token"]}).status_code==403
        rid=draft_start(c,cid,key,p)
        done=end(c,rid)
        assert done["status"]=="completed" and done["draft"]["outcome"]=="created"
        rows=c.get(root(cid)+"/memories").json()["items"]
        generated=next(x for x in rows if x["id"]==done["draft"]["result_id"])
        assert generated["content"]=="用户喜欢羽毛球" and generated["status"]=="pending"
        assert generated["source_message_id"]==history(c,cid)[-2]["id"]
        assert calls[-1]["messages"][-1]=={"role":"user","content":"我喜欢羽毛球"}
        assert len(calls[-1]["messages"])==2
        assert all(x not in json.dumps(calls[-1]) for x in ("PRIVATE_OLD_SENTINEL","MEMORY_SENTINEL","OTHER_SENTINEL"))
        assert draft_start(c,cid,key,p)==rid and len(calls)==3
        assert c.post(root(cid)+"/drafts/preview",json=draft_body()).status_code==409
        assert submit(c,cid,data).json()["run_id"]==normal["id"]
        assert c.get(root(cid)).json()["latest_run"]["id"]==normal["id"]
        assert len(history(c,cid))==4
        dkey=draft_body("diary");dp=draft_preview(c,cid,dkey)
        assert dp["source_text"]=="我们聊了羽毛球。"
        did=draft_start(c,cid,dkey,dp)
        d=end(c,did)
        diary=c.get(root(cid)+"/social/"+a).json()["diaries"][0]
        assert d["draft"]["outcome"]=="created" and diary["status"]=="pending" and diary["title"].startswith("AI 日记")
        assert len(history(c,cid))==4 and len(calls)==4
        assert c.get("/api/v1/usage").json()["reported_count"]==4
        assert c.get(root(cid)+"/drafts?kind=diary").json()["run"]["id"]==did
    with client(tmp_path,lambda _:__import__("pytest").fail("unexpected request")) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert c.get(root(cid)+"/drafts?kind=diary").json()["run"]["status"]=="completed"

def test_draft_stale_preview_and_none(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req)
        return text_response("NONE") if len(calls)>1 else text_response("普通回复")
    with client(tmp_path,handler) as c:
        cid,a,b,m=setup(c)
        finish(c,submit(c,cid,body(m,content="你好")))
        key=draft_body();p=draft_preview(c,cid,key)
        assert c.patch("/api/v1/characters/"+a,json={"expected_revision":2,"changed_fields":{"persona":"新设定"}}).status_code==200
        assert c.post(root(cid)+"/drafts",json={**key,"approval_token":p["approval_token"]}).status_code==403
        assert len(calls)==1
        p=draft_preview(c,cid,key)
        done=end(c,draft_start(c,cid,key,p))
        assert done["draft"]["outcome"]=="no_candidate"
        assert c.get(root(cid)+"/memories").json()["items"]==[]
        assert len(history(c,cid))==2

def test_draft_budget_and_cancel(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or text_response("回复")),daily_token_limit=1600) as c:
        cid,a,b,m=setup(c)
        # The initial chat reports only 25 tokens; draft's conservative estimate exceeds this budget.
        finish(c,submit(c,cid,body(m)))
        key=draft_body();p=draft_preview(c,cid,key)
        done=end(c,draft_start(c,cid,key,p))
        assert done["error_code"]=="BUDGET_EXCEEDED" and len(calls)==1
    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield sse({"choices":[{"delta":{"content":"待审核内容"},"finish_reason":None}]}).encode()
            await asyncio.sleep(10)
            yield sse({"choices":[{"delta":{},"finish_reason":"stop"}]},"[DONE]").encode()
    calls.clear()
    def slow(req):
        calls.append(req)
        return text_response("普通回复") if len(calls)==1 else httpx.Response(200,headers={"content-type":"text/event-stream"},stream=SlowStream())
    with client(tmp_path/"cancel",slow) as c:
        cid,a,b,m=setup(c)
        finish(c,submit(c,cid,body(m)))
        key=draft_body();p=draft_preview(c,cid,key)
        rid=draft_start(c,cid,key,p)
        wait_for(c,rid,"running")
        assert c.post("/api/v1/runs/"+rid+"/cancel",json={}).json()["status"]=="cancelled"
        assert end(c,rid)["status"]=="cancelled"
        assert c.get(root(cid)+"/memories").json()["items"]==[]
        assert len(history(c,cid))==2

def test_v6_to_v7_migration(tmp_path):
    first=Store(tmp_path/"first"/"data");first.close()
    fixture=next((tmp_path/"first"/"backups").glob("schema-v6-*.sqlite3"))
    target=tmp_path/"restored"/"data";target.mkdir(parents=True)
    shutil.copyfile(fixture,target/"cyberlife.sqlite3")
    db=Store(target)
    assert db.one("PRAGMA user_version")["user_version"]==37
    assert db.all("SELECT * FROM draft_jobs")==[]
    assert not db.all("PRAGMA foreign_key_check")
    db.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v6-*.sqlite3")))) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0]==6
        assert not old.execute("SELECT 1 FROM sqlite_master WHERE name='draft_jobs'").fetchone()
