import json
from uuid import uuid4

from test_context import setup,body,root,submit,add_memory,relation
from test_group import create,finish,roles,send
from test_group_gateway import client,response
from test_memory_policy import grant


def promote(c,cid,*items,enabled=True):
    token=c.post(root(cid)+"/memory-policy/preview",json={}).json()["approval_token"]
    return c.patch(root(cid)+"/role-memory",json={"revisions":{m["id"]:m["revision"] for m in items},
        "enabled":enabled,"approval_token":token})


def test_private_role_scope(tmp_path):
    calls=[]
    handler=lambda req:(calls.append(json.loads(req.content)) or response("fixture"))
    with client(tmp_path,handler) as c:
        a,rid,other,model=setup(c)
        first=add_memory(c,a,"我喜欢摄影 PHOTO_SENTINEL")
        second=add_memory(c,a,"我的生日是七月 BIRTH_SENTINEL")
        add_memory(c,a,"摄影 SECRET_SENTINEL")
        assert relation(c,a,rid).status_code==200
        assert promote(c,a,first,{**second,"revision":99}).status_code==409
        assert not c.get(root(a)+"/role-memory").json()["active"]
        assert promote(c,a,first,second).status_code==200
        b=create(c,[rid],"private")["id"]
        add_memory(c,b,"摄影 TARGET_SECRET")
        assert c.get(root(b)+"/memory-policy").json()["role_only"]
        def ask():
            run,_=finish(c,submit(c,b,body(model,content="我喜欢摄影吗？")))
            assert run["status"]=="completed",run
            raw=json.dumps(calls[-1]["messages"])
            assert all(x not in raw for x in ("SECRET_SENTINEL","TARGET_SECRET","RELATION_SENTINEL","BIRTH_SENTINEL"))
            return run,"PHOTO_SENTINEL" in raw
        run,hit=ask()
        assert hit
        assert run["used_contexts"][0]["sources"][0]["conversation"]==a
        assert run["used_contexts"][0]["sources"][0]["scope"]=="role"
        assert first["id"] not in json.dumps(calls[-1])
    with client(tmp_path,handler) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert ask()[1]
        assert promote(c,a,first,enabled=False).status_code==200
        assert not ask()[1]
        assert promote(c,a,first).status_code==200
        assert c.patch(root(b)+"/memory-policy",json={"mode":"off","expected_revision":0}).status_code==200
        assert not ask()[1]
        grant(c,b)
        run,_=finish(c,submit(c,b,{"client_message_id":str(uuid4()),"content":"摄影","auto_context":True}))
        assert run["status"]=="completed"
        assert "PHOTO_SENTINEL" in json.dumps(calls[-1])
        assert c.request("DELETE",root(a)+"/memories/"+first["id"],json={"expected_revision":first["revision"]}).status_code in (200,204)
        run,_=finish(c,submit(c,b,{"client_message_id":str(uuid4()),"content":"摄影","auto_context":True}))
        assert run["status"]=="completed" and "PHOTO_SENTINEL" not in json.dumps(calls[-1])
        assert c.patch(root(a)+"/memories/"+second["id"],json={"expected_revision":second["revision"],"content":"生日已更正","status":"approved"}).status_code==200
        assert second["id"] not in c.get(root(a)+"/role-memory").json()["active"]


def test_local_role_isolation(tmp_path):
    with client(tmp_path,lambda _:None) as c:
        r,s=roles(c,2)
        a,b,d=[create(c,[x],"private")["id"] for x in (r,r,s)]
        group=create(c,[r,s])["id"]
        m=add_memory(c,a,"我喜欢摄影 PHOTO_SENTINEL")
        assert promote(c,a,m).status_code==200
        assert promote(c,group,m).status_code==400
        from cyberlife.scheduler import context_material
        svc=c.app.state.chat
        text,_=c.portal.call(lambda: context_material(svc,dict(conversation_id=b,include_memory=True,content="摄影"),svc.snapshot(b)))
        assert "PHOTO_SENTINEL" not in text
        for cid in (b,d,group):
            run,_=finish(c,send(c,cid,"摄影"))
            assert run["status"]=="completed"
            assert ("PHOTO_SENTINEL" in json.dumps(run["used_contexts"]))==(cid==b)


def test_grant_target_and_review(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:(calls.append(json.loads(req.content)) or response("ok"))) as c:
        a,rid,other,model=setup(c)
        m=add_memory(c,a,"摄影 PHOTO_SENTINEL")
        path=root(a)+"/role-memory"
        assert c.patch(path,json=dict(enabled=True,revisions={m["id"]:1})).status_code==403
        assert promote(c,a,m).status_code==200
        b=create(c,[rid],"private")["id"]
        assert c.patch("/api/v1/characters/"+other,json={"expected_revision":1,"changed_fields":{"model_profile_id":model["id"]}}).status_code==200
        other_cid=create(c,[other],"private")["id"]
        run,_=finish(c,submit(c,other_cid,body(model,content="摄影")))
        assert run["status"]=="completed" and "PHOTO_SENTINEL" not in json.dumps(calls[-1])
        assert c.patch("/api/v1/characters/"+rid,json={"expected_revision":2,"changed_fields":{"persona":"新设定"}}).status_code==200
        assert not c.get(path).json()["active"]
        run,_=finish(c,submit(c,b,body(model,content="摄影")))
        assert run["status"]=="completed" and "PHOTO_SENTINEL" not in json.dumps(calls[-1])
