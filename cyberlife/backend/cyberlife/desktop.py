"""Native desktop controller helpers; never attach to unknown ports."""
import os
import subprocess
from pathlib import Path
from . import __version__
from .lifecycle import identify,port_available,request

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

def open_window(cfg):
    if state(cfg)["state"]!="ready":
        return 1
    edge=edge_path()
    if not edge:
        print("Microsoft Edge not found; use the existing browser startup.")
        return 1
    # Dedicated profile, no remote debugging, URL comes only from local settings.
    profile=cfg.data_dir/"desktop-browser"
    subprocess.Popen([str(edge),"--app=http://127.0.0.1:"+str(cfg.port)+"/?mode=local","--user-data-dir="+str(profile),"--no-first-run","--no-default-browser-check","--disable-background-networking","--disable-sync","--disable-extensions"],cwd=str(edge.parent),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return 0

def notification_count(svc):
    return svc.db.one("""SELECT COUNT(*) AS count FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE c.owner_id='local' AND c.archived_at IS NULL AND m.sender_kind='character' AND (EXISTS(SELECT 1 FROM scheduled_occurrences o WHERE o.message_id=m.id) OR EXISTS(SELECT 1 FROM proactive_runs p WHERE p.run_id=m.run_id))""")
