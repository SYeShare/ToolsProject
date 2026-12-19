from datetime import timedelta
from uuid import uuid4
from test_scheduler import Clock,client,tick,data,roles,create,history,RecordingMock
from cyberlife.digital_life import Video

ROUTE="/api/v1/digital-life/sharing"
KEY="BV1xH3Ez3EVo"


def setup(c,clock):
    clock.value=clock.value.replace(year=2031)
    a,b=roles(c,2)
    cid=create(c,[a],"private")["id"]
    other=create(c,[b],"private")["id"]
    return a,cid,other


def enable(c,rid,cid,at="08:01"):
    return c.post(ROUTE,json=dict(id=str(uuid4()),character_id=rid,conversation_id=cid,clock=at,offset_minutes=480))


def seed(c,rid,when,key=KEY,status="saved",opinion="我好奇它如何保持平衡。",title="机器人"):
    def write():
        life=c.app.state.chat.life
        p=life.state(rid)
        p.videos[key]=Video(title=title,topic="科技",provider="fixture")
        p.results[key]=status
        p.times[key]=when.isoformat()
        p.opinions[key]=opinion
        life.commit(rid,p)
    c.portal.call(write)


def test_share_once_then_wait_restart_and_stop(tmp_path):
    clock=Clock()
    mock=RecordingMock()
    with client(tmp_path,clock,mock) as c:
        a,cid,other=setup(c,clock)
        seed(c,a,clock())
        assert enable(c,a,other).status_code==409
        assert enable(c,a,cid,"22:30").status_code==400
        assert enable(c,a,cid).status_code==201
        assert enable(c,a,cid).status_code==409
        assert data(c)["items"][0]["life_share"]
        clock.move(1);tick(c);tick(c)
        rows=history(c,cid)
        assert len(rows)==1 and "保持平衡" in rows[0]["content"] and KEY in rows[0]["content"]
        assert not history(c,other) and not mock.requests
        assert c.get("/api/v1/conversations/"+cid+"/scheduled-messages?after_seq=0").json()["items"][0]["id"]==rows[0]["id"]
        seed(c,a,clock(),"BV1xH3Ez3EVa")
    with client(tmp_path,clock,mock) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="awaiting_reply"
        j=data(c)["items"][0]
        assert c.request("DELETE","/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":j["revision"]}).status_code==200
        clock.move(1440);tick(c)
        assert len(history(c,cid))==1 and not data(c)["items"]


