from uuid import uuid4
import shutil
import sqlite3
import pytest
from cyberlife.assets import inspect_wav, AssetError
from cyberlife.media_providers import fixture_wav, MockMedia
from cyberlife.storage import Store, now, encode, OWNER
from cyberlife.maintenance import backup_database, restore_database
from test_local import client, setup, send, run_events, history

PREFIX="/api/v1/media"

def auth(c):
    c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]

def profile(c,pid):
    return next(p for p in c.get(PREFIX+"/profiles").json()["items"] if p["id"]==pid)

def change(c,pid,enabled=True,label=None):
    p=profile(c,pid)
    r=c.patch(PREFIX+"/profiles/"+pid,json={"expected_revision":p["revision"],"label":label or p["label"],"enabled":enabled})
    assert r.status_code==200,r.text
    return r.json()

def quota(c,stt=1,tts=2):
    s=c.get(PREFIX+"/settings").json()
    r=c.patch(PREFIX+"/settings",json={"expected_revision":s["revision"],"daily_stt_limit":stt,"daily_tts_limit":tts})
    assert r.status_code==200,r.text
    return r.json()

def request(c,pid,key=None,confirm=True):
    return {"expected_revision":profile(c,pid)["revision"],"settings_revision":c.get(PREFIX+"/settings").json()["revision"],"client_key":key or str(uuid4()),"confirm":confirm}

def run(c,pid,body=None):
    return c.post(PREFIX+"/profiles/"+pid+"/test",json=body or request(c,pid))

def test_configuration_permissions_and_validation(tmp_path):
    with client(tmp_path) as c:
        assert c.get(PREFIX+"/profiles").status_code==401
        auth(c)
        p=c.get(PREFIX+"/profiles").json()
        assert not p["real_available"] and len(p["items"])==2
        assert all(not v["enabled"] and v["adapter"]=="mock" for v in p["items"])
        assert run(c,"mock-stt").json()["error"]["code"]=="MEDIA_DISABLED"
        new={"id":str(uuid4()),"label":"本地测试","capability":"tts"}
        assert c.post(PREFIX+"/profiles",json={**new,"adapter":"openai"}).status_code==400
        assert c.post(PREFIX+"/profiles",json={**new,"label":" "}).status_code==400
        assert c.post(PREFIX+"/profiles",json={**new,"endpoint":"https://example.test"}).status_code==400
        assert c.post(PREFIX+"/profiles",json=new).status_code==201
        assert c.post(PREFIX+"/profiles",json=new).json()["id"]==new["id"]
        assert c.post(PREFIX+"/profiles",json={**new,"capability":"stt"}).status_code==409
        changed=change(c,new["id"],label="已修改")
        assert changed["enabled"] and changed["revision"]==2
        assert c.patch(PREFIX+"/profiles/"+new["id"],json={"expected_revision":1,"label":"old","enabled":True}).status_code==409
        s=quota(c)
        assert c.patch(PREFIX+"/settings",json={"expected_revision":s["revision"],"daily_stt_limit":True,"daily_tts_limit":1}).status_code==400
        assert c.patch(PREFIX+"/settings",json={"expected_revision":s["revision"]-1,"daily_stt_limit":1,"daily_tts_limit":1}).status_code==409

def test_idempotent_independent_diagnostics(tmp_path):
    with client(tmp_path) as c:
        _,cid=setup(c)
        sent=send(c,cid)
        run_events(c,sent.json()["run_id"])
        before=c.get("/api/v1/usage").json()
        change(c,"mock-stt");change(c,"mock-tts");quota(c)
        b=request(c,"mock-stt",confirm=False)
        assert run(c,"mock-stt",b).json()["error"]["code"]=="MEDIA_APPROVAL_REQUIRED"
        b["confirm"]=True
        r=run(c,"mock-stt",b)
        assert r.status_code==200,r.text
        j=r.json()
        assert j["state"]=="completed" and j["result"]["simulated"]
        assert j["result"]["asset"]["duration_ms"]==100
        assert j["usage"]["quantity"]==100 and not j["usage"]["external_cost"]
        assert run(c,"mock-stt",b).json()["id"]==j["id"]
        assert run(c,"mock-tts",b).status_code==409
        assert run(c,"mock-stt").status_code==429
        t=run(c,"mock-tts").json()
        assert t["state"]=="completed" and t["usage"]["unit"]=="characters"
        assert c.get(PREFIX+"/settings").json()["used"]=={"stt":1,"tts":1}
        assert c.get("/api/v1/usage").json()==before
        assert len(history(c,cid))==2
        old=profile(c,"mock-stt")
        assert c.request("DELETE",PREFIX+"/profiles/mock-stt",json={"expected_revision":old["revision"]}).status_code==200
        assert c.get(PREFIX+"/jobs/"+j["id"]).json()["profile_label"]==old["label"]
    with client(tmp_path) as c:
        auth(c)
        assert c.get(PREFIX+"/settings").json()["used"]=={"stt":1,"tts":1}
        assert len(c.get(PREFIX+"/jobs").json()["items"])==2
        assert len(c.get(PREFIX+"/profiles").json()["items"])==1

