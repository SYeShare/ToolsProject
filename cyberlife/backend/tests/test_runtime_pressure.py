"""Deterministic isolated queue pressure, replay and cancellation tests."""
import asyncio
from uuid import uuid4

import httpx
import pytest

from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.providers import ModelEvent

P="/api/v1"


class GatedMock:
    def __init__(self):
        self.gate=asyncio.Event()
        self.active=0
        self.peak=0
        self.calls=[]
        self.closed=0
        self.streams=[]
        self.cleanup_started=asyncio.Event()
        self.cleanup_gate=None

    def stream(self,request):
        # Hold a strong reference so GC cannot hide missed stream cleanup.
        stream=self._stream(request)
        self.streams.append(stream)
        return stream

    async def _stream(self,request):
        marker=next(m["content"] for m in request.history if m["sender_kind"]=="user")
        self.calls.append(marker)
        self.active+=1
        self.peak=max(self.peak,self.active)
        try:
            yield ModelEvent("delta","reply:"+marker)
            try:
                await self.gate.wait()
            except asyncio.CancelledError:
                # Deliberately simulate one late chunk despite cancellation.
                yield ModelEvent("delta","LATE")
            yield ModelEvent("finish")
        finally:
            if self.cleanup_gate is not None:
                self.cleanup_started.set()
                await self.cleanup_gate.wait()
            self.active-=1
            self.closed+=1


async def until(check):
    async with asyncio.timeout(15):
        while not check():
            await asyncio.sleep(.005)


async def create(c,path,body,status):
    r=await c.post(P+path,json=body)
    assert r.status_code==status,r.text
    return r.json()


async def open_session(c):
    c.headers["X-Session-Token"]=(await c.get(P+"/session")).json()["token"]


def payload(marker):
    return {"client_message_id":str(uuid4()),"content":marker}


def path(cid):
    return P+"/conversations/"+cid+"/messages"


@pytest.mark.parametrize("parallel,capacity",[(1,4),(2,8),(8,128)])
def test_queue_pressure_and_idempotency(tmp_path,parallel,capacity):
    async def scenario():
        provider=GatedMock()
        app=create_app(Settings(tmp_path,max_parallel_runs=parallel,queue_capacity=capacity,
                               daily_token_limit=100000000,monthly_token_limit=100000000),provider)
        async with app.router.lifespan_context(app):
            svc=app.state.chat
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                role=await create(c,"/characters",{"name":"Pressure fixture"},201)
                total=parallel+capacity
                ids=[]
                for i in range(total+1):
                    conv=await create(c,"/conversations",{"kind":"private","title":"fixture","member_ids":[role["id"]]},201)
                    ids.append(conv["id"])
                bodies=[payload("marker-"+str(i)) for i in range(total+1)]
                try:
                    results=await asyncio.gather(*(c.post(path(cid),json=b) for cid,b in zip(ids[:total],bodies)))
                    assert all(r.status_code==202 for r in results)
                    runs=[r.json()["run_id"] for r in results]
                    await until(lambda:provider.active==parallel)
                    state=(await c.get(P+"/runtime")).json()
                    assert state["executing"]==parallel and state["queued"]==capacity
                    assert provider.peak==parallel
                    rejected=await c.post(path(ids[-1]),json=bodies[-1])
                    assert rejected.status_code==429 and rejected.json()["error"]["code"]=="QUEUE_FULL"
                    assert (await c.get(path(ids[-1]))).json()["items"]==[]
                    repeats=await asyncio.gather(*(c.post(path(ids[0]),json=bodies[0]) for _ in range(12)))
                    assert all(r.status_code==202 and r.json()["run_id"]==runs[0] for r in repeats)
                    conflict=await c.post(path(ids[0]),json={**bodies[0],"content":"different"})
                    assert conflict.status_code==409 and conflict.json()["error"]["code"]=="IDEMPOTENCY_CONFLICT"
                    busy=await c.post(path(ids[0]),json=payload("another"))
                    assert busy.status_code==409 and busy.json()["error"]["code"]=="RUN_BUSY"
                    queued=runs[-1]
                    assert (await c.post(P+"/runs/"+queued+"/cancel",json={})).json()["status"]=="cancelled"
                    await until(lambda:queued not in svc.tasks)
                    new=await c.post(path(ids[-1]),json=bodies[-1])
                    assert new.status_code==202
                    new_id=new.json()["run_id"]
                    provider.gate.set()
                    await until(lambda:not svc.tasks)
                    assert not svc.executing and provider.active==0
                    assert provider.peak==parallel and len(provider.calls)==total
                    assert provider.closed==total
                    assert "marker-"+str(total-1) not in provider.calls
                    for i,cid in enumerate(ids):
                        items=(await c.get(path(cid))).json()["items"]
                        expected=[bodies[i]["content"]]
                        if i!=total-1:
                            expected.append("reply:"+bodies[i]["content"])
                        assert [m["content"] for m in items]==expected
                        assert all(m["conversation_id"]==cid for m in items)
                    assert (await c.get(P+"/runs/"+new_id)).json()["status"]=="completed"
                    before=len(provider.calls)
                    evpath=P+"/runs/"+runs[0]+"/events"
                    full=(await c.get(evpath)).text
                    replay=(await c.get(evpath,headers={"Last-Event-ID":"2"})).text
                    assert full.count("event: message.committed")==1
                    assert replay==full[full.index("id: 3\n"):]
                    assert len(provider.calls)==before
                    assert svc.db.one("SELECT COUNT(*) AS n FROM usage WHERE status='reserved'")["n"]==0
                    assert svc.db.one("SELECT COUNT(*) AS n FROM runs WHERE status IN ('queued','running','cancel_requested')")["n"]==0
                    assert not svc.db.all("PRAGMA foreign_key_check")
                    print(f"parallel={parallel}, queue={capacity}, peak={provider.peak}, model_calls={len(provider.calls)}, closed={provider.closed}")
                finally:
                    provider.gate.set()
    asyncio.run(scenario())


