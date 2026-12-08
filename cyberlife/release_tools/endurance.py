"""Isolated, real elapsed-time endurance runner. Never accepts an existing data root."""
import argparse
import asyncio
import csv
import json
import math
import os
import platform
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from datetime import datetime,timedelta,timezone
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import httpx
from cyberlife import __version__
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.gateway import OpenAICompatible
from cyberlife.channels import XAdapter
from cyberlife.image_assets import encode_png
from cyberlife.media_providers import fixture_wav
from cyberlife.stt import check_audio
from cyberlife.providers import ModelEvent
from cyberlife.maintenance import check
if __package__:
    from .benchmark_resources import working_set
else:
    from benchmark_resources import working_set

P="/api/v1"
DAY=86400
MAX_ROOT=512*1024*1024
MIN_FREE=512*1024*1024
FIELDS=("elapsed_sec","wall_utc","cycles","model_calls","chat_runs","replays","media_batches","scheduled_messages",
        "cpu_percent_one_core","working_set_bytes","db_bytes","wal_bytes","backup_bytes","log_bytes","root_bytes","free_bytes","cycle_ms")


class FixtureModel:
    def __init__(self):
        self.calls=0
    async def stream(self,request):
        self.calls+=1
        yield ModelEvent("delta","synthetic reply")
        await asyncio.sleep(0)
        yield ModelEvent("finish")


class Failure(RuntimeError):
    pass


def require(condition,code):
    if not condition:
        raise Failure(code)


def key():
    return str(uuid4())


def disk_sample(root):
    def size(path):
        return path.stat().st_size if path.is_file() else 0
    def tree(path):
        return sum(size(p) for p in path.rglob("*") if p.is_file() and not p.is_symlink())
    return {"db_bytes":size(root/"data"/"cyberlife.sqlite3"),"wal_bytes":size(root/"data"/"cyberlife.sqlite3-wal"),
            "backup_bytes":tree(root/"backups"),"log_bytes":tree(root/"logs"),
            "root_bytes":tree(root),"free_bytes":shutil.disk_usage(root).free}


def atomic_report(root,report):
    temp=root/"report.json.tmp"
    temp.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    os.replace(temp,root/"report.json")


def memory_comparison(samples,duration,interval):
    # First complete hour after the one-hour warmup vs last complete hour.
    early=[s["working_set_bytes"] for s in samples if 3600<=s["elapsed_sec"]<7200 and s["working_set_bytes"] is not None]
    late=[s["working_set_bytes"] for s in samples if duration-3600<=s["elapsed_sec"]<=duration and s["working_set_bytes"] is not None]
    needed=max(2,math.floor(3600/interval*.8))
    if duration<DAY or len(early)<needed or len(late)<needed:
        return {"status":"not_measured","reason":"insufficient_24h_hourly_samples"}
    first,last=statistics.mean(early),statistics.mean(late)
    if first<=0:
        return {"status":"not_measured","reason":"invalid_baseline"}
    growth=round((last/first-1)*100,3)
    return {"status":"within_20_percent" if growth<=20 else "above_20_percent",
            "first_stable_hour_mean_bytes":round(first),"last_hour_mean_bytes":round(last),
            "growth_percent":growth,"first_samples":len(early),"last_samples":len(late),
            "note":"Working set only; inspect full series for sustained linear growth; not leak proof."}


def measurement_summary(report,samples,args):
    report["memory"]=memory_comparison(samples,args.duration_sec,args.interval_sec)
    gaps=[b["elapsed_sec"]-a["elapsed_sec"] for a,b in zip(samples,samples[1:])]
    if samples:
        gaps += [samples[0]["elapsed_sec"],max(0,report["elapsed_sec"]-samples[-1]["elapsed_sec"])]
    report["max_sample_gap_sec"]=round(max(gaps,default=report["elapsed_sec"]),3)
    wall_start=datetime.fromisoformat(report["measurement_started_utc"])
    wall_end=datetime.fromisoformat(report["measurement_finished_utc"])
    report["wall_elapsed_sec"]=round((wall_end-wall_start).total_seconds(),3)
    deviations=[abs((datetime.fromisoformat(row["wall_utc"])-wall_start).total_seconds()-row["elapsed_sec"]) for row in samples]
    deviations.append(abs(report["wall_elapsed_sec"]-report["elapsed_sec"]))
    report["max_wall_monotonic_difference_sec"]=round(max(deviations),3)
    expected=math.ceil(args.duration_sec/args.interval_sec)
    report["expected_cycles"]=expected
    report["coverage_ratio"]=len(samples)/expected
    if args.duration_sec<DAY:
        return "not_run_short_duration"
    if (report["elapsed_sec"]>=DAY and report["wall_elapsed_sec"]>=DAY-1
        and report["coverage_ratio"]>=.95 and report["max_sample_gap_sec"]<=args.interval_sec*2+5
        and report["max_wall_monotonic_difference_sec"]<=5
        and report["memory"]["status"]=="within_20_percent"):
        return "backend_measurement_completed_review_required"
    return "measurement_incomplete_or_threshold_failed"


