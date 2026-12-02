import base64
import json
import httpx
from uuid import uuid4
from test_gateway import client,configure,sse
from test_images import fixture
from test_vision import body,preview,submit,toggle
from test_local import history,run_events

P="/api/v1"
def response():
    return httpx.Response(200,headers={"content-type":"text/event-stream"},text=sse(
        {"choices":[{"delta":{"content":"模拟视觉回复"},"finish_reason":None}]},
        {"choices":[{"delta":{},"finish_reason":"stop"}]},
        {"choices":[],"usage":{"prompt_tokens":200,"completion_tokens":15}},"[DONE]"))

def prepare(c):
    model,cid=configure(c)
    cap=P+"/models/"+model["id"]+"/vision-capability"
    p=c.get(cap).json()
    assert p["supported"] and not p["enabled"]
    assert p["protocol"]=="chat_completions_image_url"
    assert toggle(c,cap).status_code==403
    r=c.patch(cap,json={"enabled":True,"expected_revision":p["revision"],"model_revision":p["model_revision"],"confirm":True})
    assert r.status_code==200,r.text
    imgs=[]
    for _ in range(2):
        r=c.post(P+"/media/images",content=fixture(),headers={"Content-Type":"image/png"})
        assert r.status_code==200,r.text
        imgs.append(r.json()["id"])
    return model,cid,cap,imgs

def test_external_vision_payload_confirmation_usage_and_no_retransmit(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fake-vision-key")
    calls=[]
    def handler(req):
        assert req.url.path=="/v1/chat/completions"
        calls.append(json.loads(req.content))
        return response()
    with client(tmp_path,handler) as c:
        model,cid,cap,imgs=prepare(c)
        b=body(imgs)
        p=preview(c,cid,b)
        assert p.status_code==200,p.text
        v=p.json()
        assert not v["local_only"] and v["endpoint"]==model["base_url"]
        assert v["token_reservation"]==model["context_tokens"] and not v["cost_known"]
        assert "credential_guard" not in v and "fake-vision-key" not in p.text
        assert submit(c,cid,b).status_code==403
        b["vision_approval"]=v["approval_token"]
        assert submit(c,cid,{**b,"attachment_ids":imgs[::-1]}).status_code==403
        assert not calls
        r=submit(c,cid,b)
        assert r.status_code==202,r.text
        assert "run.completed" in run_events(c,r.json()["run_id"])
        assert len(calls)==1
        messages=calls[0]["messages"]
        assert len(messages)==2
        assert messages[1]["content"][0]=={"type":"text","text":b["content"]}
        assert len(messages[1]["content"])==3
        for a in messages[1]["content"][1:]:
            assert a["type"]=="image_url"
            assert a["image_url"]["url"].startswith("data:image/png;base64,")
            from cyberlife.image_assets import decode_png
            assert decode_png(base64.b64decode(a["image_url"]["url"].split(",",1)[1]))[:2]==(4,2)
        assert c.get(P+"/usage").json()["daily_reserved"]==215
        assert c.get(P+"/billing/report?period=all").json()["all"][0]["unknown"]==1
        assert [a["asset_id"] for a in history(c,cid)[0]["attachments"]]==imgs
        assert submit(c,cid,b).json()["run_id"]==r.json()["run_id"]
        # New visual request contains only current text, not earlier messages.
        b2=body(imgs[:1]);b2["content"]="第二次仅当前问题"
        b2["vision_approval"]=preview(c,cid,b2).json()["approval_token"]
        r2=submit(c,cid,b2)
        assert r2.status_code==202,r2.text
        assert "run.completed" in run_events(c,r2.json()["run_id"])
        assert len(calls[1]["messages"])==2 and calls[1]["messages"][-1]["content"][0]["text"]==b2["content"]
        r3=submit(c,cid,{"client_message_id":str(uuid4()),"content":"文字跟进","approved_model_id":model["id"],"approved_model_revision":model["revision"]})
        assert r3.status_code==202,r3.text
        assert "run.completed" in run_events(c,r3.json()["run_id"])
        assert all(isinstance(m["content"],str) for m in calls[2]["messages"])
        assert "data:image" not in json.dumps(calls[2])

def test_external_vision_revocation_and_budget(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","fake-vision-key")
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or response())) as c:
        model,cid,cap,imgs=prepare(c)
        b=body(imgs);b["vision_approval"]=preview(c,cid,b).json()["approval_token"]
        monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","changed-fake-key")
        assert submit(c,cid,b).status_code==403
        b["vision_approval"]=preview(c,cid,b).json()["approval_token"]
        assert toggle(c,cap,False).status_code==200
        assert submit(c,cid,b).status_code==400
        p=c.get(cap).json()
        assert c.patch(cap,json={"enabled":True,"expected_revision":p["revision"],"model_revision":p["model_revision"],"confirm":True}).status_code==200
        b["vision_approval"]=preview(c,cid,b).json()["approval_token"]
        budgets=c.get(P+"/money-budgets").json()
        # Existing API returns list under items or directly, inspect below if needed.
        items=budgets if isinstance(budgets,list) else budgets["items"]
        usd=next((x for x in items if x["currency"]=="USD"),{"revision":0})
        r=c.patch(P+"/money-budgets/USD",json={"expected_revision":usd["revision"],"daily_nanos":1000000000,"monthly_nanos":None})
        assert r.status_code==200,r.text
        assert preview(c,cid,body(imgs)).status_code==429
        assert submit(c,cid,b).status_code==429
        assert not calls and not history(c,cid)
