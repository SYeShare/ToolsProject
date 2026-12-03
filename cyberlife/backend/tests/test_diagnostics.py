import json
from contextlib import closing
import sqlite3
import shutil
import httpx
from test_gateway import client,configure,draft,submit
from test_billing import response,result,set_price
from test_provider_compatibility import auth,local_client
from cyberlife.storage import Store

def test_archive_model_preserves_history_and_price(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","test-only")
    with client(tmp_path,lambda _:response({"prompt_tokens":20,"completion_tokens":5})) as c:
        m,cid=configure(c)
        set_price(c,m)
        assert result(c,submit(c,cid,m))["status"]=="completed"
        path="/api/v1/models/"+m["id"]
        assert c.request("DELETE",path,json={"expected_revision":m["revision"]}).json()["error"]["code"]=="MODEL_IN_USE"
        role=c.get("/api/v1/characters").json()["items"][0]
        assert c.patch("/api/v1/characters/"+role["id"],json={"expected_revision":role["revision"],"changed_fields":{"model_profile_id":"mock-default"}}).status_code==200
        assert c.request("DELETE",path,json={"expected_revision":1}).status_code==409
        assert c.request("DELETE",path,json={"expected_revision":m["revision"]}).json()["archived"]
        assert all(x["id"]!=m["id"] for x in c.get("/api/v1/models").json()["items"])
        assert c.patch(path,json={"expected_revision":m["revision"]+1,"config":draft(enabled=True)}).status_code==404
        history=c.get("/api/v1/conversations/"+cid+"/messages").json()["items"]
        assert history[-1]["model_source"]["model_name"]=="fake-model"
        assert history[-1]["model_source"]["estimated_cost"]=="0.000080000"
        assert c.get("/api/v1/billing/report?period=all").json()["all"][0]["cost"]=="0.000080000"
    with closing(sqlite3.connect(tmp_path/"data"/"cyberlife.sqlite3")) as db:
        assert db.execute("SELECT enabled,secret_ref,archived_at IS NOT NULL FROM model_profiles WHERE id=?",(m["id"],)).fetchone()==(0,"",1)
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]

