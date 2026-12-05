from uuid import uuid4
import json,time
from test_group import RecordingMock,client,roles,create,send,finish,history,member_patch
from test_memory import path as memory_path
from test_social import path as social_path,relation
from test_evolution import save
from test_personal_memory import meta
from cyberlife.maintenance import backup_database,restore_database
from test_channels import auth

def root(cid):return "/api/v1/conversations/"+cid+"/role-exchange"
def body(ids,**kw):return {"request_id":str(uuid4()),"topic":"摄影交流","participant_ids":ids,"turns":3,"include_context":False,**kw}
def preview(c,cid,b):
    r=c.post(root(cid)+"/preview",json=b);assert r.status_code==200,r.text
    return r.json()
def submit(c,cid,b,p):return c.post(root(cid),json={**b,"approval_token":p["approval_token"],"confirm":True})

def test_exchange_subset_order_exact_preview_and_isolation(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);private=create(c,[a],"private")["id"];cid=create(c,[a,b,d])["id"]
        finish(c,send(c,private,"PRIVATE_SENTINEL"))
        finish(c,send(c,cid,"OLD_GROUP_SENTINEL",turns=2))
        baseline=len(provider.requests)
        req=body([d,a]);p=preview(c,cid,req)
        assert p["turn_order"]==[d,a,d] and p["external_requests"]==0 and p["max_output_tokens"]<=1536
        assert c.post(root(private)+"/preview",json=req).status_code==400
        assert c.post(root(cid)+"/preview",json={**req,"participant_ids":[a,a]}).status_code==400
        assert submit(c,cid,{**req,"topic":"改变主题"},p).status_code==409
        run,_=finish(c,submit(c,cid,req,p))
        assert run["role_exchange"] and run["completed_turns"]==3 and run["status"]=="completed"
        assert [r.character["id"] for r in provider.requests[baseline:]]==[d,a,d]
        for r in provider.requests[baseline:]:
            assert not r.memories and "PRIVATE_SENTINEL" not in str(r.history) and "OLD_GROUP_SENTINEL" not in str(r.history)
            assert r.max_output_tokens<=512
        assert provider.requests[baseline].history[0]["content"]=="摄影交流"
        assert "C回复" in str(provider.requests[baseline+1].history)
        assert submit(c,cid,req,p).json()["run_id"]==run["id"]
        assert submit(c,cid,{**req,"turns":4},p).status_code==409
        assert c.post("/api/v1/runs/"+run["id"]+"/retry",json={"client_request_id":str(uuid4())}).status_code==409

def test_exchange_shared_visible_context_and_stale_preview(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);conv=create(c,[a,b]);cid=conv["id"]
        private=create(c,[a],"private")["id"]
        c.post(memory_path(private),json={"content":"摄影 PRIVATE_MEMORY"})
        c.post(memory_path(cid),json={"content":"摄影 OLD_MEMORY"})
        assert member_patch(c,conv,[a,b,d]).status_code==200
        m=c.post(memory_path(cid),json={"content":"摄影 COMMON_MEMORY"}).json()
        assert meta(c,cid,m).status_code==200
        assert c.post(social_path(cid,a)+"/relations/"+d,json=relation(label="虚构摄影伙伴")).status_code==200
        assert c.post(social_path(cid,a)+"/relations/user",json=relation(label="USER_RELATION")).status_code==200
        s=save(c,cid,a,enabled=True,activity="虚构摄影活动").json()
        req=body([a,d],include_context=True);p=preview(c,cid,req)
        assert [m["content"] for m in p["memories"]]==["摄影 COMMON_MEMORY"]
        assert "USER_RELATION" not in str(p) and "PRIVATE_MEMORY" not in str(p)
        assert "虚构摄影活动" in str(p) and "虚构摄影伙伴" in str(p)
        assert save(c,cid,a,s["revision"],enabled=True,activity="新的虚构场景").status_code==200
        assert submit(c,cid,req,p).status_code==409
        run,_=finish(c,submit(c,cid,req,preview(c,cid,req)))
        assert run["completed_turns"]==3
        assert provider.requests[0].memories==("摄影 COMMON_MEMORY",)
        assert "新的虚构场景" in provider.requests[0].extra_context
        assert "USER_RELATION" not in provider.requests[0].extra_context
        assert "虚构摄影伙伴" in provider.requests[0].extra_context
        assert c.patch("/api/v1/conversations/"+cid+"/memory-policy",json={"mode":"off","expected_revision":0}).status_code==200
        assert c.post(root(cid)+"/preview",json=body([a,d],include_context=True)).status_code==400

