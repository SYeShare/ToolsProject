"""Isolated media admission and cancellation regression; no real devices or network."""
import asyncio
import threading
from uuid import uuid4

import httpx
import pytest

from cyberlife import image_assets, voice_engine
from cyberlife.config import Settings
from cyberlife.main import create_app
from cyberlife.media_providers import fixture_wav
from cyberlife.stt import STT, check_audio
from cyberlife.image_generation import ImageGeneration
from test_runtime_pressure import until, create, open_session

P="/api/v1"


@pytest.mark.parametrize("kind",["image","voices"])
def test_repeated_cancel_keeps_thread_guard(tmp_path,monkeypatch,kind):
    async def scenario():
        started=threading.Event()
        release=threading.Event()
        finished=threading.Event()
        calls=[]
        real=image_assets.avatar_png
        def blocked(*args,**kwargs):
            calls.append(1)
            started.set()
            try:
                if not release.wait(10):
                    raise RuntimeError("fixture timeout")
                return real(*args,**kwargs) if kind=="image" else "[]"
            finally:
                finished.set()
        if kind=="image":
            monkeypatch.setattr(image_assets,"avatar_png",blocked)
        else:
            monkeypatch.setattr(voice_engine,"_run",blocked)
        app=create_app(Settings(tmp_path))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                async def request():
                    if kind=="image":
                        png=image_assets.encode_png(4,4,b"\xff\0\0\xff"*16)
                        return await c.post(P+"/media/images",content=png,headers={"Content-Type":"image/png"})
                    return await c.get(P+"/media/tts-voices")
                task=asyncio.create_task(request())
                try:
                    await until(started.is_set)
                    for _ in range(3):
                        task.cancel()
                        await asyncio.sleep(.01)
                    assert not finished.is_set()
                    assert not task.done(),"request released before background thread exited"
                    r=await request()
                    assert r.status_code==429 and r.json()["error"]["code"]=="MEDIA_LIMIT"
                    assert len(calls)==1
                    release.set()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    assert finished.is_set()
                    assert (await c.get(P+"/media/images")).json()["items"]==[]
                    assert (await request()).status_code==200
                    assert len(calls)==2
                finally:
                    release.set()
                    await asyncio.gather(task,return_exceptions=True)
    asyncio.run(scenario())


def test_voice_list_blocked_during_stt(tmp_path,monkeypatch):
    async def scenario():
        entered=asyncio.Event()
        release=asyncio.Event()
        original=STT.transcribe
        async def blocked(self,*args):
            entered.set()
            await release.wait()
            return await original(self,*args)
        monkeypatch.setattr(STT,"transcribe",blocked)
        async def voices():
            return []
        monkeypatch.setattr(voice_engine,"voices",voices)
        app=create_app(Settings(tmp_path))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                role=await create(c,"/characters",{"name":"fixture"},201)
                conv=await create(c,"/conversations",{"kind":"private","title":"fixture","member_ids":[role["id"]]},201)
                cid=conv["id"]
                profiles=(await c.get(P+"/media/profiles")).json()["items"]
                for pid in ("mock-stt","mock-tts"):
                    profile=next(p for p in profiles if p["id"]==pid)
                    r=await c.patch(P+"/media/profiles/"+pid,json={"expected_revision":profile["revision"],"label":profile["label"],"enabled":True})
                    assert r.status_code==200,r.text
                v=(await c.get(P+"/characters/"+role["id"]+"/voice")).json()
                r=await c.patch(P+"/characters/"+role["id"]+"/voice",json={"provider":"mock","profile_id":"mock-tts","voice_id":"mock-soft","rate":0,"expected_revision":v["revision"]})
                assert r.status_code==200,r.text
                speech=P+"/characters/"+role["id"]+"/speech"
                tts=await c.post(speech+"/preview",json={"client_key":str(uuid4())})
                assert tts.status_code==200,tts.text
                wav=fixture_wav()
                meta=check_audio(wav)
                prev=await c.post(P+"/conversations/"+cid+"/stt-preview",json={"provider":"mock","profile_id":"mock-stt","client_key":str(uuid4()),**{k:meta[k] for k in ("sha256","bytes","duration_ms")}})
                assert prev.status_code==200,prev.text
                path=P+"/conversations/"+cid+"/stt-transcribe"
                headers={"Content-Type":"audio/wav","X-Media-Approval":prev.json()["approval_token"]}
                task=asyncio.create_task(c.post(path,content=wav,headers=headers))
                try:
                    await until(entered.is_set)
                    for r in (await c.get(P+"/media/tts-voices"),await c.post(speech,json={"approval_token":tts.json()["approval_token"]}),await c.post(path,content=wav,headers=headers)):
                        assert r.status_code==429 and r.json()["error"]["code"]=="MEDIA_LIMIT"
                    release.set()
                    assert (await task).status_code==200
                    assert (await c.get(P+"/media/tts-voices")).status_code==200
                    assert (await c.post(speech,json={"approval_token":tts.json()["approval_token"]})).json()["state"]=="completed"
                    assert not app.state.stt_active and not app.state.tts_active
                    assert not app.state.chat.db.all("PRAGMA foreign_key_check")
                finally:
                    release.set()
                    await asyncio.gather(task,return_exceptions=True)
    asyncio.run(scenario())


