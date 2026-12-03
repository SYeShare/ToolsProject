from uuid import uuid4
import json
import httpx
from test_gateway import client,configure,sse,submit
from test_billing import set_price,result
from test_channels import channel,event,review,send,account,auth
from test_channel_drafts import bind

def setup(c,**changes):
    model,cid=configure(c)
    set_price(c,model,currency="USD",input_mills=100,output_mills=200)
    role=c.post("/api/v1/characters",json={"name":"渠道模型角色","style":"简洁","persona":"SECRET_PERSONA_FIXTURE","background":"SECRET_BACKGROUND_FIXTURE","model_profile_id":model["id"]}).json()
    ch,_=channel(c,platform="x",account_id="123",destination="public",**changes)
    return model,cid,bind(c,ch,role)

def policy(c,**changes):
    a=account(c,"123");p=a["model_draft_policy"]
    body={"expected_revision":p["revision"],"expected_account_revision":a["revision"],"confirm":True,"enabled":True,"daily_calls":3,"daily_tokens":20000,"monthly_tokens":50000,"currency":"USD","daily_nanos":10000000,"monthly_nanos":30000000,**changes}
    r=c.patch("/api/v1/channel-accounts/"+a["id"]+"/model-draft-policy",json=body)
    assert r.status_code==200,r.text
    return r.json()

def request(ch,p,**changes):
    return {"id":str(uuid4()),"expected_revision":ch["revision"],"expected_policy_revision":p["revision"],"topic":"独立渠道测试主题","source_id":None,**changes}

def preview(c,ch,b):
    return c.post("/api/v1/channels/"+ch["id"]+"/model-draft-preview",json=b)

def generate(c,ch,b,token=None):
    return c.post("/api/v1/channels/"+ch["id"]+"/model-draft-generate",json={**b,"approval_token":token})

def response(text="隔离渠道模型回复",usage=True):
    items=[{"choices":[{"delta":{"content":text},"finish_reason":None}]},{"choices":[{"delta":{},"finish_reason":"stop"}]}]
    if usage:items.append({"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":20}})
    return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(*items,"[DONE]"))

def test_channel_model_preview_context_usage_and_idempotency(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","isolated-fixture")
    calls=[]
    def handler(req):
        calls.append(req)
        data=json.loads(req.content)
        assert req.url.path=="/v1/chat/completions"
        assert req.headers["Authorization"]=="Bearer isolated-fixture"
        assert len(data["messages"])==2 and "tools" not in data
        assert "SECRET_PERSONA_FIXTURE" not in req.content.decode() and "SECRET_BACKGROUND_FIXTURE" not in req.content.decode()
        assert "独立渠道测试主题" in data["messages"][1]["content"]
        return response()
    with client(tmp_path,handler) as c:
        m,cid,ch=setup(c)
        assert account(c,"123")["model_draft_policy"]["enabled"]==0
        p=policy(c);b=request(ch,p)
        assert generate(c,ch,b).status_code==403
        pr=preview(c,ch,b);assert pr.status_code==200,pr.text
        plan=pr.json();assert not calls and "SECRET_PERSONA_FIXTURE" not in plan["system"]
        assert generate(c,ch,{**b,"topic":"修改"},plan["approval_token"]).status_code==403
        r=generate(c,ch,b,plan["approval_token"]);assert r.status_code==200,r.text
        d=r.json();assert d["status"]=="pending" and d["model_generation"]["input_tokens"]==100
        sent=json.loads(calls[0].content)["messages"]
        assert sent==[{"role":"system","content":plan["system"]},{"role":"user","content":plan["user"]}]
        assert generate(c,ch,b,plan["approval_token"]).json()["id"]==d["id"] and len(calls)==1
        assert account(c,"123")["model_draft_policy"]["today"]["tokens"]==plan["tokens"]
        assert account(c,"123")["writes"]==0 and send(c,d).status_code==409
        assert review(c,d).status_code==200
        policy(c,enabled=False)
        assert review(c,d).status_code==409
        assert len(c.get("/api/v1/conversations/"+cid+"/messages").json()["items"])==0

def test_channel_model_failure_and_global_budget(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","isolated-fixture")
    calls=[]
    with client(tmp_path,lambda r:(calls.append(r) or response(usage=False))) as c:
        m,cid,ch=setup(c)
        p=policy(c);b=request(ch,p)
        plan=preview(c,ch,b).json()
        assert c.patch("/api/v1/money-budgets/USD",json={"expected_revision":0,"daily_nanos":0,"monthly_nanos":None}).status_code==200
        assert generate(c,ch,b,plan["approval_token"]).status_code==403
        assert preview(c,ch,b).status_code==429 and not calls
        assert c.patch("/api/v1/money-budgets/USD",json={"expected_revision":1,"daily_nanos":plan["nanos"],"monthly_nanos":None}).status_code==200
        plan=preview(c,ch,b).json()
        assert generate(c,ch,b,plan["approval_token"]).status_code==409
        assert len(calls)==1
        a=account(c,"123")["model_draft_policy"]
        assert a["today"]["nanos"]==plan["nanos"] and a["recent"][0]["state"]=="unknown"
        assert generate(c,ch,b,plan["approval_token"]).status_code==409 and len(calls)==1
        assert preview(c,ch,request(ch,p)).status_code==429
        run=result(c,submit(c,cid,m))
        assert run["error_code"]=="MONEY_BUDGET_EXCEEDED" and len(calls)==1
        assert not c.get("/api/v1/outbox").json()["items"]

def test_channel_model_price_revision_and_restore(tmp_path,monkeypatch):
    from cyberlife.maintenance import backup_database,restore_database
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","isolated-fixture")
    calls=[]
    with client(tmp_path,lambda r:(calls.append(r) or response())) as c:
        m,cid,ch=setup(c)
        p=policy(c);b=request(ch,p)
        plan=preview(c,ch,b).json()
        set_price(c,m,revision=1,currency="USD",input_mills=200,output_mills=300)
        assert generate(c,ch,b,plan["approval_token"]).status_code==403 and not calls
        plan=preview(c,ch,b).json();r=generate(c,ch,b,plan["approval_token"])
        assert r.status_code==200,r.text
        d=r.json();assert review(c,d).status_code==200
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,lambda r:(_ for _ in ()).throw(AssertionError("unexpected request"))) as c:
        auth(c);a=account(c,"123")["model_draft_policy"]
        assert not a["enabled"] and a["today"]["calls"]==1 and a["today"]["nanos"]==plan["nanos"]
        d=c.get("/api/v1/outbox").json()["items"][0]
        assert d["status"]=="pending" and review(c,d).status_code==409