def test_diagnostic_isolated_budgeted_and_archived(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","test-only")
    calls=[]
    def handler(req):
        calls.append(req)
        data=json.loads(req.content)
        assert req.url.path=="/v1/chat/completions" and data["max_tokens"]==128
        assert len(data["messages"])==2
        assert data["messages"][-1]["content"]=="请仅回复 OK，用于接口连通测试。"
        assert "test-only" not in req.content.decode()
        return response({"prompt_tokens":20,"completion_tokens":5})
    with client(tmp_path,handler) as c:
        auth(c)
        m=c.post("/api/v1/models",json=draft()).json()
        path="/api/v1/models/"+m["id"]
        assert c.post(path+"/chat-test",json={"approved_revision":1}).status_code==400
        m=c.patch(path,json={"expected_revision":1,"config":draft(enabled=True)}).json()
        set_price(c,m)
        assert c.post(path+"/chat-test",json={"approved_revision":1}).status_code==409
        assert c.patch("/api/v1/money-budgets/CNY",json={"expected_revision":0,"daily_nanos":0,"monthly_nanos":None}).status_code==200
        blocked=result(c,c.post(path+"/chat-test",json={"approved_revision":2}))
        assert blocked["error_code"]=="MONEY_BUDGET_EXCEEDED" and not calls
        assert c.patch("/api/v1/money-budgets/CNY",json={"expected_revision":1,"daily_nanos":None,"monthly_nanos":None}).status_code==200
        done=result(c,c.post(path+"/chat-test",json={"approved_revision":2}))
        assert done["status"]=="completed" and done["diagnostic"]["reply"]=="fixture"
        assert done["turn_metrics"][0]["estimated_cost"]=="0.000080000"
        assert len(calls)==1
        assert c.get("/api/v1/characters").json()["items"]==[]
        assert c.get("/api/v1/conversations").json()["items"]==[]
        assert c.request("DELETE",path,json={"expected_revision":2}).status_code==200

def test_provider_diagnostics_no_body_leak(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","test-only")
    replies=[httpx.Response(200,headers={"Content-Type":"text/html"},text="<html>SECRET_RESPONSE</html>"),httpx.Response(401,text="SECRET_RESPONSE"),httpx.Response(400,text="SECRET_RESPONSE")]
    with client(tmp_path,lambda _:replies.pop(0)) as c:
        auth(c)
        m=c.post("/api/v1/models",json=draft()).json()
        path="/api/v1/models/"+m["id"]
        first=c.post(path+"/probe",json={"approved_revision":1})
        assert first.status_code==502 and "HTTP 200" in first.text and "网页" in first.json()["error"]["message"]
        assert "/v1/models" in first.text and "SECRET_RESPONSE" not in first.text
        second=c.post(path+"/probe",json={"approved_revision":1})
        assert second.json()["error"]["code"]=="PROVIDER_AUTH" and "HTTP 401" in second.text
        c.patch(path,json={"expected_revision":1,"config":draft(enabled=True)})
        run=result(c,c.post(path+"/chat-test",json={"approved_revision":2}))
        assert run["error_code"]=="PROVIDER_ERROR" and "HTTP 400" in run["diagnostic"]["detail"]
        assert "SECRET_RESPONSE" not in json.dumps(run)

def test_info_tools_explicit_scoped_queries_and_limit(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY","test-search-only")
    calls=[]
    def handler(req):
        calls.append(req)
        assert "Authorization" not in req.headers
        if req.url.host=="geocoding-api.open-meteo.com":
            assert req.url.params["name"]=="常州"
            return httpx.Response(200,json={"results":[{"name":"常州","admin1":"江苏","country":"中国","latitude":31.8,"longitude":119.97}]})
        if req.url.host=="api.open-meteo.com":
            assert "X-Subscription-Token" not in req.headers
            return httpx.Response(200,json={"timezone":"Asia/Shanghai","current":{"time":"2026-11-28T17:00","temperature_2m":12,"apparent_temperature":10,"relative_humidity_2m":50,"weather_code":2,"wind_speed_10m":12,"precipitation":0}})
        assert req.url.host=="api.search.brave.com" and req.headers["X-Subscription-Token"]=="test-search-only"
        return httpx.Response(200,json={"web":{"results":[{"title":"<b>新闻</b>","description":"简介","url":"https://example.com/article"},{"title":"bad","url":"javascript:alert(1)"}]}})
    with client(tmp_path,handler) as c:
        assert c.post("/api/v1/info/geocode",json={"query":"常州","confirm":True}).status_code==401
        auth(c)
        assert c.post("/api/v1/info/geocode",json={"query":"常州","confirm":False}).status_code==400
        assert not calls
        places=c.post("/api/v1/info/geocode",json={"query":"常州","confirm":True}).json()["items"]
        assert places[0]["label"]=="常州 · 江苏 · 中国"
        w=c.post("/api/v1/info/weather",json={"latitude":31.8,"longitude":119.97,"confirm":True})
        assert w.status_code==200 and "12°C" in w.json()["text"] and "Open-Meteo" in w.text
        for _ in range(5):
            r=c.post("/api/v1/info/search",json={"query":"公开新闻","confirm":True})
            assert r.status_code==200 and len(r.json()["items"])==1 and r.json()["items"][0]["title"]=="新闻"
            assert "test-search-only" not in r.text
        assert c.post("/api/v1/info/search",json={"query":"公开新闻","confirm":True}).status_code==429
        assert len(calls)==7
        assert c.get("/api/v1/usage").json()["daily_reserved"]==0
    with closing(sqlite3.connect(tmp_path/"data"/"cyberlife.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM info_calls").fetchone()[0]==7

def test_v12_backup_migration(tmp_path):
    db=Store(tmp_path/"one"/"data");db.close()
    old=next((tmp_path/"one"/"backups").glob("schema-v12-*.sqlite3"))
    target=tmp_path/"two"/"data";target.mkdir(parents=True)
    shutil.copyfile(old,target/"cyberlife.sqlite3")
    db=Store(target)
    assert db.one("PRAGMA user_version")["user_version"]==36
    assert not db.all("PRAGMA foreign_key_check")
    assert db.one("SELECT archived_at FROM model_profiles WHERE id='mock-default'")["archived_at"] is None
    db.close()
