from datetime import timedelta
from uuid import uuid4
from test_scheduler import Clock,client,tick,data,auth
from test_group import roles,create,RecordingMock,history
from test_personal_memory import create_event,change
from cyberlife.maintenance import backup_database,restore_database

def root(cid):return "/api/v1/conversations/"+cid+"/companion-policy"
def policy(c,cid,revision=0,**kw):
    return c.patch(root(cid),json={"expected_revision":revision,"enabled":True,"allow_greeting":True,"allow_event":True,"quiet_start":"22:00","quiet_end":"08:00","offset_minutes":480,"cooldown_minutes":120,"confirm":True,**kw})
def body(cid,revision=1,**kw):
    return {"conversation_id":cid,"expected_revision":revision,"kind":"greeting","local_date":"2026-11-27","clock":"08:01",**kw}
def preview(c,b):
    r=c.post("/api/v1/companion-jobs/preview",json=b);assert r.status_code==200,r.text
    return r.json()
def submit(c,b,p):
    return c.post("/api/v1/companion-jobs",json={**b,"id":str(uuid4()),"approval_token":p["approval_token"],"confirm":True})
def add(c,b):
    r=submit(c,b,preview(c,b));assert r.status_code==201,r.text
    return r.json()

def test_companion_policy_exact_preview_and_event_source(tmp_path):
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        a,b=roles(c,2);cid=create(c,[a],"private")["id"];other=create(c,[b],"private")["id"]
        assert not c.get(root(cid)).json()["enabled"]
        assert c.post("/api/v1/companion-jobs/preview",json=body(cid)).status_code==409
        p=policy(c,cid);assert p.status_code==200,p.text
        assert policy(c,cid).status_code==409
        assert policy(c,other,quiet_start="08:00",quiet_end="08:00").status_code==400
        assert not data(c)["items"]
        e=create_event(c,cid,event_date="2026-11-28")
        route="/api/v1/conversations/"+cid+"/companion-suggestions"
        assert not c.get(route).json()["items"]
        e=change(c,cid,e).json()
        assert c.get(route).json()["items"][0]["id"]==e["id"]
        b=body(cid,kind="event",event_id=e["id"],event_revision=e["revision"])
        p=preview(c,b);assert e["title"] in p["config"]["content"] and e["description"] not in p["config"]["content"]
        assert not data(c)["items"]
        assert submit(c,{**b,"clock":"08:02"},p).status_code==409
        r=submit(c,b,p);assert r.status_code==201,r.text;j=r.json()
        assert submit(c,b,p).status_code==409
        assert c.patch("/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":1,"config":p["config"]}).status_code==409
        assert change(c,cid,e,title="更正事件").status_code==200
        clock.move(1);tick(c)
        assert not history(c,cid) and not provider.requests
        assert data(c)["history"][0]["reason"]=="companion_source_changed"

def test_companion_daily_limits_pause_revoke_and_quiet(tmp_path):
    clock=Clock();provider=RecordingMock()
    with client(tmp_path,clock,provider) as c:
        ids=roles(c,4);cs=[create(c,[rid],"private")["id"] for rid in ids]
        for cid in cs:
            assert policy(c,cid).status_code==200
            assert c.post("/api/v1/companion-jobs/preview",json=body(cid,clock="23:00")).status_code==400
            add(c,body(cid))
        add(c,body(cs[0],clock="10:02"))
        clock.move(1);tick(c);tick(c)
        assert sum(len(history(c,cid)) for cid in cs)==3 and not provider.requests
        assert any(x["reason"]=="companion_daily_limit" for x in data(c)["history"])
        clock.move(121);tick(c)
        assert sum(len(history(c,cid)) for cid in cs)==3
        j=add(c,body(cs[0],clock="12:00"))
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert policy(c,cs[0],1).status_code==409
        assert policy(c,cs[0],1,enabled=False).status_code==200
        assert not next(x for x in data(c)["items"] if x["id"]==j["id"])["enabled"]
        c.post("/api/v1/runtime/pause",json={"paused":False})
        assert policy(c,cs[0],2).status_code==200
        j=add(c,body(cs[0],3,clock="12:01"))
        assert c.request("DELETE","/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":1}).status_code==200
        assert c.post("/api/v1/companion-jobs/preview",json=body(cs[0],3,clock="12:01")).status_code==409

def test_companion_restart_expiry_revision_and_restore(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,b=roles(c,2);cid=create(c,[a],"private")["id"]
        assert policy(c,cid).status_code==200
        add(c,body(cid))
        add(c,body(cid,clock="08:03"))
    clock.move(2)
    with client(tmp_path,clock) as c:
        auth(c);assert not history(c,cid)
        assert data(c)["history"][0]["reason"]=="expired"
        role=c.get("/api/v1/characters").json()["items"][0]
        role=next(x for x in c.get("/api/v1/characters").json()["items"] if x["id"]==a)
        r=c.patch("/api/v1/characters/"+a,json={"expected_revision":role["revision"],"changed_fields":{"style":"新风格"}})
        assert r.status_code==200,r.text
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="companion_revoked"
        assert not c.get(root(cid)).json()["active"]
        assert policy(c,cid,1).status_code==200
        add(c,body(cid,2,clock="08:05"))
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,clock) as c:
        auth(c);assert not c.get(root(cid)).json()["enabled"]
        assert not any(x["enabled"] for x in data(c)["items"])
        clock.move(2);tick(c);assert not history(c,cid)

def test_external_role_preview_stays_local(tmp_path):
    from datetime import datetime, timezone
    from test_gateway import client as remote_client
    from test_model_tools import setup
    calls=[]
    with remote_client(tmp_path,lambda req: calls.append(req)) as c:
        _,cid=setup(c,True)
        assert policy(c,cid).status_code==200
        tomorrow=(datetime.now(timezone.utc)+timedelta(days=1)).date().isoformat()
        assert preview(c,body(cid,local_date=tomorrow,clock="12:00"))["approval_token"]
        assert not calls
