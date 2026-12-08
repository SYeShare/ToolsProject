"""Regression for the indexed, bounded chat history page projection."""
import hashlib

from cyberlife.config import Settings
from cyberlife.service import ChatService, Problem
from cyberlife.storage import Store, OWNER
from release_tools.benchmark_history import seed, legacy_page, ident, STAMP
from test_images import fixture
import pytest


def test_history_page_batched_projection_and_cursor(tmp_path):
    db=Store(tmp_path/"data")
    try:
        cid=seed(db,roles=2,conversations=2,messages=240)
        svc=ChatService(db,Settings(tmp_path))
        row=db.one("SELECT * FROM messages WHERE conversation_id=? AND seq=240",(cid,))
        user=db.one("SELECT * FROM messages WHERE conversation_id=? AND seq=239",(cid,))
        turn=db.one("SELECT * FROM turns WHERE message_id=?",(row["id"],))
        png=fixture()
        digest=hashlib.sha256(png).hexdigest()
        a,b=ident(900001),ident(900002)
        with db.tx():
            for aid in (a,b):
                db.execute("INSERT INTO image_resources VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (aid,OWNER,"library",None,4,2,2,png,png,len(png)*2,digest,digest,STAMP))
            db.execute("INSERT INTO message_assets VALUES(?,?,?)",(user["id"],1,a))
            db.execute("INSERT INTO message_assets VALUES(?,?,?)",(user["id"],0,b))
            db.execute("INSERT INTO message_avatars VALUES(?,?)",(row["id"],a))
            db.execute("UPDATE messages SET run_id=? WHERE id=?",(row["run_id"],user["id"]))
            attempt=ident(900003)
            db.execute("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?,?)",(attempt,turn["id"],2,100,25,None,None,"reported",125,STAMP))
            db.execute("INSERT INTO billing_entries VALUES(?,?,?,?,?,?,?)",(attempt,"{}","CNY",8000,1234,12,"live"))
            prior=db.one("SELECT id FROM turns WHERE message_id=(SELECT id FROM messages WHERE conversation_id=? AND seq=238)",(cid,))
            db.execute("DELETE FROM usage WHERE turn_id=?",(prior["id"],))
            unknown=db.one("SELECT id FROM turns WHERE message_id=(SELECT id FROM messages WHERE conversation_id=? AND seq=236)",(cid,))
            db.execute("UPDATE usage SET status='unknown' WHERE turn_id=?",(unknown["id"],))
            # Valid historic reply without a linked run/turn.
            orphan=db.one("SELECT id FROM messages WHERE conversation_id=? AND seq=234",(cid,))
            db.execute("UPDATE turns SET message_id=NULL WHERE message_id=?",(orphan["id"],))
            db.execute("UPDATE messages SET run_id=NULL WHERE id=?",(orphan["id"],))
        for limit in (1,50,100):
            for before in (2**63-1,241,200,2,1):
                expected=legacy_page(svc,cid,before,limit)
                statements=[]
                db.conn.set_trace_callback(statements.append)
                try:
                    actual=svc.history_page(cid,before,limit)
                finally:
                    db.conn.set_trace_callback(None)
                assert actual==expected
                assert len(statements)<=6
        newest=svc.history_page(cid,2**63-1,10)["items"]
        assert [x["asset_id"] for x in newest[-2]["attachments"]]==[b,a]
        assert newest[-1]["avatar_asset_id"]==a
        metrics=newest[-1]["model_source"]
        assert metrics["input_tokens"]==100 and metrics["output_tokens"]==25
        assert metrics["estimated_cost"]=="0.000001234" and metrics["currency"]=="CNY" and metrics["cached_tokens"]==12
        assert newest[-3]["model_source"]["usage_status"] is None
        assert newest[-5]["model_source"]["usage_status"]=="unknown"
        assert newest[-5]["model_source"]["input_tokens"] is None
        assert "model_source" not in newest[-7]
        cursor=2**63-1
        seen=[]
        while cursor is not None:
            page=svc.history_page(cid,cursor,37)
            seen.extend(x["seq"] for x in page["items"])
            assert all(x["conversation_id"]==cid for x in page["items"])
            cursor=page["next_cursor"]
        assert sorted(seen)==list(range(1,241))
        assert len(seen)==len(set(seen))
        assert not db.all("PRAGMA foreign_key_check")
        with pytest.raises(Problem) as err:
            svc.history_page(ident(999999),2**63-1,50)
        assert err.value.status==404
    finally:
        db.close()
