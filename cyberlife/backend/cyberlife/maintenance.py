"""Offline maintenance; all user-facing operations acquire the service's instance lock."""
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from .storage import Store, uid, now

SCHEMA=15

def sidecars(path):
    return any(Path(str(path)+suffix).exists() for suffix in ("-wal","-shm","-journal"))

def check(db):
    if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
        raise RuntimeError("Database integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Database foreign key check failed")
    if db.execute("PRAGMA user_version").fetchone()[0]!=SCHEMA:
        raise RuntimeError("Backup schema does not match this release")
    if db.execute("SELECT id FROM owners WHERE id='local'").fetchone() is None:
        raise RuntimeError("Not a CyberLife database")

def copy_db(source, target):
    # SQLite online backup, not a raw file copy; publish only after integrity checks.
    if target.exists():
        raise FileExistsError(target)
    temp=target.with_name(target.name+"."+uid()+".tmp")
    try:
        with closing(sqlite3.connect(temp)) as dst:
            source.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            check(dst)
        os.rename(temp,target)
    finally:
        temp.unlink(missing_ok=True)
    return target

def daily_backup(db,root):
    folder=root/"backups"
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/("daily-"+datetime.now(timezone.utc).strftime("%Y-%m-%d")+".sqlite3")
    if target.exists():
        with closing(sqlite3.connect(target.as_uri()+"?mode=ro&immutable=1",uri=True)) as prior:
            if prior.execute("PRAGMA user_version").fetchone()[0]!=SCHEMA:
                target=folder/("daily-v"+str(SCHEMA)+"-"+datetime.now(timezone.utc).strftime("%Y-%m-%d")+".sqlite3")
    if not target.exists():
        copy_db(db.conn,target)
    return target

def backup_database(root,prefix="manual"):
    path=root/"data"/"cyberlife.sqlite3"
    if not path.is_file():
        raise RuntimeError("No existing CyberLife database")
    folder=root/"backups"
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(prefix+"-"+datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")+"-"+uid()+".sqlite3")
    # The caller holds the instance lock. A cleanly stopped WAL database can be
    # opened immutable without creating WAL/SHM sidecars. Never ignore an existing WAL.
    options="?mode=ro" if sidecars(path) else "?mode=ro&immutable=1"
    with closing(sqlite3.connect(path.as_uri()+options,uri=True)) as src:
        return copy_db(src,target)

def restore_database(root,source):
    # Caller holds the same instance lock as the server. Refuse uncheckpointed files.
    source=source.resolve(strict=True)
    path=root/"data"/"cyberlife.sqlite3"
    if source==path.resolve() or not source.is_file() or sidecars(source) or sidecars(path):
        raise RuntimeError("Stop CyberLife cleanly; use a standalone backup file")
    path.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix="restore-",dir=path.parent) as name:
        stage=Path(name)
        staged=stage/"cyberlife.sqlite3"
        with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as src:
            check(src)
            copy_db(src,staged)
        db=Store(stage)
        try:
            db.recover()
            # A restored database must not replay old external authorizations.
            with db.tx():
                db.execute("UPDATE scheduler_state SET paused=1 WHERE id=1")
                db.execute("UPDATE info_network SET mode='direct',proxy='',revision=revision+1 WHERE id=1")
                db.execute("UPDATE info_policies SET mode='off',guard=NULL,expires_at=NULL,revision=revision+1")
                db.execute("UPDATE model_profiles SET enabled=0,revision=revision+1 WHERE base_url LIKE 'http://%' OR base_url LIKE 'https://10.%' OR base_url LIKE 'https://172.%' OR base_url LIKE 'https://192.168.%'")
                db.execute("UPDATE lan_settings SET urls_json='[]',revision=revision+1")
                db.execute("UPDATE scheduled_jobs SET enabled=0,next_due_at=NULL,approval_json=NULL,revision=revision+1")
                db.execute("UPDATE channels SET enabled=0,revision=revision+1,updated_at=?",(now(),))
                db.execute("UPDATE conversation_memory_policies SET mode='confirm',grant_json=NULL,revision=revision+1,updated_at=? WHERE mode='auto'",(now(),))
                db.execute("UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE status='approved'",(now(),))
        finally:
            db.close()
        with closing(sqlite3.connect(staged)) as dst:
            dst.execute("PRAGMA journal_mode=DELETE")
            check(dst)
        prior=backup_database(root,"before-restore") if path.exists() else None
        if sidecars(path):
            raise RuntimeError("Database sidecars remain; restore refused")
        os.replace(staged,path)
        return prior

def maintenance(cfg,backup=False,restore=None,confirmed=False):
    from .main import instance_lock
    from .lifecycle import port_available
    if not port_available(cfg.port):
        print("Stop CyberLife first; no process will be killed.")
        return 1
    try:
        with instance_lock(cfg.data_dir):
            if backup:
                print("Database backup:",backup_database(cfg.data_dir))
            elif restore:
                if not confirmed:
                    raise RuntimeError("Restore requires --confirm-restore")
                prior=restore_database(cfg.data_dir,Path(restore))
                print("Restored. Previous database backup:",prior or "none")
                print("Global pause enabled; scheduled jobs/channels disabled; auto memory grants revoked.")
        return 0
    except (OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print("Maintenance failed:",type(exc).__name__,str(exc))
        return 1
