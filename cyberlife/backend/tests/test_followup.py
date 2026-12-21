import httpx
import json
import pytest
from test_companion import Clock,client,tick,data,roles,create,history,policy,body,preview,submit,add,create_event,change,RecordingMock
from test_model_tools import client as gateway_client,setup,config,payload,run,stream,chunk,usage

PREVIEW="/api/v1/companion-jobs/preview"


def prepare(c):
    role=roles(c,1)[0]
    cid=create(c,[role],"private")["id"]
    assert policy(c,cid).status_code==200
    e=change(c,cid,create_event(c,cid,event_date="2026-11-27")).json()
    return cid,e,body(cid,kind="followup",event_id=e["id"],event_revision=e["revision"])


def test_followup_once(tmp_path):
    clock=Clock()
    provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        cid,e,b=prepare(c)
        first=preview(c,b)
        assert e["title"] in first["config"]["content"] and e["description"] not in first["config"]["content"]
        add(c,b)
        assert submit(c,b,first).status_code==409
        later={**b,"clock":"10:00"}
        assert c.post(PREVIEW,json=later).status_code==409
        clock.move(1);tick(c);tick(c)
        assert len(history(c,cid))==1 and not provider.requests
        assert data(c)["history"][0]["status"]=="sent"
        e=change(c,cid,e,title="更新说明").json()
        assert c.post(PREVIEW,json={**later,"event_revision":e["revision"]}).status_code==409
    with client(tmp_path,clock) as c:
        from test_scheduler import auth
        auth(c)
        assert c.post(PREVIEW,json={**later,"event_revision":e["revision"]}).status_code==409


@pytest.mark.parametrize("action",["done","cancel","move"])
def test_plan_update_only_stops_related_jobs(tmp_path,action):
    clock=Clock()
    with client(tmp_path,clock) as c:
        cid,e,b=prepare(c)
        pending=preview(c,b)
        add(c,b)
        add(c,body(cid,clock="11:00"))
        fields={"done":{"kind":"occurred"},"cancel":{"status":"rejected"},"move":{"event_date":"2026-11-28"}}[action]
        revised=change(c,cid,e,**fields).json()
        assert submit(c,b,pending).status_code==409
        assert sum(x["enabled"] for x in data(c)["items"])==1
        clock.move(1);tick(c)
        assert not history(c,cid)
        if action=="move":
            new={**b,"event_revision":revised["revision"]}
            assert c.post(PREVIEW,json={**new,"clock":"12:00"}).status_code==400
            add(c,{**new,"local_date":"2026-11-28"})
            clock.move(1440);tick(c)
            assert len(history(c,cid))==1


def test_respect_quiet_and_reject_old_preview(tmp_path):
    from test_group import send,finish
    from datetime import timedelta
    clock=Clock()
    with client(tmp_path,clock) as c:
        cid,e,b=prepare(c)
        finish(c,send(c,cid,"今天别打扰我"))
        def adjust():
            c.app.state.chat.db.execute("UPDATE messages SET created_at=? WHERE conversation_id=?",
                ((clock()-timedelta(hours=1)).isoformat(),cid))
        c.portal.call(adjust)
        add(c,b)
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="requested_quiet"
        assert len(history(c,cid))==2
        later={**b,"clock":"09:00"}
        old=preview(c,later)
        change(c,cid,e,event_date="2026-11-30")
        assert submit(c,later,old).status_code==409


def test_wait_for_user(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        cid,e,b=prepare(c)
        add(c,body(cid))
        add(c,{**b,"local_date":"2026-11-28"})
        clock.move(1);tick(c)
        clock.move(1440);tick(c)
        assert len(history(c,cid))==1
        assert data(c)["history"][0]["reason"]=="awaiting_reply"


@pytest.mark.parametrize("official",[True,False])
def test_auto_fetch(tmp_path,monkeypatch,official):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","role-test")
    monkeypatch.delenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY",raising=False)
    url="https://www.zhihu.com/question/123/answer/456"
    seen=[]
    def handler(req):
        if req.url.path.endswith("/tools/fetch"):
            assert req.url.host=="api.deepseek.com"
            assert json.loads(req.content)=={"url":url}
            seen.append(req.headers["Authorization"])
            return httpx.Response(200,json={"content":"PUBLIC_FIXTURE"})
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with gateway_client(tmp_path,handler) as c:
        m,cid=setup(c,official)
        assert config(c,provider="auto").status_code==200
        p=c.patch("/api/v1/conversations/"+cid+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True,"public_search":True}).json()
        result,_=run(c,cid,payload(c,m,content=url,tool_mode="off",tool_confirm=False,lookup_revision=p["revision"],page_url=url))
        assert result["turn_metrics"][0]["lookup"]["status"]==("completed" if official else "skipped")
        assert seen==(["Bearer role-test"] if official else [])
