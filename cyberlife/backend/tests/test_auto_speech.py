from uuid import uuid4
import pytest
from cyberlife import voice_engine as engine
from cyberlife import auto_speech as module
from test_local import client, setup, send, run_events, history
from test_group import client as group_client, RecordingMock, roles, create, send as group_send, finish
from test_tts import bind, reply
from test_media import auth, change, quota

P="/api/v1"

def base(cid):return P+"/conversations/"+cid

def preview(c,cid,continuous=False):
    return c.post(base(cid)+"/voice-policy/preview",json={"continuous":continuous})

def start(c,cid,continuous=False):
    p=preview(c,cid,continuous)
    assert p.status_code==200,p.text
    r=c.post(base(cid)+"/voice-policy",json={"preview_id":p.json()["preview_id"]})
    assert r.status_code==200,r.text
    return r.json()["grant_id"]

def next_clip(c,cid,gid):
    return c.post(base(cid)+"/voice-next",json={"grant_id":gid})

def stop(c,cid,gid):
    return c.request("DELETE",base(cid)+"/voice-policy",json={"grant_id":gid})

def status(c,cid,gid):
    return c.get(base(cid)+"/voice-policy/"+gid)

def done(c,cid):
    r=send(c,cid);assert r.status_code==202,r.text
    run_events(c,r.json()["run_id"])

def prepare(c):
    ch,cid=setup(c)
    change(c,"mock-tts");quota(c,tts=20);bind(c,ch["id"])
    return ch["id"],cid

def test_grant_scope_new_only_and_restart(tmp_path):
    with client(tmp_path) as c:
        assert c.post(base(str(uuid4()))+"/voice-policy/preview",json={"continuous":False}).status_code==401
        rid,cid=prepare(c)
        done(c,cid)
        assert next_clip(c,cid,str(uuid4())).status_code==403
        p=preview(c,cid,True).json()
        assert p["roles"][0]["voice_id"]=="mock-soft" and p["max_calls"]==5
        assert not c.get(P+"/media/tts-requests").json()["items"]
        r=c.post(base(cid)+"/voice-policy",json={"preview_id":p["preview_id"]})
        assert r.status_code==200,r.text
        gid=r.json()["grant_id"]
        assert r.json()["continuous"]
        assert c.post(base(cid)+"/voice-policy",json={"preview_id":p["preview_id"]}).status_code==403
        assert next_clip(c,cid,gid).json()["state"]=="idle"
        assert preview(c,cid).status_code==409
        done(c,cid)
        r=next_clip(c,cid,gid)
        assert r.status_code==200,r.text
        clip=r.json()["clip"]
        assert clip["auto_mode"]==1 and clip["message_id"]==history(c,cid)[-1]["id"]
        assert status(c,cid,gid).json()["remaining"]==4
        assert next_clip(c,cid,gid).json()["state"]=="idle"
        assert len(c.get(P+"/media/tts-requests").json()["items"])==1
        _,other=setup(c)
        assert next_clip(c,other,gid).status_code==403
        assert stop(c,other,gid).status_code==200
        assert status(c,cid,gid).status_code==200
        assert len(history(c,cid))==4
    with client(tmp_path) as c:
        auth(c)
        assert status(c,cid,gid).status_code==403
        new=start(c,cid)
        assert next_clip(c,cid,new).json()["state"]=="idle"
        assert status(c,cid,new).json()["remaining"]==4
        assert len(c.get(P+"/media/tts-requests").json()["items"])==1

def test_scope_changes_stop_pause_and_preview(tmp_path):
    with client(tmp_path) as c:
        rid,cid=prepare(c)
        p=preview(c,cid).json()
        bind(c,rid,"mock-bright")
        assert c.post(base(cid)+"/voice-policy",json={"preview_id":p["preview_id"]}).status_code==409
        g=start(c,cid)
        done(c,cid)
        bind(c,rid,"mock-soft")
        assert next_clip(c,cid,g).status_code==409
        assert not c.get(P+"/media/tts-requests").json()["items"]
        g=start(c,cid)
        assert c.post(P+"/runtime/pause",json={"paused":True}).status_code==200
        assert c.post(P+"/runtime/pause",json={"paused":False}).status_code==200
        assert status(c,cid,g).status_code==403
        g=start(c,cid)
        assert stop(c,cid,g).status_code==200
        assert next_clip(c,cid,g).status_code==403
        new=start(c,cid)
        stop(c,cid,g)
        assert status(c,cid,new).status_code==200