def test_revision_and_paused_and_failed(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        auth(c);change(c,"mock-tts")
        b=request(c,"mock-tts")
        quota(c)
        assert run(c,"mock-tts",b).status_code==409
        b=request(c,"mock-tts")
        change(c,"mock-tts",label="修改")
        assert run(c,"mock-tts",b).status_code==409
        # Pause guard at the media service boundary.
        c.app.state.chat.paused=True
        try:
            assert run(c,"mock-tts").json()["error"]["code"]=="MEDIA_DISABLED"
        finally:
            c.app.state.chat.paused=False
        assert c.get(PREFIX+"/settings").json()["used"]["tts"]==0
        def fail(self,capability):raise ValueError("private internal error")
        monkeypatch.setattr(MockMedia,"diagnostic",fail)
        b=request(c,"mock-tts")
        j=run(c,"mock-tts",b).json()
        assert j["state"]=="failed" and j["error_code"]=="MEDIA_FIXTURE_ERROR"
        assert j["result"] is None and "private internal error" not in str(j)
        assert run(c,"mock-tts",b).json()["id"]==j["id"]
        assert c.get(PREFIX+"/settings").json()["used"]["tts"]==1

def test_wav_validation():
    sample=fixture_wav()
    meta=inspect_wav(sample)
    assert meta["mime"]=="audio/wav" and meta["bytes"]==len(sample) and len(meta["sha256"])==64
    for value in [b"",b"<html>"+sample,sample[:-1],sample+b"x",b"RIFF"+b"\0"*40]:
        with pytest.raises(AssetError):inspect_wav(value)

def test_migration_recovery_and_restore(tmp_path):
    data=tmp_path/"data"
    db=Store(data)
    assert db.one("PRAGMA user_version")["user_version"]==28
    backup17=list((tmp_path/"backups").glob("schema-v17-*.sqlite3"))
    assert len(backup17)==1
    with sqlite3.connect(backup17[0]) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0]==17
        assert not old.execute("SELECT name FROM sqlite_master WHERE name='media_jobs'").fetchall()
    # Reopen actual v17 snapshot in a separate root; migration must preserve old schema rows.
    upgraded=tmp_path/"upgrade"
    upgraded.mkdir()
    shutil.copyfile(backup17[0],upgraded/"cyberlife.sqlite3")
    migrated=Store(upgraded)
    assert migrated.one("PRAGMA user_version")["user_version"]==28
    assert migrated.one("SELECT id FROM owners WHERE id='local'")["id"]=="local"
    migrated.close()
    jid=str(uuid4());stamp=now()
    with db.tx():
        db.execute("UPDATE media_profiles SET enabled=1 WHERE id='mock-tts'")
        db.execute("INSERT INTO media_jobs(id,owner_id,profile_id,profile_label,profile_revision,capability,client_key,request_hash,state,day_utc,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(jid,OWNER,"mock-tts","测试",1,"tts",str(uuid4()),"hash","running",stamp[:10],stamp))
        db.execute("INSERT INTO media_usage(job_id,unit,status) VALUES(?,?,'reserved')",(jid,"characters"))
    db.close()
    with client(tmp_path) as c:
        auth(c)
        j=c.get(PREFIX+"/jobs/"+jid).json()
        assert j["state"]=="unknown" and j["usage"]["status"]=="unknown"
    path=backup_database(tmp_path)
    restore_database(tmp_path,path)
    with client(tmp_path) as c:
        auth(c)
        assert not profile(c,"mock-tts")["enabled"]
        assert c.get(PREFIX+"/jobs/"+jid).json()["state"]=="unknown"
