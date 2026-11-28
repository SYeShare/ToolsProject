"""Validate the extracted release from a clean temporary home, with no model/API traffic."""
import argparse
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

def main(archive):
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
        def request(path,body=None):
            headers={}
            if token: headers["X-Session-Token"]=token
            data=None
            if body is not None:
                headers["Content-Type"]="application/json"
                data=json.dumps(body).encode("utf-8")
            with opener.open(Request(f"http://127.0.0.1:{port}"+path,data,headers),timeout=3) as response:
                raw=response.read()
                return json.loads(raw) if "application/json" in response.headers.get("Content-Type","") else raw
        process=None
        def start():
            nonlocal process,token
            token=None
            process=subprocess.Popen(command+["--ui"],cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if process.poll() is not None:
                    raise RuntimeError("Packaged server exited")
                try:
                    health=request("/api/v1/health")
                    if health["version"]=="0.6.0" and health["db_schema"]==15:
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
            cli("--backup-db",ok=False)
            stop()
            assert json.loads(cli("--desktop-state"))["state"]=="free"
            cli("--backup-db")
            backup,=list((home/"backups").glob("manual-*.sqlite3"))
            start()
            assert len(request("/api/v1/conversations/"+cid+"/messages")["items"])==2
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
            stop()
            print("PASS stopped backup, restart persistence, guarded restore, pre-restore and daily backup",flush=True)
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
    main(parser.parse_args().archive.resolve())
