import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.gateway import OpenAICompatible, normalize_url
from cyberlife.main import create_app
from cyberlife.storage import Store, MOCK


def draft(**changes):
    return {"label":"测试兼容模型","model_name":"fake-model","base_url":"https://provider.example.com/v1",
            "secret_ref":"CYBERLIFE_API_KEY_TEST","context_tokens":32768,"temperature":0.7,
            "max_output_tokens":1024,"enabled":False,**changes}


def sse(*objects):
    return "".join("data: "+(json.dumps(o,ensure_ascii=False) if isinstance(o,dict) else o)+"\n\n" for o in objects)


def configure(c):
    c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
    cfg=draft()
    model=c.post("/api/v1/models",json=cfg).json()
    assert model["enabled"]==0
    model=c.patch("/api/v1/models/"+model["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
    assert model["revision"]==2
    role=c.post("/api/v1/characters",json={"name":"测试角色","persona":"友善","model_profile_id":model["id"]}).json()
    conv=c.post("/api/v1/conversations",json={"title":"测试会话","member_ids":[role["id"]]}).json()
    return model,conv["id"]


def submit(c,cid,model=None):
    body={"client_message_id":str(uuid4()),"content":"测试消息"}
    if model:
        body.update(approved_model_id=model["id"],approved_model_revision=model["revision"])
    return c.post(f"/api/v1/conversations/{cid}/messages",json=body)


def client(tmp_path,handler):
    gateway=OpenAICompatible(httpx.MockTransport(handler))
    return TestClient(create_app(Settings(tmp_path),gateway=gateway),base_url="http://127.0.0.1:8765")


def test_external_stream_and_usage(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","test-only-not-real")
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.path=="/v1/chat/completions"
        assert req.headers["Authorization"]=="Bearer test-only-not-real"
        data=json.loads(req.content)
        assert data["messages"][-1]=={"role":"user","content":"测试消息"}
        assert "友善" in data["messages"][0]["content"]
        assert "不是本地 Mock" in data["messages"][0]["content"]
        # Generic chat carries the runtime policy without triggering a weather lookup.
        assert all(word in data["messages"][0]["content"] for word in ("公开搜索由应用按本轮授权提供","不沿用历史中的能力否认","fake-model"))
        assert "地球开关" not in data["messages"][0]["content"]
        assert "test-only-not-real" not in req.content.decode()
        return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(
            {"choices":[{"delta":{"content":"测试回复"},"finish_reason":None}]},
            {"choices":[{"delta":{},"finish_reason":"stop"}]},
            {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":5}},"[DONE]"))
    with client(tmp_path,handler) as c:
        model,cid=configure(c)
        assert "test-only-not-real" not in c.get("/api/v1/models").text
        assert submit(c,cid).status_code==403
        assert submit(c,cid,{**model,"revision":1}).status_code==403
        assert not calls
        result=submit(c,cid,model)
        assert result.status_code==202
        rid=result.json()["run_id"]
        assert "run.completed" in c.get(f"/api/v1/runs/{rid}/events").text
        assert len(calls)==1
        history=c.get(f"/api/v1/conversations/{cid}/messages").json()["items"]
        assert [m["content"] for m in history]==["测试消息","测试回复"]
        source=history[-1]["model_source"]
        assert source["provider"]=="openai_compatible" and source["model_name"]=="fake-model"
        assert source["input_tokens"]==20 and source["output_tokens"]==5 and source["elapsed_ms"]>=0
        assert c.get(f"/api/v1/runs/{rid}").json()["turn_metrics"]==[source]
        assert "secret_ref" not in source
        usage=c.get("/api/v1/usage").json()
        assert usage["daily_reserved"]==25
        assert usage["input_tokens"]==20 and usage["output_tokens"]==5 and usage["cost"] is None
    with closing(sqlite3.connect(tmp_path/"data"/"cyberlife.sqlite3")) as db:
        assert "test-only-not-real" not in db.execute("SELECT model_snapshot_json FROM turns").fetchone()[0]


def test_probe_explicit_approval(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fake")
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.method=="GET" and req.url.path=="/v1/models" and req.content==b""
        return httpx.Response(200,json={"data":[{"id":"fake-model"},{"id":"another-model"}]})
    with client(tmp_path,handler) as c:
        model,_=configure(c)
        path="/api/v1/models/"+model["id"]+"/probe"
        assert c.post(path,json={"approved_revision":1}).status_code==409
        assert not calls
        result=c.post(path,json={"approved_revision":2})
        assert result.status_code==200
        assert result.json()["model_ids"]==["another-model","fake-model"]
        assert result.json()["configured_model_found"] is True
        assert len(calls)==1


@pytest.mark.parametrize("status,body,code",[
    (401,"","PROVIDER_AUTH"),(429,"","RATE_LIMITED"),
    (200,sse({"choices":[{"delta":{"content":"部分"},"finish_reason":None}]}),"PROVIDER_ERROR"),
    (200,sse({"choices":[{"delta":{"tool_calls":[{}]},"finish_reason":None}]},"[DONE]"),"PROVIDER_ERROR"),
])
def test_provider_failure(tmp_path,monkeypatch,status,body,code):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fake")
    with client(tmp_path,lambda _:httpx.Response(status,headers={"content-type":"text/event-stream"},text=body)) as c:
        model,cid=configure(c)
        rid=submit(c,cid,model).json()["run_id"]
        assert code in c.get(f"/api/v1/runs/{rid}/events").text
        assert len(c.get(f"/api/v1/conversations/{cid}/messages").json()["items"])==1


@pytest.mark.parametrize("url",["http://provider.example.com/v1","https://127.0.0.1/v1","https://10.0.0.1/v1","https://x.internal/v1","https://user:pass@provider.example.com/v1","https://provider.example.com/v1?key=x"])
def test_block_unsafe_urls(url):
    with pytest.raises(ValueError):
        normalize_url(url)


def test_v1_backup_and_migrate(tmp_path):
    # Fresh init creates a consistent v1 backup before v2. Restore that fixture
    # into a separate temporary directory and populate a v1 role before upgrade.
    first=Store(tmp_path/"first"/"data")
    first.close()
    backup=next((tmp_path/"first"/"backups").glob("schema-v1-*.sqlite3"))
    target=tmp_path/"restored"/"data"
    target.mkdir(parents=True)
    import shutil
    shutil.copyfile(backup,target/"cyberlife.sqlite3")
    with closing(sqlite3.connect(target/"cyberlife.sqlite3")) as db:
        db.execute("INSERT INTO characters VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("old-role","local","历史角色","","","","",MOCK,1,None,1,"now","now"))
        db.commit()
    upgraded=Store(target)
    assert upgraded.one("SELECT name FROM characters WHERE id='old-role'")=={"name":"历史角色"}
    assert upgraded.one("PRAGMA user_version")["user_version"]==46
    assert not upgraded.all("PRAGMA foreign_key_check")
    upgraded.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v1-*.sqlite3")))) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==1
        assert db.execute("SELECT name FROM characters").fetchone()[0]=="历史角色"
