from datetime import datetime,timezone,timedelta
from test_group import RecordingMock,client,roles,create,send,finish
from test_memory import path
from test_personal_memory import meta
from cyberlife.maintenance import backup_database,restore_database
from test_channels import auth

def mem(c,cid,text,**kw):
    m=c.post(path(cid),json={"content":text}).json()
    r=meta(c,cid,m,**kw);assert r.status_code==200,r.text
    return r.json()
def merge_body(a,b,**kw):
    return {"sources":[{"memory_id":x["id"],"revision":x["revision"]} for x in (a,b)],"content":"喜欢科幻电影与摄影","reason":"用户更正",**kw}
def share_body(m,target,**kw):
    return {"memory_id":m["id"],"expected_revision":m["revision"],"target_conversation_id":target,"valid_until":(datetime.now(timezone.utc).date()+timedelta(days=7)).isoformat(),**kw}
def preview(c,cid,kind,b):
    r=c.post(path(cid)+"/"+kind+"-preview",json=b);assert r.status_code==200,r.text
    return r.json()["approval_token"]
def submit(c,cid,kind,b,t):
    return c.post(path(cid)+"/"+kind,json={**b,"approval_token":t,"confirm":True})
def lineage(c,cid):
    return c.get("/api/v1/conversations/"+cid+"/memory-lineage").json()
def edit(c,cid,m,content=None,status="approved"):
    return c.patch(path(cid)+"/"+m["id"],json={"expected_revision":m["revision"],"content":content or m["content"],"status":status})
def rows(c,cid):
    return {m["id"]:m for m in c.get(path(cid)).json()["items"]}

def test_merge_confirm_source_revision_and_readonly(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];other=create(c,[b],"private")["id"]
        x=mem(c,cid,"喜欢科幻电影");y=mem(c,cid,"喜欢摄影")
        body=merge_body(x,y)
        token=preview(c,cid,"merge",body)
        assert not lineage(c,cid)["merges"]
        assert submit(c,cid,"merge",{**body,"reason":"改变理由"},token).status_code==409
        z=submit(c,cid,"merge",body,token)
        assert z.status_code==200,z.text
        z=z.json();assert z["category"]=="preference" and z["content"]==body["content"]
        r=rows(c,cid);assert r[x["id"]]["superseded"] and r[y["id"]]["status"]=="rejected"
        assert edit(c,cid,r[x["id"]]).status_code==409
        assert meta(c,cid,r[y["id"]]).status_code==409
        assert submit(c,cid,"merge",body,token).status_code==409
        assert c.post(path(other)+"/merge-preview",json=body).status_code==404
        finish(c,send(c,cid,"科幻电影摄影"));assert provider.requests[-1].memories==(body["content"],)
        l=lineage(c,cid);assert {i["source_id"] for i in l["merges"]}=={x["id"],y["id"]}
        assert any(i["action"]=="update" for i in l["audit"]) and all("content" not in i for i in l["audit"])

def test_share_source_change_delete_revoke_and_scope(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];other=create(c,[b],"private")["id"];third=create(c,[d],"private")["id"];group=create(c,[a,b])["id"]
        x=mem(c,cid,"喜欢摄影")
        assert c.post(path(cid)+"/share-preview",json=share_body(x,group)).status_code==400
        body=share_body(x,other);token=preview(c,cid,"share",body)
        assert submit(c,cid,"share",{**body,"target_conversation_id":third},token).status_code==409
        r=submit(c,cid,"share",body,token);assert r.status_code==200,r.text
        copy=r.json();assert copy["share_source_id"]==x["id"] and copy["share_source_valid"]
        assert edit(c,other,copy).status_code==409
        assert c.post(path(other)+"/share-preview",json=share_body(copy,third)).status_code==409
        finish(c,send(c,other,"摄影"));assert provider.requests[-1].memories==("喜欢摄影",)
        finish(c,send(c,third,"摄影"));assert not provider.requests[-1].memories
        x=edit(c,cid,x,"喜欢电影").json()
        finish(c,send(c,other,"摄影"));assert not provider.requests[-1].memories
        assert not rows(c,other)[copy["id"]]["share_source_valid"]
        assert c.request("DELETE","/api/v1/conversations/"+cid+"/memory-shares/"+copy["id"],json={"expected_revision":copy["revision"],"confirm":True}).status_code==200
        assert copy["id"] not in rows(c,other)
        body=share_body(x,other);copy=submit(c,cid,"share",body,preview(c,cid,"share",body)).json()
        assert c.request("DELETE",path(cid)+"/"+x["id"],json={"expected_revision":x["revision"]}).status_code==200
        assert not rows(c,other)[copy["id"]]["share_source_valid"]
        finish(c,send(c,other,"电影"));assert not provider.requests[-1].memories

def test_share_restore_revokes_and_merge_dates_guard(tmp_path):
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c);cid=create(c,[a],"private")["id"];other=create(c,[b],"private")["id"]
        x=mem(c,cid,"喜欢摄影");y=mem(c,cid,"喜欢电影",category="fact")
        assert c.post(path(cid)+"/merge-preview",json=merge_body(x,y)).status_code==400
        body=share_body(x,other);copy=submit(c,cid,"share",body,preview(c,cid,"share",body)).json()
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,RecordingMock()) as c:
        auth(c);r=rows(c,other)[copy["id"]]
        assert r["status"]=="rejected" and not r["share_source_valid"]
        assert lineage(c,cid)["shares"][0]["target_id"]==copy["id"]
        assert edit(c,other,r).status_code==409
