import asyncio
import json
import os
import socket
import sqlite3
import shutil
from contextlib import closing
import httpx
import pytest
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.gateway import OpenAICompatible, GatewayError, normalize_lan_url
from cyberlife.main import create_app
from cyberlife.storage import Store
from test_gateway import draft, sse, submit

def local_client(tmp_path,handler,lan=()):
    return TestClient(create_app(Settings(tmp_path,trusted_lan_base_urls=lan),gateway=OpenAICompatible(httpx.MockTransport(handler))),base_url="http://127.0.0.1:8765")

def auth(c):
    c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]

def test_presets_and_unselected_model(tmp_path):
    with local_client(tmp_path,lambda _:pytest.fail("unexpected call")) as c:
        assert c.get("/api/v1/model-presets").status_code==401
        auth(c)
        presets=c.get("/api/v1/model-presets").json()
        assert {x["id"] for x in presets["items"]}=={"deepseek","longcat","teamorouter","openrouter"}
        assert not presets["trusted_lan_base_urls"]
        cfg=draft(model_name="",secret_ref="")
        model=c.post("/api/v1/models",json=cfg).json()
        assert model["enabled"]==0 and model["model_name"]==""
        assert c.patch("/api/v1/models/"+model["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).status_code==400

@pytest.mark.parametrize("url",["http://127.0.0.1:3000/v1","http://169.254.169.254:80/v1","http://8.8.8.8:3000/v1","http://10.0.0.8/v1","http://10.0.0.8:3000/keys","http://10.0.0.8:3000/v1/../other","http://10.0.0.8:3000/v1?q=x","http://u:p@10.0.0.8:3000/v1","http://server.local:3000/v1"])
def test_lan_invalid(url):
    with pytest.raises(ValueError):
        normalize_lan_url(url)

def test_lan_exact_allowlist_and_no_redirect(tmp_path):
    base="http://10.0.0.8:3000/v1"
    calls=[]
    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(302,headers={"location":"http://10.0.0.9:3000/secret"})
    with local_client(tmp_path,handler,(base,)) as c:
        auth(c)
        for url in ("http://10.0.0.8:3001/v1","http://10.0.0.8:3000/other","http://10.0.0.9:3000/v1"):
            assert c.post("/api/v1/models",json=draft(base_url=url,secret_ref="")).json()["error"]["code"]=="ENDPOINT_BLOCKED"
        model=c.post("/api/v1/models",json=draft(base_url=base+"/",secret_ref="")).json()
        assert model["base_url"]==base
        assert not calls
        result=c.post("/api/v1/models/"+model["id"]+"/probe",json={"approved_revision":1})
        assert result.status_code==502
        assert calls==[base+"/models"]
    with local_client(tmp_path,handler) as c:
        auth(c)
        result=c.post("/api/v1/models/"+model["id"]+"/probe",json={"approved_revision":1})
        assert result.json()["error"]["code"]=="ENDPOINT_BLOCKED"
        assert len(calls)==1

def test_public_address_pinned_and_private_dns_blocked(monkeypatch):
    import cyberlife.gateway as g
    async def public(*args,**kwargs):
        return [(socket.AF_INET,socket.SOCK_STREAM,6,"",("8.8.8.8",443))]
    async def mixed(*args,**kwargs):
        return [(socket.AF_INET,socket.SOCK_STREAM,6,"",("8.8.8.8",443)),(socket.AF_INET,socket.SOCK_STREAM,6,"",("10.0.0.8",443))]
    async def run():
        loop=asyncio.get_running_loop()
        monkeypatch.setattr(loop,"getaddrinfo",public)
        gateway=OpenAICompatible()
        url,headers,extensions=await gateway.endpoint({"base_url":"https://api.example.com/v1","secret_ref":""})
        assert url=="https://8.8.8.8/v1" and headers["Host"]=="api.example.com" and extensions["sni_hostname"]=="api.example.com"
        monkeypatch.setattr(loop,"getaddrinfo",mixed)
        with pytest.raises(GatewayError,match="ENDPOINT_BLOCKED"):
            await gateway.endpoint({"base_url":"https://api.example.com/v1","secret_ref":""})
    asyncio.run(run())

def test_provider_optional_usage_and_models_unsupported(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.method)
        if req.method=="GET":
            return httpx.Response(404)
        body=json.loads(req.content)
        assert "stream_options" not in body
        return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(
            {"choices":[{"delta":{"content":"回复"},"finish_reason":None}]},
            {"choices":[{"delta":{},"finish_reason":"stop"}]},"[DONE]"))
    with local_client(tmp_path,handler) as c:
        auth(c)
        cfg=draft(secret_ref="",include_usage=False)
        m=c.post("/api/v1/models",json=cfg).json()
        result=c.post("/api/v1/models/"+m["id"]+"/probe",json={"approved_revision":1})
        assert result.json()["error"]["code"]=="MODELS_UNSUPPORTED"
        m=c.patch("/api/v1/models/"+m["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
        r=c.post("/api/v1/characters",json={"name":"测试","model_profile_id":m["id"]}).json()
        cid=c.post("/api/v1/conversations",json={"title":"测试","member_ids":[r["id"]]}).json()["id"]
        rid=submit(c,cid,m).json()["run_id"]
        assert "run.completed" in c.get("/api/v1/runs/"+rid+"/events").text
        assert c.get("/api/v1/usage").json()["reported_count"]==0
        assert calls==["GET","POST"]

@pytest.mark.skipif(os.name!="nt",reason="DPAPI requires Windows")
def test_dpapi_storage_revision_and_request(tmp_path):
    fake="unit-test-credential-not-real"
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.headers["authorization"]=="Bearer "+fake
        return httpx.Response(200,json={"data":[{"id":"fake-model"}]})
    with local_client(tmp_path,handler) as c:
        auth(c)
        cfg=draft(secret_ref="")
        m=c.post("/api/v1/models",json=cfg).json()
        mid=m["id"];root="/api/v1/models/"+mid
        result=c.post(root+"/credential",json={"expected_revision":1,"key":fake})
        assert result.status_code==200,result.text
        m=result.json()
        assert m["secret_source"]=="dpapi" and m["revision"]==2 and m["enabled"]==0
        assert fake not in result.text and fake not in c.get("/api/v1/models").text
        assert not calls
        assert c.post(root+"/probe",json={"approved_revision":1}).status_code==409
        assert c.patch(root,json={"expected_revision":2,"config":{**cfg,"base_url":"https://other.example.com/v1"}}).status_code==400
        assert c.post(root+"/probe",json={"approved_revision":2}).status_code==200
        assert len(calls)==1
        with closing(sqlite3.connect(tmp_path/"data"/"cyberlife.sqlite3")) as db:
            ciphertext=db.execute("SELECT ciphertext FROM model_credentials WHERE model_id=?",(mid,)).fetchone()[0]
            assert isinstance(ciphertext,bytes) and fake.encode() not in ciphertext
    with local_client(tmp_path,handler) as c:
        auth(c)
        assert c.post(root+"/probe",json={"approved_revision":2}).status_code==200
        assert c.request("DELETE",root+"/credential",json={"expected_revision":1}).status_code==409
        result=c.request("DELETE",root+"/credential",json={"expected_revision":2})
        assert result.json()["credential_status"]=="none" and result.json()["revision"]==3
        assert not result.json()["enabled"]

def test_v5_backup_model_migration(tmp_path):
    store=Store(tmp_path/"old"/"data");store.close()
    fixture=next((tmp_path/"old"/"backups").glob("schema-v5-*.sqlite3"))
    target=tmp_path/"new"/"data";target.mkdir(parents=True)
    shutil.copyfile(fixture,target/"cyberlife.sqlite3")
    with closing(sqlite3.connect(target/"cyberlife.sqlite3")) as db:
        db.execute("INSERT INTO model_profiles(id,owner_id,label,provider,model_name,context_tokens,temperature,max_output_tokens,enabled,revision,base_url,secret_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",("old-profile","local","旧模型","openai_compatible","fake",32768,.7,1024,1,3,"https://api.example.com/v1",""))
        db.commit()
    db=Store(target)
    row=db.one("SELECT * FROM model_profiles WHERE id='old-profile'")
    assert row["revision"]==3 and row["enabled"]==1 and row["include_usage"]==1 and row["secret_source"]=="env"
    assert db.one("PRAGMA user_version")["user_version"]==46
    assert not db.all("PRAGMA foreign_key_check")
    db.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v5-*.sqlite3")))) as backup:
        assert backup.execute("PRAGMA user_version").fetchone()[0]==5
        assert backup.execute("SELECT revision FROM model_profiles WHERE id='old-profile'").fetchone()[0]==3


@pytest.mark.skipif(os.name!="nt",reason="DPAPI requires Windows")
def test_edit_endpoint_and_replace_key_atomically(tmp_path):
    with local_client(tmp_path,lambda req:pytest.fail("editing must stay offline")) as c:
        auth(c)
        cfg=draft(secret_ref="")
        model=c.post("/api/v1/models",json=cfg).json()
        url="/api/v1/models/"+model["id"]
        assert c.post(url+"/credential",json={"expected_revision":1,"key":"mock-old"}).status_code==200
        changed={**cfg,"base_url":"https://other.example.com/v1","enabled":True,"temperature":0.75}
        patch={"config":changed,"expected_revision":2}
        assert c.patch(url,json={**patch,"new_key":"invalid key"}).status_code==400
        assert c.patch(url,json={**patch,"expected_revision":1,"clear_stored_key":True}).status_code==409
        saved=c.patch(url,json={**patch,"config":{**cfg,"label":"renamed"}}).json()
        assert saved["credential_status"]=="stored" and saved["base_url"]==cfg["base_url"]
        result=c.patch(url,json={**patch,"expected_revision":3,"new_key":"mock-new"})
        assert result.status_code==200 and "mock-new" not in result.text
        saved=result.json()
        assert saved["base_url"]==changed["base_url"] and saved["temperature"]==0.75
        assert saved["credential_status"]=="stored" and not saved["enabled"]
        cleared=c.patch(url,json={"config":cfg,"expected_revision":4,"clear_stored_key":True}).json()
        assert cleared["credential_status"]=="none" and not cleared["enabled"]


def test_deepseek_proxy_dns_only_official_model_endpoint(monkeypatch):
    async def run():
        async def resolve(*args,**kwargs):
            return [(socket.AF_INET,socket.SOCK_STREAM,6,"",("198.18.1.233",443))]
        monkeypatch.setattr(asyncio.get_running_loop(),"getaddrinfo",resolve)
        gateway=OpenAICompatible()
        for path in ("","/v1"):
            url,headers,ext=await gateway.endpoint(draft(base_url="https://api.deepseek.com"+path,secret_ref=""))
            assert url=="https://198.18.1.233"+path
            assert headers["Host"]==ext["sni_hostname"]=="api.deepseek.com"
        for domain in ("api.example.com","api.deepseek.com.example.com","api.deepseek.com/other"):
            with pytest.raises(GatewayError,match="ENDPOINT_BLOCKED"):
                await gateway.endpoint(draft(base_url="https://"+domain,secret_ref=""))
    asyncio.run(run())


@pytest.mark.skipif(os.name!="nt",reason="DPAPI requires Windows")
def test_model_path_change_keeps_key_and_enabled_state(tmp_path):
    def handler(request):
        assert request.headers["authorization"]=="Bearer fixture-only"
        return httpx.Response(200,json={"data":[]})
    with local_client(tmp_path,handler) as c:
        auth(c)
        cfg=draft(base_url="https://api.deepseek.com/v1",secret_ref="")
        root="/api/v1/models/"+c.post("/api/v1/models",json=cfg).json()["id"]
        rev=c.post(root+"/credential",json={"expected_revision":1,"key":"fixture-only"}).json()["revision"]
        for path in ("/v1","","/v1"):
            config={**cfg,"base_url":"https://api.deepseek.com"+path,"enabled":True}
            result=c.patch(root,json={"expected_revision":rev,"config":config}).json()
            assert result["credential_status"]=="stored" and result["enabled"]
            rev=result["revision"]
            assert c.post(root+"/probe",json={"approved_revision":rev}).status_code==200
