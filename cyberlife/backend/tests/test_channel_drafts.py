from uuid import uuid4
from test_channels import client,channel,event,review,send,account,auth

def bind(c,ch,role):
    res=c.patch("/api/v1/channels/"+ch["id"]+"/binding",json={"expected_revision":ch["revision"],"character_id":role["id"]})
    assert res.status_code==200,res.text
    return {**ch,"revision":res.json()["channel_revision"]}

def policy(c,external,enabled=True,limit=2):
    a=account(c,external);p=a["draft_policy"]
    res=c.patch("/api/v1/channel-accounts/"+a["id"]+"/draft-policy",json={"expected_revision":p["revision"],"expected_account_revision":a["revision"],"confirm":True,"enabled":enabled,"daily_limit":limit})
    assert res.status_code==200,res.text
    return res.json()

def request(c,ch,p,**kw):
    body={"id":str(uuid4()),"expected_revision":ch["revision"],"expected_policy_revision":max(1,p["revision"]),"confirm":True,"topic":"","source_id":None,**kw}
    return c.post("/api/v1/channels/"+ch["id"]+"/generate-draft",json=body),body

def test_qq_generation_scope_idempotency_and_quota(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch,_=channel(c)
        role=c.post("/api/v1/characters",json={"name":"测试角色","style":"温柔","persona":"PRIVATE_PERSONA_FIXTURE"}).json()
        ch=bind(c,ch,role)
        e=event(c,ch).json()
        assert request(c,ch,account(c,"mock-bot")["draft_policy"],source_id=e["id"])[0].status_code==409
        p=policy(c,"mock-bot",limit=2)
        other,_=channel(c,destination="other")
        other=bind(c,other,role)
        assert request(c,other,p,source_id=e["id"])[0].status_code==404
        res,b=request(c,ch,p,source_id=e["id"])
        assert res.status_code==200,res.text
        d=res.json()
        assert d["status"]=="pending" and d["mock_generation"]["character_id"]==role["id"]
        assert "你好呀" in d["content"] and "测试收件" in d["content"] and "PRIVATE_PERSONA_FIXTURE" not in d["content"]
        assert c.post("/api/v1/channels/"+ch["id"]+"/generate-draft",json=b).json()["id"]==d["id"]
        assert c.post("/api/v1/channels/"+ch["id"]+"/generate-draft",json={**b,"topic":"changed"}).status_code==409
        assert request(c,ch,p,source_id=e["id"])[0].status_code==409
        assert send(c,d).status_code==409
        e2=event(c,other,event_id="other-event").json()
        assert request(c,other,p,source_id=e2["id"])[0].status_code==200
        assert request(c,other,p,topic="no source")[0].status_code==429
        a=account(c,"mock-bot")
        assert a["draft_policy"]["used"]==2 and a["reads"]==2 and a["writes"]==0

def test_topic_policy_revoke_and_restore(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        auth(c);ch,_=channel(c,platform="x",account_id="123",destination="public")
        role=c.post("/api/v1/characters",json={"name":"本地角色"}).json()
        ch=bind(c,ch,role);p=policy(c,"123")
        res,_=request(c,ch,p,topic="主题测试")
        assert res.status_code==200,res.text
        d=res.json();assert d["status"]=="pending" and d["source_id"] is None
        a=review(c,d);assert a.status_code==200,a.text
        a=a.json()
        p=policy(c,"123",enabled=False,limit=0)
        assert send(c,a).status_code==409
        assert account(c,"123")["writes"]==0
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c);a=account(c,"123")
        assert not a["enabled"] and not a["draft_policy"]["enabled"] and a["draft_policy"]["used"]==1
        d=c.get("/api/v1/outbox").json()["items"][0]
        assert d["status"]=="pending" and d["mock_generation"]["character_id"]==role["id"]
        assert review(c,d).status_code==409

def test_article_topic_role_and_model_revision(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch,_=channel(c,platform="bilibili",mode="manual",account_id="test-up",destination="public",allow_read=False)
        p=policy(c,"test-up")
        assert request(c,ch,p,topic="测试文章")[0].status_code==409
        role=c.post("/api/v1/characters",json={"name":"文章角色"}).json()
        ch=bind(c,ch,role)
        res,_=request(c,ch,p,topic="测试文章")
        assert res.status_code==200,res.text
        d=res.json();assert len(d["content"])>=200 and len(d["title"])<=40 and d["status"]=="pending"
        a=review(c,d).json()
        async def mutate():
            c.app.state.chat.db.execute("UPDATE model_profiles SET revision=revision+1 WHERE id=?",(d["mock_generation"]["model_id"],))
        c.portal.call(mutate)
        assert c.get("/api/v1/outbox/"+a["id"]+"/approved-copy",params={"revision":a["revision"]}).status_code==409
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert request(c,ch,p,topic="暂停时拒绝")[0].status_code==409
        assert account(c,"test-up")["draft_policy"]["used"]==1
