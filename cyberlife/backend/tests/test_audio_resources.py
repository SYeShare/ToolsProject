from uuid import uuid4
from datetime import datetime, timezone, timedelta
import sqlite3
import pytest
from cyberlife.audio_resources import AudioResources
from cyberlife.maintenance import backup_database,restore_database
from cyberlife import voice_engine as engine
from test_local import client,setup,history
from test_tts import bind,reply,preview,generate
from test_media import auth,change,quota

P="/api/v1/media/"
def prepare(c):
    ch,cid=setup(c);rid=ch["id"]
    change(c,"mock-tts");quota(c,tts=10);bind(c,rid)
    return rid,cid

def policy(c,**kw):
    p=c.get(P+"audio").json()["settings"]
    return c.patch(P+"audio-policy",json={"capacity_mib":p["capacity_mib"],"retention_days":p["retention_days"],"auto_cleanup":p["auto_cleanup"],"expected_revision":p["revision"],**kw})

def db_execute(c,sql,args):
    async def run():c.app.state.chat.db.execute(sql,args)
    c.portal.call(run)

def auto(c):
    async def run():return AudioResources(c.app.state.chat).automatic()
    return c.portal.call(run)

def age(c,jid,days):
    stamp=(datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
    db_execute(c,"UPDATE tts_requests SET created_at=? WHERE id=?",(stamp,jid))

def plan(c):return c.post(P+"audio-cleanup/preview",json={}).json()
def clean(c,p):return c.post(P+"audio-cleanup",json={"approval_token":p["approval_token"]})

def test_cache_no_new_usage_and_stale_approval(tmp_path):
    with client(tmp_path) as c:
        rid,cid=prepare(c);mid=reply(c,cid)["id"]
        first=generate(c,rid,cid,mid).json()
        p=preview(c,rid,cid,mid).json()
        assert p["cached"]
        result=generate(c,rid,cid,mid,p["approval_token"]).json()
        assert result["id"]==first["id"] and result["cached"]
        assert generate(c,rid,cid,mid,p["approval_token"]).json()["cached"]
        u=c.get(P+"audio-usage").json()
        assert u["cache_hits"]==1 and u["mock"]["tts"]==1
        p=preview(c,rid,cid,mid).json()
        assert c.request("DELETE",P+"audio/"+first["id"],json={"confirm":True}).status_code==200
        assert generate(c,rid,cid,mid,p["approval_token"]).status_code==409
        assert not preview(c,rid,cid,mid).json()["cached"]
        assert len(history(c,cid))==2

def test_cleanup_preview_protection_and_scope(tmp_path):
    with client(tmp_path) as c:
        assert c.get(P+"audio").status_code==401
        rid,cid=prepare(c)
        old=generate(c,rid).json()
        today=generate(c,rid).json()
        age(c,old["id"],40)
        p=c.get(P+"audio").json()
        assert not p["settings"]["auto_cleanup"] and p["settings"]["count"]==2
        assert c.get(P+"audio/"+old["id"]+"/wav").status_code==200
        # Simulate archival without requiring an active role/conversation.
        db_execute(c,"UPDATE characters SET archived_at='2026-01-01' WHERE id=?",(rid,))
        p=c.get(P+"audio").json()
        assert all(x["character_archived"] for x in p["items"])
        a=plan(c);assert [x["id"] for x in a["items"]]==[old["id"]]
        assert policy(c,retention_days=10).status_code==200
        assert clean(c,a).status_code==409
        a=plan(c);assert clean(c,a).json()["count"]==1
        assert c.get(P+"audio/"+old["id"]+"/wav").status_code==404
        assert c.get(P+"audio/"+today["id"]+"/wav").status_code==200
        assert clean(c,a).status_code==409
        assert c.get(P+"audio-usage").json()["cleanup_log"][0]["mode"]=="manual"
        assert c.get(P+"audio").json()["settings"]["count"]==1
        assert len(c.get(P+"tts-requests").json()["items"])==2

def test_auto_cleanup_default_and_capacity(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        rid,cid=prepare(c)
        old=generate(c,rid).json();age(c,old["id"],40)
        assert auto(c)["count"]==0
        assert policy(c,auto_cleanup=True,capacity_mib=4).status_code==200
        assert auto(c)["count"]==1
        fresh=generate(c,rid).json();assert fresh["state"]=="completed"
        assert preview(c,rid).status_code==409  # conservative 4MiB reservation
        assert auto(c)["count"]==0
        assert c.get(P+"audio/"+fresh["id"]+"/wav").status_code==200
        age(c,fresh["id"],2)
        assert policy(c,retention_days=0).status_code==200
        # Capacity cleanup only commits after valid new audio and actual size requires it.
        monkeypatch.setattr(engine,"MAX_TOTAL_BYTES",fresh["bytes"]+1)
        monkeypatch.setattr(engine,"MAX_CLIP_BYTES",fresh["bytes"])
        async def bad(*a):return b"invalid"
        monkeypatch.setattr(engine,"synthesize",bad)
        assert generate(c,rid).json()["state"]=="failed"
        assert c.get(P+"audio/"+fresh["id"]+"/wav").status_code==200
        async def good(*a):return engine.mock_audio("mock-soft",0)
        monkeypatch.setattr(engine,"synthesize",good)
        assert generate(c,rid).json()["state"]=="completed"
        assert c.get(P+"audio/"+fresh["id"]+"/wav").status_code==404

def test_policy_restore_and_migration(tmp_path):
    with client(tmp_path) as c:
        rid,cid=prepare(c)
        clip=generate(c,rid).json();raw=c.get(P+"audio/"+clip["id"]+"/wav").content
        assert policy(c,capacity_mib=16,retention_days=7,auto_cleanup=True).status_code==200
    old=list((tmp_path/"backups").glob("schema-v21-*.sqlite3"))
    assert len(old)==1
    with sqlite3.connect(old[0]) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==21
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='audio_policy'").fetchone()
    path=backup_database(tmp_path)
    restore_database(tmp_path,path)
    with client(tmp_path) as c:
        auth(c);p=c.get(P+"audio").json()["settings"]
        assert p["capacity_mib"]==16 and p["retention_days"]==7 and not p["auto_cleanup"]
        assert c.get(P+"audio/"+clip["id"]+"/wav").content==raw
        assert not c.get(P+"tts-settings").json()["enabled"]

def test_policy_change_revokes_generation(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        rid,cid=prepare(c)
        p=preview(c,rid).json()
        assert policy(c,retention_days=5).status_code==200
        assert generate(c,rid,token=p["approval_token"]).status_code==409
        async def revoked(*args):
            c.app.state.chat.db.execute("UPDATE audio_policy SET revision=revision+1 WHERE id=1")
            return engine.mock_audio("mock-soft",0)
        monkeypatch.setattr(engine,"synthesize",revoked)
        j=generate(c,rid).json()
        assert j["state"]=="failed" and j["error_code"]=="MEDIA_APPROVAL_REVOKED"
        assert c.get(P+"audio").json()["settings"]["count"]==0


def test_release_delete_guard_and_repeat_cycles(tmp_path):
    from test_auto_speech import start, stop
    from test_tts import path
    with client(tmp_path) as c:
        rid,cid=prepare(c);mid=reply(c,cid)["id"]
        clip=generate(c,rid,cid,mid).json()
        jid=clip["id"]
        grant=start(c,cid)
        assert c.request("DELETE",path(rid,cid,mid,"/"+jid),json={"confirm":True}).status_code==409
        assert c.request("DELETE",P+"audio/"+jid,json={"confirm":True}).status_code==409
        stop(c,cid,grant)
        assert c.request("DELETE",path(rid,cid,mid,"/"+jid),json={"confirm":True}).status_code==200
        assert c.get(P+"audio-usage").json()["cleanup_log"][0]["mode"]=="single"
        quota(c,tts=100)
        for i in range(20):
            item=generate(c,rid).json()
            assert item["state"]=="completed"
            assert c.get(P+"audio/"+item["id"]+"/wav").content[:4]==b"RIFF"
            age(c,item["id"],40)
            assert clean(c,plan(c)).json()["count"]==1
            assert c.get(P+"audio").json()["settings"]["bytes"]==0
        assert len(history(c,cid))==2
        assert c.get(P+"settings").json()["used"]["tts"]==21
    with client(tmp_path) as c:
        auth(c)
        assert c.get(P+"audio").json()["settings"]["bytes"]==0
        assert len(history(c,cid))==2
        assert c.get(P+"settings").json()["used"]["tts"]==21
