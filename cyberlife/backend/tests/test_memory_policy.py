import json
from uuid import uuid4
import httpx
from test_context import setup,body,root,submit,add_memory,relation
from test_group import create,finish,history,RecordingMock,send
from test_group_gateway import client,response,setup as setup_group,body as group_body,submit as group_submit
from test_runtime import wait_for

def grant(c,cid):
    route=root(cid)+"/memory-policy"
    p=c.post(route+"/preview",json={}).json()
    r=c.patch(route,json={"mode":"auto","expected_revision":p["revision"],"approval_token":p["approval_token"]})
    assert r.status_code==200,r.text
    assert r.json()["valid"]
    return r.json()

def test_auto_memory_omits_unrelated_topics(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(json.loads(req.content)) or response("fixture"))) as c:
        cid,_,_,_=setup(c)
        add_memory(c,cid,"我喜欢摄影")
        add_memory(c,cid,"我的住址在杭州")
        add_memory(c,cid,"周一开例会")
        grant(c,cid)
        for query,count in (("你还记得我的爱好吗？",1),("你记得我的生日吗？",0)):
            data={"client_message_id":str(uuid4()),"content":query,"auto_context":True}
            done,_=finish(c,submit(c,cid,data))
            assert done["status"]=="completed" and done["context_memory_count"]==count
            system=calls[-1]["messages"][0]["content"]
            assert ("摄影" in system)==bool(count)
            assert "杭州" not in system and "例会" not in system
        assert len(calls)==2

def test_auto_private_persistence_scope_and_audit(tmp_path):
    calls=[]
    handler=lambda req:(calls.append(json.loads(req.content)) or response("fixture"))
    with client(tmp_path,handler) as c:
        cid,a,b,m=setup(c)
        other=create(c,[a],"private")["id"]
        add_memory(c,other,"科幻电影 OTHER_SENTINEL")
        add_memory(c,cid,"科幻电影 FIRST_SENTINEL")
        assert relation(c,cid,a).status_code==200
        auto={"client_message_id":str(uuid4()),"content":"科幻电影","auto_context":True}
        assert submit(c,cid,auto).status_code==403
        assert c.patch(root(cid)+"/memory-policy",json={"mode":"auto","expected_revision":0}).status_code==403
        policy=grant(c,cid)
        assert submit(c,other,auto).status_code==403
        done,_=finish(c,submit(c,cid,auto))
        assert done["status"]=="completed"
        assert "FIRST_SENTINEL" in done["used_contexts"][0]["text"]
        assert "RELATION_SENTINEL" in done["used_contexts"][0]["text"]
        assert "OTHER_SENTINEL" not in calls[-1]["messages"][0]["content"]
        assert submit(c,cid,auto).json()["run_id"]==done["id"]
        assert len(calls)==1
        add_memory(c,cid,"科幻电影 NEXT_SENTINEL")
    with client(tmp_path,handler) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert c.get(root(cid)+"/memory-policy").json()["valid"]
        done,_=finish(c,submit(c,cid,{**auto,"client_message_id":str(uuid4())}))
        assert "NEXT_SENTINEL" in done["used_contexts"][0]["text"]
        assert "NEXT_SENTINEL" in calls[-1]["messages"][0]["content"]
        assert c.patch(root(cid)+"/memory-policy",json={"mode":"off","expected_revision":policy["revision"]}).status_code==200
        assert submit(c,cid,{**auto,"client_message_id":str(uuid4())}).status_code==403
        assert len(calls)==2

def test_auto_group_scope_and_changed_members(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(json.loads(req.content)) or response("fixture"))) as c:
        cid,ids,models=setup_group(c)
        a,b,d=ids
        private=create(c,[b],"private")["id"]
        add_memory(c,private,"电影 PRIVATE_SENTINEL")
        assert c.patch(root(cid)+"/members",json={"expected_revision":1,"member_ids":[a,b]}).status_code==200
        add_memory(c,cid,"电影 OLD_GROUP_SENTINEL")
        assert c.patch(root(cid)+"/members",json={"expected_revision":2,"member_ids":ids}).status_code==200
        add_memory(c,cid,"电影 NEW_GROUP_SENTINEL")
        grant(c,cid)
        payload={"client_message_id":str(uuid4()),"content":"电影","mention_ids":[b],"max_turns":2,"auto_context":True}
        done,_=finish(c,group_submit(c,cid,payload))
        assert done["status"]=="completed" and done["group_memory_deliveries"]==3
        assert "OLD_GROUP_SENTINEL" in done["used_contexts"][0]["text"] and "OLD_GROUP_SENTINEL" not in done["used_contexts"][1]["text"]
        assert all("PRIVATE_SENTINEL" not in x["messages"][0]["content"] for x in calls)
        assert c.patch(root(cid)+"/members",json={"expected_revision":3,"member_ids":[a,b]}).status_code==200
        assert not c.get(root(cid)+"/memory-policy").json()["valid"]
        assert group_submit(c,cid,{**payload,"client_message_id":str(uuid4())}).status_code==403
        assert len(calls)==2

