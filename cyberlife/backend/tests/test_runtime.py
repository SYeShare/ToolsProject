import asyncio
import os
import socket
import subprocess
import sys
import time
from uuid import uuid4
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.lifecycle import proof, IDENTITY
from cyberlife.providers import ModelEvent
from test_group import client, roles, create, send, finish, history, RecordingMock

def wait_for(c,rid,status):
    end=time.monotonic()+3
    while time.monotonic()<end:
        r=c.get("/api/v1/runs/"+rid).json()
        if r["status"]==status:
            return r
        time.sleep(.02)
    raise AssertionError("run not "+status)

def test_queue_capacity_timeout_pause(tmp_path):
    provider=RecordingMock(slow_on=1)
    with client(tmp_path,provider,max_parallel_runs=1,queue_capacity=1,queue_timeout_sec=1) as c:
        a,b,d=roles(c)
        ids=[create(c,[x],"private")["id"] for x in (a,b,d)]
        r1=send(c,ids[0]).json()["run_id"]
        wait_for(c,r1,"running")
        r2=send(c,ids[1]).json()["run_id"]
        state=c.get("/api/v1/runtime").json()
        assert state["executing"]==1 and state["queued"]==1
        assert send(c,ids[2]).status_code==429
        assert not history(c,ids[2])
        assert c.post("/api/v1/runtime/pause",json={"paused":True}).json()["paused"]
        r=wait_for(c,r2,"failed")
        assert r["error_code"]=="QUEUE_TIMEOUT"
        assert send(c,ids[2]).json()["error"]["code"]=="PAUSED"
        assert c.get("/api/v1/runs/"+r1).json()["status"]=="running"
        c.post("/api/v1/runs/"+r1+"/cancel",json={})
        c.post("/api/v1/runtime/pause",json={"paused":False})
        assert finish(c,send(c,ids[2]))[0]["status"]=="completed"

def test_run_timeout_partial_commit(tmp_path):
    with client(tmp_path,RecordingMock(slow_on=2),run_timeout_sec=1,turn_timeout_sec=10) as c:
        cid=create(c,roles(c))["id"]
        snap,_=finish(c,send(c,cid))
        assert snap["error_code"]=="RUN_TIMEOUT"
        assert snap["completed_turns"]==1 and len(history(c,cid))==2
        retry=c.post("/api/v1/runs/"+snap["id"]+"/retry",json={"client_request_id":str(uuid4())})
        assert finish(c,retry)[0]["status"]=="completed"
        assert len(history(c,cid))==4

def test_turn_timeout_distinct(tmp_path):
    with client(tmp_path,RecordingMock(slow_on=1),run_timeout_sec=10,turn_timeout_sec=1) as c:
        cid=create(c,roles(c))["id"]
        snap,_=finish(c,send(c,cid))
        assert snap["error_code"]=="NETWORK_TIMEOUT"
        assert len(history(c,cid))==1

class ConcurrentMock:
    def __init__(self):
        self.peak=0
        self.count=0
    async def stream(self,request):
        self.count+=1
        self.peak=max(self.peak,self.count)
        try:
            yield ModelEvent("delta",request.character["name"]+"回复")
            await asyncio.sleep(.4)
            yield ModelEvent("finish")
        finally:
            self.count-=1

def test_parallel_budget_and_isolation(tmp_path):
    provider=ConcurrentMock()
    with client(tmp_path,provider,max_parallel_runs=2,daily_token_limit=3000) as c:
        a,b,d=roles(c)
        one=create(c,[a],"private")["id"]
        two=create(c,[b],"private")["id"]
        first=send(c,one,"one")
        second=send(c,two,"two")
        results=[finish(c,r)[0] for r in (first,second)]
        assert sorted(r["status"] for r in results)==["completed","failed"]
        assert any(r["error_code"]=="BUDGET_EXCEEDED" for r in results)
        assert provider.peak==1
        assert history(c,one)[0]["content"]=="one" and history(c,two)[0]["content"]=="two"

def test_parallel_slots(tmp_path):
    provider=ConcurrentMock()
    with client(tmp_path,provider,max_parallel_runs=2) as c:
        a,b,d=roles(c)
        ids=[create(c,[x],"private")["id"] for x in (a,b,d)]
        accepted=[send(c,cid) for cid in ids]
        for result in accepted:
            assert finish(c,result)[0]["status"]=="completed"
        assert provider.peak==2

def test_managed_identity_and_stop(tmp_path):
    called=[]
    with TestClient(create_app(Settings(tmp_path),RecordingMock(slow_on=1),stop_callback=lambda:called.append(True)),base_url="http://127.0.0.1:8765") as c:
        key=(tmp_path/IDENTITY).read_bytes()
        nonce="a"*64
        assert c.get("/api/v1/instance/proof?nonce="+nonce).json()["proof"]==proof(key,nonce)
        assert c.post("/api/v1/runtime/stop",json={}).status_code==401
        cid=create(c,[roles(c)[0]],"private")["id"]
        assert c.post("/api/v1/runtime/stop",json={"instance_proof":"wrong"}).status_code==403
        rid=send(c,cid).json()["run_id"]
        wait_for(c,rid,"running")
        assert c.get("/api/v1/runtime").json()["update_busy"]
        assert c.post("/api/v1/runtime/stop",json={"idle_only":True}).status_code==409
        assert not c.get("/api/v1/runtime").json()["closing"]
        assert c.post("/api/v1/runtime/stop",json={}).json()["stopping"]
        assert c.get("/api/v1/runs/"+rid).json()["status"]=="cancelled"
        assert len(history(c,cid))==1
        assert send(c,cid).status_code==429
        time.sleep(.3)
        assert called
    assert not (tmp_path/IDENTITY).exists()

def test_event_replay_no_duplicate_model(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        cid=create(c,roles(c))["id"]
        snap,events=finish(c,send(c,cid))
        path="/api/v1/runs/"+snap["id"]+"/events"
        replay=c.get(path,headers={"Last-Event-ID":"2"}).text
        assert replay==events.split("id: 3\n",1)[1].join(["id: 3\n",""])
        assert "event: resync" in c.get(path,headers={"Last-Event-ID":"999"}).text
        assert len(provider.requests)==3 and len(history(c,cid))==4

def test_cli_instance_identity_and_stop(tmp_path):
    from cyberlife.lifecycle import identify, request
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    cfg=Settings(tmp_path,port=port)
    (tmp_path/"config.toml").write_text("[server]\nport="+str(port)+"\n")
    env={**os.environ,"CYBERLIFE_HOME":str(tmp_path)}
    args=[sys.executable,"-m","cyberlife"]
    process=subprocess.Popen(args,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        end=time.monotonic()+10
        while time.monotonic()<end and not identify(cfg):
            time.sleep(.1)
        assert identify(cfg)
        assert not identify(Settings(tmp_path/"different",port=port))
        duplicate=subprocess.run(args,env=env,capture_output=True,timeout=10)
        assert duplicate.returncode==1
        assert request(port,"/health")
        stopped=subprocess.run(args+["--stop"],env=env,capture_output=True,timeout=25)
        assert stopped.returncode==0,stopped.stdout
        assert process.wait(timeout=10)==0
        assert not (tmp_path/IDENTITY).exists()
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)

def test_stop_already_offline_and_unrelated_port(tmp_path):
    from cyberlife.lifecycle import stop
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
        sock.listen()
        assert stop(Settings(tmp_path,port=port))==1
        assert sock.getsockname()[1]==port
    assert stop(Settings(tmp_path,port=port))==0
