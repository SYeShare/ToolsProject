"""Validate the extracted release from a clean temporary home, with no model/API traffic."""
import argparse
import hashlib
import shutil
import sqlite3
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.request import build_opener, ProxyHandler, Request
from uuid import uuid4
import zipfile

def main(archive,previous=None):
    with TemporaryDirectory(prefix="cyberlife-portable-") as tmp:
        root=Path(tmp)
        extracted=root/"portable space"
        extracted.mkdir()
        with zipfile.ZipFile(archive) as z:
            for entry in z.infolist():
                if not (extracted/entry.filename).resolve().is_relative_to(extracted):
                    raise RuntimeError("Unsafe ZIP path")
            z.extractall(extracted)
        package,=list(extracted.iterdir())
        candidate_version=json.loads((package/"version.json").read_text(encoding="utf-8"))["version"]
        exe=package/"runtime"/"python.exe"
        command=[str(exe),"-I","-B","-m","cyberlife"]
        home=root/"private-home"
        home.mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        (home/"config.toml").write_text("[server]\nport="+str(port)+"\n",encoding="utf-8")
        env={k:v for k,v in os.environ.items() if not k.startswith("CYBERLIFE_") and not k.startswith("PYTHON")}
        env["CYBERLIFE_HOME"]=str(home)
        env["PYTHONPATH"]=str(root/"not-a-package")
        env["PATH"]=str(Path(os.environ["SystemRoot"])/"System32")
        def cli(*args,ok=True):
            result=subprocess.run(command+list(args),cwd=root,env=env,timeout=45,capture_output=True,text=True,encoding="utf-8",errors="replace")
            if (result.returncode==0)!=ok:
                raise RuntimeError("CLI unexpected result: "+str(args)+"\n"+result.stdout+"\n"+result.stderr)
            return result.stdout
        print(cli("--verify-release").strip(),flush=True)
        subprocess.run([str(package/"CyberLife.exe"),"--self-test"],cwd=root,env=env,timeout=20,check=True)
        assert json.loads(cli("--desktop-state"))["state"]=="free"
        print("PASS native controller self-test and free service detection",flush=True)
        meta=package/"build-info.json"
        original=meta.read_bytes()
        meta.write_bytes(original+b" ")
        cli("--verify-release",ok=False)
        meta.write_bytes(original)
        print("PASS release detects tampered file",flush=True)
        opener=build_opener(ProxyHandler({}))
        token=None
        def request(path,body=None,method=None,raw_type=None):
            headers={}
            if token: headers["X-Session-Token"]=token
            data=None
            if body is not None:
                headers["Content-Type"]=raw_type or "application/json"
                data=body if raw_type else json.dumps(body).encode("utf-8")
            with opener.open(Request(f"http://127.0.0.1:{port}"+path,data,headers,method=method),timeout=3) as response:
                raw=response.read()
                return json.loads(raw) if "application/json" in response.headers.get("Content-Type","") else raw
        process=None
        def start(expected_version=candidate_version,expected_schema=46):
            nonlocal process,token
            token=None
            process=subprocess.Popen(command+["--ui"],cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if process.poll() is not None:
                    raise RuntimeError("Packaged server exited")
                try:
                    health=request("/api/v1/health")
                    if health["version"]==expected_version and health["db_schema"]==expected_schema:
                        token=request("/api/v1/session")["token"]
                        return
                except (OSError,ValueError,KeyError):
                    pass
                time.sleep(.15)
            raise RuntimeError("Packaged health timed out")
        def stop():
            nonlocal process
            cli("--stop")
            process.wait(timeout=20)
            if process.returncode:
                raise RuntimeError("Packaged server did not stop cleanly")
            process=None
        try:
            start()
            assert b"<html" in request("/")
            desktop=json.loads(cli("--desktop-state"))
            assert desktop=={"state":"ready","port":port,"notification_count":0}
            assert request("/api/v1/desktop/notifications")=={"count":0}
            print("PASS verified desktop state and notification baseline",flush=True)
            role=request("/api/v1/characters",{"name":"Portable test"})
            cid=request("/api/v1/conversations",{"title":"Portable test","member_ids":[role["id"]]})["id"]
            run=request("/api/v1/conversations/"+cid+"/messages",{"client_message_id":str(uuid4()),"content":"offline"})["run_id"]
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if request("/api/v1/runs/"+run)["status"]=="completed":
                    break
                time.sleep(.15)
            else: raise RuntimeError("Packaged chat timed out")
            msgs=request("/api/v1/conversations/"+cid+"/messages")["items"]
            assert len(msgs)==2 and msgs[-1]["model_source"]["provider"]=="mock"
            print("PASS extracted release health, UI, Mock chat and metrics",flush=True)
            media="/api/v1/media/"
            profile=next(p for p in request(media+"profiles")["items"] if p["id"]=="mock-tts")
            request(media+"profiles/mock-tts",{"expected_revision":profile["revision"],"label":profile["label"],"enabled":True},"PATCH")
            rid=role["id"]
            role_path="/api/v1/characters/"+rid
            request(role_path+"/voice",{"provider":"mock","profile_id":"mock-tts","voice_id":"mock-soft","rate":0,"expected_revision":0},"PATCH")
            speech=role_path+"/speech"
            suffix="?cid="+cid+"&mid="+msgs[-1]["id"]
            preview=request(speech+"/preview"+suffix,{"client_key":str(uuid4())})
            clip=request(speech+suffix,{"approval_token":preview["approval_token"]})
            assert clip["state"]=="completed"
            clip_id=clip["id"]
            audio_path=media+"audio/"+clip_id+"/wav"
            wav=request(audio_path)
            assert wav[:4]==b"RIFF" and len(wav)==clip["bytes"]
            preview=request(speech+"/preview"+suffix,{"client_key":str(uuid4())})
            assert preview["cached"]
            assert request(speech+suffix,{"approval_token":preview["approval_token"]})["cached"]
            assert request(media+"audio-usage")["cache_hits"]==1
            policy=request(media+"audio")["settings"]
            assert policy["count"]==1 and not policy["auto_cleanup"]
            request(media+"audio-policy",{"capacity_mib":32,"retention_days":7,"auto_cleanup":True,"expected_revision":policy["revision"]},"PATCH")
            assert request(media+"audio-cleanup/preview",{})["items"]==[]
            print("PASS packaged Mock TTS, WAV, cache, resource policy and same-day protection",flush=True)
            cli("--backup-db",ok=False)
            stop()
            assert json.loads(cli("--desktop-state"))["state"]=="free"
            cli("--backup-db")
            backup,=list((home/"backups").glob("manual-*.sqlite3"))
            start()
            assert len(request("/api/v1/conversations/"+cid+"/messages")["items"])==2
            assert request(audio_path)==wav
            assert request(media+"audio")["settings"]["auto_cleanup"]
            request(media+"audio/"+clip_id,{"confirm":True},"DELETE")
            assert request(media+"audio")["settings"]["count"]==0
            request("/api/v1/characters",{"name":"After backup"})
            stop()
            cli("--restore-db",str(backup),ok=False)
            cli("--restore-db",str(backup),"--confirm-restore")
            assert len(list((home/"backups").glob("before-restore-*.sqlite3")))==1
            assert len(list((home/"backups").glob("daily-*.sqlite3")))==1
            start()
            assert request("/api/v1/runtime")["paused"]
            assert len(request("/api/v1/characters")["items"])==1
            assert len(request("/api/v1/conversations/"+cid+"/messages")["items"])==2
            restored=request(media+"audio")["settings"]
            assert restored["count"]==1 and restored["capacity_mib"]==32 and restored["retention_days"]==7 and not restored["auto_cleanup"]
            assert request(audio_path)==wav
            assert request(media+"audio-usage")["cache_hits"]==1
            assert not request(media+"tts-settings")["enabled"]
            assert not request(media+"stt-settings")["enabled"]
            assert all(not p["enabled"] for p in request(media+"profiles")["items"])
            print("PASS packaged audio backup/restore and disabled media permissions",flush=True)
            print("PASS stopped backup, restart persistence, guarded restore, pre-restore and daily backup",flush=True)
            request("/api/v1/runtime/pause",{"paused":False})
            generation=media+"image-generation"
            assert not request(generation+"/settings")["enabled"]
            assert not request(generation+"/live-settings")["enabled"]
            assert not request(generation+"/comfy-settings")["enabled"]
            settings=request(generation+"/settings")
            request(generation+"/settings",{"enabled":True,"daily_limit":5,"expected_revision":settings["revision"]},"PATCH")
            gp=request(generation+"/preview",{"prompt":"portable pattern","size":256,"client_key":str(uuid4())})
            job=request(generation+"/jobs",{"prompt":"portable pattern","size":256,"approval_token":gp["approval_token"]})
            assert job["state"]=="completed" and not job["asset_id"]
            jp=generation+"/jobs/"+job["id"]
            png=request(jp+"/preview")
            assert png[:8]==b"\x89PNG\r\n\x1a\n"
            aid=request(jp+"/save",{"confirm":True})["asset_id"]
            original_path=media+"images/"+aid+"/original"
            assert request(original_path)==png
            # Use the existing private conversation with the existing mock model.
            roles=request("/api/v1/characters")["items"]
            model_id=roles[0]["model_profile_id"]
            cap="/api/v1/models/"+model_id+"/vision-capability"
            cv=request(cap)
            assert not cv["enabled"]
            request(cap,{"enabled":True,"expected_revision":cv["revision"],"model_revision":cv["model_revision"]},"PATCH")
            draft={"client_message_id":str(uuid4()),"content":"portable vision","attachment_ids":[aid]}
            preview=request("/api/v1/conversations/"+cid+"/preview",draft)
            draft["vision_approval"]=preview["approval_token"]
            vr=request("/api/v1/conversations/"+cid+"/messages",draft)["run_id"]
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if request("/api/v1/runs/"+vr)["status"]=="completed":break
                time.sleep(.15)
            else:raise RuntimeError("Packaged vision chat timed out")
            history=request("/api/v1/conversations/"+cid+"/messages")["items"]
            assert len(history)==4 and history[-2]["attachments"][0]["asset_id"]==aid
            assert request(media+"images?reference=referenced")["items"][0]["id"]==aid
            assert request(media+"image-cleanup/preview",{})["items"]==[]
            print("PASS packaged Mock image generation, PNG asset, vision attachment and protected cleanup",flush=True)
            content=b"portable,fixture\n1,2\n"
            f=request(media+"files?name=portable.csv",content,"POST","application/octet-stream")
            fid=f["id"];fp=media+"files/"+fid
            assert request(fp)==content
            assert request(media+"files/orphans/preview",{})["items"]==[]
            stop()
            cli("--backup-db")
            bundle,=list((home/"backups").glob("manual-*.zip"))
            with zipfile.ZipFile(bundle) as z:
                m=json.loads(z.read("manifest.json"))
                assert m["files"]==[{"id":fid,"bytes":len(content),"sha256":f["sha256"]}]
                assert z.read("files/"+fid+".bin")==content
            start()
            assert request(fp)==content
            removed=request(fp,{"confirm":True,"expected_sha256":f["sha256"]},"DELETE")
            assert removed["file_removed"] and removed["released_bytes"]==len(content)
            assert request(media+"files")["items"]==[]
            stop()
            cli("--restore-db",str(bundle),"--confirm-restore")
            start()
            assert request("/api/v1/runtime")["paused"]
            assert request(fp)==content and request(original_path)==png and request(audio_path)==wav
            assert request("/api/v1/conversations/"+cid+"/messages")["items"][-2]["attachments"][0]["asset_id"]==aid
            assert not request(cap)["enabled"]
            for name in ("settings","live-settings","comfy-settings"):
                assert not request(generation+"/"+name)["enabled"]
            assert not request(media+"tts-settings")["enabled"]
            print("PASS packaged file import/download/delete, ZIP manifest and complete media restore",flush=True)
            # Independent local channel smoke; no official adapter call.
            request("/api/v1/runtime/pause",{"paused":False})
            ch=request("/api/v1/channels",{"id":str(uuid4()),"config":{"platform":"qq","mode":"mock","label":"Portable QQ fixture","account_id":"fixture","destination":"target","enabled":True,"allow_read":True,"allow_write":True}})
            caps=request("/api/v1/channels/capabilities")["items"]
            assert len([x for x in caps if x["state"]=="blocked" and not x["read"] and not x["write"]])==3
            cp="/api/v1/channels/"+ch["id"]
            event={"event_id":"fixture-event","actor_id":"fixture-actor","destination":"target","content":"offline fixture"}
            e=request(cp+"/mock-event",event)
            assert request(cp+"/mock-event",event)["id"]==e["id"]
            d=request("/api/v1/outbox",{"id":str(uuid4()),"channel_id":ch["id"],"source_id":e["id"],"title":"","content":"offline reply"})
            dp="/api/v1/outbox/"+d["id"]
            d=request(dp+"/review",{"expected_revision":d["revision"],"decision":"approve","review_digest":d["review_digest"]})
            d=request(dp+"/send",{"expected_revision":d["revision"],"confirm":True})
            assert d["status"]=="sent"
            assert request(cp+"/governance?kind=audit")["metadata_only"]
            assert not request(cp+"/retention")["enabled"]
            assert request(cp+"/draft-redaction-preview",{"retention_days":30})["count"]==0
            request(cp+"/retention",{"expected_revision":0,"days":30,"enabled":True,"confirm":True},"PUT")
            stop()
            cli("--backup-db")
            latest=max((home/"backups").glob("manual-*.zip"),key=lambda p:p.stat().st_mtime_ns)
            cli("--restore-db",str(latest),"--confirm-restore")
            start()
            assert request("/api/v1/runtime")["paused"]
            assert not request(cp+"/retention")["enabled"]
            assert request("/api/v1/outbox")["items"][0]["status"]=="sent"
            assert not request("/api/v1/channel-accounts")["items"][0]["enabled"]
            print("PASS packaged local channel review, dedup, metadata and restore revocation",flush=True)
            request("/api/v1/runtime/pause",{"paused":False})
            # New v0.9 local features, verified against the extracted package.
            role_path="/api/v1/characters/"+rid
            current=next(x for x in request("/api/v1/characters")["items"] if x["id"]==rid)
            h=request(role_path+"/growth-proposals",{"expected_revision":current["revision"],"patch":{"style":"portable growth"},"reason":"manual fixture"})
            proposal=h["proposals"][0]
            assert proposal["status"]=="pending"
            current=request(role_path+"/growth-proposals/"+proposal["id"]+"/review",{"expected_revision":current["revision"],"expected_proposal_revision":proposal["revision"],"decision":"approve","confirm":True})
            assert current["style"]=="portable growth"
            assert len(request(role_path+"/persona-history")["versions"])==2
            base="/api/v1/conversations/"+cid
            privacy=base+"/privacy"
            original_history=request(base+"/messages")["items"]
            body={"expected_revision":request(base)["revision"],"memories":[{"content":"portable personal fixture","category":"preference"}],"events":[{"kind":"plan","title":"portable event","description":"fixture"}]}
            p=request(privacy+"/import-preview",body)
            assert p["status"]=="pending" and not request(base+"/memories")["items"]
            request(privacy+"/import",{**body,"approval_token":p["approval_token"],"confirm":True})
            assert request(base+"/memories")["items"][0]["status"]=="pending"
            assert request(base+"/life-events")["items"][0]["status"]=="pending"
            exported=request(privacy+"/export",{"sections":["memories","events"]})
            assert exported["format"]=="cyberlife-personal-data-v1" and exported["sections"]["memories"][0]["content"]=="portable personal fixture"
            assert "guard_json" not in str(exported) and "messages" not in exported["sections"]
            state=base+"/social/"+rid+"/state"
            assert not request(state)["active"]
            assert request(state,{"expected_revision":0,"action":"set","enabled":True,"activity":"portable state","confirm":True},"PATCH")["active"]
            policy=base+"/companion-policy"
            assert not request(policy)["enabled"]
            cfg={"expected_revision":0,"enabled":True,"allow_greeting":True,"allow_event":True,"quiet_start":"22:00","quiet_end":"08:00","offset_minutes":480,"cooldown_minutes":120,"confirm":True}
            assert request(policy,cfg,"PATCH")["active"]
            # Revocation retains the imported data and chat history.
            revoke={"expected_revision":request(base)["revision"],"action":"revoke","sections":[]}
            p=request(privacy+"/preview",revoke)
            request(privacy+"/apply",{**revoke,"approval_token":p["approval_token"],"confirm":True})
            assert not request(policy)["enabled"] and not request(state)["active"]
            assert request(base+"/memory-policy")["mode"]=="off"
            assert request(base+"/messages")["items"]==original_history
            assert request(base+"/memories")["items"][0]["status"]=="pending"
            print("PASS packaged persona growth, pending personal import/export, state and companion revocation",flush=True)
            second=request("/api/v1/characters",{"name":"Portable second role"})["id"]
            group=request("/api/v1/conversations",{"title":"Portable exchange","kind":"group","member_ids":[rid,second]})["id"]
            gp="/api/v1/conversations/"+group
            exchange={"request_id":str(uuid4()),"topic":"portable exchange","participant_ids":[rid,second],"turns":2,"include_context":False}
            p=request(gp+"/role-exchange/preview",exchange)
            assert p["turn_order"]==[rid,second] and p["external_requests"]==0
            rr=request(gp+"/role-exchange",{**exchange,"approval_token":p["approval_token"],"confirm":True})["run_id"]
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                result=request("/api/v1/runs/"+rr)
                if result["status"]=="completed":break
                if result["status"] in ("failed","cancelled","interrupted"):raise RuntimeError("Packaged exchange failed: "+str(result["status"]))
                time.sleep(.15)
            else:raise RuntimeError("Packaged exchange timed out")
            assert result["role_exchange"] and result["completed_turns"]==2
            assert len(request(gp+"/messages")["items"])==3
            assert request(gp+"/role-exchange",{**exchange,"approval_token":p["approval_token"],"confirm":True})["run_id"]==rr
            print("PASS packaged bounded role exchange and idempotency",flush=True)
            delete={"expected_revision":request(base)["revision"],"action":"delete","sections":["memories","events"]}
            p=request(privacy+"/preview",delete)
            assert p["counts"]["memories"]==1 and p["counts"]["events"]==1
            request(privacy+"/apply",{**delete,"approval_token":p["approval_token"],"confirm":True})
            assert not request(base+"/memories")["items"] and not request(base+"/life-events")["items"]
            assert request(base+"/messages")["items"]==original_history
            assert len(request(privacy+"/audit")["items"])==3
            # Active personal grants are closed by restore, not resumed.
            cfg["expected_revision"]=request(policy)["revision"]
            assert request(policy,cfg,"PATCH")["active"]
            state_rev=request(state)["revision"]
            assert request(state,{"expected_revision":state_rev,"action":"set","enabled":True,"activity":"restore fixture","confirm":True},"PATCH")["active"]
            stop()
            cli("--backup-db")
            latest=max((home/"backups").glob("manual-*.zip"),key=lambda p:p.stat().st_mtime_ns)
            cli("--restore-db",str(latest),"--confirm-restore")
            start()
            assert request("/api/v1/runtime")["paused"]
            assert not request(policy)["enabled"] and not request(state)["active"]
            assert len(request(privacy+"/audit")["items"])==3
            assert request(base+"/messages")["items"]==original_history
            assert request("/api/v1/runs/"+rr)["role_exchange"]
            assert request(fp)==content and request(original_path)==png and request(audio_path)==wav
            print("PASS packaged privacy deletion, audit, restored personal grants and asset/history integrity",flush=True)
            stop()
            if previous:
                # Prior release runs only against a new isolated temporary root.
                known={
                    "daad71bebcc98e83f358997c905863b126bbe4919b3148ff0d19200441070854":("0.8.0-rc.1",39),
                    "2c00b852ac2944fa47a1e23aec2d634fcf9fb37062626df124b3f75fe765b0ec":("0.9.0-rc.1",46),
                }
                with previous.open("rb") as f:
                    old_version,old_schema=known[hashlib.file_digest(f,"sha256").hexdigest()]
                old_dir=root/"previous portable"
                old_dir.mkdir()
                with zipfile.ZipFile(previous) as z:
                    for entry in z.infolist():
                        if not (old_dir/entry.filename).resolve().is_relative_to(old_dir):
                            raise RuntimeError("Unsafe previous ZIP path")
                    z.extractall(old_dir)
                old_package,=list(old_dir.iterdir())
                new_command=command
                old_command=[str(old_package/"runtime"/"python.exe"),"-I","-B","-m","cyberlife"]
                command=old_command
                home=root/"upgrade home";home.mkdir()
                (home/"config.toml").write_text("[server]\nport="+str(port)+"\n",encoding="utf-8")
                env["CYBERLIFE_HOME"]=str(home)
                cli("--verify-release")
                start(old_version,old_schema)
                old_role=request("/api/v1/characters",{"name":"Migration fixture"})["id"]
                old_cid=request("/api/v1/conversations",{"title":"Migration fixture","member_ids":[old_role]})["id"]
                old_base="/api/v1/conversations/"+old_cid
                old_memory=request(old_base+"/memories",{"content":"migration sentinel"})
                stop()
                cli("--backup-db")
                prior_backup,=list((home/"backups").glob("manual-*.sqlite3"))
                with closing(sqlite3.connect(prior_backup)) as db:
                    assert db.execute("PRAGMA user_version").fetchone()[0]==old_schema
                command=new_command
                start()
                assert request(old_base+"/memories")["items"][0]["id"]==old_memory["id"]
                assert request(old_base+"/memories")["items"][0]["content"]=="migration sentinel"
                assert not request(old_base+"/companion-policy")["enabled"]
                assert not request(old_base+"/privacy/audit")["items"]
                stop()
                for version in range(old_schema,46):
                    migration,=list((home/"backups").glob(f"schema-v{version}-*.sqlite3"))
                    with closing(sqlite3.connect(migration)) as db:
                        assert db.execute("PRAGMA user_version").fetchone()[0]==version
                        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
                with closing(sqlite3.connect(home/"data"/"cyberlife.sqlite3")) as db:
                    assert db.execute("PRAGMA user_version").fetchone()[0]==46
                    assert not db.execute("PRAGMA foreign_key_check").fetchone()
                print(f"PASS actual v{old_version} package upgrade schema{old_schema} to 46, {46-old_schema} consistent migration backups",flush=True)
                # Roll back into a separate root; do not hand the migrated database to old code.
                rollback=root/"rollback home";rollback.mkdir()
                (rollback/"data").mkdir()
                shutil.copy2(prior_backup,rollback/"data"/"cyberlife.sqlite3")
                (rollback/"config.toml").write_text("[server]\nport="+str(port)+"\n",encoding="utf-8")
                env["CYBERLIFE_HOME"]=str(rollback)
                command=old_command
                start(old_version,old_schema)
                assert request(old_base+"/memories")["items"][0]["id"]==old_memory["id"]
                stop()
                print("PASS old package rollback with matching stopped backup in separate root",flush=True)
            print("PASS portable release smoke",flush=True)
        finally:
            if process and process.poll() is None:
                try:
                    cli("--stop")
                    process.wait(timeout=20)
                except Exception:
                    # Only the test-owned child, never a discovered/production process.
                    process.terminate()
                    process.wait(timeout=10)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("archive",type=Path)
    parser.add_argument("--previous",type=Path)
    args=parser.parse_args()
    main(args.archive.resolve(),args.previous.resolve() if args.previous else None)
