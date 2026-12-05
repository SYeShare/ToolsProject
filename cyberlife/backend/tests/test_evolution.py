from datetime import datetime,timezone,timedelta
from test_group import RecordingMock,client,roles,create,send,finish,member_patch
from test_social import path,relation
from cyberlife.maintenance import backup_database,restore_database
from test_channels import auth

def state(c,cid,rid):return c.get(path(cid,rid)+"/state").json()
def save(c,cid,rid,revision=0,**kw):
    return c.patch(path(cid,rid)+"/state",json={"expected_revision":revision,"action":"set","confirm":True,**kw})
def propose(c,cid,rid,**kw):
    return c.post(path(cid,rid)+"/relation-events",json={"target":"user","expected_revision":1,"label":"熟悉的朋友","affinity":68,"reason":"虚构剧情设定",**kw})
def review(c,cid,rid,p,decision="approve"):
    return c.post(path(cid,rid)+"/relation-events/"+p["id"]+"/review",json={"expected_revision":p["revision"],"decision":decision,"confirm":True})

def test_fictional_state_scope_expiry_lock_and_actual_context(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];other=create(c,[a],"private")["id"]
        assert not state(c,cid,a)["active"]
        r=save(c,cid,a,mood="quiet",energy=30,activity="虚构摄影场景",enabled=True,locked=True,hours=1)
        assert r.status_code==200,r.text
        r=r.json();assert r["active"] and r["locked"]
        assert save(c,cid,a,r["revision"],activity="修改").status_code==409
        assert not state(c,other,a)["active"]
        run,_=finish(c,send(c,cid,"摄影"));assert "虚构摄影场景" in provider.requests[-1].extra_context
        assert "虚构摄影场景" in run["used_contexts"][0]["text"]
        finish(c,send(c,other,"摄影"));assert not provider.requests[-1].extra_context
        async def clock_at(value):
            c.app.state.chat.evolution.clock=lambda:datetime.fromisoformat(value)
        c.portal.call(clock_at,r["expires_at"])
        assert not state(c,cid,a)["active"]
        finish(c,send(c,cid,"摄影"));assert not provider.requests[-1].extra_context
        c.portal.call(clock_at,(datetime.fromisoformat(r["as_of"])-timedelta(seconds=1)).isoformat())
        assert not state(c,cid,a)["active"]
        cleared=save(c,cid,a,r["revision"],action="clear").json()
        assert not cleared["active"] and not cleared["locked"] and cleared["activity"]==""

def test_relation_approval_revision_limits_and_rejoin(tmp_path):
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c);conv=create(c,[a,b,d]);cid=conv["id"]
        assert c.post(path(cid,a)+"/relations/user",json=relation()).status_code==200
        assert propose(c,cid,a,affinity=71).status_code==400
        p=propose(c,cid,a);assert p.status_code==200,p.text;p=p.json()
        assert c.get(path(cid,a)).json()["relations"][0]["affinity"]==65
        assert propose(c,cid,a).status_code==409
        assert review(c,cid,b,p).status_code==404
        q=propose(c,cid,a,affinity=64).json()
        assert review(c,cid,a,q,"reject").status_code==200
        assert review(c,cid,a,p).status_code==200
        r=c.get(path(cid,a)).json()["relations"][0]
        assert r["affinity"]==68 and r["note"]=="虚构设定" and r["enabled"]==1
        assert review(c,cid,a,p).status_code==409
        s=propose(c,cid,a,expected_revision=2,affinity=69).json()
        assert save(c,cid,a,mood="busy",enabled=True).status_code==200
        assert member_patch(c,conv,[b,d]).status_code==200
        assert c.get(path(cid,a)+"/state").status_code==404
        assert member_patch(c,conv,[a,b,d],revision=2).status_code==200
        assert not state(c,cid,a)["active"]
        assert not c.get(path(cid,a)+"/relation-events").json()["items"]
        assert review(c,cid,a,s).status_code==404

def test_evolution_restore_revokes_state_and_pending(tmp_path):
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"]
        assert save(c,cid,a,activity="虚构场景",enabled=True,locked=True).status_code==200
        assert c.post(path(cid,a)+"/relations/user",json=relation()).status_code==200
        p=propose(c,cid,a).json()
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,RecordingMock()) as c:
        auth(c)
        s=state(c,cid,a)
        assert not s["enabled"] and not s["locked"] and not s["active"]
        assert c.get(path(cid,a)+"/relation-events").json()["items"][0]["status"]=="stale"
        assert review(c,cid,a,p).status_code==409
        assert c.get(path(cid,a)).json()["relations"][0]["affinity"]==65