def test_late_cancel_closes_stream_before_reusing_slot(tmp_path):
    async def scenario():
        provider=GatedMock()
        provider.cleanup_gate=asyncio.Event()
        app=create_app(Settings(tmp_path,max_parallel_runs=1,queue_capacity=1),provider)
        async with app.router.lifespan_context(app):
            svc=app.state.chat
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                role=await create(c,"/characters",{"name":"cancel fixture"},201)
                conv=await create(c,"/conversations",{"kind":"private","title":"cancel fixture","member_ids":[role["id"]]},201)
                cid=conv["id"]
                try:
                    r=await c.post(path(cid),json=payload("cancel-first"))
                    assert r.status_code==202
                    rid=r.json()["run_id"]
                    await until(lambda:provider.active==1)
                    assert (await c.post(P+"/runs/"+rid+"/cancel",json={})).json()["status"]=="cancelled"
                    await until(provider.cleanup_started.is_set)
                    # Repeated stop must not interrupt asynchronous cleanup.
                    for _ in range(3):
                        assert (await c.post(P+"/runs/"+rid+"/cancel",json={})).json()["status"]=="cancelled"
                    assert rid in svc.tasks and provider.active==1 and provider.closed==0
                    provider.cleanup_gate.set()
                    await until(lambda:not svc.tasks)
                    assert provider.active==0 and provider.closed==1
                    assert [m["content"] for m in (await c.get(path(cid))).json()["items"]]==["cancel-first"]
                    assert "LATE" not in (await c.get(P+"/runs/"+rid+"/events")).text
                    provider.gate.set()
                    new=await c.post(path(cid),json=payload("next"))
                    assert new.status_code==202
                    await until(lambda:not svc.tasks)
                    assert provider.peak==1 and provider.closed==2
                    assert (await c.get(P+"/runs/"+new.json()["run_id"])).json()["status"]=="completed"
                    assert not svc.db.all("PRAGMA foreign_key_check")
                finally:
                    provider.gate.set()
                    provider.cleanup_gate.set()
                    for stream in provider.streams:
                        # Cleanup after failed assertions, not part of the check.
                        try:
                            await stream.aclose()
                        except RuntimeError:
                            pass
    asyncio.run(scenario())


def test_group_max_turns_and_live_sse_disconnect(tmp_path):
    async def scenario():
        provider=GatedMock()
        app=create_app(Settings(tmp_path,max_parallel_runs=2,queue_capacity=2,
                               daily_token_limit=1000000),provider)
        async with app.router.lifespan_context(app):
            svc=app.state.chat
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                roles=[(await create(c,"/characters",{"name":"fixture "+str(i)},201))["id"] for i in range(3)]
                conv=await create(c,"/conversations",{"kind":"group","title":"group fixture","member_ids":roles},201)
                cid=conv["id"]
                try:
                    result=await c.post(path(cid),json={**payload("group-marker"),"max_turns":10})
                    assert result.status_code==202,result.text
                    rid=result.json()["run_id"]
                    await until(lambda:provider.active==1)
                    # ASGI client disconnect after receiving the first live delta.
                    disconnected=asyncio.Event()
                    received=[]
                    first=True
                    event_path=P+"/runs/"+rid+"/events"
                    scope={"type":"http","asgi":{"version":"3.0","spec_version":"2.3"},
                           "http_version":"1.1","method":"GET","scheme":"http",
                           "path":event_path,"raw_path":event_path.encode(),"query_string":b"",
                           "root_path":"","headers":[(b"host",b"127.0.0.1:8765"),
                           (b"x-session-token",c.headers["X-Session-Token"].encode())],
                           "client":("127.0.0.1",12345),"server":("127.0.0.1",8765)}
                    async def receive():
                        nonlocal first
                        if first:
                            first=False
                            return {"type":"http.request","body":b"","more_body":False}
                        await disconnected.wait()
                        return {"type":"http.disconnect"}
                    async def send(message):
                        if message["type"]=="http.response.body":
                            received.append(message.get("body",b""))
                            if b"event: message.delta" in b"".join(received):
                                disconnected.set()
                    async with asyncio.timeout(5):
                        await app(scope,receive,send)
                    assert disconnected.is_set()
                    assert (await c.get(P+"/runs/"+rid)).json()["status"]=="running"
                    assert provider.active==1 and len(provider.calls)==1
                    provider.gate.set()
                    await until(lambda:not svc.tasks)
                    snapshot=(await c.get(P+"/runs/"+rid)).json()
                    assert snapshot["status"]=="completed" and snapshot["completed_turns"]==10
                    items=(await c.get(path(cid))).json()["items"]
                    assert [m["turn_index"] for m in items]==[None,*range(1,11)]
                    assert [m["character_id"] for m in items[1:]]==[roles[i%3] for i in range(10)]
                    import re
                    last=int(re.findall(rb"id: (\d+)\n",b"".join(received))[-1])
                    replay=(await c.get(event_path,headers={"Last-Event-ID":str(last)})).text
                    assert replay.count("event: message.committed")==10
                    assert replay.count("event: run.completed")==1
                    assert len(provider.calls)==10 and provider.closed==10 and provider.active==0
                    assert not svc.db.all("PRAGMA foreign_key_check")
                finally:
                    provider.gate.set()
    asyncio.run(scenario())
