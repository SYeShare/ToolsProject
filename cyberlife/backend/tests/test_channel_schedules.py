from uuid import uuid4
from datetime import timedelta
from test_scheduler import Clock,client,tick,auth
from test_channels import channel,account,send
from test_channel_drafts import bind,policy,request

def setup(c,platform="x",external="123",limit=3):
    ch,_=channel(c,platform=platform,mode="manual" if platform=="bilibili" else "mock",account_id=external,destination="public",allow_read=platform!="bilibili")
    role=c.post("/api/v1/characters",json={"name":"定时测试角色","style":"温柔"}).json()
    ch=bind(c,ch,role)
    policy(c,external,limit=limit)
    return ch

def save(c,ch,jid=None,revision=0,**kw):
    jid=jid or str(uuid4())
    body={"channel_id":ch["id"],"expected_revision":revision,"expected_channel_revision":ch["revision"],"confirm":True,"title":"定时测试","topic":"隔离定时主题","frequency":"daily","clock":"08:01","offset_minutes":480,"local_date":None,"enabled":True,**kw}
    return c.put("/api/v1/channel-schedules/"+jid,json=body),jid,body

def data(c):return c.get("/api/v1/channel-schedules").json()
def drafts(c):return c.get("/api/v1/outbox").json()["items"]

def test_schedule_once_pending_and_idempotent(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        assert c.get("/api/v1/channel-schedules").status_code==401
        auth(c);ch=setup(c)
        r,jid,b=save(c,ch,enabled=False,frequency="once",local_date="2026-11-27")
        assert r.status_code==200,r.text
        assert not r.json()["enabled"] and r.json()["next_due_at"] is None
        r,_,_=save(c,ch,jid,1,frequency="once",local_date="2026-11-27")
        assert r.status_code==200,r.text
        assert r.json()["next_due_at"].startswith("2026-11-27T00:01")
        assert not drafts(c)
        assert c.put("/api/v1/channel-schedules/"+jid,json=b).status_code==409
        clock.move(1);tick(c);tick(c)
        rows=drafts(c);assert len(rows)==1
        d=rows[0]
        assert d["status"]=="pending" and d["scheduled_generation"]["job_id"]==jid and "隔离定时主题" in d["content"]
        assert send(c,d).status_code==409
        assert account(c,"123")["draft_policy"]["used"]==1 and account(c,"123")["writes"]==0
        state=data(c);assert not state["items"][0]["enabled"] and len(state["history"])==1
        assert state["history"][0]["status"]=="generated" and state["history"][0]["outbox_id"]==d["id"]
    with client(tmp_path,clock) as c:
        auth(c);tick(c)
        assert len(drafts(c))==1 and len(data(c)["history"])==1

def test_schedule_skip_pause_missed_and_expiry(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        auth(c);ch=setup(c)
        r,jid,_=save(c,ch);assert r.status_code==200,r.text
        c.post("/api/v1/runtime/pause",json={"paused":True})
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="paused" and not drafts(c)
        c.post("/api/v1/runtime/pause",json={"paused":False})
        clock.move(1442);tick(c)
        assert data(c)["history"][0]["reason"]=="expired" and not drafts(c)
        clock.move(5*1440);tick(c)
        assert not data(c)["items"][0]["enabled"] and not drafts(c)
        assert len(data(c)["history"])==3

def test_schedule_guard_quota_startup_restore(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    clock=Clock()
    with client(tmp_path,clock) as c:
        auth(c);ch=setup(c,limit=1)
        qq,_=channel(c)
        assert save(c,qq)[0].status_code==409
        assert save(c,ch,frequency="once",local_date="2026-12-31")[0].status_code==400
        r,jid,_=save(c,ch);assert r.status_code==200,r.text
        p=account(c,"123")["draft_policy"]
        assert request(c,ch,p,topic="手动先消耗")[0].status_code==200
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="CHANNEL_LIMIT" and len(drafts(c))==1
        policy(c,"123",limit=3)
        clock.move(1440);tick(c)
        assert not data(c)["items"][0]["enabled"] and data(c)["history"][0]["reason"]=="REVISION_CONFLICT"
        j=data(c)["items"][0]
        r,_,_=save(c,ch,jid,j["revision"],clock="08:02")
        assert r.status_code==200,r.text
    clock.move(1)
    with client(tmp_path,clock) as c:
        auth(c);assert data(c)["history"][0]["reason"]=="expired" and len(drafts(c))==1
        assert data(c)["items"][0]["enabled"]
    b=backup_database(tmp_path);restore_database(tmp_path,b)
    with client(tmp_path,clock) as c:
        auth(c);assert not data(c)["items"][0]["enabled"] and len(data(c)["history"])==3
        assert len(drafts(c))==1 and account(c,"123")["draft_policy"]["used"]==1

def test_schedule_global_limit_bilibili_and_disable(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        auth(c);ch=setup(c,platform="bilibili",external="test-up",limit=20)
        ids=[]
        for i in range(7):
            res,jid,_=save(c,ch,title="任务"+str(i))
            assert res.status_code==200,res.text
            ids.append(jid)
        j=next(x for x in data(c)["items"] if x["id"]==ids[-1])
        res,_,_=save(c,ch,j["id"],j["revision"],enabled=False)
        assert res.status_code==200 and not res.json()["enabled"]
        clock.move(1);tick(c);tick(c)
        h=data(c)["history"];assert len(h)==6
        assert sum(x["status"]=="generated" for x in h)==5
        assert sum(x["reason"]=="daily_limit" for x in h)==1
        assert all(x["job_id"]!=ids[-1] for x in h)
        rows=drafts(c);assert len(rows)==5 and all(x["status"]=="pending" and len(x["content"])>=200 for x in rows)
        assert account(c,"test-up")["draft_policy"]["used"]==5 and account(c,"test-up")["writes"]==0
