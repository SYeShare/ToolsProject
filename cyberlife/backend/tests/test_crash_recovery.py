"""B-06 real child-process crash and deterministic clock discontinuity tests."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from cyberlife.storage import uid,now
from test_group import client,roles,create,send,finish,history,RecordingMock
from test_runtime import wait_for
from test_channels import draft,review,send as channel_send,account
from test_x_sandbox import setup as sandbox_setup,settings,current
from test_image_generation import enable,preview,submit
from test_scheduler import Clock,client as clock_client,add,tick,data
from test_channel_schedules import setup as channel_setup,save,data as channel_data,drafts

P="/api/v1"
EXIT_CODE=73


class CrashMock(RecordingMock):
    async def stream(self,request):
        from cyberlife.providers import ModelEvent
        self.requests.append(request)
        yield ModelEvent("delta","fixture reply")
        if len(self.requests)>1:
            await asyncio.Event().wait()
        yield ModelEvent("finish")


def crash_child(root):
    # Entry point is only used with a pytest-created isolated directory.
    assert (root/"crash-fixture").read_text()=="synthetic-only"
    provider=CrashMock()
    with client(root,provider,max_parallel_runs=1) as c:
        a,b=roles(c,2)
        cid=create(c,[a],"private")["id"]
        other=create(c,[b],"private")["id"]
        done,_=finish(c,send(c,cid,"committed fixture"))
        assert done["status"]=="completed"
        first_key,queued_key=uid(),uid()
        running=send(c,cid,"interrupted fixture",key=first_key).json()["run_id"]
        wait_for(c,running,"running")
        queued=send(c,other,"queued fixture",key=queued_key).json()["run_id"]
        assert c.get(P+"/runs/"+queued).json()["status"]=="queued"
        ch,acc=sandbox_setup(c)
        settings(c,acc,daily_micros=1000,monthly_micros=1000)
        ch=current(c,ch)
        approved=review(c,draft(c,ch)).json()
        assert approved["status"]=="approved"
        assert enable(c).status_code==200
        pending_token=preview(c,prompt="old approval fixture").json()["approval_token"]
        fixture_ids={k:uid() for k in ("image","tts","stt","media","info","audit","channel_model")}
        token=c.headers["X-Session-Token"]
        state={"cid":cid,"other":other,"running":running,"queued":queued,"done":done["id"],
               "first_key":first_key,"queued_key":queued_key,"approved":approved,"fixture_ids":fixture_ids,
               "old_token":token,"image_approval":pending_token}
        async def prepare():
            db=c.app.state.chat.db
            stamp=now();day=stamp[:10]
            ids=fixture_ids
            with db.tx():
                db.execute("INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at) VALUES(?,?,?,?,?,?,'running',?,?)",(ids["image"],"local",uid(),"a"*64,256,1,day,stamp))
                db.execute("INSERT INTO tts_requests(id,owner_id,character_id,provider,voice_id,rate,characters,client_key,request_hash,guard_hash,state,day_utc,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,'running',?,?)",(ids["tts"],"local",a,"mock","mock",0,1,uid(),"b"*64,"c"*64,day,stamp))
                db.execute("INSERT INTO stt_requests(id,owner_id,conversation_id,provider,profile_id,client_key,request_hash,state,day_utc,duration_ms,estimated_micros,created_at) VALUES(?,?,?,?,?,?,?,'running',?,?,?,?)",(ids["stt"],"local",cid,"mock","mock-stt",uid(),"d"*64,day,100,0,stamp))
                db.execute("INSERT INTO media_jobs(id,owner_id,profile_id,profile_label,profile_revision,capability,client_key,request_hash,state,day_utc,created_at) VALUES(?,?,?,?,?,?,?,?,'running',?,?)",(ids["media"],"local","mock-tts","fixture",1,"tts",uid(),"e"*64,day,stamp))
                db.execute("INSERT INTO media_usage(job_id,unit,status) VALUES(?,?,'reserved')",(ids["media"],"characters"))
                db.execute("INSERT INTO info_calls VALUES(?,?,?)",(ids["info"],"weather",stamp))
                db.execute("INSERT INTO info_request_details(call_id,provider,operation,status) VALUES(?,?,?,'started')",(ids["info"],"open-meteo","weather"))
                db.execute("INSERT INTO info_audit(id,conversation_id,kind,query,status,created_at) VALUES(?,?,?,?,'started',?)",(ids["audit"],cid,"weather","fixture",stamp))
                db.execute("INSERT INTO channel_model_attempts(id,channel_id,account_id,character_id,character_revision,model_id,model_revision,policy_revision,price_revision,input_digest,currency,tokens,nanos,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved',?)",(ids["channel_model"],ch["id"],acc["id"],a,1,"mock-default",1,1,1,"f"*64,"USD",100,1000,stamp))
            state["reserved"]=db.one("SELECT SUM(reserved_tokens) n FROM usage")["n"]
            state["history"]=db.all("SELECT id,content,sender_kind FROM messages ORDER BY conversation_id,seq")
            (root/"fixture.json").write_text(json.dumps(state),encoding="utf-8")
            class Adapter:
                async def identity(self,account_id):
                    return "synthetic"
                async def publish(self,content,token):
                    assert db.one("SELECT status FROM outbox WHERE id=?",(approved["id"],))["status"]=="sending"
                    assert db.one("SELECT state FROM x_sandbox_attempts WHERE reference_id=?",(approved["id"],))["state"]=="reserved"
                    (root/"mock-publish-entered").write_text("1")
                    # Force a real uncommitted SQLite mutation before abrupt exit.
                    with db.tx():
                        db.execute("UPDATE messages SET content='UNCOMMITTED'")
                        os._exit(EXIT_CODE)
            c.app.state.channels.sandbox_adapter=lambda *args,**kwargs:Adapter()
        c.portal.call(prepare)
        channel_send(c,approved)
        raise AssertionError("crash hook not reached")


def test_real_child_crash_recovers_without_replaying(tmp_path):
    (tmp_path/"crash-fixture").write_text("synthetic-only")
    child=subprocess.run([sys.executable,str(Path(__file__).resolve()),str(tmp_path)],capture_output=True,text=True,timeout=90)
    assert child.returncode==EXIT_CODE,(child.returncode,child.stdout,child.stderr)
    assert (tmp_path/"mock-publish-entered").read_text()=="1"
    state=json.loads((tmp_path/"fixture.json").read_text(encoding="utf-8"))
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        c.headers["X-Session-Token"]=state["old_token"]
        assert c.get(P+"/runtime").status_code==401
        c.headers["X-Session-Token"]=c.get(P+"/session").json()["token"]
        for run,key,cid,content in [(state["running"],state["first_key"],state["cid"],"interrupted fixture"),
                                    (state["queued"],state["queued_key"],state["other"],"queued fixture")]:
            row=c.get(P+"/runs/"+run).json()
            assert row["status"]=="interrupted" and row["error_code"]=="INTERRUPTED"
            replay=send(c,cid,content,key=key)
            assert replay.status_code==202 and replay.json()["run_id"]==run
            events=c.get(P+"/runs/"+run+"/events").text
            assert events.count("event: run.failed")==1
        assert c.get(P+"/runs/"+state["done"]).json()["status"]=="completed"
        assert len(history(c,state["cid"]))==3 and len(history(c,state["other"]))==1
        outbox=next(row for row in c.get(P+"/outbox").json()["items"] if row["id"]==state["approved"]["id"])
        assert outbox["status"]=="unknown" and outbox["error_code"]=="INTERRUPTED"
        assert outbox["x_sandbox_attempt"]=={"estimated_micros":60,"state":"unknown"}
        assert channel_send(c,outbox).status_code==409
        assert account(c,"123")["writes"]==1
        assert submit(c,prompt="old approval fixture",token=state["image_approval"]).status_code==403
        async def check():
            db=c.app.state.chat.db
            ids=state["fixture_ids"]
            assert db.all("SELECT id,content,sender_kind FROM messages ORDER BY conversation_id,seq")==state["history"]
            assert db.one("SELECT SUM(reserved_tokens) n FROM usage")["n"]==state["reserved"]
            assert not db.all("SELECT id FROM usage WHERE status='reserved'")
            assert db.one("SELECT u.status FROM usage u JOIN turns t ON t.id=u.turn_id WHERE t.run_id=?",(state["running"],))["status"]=="unknown"
            for table,key in [("image_generation_jobs","image"),("tts_requests","tts"),("stt_requests","stt"),("media_jobs","media"),("channel_model_attempts","channel_model")]:
                assert db.one("SELECT state FROM "+table+" WHERE id=?",(ids[key],))["state"]=="unknown"
            assert db.one("SELECT status FROM media_usage WHERE job_id=?",(ids["media"],))["status"]=="unknown"
            assert db.one("SELECT status FROM info_request_details WHERE call_id=?",(ids["info"],))["status"]=="unknown"
            assert db.one("SELECT status FROM info_audit WHERE id=?",(ids["audit"],))["status"]=="failed"
            assert not db.all("SELECT * FROM tts_audio")
            assert db.one("SELECT preview_png FROM image_generation_jobs WHERE id=?",(ids["image"],))["preview_png"] is None
            assert db.all("PRAGMA integrity_check")==[{"integrity_check":"ok"}]
            assert not db.all("PRAGMA foreign_key_check")
            before=db.all("SELECT * FROM events")
            db.recover()
            assert db.all("SELECT * FROM events")==before
        c.portal.call(check)
        assert not provider.requests
        assert finish(c,send(c,state["cid"],"fresh fixture"))[0]["status"]=="completed"
        assert len(provider.requests)==1


def test_clock_rollback_and_resume_no_replay(tmp_path):
    clock=Clock()
    with clock_client(tmp_path,clock) as c:
        cid=create(c,roles(c,1),"private")["id"]
        ch=channel_setup(c)
        assert save(c,ch)[0].status_code==200
        add(c,cid)
        clock.move(1);tick(c)
        assert len(history(c,cid))==len(drafts(c))==1
        # Move backwards, explicitly reschedule a due slot behind the high-water.
        clock.move(-2);tick(c)
        assert c.get(P+"/runtime").json()["scheduler_clock_blocked"]
        add(c,cid,clock="08:00",title="rollback slot")
        assert save(c,ch,clock="08:00")[0].status_code==200
        clock.move(1);tick(c)
        assert len(history(c,cid))==len(drafts(c))==1
        assert c.get(P+"/runtime").json()["scheduler_clock_blocked"]
        clock.move(1);tick(c)
        assert not c.get(P+"/runtime").json()["scheduler_clock_blocked"]
        assert len(history(c,cid))==len(drafts(c))==1
        assert any(x["reason"]=="expired" for x in data(c)["history"])
        assert any(x["reason"]=="expired" for x in channel_data(c)["history"])
        tick(c)
        assert len(history(c,cid))==len(drafts(c))==1


def test_elapsed_sleep_and_forward_jump_skip_due_slot(tmp_path):
    clock=Clock()
    with clock_client(tmp_path,clock) as c:
        cid=create(c,roles(c,1),"private")["id"]
        ch=channel_setup(c)
        assert save(c,ch)[0].status_code==200
        add(c,cid)
        elapsed=[0]
        async def inject():
            c.app.state.scheduler.elapsed_clock=lambda:elapsed[0]
            c.app.state.scheduler.last_elapsed=elapsed[0]
        c.portal.call(inject)
        # A sleep/stall of >60s even if wall-time slot itself is still current.
        elapsed[0]+=120;clock.move(1);tick(c)
        assert not history(c,cid) and not drafts(c)
        assert data(c)["history"][0]["reason"]=="expired"
        assert channel_data(c)["history"][0]["reason"]=="expired"
        # A forward wall jump while elapsed clock advances normally.
        elapsed[0]+=2;clock.move(1440);tick(c)
        assert not history(c,cid) and not drafts(c)
        assert len(data(c)["history"])==len(channel_data(c)["history"])==2
        # Ordinary next tick still executes an independently scheduled future slot.
        add(c,cid,clock="08:02",title="normal")
        clock.move(1)
        for _ in range(30):
            elapsed[0]+=2
        tick(c)
        assert len(history(c,cid))==1


def test_active_proactive_result_rejected_after_clock_rollback(tmp_path):
    from cyberlife.providers import ModelEvent
    from test_proactive import enable as enable_ai,config,end
    clock=Clock()
    class Gate(RecordingMock):
        def __init__(self):
            super().__init__()
            self.release=asyncio.Event()
        async def stream(self,request):
            self.requests.append(request)
            yield ModelEvent("delta","uncommitted reply")
            await self.release.wait()
            yield ModelEvent("finish")
    provider=Gate()
    with clock_client(tmp_path,clock,provider) as c:
        cid=create(c,roles(c,1),"private")["id"]
        enable_ai(c,config(cid))
        clock.move(1);tick(c)
        rid=data(c)["history"][0]["run_id"]
        wait_for(c,rid,"running")
        # Move wall time before the scheduled slot, without requiring the next tick.
        clock.move(-1)
        async def release():
            provider.release.set()
        c.portal.call(release)
        result=end(c,rid)
        assert result["status"]=="failed" and result["error_code"]=="CLOCK_CHANGED"
        assert len(history(c,cid))==1 and history(c,cid)[0]["sender_kind"]=="system"
        tick(c)
        clock.move(1);tick(c)
        assert len(provider.requests)==1 and len(history(c,cid))==1


if __name__=="__main__":
    crash_child(Path(sys.argv[1]))
