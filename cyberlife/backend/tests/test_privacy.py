from test_group import RecordingMock,client,roles,create,send,finish,history
from test_memory_lineage import mem,share_body,preview as share_preview,submit as share_submit,rows,edit
from test_personal_memory import create_event,change
from test_social import path as social_path,relation
from test_evolution import save
from test_companion import policy
from cyberlife.maintenance import backup_database,restore_database
from test_channels import auth

def root(cid):return "/api/v1/conversations/"+cid+"/privacy"
def revision(c,cid):return c.get("/api/v1/conversations/"+cid).json()["revision"]
def preview(c,cid,b,suffix="/preview"):
    r=c.post(root(cid)+suffix,json=b);assert r.status_code==200,r.text
    return r.json()
def submit(c,cid,b,p,suffix="/apply"):
    return c.post(root(cid)+suffix,json={**b,"approval_token":p["approval_token"],"confirm":True})
def body(c,cid,action="delete",sections=None):return {"expected_revision":revision(c,cid),"action":action,"sections":sections if sections is not None else ["memories","events","social"]}

def test_export_delete_source_and_history_preservation(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];other=create(c,[b],"private")["id"]
        m=mem(c,cid,"摄影资料原记录");target=mem(c,other,"其他资料")
        b=share_body(m,other);copy=share_submit(c,cid,"share",b,share_preview(c,cid,"share",b)).json()
        e=change(c,cid,create_event(c,cid)).json()
        assert c.post(social_path(cid,a)+"/relations/user",json=relation()).status_code==200
        assert save(c,cid,a,enabled=True,activity="测试状态").status_code==200
        finish(c,send(c,cid,"聊天正文不在资料导出"))
        h=history(c,cid)
        x=c.post(root(cid)+"/export",json={"sections":["memories","events","social"]}).json()
        assert x["format"]=="cyberlife-personal-data-v1" and x["sections"]["memories"][0]["content"]==m["content"]
        assert "聊天正文不在资料导出" not in str(x) and "其他资料" not in str(x)
        assert "guard_json" not in str(x) and "model_profile_id" not in str(x)
        b=body(c,cid);p=preview(c,cid,b)
        assert p["counts"]["memories"]==1 and p["counts"]["outgoing_copies"]==1 and p["counts"]["events"]==1
        assert len(rows(c,cid))==1
        m=edit(c,cid,m,"更正摄影").json()
        assert submit(c,cid,b,p).status_code==409
        p=preview(c,cid,b)
        assert submit(c,cid,b,p).status_code==200
        assert not rows(c,cid) and set(rows(c,other))=={target["id"]}
        assert history(c,cid)==h
        assert not c.get(social_path(cid,a)).json()["relations"]
        assert not c.get("/api/v1/conversations/"+cid+"/life-events").json()["items"]
        assert c.get("/api/v1/conversations/"+cid+"/memory-policy").json()["mode"]=="off"
        audit=c.get(root(cid)+"/audit").json()["items"]
        assert audit[0]["action"]=="delete" and "更正摄影" not in str(audit)
        assert submit(c,cid,b,p).status_code==409

def test_pending_import_duplicate_and_restore(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];group=create(c,[a,b])["id"]
        b={"expected_revision":revision(c,cid),"memories":[{"content":"摄影新资料","category":"preference"}],"events":[{"kind":"plan","title":"摄影新计划","description":"拍照"}]}
        assert c.post(root(group)+"/import-preview",json=b).status_code==400
        p=preview(c,cid,b,"/import-preview")
        assert not rows(c,cid)
        assert submit(c,cid,{**b,"memories":[{"content":"改变资料"}]},p,"/import").status_code==409
        assert submit(c,cid,b,p,"/import").status_code==200
        m=list(rows(c,cid).values())[0]
        assert m["status"]=="pending" and m["category"]=="preference"
        assert c.get("/api/v1/conversations/"+cid+"/life-events").json()["items"][0]["status"]=="pending"
        finish(c,send(c,cid,"摄影"));assert not provider.requests[-1].memories
        assert c.post(root(cid)+"/import-preview",json=b).status_code==409
        assert c.post(root(cid)+"/import-preview",json={**b,"memories":[{"content":"测试","enabled":True}]}).status_code in (400,422)
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,RecordingMock()) as c:
        auth(c);assert list(rows(c,cid).values())[0]["status"]=="pending"
        assert c.get(root(cid)+"/audit").json()["items"][0]["action"]=="import"

def test_revoke_preserves_data_and_disables_policy(tmp_path):
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];other=create(c,[b],"private")["id"]
        m=mem(c,cid,"摄影资料");b=share_body(m,other);copy=share_submit(c,cid,"share",b,share_preview(c,cid,"share",b)).json()
        assert policy(c,cid).status_code==200
        assert save(c,cid,a,enabled=True,activity="场景").status_code==200
        b=body(c,cid,"revoke",[]);p=preview(c,cid,b)
        assert p["counts"]=={} and p["shared_copies"]==1
        assert submit(c,cid,b,p).status_code==200
        assert rows(c,cid)[m["id"]]["content"]==m["content"]
        assert rows(c,other)[copy["id"]]["status"]=="rejected"
        assert not c.get("/api/v1/conversations/"+cid+"/companion-policy").json()["enabled"]
        assert not c.get(social_path(cid,a)+"/state").json()["active"]
        assert c.get("/api/v1/conversations/"+cid+"/info-policy").json()["mode"]=="off"
        assert revision(c,cid)==2
