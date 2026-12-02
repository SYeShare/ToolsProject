import base64
import json
import shutil
import sqlite3
from contextlib import closing
from uuid import uuid4
import httpx
import pytest
from cyberlife.image_assets import encode_png,decode_png
from cyberlife.maintenance import backup_database,restore_database
from test_gateway import client
from test_media import auth
from test_image_generation import generate,enable
from test_local import client as local_client

P="/api/v1/media/image-generation"
ENV="CYBERLIFE_IMAGE_GENERATION_KEY"
LIVE="openai_compatible"
def png():
    return encode_png(1024,1024,bytes([33,67,121,255])*1024*1024)
def configure(c,**changes):
    s=c.get(P+"/live-settings").json()
    b={"enabled":True,"base_url":"https://images.example.com/v1","model":"fixture-image-model","daily_limit":2,"unit_micros":30000,"daily_micros":60000,"monthly_micros":90000,"expected_revision":s["revision"],"confirm":True,**changes}
    return c.patch(P+"/live-settings",json=b)
def preview(c,prompt="测试图",key=None):
    return c.post(P+"/preview",json={"provider":LIVE,"size":1024,"prompt":prompt,"client_key":key or str(uuid4())})
def submit(c,token,prompt="测试图"):
    return c.post(P+"/jobs",json={"provider":LIVE,"size":1024,"prompt":prompt,"approval_token":token})
def token(c):
    r=preview(c);assert r.status_code==200,r.text
    return r.json()["approval_token"]

def test_live_generation_exact_payload_and_asset(tmp_path,monkeypatch):
    monkeypatch.setenv(ENV,"fixture-image-key")
    calls=[]
    image=png()
    def handler(req):
        assert req.url.path=="/v1/images/generations"
        assert req.headers["Authorization"]=="Bearer fixture-image-key"
        calls.append(json.loads(req.content))
        return httpx.Response(200,json={"data":[{"b64_json":base64.b64encode(image).decode()}]})
    with client(tmp_path,handler) as c:
        auth(c)
        assert not c.get(P+"/live-settings").json()["enabled"]
        assert preview(c).status_code==403
        assert configure(c,confirm=False).status_code==403
        assert configure(c,base_url="http://127.0.0.1/v1").status_code==400
        assert configure(c,unit_micros=0).status_code==400
        assert configure(c).status_code==200
        p=preview(c).json()
        assert p["estimated_micros"]==30000 and p["external_cost"] and not p["cost_known"]
        assert p["endpoint"]=="https://images.example.com/v1/images/generations"
        assert "fixture-image-key" not in json.dumps(p) and not calls
        t=p["approval_token"]
        assert submit(c,t,"changed").status_code==403
        r=submit(c,t);assert r.status_code==200,r.text
        j=r.json()
        assert j["state"]=="completed",j
        assert calls==[{"model":"fixture-image-model","prompt":"测试图","n":1,"size":"1024x1024","quality":"low","output_format":"png"}]
        assert submit(c,t).json()["id"]==j["id"] and len(calls)==1
        assert c.get(P+"/settings").json()["used"]==0
        s=c.get(P+"/live-settings").json()
        assert s["used"]==1 and s["daily_reserved_micros"]==30000 and s["monthly_reserved_micros"]==30000
        assert c.get("/api/v1/media/images").json()["items"]==[]
        assert decode_png(c.get(P+"/jobs/"+j["id"]+"/preview").content)[:2]==(1024,1024)
        saved=c.post(P+"/jobs/"+j["id"]+"/save",json={"confirm":True})
        assert saved.status_code==200,saved.text
        aid=saved.json()["asset_id"]
        a=c.get("/api/v1/media/images").json()["items"][0]
        assert a["id"]==aid and a["generation_provider"]==LIVE
        assert c.get("/api/v1/media/images/"+aid+"/original").content==image
        assert "测试图" not in c.get(P+"/jobs").text
    backup=backup_database(tmp_path)
    restore_database(tmp_path,backup)
    with client(tmp_path,handler) as c:
        auth(c)
        assert not c.get(P+"/live-settings").json()["enabled"]
        assert c.get(P+"/live-settings").json()["daily_reserved_micros"]==30000
        assert c.get("/api/v1/media/images/"+aid+"/original").content==image
        assert len(calls)==1

