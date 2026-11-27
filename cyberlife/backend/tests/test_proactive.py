import json
from uuid import uuid4
from datetime import timedelta
import httpx
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.gateway import OpenAICompatible
from test_group import roles,create,history,RecordingMock
from test_group_gateway import setup,response
from test_scheduler import Clock,client,tick,data,auth
from test_runtime import wait_for

def config(cid,**kw):
    return {"conversation_id":cid,"title":"主动任务","content":"TOPIC_TEST","clock":"08:01","offset_minutes":480,"quiet_start":"22:00","quiet_end":"08:00","enabled":True,"generation":"ai",**kw}

def enable(c,cfg):
    p=c.post("/api/v1/scheduled-jobs/preview",json=cfg)
    assert p.status_code==200,p.text
    body={"id":str(uuid4()),"config":cfg,"approval_token":p.json()["approval_token"]}
    r=c.post("/api/v1/scheduled-jobs",json=body)
    assert r.status_code==201,r.text
    return r.json(),p.json()

def end(c,rid):
    c.get("/api/v1/runs/"+rid+"/events")
    return c.get("/api/v1/runs/"+rid).json()

def test_proactive_group_scope(tmp_path):
    clock=Clock();calls=[];provider=RecordingMock()
    def handler(req):
        calls.append(json.loads(req.content))
        return response("external")
    with TestClient(create_app(Settings(tmp_path),provider,gateway=OpenAICompatible(httpx.MockTransport(handler)),scheduler_clock=clock),base_url="http://127.0.0.1:8765") as c:
        cid,ids,_=setup(c)
        other=create(c,[ids[0]],"private")["id"]
        from test_group import send,finish
        finish(c,send(c,other,"OTHER_SENTINEL"))
        cfg=config(cid,turns=3)
        assert c.post("/api/v1/scheduled-jobs",json={"id":str(uuid4()),"config":cfg}).status_code==403
        j,p=enable(c,cfg)
        assert len(p["roles"])==3 and p["authorization_days"]==7
        assert not calls
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        result=end(c,rid)
        assert result["status"]=="completed" and result["proactive"] and result["completed_turns"]==3
        assert len(calls)==2
        assert all("OTHER_SENTINEL" not in json.dumps(x) for x in calls)
        assert calls[0]["messages"][1]["content"]=="TOPIC_TEST"
        assert len(calls[0]["messages"])==3 and len(calls[1]["messages"])==4
        assert [m["sender_kind"] for m in history(c,cid)]==["system","character","character","character"]
        assert c.get("/api/v1/conversations/"+cid+"/scheduled-messages").json()["items"][-1]["content"]=="external回复"
        assert c.post("/api/v1/runs/"+rid+"/retry",json={"client_request_id":str(uuid4())}).status_code==409

def test_proactive_revision_cancel_and_expiry(tmp_path):
    clock=Clock();provider=RecordingMock(slow_on=1)
    with client(tmp_path,clock,provider) as c:
        a,b=roles(c,2);cid=create(c,[a],"private")["id"]
        j,p=enable(c,config(cid))
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        wait_for(c,rid,"running")
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert end(c,rid)["status"]=="cancelled"
        assert len(history(c,cid))==1
        c.post("/api/v1/runtime/pause",json={"paused":False})
        assert c.patch("/api/v1/characters/"+a,json={"expected_revision":1,"changed_fields":{"persona":"changed"}}).status_code==200
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="approval_expired" and not data(c)["items"][0]["enabled"]
        assert len(provider.requests)==1

def test_random_window_and_budget(tmp_path):
    from cyberlife.scheduler import next_due
    clock=Clock()
    for _ in range(20):
        due=next_due(config("x",frequency="daily",window_end="08:06"),clock())
        assert "T00:0" in due and 1<=int(due[14:16])<=5
    with TestClient(create_app(Settings(tmp_path,daily_token_limit=1),RecordingMock(),scheduler_clock=clock),base_url="http://127.0.0.1:8765") as c:
        a=roles(c,1)[0];cid=create(c,[a],"private")["id"]
        enable(c,config(cid))
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        assert end(c,rid)["error_code"]=="BUDGET_EXCEEDED"
        assert len(history(c,cid))==1
