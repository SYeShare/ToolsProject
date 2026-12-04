from datetime import datetime,timedelta,timezone
from uuid import uuid4
import shutil
import sqlite3
from contextlib import closing
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.storage import Store
from cyberlife.scheduler import Scheduler,quiet,next_due
from test_group import roles,create,RecordingMock,history,send
from test_runtime import wait_for

class Clock:
    def __init__(self): self.value=datetime(2026,11,27,0,0,tzinfo=timezone.utc)
    def __call__(self): return self.value
    def move(self,minutes): self.value+=timedelta(minutes=minutes)

def client(path,clock,provider=None):
    return TestClient(create_app(Settings(path),provider or RecordingMock(),scheduler_clock=clock),base_url="http://127.0.0.1:8765")

def auth(c): c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]

def add(c,cid,**kw):
    cfg={"conversation_id":cid,"title":"测试问候","content":"早安，定时文本","clock":"08:01","offset_minutes":480,"quiet_start":"22:00","quiet_end":"08:00","enabled":True,**kw}
    body={"id":str(uuid4()),"config":cfg}
    r=c.post("/api/v1/scheduled-jobs",json=body)
    assert r.status_code==201,r.text
    return r.json(),body

def tick(c):
    async def invoke(): c.app.state.scheduler.tick()
    c.portal.call(invoke)

def data(c): return c.get("/api/v1/scheduled-jobs").json()

def test_schedule_delivery_idempotency_and_restart(tmp_path):
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        assert c.get("/api/v1/scheduled-jobs").status_code==401
        a,b=roles(c,2);cid=create(c,[a],"private")["id"]
        other=create(c,[b],"private")["id"]
        j,body=add(c,cid)
        assert c.post("/api/v1/scheduled-jobs",json=body).json()["id"]==j["id"]
        assert c.post("/api/v1/scheduled-jobs",json={**body,"config":{**body["config"],"content":"不同"}}).status_code==409
        assert not history(c,cid)
        clock.move(1);tick(c);tick(c)
        assert len(history(c,cid))==1 and history(c,cid)[0]["content"]=="早安，定时文本"
        assert not history(c,other) and not provider.requests
        assert c.get("/api/v1/conversations/"+cid+"/scheduled-messages?after_seq=0").json()["items"][0]["id"]==history(c,cid)[0]["id"]
        assert c.get("/api/v1/conversations/"+cid+"/scheduled-messages?after_seq=1").json()["items"]==[]
        assert data(c)["history"][0]["status"]=="sent"
        assert c.get("/api/v1/conversations/"+cid).json()["latest_run"] is None
        assert c.patch("/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":j["revision"],"config":body["config"]}).status_code==409
    clock.move(1440)
    with client(tmp_path,clock,provider) as c:
        auth(c);tick(c)
        assert len(history(c,cid))==1 and data(c)["history"][0]["reason"]=="expired"
        assert data(c)["items"][0]["enabled"]
        clock.move(1440);tick(c)
        assert len(history(c,cid))==2 and not provider.requests

def test_quiet_pause_once_and_limits(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,b=roles(c,2);cid=create(c,[a],"private")["id"]
        j,_=add(c,cid,quiet_start="23:00",quiet_end="09:00")
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="quiet"
        c.post("/api/v1/runtime/pause",json={"paused":True})
        j2,_=add(c,cid,clock="08:02",frequency="once",local_date="2026-11-27")
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="paused"
        assert not next(x for x in data(c)["items"] if x["id"]==j2["id"])["enabled"]
    with client(tmp_path,clock) as c:
        auth(c)
        assert c.get("/api/v1/runtime").json()["paused"]
        c.post("/api/v1/runtime/pause",json={"paused":False})
        for i in range(4): add(c,cid,clock="08:03",title=str(i))
        clock.move(1);tick(c);tick(c)
        assert len(history(c,cid))==3
        assert any(x["reason"]=="daily_limit" for x in data(c)["history"])
        assert quiet({"offset_minutes":480,"quiet_start":"22:00","quiet_end":"08:00"},datetime(2026,11,27,16,0,tzinfo=timezone.utc))
        assert not quiet({"offset_minutes":480,"quiet_start":"08:00","quiet_end":"08:00"},clock())

def test_busy_disabled_validation_and_archive(tmp_path):
    clock=Clock();provider=RecordingMock(slow_on=1)
    with client(tmp_path,clock,provider) as c:
        a,b=roles(c,2);cid=create(c,[a],"private")["id"]
        group=create(c,[a,b])["id"]
        j,body=add(c,cid)
        bad={**body,"id":str(uuid4()),"config":{**body["config"],"conversation_id":group}}
        assert c.post("/api/v1/scheduled-jobs",json=bad).status_code==400
        bad["config"]={**body["config"],"clock":"99:00"}
        assert c.post("/api/v1/scheduled-jobs",json=bad).status_code==400
        rid=send(c,cid,"测试").json()["run_id"]
        wait_for(c,rid,"running")
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="busy"
        c.post("/api/v1/runs/"+rid+"/cancel",json={})
        latest=data(c)["items"][0]
        r=c.patch("/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":latest["revision"],"config":{**body["config"],"enabled":False}})
        assert r.status_code==200 and r.json()["next_due_at"] is None
        clock.move(1440);tick(c)
        assert len(data(c)["history"])==1
        assert c.request("DELETE","/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":r.json()["revision"]}).status_code==200
        assert not data(c)["items"] and len(data(c)["history"])==1

def test_scheduler_loop_global_cap_and_edited_history(tmp_path):
    import time
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        ids=roles(c,4)
        cids=[create(c,[a],"private")["id"] for a in ids]
        first,body=add(c,cids[0],title="原名称")
        for cid in cids:
            for _ in range(3): add(c,cid)
        clock.move(1)
        deadline=time.monotonic()+6
        while len(data(c)["history"])<13 and time.monotonic()<deadline:
            time.sleep(.1)
        assert len(data(c)["history"])==13
        assert sum(len(history(c,cid)) for cid in cids)==10
        assert not provider.requests
        old=next(x for x in data(c)["items"] if x["id"]==first["id"])
        assert c.patch("/api/v1/scheduled-jobs/"+first["id"],json={"expected_revision":old["revision"],"config":{**body["config"],"title":"新名称","conversation_id":cids[1],"clock":"08:02"}}).status_code==200
        record=next(x for x in data(c)["history"] if x["job_id"]==first["id"])
        assert record["title"]=="原名称" and record["conversation_id"]==cids[0]
        clock.move(1);tick(c)
        assert sum(len(history(c,cid)) for cid in cids)==10

def test_v7_migration(tmp_path):
    store=Store(tmp_path/"first"/"data");store.close()
    source=next((tmp_path/"first"/"backups").glob("schema-v7-*.sqlite3"))
    target=tmp_path/"restored"/"data";target.mkdir(parents=True)
    shutil.copyfile(source,target/"cyberlife.sqlite3")
    db=Store(target)
    assert db.one("PRAGMA user_version")["user_version"]==42
    assert db.all("SELECT * FROM scheduled_jobs")==[]
    assert db.one("SELECT paused FROM scheduler_state")=={"paused":0}
    assert not db.all("PRAGMA foreign_key_check")
    db.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v7-*.sqlite3")))) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0]==7
