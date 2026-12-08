"""B-05 isolated storage fault, reserve, retention and rotation regression."""
import asyncio
import sqlite3
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.storage import Store, DISK_RESERVE_BYTES, WAL_RETAIN_BYTES
from cyberlife import storage, storage_log
from cyberlife.maintenance import backup_inventory
from cyberlife.image_assets import encode_png
from test_runtime_pressure import create, open_session, until
from test_local import FastMock

P="/api/v1"
Usage=namedtuple("Usage","total used free")


def test_sqlite_full_keeps_original_error_and_atomicity(tmp_path):
    db=Store(tmp_path/"data")
    try:
        db.execute("CREATE TABLE fixture(x BLOB)")
        db.execute("INSERT INTO fixture VALUES('old')")
        pages=db.conn.execute("PRAGMA page_count").fetchone()[0]
        db.execute("PRAGMA max_page_count="+str(pages))
        with pytest.raises(sqlite3.Error) as e:
            with db.tx():
                db.execute("UPDATE fixture SET x='changed'")
                db.execute("INSERT INTO fixture VALUES(zeroblob(2097152))")
        assert e.value.sqlite_errorcode==sqlite3.SQLITE_FULL
        assert not db.conn.in_transaction
        assert db.all("SELECT x FROM fixture")==[{"x":"old"}]
        assert db.all("PRAGMA integrity_check")==[{"integrity_check":"ok"}]
        assert not db.all("PRAGMA foreign_key_check")
        db.execute("PRAGMA max_page_count=2147483646")
        with db.tx():
            db.execute("INSERT INTO fixture VALUES('next')")
        assert db.all("SELECT x FROM fixture")==[{"x":"old"},{"x":"next"}]
    finally:
        db.close()


def test_disk_low_busy_and_recovery(tmp_path,monkeypatch):
    async def scenario():
        app=create_app(Settings(tmp_path),FastMock())
        async with app.router.lifespan_context(app):
            svc=app.state.chat
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                role=await create(c,"/characters",{"name":"storage fixture"},201)
                conv=await create(c,"/conversations",{"title":"fixture","kind":"private","member_ids":[role["id"]]},201)
                path=P+"/conversations/"+conv["id"]+"/messages"
                first={"client_message_id":str(uuid4()),"content":"old"}
                r=await c.post(path,json=first)
                assert r.status_code==202,r.text
                await until(lambda:not svc.tasks)
                old=(await c.get(path)).json()
                second={"client_message_id":str(uuid4()),"content":"new"}
                png=encode_png(4,4,b"\xff\0\0\xff"*16)
                with monkeypatch.context() as m:
                    m.setattr(storage.shutil,"disk_usage",lambda _:Usage(10**9,10**9-DISK_RESERVE_BYTES+1,DISK_RESERVE_BYTES-1))
                    state=(await c.get(P+"/runtime")).json()
                    assert state["disk"]["low"] and not state["storage_fault"]
                    denied=await c.post(path,json=second)
                    assert denied.status_code==507 and denied.json()["error"]["code"]=="DISK_LOW"
                    replay=await c.post(path,json=first)
                    assert replay.status_code==202 and replay.json()["run_id"]==r.json()["run_id"]
                    img=await c.post(P+"/media/images",content=png,headers={"Content-Type":"image/png"})
                    assert img.status_code==507
                    assert (await c.get(path)).json()==old
                    assert (await c.get(P+"/media/images")).json()["items"]==[]
                # Real second SQLite writer, bounded waiting; no partial mutation.
                lock=sqlite3.connect(tmp_path/"data"/"cyberlife.sqlite3",isolation_level=None)
                svc.db.execute("PRAGMA busy_timeout=20")
                try:
                    lock.execute("BEGIN IMMEDIATE")
                    denied=await c.post(path,json=second)
                    assert denied.status_code==503 and denied.json()["error"]["code"]=="STORAGE_BUSY"
                    assert (await c.get(path)).json()==old
                finally:
                    lock.execute("ROLLBACK")
                    lock.close()
                    svc.db.execute("PRAGMA busy_timeout=5000")
                assert not (await c.get(P+"/runtime")).json()["disk"]["low"]
                assert not (await c.get(P+"/runtime")).json()["storage_fault"]
                accepted=await c.post(path,json=second)
                assert accepted.status_code==202,accepted.text
                await until(lambda:not svc.tasks)
                assert len((await c.get(path)).json()["items"])==4
                assert not svc.db.all("PRAGMA foreign_key_check")
                assert (await c.get(P+"/storage/backups")).status_code==200
    asyncio.run(scenario())


def test_wal_checkpoint_after_reader_releases(tmp_path):
    db=Store(tmp_path/"data")
    try:
        assert db.conn.execute("PRAGMA journal_size_limit").fetchone()[0]==WAL_RETAIN_BYTES
        assert db.conn.execute("PRAGMA wal_autocheckpoint").fetchone()[0]==1000
        db.execute("CREATE TABLE fixture(x BLOB)")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        reader=sqlite3.connect(db.root/"cyberlife.sqlite3",isolation_level=None)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM fixture").fetchone()
            for _ in range(18):
                db.execute("INSERT INTO fixture VALUES(zeroblob(1048576))")
            wal=db.root/"cyberlife.sqlite3-wal"
            pinned=wal.stat().st_size
            assert pinned>WAL_RETAIN_BYTES
        finally:
            reader.execute("ROLLBACK")
            reader.close()
        db.execute("PRAGMA wal_checkpoint(PASSIVE)")
        db.execute("INSERT INTO fixture VALUES('after checkpoint')")
        after=wal.stat().st_size
        assert after<=WAL_RETAIN_BYTES
        print("WAL pinned bytes:",pinned,"after checkpoint/reset:",after)
        assert db.all("PRAGMA integrity_check")==[{"integrity_check":"ok"}]
    finally:
        db.close()


