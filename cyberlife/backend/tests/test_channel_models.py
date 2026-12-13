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


def test_global_token_usage_across_utc_days_and_months(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","isolated-fixture")
    stamp="2026-12-30T23:59:58+00:00"
    for module in ("main","service","channel_models","billing"):
        monkeypatch.setattr("cyberlife."+module+".now",lambda:stamp)
    replies=iter((response(),response(),response(usage=False)))
    with client(tmp_path,lambda req:next(replies)) as c:
        model,cid,ch=setup(c)
        p=policy(c)

        def check_usage(daily,monthly,channel_day,channel_month):
            data=c.get("/api/v1/usage").json()
            assert data["daily_reserved"]==daily
            assert data["monthly_reserved"]==monthly
            assert data["channel_daily_reserved"]==channel_day
            assert data["channel_monthly_reserved"]==channel_month
            assert data["global_daily_reserved"]==daily+channel_day
            assert data["global_monthly_reserved"]==monthly+channel_month

        check_usage(0,0,0,0)
        assert result(c,submit(c,cid,model))["status"]=="completed"
        b=request(ch,p)
        plan=preview(c,ch,b).json()
        assert generate(c,ch,b,plan["approval_token"]).status_code==200
        check_usage(120,120,plan["tokens"],plan["tokens"])

        stamp="2026-12-31T00:00:01+00:00"
        check_usage(0,120,0,plan["tokens"])
        # 供应商缺失用量时仍保留渠道预留，同一请求不可重复占用。
        other=request(ch,p)
        unknown=preview(c,ch,other).json()
        for _ in range(2):
            assert generate(c,ch,other,unknown["approval_token"]).status_code==409
        assert account(c,"123")["model_draft_policy"]["recent"][0]["state"]=="unknown"
        check_usage(0,120,unknown["tokens"],plan["tokens"]+unknown["tokens"])

        stamp="2027-01-01T00:00:00+00:00"
        check_usage(0,0,0,0)


def test_channel_tokens_count_in_vision_preview_and_execution(tmp_path,monkeypatch):
    from test_group_gateway import client as limited_client
    from test_live_vision import prepare
    from test_vision import body,preview as image_preview,submit as image_submit

    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","isolated-fixture")
    calls=[]
    with limited_client(tmp_path,lambda req:(calls.append(req) or response()),daily_token_limit=32768+120) as c:
        model,cid,ch=setup(c)
        p=policy(c)
        assert result(c,submit(c,cid,model))["status"]=="completed"
        # 普通对话已用 120，剩余额度刚好覆盖视觉窗口。
        _,vid,_,imgs=prepare(c)
        question=body(imgs)
        approved=image_preview(c,vid,question).json()
        assert approved["token_reservation"]==32768

        # 预览后渠道草稿先占用了额度，重开预览和持有旧预览的实际执行都应拦截。
        b=request(ch,p)
        plan=preview(c,ch,b).json()
        assert generate(c,ch,b,plan["approval_token"]).status_code==200
        denied=image_preview(c,vid,question)
        assert denied.status_code==429 and denied.json()["error"]["code"]=="BUDGET_EXCEEDED"
        run=result(c,image_submit(c,vid,{**question,"vision_approval":approved["approval_token"]}))
        assert run["error_code"]=="BUDGET_EXCEEDED"
        assert c.get("/api/v1/usage").json()["global_daily_reserved"]==120+plan["tokens"]
        assert len(calls)==2
