import json
import httpx
import pytest
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.gateway import OpenAICompatible
from cyberlife.main import create_app
from test_provider_compatibility import auth

def client(root, handler, **kwargs):
    return TestClient(create_app(Settings(root, **kwargs), gateway=OpenAICompatible(httpx.MockTransport(handler))), base_url="http://127.0.0.1:8765")

def test_tavily_provider_and_quota(tmp_path, monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_TAVILY_KEY", "mock-tavily")
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY", "mock-brave")
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.host=="api.tavily.com" and req.url.path=="/search" and req.method=="POST"
        assert req.headers["Authorization"]=="Bearer mock-tavily"
        assert "X-Subscription-Token" not in req.headers
        body=json.loads(req.content)
        assert body["query"]=="public query" and body["max_results"]==5 and body["include_raw_content"] is False
        return httpx.Response(200,json={"results":[{"title":"<b>Example</b>","url":"https://example.com/","content":"summary"},{"title":"bad","url":"javascript:alert(1)","content":"bad"}]})
    with client(tmp_path,handler,search_provider="tavily",daily_search_limit=1,daily_weather_limit=0) as c:
        assert c.get("/api/v1/info/status").status_code==401
        auth(c)
        status=c.get("/api/v1/info/status").json()
        assert status["provider"]=="tavily" and status["used"]["search"]==0 and "mock-tavily" not in json.dumps(status)
        body={"query":"public query","confirm":True}
        assert c.post("/api/v1/info/search",json=body).status_code==403
        assert not calls
        body["expected_provider"]="tavily"
        result=c.post("/api/v1/info/search",json=body)
        assert result.status_code==200, result.text
        assert result.json()["items"]==[{"title":"Example","url":"https://example.com/","description":"summary"}]
        assert c.post("/api/v1/info/search",json=body).status_code==429
        assert c.post("/api/v1/info/geocode",json={"query":"test","confirm":True}).status_code==429
        assert c.get("/api/v1/info/status").json()["used"]["search"]==1
    assert len(calls)==1

def test_off_and_missing_key(tmp_path,monkeypatch):
    monkeypatch.delenv("CYBERLIFE_SEARCH_TAVILY_KEY",raising=False)
    def forbidden(req):
        pytest.fail("unexpected network")
    body={"query":"public query","confirm":True,"expected_provider":"tavily"}
    with client(tmp_path,forbidden,search_provider="off") as c:
        auth(c)
        assert c.post("/api/v1/info/search",json=body).json()["error"]["code"]=="SEARCH_DISABLED"
    with client(tmp_path,forbidden,search_provider="tavily") as c:
        auth(c)
        assert c.post("/api/v1/info/search",json=body).json()["error"]["code"]=="SEARCH_KEY_REQUIRED"
        assert c.get("/api/v1/info/status").json()["used"]["search"]==0

def test_settings_limits(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_HOME",str(tmp_path))
    p=tmp_path/"config.toml"
    p.write_text('[info]\nsearch_provider="tavily"\ndaily_search_limit=0\ndaily_weather_limit=1000\n',encoding="utf-8")
    s=Settings.load()
    assert (s.search_provider,s.daily_search_limit,s.daily_weather_limit)==("tavily",0,1000)
    for content in ('search_provider="unknown"','daily_search_limit=-1','daily_search_limit=true','daily_weather_limit=1001'):
        p.write_text("[info]\n"+content,encoding="utf-8")
        with pytest.raises(ValueError):
            Settings.load()


def test_deepseek_search_fetch_shared_quota(tmp_path, monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-deepseek")
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.host=="api.deepseek.com" and req.method=="POST"
        assert req.headers["Authorization"]=="Bearer mock-deepseek"
        body=json.loads(req.content)
        if req.url.path=="/v1/tools/search":
            assert body=={"query":"Qt public release","count":5,"need_content":False}
            return httpx.Response(200,json={"results":[{"title":"Qt","url":"https://example.com/qt","snippet":"public summary","content":"must not include"}]})
        assert req.url.path=="/v1/tools/fetch"
        assert body=={"url":"https://example.com/qt"}
        return httpx.Response(200,json={"title":"Qt","content":"A"*4500})
    with client(tmp_path,handler,search_provider="deepseek",deepseek_fetch_enabled=True,daily_search_limit=2) as c:
        auth(c)
        status=c.get("/api/v1/info/status").json()
        assert status["fetch_enabled"] is True and status["search_max_chars"]==128
        assert "mock-deepseek" not in json.dumps(status)
        search={"query":"Qt public release","confirm":True,"expected_provider":"deepseek"}
        assert c.post("/api/v1/info/search",json={**search,"query":"a"*129}).status_code==400
        assert c.post("/api/v1/info/search",json={**search,"expected_provider":"brave"}).status_code==403
        fetch={"url":"https://example.com/qt","confirm":True,"expected_provider":"deepseek"}
        for url in ("http://example.com","https://127.0.0.1/a","https://[::1]/","https://user:pass@example.com","https://example.com/?token=secret","https://example.com:8443/a","https://server.internal/a","https://example.com/#secret"):
            assert c.post("/api/v1/info/fetch",json={**fetch,"url":url}).status_code==400,url
        assert c.post("/api/v1/info/fetch",json={**fetch,"confirm":False}).status_code==400
        assert not calls
        response=c.post("/api/v1/info/search",json=search)
        assert response.status_code==200,response.text
        assert response.json()["items"]==[{"title":"Qt","url":"https://example.com/qt","description":"public summary"}]
        result=c.post("/api/v1/info/fetch",json=fetch)
        assert result.status_code==200,result.text
        assert result.json()["truncated"] is True and len(result.json()["text"])==4000
        assert c.post("/api/v1/info/fetch",json=fetch).status_code==429
        assert c.get("/api/v1/info/status").json()["used"]["search"]==2
    assert len(calls)==2

def test_deepseek_fetch_default_off_and_missing_key(tmp_path,monkeypatch):
    monkeypatch.delenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY",raising=False)
    def forbidden(req): pytest.fail("unexpected outbound request")
    body={"url":"https://example.com/article","confirm":True,"expected_provider":"deepseek"}
    with client(tmp_path,forbidden,search_provider="deepseek") as c:
        auth(c)
        assert c.post("/api/v1/info/fetch",json=body).status_code==403
        assert c.post("/api/v1/info/search",json={"query":"public query","confirm":True,"expected_provider":"deepseek"}).json()["error"]["code"]=="SEARCH_KEY_REQUIRED"
        assert c.get("/api/v1/info/status").json()["used"]["search"]==0
    with client(tmp_path,forbidden,search_provider="deepseek",deepseek_fetch_enabled=True) as c:
        auth(c)
        assert c.post("/api/v1/info/fetch",json=body).json()["error"]["code"]=="SEARCH_KEY_REQUIRED"
        assert c.get("/api/v1/info/status").json()["used"]["search"]==0

def test_deepseek_search_malformed_no_retry(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","fixture")
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(200,json={"unexpected":[]})
    with client(tmp_path,handler,search_provider="deepseek") as c:
        auth(c)
        assert c.post("/api/v1/info/search",json={"query":"public query","confirm":True,"expected_provider":"deepseek"}).status_code==502
        assert c.get("/api/v1/info/status").json()["used"]["search"]==1
    assert len(calls)==1
