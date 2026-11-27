import json
from uuid import uuid4
from test_group_gateway import setup,body,preview,submit,response,client
from test_group import finish,create,RecordingMock,history
from test_context import setup as private_setup,body as private_body,submit as private_submit,root,add_memory
from test_drafts import draft_body,draft_preview,draft_start,end,text_response

def test_group_memory_explicit_and_new_member_scope(tmp_path):
    calls=[]
    provider=RecordingMock()
    def handler(req):
        calls.append((req.url.host,json.loads(req.content)))
        return response("generic")
    with client(tmp_path,handler,provider) as c:
        cid,ids,_=setup(c)
        a,b,d=ids
        private=create(c,[a],"private")["id"]
        add_memory(c,private,"电影 PRIVATE_SENTINEL")
        assert c.patch(root(cid)+"/members",json={"expected_revision":1,"member_ids":[a,b]}).status_code==200
        old=add_memory(c,cid,"电影 OLD_GROUP_SENTINEL")
        assert c.patch(root(cid)+"/members",json={"expected_revision":2,"member_ids":ids}).status_code==200
        new=add_memory(c,cid,"电影 NEW_GROUP_SENTINEL")
        pending=add_memory(c,cid,"电影 PENDING_SENTINEL")
        assert c.patch(root(cid)+"/memories/"+pending["id"],json={"expected_revision":1,"content":pending["content"],"status":"pending"}).status_code==200
        plain=body(content="电影",mention_ids=[b],max_turns=2)
        p=preview(c,cid,plain)
        assert all(t["memory_count"]==0 for t in p["turns"])
        selected={**plain,"include_group_memory":True}
        assert submit(c,cid,{**selected,"group_approval":p["approval_token"]}).status_code==403
        p=preview(c,cid,selected)
        assert [t["memory_count"] for t in p["turns"]]==[2,1]
        assert "OLD_GROUP_SENTINEL" in p["turns"][0]["context_text"]
        assert "OLD_GROUP_SENTINEL" not in p["turns"][1]["context_text"]
        assert all("PRIVATE_SENTINEL" not in t["context_text"] and "PENDING_SENTINEL" not in t["context_text"] for t in p["turns"])
        assert c.patch(root(cid)+"/memories/"+new["id"],json={"expected_revision":1,"content":"电影 NEW_UPDATED_SENTINEL","status":"approved"}).status_code==200
        assert submit(c,cid,{**selected,"group_approval":p["approval_token"]}).status_code==403
        assert not calls
        p=preview(c,cid,selected)
        done,_=finish(c,submit(c,cid,{**selected,"group_approval":p["approval_token"]}))
        assert done["status"]=="completed" and done["group_memory_deliveries"]==3
        assert [x[0] for x in calls]==["alpha.example.com","beta.example.com"]
        for i,(_,payload) in enumerate(calls):
            assert payload["messages"][0]["content"].endswith(p["turns"][i]["context_text"])
        assert "OLD_GROUP_SENTINEL" not in json.dumps(calls[1][1],ensure_ascii=False)

def test_group_memory_changed_after_queue(tmp_path):
    calls=[]
    provider=RecordingMock(slow_on=1)
    with client(tmp_path,lambda req:(calls.append(req) or response("generic")),provider,max_parallel_runs=1) as c:
        cid,ids,_=setup(c)
        mem=add_memory(c,cid,"电影 SENTINEL")
        b=body(content="电影",include_group_memory=True)
        p=preview(c,cid,b)
        rid=submit(c,cid,{**b,"group_approval":p["approval_token"]}).json()["run_id"]
        from test_runtime import wait_for
        wait_for(c,rid,"running")
        assert c.request("DELETE",root(cid)+"/memories/"+mem["id"],json={"expected_revision":1}).status_code==200
        # Cancel the delayed first Mock only via whole run? It finishes naturally after 10s.
        c.get("/api/v1/runs/"+rid+"/events")
        result=c.get("/api/v1/runs/"+rid).json()
        assert result["error_code"]=="REVISION_CONFLICT" and result["completed_turns"]==1
        assert not calls

def test_historical_draft_sources_and_scope(tmp_path):
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append(data)
        return text_response("提炼后的爱好") if "仅从下面这条用户消息" in data["messages"][0]["content"] else text_response("普通回复")
    with client(tmp_path,handler) as c:
        cid,a,b,m=private_setup(c)
        for text in ["旧爱好羽毛球","新的消息"]:
            finish(c,private_submit(c,cid,private_body(m,content=text)))
        other=create(c,[a],"private")["id"]
        finish(c,private_submit(c,other,private_body(m,content="其他会话")))
        rows=c.get(root(cid)+"/drafts/sources?kind=memory").json()["items"]
        assert [x["excerpt"] for x in rows]==["新的消息","旧爱好羽毛球"]
        assert len(c.get(root(cid)+"/drafts/sources?kind=diary").json()["items"])==2
        bad={**draft_body(),"source_id":history(c,other)[0]["id"]}
        assert c.post(root(cid)+"/drafts/preview",json=bad).status_code==400
        bad["source_id"]=history(c,cid)[1]["id"]
        assert c.post(root(cid)+"/drafts/preview",json=bad).status_code==400
        b={**draft_body(),"source_id":rows[1]["id"]}
        p=draft_preview(c,cid,b)
        assert p["source_text"]=="旧爱好羽毛球"
        assert c.post(root(cid)+"/drafts",json={**b,"source_id":rows[0]["id"],"approval_token":p["approval_token"]}).status_code==403
        rid=draft_start(c,cid,b,p)
        done=end(c,rid)
        assert done["draft"]["outcome"]=="created" and len(history(c,cid))==4
        assert calls[-1]["messages"][-1]["content"]=="旧爱好羽毛球"
        assert draft_start(c,cid,b,p)==rid
        assert c.post(root(cid)+"/drafts",json={**b,"source_id":rows[0]["id"],"approval_token":p["approval_token"]}).status_code==409
        assert c.get(root(cid)+"/drafts/sources?kind=memory").json()["items"][1]["has_draft"]