def test_actual_full_api_latches_fault_and_preserves_history(tmp_path):
    async def scenario():
        app=create_app(Settings(tmp_path),FastMock())
        async with app.router.lifespan_context(app):
            svc=app.state.chat
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                role=await create(c,"/characters",{"name":"fixture"},201)
                conv=await create(c,"/conversations",{"title":"fixture","kind":"private","member_ids":[role["id"]]},201)
                path=P+"/conversations/"+conv["id"]+"/messages"
                first=await c.post(path,json={"client_message_id":str(uuid4()),"content":"old"})
                assert first.status_code==202
                await until(lambda:not svc.tasks)
                old=(await c.get(path)).json()
                svc.db.execute("CREATE TABLE fixture(x BLOB)")
                svc.db.execute("CREATE TRIGGER fixture_full BEFORE INSERT ON messages BEGIN INSERT INTO fixture VALUES(zeroblob(2097152)); END")
                pages=svc.db.conn.execute("PRAGMA page_count").fetchone()[0]
                svc.db.execute("PRAGMA max_page_count="+str(pages))
                try:
                    second={"client_message_id":str(uuid4()),"content":"new"}
                    denied=await c.post(path,json=second)
                    assert denied.status_code==507 and denied.json()["error"]["code"]=="DISK_FULL"
                    assert not denied.json()["error"]["retryable"]
                    assert (await c.get(P+"/runtime")).json()["storage_fault"]
                    assert (await c.get(path)).json()==old
                    assert not svc.db.conn.in_transaction
                finally:
                    svc.db.execute("PRAGMA max_page_count=2147483646")
                    svc.db.execute("DROP TRIGGER fixture_full")
                    svc.db.execute("DROP TABLE fixture")
                assert (await c.post(path,json=second)).json()["error"]["code"]=="STORAGE_ERROR"
                assert (await c.get(path)).json()==old
                assert svc.db.all("PRAGMA integrity_check")==[{"integrity_check":"ok"}]
                assert not svc.db.all("PRAGMA foreign_key_check")
        # A fresh isolated instance recovers persisted state, not the in-memory latch.
        app=create_app(Settings(tmp_path),FastMock())
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                assert not (await c.get(P+"/runtime")).json()["storage_fault"]
                assert (await c.get(path)).json()==old
                assert (await c.post(path,json=second)).status_code==202
                await until(lambda:not app.state.chat.tasks)
                assert len((await c.get(path)).json()["items"])==4
    asyncio.run(scenario())


def test_due_task_skips_low_space_without_replay(tmp_path,monkeypatch):
    from test_scheduler import Clock,client,add,tick,data
    from test_group import roles,create,history
    clock=Clock()
    with client(tmp_path,clock) as c:
        cid=create(c,[roles(c,1)[0]],"private")["id"]
        add(c,cid)
        clock.move(1)
        with monkeypatch.context() as m:
            m.setattr(storage.shutil,"disk_usage",lambda _:Usage(10**9,10**9-1,1))
            tick(c)
            assert data(c)["history"][0]["reason"]=="disk_low"
            assert not history(c,cid)
        tick(c)
        assert not history(c,cid)
        clock.move(1440)
        tick(c)
        assert len(history(c,cid))==1


def test_backup_report_and_log_rotation(tmp_path,monkeypatch):
    folder=tmp_path/"backups"
    folder.mkdir()
    names=["daily-2026-11-20.sqlite3","daily-v46-2026-12-07.zip",
           "schema-v45-"+str(uuid4())+".sqlite3",
           "before-restore-20261207-120000-"+str(uuid4())+".sqlite3",
           "unknown.sqlite3"]
    names += ["manual-2026120"+str(i)+"-120000-"+str(uuid4())+".sqlite3" for i in range(1,5)]
    for name in names:
        (folder/name).write_bytes(b"fixture")
    before={p.name:p.read_bytes() for p in folder.iterdir()}
    result=backup_inventory(tmp_path,datetime(2026,12,7,tzinfo=timezone.utc))
    assert result=={"count":9,"bytes":63,"protected_count":2,"unknown_count":1,"candidate_count":2,
                    "candidate_bytes":14,"daily_days":7,"manual_keep":3,"automatic_delete":False}
    assert {p.name:p.read_bytes() for p in folder.iterdir()}==before
    monkeypatch.setattr(storage_log,"MAX_BYTES",512)
    for _ in range(100):
        storage_log.record(tmp_path,"DISK_LOW")
    storage_log.record(tmp_path,"secret fixture content")
    logs=list((tmp_path/"logs").glob("storage.log*"))
    assert len(logs)==4 and all(p.stat().st_size<=512 for p in logs)
    assert all("secret fixture" not in p.read_text() for p in logs)
    before={p.name:p.read_bytes() for p in logs}
    monkeypatch.setattr(storage_log.shutil,"disk_usage",lambda _:Usage(100,99,1))
    storage_log.record(tmp_path,"DISK_FULL")
    assert {p.name:p.read_bytes() for p in logs}==before