def test_share_no_eligible_and_pause(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid,_=setup(c,clock)
        seed(c,a,clock()-timedelta(days=8))
        seed(c,a,clock(),"BV1xH3Ez3EVa",status="pending")
        seed(c,a,clock(),"BV1xH3Ez3EVb",opinion="")
        seed(c,a,clock(),"BV1xH3Ez3EVc",opinion="模拟选择，测试")
        assert enable(c,a,cid).status_code==201
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="no_discovery"
        seed(c,a,clock(),"BV1xH3Ez3EVd")
        c.portal.call(setattr,c.app.state.chat,"paused",True)
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="paused"
        assert not history(c,cid)


def test_reply_reopens_sharing_and_recreating_never_repeats(tmp_path):
    from test_group import send,finish
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid,_=setup(c,clock)
        seed(c,a,clock())
        assert enable(c,a,cid).status_code==201
        clock.move(1);tick(c)
        assert data(c)["history"][0]["status"]=="sent"
        j=data(c)["items"][0]
        assert c.request("DELETE","/api/v1/scheduled-jobs/"+j["id"],json={"expected_revision":j["revision"]}).status_code==200
        finish(c,send(c,cid,"挺有意思的"))
        assert enable(c,a,cid).status_code==201
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="no_discovery"
        seed(c,a,clock(),"BV1xH3Ez3EVf")
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["status"]=="sent"
        assert "BV1xH3Ez3EVf" in history(c,cid)[-1]["content"]
        assert sum(KEY in m["content"] for m in history(c,cid))==1


def test_recent_chat_blocks_delivery(tmp_path):
    from datetime import datetime,timezone
    from test_group import finish,send
    clock=Clock()
    clock.value=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    with client(tmp_path,clock) as c:
        a,_=roles(c,2)
        cid=create(c,[a],"private")["id"]
        seed(c,a,clock())
        finish(c,send(c,cid,"这会儿在聊天"))
        due=clock()+timedelta(minutes=2)
        offset=12-due.hour
        r=c.post(ROUTE,json=dict(id=str(uuid4()),character_id=a,conversation_id=cid,
                                 clock="12:"+due.strftime("%M"),offset_minutes=offset*60))
        assert r.status_code==201
        clock.move(2);tick(c)
        assert data(c)["history"][0]["reason"]=="not_idle"
        assert not any(KEY in m["content"] for m in history(c,cid))


def test_preference_window_and_memory(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid,other=setup(c,clock)
        seed(c,a,clock(),status="pending")
        body=dict(id=str(uuid4()),character_id=a,conversation_id=cid,clock="08:01",window_end="08:02",
                  offset_minutes=480,preferences=["机器人"],allow_pick=True,remember=True)
        assert c.post(ROUTE,json={**body,"window_end":"08:00"}).status_code==400
        assert c.post(ROUTE,json=body).status_code==201
        assert data(c)["items"][0]["life_options"]["allow_pick"]
        clock.move(1);tick(c)
        assert len(history(c,cid))==1 and KEY in history(c,cid)[0]["content"]
        assert KEY in c.get("/api/v1/conversations/"+cid+"/memories").text
        assert KEY not in c.get("/api/v1/conversations/"+other+"/memories").text


def test_preference_miss_stays_quiet(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid,_=setup(c,clock)
        seed(c,a,clock())
        body=dict(id=str(uuid4()),character_id=a,conversation_id=cid,clock="08:01",offset_minutes=480,preferences=["旅行"])
        assert c.post(ROUTE,json=body).status_code==201
        clock.move(1);tick(c)
        assert not history(c,cid)


def test_light_chat_only_after_activity(tmp_path):
    from test_group import finish,send
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid,_=setup(c,clock)
        body=dict(id=str(uuid4()),character_id=a,conversation_id=cid,clock="08:01",offset_minutes=480,smalltalk=True)
        assert c.post(ROUTE,json=body).status_code==201
        clock.move(1);tick(c)
        assert not history(c,cid)
        finish(c,send(c,cid,"你好"))
        clock.move(1440);tick(c)
        assert len(history(c,cid))==3
        assert "早" in history(c,cid)[-1]["content"]
        clock.move(1440);tick(c)
        assert len(history(c,cid))==3


def test_interest_continues_then_rotates(tmp_path):
    from test_group import send,finish
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid,_=setup(c,clock)
        seed(c,a,clock(),title="机器人平衡")
        body=dict(id=str(uuid4()),character_id=a,conversation_id=cid,clock="08:01",
                  offset_minutes=480,preferences=["机器人","相机"])
        assert c.post(ROUTE,json=body).status_code==201
        clock.move(1);tick(c)
        finish(c,send(c,cid,"继续"))
        seed(c,a,clock(),"BV1xH3Ez3EVa",title="机器人步态")
        clock.move(1)
        seed(c,a,clock(),"BV1xH3Ez3EVb",title="相机防抖")
        clock.move(1439);tick(c)
        second=history(c,cid)[-1]["content"]
        assert "机器人步态" in second and "上回" in second
        finish(c,send(c,cid,"有意思"))
        seed(c,a,clock(),"BV1xH3Ez3EVc",title="机器人视觉")
        clock.move(1440);tick(c)
        third=history(c,cid)[-1]["content"]
        assert "相机防抖" in third and "换个话题" in third


def contextual_chat(c,clock,text,enabled=True):
    from test_group import send,finish
    a,cid,_=setup(c,clock)
    finish(c,send(c,cid,text))
    def adjust():
        c.app.state.chat.db.execute("UPDATE messages SET created_at=? WHERE conversation_id=?",
            ((clock()-timedelta(days=1)).isoformat(),cid))
    c.portal.call(adjust)
    body=dict(id=str(uuid4()),character_id=a,conversation_id=cid,clock="08:01",
              offset_minutes=480,preferences=["机器人","相机"],contextual=enabled)
    assert c.post(ROUTE,json=body).status_code==201
    return a,cid


def test_context_care_once(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid=contextual_chat(c,clock,"我明天要去面试")
        seed(c,a,clock())
        clock.move(1);tick(c)
        assert "面试" in history(c,cid)[-1]["content"]
        clock.move(1440);tick(c)
        assert data(c)["history"][0]["reason"]=="awaiting_reply"


def test_context_refusal(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid=contextual_chat(c,clock,"心情不好，别打扰")
        seed(c,a,clock())
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="requested_quiet"


def test_context_preferences(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid=contextual_chat(c,clock,"我不喜欢机器人，我喜欢相机")
        seed(c,a,clock()-timedelta(hours=1),title="相机防抖")
        seed(c,a,clock(),"BV1xH3Ez3EVa",title="机器人步态")
        clock.move(1);tick(c)
        assert KEY in history(c,cid)[-1]["content"]


def test_context_off(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        a,cid=contextual_chat(c,clock,"心情不好",False)
        clock.move(1);tick(c)
        assert data(c)["history"][0]["reason"]=="no_discovery"


def test_context_signals_and_resume():
    from types import SimpleNamespace
    from datetime import datetime,timezone
    from cyberlife import scheduler
    now=datetime.now(timezone.utc)
    rows=[]
    fake=SimpleNamespace(db=SimpleNamespace(all=lambda *args: rows))
    def check(*texts,style="内向"):
        rows[:]=[dict(content=t,seq=10-i,created_at=(now-timedelta(days=1)).isoformat())
                 for i,t in enumerate(texts)]
        return scheduler.Scheduler.recent_context(fake,"private",now,480,None,
            {"style":style,"persona":""},set())
    assert check("心情不好")[2:] == ("今天好些了吗？我在。",True)
    assert not check("好多了","心情不好")[2]
    assert not check("可以聊了","别打扰")[0]
    assert not check("朋友明天面试")[2]
    assert "惦记" in check("下次接着聊",style="活泼")[2]
