from uuid import uuid4
import hashlib
import sqlite3
import pytest
from cyberlife import voice_engine as engine
from cyberlife.maintenance import backup_database, restore_database
from cyberlife.storage import Store
from test_local import client, setup, send, run_events, history
from test_media import auth, change, quota

P="/api/v1"

def bind(c,rid,voice="mock-soft",rate=0,provider="mock"):
    v=c.get(P+"/characters/"+rid+"/voice").json()
    body={"provider":provider,"profile_id":"mock-tts" if provider=="mock" else None,"voice_id":voice,"rate":rate,"expected_revision":v["revision"]}
    r=c.patch(P+"/characters/"+rid+"/voice",json=body)
    assert r.status_code==200,r.text
    return r.json()

def path(rid,cid=None,mid=None,suffix=""):
    return P+"/characters/"+rid+"/speech"+suffix+("?cid="+cid+"&mid="+mid if cid and mid else "")

def preview(c,rid,cid=None,mid=None,key=None):
    return c.post(path(rid,cid,mid,"/preview"),json={"client_key":key or str(uuid4())})

def generate(c,rid,cid=None,mid=None,token=None):
    if token is None:
        p=preview(c,rid,cid,mid)
        assert p.status_code==200,p.text
        token=p.json()["approval_token"]
    return c.post(path(rid,cid,mid),json={"approval_token":token})

def reply(c,cid):
    r=send(c,cid)
    assert r.status_code==202,r.text
    run_events(c,r.json()["run_id"])
    return next(m for m in history(c,cid) if m["sender_kind"]=="character")

def test_voice_config_and_scope(tmp_path):
    with client(tmp_path) as c:
        assert c.get(P+"/media/tts-settings").status_code==401
        ch,cid=setup(c);rid=ch["id"]
        assert c.get(P+"/characters/"+rid+"/voice").json()["provider"]=="off"
        assert not c.get(P+"/media/tts-settings").json()["enabled"]
        assert preview(c,rid).status_code==403
        change(c,"mock-tts")
        v=bind(c,rid)
        assert v["voice_id"]=="mock-soft" and v["revision"]==1
        assert c.patch(P+"/characters/"+rid+"/voice",json={"provider":"mock","profile_id":"mock-stt","voice_id":"mock-soft","rate":0,"expected_revision":1}).status_code==400
        m=reply(c,cid)
        other,other_cid=setup(c)
        assert preview(c,other["id"],cid,m["id"]).status_code==400
        assert preview(c,rid,other_cid,m["id"]).status_code==404
        assert preview(c,rid,cid,next(x["id"] for x in history(c,cid) if x["sender_kind"]=="user")).status_code==404
        p=preview(c,rid,cid,m["id"]);assert p.status_code==200,p.text
        token=p.json()["approval_token"]
        assert generate(c,rid,cid,m["id"],token+"x").status_code==403
        assert generate(c,rid,token=token).status_code==403
        bind(c,rid,voice="mock-bright")
        assert generate(c,rid,cid,m["id"],token).status_code==409
        prof=next(p for p in c.get(P+"/media/profiles").json()["items"] if p["id"]=="mock-tts")
        assert c.request("DELETE",P+"/media/profiles/mock-tts",json={"expected_revision":prof["revision"]}).status_code==409

def test_mock_audio_replay_history_and_delete(tmp_path):
    with client(tmp_path) as c:
        ch,cid=setup(c);rid=ch["id"]
        change(c,"mock-tts");quota(c,tts=3)
        bind(c,rid)
        m=reply(c,cid);mid=m["id"]
        p=preview(c,rid,cid,mid).json()
        assert p["text"]==m["content"] and not p["external_cost"]
        a=generate(c,rid,cid,mid,p["approval_token"])
        assert a.status_code==200,a.text
        clip=a.json();assert clip["state"]=="completed",clip
        jid=clip["id"]
        b=generate(c,rid,cid,mid,p["approval_token"]).json()
        assert b["id"]==jid
        url=path(rid,cid,mid,"/"+jid+"/audio")
        audio=c.get(url)
        assert audio.status_code==200 and audio.headers["content-type"]=="audio/wav"
        assert hashlib.sha256(audio.content).hexdigest()==clip["sha256"]
        assert engine.validate_clip(audio.content)["duration_ms"]>0
        assert c.get(P+"/media/settings").json()["used"]["tts"]==1
        assert len(history(c,cid))==2
        bind(c,rid,"mock-bright",2)
        second=generate(c,rid,cid,mid).json()
        assert second["voice_id"]=="mock-bright" and second["sha256"]!=clip["sha256"]
        assert c.get(url).content==audio.content
        audition=generate(c,rid).json()
        assert audition["state"]=="completed" and audition["message_id"] is None
        assert preview(c,rid,cid,mid).json()["cached"] is True
        assert c.get(path(rid,cid,mid)).json()["items"][0]["voice_id"] in ("mock-bright","mock-soft")
        assert c.get(path(rid,suffix="/"+jid+"/audio")).status_code==404
        assert c.get(P+"/media/tts-settings").json()["storage_bytes"]>=len(audio.content)
    with client(tmp_path) as c:
        auth(c)
        assert c.get(url).content==audio.content
        assert c.get(P+"/characters/"+rid+"/voice").json()["voice_id"]=="mock-bright"
        before=c.get(P+"/media/tts-settings").json()["storage_bytes"]
        r=c.request("DELETE",path(rid,cid,mid,"/"+jid),json={"confirm":True})
        assert r.status_code==200
        assert c.get(url).status_code==404
        assert c.get(P+"/media/tts-settings").json()["storage_bytes"]==before-len(audio.content)
        assert len(history(c,cid))==2
        # The process-bound confirmation key is rotated after restart.
        assert generate(c,rid,cid,mid,p["approval_token"]).status_code==403
        assert c.get(P+"/media/settings").json()["used"]["tts"]==3

