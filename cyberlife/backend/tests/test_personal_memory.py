from datetime import date,timedelta
from test_group import RecordingMock,client,roles,create,send,finish,history
from test_memory import path
from test_group_gateway import setup,body,preview,submit,response,client as gateway_client

def root(cid):return "/api/v1/conversations/"+cid+"/life-events"
def create_event(c,cid,**kw):
    r=c.post(root(cid),json={"kind":"plan","title":"科幻电影计划","description":"准备看科幻电影",**kw})
    assert r.status_code==201,r.text
    return r.json()
def change(c,cid,e,status="approved",**kw):
    fields={k:e[k] for k in ("kind","title","description","event_date","valid_from","valid_until")}
    return c.patch(root(cid)+"/"+e["id"],json={**fields,"status":status,"expected_revision":e["revision"],"confirm":True,**kw})
def meta(c,cid,m,**kw):
    return c.patch(path(cid)+"/"+m["id"]+"/metadata",json={"category":"preference","expected_revision":m["revision"],"confirm":True,**kw})

def test_life_event_review_correction_expiry_and_delete(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        cid=create(c,[a],"private")["id"];other=create(c,[a],"private")["id"]
        e=create_event(c,cid)
        assert e["status"]=="pending" and e["event_date"] is None
        finish(c,send(c,cid,"科幻电影"));assert not provider.requests[-1].memories
        assert change(c,other,e).status_code==404
        approved=change(c,cid,e);assert approved.status_code==200,approved.text
        e2=approved.json()
        finish(c,send(c,cid,"科幻电影"));assert "科幻电影计划" in provider.requests[-1].memories[0]
        finish(c,send(c,other,"科幻电影"));assert not provider.requests[-1].memories
        assert change(c,cid,e).status_code==409
        changed=change(c,cid,e2,title="摄影计划",description="拍照").json()
        finish(c,send(c,cid,"摄影"));assert "摄影计划" in provider.requests[-1].memories[0]
        expired=change(c,cid,changed,valid_until="2000-01-01").json()
        finish(c,send(c,cid,"摄影"));assert not provider.requests[-1].memories
        assert c.request("DELETE",root(cid)+"/"+expired["id"],json={"expected_revision":expired["revision"],"confirm":True}).status_code==200
        assert not c.get(root(cid)).json()["items"]

def test_metadata_dates_and_group_join_scope(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        cid=create(c,[a,b])["id"]
        m=c.post(path(cid),json={"content":"电影 偏好"}).json()
        assert meta(c,cid,m,valid_from="2030-01-01",valid_until="2029-01-01").status_code==400
        r=meta(c,cid,m,valid_until="2000-01-01");assert r.status_code==200,r.text
        finish(c,send(c,cid,"电影",turns=1));assert not provider.requests[-1].memories
        source=history(c,cid)[0]
        e=create_event(c,cid,source_message_id=source["id"])
        e=change(c,cid,e).json()
        assert c.patch("/api/v1/conversations/"+cid+"/members",json={"expected_revision":1,"member_ids":[a,b,d]}).status_code==200
        finish(c,send(c,cid,"电影",turns=2,mention=d))
        assert not provider.requests[-2].memories and "科幻电影计划" in provider.requests[-1].memories[0]
        other=create(c,[a],"private")["id"]
        assert c.post(root(other),json={"kind":"plan","title":"跨会话","source_message_id":source["id"]}).status_code==404

def test_structured_data_not_sent_to_external_group(tmp_path):
    import json
    calls=[];provider=RecordingMock()
    def handler(req):
        calls.append(json.loads(req.content));return response("external")
    with gateway_client(tmp_path,handler,provider) as c:
        cid,ids,_=setup(c)
        m=c.post(path(cid),json={"content":"电影 STRUCTURED_SENTINEL"}).json()
        assert meta(c,cid,m).status_code==200
        e=create_event(c,cid,title="电影 EVENT_SENTINEL")
        assert change(c,cid,e).status_code==200
        b=body()
        p=preview(c,cid,b)
        finish(c,submit(c,cid,{**b,"group_approval":p["approval_token"]}))
        assert all("STRUCTURED_SENTINEL" not in json.dumps(x) and "EVENT_SENTINEL" not in json.dumps(x) for x in calls)
        assert not provider.requests[0].memories

def test_structured_restore_keeps_review_and_expiry(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    from test_channels import auth
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"]
        e=create_event(c,cid)
        approved=change(c,cid,e).json()
        m=c.post(path(cid),json={"content":"测试记忆"}).json()
        m=meta(c,cid,m,valid_until="2000-01-01").json()
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,RecordingMock()) as c:
        auth(c)
        assert c.get(root(cid)).json()["items"][0]["status"]=="approved"
        row=c.get(path(cid)).json()["items"][0]
        assert row["category"]=="preference" and row["valid_until"]=="2000-01-01"
        assert c.get("/api/v1/runtime").json()["paused"]

def test_legacy_proactive_grant_does_not_include_structured_memory(tmp_path):
    from cyberlife.scheduler import context_material
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"]
        m=c.post(path(cid),json={"content":"电影 PRIVATE_STRUCTURED"}).json()
        e=create_event(c,cid,title="电影 PRIVATE_EVENT")
        assert change(c,cid,e).status_code==200
        async def check():
            svc=c.app.state.chat
            snap=svc.snapshot(cid)
            cfg={"conversation_id":cid,"content":"电影","include_memory":True}
            assert "PRIVATE_STRUCTURED" in context_material(svc,cfg,snap)[0]
        c.portal.call(check)
        assert meta(c,cid,m).status_code==200
        async def check_new():
            svc=c.app.state.chat
            text,guard=context_material(svc,{"conversation_id":cid,"content":"电影","include_memory":True},svc.snapshot(cid))
            assert not text and not guard["memory"]
        c.portal.call(check_new)
