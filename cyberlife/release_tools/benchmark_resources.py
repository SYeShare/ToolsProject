"""Short isolated allocation baseline, not a 24-hour endurance test."""
import asyncio
import gc
import json
import os
import random
import tracemalloc
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

import httpx

from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.image_assets import encode_png
from cyberlife.providers import ModelEvent

P="/api/v1"


class FixtureModel:
    async def stream(self,request):
        yield ModelEvent("delta","synthetic response")
        yield ModelEvent("finish")


def working_set():
    if os.name!="nt":
        return None
    import ctypes
    from ctypes import wintypes
    class Counters(ctypes.Structure):
        _fields_=[("cb",wintypes.DWORD),("faults",wintypes.DWORD)]+[(name,ctypes.c_size_t) for name in ("peak_working","working","peak_paged","paged","peak_nonpaged","nonpaged","pagefile","peak_pagefile")]
    k=ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype=wintypes.HANDLE
    f=ctypes.WinDLL("psapi").GetProcessMemoryInfo
    f.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
    f.restype=wintypes.BOOL
    c=Counters()
    c.cb=ctypes.sizeof(c)
    return c.working if f(k.GetCurrentProcess(),ctypes.byref(c),c.cb) else None


async def benchmark(root):
    app=create_app(Settings(root,daily_token_limit=10000000),FixtureModel())
    async with app.router.lifespan_context(app):
        svc=app.state.chat
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
            c.headers["X-Session-Token"]=(await c.get(P+"/session")).json()["token"]
            async def post(path,body,status=200):
                r=await c.post(P+path,json=body)
                assert r.status_code==status,r.text
                return r.json()
            role=await post("/characters",{"name":"synthetic role"},201)
            rid=role["id"]
            conv=await post("/conversations",{"title":"synthetic","kind":"private","member_ids":[rid]},201)
            cid=conv["id"]
            profiles=(await c.get(P+"/media/profiles")).json()["items"]
            profile=next(x for x in profiles if x["id"]=="mock-tts")
            r=await c.patch(P+"/media/profiles/mock-tts",json={"expected_revision":profile["revision"],"label":profile["label"],"enabled":True})
            assert r.status_code==200,r.text
            setting=(await c.get(P+"/media/settings")).json()
            r=await c.patch(P+"/media/settings",json={"expected_revision":setting["revision"],"daily_stt_limit":setting["daily_stt_limit"],"daily_tts_limit":20})
            assert r.status_code==200,r.text
            v=(await c.get(P+"/characters/"+rid+"/voice")).json()
            r=await c.patch(P+"/characters/"+rid+"/voice",json={"provider":"mock","profile_id":"mock-tts","voice_id":"mock-soft","rate":0,"expected_revision":v["revision"]})
            assert r.status_code==200,r.text
            png=encode_png(512,512,random.Random(62).randbytes(512*512*4))
            path="/conversations/"+cid+"/messages"
            async def batch(index,count):
                for i in range(count):
                    r=await post(path,{"client_message_id":str(uuid4()),"content":"fixture "+str(index)+"-"+str(i)},202)
                    async with asyncio.timeout(5):
                        while svc.tasks:
                            await asyncio.sleep(.002)
                    assert svc.run(r["run_id"])["status"]=="completed"
                for _ in range(2):
                    r=await c.post(P+"/media/images",content=png,headers={"Content-Type":"image/png"})
                    assert r.status_code==200,r.text
                speech="/characters/"+rid+"/speech"
                p=await post(speech+"/preview",{"client_key":str(uuid4())})
                j=await post(speech,{"approval_token":p["approval_token"]})
                assert j["state"]=="completed",j
                for endpoint in (path,"/media/images","/media/audio"):
                    r=await c.get(P+endpoint)
                    assert r.status_code==200,r.text
                    assert isinstance(r.json()["items"],list)
                assert not svc.tasks and not svc.executing and not app.state.tts_active and not app.state.stt_active and not app.state.avatar_active
            def sample(i,elapsed):
                gc.collect()
                live,peak=tracemalloc.get_traced_memory()
                ws=working_set()
                print(json.dumps({"batch":i,"python_live_bytes":live,"python_peak_bytes":peak,"working_set_bytes":ws,"elapsed_ms":round(elapsed*1000,1)}),flush=True)
            tracemalloc.start()
            try:
                start=perf_counter()
                await batch(0,3)
                sample(0,perf_counter()-start)
                for i in range(1,5):
                    tracemalloc.reset_peak()
                    start=perf_counter()
                    await batch(i,10)
                    sample(i,perf_counter()-start)
                assert svc.db.one("SELECT COUNT(*) n FROM messages WHERE conversation_id=?",(cid,))["n"]==86
                assert svc.db.one("SELECT COUNT(*) n FROM image_resources")["n"]==10
                assert svc.db.one("SELECT COUNT(*) n FROM tts_audio")["n"]==5
                assert not svc.db.all("PRAGMA foreign_key_check")
                print("PASS 43 mock chat runs, 10 PNG imports, 5 audio generations, 15 list reads; all guards cleared",flush=True)
            finally:
                tracemalloc.stop()


if __name__=="__main__":
    with TemporaryDirectory(prefix="cyberlife-resource-bench-") as tmp:
        asyncio.run(benchmark(Path(tmp)))