def test_storage_failure_and_revocation(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        ch,cid=setup(c);rid=ch["id"];change(c,"mock-tts");bind(c,rid)
        monkeypatch.setattr(engine,"MAX_TOTAL_BYTES",engine.MAX_CLIP_BYTES-1)
        assert preview(c,rid).status_code==409
        monkeypatch.setattr(engine,"MAX_TOTAL_BYTES",64*1024*1024)
        async def bad(*args):return b"not wav"
        monkeypatch.setattr(engine,"synthesize",bad)
        job=generate(c,rid).json()
        assert job["state"]=="failed" and job["error_code"]=="MEDIA_SYNTHESIS_ERROR" and job["bytes"] is None
        async def revoked(*args):
            c.app.state.chat.db.execute("UPDATE character_voice SET revision=revision+1 WHERE character_id=?",(rid,))
            return engine.mock_audio("mock-soft",0)
        monkeypatch.setattr(engine,"synthesize",revoked)
        job=generate(c,rid).json()
        assert job["state"]=="failed" and job["error_code"]=="MEDIA_APPROVAL_REVOKED"
        assert c.get(P+"/media/tts-settings").json()["storage_bytes"]==0

def test_windows_adapter_independent_limits(tmp_path,monkeypatch):
    monkeypatch.setattr(engine,"windows_available",lambda:True)
    async def voices():return [{"id":"Local test voice","language":"zh-CN"}]
    async def synth(provider,voice,rate,text):
        assert (provider,voice,rate,text)==("windows","Local test voice",-2,engine.SAMPLE_TEXT)
        return engine.mock_audio("mock-soft",-2)
    monkeypatch.setattr(engine,"voices",voices)
    monkeypatch.setattr(engine,"synthesize",synth)
    with client(tmp_path) as c:
        ch,cid=setup(c);rid=ch["id"]
        assert c.get(P+"/media/tts-voices").json()["items"][0]["id"]=="Local test voice"
        bind(c,rid,"Local test voice",-2,"windows")
        assert preview(c,rid).status_code==403
        s=c.get(P+"/media/tts-settings").json()
        r=c.patch(P+"/media/tts-settings",json={"enabled":True,"daily_calls":1,"daily_characters":500,"expected_revision":s["revision"]})
        assert r.status_code==200,r.text
        a=generate(c,rid).json()
        assert a["state"]=="completed" and a["provider"]=="windows"
        assert preview(c,rid).status_code==429
        assert c.get(P+"/media/settings").json()["used"]["tts"]==0
        assert c.get(P+"/media/tts-settings").json()["used"]["calls"]==1

def test_audio_backup_restore(tmp_path):
    with client(tmp_path) as c:
        ch,cid=setup(c);rid=ch["id"];change(c,"mock-tts");bind(c,rid)
        m=reply(c,cid);mid=m["id"]
        clip=generate(c,rid,cid,mid).json();jid=clip["id"]
        url=path(rid,cid,mid,"/"+jid+"/audio")
        raw=c.get(url).content
    old=list((tmp_path/"backups").glob("schema-v19-*.sqlite3"))
    assert len(old)==1
    with sqlite3.connect(old[0]) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==19
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='tts_audio'").fetchone()
    backup=backup_database(tmp_path)
    with client(tmp_path) as c:
        auth(c);assert c.request("DELETE",path(rid,cid,mid,"/"+jid),json={"confirm":True}).status_code==200
        assert c.get(url).status_code==404
    restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c)
        assert c.get(url).content==raw
        assert not c.get(P+"/media/tts-settings").json()["enabled"]
        assert c.get(P+"/characters/"+rid+"/voice").json()["voice_id"]=="mock-soft"
        assert preview(c,rid,cid,mid).status_code==403
        assert len(history(c,cid))==2

def test_corrupt_audio_backup_rejected(tmp_path):
    with client(tmp_path) as c:
        ch,_=setup(c);rid=ch["id"];change(c,"mock-tts");bind(c,rid)
        clip=generate(c,rid).json();assert clip["state"]=="completed"
    db=Store(tmp_path/"data")
    db.execute("UPDATE tts_audio SET sha256=? WHERE job_id=?",("0"*64,clip["id"]))
    db.close()
    with pytest.raises(RuntimeError,match="Invalid saved audio"):backup_database(tmp_path)
