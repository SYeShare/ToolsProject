import asyncio
import socket
import ssl
from contextlib import closing
import sqlite3
import shutil
import httpx
import pytest
from test_gateway import client
from test_provider_compatibility import auth
from cyberlife.storage import Store
from cyberlife.service import Problem
from cyberlife import info_tools as info

def weather_response():
    return httpx.Response(200,json={"timezone":"Asia/Shanghai","current":{"time":"2026-11-28T17:00","temperature_2m":12,"apparent_temperature":10,"relative_humidity_2m":50,"weather_code":2,"wind_speed_10m":12,"precipitation":0}})

def test_weather_retry_cache_and_test_bypass(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.host=="api.open-meteo.com"
        if len(calls)==1:
            raise httpx.ConnectTimeout("private details",request=req)
        return weather_response()
    with client(tmp_path,handler) as c:
        auth(c)
        body={"latitude":31.81,"longitude":119.97,"confirm":True}
        r=c.post("/api/v1/info/weather",json=body)
        assert r.status_code==200,r.text
        assert r.json()["cached"] is False and len(calls)==2
        again=c.post("/api/v1/info/weather",json=body).json()
        assert again["cached"] is True and again["retrieved_at"]==r.json()["retrieved_at"]
        assert len(calls)==2
        assert c.post("/api/v1/info/test",json={"service":"weather","confirm":True}).json()["ok"]
        assert len(calls)==3
        c.patch("/api/v1/info/settings",json={"mode":"direct","expected_revision":0,"confirm":True})
        assert not c.post("/api/v1/info/weather",json=body).json()["cached"]
        assert len(calls)==4
    with closing(sqlite3.connect(tmp_path/"data"/"cyberlife.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM info_calls").fetchone()[0]==4

def test_proxy_configuration_and_persistence(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(info,"getproxies",lambda:{"https":"http://127.0.0.1:7890"})
    monkeypatch.setattr(info,"proxy_bypass",lambda _:False)
    with client(tmp_path,lambda r:(calls.append(r) or weather_response())) as c:
        assert c.get("/api/v1/info/settings").status_code==401
        auth(c)
        path="/api/v1/info/settings"
        assert c.get(path).json()=={"mode":"direct","proxy":"","revision":0}
        body={"mode":"manual","expected_revision":0,"confirm":True}
        for url in ("http://example.com:7890","http://user:secret@127.0.0.1:7890","socks5://127.0.0.1:7890","http://127.0.0.1:7890/foo"):
            assert c.patch(path,json={**body,"proxy":url}).status_code==400
        assert c.patch(path,json={**body,"proxy":"http://localhost:7890","confirm":False}).status_code==400
        assert c.patch(path,json={**body,"proxy":"http://localhost:7890"}).json()["proxy"]=="http://127.0.0.1:7890"
        assert c.patch(path,json={**body,"proxy":"http://localhost:7890"}).status_code==409
        assert not calls
        assert c.patch(path,json={"mode":"system","expected_revision":1,"confirm":True}).json()["mode"]=="system"
        assert c.post("/api/v1/info/test",json={"service":"weather","confirm":True}).json()["ok"]
        assert len(calls)==1
        monkeypatch.setattr(info,"proxy_bypass",lambda _:True)
        r=c.post("/api/v1/info/test",json={"service":"weather","confirm":True})
        assert r.json()["error"]["code"]=="INFO_PROXY_REQUIRED" and len(calls)==1
    with client(tmp_path,lambda _:weather_response()) as c:
        auth(c)
        assert c.get(path).json()=={"mode":"system","proxy":"","revision":2}

def test_weather_timeout_tls_and_search_no_retry(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY","fixture")
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        if len(calls)==3:
            raise httpx.ConnectError("sensitive",request=req) from ssl.SSLCertVerificationError("secret")
        raise httpx.ReadTimeout("secret",request=req)
    with client(tmp_path,handler) as c:
        auth(c)
        body={"latitude":31.81,"longitude":119.97,"confirm":True}
        r=c.post("/api/v1/info/weather",json=body)
        assert r.status_code==504 and "响应读取超时" in r.text and "api.open-meteo.com" in r.text and "secret" not in r.text
        assert len(calls)==2
        r=c.post("/api/v1/info/weather",json=body)
        assert r.json()["error"]["code"]=="INFO_TLS_ERROR" and len(calls)==3
        r=c.post("/api/v1/info/search",json={"query":"weather","confirm":True})
        assert r.status_code==504 and len(calls)==4

def test_public_addresses_and_direct_multi_ip(tmp_path,monkeypatch):
    async def run():
        loop=asyncio.get_running_loop()
        async def resolver(*a,**k):
            return [(socket.AF_INET6,0,0,"",("2606:4700:4700::1111",443,0,0)),(socket.AF_INET,0,0,"",("1.1.1.1",443)),(socket.AF_INET,0,0,"",("8.8.8.8",443))]
        monkeypatch.setattr(loop,"getaddrinfo",resolver)
        assert await info.public_addresses("api.open-meteo.com")==["1.1.1.1","8.8.8.8","2606:4700:4700::1111"]
        async def bad(*a,**k):
            return [(socket.AF_INET,0,0,"",("127.0.0.1",443))]
        monkeypatch.setattr(loop,"getaddrinfo",bad)
        with pytest.raises(Problem) as err:
            await info.public_addresses("api.open-meteo.com")
        assert err.value.code=="ENDPOINT_BLOCKED"
        monkeypatch.setattr(loop,"getaddrinfo",resolver)
        store=Store(tmp_path/"data")
        from cyberlife.config import Settings
        from cyberlife.service import ChatService
        svc=ChatService(store,Settings(tmp_path))
        calls=[]
        original=httpx.AsyncClient
        def handler(req):
            calls.append(req.url.host)
            assert req.headers["Host"]=="api.open-meteo.com"
            assert req.extensions["sni_hostname"]=="api.open-meteo.com"
            if len(calls)==1:
                raise httpx.ConnectTimeout("fixture",request=req)
            return weather_response()
        def factory(**kwargs):
            assert kwargs["proxy"] is None and kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
            kwargs["transport"]=httpx.MockTransport(handler)
            return original(**kwargs)
        monkeypatch.setattr(info.httpx,"AsyncClient",factory)
        try:
            assert (await info.InfoTools(svc).weather(31.81,119.97))["cached"] is False
            assert calls==["1.1.1.1","8.8.8.8"]
        finally:
            store.close()
    asyncio.run(run())

def test_v13_migration(tmp_path):
    db=Store(tmp_path/"old"/"data");db.close()
    backup=next((tmp_path/"old"/"backups").glob("schema-v13-*.sqlite3"))
    target=tmp_path/"new"/"data";target.mkdir(parents=True)
    shutil.copyfile(backup,target/"cyberlife.sqlite3")
    db=Store(target)
    assert db.one("PRAGMA user_version")["user_version"]==46
    assert db.one("SELECT mode,proxy,revision FROM info_network")=={"mode":"direct","proxy":"","revision":0}
    assert not db.all("PRAGMA foreign_key_check")
    db.close()


def test_weather_proxy_diagnosis_without_requests(tmp_path,monkeypatch):
    requests=[]
    monkeypatch.setattr(info,"getproxies",lambda:{})
    with client(tmp_path,lambda req:requests.append(req)) as c:
        auth(c)
        def status():
            return c.get("/api/v1/info/status").json()["weather_proxy_issue"]
        assert status() is None
        assert c.patch("/api/v1/info/settings",json=dict(mode="system",confirm=True,expected_revision=0)).is_success
        assert status()=="INFO_PROXY_REQUIRED"
        monkeypatch.setattr(info,"getproxies",lambda:{"https":"http://127.0.0.1:7890"})
        monkeypatch.setattr(info,"proxy_bypass",lambda host:host=="api.open-meteo.com")
        assert status()=="INFO_PROXY_REQUIRED"
        monkeypatch.setattr(info,"proxy_bypass",lambda host:False)
        assert status() is None and not requests


def test_official_tool_tun_only(tmp_path,monkeypatch):
    from cyberlife.config import Settings
    from cyberlife.service import ChatService
    async def run():
        addresses=["198.18.1.233"]
        async def resolver(*a,**k):
            return [(socket.AF_INET,0,0,"",(ip,443)) for ip in addresses]
        monkeypatch.setattr(asyncio.get_running_loop(),"getaddrinfo",resolver)
        host="api.deepseek.com"
        for name,official in [(host,False),("api.search.brave.com",True)]:
            with pytest.raises(Problem):
                await info.public_addresses(name,official_tool=official)
        original=httpx.AsyncClient
        paths=[]
        def handler(req):
            assert req.url.host==addresses[0] and req.method=="POST"
            assert req.headers["Host"]==req.extensions["sni_hostname"]==host
            paths.append(req.url.path)
            return httpx.Response(200,json={"ok":True})
        def factory(**kwargs):
            assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
            kwargs["transport"]=httpx.MockTransport(handler)
            return original(**kwargs)
        monkeypatch.setattr(info.httpx,"AsyncClient",factory)
        with closing(Store(tmp_path/"data")) as store:
            tools=info.InfoTools(ChatService(store,Settings(tmp_path)))
            monkeypatch.setattr(tools,"provider",lambda:"deepseek")
            for path in sorted(info.DEEPSEEK_PATHS):
                await tools.get(host,path,None,"search",json_body={})
            assert paths==sorted(info.DEEPSEEK_PATHS)
            addresses.append("127.0.0.1")
            with pytest.raises(Problem) as err:
                await tools.get(host,path,None,"search",json_body={})
            assert err.value.code=="ENDPOINT_BLOCKED" and len(paths)==2
    asyncio.run(run())


@pytest.mark.parametrize("status",[401,403,503])
def test_search_access_denied(tmp_path,status,monkeypatch):
    from cyberlife.config import Settings
    from cyberlife.service import ChatService
    with closing(Store(tmp_path/"data")) as store:
        tools=info.InfoTools(ChatService(store,Settings(tmp_path)))
        tools.transport=httpx.MockTransport(lambda req:httpx.Response(status))
        monkeypatch.setattr(tools,"provider",lambda:"deepseek")
        with pytest.raises(Problem) as err:
            asyncio.run(tools.get("api.deepseek.com","/v1/tools/search",None,"search",json_body={}))
        assert err.value.code==("INFO_ACCESS_DENIED" if status in (401,403) else "INFO_PROVIDER_ERROR")
