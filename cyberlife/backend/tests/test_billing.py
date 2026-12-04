import json
import shutil
from contextlib import closing
import sqlite3
import httpx
from cyberlife.storage import Store
from test_gateway import client,configure,draft,sse,submit
from test_provider_compatibility import local_client,auth

def result(c,r):
    assert r.status_code==202,r.text
    rid=r.json()["run_id"]
    c.get("/api/v1/runs/"+rid+"/events")
    return c.get("/api/v1/runs/"+rid).json()

def response(usage=None):
    records=[{"choices":[{"delta":{"content":"fixture"},"finish_reason":None}]},{"choices":[{"delta":{},"finish_reason":"stop"}]}]
    if usage is not None:
        records.append({"choices":[],"usage":usage})
    return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(*records,"[DONE]"))

def set_price(c,m,revision=0,currency="CNY",input_mills=2000,output_mills=8000,cache_mills=None):
    r=c.patch("/api/v1/models/"+m["id"]+"/price",json={"expected_revision":revision,"model_revision":m["revision"],"price":{"currency":currency,"input_mills":input_mills,"output_mills":output_mills,"cache_mills":cache_mills}})
    assert r.status_code==200,r.text
    return r.json()

def report(c):
    return c.get("/api/v1/billing/report?period=all&dimension=model").json()

