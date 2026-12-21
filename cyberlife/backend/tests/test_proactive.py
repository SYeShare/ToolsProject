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
        assert data(c)["history"][0]["reason"]=="approval_changed" and not data(c)["items"][0]["enabled"]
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

def test_reviewed_proactive_context_and_revocation(tmp_path):
    from test_social import relation
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        a,b=roles(c,2);cid=create(c,[a],"private")["id"];other=create(c,[a],"private")["id"]
        root="/api/v1/conversations/"+cid
        m=c.post(root+"/memories",json={"content":"电影 公开兴趣"}).json()
        c.post("/api/v1/conversations/"+other+"/memories",json={"content":"电影 PRIVATE_SENTINEL"})
        c.post(root+"/social/"+a+"/relations/user",json=relation(note="虚构关系设定"))
        cfg=config(cid,include_memory=True,include_relation=True)
        cfg["content"]="聊聊电影"
        j,p=enable(c,cfg)
        assert "公开兴趣" in p["roles"][0]["context_text"] and "虚构关系设定" in p["roles"][0]["context_text"]
        assert "PRIVATE_SENTINEL" not in str(p)
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        result=end(c,rid)
        assert result["status"]=="completed",result
        assert "公开兴趣" in provider.requests[0].extra_context and "虚构关系设定" in provider.requests[0].extra_context
        assert "PRIVATE_SENTINEL" not in provider.requests[0].extra_context
        assert result["used_contexts"][0]["text"]==p["roles"][0]["context_text"]
        c.patch(root+"/memories/"+m["id"],json={"expected_revision":m["revision"],"content":"电影 更新兴趣","status":"approved"})
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="approval_changed"
        assert not data(c)["items"][0]["enabled"] and len(provider.requests)==1

def test_proactive_cooldown_across_tasks(tmp_path):
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        a=roles(c,1)[0];cid=create(c,[a],"private")["id"]
        enable(c,config(cid,cooldown_minutes=30))
        second=config(cid,cooldown_minutes=30);second["clock"]="08:02"
        enable(c,second)
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        assert end(c,rid)["status"]=="completed"
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="cooldown"
        assert len(provider.requests)==1

def test_proactive_group_context_member_scope(tmp_path):
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        a,b,d=roles(c,3)
        cid=create(c,[a,b])["id"]
        private=create(c,[a],"private")["id"]
        root="/api/v1/conversations/"+cid
        assert c.post(root+"/memories",json={"content":"电影 GROUP_PUBLIC"}).status_code==201
        assert c.post("/api/v1/conversations/"+private+"/memories",json={"content":"电影 PRIVATE_SENTINEL"}).status_code==201
        assert c.patch(root+"/members",json={"expected_revision":1,"member_ids":[a,b,d]}).status_code==200
        cfg=config(cid,turns=3,include_memory=True)
        cfg["content"]="聊聊电影"
        assert c.post("/api/v1/scheduled-jobs/preview",json={**cfg,"include_relation":True}).status_code==400
        j,p=enable(c,cfg)
        assert "GROUP_PUBLIC" in p["roles"][0]["context_text"]
        assert "GROUP_PUBLIC" in p["roles"][1]["context_text"]
        assert "GROUP_PUBLIC" not in p["roles"][2]["context_text"]
        assert "PRIVATE_SENTINEL" not in str(p)
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        result=end(c,rid)
        assert result["status"]=="completed",result
        assert len(provider.requests)==3
        assert "GROUP_PUBLIC" in provider.requests[0].extra_context
        assert "GROUP_PUBLIC" not in provider.requests[2].extra_context
        assert all("PRIVATE_SENTINEL" not in r.extra_context for r in provider.requests)


def test_autonomous_private_decision(tmp_path):
    from test_group import send,finish
    from cyberlife.providers import ModelEvent
    class Decisions(RecordingMock):
        async def stream(self,request):
            if request.extra_context.startswith("这是一次私聊主动交流机会"):
                self.requests.append(request)
                yield ModelEvent("delta",self.reply)
                yield ModelEvent("finish")
            else:
                async for event in super().stream(request):
                    yield event
    for i,reply in enumerate(['{"message":null}','{"message":"来听听这首歌？"}','bad']):
        clock=Clock()
        clock.value=clock.value.replace(year=2031)
        provider=Decisions()
        provider.reply=reply
        with client(tmp_path/str(i),clock,provider) as c:
            a,b=roles(c,2)
            cid=create(c,[a],"private")["id"]
            finish(c,send(c,cid,"PRIVATE_SENTINEL"))
            before=history(c,cid)
            provider.requests.clear()
            _,p=enable(c,config(cid,autonomous=True))
            assert "沉默" in p["instruction"] and data(c)["items"][0]["autonomous"]
            clock.move(1);tick(c)
            result=end(c,data(c)["history"][0]["run_id"])
            assert len(provider.requests)==1
            assert "PRIVATE_SENTINEL" not in str(provider.requests[0].history)
            assert "08:01" in provider.requests[0].extra_context
            row=data(c)["history"][0]
            after=history(c,cid)
            if i==1:
                assert row["status"]=="sent" and len(after)==len(before)+1
                assert after[-1]["content"]=="来听听这首歌？"
                clock.move(1440);tick(c)
                assert data(c)["history"][0]["reason"]=="awaiting_reply"
                assert len(provider.requests)==1
            else:
                assert after==before and row["status"]=="skipped"
                assert row["reason"]==("chose_silence" if i==0 else "no_delivery")
                assert result["status"]==("completed" if i==0 else "failed")


def test_autonomous_local_gates(tmp_path):
    from test_group import send,finish
    clock=Clock()
    clock.value=clock.value.replace(year=2031)
    provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        a,b=roles(c,2)
        group=create(c,[a,b],"group")["id"]
        assert c.post("/api/v1/scheduled-jobs/preview",json=config(group,turns=2,autonomous=True)).status_code==400
        cid=create(c,[a],"private")["id"]
        enable(c,config(cid,autonomous=True))
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="no_dialogue"
        assert not provider.requests
        finish(c,send(c,cid,"今天别打扰我"))
        def adjust():
            c.app.state.chat.db.execute("UPDATE messages SET created_at=? WHERE conversation_id=?",(clock().isoformat(),cid))
        c.portal.call(adjust)
        provider.requests.clear()
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="requested_quiet"
        assert not provider.requests
