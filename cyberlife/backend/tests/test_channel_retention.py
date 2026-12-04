from datetime import datetime,timedelta,timezone
from test_channels import client,channel,event,draft,review,send,account,policy,auth
from test_channel_governance import path,preview,redact,query,age
from test_bilibili_article import setup as article_channel,article,params,submit,status

def draft_preview(c,ch):
    r=c.post(path(ch,"draft-redaction-preview"),json={"retention_days":30})
    assert r.status_code==200,r.text
    return r.json()

def clean(c,ch,p):
    return c.post(path(ch,"redact-drafts"),json={"retention_days":p["retention_days"],"approval_token":p["approval_token"],"confirm":True})

def age_drafts(c,*ids):
    async def update():
        for oid in ids:
            c.app.state.chat.db.execute("UPDATE outbox SET updated_at=? WHERE id=?",("2020-01-01T00:00:00+00:00",oid))
            c.app.state.chat.db.execute("UPDATE bilibili_submissions SET updated_at=? WHERE outbox_id=?",("2020-01-01T00:00:00+00:00",oid))
    c.portal.call(update)

def retention(c,ch,**kw):
    return c.put(path(ch,"retention"),json={"expected_revision":0,"days":30,"enabled":True,"confirm":True,**kw})

def test_terminal_redaction_reference_and_no_revival(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        auth(c);ch,_=channel(c,platform="x",account_id="123",destination="public")
        e=event(c,ch,content="TEST_PRIVATE_EVENT").json();age(c,e["id"])
        d=draft(c,ch,e["id"],content="TEST_PRIVATE_DRAFT")
        rejected=review(c,d,"reject").json();age_drafts(c,rejected["id"])
        other=draft(c,ch,e["id"]);age_drafts(c,other["id"])
        assert not preview(c,ch)["count"]
        p=draft_preview(c,ch);assert p["count"]==1
        edited=c.patch("/api/v1/outbox/"+d["id"],json={"expected_revision":rejected["revision"],"title":"changed","content":"new text"})
        assert edited.status_code==200
        assert clean(c,ch,p).status_code==409
        d=review(c,edited.json(),"reject").json();age_drafts(c,d["id"])
        assert clean(c,ch,draft_preview(c,ch)).json()["redacted"]==1
        rows={x["id"]:x for x in c.get("/api/v1/outbox").json()["items"]}
        redacted=rows[d["id"]];assert redacted["redacted_at"] and redacted["content"]==redacted["title"]==""
        assert review(c,redacted).status_code==409
        assert c.patch("/api/v1/outbox/"+d["id"],json={"expected_revision":redacted["revision"],"title":"restore","content":"restore"}).status_code==409
        assert not preview(c,ch)["count"]
        d2=review(c,other,"reject").json();age_drafts(c,d2["id"])
        assert clean(c,ch,draft_preview(c,ch)).json()["redacted"]==1
        assert redact(c,ch,preview(c,ch)).json()["redacted"]==1
        assert event(c,ch,content="TEST_PRIVATE_EVENT").status_code==409
        assert query(c,ch,"drafts",status="redacted")["items"]
        assert account(c,"123")["reads"]==1 and account(c,"123")["writes"]==0
    b=backup_database(tmp_path);restore_database(tmp_path,b)
    with client(tmp_path) as c:
        auth(c);assert len(query(c,ch,"drafts",status="redacted")["items"])==2

def test_bilibili_pending_review_protected_and_receipt_preserved(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        auth(c);ch=article_channel(c)
        d=review(c,params(c,article(c,ch)).json()).json()
        done=submit(c,d).json();age_drafts(c,done["id"])
        assert draft_preview(c,ch)["count"]==0
        published=status(c,done,"published").json();age_drafts(c,published["id"])
        assert clean(c,ch,draft_preview(c,ch)).json()["redacted"]==1
        row=c.get("/api/v1/outbox").json()["items"][0]
        assert row["redacted_at"] and row["bilibili_params"] is None and row["bilibili_submission"]["article_id"]=="456"
        assert row["bilibili_submission"]["note"]=="[已脱敏]"
        assert account(c,"test-up")["writes"]==1
        assert status(c,row,"rejected").status_code==409
    b=backup_database(tmp_path);restore_database(tmp_path,b)
    with client(tmp_path) as c:
        auth(c);assert c.get("/api/v1/outbox").json()["items"][0]["redacted_at"]

def test_automatic_retention_pause_daily_revoke_and_restore(tmp_path):
    from test_scheduler import Clock,client as clock_client,tick
    from cyberlife.maintenance import backup_database,restore_database
    clock=Clock()
    with clock_client(tmp_path,clock) as c:
        auth(c);ch,_=channel(c,platform="x",account_id="123",destination="public")
        e=event(c,ch).json();age(c,e["id"])
        assert c.get(path(ch,"retention")).json()["enabled"]==0
        assert retention(c,ch,days=29).status_code==400
        assert retention(c,ch).status_code==200
        tick(c)
        assert query(c,ch,"events",status="redacted")["items"]
        e2=event(c,ch,event_id="second").json();age(c,e2["id"])
        tick(c);assert len(query(c,ch,"events",status="redacted")["items"])==1
        c.post("/api/v1/runtime/pause",json={"paused":True})
        clock.move(1440);tick(c)
        assert len(query(c,ch,"events",status="redacted")["items"])==1
        c.post("/api/v1/runtime/pause",json={"paused":False});tick(c)
        assert len(query(c,ch,"events",status="redacted")["items"])==2
        assert policy(c,account(c,"123"),enabled=False).status_code==200
        assert c.get(path(ch,"retention")).json()["enabled"]==0
    b=backup_database(tmp_path);restore_database(tmp_path,b)
    with clock_client(tmp_path,clock) as c:
        auth(c);assert c.get(path(ch,"retention")).json()["enabled"]==0

def test_retention_expiry_clock_rollback_and_paused_revoke(tmp_path):
    from test_scheduler import Clock,client as clock_client,tick
    clock=Clock()
    with clock_client(tmp_path,clock) as c:
        auth(c);ch,_=channel(c,platform="x",account_id="123",destination="public")
        p=retention(c,ch).json()
        assert datetime.fromisoformat(p["expires_at"])==clock.value+timedelta(days=7)
        clock.move(-1);tick(c)
        assert not c.get(path(ch,"retention")).json()["enabled"]
        p=retention(c,ch,expected_revision=2).json()
        c.post("/api/v1/runtime/pause",json={"paused":True})
        assert retention(c,ch,expected_revision=p["revision"],enabled=False).status_code==200
        c.post("/api/v1/runtime/pause",json={"paused":False})
        p=retention(c,ch,expected_revision=p["revision"]+1).json()
        clock.move(7*1440);tick(c)
        assert not c.get(path(ch,"retention")).json()["enabled"]
