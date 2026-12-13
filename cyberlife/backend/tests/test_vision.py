from uuid import uuid4
from cyberlife.providers import ModelEvent
from cyberlife.maintenance import backup_database,restore_database
from test_local import client,setup,send,run_events,history
from test_images import fixture
from test_media import auth

P="/api/v1"
class Capture:
    def __init__(self):self.requests=[]
    async def stream(self,request):
        self.requests.append(request)
        yield ModelEvent("delta","模拟附件接收")
        yield ModelEvent("finish")

def prepare(c):
    ch,cid=setup(c)
    mid=ch["model_profile_id"]
    cap=P+"/models/"+mid+"/vision-capability"
    assert c.get(cap).json()["enabled"] is False
    def add():
        r=c.post(P+"/media/images",content=fixture(),headers={"Content-Type":"image/png"})
        assert r.status_code==200,r.text
        return r.json()["id"]
    return cid,cap,[add(),add()]

def toggle(c,cap,enabled=True):
    p=c.get(cap).json()
    return c.patch(cap,json={"enabled":enabled,"expected_revision":p["revision"],"model_revision":p["model_revision"]})

def body(ids):
    return {"client_message_id":str(uuid4()),"content":"请查看图片","attachment_ids":ids}
def preview(c,cid,b):return c.post(P+"/conversations/"+cid+"/preview",json=b)
def submit(c,cid,b):return c.post(P+"/conversations/"+cid+"/messages",json=b)

def test_vision_attachment_confirmation_and_history(tmp_path):
    capture=Capture()
    with client(tmp_path,capture) as c:
        cid,cap,ids=prepare(c)
        b=body(ids)
        assert preview(c,cid,b).status_code==400
        assert toggle(c,cap).status_code==200
        p=preview(c,cid,b)
        assert p.status_code==200,p.text
        assert p.json()["local_only"] and [a["asset_id"] for a in p.json()["assets"]]==ids
        assert not history(c,cid)
        assert submit(c,cid,b).status_code==403
        b["vision_approval"]=p.json()["approval_token"]
        assert submit(c,cid,{**b,"attachment_ids":ids[::-1]}).status_code==403
        assert submit(c,cid,{**b,"content":"另一个问题"}).status_code==403
        assert submit(c,cid,{**b,"tool_mode":"universal","tool_confirm":True}).status_code==400
        r=submit(c,cid,b)
        assert r.status_code==202,r.text
        run_events(c,r.json()["run_id"])
        assert len(capture.requests)==1
        assert [a["asset_id"] for a in capture.requests[0].attachments]==ids
        assert not capture.requests[0].memories
        assert [a["asset_id"] for a in history(c,cid)[0]["attachments"]]==ids
        assert submit(c,cid,b).json()["run_id"]==r.json()["run_id"]
        assert submit(c,cid,{**b,"attachment_ids":ids[:1]}).status_code==409
        assert c.request("DELETE",P+"/media/images/"+ids[0],json={"confirm":True}).status_code==409
        r=send(c,cid,"下一轮文字")
        run_events(c,r.json()["run_id"])
        assert len(capture.requests)==2 and not capture.requests[-1].attachments
        assert all("attachments" not in x for x in capture.requests[-1].history)
    path=backup_database(tmp_path)
    restore_database(tmp_path,path)
    with client(tmp_path) as c:
        auth(c)
        assert not c.get(cap).json()["enabled"]
        assert [a["asset_id"] for a in history(c,cid)[0]["attachments"]]==ids

def test_failed_vision_run_keeps_its_retry_boundary(tmp_path):
    with client(tmp_path,daily_token_limit=1) as c:
        cid,cap,ids=prepare(c)
        assert toggle(c,cap).status_code==200
        b=body(ids)
        b["vision_approval"]=preview(c,cid,b).json()["approval_token"]
        rid=submit(c,cid,b).json()["run_id"]
        run_events(c,rid)
        run=c.get(P+"/runs/"+rid).json()
        assert run["status"]=="failed" and run["error_code"]=="BUDGET_EXCEEDED"
        assert run["vision"] is True
        assert c.get(P+"/conversations/"+cid).json()["latest_run"]["vision"] is True
        retry=c.post(P+"/runs/"+rid+"/retry",json={"client_request_id":str(uuid4())})
        assert retry.status_code==409 and "重新选图" in retry.json()["error"]["message"]
        text_id=send(c,cid,"普通文字").json()["run_id"]
        run_events(c,text_id)
        assert not c.get(P+"/runs/"+text_id).json().get("vision")


def test_vision_revocation_missing_duplicate_and_group(tmp_path):
    with client(tmp_path) as c:
        cid,cap,ids=prepare(c)
        assert toggle(c,cap).status_code==200
        assert preview(c,cid,body([ids[0],ids[0]])).status_code==400
        b=body(ids)
        p=preview(c,cid,b)
        assert p.status_code==200,p.text
        b["vision_approval"]=p.json()["approval_token"]
        assert toggle(c,cap,False).status_code==200
        assert submit(c,cid,b).status_code==400
        assert toggle(c,cap).status_code==200
        assert submit(c,cid,b).status_code==403
        assert preview(c,cid,body([str(uuid4())])).status_code==404
        assert not history(c,cid)
        ch1,_=setup(c);ch2,_=setup(c)
        r=c.post(P+"/conversations",json={"title":"群聊","kind":"group","member_ids":[ch1["id"],ch2["id"]]})
        assert r.status_code==201,r.text
        assert preview(c,r.json()["id"],body(ids)).status_code==400
