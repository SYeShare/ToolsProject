from uuid import uuid4
from test_channels import client,channel,event,draft,review,send,account,policy,auth
from test_bilibili_article import setup as article_channel,article,params,submit,status

def path(ch,part):return "/api/v1/channels/"+ch["id"]+"/"+part

def preview(c,ch):
    r=c.post(path(ch,"redaction-preview"),json={"retention_days":30})
    assert r.status_code==200,r.text
    return r.json()

def redact(c,ch,p,**kw):
    return c.post(path(ch,"redact"),json={"retention_days":p["retention_days"],"approval_token":p["approval_token"],"confirm":True,**kw})

def query(c,ch,kind="audit",**kw):
    r=c.get(path(ch,"governance"),params={"kind":kind,**kw});assert r.status_code==200,r.text
    return r.json()

def age(c,*ids):
    async def update():
        for eid in ids:c.app.state.chat.db.execute("UPDATE inbound_events SET received_at=? WHERE id=?",("2020-01-01T00:00:00+00:00",eid))
    c.portal.call(update)

def test_redaction_reference_replay_and_restore(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        assert c.get("/api/v1/channels/"+str(uuid4())+"/governance").status_code==401
        auth(c);ch,_=channel(c,platform="x",account_id="123",destination="public")
        e=event(c,ch,content="PRIVATE_GOVERNANCE_FIXTURE",actor_id="private-actor").json()
        protected=event(c,ch,event_id="protected").json()
        new=event(c,ch,event_id="new").json()
        age(c,e["id"],protected["id"])
        plan=preview(c,ch);assert plan["count"]==2
        d=draft(c,ch,protected["id"])
        assert redact(c,ch,plan).status_code==409
        plan=preview(c,ch);assert plan["count"]==1 and plan["items"][0]["id"]==e["id"]
        assert "PRIVATE_GOVERNANCE_FIXTURE" not in str(plan)
        assert redact(c,ch,plan,retention_days=31).status_code==409
        assert redact(c,ch,plan).json()["redacted"]==1
        assert redact(c,ch,plan).status_code==409
        rows={x["id"]:x for x in c.get(path(ch,"inbox")).json()["items"]}
        assert rows[e["id"]]["redacted_at"] and rows[e["id"]]["content"]==rows[e["id"]]["actor_id"]==""
        assert rows[protected["id"]]["content"] and rows[new["id"]]["content"]
        assert event(c,ch,content="PRIVATE_GOVERNANCE_FIXTURE",actor_id="private-actor").status_code==409
        assert c.post("/api/v1/outbox",json={"id":str(uuid4()),"channel_id":ch["id"],"source_id":e["id"],"title":"test","content":"test"}).status_code==409
        assert account(c,"123")["reads"]==3
        assert query(c,ch,"events",status="redacted")["items"][0]["record_id"]==e["id"]
        assert any(x["action"]=="event_redacted" for x in query(c,ch)["items"])
    b=backup_database(tmp_path);restore_database(tmp_path,b)
    with client(tmp_path) as c:
        auth(c)
        assert query(c,ch,"events",status="redacted")["items"][0]["record_id"]==e["id"]
        assert account(c,"123")["reads"]==3

def test_audit_metadata_pagination_and_article_history(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch=article_channel(c)
        d=review(c,params(c,article(c,ch)).json()).json()
        done=submit(c,d).json()
        checking=status(c,done,"reviewing").json()
        published=status(c,checking,"published").json()
        p=query(c,ch);states=[x["state"] for x in p["items"] if x["action"]=="article_status"]
        assert states==["published","reviewing","submitted"]
        assert p["metadata_only"] and all(set(x)=={"entry_id","record_id","action","state","created_at"} for x in p["items"])
        assert "隔离人工记录" not in str(p) and "test-up" not in str(p) and "456" not in [x["record_id"] for x in p["items"]]
        first=query(c,ch,limit=2);second=query(c,ch,limit=2,offset=2)
        assert first["has_more"] and not {x["entry_id"] for x in first["items"]}&{x["entry_id"] for x in second["items"]}
        assert query(c,ch,"drafts",status="manual_done")["items"][0]["record_id"]==d["id"]
        other,_=channel(c)
        assert not query(c,other)["items"]
        assert c.get(path(ch,"governance"),params={"kind":"raw"}).status_code==400

def test_account_revocation_stops_schedule_and_audits(tmp_path):
    from test_channel_schedules import setup,save,data
    from test_scheduler import Clock,client as clock_client,tick
    clock=Clock()
    with clock_client(tmp_path,clock) as c:
        auth(c);ch=setup(c)
        r,jid,_=save(c,ch);assert r.status_code==200,r.text
        d=review(c,draft(c,ch)).json()
        assert policy(c,account(c,"123"),enabled=False).status_code==200
        assert not data(c)["items"][0]["enabled"]
        assert send(c,d).status_code==409
        clock.move(1);tick(c)
        assert not data(c)["history"]
        assert any(x["action"]=="account_changed" and x["state"]=="disabled" for x in query(c,ch)["items"])