def test_auto_revoked_while_queued(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or response("fixture")),RecordingMock(slow_on=1),max_parallel_runs=1) as c:
        cid,a,b,m=setup(c)
        policy=grant(c,cid)
        blocker=create(c,[b],"private")["id"]
        first=send(c,blocker).json()["run_id"]
        wait_for(c,first,"running")
        r=submit(c,cid,{"client_message_id":str(uuid4()),"content":"电影","auto_context":True})
        assert r.status_code==202
        rid=r.json()["run_id"]
        assert c.patch(root(cid)+"/memory-policy",json={"mode":"confirm","expected_revision":policy["revision"]}).status_code==200
        c.post("/api/v1/runs/"+first+"/cancel",json={})
        c.get("/api/v1/runs/"+rid+"/events")
        assert c.get("/api/v1/runs/"+rid).json()["error_code"]=="REVISION_CONFLICT"
        assert not calls

def test_default_preference_model_change_and_retry(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(429) if len(calls)==1 else response("fixture")
    with client(tmp_path,handler) as c:
        cid,a,b,m=setup(c)
        assert c.patch("/api/v1/memory-policy-default",json={"mode":"auto"}).status_code==200
        new=create(c,[a],"private")["id"]
        assert c.get(root(cid)+"/memory-policy").json()["mode"]=="off"
        preference=c.get(root(new)+"/memory-policy").json()
        assert preference["mode"]=="auto" and not preference["valid"]
        grant(c,new)
        add_memory(c,new,"科幻电影 RETRY_SENTINEL")
        b1={"client_message_id":str(uuid4()),"content":"科幻电影","auto_context":True}
        failed,_=finish(c,submit(c,new,b1))
        assert failed["error_code"]=="RATE_LIMITED"
        done,_=finish(c,c.post("/api/v1/runs/"+failed["id"]+"/retry",json={"client_request_id":str(uuid4()),"auto_context":True}))
        assert done["status"]=="completed" and "RETRY_SENTINEL" in done["used_contexts"][0]["text"]
        assert c.patch("/api/v1/characters/"+a,json={"expected_revision":2,"changed_fields":{"persona":"changed"}}).status_code==200
        assert not c.get(root(new)+"/memory-policy").json()["valid"]
        assert submit(c,new,{**b1,"client_message_id":str(uuid4())}).status_code==403
        assert len(calls)==2


def test_remember_approved_bindings_across_restart(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        return response("fixture")
    with client(tmp_path,handler) as c:
        group,ids,models=setup_group(c)
        cid=create(c,[ids[1]],"private")["id"]
        path=root(cid)+"/memory-policy"
        def bind(c,revision,i):
            r=c.patch("/api/v1/characters/"+ids[1],json={"expected_revision":revision,"changed_fields":{"model_profile_id":models[i][0]["id"]}})
            assert r.status_code==200,r.text
            return r.json()["revision"]
        def send_auto(c):
            return submit(c,cid,{"client_message_id":str(uuid4()),"content":"测试","auto_context":True})
        grant(c,cid)
        grant(c,group)
        assert bind(c,2,0)==2
        assert bind(c,2,1)==3
        assert send_auto(c).status_code==403 and not calls
        policy=grant(c,cid)
        assert not c.get(root(group)+"/memory-policy").json()["valid"]
        assert bind(c,3,0)==4
        assert c.get(root(group)+"/memory-policy").json()["valid"]
        assert finish(c,send_auto(c))[0]["status"]=="completed"
    with client(tmp_path,handler) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert bind(c,4,1)==5
        assert finish(c,send_auto(c))[0]["status"]=="completed"
        assert calls==["alpha.example.com","beta.example.com"]
        assert c.patch(path,json={"mode":"off","expected_revision":policy["revision"]}).status_code==200
        bind(c,5,0)
        assert send_auto(c).status_code==403 and len(calls)==2
