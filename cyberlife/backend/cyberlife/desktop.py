"""Native desktop controller helpers; never attach to unknown ports."""
import os
import re
import time
import subprocess
from pathlib import Path
from . import __version__
from .lifecycle import identify,port_available,request,stop

def state(cfg):
    if port_available(cfg.port):
        return {"state":"free","port":cfg.port}
    identity=identify(cfg)
    if not identity or not identity.get("ui"):
        return {"state":"blocked","port":cfg.port}
    health=request(cfg.port,"/health")
    if not health or health.get("version")!=__version__:
        return {"state":"version_mismatch","port":cfg.port}
    session=request(cfg.port,"/session")
    notice=request(cfg.port,"/desktop/notifications",token=session["token"]) if session and isinstance(session.get("token"),str) else None
    return {"state":"ready","port":cfg.port,"notification_count":notice.get("count") if notice else None}

def edge_path():
    for key in ("ProgramFiles(x86)","ProgramFiles"):
        root=os.environ.get(key)
        if root:
            path=Path(root)/"Microsoft"/"Edge"/"Application"/"msedge.exe"
            if path.is_file():return path
    return None

def open_window(cfg,*,browser=False):
    if state(cfg)["state"]!="ready":
        return 1
    edge=edge_path()
    if not edge:
        print("Microsoft Edge not found; use the existing browser startup.")
        return 1
    if browser:
        subprocess.Popen([str(edge),"http://127.0.0.1:"+str(cfg.port)+"/?mode=local"],
                         cwd=str(edge.parent),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return 0
    # Dedicated profile, no remote debugging, URL comes only from local settings.
    profile=cfg.data_dir/"desktop-browser"
    subprocess.Popen([str(edge),"--app=http://127.0.0.1:"+str(cfg.port)+"/?mode=local","--user-data-dir="+str(profile),"--no-first-run","--no-default-browser-check","--disable-background-networking","--disable-sync","--disable-extensions"],cwd=str(edge.parent),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return 0

def notification_count(svc):
    return svc.db.one("""SELECT COUNT(*) AS count FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE c.owner_id='local' AND c.archived_at IS NULL AND m.sender_kind='character' AND (EXISTS(SELECT 1 FROM scheduled_occurrences o WHERE o.message_id=m.id) OR EXISTS(SELECT 1 FROM proactive_runs p WHERE p.run_id=m.run_id))""")


def version_order(value):
    match=re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+(?:\.\d+)?))?",value if isinstance(value,str) else "")
    if not match:
        return None
    major,minor,patch,rc=match.groups()
    return (int(major),int(minor),int(patch),rc is None,tuple(map(int,rc.split("."))) if rc else ())


def upgrade_idle(cfg,wait_seconds=20):
    """Only an explicit launch may replace a verified, older managed UI."""
    deadline=time.monotonic()+wait_seconds
    original=None
    while True:
        if port_available(cfg.port):
            return 0
        identity=identify(cfg)
        if not identity or not identity.get("ui"):
            return 2
        if original is not None and original!=identity["local_key"]:
            return 2
        original=identity["local_key"]
        health=request(cfg.port,"/health") or {}
        running=health.get("version")
        if running==__version__:
            return 0
        old,new=version_order(running),version_order(__version__)
        if not old or not new or old>=new or health.get("readiness")!="ready":
            return 2
        token=(request(cfg.port,"/session") or {}).get("token")
        stats=request(cfg.port,"/runtime",token=token) if token else None
        if not stats or stats.get("managed") is not True or stats.get("storage_fault") is not False:
            return 2
        if (stats.get("executing")==0 and stats.get("queued")==0 and stats.get("closing") is False
                and stats.get("update_busy",False) is False):
            # Before rc.9 only the client can check idle state. Recheck after a short grace period.
            guarded="update_busy" in stats
            if not guarded:
                time.sleep(.35)
                fresh=request(cfg.port,"/runtime",token=token) or {}
                if any(fresh.get(k)!=stats[k] for k in ("executing","queued","closing","managed","storage_fault")):
                    if time.monotonic()>=deadline:return 3
                    continue
            return stop(cfg,expected_key=original,idle_only=guarded)
        if time.monotonic()>=deadline:
            return 3
        time.sleep(1)
