import json
from uuid import uuid4
import httpx
from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.gateway import OpenAICompatible
from test_gateway import draft,sse
from test_group import RecordingMock,roles,create,finish,history,send

def setup(c):
    a,b,d=roles(c)
    configs=[]
    for role,name in [(b,"alpha"),(d,"beta")]:
        cfg=draft(label=name,model_name=name,base_url="https://"+name+".example.com/v1",secret_ref="")
        m=c.post("/api/v1/models",json=cfg).json()
        m=c.patch("/api/v1/models/"+m["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
        assert c.patch("/api/v1/characters/"+role,json={"expected_revision":1,"changed_fields":{"model_profile_id":m["id"]}}).status_code==200
        configs.append((m,cfg))
    cid=create(c,[a,b,d])["id"]
    return cid,[a,b,d],configs

def body(**kw):
    return {"client_message_id":str(uuid4()),"content":"GROUP_TEST_ONLY","max_turns":3,**kw}

def preview(c,cid,b):
    r=c.post("/api/v1/conversations/"+cid+"/preview",json=b)
    assert r.status_code==200,r.text
    return r.json()

def submit(c,cid,b):
    return c.post("/api/v1/conversations/"+cid+"/messages",json=b)

def response(name):
    return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(
        {"choices":[{"delta":{"content":name+"回复"},"finish_reason":None}]},
        {"choices":[{"delta":{},"finish_reason":"stop"}]},
        {"choices":[],"usage":{"prompt_tokens":20,"completion_tokens":5}},"[DONE]"))

def client(tmp_path,handler,provider=None,**settings):
    return TestClient(create_app(Settings(tmp_path,**settings),provider or RecordingMock(),gateway=OpenAICompatible(httpx.MockTransport(handler))),base_url="http://127.0.0.1:8765")

def test_group_multi_model_order_and_approval(tmp_path):
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append((req.url.host,data))
        return response(data["model"])
    with client(tmp_path,handler) as c:
        cid,ids,configs=setup(c)
        private=create(c,[ids[0]],"private")["id"]
        finish(c,send(c,private,"PRIVATE_SENTINEL"))
        b=body()
        plan=preview(c,cid,b)
        again=preview(c,cid,{**b,"content":"another","client_message_id":str(uuid4())})
        assert again["text_scope"]==plan["text_scope"]
        assert again["approval_token"]!=plan["approval_token"]
        assert preview(c,cid,{**b,"max_turns":2})["text_scope"]!=plan["text_scope"]
        assert plan["requires_confirmation"] and plan["external_requests"]==2
        assert [t["character_id"] for t in plan["turns"]]==ids
        assert plan["max_external_output_tokens"]==2048
        assert "secret_ref" not in json.dumps(plan)
        assert not calls and not history(c,cid)
        assert submit(c,cid,b).status_code==403
        authorized={**b,"group_approval":plan["approval_token"]}
        for changes in ({"content":"changed"},{"max_turns":2},{"mention_ids":[ids[1]]},{"client_message_id":str(uuid4())}):
            assert submit(c,cid,{**authorized,**changes}).status_code==403
        assert not calls and not history(c,cid)
        snap,_=finish(c,submit(c,cid,authorized))
        assert snap["status"]=="completed"
        assert [x[0] for x in calls]==["alpha.example.com","beta.example.com"]
        assert [m["display_name_snapshot"] for m in history(c,cid)]==["我","A","B","C"]
        assert "alpha回复" in json.dumps(calls[1][1],ensure_ascii=False)
        assert all("PRIVATE_SENTINEL" not in json.dumps(x) for x in calls)
        assert submit(c,cid,authorized).json()["run_id"]==snap["id"]
        assert len(calls)==2
        assert c.get("/api/v1/usage").json()["reported_count"]==2

def test_group_stale_role_model_member_preview(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or response("fake"))) as c:
        cid,ids,configs=setup(c)
        b=body()
        p=preview(c,cid,b)
        assert c.patch("/api/v1/characters/"+ids[0],json={"expected_revision":1,"changed_fields":{"persona":"changed"}}).status_code==200
        assert submit(c,cid,{**b,"group_approval":p["approval_token"]}).status_code==403
        p=preview(c,cid,b)
        m,cfg=configs[0]
        assert c.patch("/api/v1/models/"+m["id"],json={"expected_revision":2,"config":{**cfg,"enabled":True,"temperature":0.5}}).status_code==200
        assert submit(c,cid,{**b,"group_approval":p["approval_token"]}).status_code==403
        p=preview(c,cid,b)
        assert c.patch("/api/v1/conversations/"+cid+"/members",json={"expected_revision":1,"member_ids":ids[::-1]}).status_code==200
        assert submit(c,cid,{**b,"group_approval":p["approval_token"]}).status_code==403
        assert not calls and not history(c,cid)

def test_group_failure_retry_and_budget(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        if len(calls)==1:
            return httpx.Response(429)
        return response(req.url.host)
    with client(tmp_path,handler) as c:
        cid,ids,_=setup(c)
        b=body()
        p=preview(c,cid,b)
        failed,_=finish(c,submit(c,cid,{**b,"group_approval":p["approval_token"]}))
        assert failed["error_code"]=="RATE_LIMITED" and failed["completed_turns"]==1
        path="/api/v1/runs/"+failed["id"]+"/retry"
        key={"client_request_id":str(uuid4())}
        assert c.post(path,json=key).status_code==403
        rp=c.post(path+"/preview",json=key).json()
        assert [t["character_id"] for t in rp["turns"]]==ids[1:]
        completed,_=finish(c,c.post(path,json={**key,"group_approval":rp["approval_token"]}))
        assert completed["status"]=="completed" and completed["max_turns"]==2
        assert len(history(c,cid))==4 and len(calls)==3
    calls.clear()
    with client(tmp_path/"budget",lambda req:(calls.append(req) or response("fake")),daily_token_limit=3000) as c:
        cid,_,_=setup(c)
        b=body()
        p=preview(c,cid,b)
        failed,_=finish(c,submit(c,cid,{**b,"group_approval":p["approval_token"]}))
        assert failed["error_code"]=="BUDGET_EXCEEDED"
        assert failed["completed_turns"]==1 and not calls

def test_group_guard_stops_later_turns(tmp_path):
    import asyncio
    import time
    from cyberlife.providers import ModelEvent
    class DelayedMock(RecordingMock):
        async def stream(self,request):
            self.requests.append(request)
            yield ModelEvent("delta","本地测试回复")
            await asyncio.sleep(1)
            yield ModelEvent("finish")
    provider=DelayedMock()
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or response("fake")),provider) as c:
        cid,ids,configs=setup(c)
        b=body()
        p=preview(c,cid,b)
        rid=submit(c,cid,{**b,"group_approval":p["approval_token"]}).json()["run_id"]
        end=time.monotonic()+3
        while time.monotonic()<end and not provider.requests:
            time.sleep(.02)
        assert provider.requests
        # While first local turn is active, change a later external model.
        m,cfg=configs[1]
        assert c.patch("/api/v1/models/"+m["id"],json={"expected_revision":2,"config":{**cfg,"enabled":True,"temperature":0.4}}).status_code==200
        c.get("/api/v1/runs/"+rid+"/events")
        snap=c.get("/api/v1/runs/"+rid).json()
        assert snap["error_code"]=="REVISION_CONFLICT" and snap["completed_turns"]==1
        assert not calls
