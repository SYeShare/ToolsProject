"""Single profile, loopback-only Edge reader. Never grant a UI session to the extension."""
import asyncio
import hmac
import json
import re
import secrets
import time
from types import SimpleNamespace

from .edge_reader import transfer
from .service import Problem

PATH="/api/v1/edge/bridge"


def extension(request):
    return (request.method=="POST" and request.url.path==PATH
            and request.headers.get("host")=="127.0.0.1:8765"
            and re.fullmatch(r"chrome-extension://[a-p]{32}",request.headers.get("origin","")))


def denied():
    return Problem("EDGE_DENIED","配对无效或已解除",403)


class Bridge:
    def __init__(self,svc):
        self.svc=svc
        self.path=svc.settings.data_dir/"edge-pair.json"
        self.key=None
        self.code=None
        self.last=None
        self.wake=asyncio.Event()
        self.used={}
        self.polling=False
        try:
            saved=json.loads(self.path.read_text("utf8"))
            if re.fullmatch("[a-f0-9]{64}",saved["key"]):
                self.origin=saved["origin"]
                self.key=saved["key"]
        except (OSError,ValueError,KeyError,TypeError):
            pass

    def status(self):
        age=None if self.last is None else int(time.monotonic()-self.last)
        return {"paired":bool(self.key),"online":age is not None and age<14,
                "age":age,"pending":bool(self.code and time.monotonic()<self.expiry)}

    def start(self):
        if self.key:
            raise Problem("EDGE_BUSY","请先解除已有配对",409)
        self.code=f"{secrets.randbelow(100000000):08d}"
        self.expiry=time.monotonic()+120
        self.tries=5
        return {"code":self.code}

    def revoke(self):
        self.path.unlink(missing_ok=True)
        self.key=self.last=self.code=None
        self.used.clear()
        self.wake.set()
        for job in getattr(self.svc,"edge_jobs",{}).values():
            if job.get("paired") and not job["future"].done():
                job["future"].set_result(SimpleNamespace(error="EDGE_OFF"))
        return self.status()

    def pair(self,origin,code):
        if self.key or not self.status()["pending"] or not self.tries:
            raise denied()
        self.tries-=1
        if self.code!=code:
            if not self.tries:
                self.code=None
            raise denied()
        key=secrets.token_hex(32)
        temp=self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"origin":origin,"key":key}),encoding="utf8")
        temp.replace(self.path)
        self.origin,self.key,self.code=origin,key,None
        return {"key":key}

    async def exchange(self,request,validate):
        if not extension(request) or not 0<int(request.headers.get("content-length","0"))<=300000:
            raise denied()
        origin=request.headers["origin"]
        raw=await request.body()
        try:
            data=json.loads(raw)
            if not isinstance(data,dict):
                raise denied()
            if data.get("action")=="pair":
                return self.pair(origin,data.get("code"))
            key=self.key
            if not key or origin!=self.origin:
                raise denied()
            def sign(value):
                return hmac.digest(key.encode(),value,"sha256").hex()
            if not hmac.compare_digest(sign(raw),request.headers.get("x-edge-proof","")):
                raise denied()
            now=time.time()
            nonce=data["nonce"]
            self.used={n:t for n,t in self.used.items() if t>=now}
            if abs(now-int(data["time"]))>30 or not re.fullmatch("[0-9a-f-]{36}",nonce) or nonce in self.used:
                raise denied()
            self.used[nonce]=now+61
            if data["action"]=="poll":
                reply=await self.poll(key)
            elif data["action"]=="result":
                body=validate(**data["body"])
                if body.action!="result" or not getattr(self.svc,"edge_jobs",{}).get(data["id"],{}).get("paired"):
                    raise denied()
                reply=transfer(self.svc,data["id"],body)
            else:
                raise denied()
            message=json.dumps({"nonce":nonce,**reply})
            return {"message":message,"proof":sign(message.encode())}
        except (ValueError,KeyError,TypeError,OverflowError):
            raise denied() from None

    async def poll(self,key):
        if self.polling:
            raise Problem("EDGE_BUSY","已有连接",409)
        self.polling=True
        try:
            for attempt in range(2):
                if self.key!=key:
                    raise denied()
                self.last=time.monotonic()
                self.wake.clear()
                for rid,job in getattr(self.svc,"edge_jobs",{}).items():
                    if job.get("paired") and not job["ticket"] and not job["future"].done():
                        try:
                            return {"id":rid,**transfer(self.svc,rid,SimpleNamespace(action="claim"))}
                        except Problem as exc:
                            if not job["future"].done():
                                job["future"].set_exception(exc)
                if not attempt:
                    try:
                        await asyncio.wait_for(self.wake.wait(),5)
                    except TimeoutError:
                        pass
            return {}
        finally:
            self.polling=False
