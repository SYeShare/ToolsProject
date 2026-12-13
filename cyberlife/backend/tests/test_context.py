import json
from uuid import uuid4
from cyberlife.memory import relevant
from test_group_gateway import client,response
from test_gateway import draft
from test_group import RecordingMock,roles,create,finish,history,send
from test_runtime import wait_for

def setup(c):
    a,b,d=roles(c)
    cfg=draft(secret_ref="")
    model=c.post("/api/v1/models",json=cfg).json()
    model=c.patch("/api/v1/models/"+model["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
    assert c.patch("/api/v1/characters/"+a,json={"expected_revision":1,"changed_fields":{"model_profile_id":model["id"]}}).status_code==200
    cid=create(c,[a],"private")["id"]
    return cid,a,b,model

def root(cid):
    return "/api/v1/conversations/"+cid

def body(m,**kw):
    return {"client_message_id":str(uuid4()),"content":"科幻电影推荐","approved_model_id":m["id"],"approved_model_revision":m["revision"],**kw}

def preview(c,cid,b):
    r=c.post(root(cid)+"/preview",json=b)
    assert r.status_code==200,r.text
    return r.json()

def submit(c,cid,b):
    return c.post(root(cid)+"/messages",json=b)

def add_memory(c,cid,text):
    r=c.post(root(cid)+"/memories",json={"content":text})
    assert r.status_code==201,r.text
    return r.json()

def relation(c,cid,a,**kw):
    return c.post(root(cid)+"/social/"+a+"/relations/user",json={"expected_revision":0,"label":"朋友","affinity":60,"note":"RELATION_SENTINEL","enabled":True,**kw})

def test_private_context_preview_and_scope(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(json.loads(req.content)) or response("fake"))) as c:
        cid,a,b,m=setup(c)
        other=create(c,[a],"private")["id"]
        assert add_memory(c,other,"科幻电影 PRIVATE_SENTINEL")
        add_memory(c,cid,"科幻电影 APPROVED_SENTINEL")
        pending=add_memory(c,cid,"科幻电影 PENDING_SENTINEL")
        assert c.patch(root(cid)+"/memories/"+pending["id"],json={"expected_revision":1,"content":pending["content"],"status":"pending"}).status_code==200
        add_memory(c,cid,"UNRELATED_SENTINEL")
        assert relation(c,cid,a).status_code==200
        assert c.post(root(cid)+"/social/"+a+"/diaries",json={"title":"测试","content":"DIARY_SENTINEL"}).status_code==201
        b1=body(m)
        p=preview(c,cid,b1)
        assert "APPROVED_SENTINEL" in p["context_text"] and "RELATION_SENTINEL" in p["context_text"]
        assert all(x not in p["context_text"] for x in ("PRIVATE_SENTINEL","PENDING_SENTINEL","UNRELATED_SENTINEL","DIARY_SENTINEL"))
        assert not calls and not history(c,cid)
        assert submit(c,cid,{**b1,"context_approval":"0"*64}).status_code==403
        assert submit(c,cid,{**b1,"content":"另一消息","context_approval":p["context_approval"]}).status_code==403
        assert not calls
        result,_=finish(c,submit(c,cid,b1))
        assert result["status"]=="completed" and "APPROVED_SENTINEL" not in calls[0]["messages"][0]["content"]
        b2=body(m)
        p=preview(c,cid,b2)
        accepted={**b2,"context_approval":p["context_approval"]}
        result,_=finish(c,submit(c,cid,accepted))
        assert result["status"]=="completed"
        assert calls[-1]["messages"][0]["content"].endswith(p["context_text"])
        assert submit(c,cid,accepted).json()["run_id"]==result["id"] and len(calls)==2

def test_context_revisions_and_retry(tmp_path):
    calls=[]
    def handler(req):
        calls.append(json.loads(req.content))
        return response("fake") if len(calls)>1 else __import__("httpx").Response(429)
    with client(tmp_path,handler) as c:
        cid,a,_,m=setup(c)
        memory=add_memory(c,cid,"科幻电影 OLD_SENTINEL")
        assert relation(c,cid,a).status_code==200
        b=body(m);p=preview(c,cid,b)
        assert c.patch(root(cid)+"/memories/"+memory["id"],json={"expected_revision":1,"content":"科幻电影 NEW_SENTINEL","status":"approved"}).status_code==200
        assert submit(c,cid,{**b,"context_approval":p["context_approval"]}).status_code==403
        p=preview(c,cid,b)
        assert relation(c,cid,a,expected_revision=1,enabled=False).status_code==200
        assert submit(c,cid,{**b,"context_approval":p["context_approval"]}).status_code==403
        p=preview(c,cid,b)
        assert "NEW_SENTINEL" in p["context_text"] and "RELATION_SENTINEL" not in p["context_text"]
        failed,_=finish(c,submit(c,cid,{**b,"context_approval":p["context_approval"]}))
        assert failed["error_code"]=="RATE_LIMITED"
        route="/api/v1/runs/"+failed["id"]+"/retry"
        key={"client_request_id":str(uuid4()),"approved_model_id":m["id"],"approved_model_revision":m["revision"]}
        assert c.post(route,json={**key,"context_approval":p["context_approval"]}).status_code==403
        rp=c.post(route+"/preview",json=key).json()
        assert "NEW_SENTINEL" in rp["context_text"]
        done,_=finish(c,c.post(route,json={**key,"context_approval":rp["context_approval"]}))
        assert done["status"]=="completed" and len(history(c,cid))==2 and len(calls)==2

def test_context_change_while_queued(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or response("fake")),RecordingMock(slow_on=1),max_parallel_runs=1) as c:
        cid,a,b,m=setup(c)
        blocker=create(c,[b],"private")["id"]
        first=send(c,blocker).json()["run_id"]
        wait_for(c,first,"running")
        mem=add_memory(c,cid,"科幻电影 QUEUED_SENTINEL")
        data=body(m);p=preview(c,cid,data)
        accepted=submit(c,cid,{**data,"context_approval":p["context_approval"]})
        assert accepted.status_code==202
        rid=accepted.json()["run_id"]
        assert c.get("/api/v1/runs/"+rid).json()["status"]=="queued"
        assert c.request("DELETE",root(cid)+"/memories/"+mem["id"],json={"expected_revision":1}).status_code==200
        c.post("/api/v1/runs/"+first+"/cancel",json={})
        c.get("/api/v1/runs/"+rid+"/events")
        assert c.get("/api/v1/runs/"+rid).json()["error_code"]=="REVISION_CONFLICT"
        assert not calls

