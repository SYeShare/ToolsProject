from test_channels import client,channel,draft,review,send,account,auth

def setup(c):
    ch,_=channel(c,platform="bilibili",mode="manual",account_id="test-up",destination="public",allow_read=False)
    return ch

def article(c,ch):
    return draft(c,ch,title="测试文章",content="隔离测试正文。"*40)

def params(c,d,**changes):
    return c.patch("/api/v1/outbox/"+d["id"]+"/article",json={"expected_revision":d["revision"],"category":123,"summary":"隔离测试简介。"*40,"tags":["测试","草稿"],"original":False,"close_reply":False,**changes})

def copy(c,d):
    return c.get("/api/v1/outbox/"+d["id"]+"/approved-copy",params={"revision":d["revision"]})

def submit(c,d,aid="456"):
    return c.post("/api/v1/outbox/"+d["id"]+"/article-submission",json={"expected_revision":d["revision"],"article_id":aid,"note":"隔离人工记录","confirm":True})

def status(c,d,state,**changes):
    return c.patch("/api/v1/outbox/"+d["id"]+"/article-submission",json={"expected_revision":d["bilibili_submission"]["revision"],"state":state,"note":"隔离状态确认","confirm":True,**changes})

def test_article_params_digest_copy_and_review(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch=setup(c);d=article(c,ch)
        assert copy(c,d).status_code==409
        assert params(c,d,tags=["x","x"]).status_code==400
        assert params(c,d,summary=" "*200).status_code==400
        p=params(c,d);assert p.status_code==200,p.text
        d2=p.json();assert d2["review_digest"]!=d["review_digest"]
        assert review(c,d).status_code==409
        a=review(c,d2).json();assert a["status"]=="approved"
        payload=copy(c,a).json()["payload"]
        assert payload["category"]==123 and payload["template_id"]==5 and payload["tags"]=="测试,草稿"
        assert payload["content"].startswith("[AI辅助] ")
        edited=params(c,a,close_reply=True).json()
        assert edited["status"]=="pending" and edited["review_digest"]!=a["review_digest"]
        assert copy(c,a).status_code==409 and submit(c,a).status_code==409
        a=review(c,edited).json();assert copy(c,a).json()["payload"]["up_closed_reply"]==1
        assert send(c,a).status_code==409
        assert c.post("/api/v1/outbox/"+a["id"]+"/resolve",json={"expected_revision":a["revision"],"decision":"manual_done","note":"bypass"}).status_code==409

def test_manual_submission_state_quota_and_restore(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        auth(c);ch=setup(c)
        d=review(c,params(c,article(c,ch)).json()).json()
        res=submit(c,d);assert res.status_code==200,res.text
        submitted=res.json()
        assert submitted["status"]=="manual_done" and submitted["external_id"] is None
        assert submitted["bilibili_submission"]["state"]=="submitted"
        assert submit(c,d).status_code==409 and copy(c,d).status_code==409
        other=review(c,params(c,article(c,ch)).json()).json()
        assert submit(c,other).status_code==409
        assert account(c,"test-up")["writes"]==1
        r=status(c,submitted,"reviewing");assert r.status_code==200,r.text
        checking=r.json()
        assert status(c,submitted,"published").status_code==409
        done=status(c,checking,"published").json()
        assert done["bilibili_submission"]["state"]=="published"
        assert status(c,done,"rejected").status_code==409
        assert account(c,"test-up")["writes"]==1
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c);assert not account(c,"test-up")["enabled"]
        assert account(c,"test-up")["writes"]==1
        d=next(x for x in c.get("/api/v1/outbox").json()["items"] if x["id"]==done["id"])
        assert d["bilibili_submission"]["state"]=="published"
        assert submit(c,other,"999").status_code==409

def test_article_scope_and_boundaries(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch=setup(c)
        x,_=channel(c,platform="x",mode="mock",destination="public")
        assert params(c,draft(c,x)).status_code==403
        assert params(c,draft(c,ch,title="长"*41,content="正文"*200)).status_code==400
        assert params(c,draft(c,ch,content="短")).status_code==400
        assert params(c,draft(c,ch,content="文"*40000)).status_code==400
        d=params(c,article(c,ch)).json()
        a=review(c,d).json()
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert copy(c,a).status_code==409
        assert submit(c,a).status_code==409
        assert account(c,"test-up")["writes"]==0
