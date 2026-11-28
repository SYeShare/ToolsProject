import sqlite3
from contextlib import closing
from pathlib import Path
import pytest
from cyberlife.storage import Store
from cyberlife.maintenance import backup_database, restore_database, daily_backup, maintenance
from cyberlife.config import Settings
from cyberlife.main import instance_lock

def test_backup_restore_and_daily(tmp_path):
    root=tmp_path
    db=Store(root/"data")
    db.execute("UPDATE memory_policy_defaults SET mode='confirm'")
    first=daily_backup(db,root)
    assert first==daily_backup(db,root)
    db.close()
    backup=backup_database(root)
    db=Store(root/"data")
    db.execute("UPDATE memory_policy_defaults SET mode='auto'")
    db.close()
    prior=restore_database(root,backup)
    assert prior and prior.is_file()
    db=Store(root/"data")
    assert db.one("SELECT mode FROM memory_policy_defaults")["mode"]=="confirm"
    assert db.one("SELECT paused FROM scheduler_state")["paused"]==1
    assert not db.all("PRAGMA foreign_key_check")
    db.close()
    with closing(sqlite3.connect(prior)) as c:
        assert c.execute("SELECT mode FROM memory_policy_defaults").fetchone()[0]=="auto"

def test_restore_rejects_wrong_database(tmp_path):
    db=Store(tmp_path/"data");db.close()
    path=tmp_path/"data"/"cyberlife.sqlite3"
    old=path.read_bytes()
    bad=tmp_path/"bad.sqlite3"
    with closing(sqlite3.connect(bad)) as c:
        c.execute("CREATE TABLE invalid(x)")
    with pytest.raises(RuntimeError):
        restore_database(tmp_path,bad)
    assert path.read_bytes()==old
    with pytest.raises(RuntimeError):
        restore_database(tmp_path,path)
    assert maintenance(Settings(tmp_path,port=49713),restore=bad,confirmed=False)==1

def test_running_lock_blocks_maintenance(tmp_path):
    db=Store(tmp_path/"data");db.close()
    with instance_lock(tmp_path):
        assert maintenance(Settings(tmp_path,port=49713),backup=True)==1