def test_image_generation_admission_cancel_and_replay(tmp_path,monkeypatch):
    async def scenario():
        entered=asyncio.Event()
        release=asyncio.Event()
        calls=[]
        async def fetch(self,prompt,side,g,preflight):
            calls.append(prompt)
            entered.set()
            await release.wait()
            preflight()
            return image_assets.encode_png(side,side,b"\x21\x43\x65\xff"*(side*side))
        monkeypatch.setattr(ImageGeneration,"fetch_live",fetch)
        monkeypatch.setenv("CYBERLIFE_IMAGE_GENERATION_KEY","fixture-only")
        app=create_app(Settings(tmp_path))
        root=P+"/media/image-generation"
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8765") as c:
                await open_session(c)
                state=(await c.get(root+"/live-settings")).json()
                r=await c.patch(root+"/live-settings",json={"enabled":True,"base_url":"https://images.example.com/v1","model":"fixture-image-model","daily_limit":2,"unit_micros":30000,"daily_micros":60000,"monthly_micros":90000,"expected_revision":state["revision"],"confirm":True})
                assert r.status_code==200,r.text
                async def body(prompt):
                    p=await c.post(root+"/preview",json={"provider":"openai_compatible","size":1024,"prompt":prompt,"client_key":str(uuid4())})
                    assert p.status_code==200,p.text
                    return {"provider":"openai_compatible","size":1024,"prompt":prompt,"approval_token":p.json()["approval_token"]}
                first,second=await body("fixture one"),await body("fixture two")
                task=asyncio.create_task(c.post(root+"/jobs",json=first))
                try:
                    await until(entered.is_set)
                    denied=await c.post(root+"/jobs",json=second)
                    assert denied.status_code==409 and denied.json()["error"]["code"]=="MEDIA_BUSY"
                    replay=await c.post(root+"/jobs",json=first)
                    assert replay.json()["state"]=="running" and len(calls)==1
                    jid=replay.json()["id"]
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    replay=await c.post(root+"/jobs",json=first)
                    assert replay.json()["id"]==jid and replay.json()["state"]=="unknown"
                    assert not replay.json()["preview_available"]
                    release.set()
                    r=await c.post(root+"/jobs",json=second)
                    assert r.status_code==200 and r.json()["state"]=="completed",r.text
                    assert len(calls)==2
                    assert (await c.get(root+"/live-settings")).json()["used"]==2
                    assert not app.state.chat.db.all("PRAGMA foreign_key_check")
                finally:
                    release.set()
                    await asyncio.gather(task,return_exceptions=True)
    asyncio.run(scenario())