def test_price_snapshot_cache_and_unknown(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fixture")
    responses=[{"prompt_tokens":100,"completion_tokens":20,"prompt_cache_hit_tokens":60,"prompt_cache_miss_tokens":40},{"prompt_tokens":100,"completion_tokens":20,"prompt_tokens_details":{"cached_tokens":60}},{"prompt_tokens":100,"completion_tokens":20},None]
    with client(tmp_path,lambda _:response(responses.pop(0))) as c:
        m,cid=configure(c)
        set_price(c,m,cache_mills=500)
        first=result(c,submit(c,cid,m))["turn_metrics"][0]
        assert first["estimated_cost"]=="0.000270000" and first["cached_tokens"]==60 and first["input_tokens"]==100
        set_price(c,m,1,input_mills=4000,cache_mills=1000)
        second=result(c,submit(c,cid,m))["turn_metrics"][0]
        assert second["estimated_cost"]=="0.000380000"
        third=result(c,submit(c,cid,m))["turn_metrics"][0]
        assert third["estimated_cost"] is None and third["input_tokens"]==100
        fourth=result(c,submit(c,cid,m))["turn_metrics"][0]
        assert fourth["estimated_cost"] is None and fourth["input_tokens"] is None
        stats=report(c)["all"][0]
        assert stats["cost"]=="0.000650000" and stats["known"]==2 and stats["unknown"]==2
        assert int(stats["reserved"].split(".")[1])>0
        assert c.get("/api/v1/usage").json()["cost"] is None
        assert c.get("/api/v1/usage").json()["estimated_costs"]==report(c)["today"]
        export=c.get("/api/v1/billing/export?period=all").json()["csv"]
        assert "缓存命中Token" in export and "0.000270000" in export and "fixture" not in export
        for dim in ("supplier","character","date"):
            assert c.get("/api/v1/billing/report?period=all&dimension="+dim).json()["groups"][0]["known"]==2
    with client(tmp_path,lambda _:response()) as c:
        auth(c)
        assert report(c)["all"][0]["cost"]=="0.000650000"

def test_budget_and_unpriced_requests_fail_closed(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fixture")
    calls=[]
    with client(tmp_path,lambda r:(calls.append(r) or response({"prompt_tokens":100,"completion_tokens":20}))) as c:
        m,cid=configure(c)
        body={"expected_revision":0,"daily_nanos":0,"monthly_nanos":None}
        assert c.patch("/api/v1/money-budgets/CNY",json=body).status_code==200
        assert result(c,submit(c,cid,m))["error_code"]=="PRICE_REQUIRED"
        set_price(c,m)
        assert result(c,submit(c,cid,m))["error_code"]=="MONEY_BUDGET_EXCEEDED"
        assert calls==[]
        assert c.patch("/api/v1/money-budgets/CNY",json={**body,"expected_revision":1,"daily_nanos":1000000000}).status_code==200
        assert result(c,submit(c,cid,m))["status"]=="completed"
        assert len(calls)==1
        assert c.patch("/api/v1/money-budgets/CNY",json={**body,"expected_revision":2,"daily_nanos":None,"monthly_nanos":1}).status_code==200
        assert result(c,submit(c,cid,m))["error_code"]=="MONEY_BUDGET_EXCEEDED"
        assert len(calls)==1

def test_backfill_preview_currency_and_target_change(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fixture")
    with client(tmp_path,lambda _:response({"prompt_tokens":100,"completion_tokens":20})) as c:
        m,cid=configure(c)
        assert result(c,submit(c,cid,m))["turn_metrics"][0]["estimated_cost"] is None
        set_price(c,m)
        path="/api/v1/models/"+m["id"]+"/price/backfill"
        body={"expected_revision":1,"model_revision":m["revision"],"confirm":False}
        p=c.post(path,json=body).json()
        assert p["count"]==1 and p["cost"]=="0.000360000"
        assert c.post(path,json={**body,"confirm":True,"preview_token":"0"*64}).status_code==409
        assert c.post(path,json={**body,"confirm":True,"preview_token":p["preview_token"]}).json()["count"]==1
        assert c.post(path,json=body).json()["count"]==0
        set_price(c,m,1,currency="USD")
        result(c,submit(c,cid,m))
        totals=report(c)["all"]
        assert [(x["currency"],x["cost"]) for x in totals]==[("CNY","0.000360000"),("USD","0.000360000")]
        changed=c.patch("/api/v1/models/"+m["id"],json={"expected_revision":m["revision"],"config":draft(model_name="different-model",enabled=True)}).json()
        assert changed["revision"]==m["revision"]+1
        assert c.get("/api/v1/models/"+m["id"]+"/price").json()["price"] is None
        assert report(c)["all"]==totals

def test_lan_management_revocation_and_restart(tmp_path):
    base="http://10.0.0.8:3000/v1"
    with local_client(tmp_path,lambda _: (_ for _ in ()).throw(AssertionError("unexpected request")),(base,)) as c:
        assert c.get("/api/v1/lan-settings").status_code==401
        auth(c)
        current=c.get("/api/v1/lan-settings").json()
        assert current=={"revision":0,"urls":[base],"managed":False}
        assert c.patch("/api/v1/lan-settings",json={"expected_revision":0,"urls":[base+"/keys"],"confirm":True}).status_code==400
        assert c.patch("/api/v1/lan-settings",json={"expected_revision":0,"urls":[],"confirm":False}).status_code==400
        m=c.post("/api/v1/models",json=draft(base_url=base,secret_ref="")).json()
        r=c.patch("/api/v1/models/"+m["id"],json={"expected_revision":1,"config":draft(base_url=base,secret_ref="",enabled=True)})
        assert r.status_code==200
        assert c.patch("/api/v1/lan-settings",json={"expected_revision":0,"urls":[],"confirm":True}).json()["urls"]==[]
        m=next(x for x in c.get("/api/v1/models").json()["items"] if x["id"]==m["id"])
        assert not m["enabled"] and m["revision"]==3
        assert c.post("/api/v1/models/"+m["id"]+"/probe",json={"approved_revision":3}).json()["error"]["code"]=="ENDPOINT_BLOCKED"
    with local_client(tmp_path,lambda _: (_ for _ in ()).throw(AssertionError("unexpected request")),(base,)) as c:
        auth(c)
        assert c.get("/api/v1/lan-settings").json()["urls"]==[]
        assert c.patch("/api/v1/lan-settings",json={"expected_revision":0,"urls":[base],"confirm":True}).status_code==409
        assert c.patch("/api/v1/lan-settings",json={"expected_revision":1,"urls":[base],"confirm":True}).json()["urls"]==[base]
        assert c.get("/api/v1/model-presets").json()["trusted_lan_base_urls"]==[base]

def test_v11_migration_backup(tmp_path):
    root=tmp_path/"old"
    store=Store(root/"data");store.close()
    old=next((root/"backups").glob("schema-v11-*.sqlite3"))
    target=tmp_path/"restored"/"data";target.mkdir(parents=True)
    shutil.copyfile(old,target/"cyberlife.sqlite3")
    store=Store(target)
    assert store.one("PRAGMA user_version")["user_version"]==42
    assert store.one("SELECT revision,urls_json FROM lan_settings")=={"revision":0,"urls_json":None}
    assert not store.all("PRAGMA foreign_key_check")
    store.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v11-*.sqlite3")))) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==11