def arguments(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-sec",type=int,default=DAY)
    parser.add_argument("--interval-sec",type=int,default=60)
    parser.add_argument("--media-every",type=int,default=120,help="cycles between media batches; first cycle always runs")
    parser.add_argument("--schedule-every",type=int,default=60,help="cycles between simulated daily scheduler ticks")
    args=parser.parse_args(argv)
    if not 1<=args.duration_sec<=DAY or not 1<=args.interval_sec<=3600 or args.interval_sec>args.duration_sec:
        parser.error("duration must be 1..86400 seconds; interval 1..3600 and <= duration")
    if args.media_every<1 or args.schedule_every<1:
        parser.error("cadences must be positive")
    cycles=math.ceil(args.duration_sec/args.interval_sec)
    if cycles>2000 or math.ceil(cycles/args.media_every)>20:
        parser.error("maximum 2000 cycles and 20 media batches per run; increase cadence")
    return args


async def exercise(root,args,report,samples):
    model=FixtureModel()
    network_attempts=0
    def deny_network(request):
        nonlocal network_attempts
        network_attempts+=1
        raise Failure("unexpected_external_transport")
    transport=httpx.MockTransport(deny_network)
    clock=[datetime(2026,1,1,0,0,tzinfo=timezone.utc)]
    app=create_app(Settings(root,daily_token_limit=100000000,monthly_token_limit=100000000,
                            max_parallel_runs=2,search_provider="off"),model,
                   gateway=OpenAICompatible(transport),channel_adapter=XAdapter(transport,lambda:"synthetic"),
                   scheduler_clock=lambda:clock[0])
    async with app.router.lifespan_context(app):
        svc=app.state.chat
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765",trust_env=False) as c:
            async def request(method,path,status=200,**kwargs):
                r=await c.request(method,P+path,**kwargs)
                require(r.status_code==status,f"{method} {path.split('/')[1]} expected {status} got {r.status_code}")
                return r
            async def get(path):
                return (await request("GET",path)).json()
            async def post(path,body,status=200):
                return (await request("POST",path,status,json=body)).json()
            async def patch(path,body):
                return (await request("PATCH",path,json=body)).json()
            c.headers["X-Session-Token"]=(await get("/session"))["token"]
            roles=[];convs=[]
            for i in range(2):
                role=await post("/characters",{"name":"fixture role "+str(i)},201)
                roles.append(role["id"])
                conv=await post("/conversations",{"title":"fixture chat "+str(i),"kind":"private","member_ids":[role["id"]]},201)
                convs.append(conv["id"])
            for profile in (await get("/media/profiles"))["items"]:
                if profile["id"] in ("mock-stt","mock-tts"):
                    await patch("/media/profiles/"+profile["id"],{"expected_revision":profile["revision"],"label":profile["label"],"enabled":True})
            setting=await get("/media/settings")
            await patch("/media/settings",{"expected_revision":setting["revision"],"daily_stt_limit":100,"daily_tts_limit":100})
            v=await get("/characters/"+roles[0]+"/voice")
            await patch("/characters/"+roles[0]+"/voice",{"provider":"mock","profile_id":"mock-tts","voice_id":"mock-soft","rate":0,"expected_revision":v["revision"]})
            ir="/media/image-generation"
            setting=await get(ir+"/settings")
            await patch(ir+"/settings",{"enabled":True,"daily_limit":20,"expected_revision":setting["revision"]})
            # A simulated day per scheduler batch; real elapsed time is never accelerated.
            await post("/scheduled-jobs",{"id":key(),"config":{"conversation_id":convs[0],"title":"fixture schedule","content":"fixture scheduled text","clock":"00:01","offset_minutes":0,"quiet_start":"22:00","quiet_end":"00:00","frequency":"daily","enabled":True}},201)
            png=encode_png(128,128,random.Random(62).randbytes(128*128*4))
            wav=fixture_wav();meta=check_audio(wav)
            counts={"cycles":0,"chat_runs":0,"replays":0,"media_batches":0,"scheduled_messages":0}
            report["counts"]=counts
            def integrity():
                with closing(sqlite3.connect(root/"data"/"cyberlife.sqlite3")) as db:
                    check(db)
                report["integrity_checks"]+=1
            def count(table,where="1=1"):
                return svc.db.one("SELECT COUNT(*) n FROM "+table+" WHERE "+where)["n"]
            async def cycle(index):
                # Two independent conversations run concurrently. Replay each request once.
                async def chat(cid):
                    path="/conversations/"+cid+"/messages"
                    b={"client_message_id":key(),"content":"fixture cycle "+str(index)}
                    r=await post(path,b,202)
                    replay=await post(path,b,202)
                    require(r["run_id"]==replay["run_id"],"chat_replay_mismatch")
                    return r["run_id"]
                runs=await asyncio.gather(*(chat(cid) for cid in convs))
                async with asyncio.timeout(10):
                    while svc.tasks:
                        await asyncio.sleep(.005)
                for rid in runs:
                    require(svc.run(rid)["status"]=="completed","chat_not_completed")
                counts["chat_runs"]+=2;counts["replays"]+=2
                if index%args.media_every==0:
                    speech="/characters/"+roles[0]+"/speech"
                    approval=await post(speech+"/preview",{"client_key":key()})
                    b={"approval_token":approval["approval_token"]}
                    audio=await post(speech,b)
                    require(audio["state"]=="completed" and (await post(speech,b))["id"]==audio["id"],"tts_replay_mismatch")
                    await request("GET","/media/audio/"+audio["id"]+"/wav")
                    stt="/conversations/"+convs[0]
                    a=await post(stt+"/stt-preview",{"provider":"mock","profile_id":"mock-stt","client_key":key(),"sha256":meta["sha256"],"bytes":meta["bytes"],"duration_ms":meta["duration_ms"]})
                    async def transcribe():
                        return (await request("POST",stt+"/stt-transcribe",content=wav,headers={"Content-Type":"audio/wav","X-Media-Approval":a["approval_token"]})).json()
                    first,again=await transcribe(),await transcribe()
                    require(first["state"]=="completed" and again["id"]==first["id"] and again["replayed"],"stt_replay_mismatch")
                    img=(await request("POST","/media/images",content=png,headers={"Content-Type":"image/png"})).json()
                    await request("GET","/media/images/"+img["id"]+"/thumbnail")
                    prompt="fixture image "+str(index)
                    a=await post(ir+"/preview",{"provider":"mock","size":256,"prompt":prompt,"client_key":key()})
                    b={"provider":"mock","size":256,"prompt":prompt,"approval_token":a["approval_token"]}
                    gen=await post(ir+"/jobs",b)
                    require(gen["state"]=="completed" and (await post(ir+"/jobs",b))["id"]==gen["id"],"image_replay_mismatch")
                    await request("GET",ir+"/jobs/"+gen["id"]+"/preview")
                    await post(ir+"/jobs/"+gen["id"]+"/discard",{"confirm":True})
                    counts["media_batches"]+=1;counts["replays"]+=3
                if index%args.schedule_every==0:
                    clock[0]+=timedelta(minutes=1) if counts["scheduled_messages"]==0 else timedelta(days=1)
                    app.state.scheduler.tick();app.state.scheduler.tick()
                    counts["scheduled_messages"]+=1
                for cid in convs:
                    require(isinstance((await get("/conversations/"+cid+"/messages"))["items"],list),"invalid_history")
                for path in ("/media/images","/media/audio","/scheduled-jobs","/runtime"):
                    await get(path)
                counts["cycles"]+=1
                require(not svc.tasks and not svc.executing and not app.state.tts_active and not app.state.stt_active and not app.state.avatar_active,"resource_guard_leak")
                require(not svc.storage_fault and app.state.scheduler.task and not app.state.scheduler.task.done(),"background_task_failed")
                require(not network_attempts,"unexpected_external_transport")
                require(model.calls==counts["chat_runs"]==count("runs","status='completed'")==count("runs"),"duplicate_or_failed_chat")
                require(count("messages")==counts["chat_runs"]*2+counts["scheduled_messages"],"message_count_mismatch")
                require(count("scheduled_occurrences","status='sent'")==counts["scheduled_messages"]==count("scheduled_occurrences"),"duplicate_or_skipped_schedule")
                require(count("tts_requests")==count("stt_requests")==count("image_generation_jobs")==count("image_resources")==counts["media_batches"],"media_count_mismatch")
                require(count("usage","status='reserved'")==0 and count("outbox")==0,"unexpected_pending_or_outbound")
            integrity()
            start=time.monotonic()
            last=start;last_cpu=time.process_time()
            report["measurement_started_utc"]=datetime.now(timezone.utc).isoformat()
            deadline=start+args.duration_sec
            next_at=start
            with (root/"samples.csv").open("w",encoding="utf-8",newline="") as f:
                writer=csv.DictWriter(f,fieldnames=FIELDS);writer.writeheader();f.flush()
                while time.monotonic()<deadline:
                    require(shutil.disk_usage(root).free>=MIN_FREE,"disk_reserve_reached")
                    t=time.monotonic()
                    async with asyncio.timeout(30):
                        await cycle(counts["cycles"])
                    end=time.monotonic();cpu=time.process_time()
                    disk=disk_sample(root)
                    require(disk["root_bytes"]<=MAX_ROOT and disk["free_bytes"]>=MIN_FREE,"disk_guard_reached")
                    row={"elapsed_sec":round(end-start,3),"wall_utc":datetime.now(timezone.utc).isoformat(),
                         **counts,"model_calls":model.calls,"cpu_percent_one_core":round(100*(cpu-last_cpu)/max(end-last,0.001),3),
                         "working_set_bytes":working_set(),**disk,"cycle_ms":round((end-t)*1000,3)}
                    samples.append(row);writer.writerow(row);f.flush()
                    last,last_cpu=end,cpu
                    if counts["cycles"]%60==0:
                        integrity()
                        print("sample",counts["cycles"],"elapsed",row["elapsed_sec"],flush=True)
                    # Skip missed cycles; never launch catch-up bursts.
                    next_at+=args.interval_sec
                    if next_at<=end:
                        next_at+=math.ceil((end-next_at+0.001)/args.interval_sec)*args.interval_sec
                    await asyncio.sleep(max(0,min(next_at,deadline)-time.monotonic()))
            integrity()
            report["elapsed_sec"]=round(time.monotonic()-start,3)
            report["measurement_finished_utc"]=datetime.now(timezone.utc).isoformat()
            report["network_attempts"]=network_attempts
            report["duplicate_or_failed_tasks"]=0
            report["counts"]=counts
            report["last_sample"]=samples[-1] if samples else None


def main(argv=None):
    args=arguments(argv)
    # Fixed ignored repository logs parent, unique fresh directory; never use CYBERLIFE_HOME.
    base=Path(__file__).resolve().parents[1]/"logs"/"endurance"
    for folder in (base.parent,base):
        require(not folder.is_symlink() and folder.resolve()==folder.absolute(),"unsafe_report_directory")
        folder.mkdir(exist_ok=True)
    if shutil.disk_usage(base).free<MIN_FREE:
        print("Insufficient free disk for isolated test",file=sys.stderr)
        return 2
    root=Path(tempfile.mkdtemp(prefix="run-",dir=base))
    report={"version":__version__,"platform":platform.platform(),"python":platform.python_version(),
            "logical_cpus":os.cpu_count(),"sqlite":sqlite3.sqlite_version,"requested_sec":args.duration_sec,
            "interval_sec":args.interval_sec,"media_every":args.media_every,"schedule_every":args.schedule_every,
            "status":"running","acceptance_24h":"not_completed","integrity_checks":0,
            "scope":"isolated ASGI Mock; backend process CPU/working set only; simulated scheduler days"}
    samples=[]
    atomic_report(root,report)
    print("report directory:",root,flush=True)
    code=0
    try:
        asyncio.run(exercise(root,args,report,samples))
        report["status"]="completed"
        # A 24h measurement is not a release acceptance; UI/native resources and trend review remain separate.
        report["acceptance_24h"]=measurement_summary(report,samples,args)
        if report["acceptance_24h"]=="measurement_incomplete_or_threshold_failed":code=1
    except KeyboardInterrupt:
        report["status"]="interrupted";code=130
    except Exception as exc:
        report["status"]="failed";report["error"]=str(exc) if isinstance(exc,Failure) else type(exc).__name__;code=1
    finally:
        report["samples"]=len(samples)
        report["finished_utc"]=datetime.now(timezone.utc).isoformat()
        atomic_report(root,report)
        print(json.dumps({k:report[k] for k in ("status","acceptance_24h","samples","integrity_checks")}),flush=True)
        if code==1 and "error" in report:print("Failure:",report["error"],file=sys.stderr)
    return code


if __name__=="__main__":
    raise SystemExit(main())