def test_live_generation_bad_response_retains_budget(tmp_path,monkeypatch):
    monkeypatch.setenv(ENV,"fixture-image-key")
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(200,json={"data":[{"url":"https://images.example.com/untrusted.png"}]})
    with client(tmp_path,handler) as c:
        auth(c);assert configure(c,daily_limit=5,daily_micros=30000).status_code==200
        t=token(c);j=submit(c,t).json()
        assert j["state"]=="unknown" and j["error_code"]=="ASSET_INVALID" and not j["preview_available"]
        assert len(calls)==1 and submit(c,t).json()["id"]==j["id"] and len(calls)==1
        assert c.get(P+"/live-settings").json()["daily_reserved_micros"]==30000
        assert preview(c).status_code==429
        assert c.get("/api/v1/media/images").json()["items"]==[]

def test_live_generation_credential_and_config_revocation(tmp_path,monkeypatch):
    monkeypatch.delenv(ENV,raising=False)
    calls=[]
    with client(tmp_path,lambda r:(calls.append(r) or httpx.Response(500))) as c:
        auth(c)
        assert configure(c).status_code==403
        monkeypatch.setenv(ENV,"fixture-image-key")
        assert configure(c).status_code==200
        t=token(c)
        monkeypatch.setenv(ENV,"changed-fixture-key")
        assert submit(c,t).status_code==403
        t=token(c)
        assert configure(c,unit_micros=40000).status_code==200
        assert submit(c,t).status_code==403
        t=token(c)
        s=c.get("/api/v1/money-budgets").json()
        items=s if isinstance(s,list) else s["items"]
        usd=next((x for x in items if x["currency"]=="USD"),{"revision":0})
        r=c.patch("/api/v1/money-budgets/USD",json={"expected_revision":usd["revision"],"daily_nanos":1000000000,"monthly_nanos":None})
        assert r.status_code==200,r.text
        assert submit(c,t).status_code==429 and preview(c).status_code==429
        assert not calls and c.get(P+"/jobs").json()["items"]==[]

def test_live_generation_month_limit_and_http_failure(tmp_path,monkeypatch):
    monkeypatch.setenv(ENV,"fixture-image-key")
    calls=[]
    with client(tmp_path,lambda r:(calls.append(r) or httpx.Response(429))) as c:
        auth(c);assert configure(c,monthly_micros=30000).status_code==200
        j=submit(c,token(c)).json()
        assert j["state"]=="unknown" and j["error_code"]=="PROVIDER_ERROR"
        assert preview(c).status_code==429 and len(calls)==1
        assert c.get(P+"/live-settings").json()["monthly_reserved_micros"]==30000

def test_populated_v26_migration(tmp_path):
    # Use the actual v26 migration snapshot and insert a valid pre-v27 record.
    with local_client(tmp_path/"new") as c:auth(c)
    old,=list((tmp_path/"new"/"backups").glob("schema-v26-*.sqlite3"))
    target=tmp_path/"legacy"/"data";target.mkdir(parents=True)
    shutil.copy2(old,target/"cyberlife.sqlite3")
    data=encode_png(256,256,b"\x00\x00\x00\xff"*256*256)
    import hashlib
    jid=str(uuid4());stamp="2026-12-01T00:00:00Z"
    with closing(sqlite3.connect(target/"cyberlife.sqlite3")) as db:
        db.execute("INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,preview_png,sha256) VALUES(?,?,?,?,?,?,'completed',?,?,?,?,?)",(jid,"local",str(uuid4()),"a"*64,256,3,stamp[:10],stamp,stamp,data,hashlib.sha256(data).hexdigest()))
        db.commit()
    with local_client(tmp_path/"legacy") as c:
        auth(c);j=c.get(P+"/jobs").json()["items"][0]
        assert j["id"]==jid and j["provider"]=="mock" and j["model"]=="mock-pattern-v1"
        assert c.get(P+"/jobs/"+jid+"/preview").content==data
        assert not c.get(P+"/live-settings").json()["enabled"]