def test_context_counted_in_budget(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(req) or response("fake")),daily_token_limit=1800) as c:
        cid,a,b,m=setup(c)
        add_memory(c,cid,"科幻电影 "+("资料"*280))
        data=body(m);p=preview(c,cid,data)
        assert p["context_text"]
        failed,_=finish(c,submit(c,cid,{**data,"context_approval":p["context_approval"]}))
        assert failed["error_code"]=="BUDGET_EXCEEDED"
        assert not calls

def test_preference_query_and_duplicate_guard(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(json.loads(req.content)) or response("fake"))) as c:
        cid,a,b,m=setup(c)
        add_memory(c,cid,"我喜欢羽毛球")
        add_memory(c,cid,"我的住址在杭州")
        add_memory(c,cid,"周一开例会")
        assert c.post(root(cid)+"/memories",json={"content":"我喜欢 羽毛球。"}).status_code==409
        data=body(m,content="你还记得我的爱好吗？")
        p=preview(c,cid,data)
        assert p["memory_count"]==1 and "羽毛球" in p["context_text"]
        done,_=finish(c,submit(c,cid,{**data,"context_approval":p["context_approval"]}))
        assert done["status"]=="completed" and done["context_memory_count"]==1
        assert "羽毛球" in calls[0]["messages"][0]["content"]
        assert "杭州" not in calls[0]["messages"][0]["content"]
        assert "例会" not in calls[0]["messages"][0]["content"]

def test_recall_topic_and_general_review():
    rows=[
        {"id":"1","updated_at":"1","content":"我喜欢摄影"},
        {"id":"2","updated_at":"2","content":"我每天散步"},
        {"id":"3","updated_at":"3","content":"我的住址在杭州"},
        {"id":"4","updated_at":"4","content":"我的工作是翻译"},
    ]
    for query in ("我的爱好","你还记得我的兴趣吗？","我喜欢什么","还记得我拍照吗"):
        assert relevant(rows,query)==[rows[0]]
    assert relevant(rows,"我的习惯")==[rows[1]]
    assert relevant(rows,"你记得我的生日吗？")==[]
    assert relevant(rows,"你还记得我的生日是什么时候？")==[]
    for query in ("你还记得我吗？","你对我了解多少","关于我的记忆"):
        assert relevant(rows,query)==rows[:0:-1]

def test_recall_utf8_boundary_skips_whole_oversize_memory():
    # 682 个汉字再加两个 ASCII 字符恰好占满 2048 字节。
    text="摄影"*341+"ab"
    fit={"id":"1","updated_at":"1","content":text}
    too_long={"id":"2","updated_at":"2","content":text+"c"}
    assert relevant([too_long],"摄影")==[]
    assert relevant([too_long,fit],"摄影")==[fit]
