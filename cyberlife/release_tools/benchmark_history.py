"""Repeatable isolated history benchmark; never opens CYBERLIFE_HOME or real accounts."""
import argparse
import asyncio
import json
import math
import os
import platform
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import UUID

from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.service import ChatService
from cyberlife.storage import Store, OWNER, MOCK, encode

STAMP = "2026-01-01T00:00:00+00:00"


def ident(n):
    return str(UUID(int=n))


def seed(db, roles=50, conversations=100, messages=1000):
    assert messages >= 2 and messages % 2 == 0
    snap = encode({"character":{"name":"Synthetic role"},"model":{"provider":"mock",
                   "label":"Mock","model_name":"mock"},"elapsed_ms":5})
    with db.tx():
        for i in range(roles):
            db.execute("INSERT INTO characters VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (ident(1+i),OWNER,"Synthetic role","", "", "", "",MOCK,1,None,1,STAMP,STAMP))
        for i in range(conversations):
            cid, role = ident(1001+i), ident(1+i%roles)
            db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?)",
                       (cid,OWNER,"private","Synthetic conversation",STAMP,None,1))
            db.execute("INSERT INTO members(conversation_id,character_id,joined_at) VALUES(?,?,?)",
                       (cid,role,STAMP))
            for j in range(messages//2):
                base=1000000+(i*messages//2+j)*10
                user, answer, rid, turn, usage = (ident(base+k) for k in range(5))
                seq=2*j+1
                db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (user,cid,seq,"user",None,"User","Synthetic user content","committed",None,None,STAMP))
                db.execute("INSERT INTO runs(id,conversation_id,trigger_message_id,status,created_at) VALUES(?,?,?,?,?)",
                           (rid,cid,user,"completed",STAMP))
                db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (answer,cid,seq+1,"character",role,"Synthetic role","Synthetic answer","committed",None,rid,STAMP))
                db.execute("INSERT INTO turns VALUES(?,?,?,?,?,?,?,?,?)",
                           (turn,rid,1,role,1,snap,"completed",answer,None))
                db.execute("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (usage,turn,1,32,16,None,None,"reported",48,STAMP))
    return ident(1001)


def legacy_page(svc,cid,before_seq,limit):
    svc.conversation(cid)
    rows=svc.db.all("SELECT m.*,t.turn_index FROM messages m LEFT JOIN turns t ON t.message_id=m.id WHERE m.conversation_id=? AND m.seq<? ORDER BY m.seq DESC LIMIT ?",(cid,before_seq,limit+1))
    return {"items":[svc.message_view(m) for m in reversed(rows[:limit])],
            "next_cursor":rows[limit-1]["seq"] if len(rows)>limit else None}


def p95(values):
    return sorted(values)[math.ceil(.95*len(values))-1]


async def benchmark(root,roles,conversations,messages,samples):
    db=Store(root/"data")
    try:
        cid=seed(db,roles,conversations,messages)
        settings=Settings(root)
        svc=ChatService(db,settings)
        app=create_app(settings)
        endpoint=next(r.endpoint for r in app.routes if getattr(r,"path","")=="/api/v1/conversations/{cid}/messages" and "GET" in r.methods)
        async def old(before,limit):
            return legacy_page(svc,cid,before,limit)
        async def current(before,limit):
            return await endpoint(UUID(cid),svc,before_seq=before,limit=limit)
        print(json.dumps({"platform":platform.platform(),"processor":platform.processor(),
                          "logical_cpus":os.cpu_count(),"roles":roles,"conversations":conversations,
                          "messages":conversations*messages,"turns":conversations*messages//2,
                          "samples":samples,"sqlite":__import__("sqlite3").sqlite_version},ensure_ascii=True))
        for limit in (50,100):
            before_values=[2**63-1,max(2,messages//2),2,1]
            for before in before_values:
                assert await old(before,limit)==await current(before,limit)
            for name,fn in (("legacy",old),("current",current)):
                statements=[]
                db.conn.set_trace_callback(statements.append)
                try:
                    await fn(2**63-1,limit)
                finally:
                    db.conn.set_trace_callback(None)
                times=[]
                for i in range(samples):
                    before=before_values[i%2]
                    start=perf_counter()
                    await fn(before,limit)
                    times.append((perf_counter()-start)*1000)
                print(json.dumps({"path":name,"limit":limit,"selects":sum(x.lstrip().upper().startswith("SELECT") for x in statements),
                                  "median_ms":round(statistics.median(times),3),"p95_ms":round(p95(times),3)}),flush=True)
        assert not db.all("PRAGMA foreign_key_check")
        print("PASS exact page equality (latest, middle, first and empty) and foreign keys",flush=True)
    finally:
        db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--roles",type=int,default=50)
    parser.add_argument("--conversations",type=int,default=100)
    parser.add_argument("--messages",type=int,default=1000,help="even message count per conversation")
    parser.add_argument("--samples",type=int,default=20)
    args=parser.parse_args()
    if not (1<=args.roles<=100 and 1<=args.conversations<=100 and 2<=args.messages<=2000 and args.messages%2==0 and 2<=args.samples<=100):
        parser.error("fixture must be bounded; messages must be even")
    with TemporaryDirectory(prefix="cyberlife-history-bench-") as tmp:
        asyncio.run(benchmark(Path(tmp),args.roles,args.conversations,args.messages,args.samples))