def test_group_order_per_run_and_daily_cap(tmp_path):
    with group_client(tmp_path,RecordingMock()) as c:
        ids=roles(c,2);cid=create(c,ids)["id"]
        change(c,"mock-tts");quota(c,tts=20)
        bind(c,ids[0],"mock-soft");bind(c,ids[1],"mock-bright")
        assert preview(c,cid,True).status_code==400
        gid=start(c,cid)
        snap,_=finish(c,group_send(c,cid,turns=4))
        assert snap["status"]=="completed"
        result=[next_clip(c,cid,gid).json() for _ in range(3)]
        messages=[m for m in history(c,cid) if m["sender_kind"]=="character"]
        assert [x["seq"] for x in result]==[m["seq"] for m in messages[:3]]
        assert [x["clip"]["character_id"] for x in result]==[m["character_id"] for m in messages[:3]]
        assert [x["clip"]["voice_id"] for x in result]==["mock-soft" if m["character_id"]==ids[0] else "mock-bright" for m in messages[:3]]
        assert next_clip(c,cid,gid).json()["state"]=="idle"
        finish(c,group_send(c,cid,turns=3))
        assert next_clip(c,cid,gid).json()["state"]=="ready"
        assert next_clip(c,cid,gid).json()["state"]=="ready"
        assert next_clip(c,cid,gid).json()["state"]=="exhausted"
        assert preview(c,cid).status_code==429
        assert c.get(P+"/media/settings").json()["used"]["tts"]==5

def test_expired_heartbeat_and_inflight_revocation(tmp_path,monkeypatch):
    clock=[100.0]
    monkeypatch.setattr(module,"monotonic",lambda:clock[0])
    with client(tmp_path) as c:
        rid,cid=prepare(c)
        g=start(c,cid)
        clock[0]+=21
        assert status(c,cid,g).status_code==403
        g=start(c,cid)
        for _ in range(39):
            clock[0]+=15
            assert status(c,cid,g).status_code==200
        clock[0]+=15
        assert status(c,cid,g).status_code==403
        g=start(c,cid);done(c,cid)
        async def synth(*args):
            c.app.state.chat.auto_speech_grant=None
            return engine.mock_audio("mock-soft",0)
        monkeypatch.setattr(engine,"synthesize",synth)
        assert next_clip(c,cid,g).status_code==403
        jobs=c.get(P+"/media/tts-requests").json()["items"]
        assert len(jobs)==1 and jobs[0]["auto_mode"]==1 and jobs[0]["bytes"] is None
        assert jobs[0]["state"]=="failed"
        assert c.get(P+"/media/tts-settings").json()["storage_bytes"]==0

def test_failed_run_and_independent_tts_quota(tmp_path):
    with group_client(tmp_path,RecordingMock(fail_on=2)) as c:
        ids=roles(c,2);cid=create(c,ids)["id"]
        change(c,"mock-tts");quota(c,tts=1)
        for rid in ids:bind(c,rid)
        g=start(c,cid)
        run,_=finish(c,group_send(c,cid,turns=3))
        assert run["status"]=="failed"
        assert next_clip(c,cid,g).json()["state"]=="idle"
        run,_=finish(c,group_send(c,cid,turns=2))
        assert run["status"]=="completed"
        assert next_clip(c,cid,g).json()["state"]=="ready"
        assert next_clip(c,cid,g).status_code==429
        assert status(c,cid,g).status_code==403
        assert len(c.get(P+"/media/tts-requests").json()["items"])==1