def test_exchange_cancel_and_restore(tmp_path):
    provider=RecordingMock(slow_on=2)
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);conv=create(c,[a,b,d]);cid=conv["id"]
        req=body([a,b],turns=4);p=preview(c,cid,req)
        r=submit(c,cid,req,p);assert r.status_code==202,r.text
        rid=r.json()["run_id"];deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            run=c.get("/api/v1/runs/"+rid).json()
            if run["current_turn"]==2:break
            time.sleep(.02)
        assert run["completed_turns"]==1 and run["current_turn"]==2
        assert c.post(root(cid)+"/preview",json=body([a,b])).status_code==409
        stopped=c.post("/api/v1/runs/"+rid+"/cancel",json={}).json()
        assert stopped["status"]=="cancelled" and stopped["completed_turns"]==1
        assert len(provider.requests)==2 and len(history(c,cid))==2
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,RecordingMock()) as c:
        auth(c);assert c.get("/api/v1/runs/"+rid).json()["role_exchange"]
        assert c.post("/api/v1/runs/"+rid+"/retry",json={"client_request_id":str(uuid4())}).status_code==409
        assert submit(c,cid,req,p).json()["run_id"]==rid

def test_exchange_budget_and_no_external(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider,daily_token_limit=1) as c:
        a,b,d=roles(c);cid=create(c,[a,b,d])["id"]
        req=body([a,b]);run,events=finish(c,submit(c,cid,req,preview(c,cid,req)))
        assert run["status"]=="failed" and not provider.requests and "BUDGET_EXCEEDED" in events
        cfg={"label":"测试接口","model_name":"dummy-model","base_url":"https://provider.example.com/v1","secret_ref":""}
        m=c.post("/api/v1/models",json=cfg).json()
        m=c.patch("/api/v1/models/"+m["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
        assert c.patch("/api/v1/characters/"+d,json={"expected_revision":1,"changed_fields":{"model_profile_id":m["id"]}}).status_code==200
        assert c.post(root(cid)+"/preview",json=body([a,b])).status_code==400

def test_exchange_stops_on_source_change_during_stream(tmp_path):
    import asyncio
    from cyberlife.providers import ModelEvent
    class Gate(RecordingMock):
        def __init__(self):
            super().__init__();self.release=False
        async def stream(self,request):
            self.requests.append(request)
            yield ModelEvent("delta","局部回复")
            while not self.release:await asyncio.sleep(.01)
            yield ModelEvent("finish")
    provider=Gate()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a,b])["id"]
        s=save(c,cid,a,enabled=True,activity="摄影场景").json()
        req=body([a,b],include_context=True)
        response=submit(c,cid,req,preview(c,cid,req))
        rid=response.json()["run_id"]
        end=time.monotonic()+3
        while not provider.requests and time.monotonic()<end:time.sleep(.02)
        assert len(provider.requests)==1
        assert save(c,cid,a,s["revision"],action="clear").status_code==200
        provider.release=True
        run,events=finish(c,response)
        assert run["status"]=="failed" and run["completed_turns"]==0
        assert "REVISION_CONFLICT" in events and len(history(c,cid))==1 and len(provider.requests)==1
