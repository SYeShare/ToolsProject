"""Explicit, bounded generation: local mock or declared HTTPS inline PNG protocol."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
from time import time
from urllib.parse import urlsplit,urlunsplit
import httpx
from .storage import OWNER, now, uid, encode
from .service import Problem, require
from .stt import STT
from .media import Media
from .images import Images
from .image_assets import encode_png, avatar_png, MAX_UPLOAD
from .assets import AssetError
from .gateway import normalize_url, verify_public, GatewayError
from . import comfy_generation as comfy

MAX_PREVIEWS=8
MAX_PREVIEW_BYTES=8*1024*1024
MAX_RESPONSE=7*1024*1024
SIZES=(256,512)
MODEL="mock-pattern-v1"
KEY_ENV="CYBERLIFE_IMAGE_GENERATION_KEY"
LIVE="openai_compatible"

def mock_image(prompt,side):
    seed=hashlib.sha256(prompt.encode("utf-8")).digest()
    palette=[bytes((48+seed[i]%176,48+seed[i+1]%176,48+seed[i+2]%176,255)) for i in range(0,24,3)]
    tile=side//8
    rows=[]
    for y in range(side):
        rows.append(b"".join(palette[(x+y//tile+(1 if y%tile<tile//4 else 0))%8]*tile for x in range(8)))
    return encode_png(side,side,b"".join(rows))

class ImageGeneration:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def settings(self):
        row=self.db.one("SELECT * FROM image_generation_settings WHERE id=1")
        day=now()[:10]
        count=self.db.one("SELECT COUNT(*) n FROM image_generation_jobs WHERE owner_id=? AND provider='mock' AND day_utc=?",(OWNER,day))["n"]
        previews=self.db.one("SELECT COUNT(*) n,COALESCE(SUM(length(preview_png)),0) bytes FROM image_generation_jobs WHERE owner_id=? AND preview_png IS NOT NULL",(OWNER,))
        return {"enabled":bool(row["enabled"]),"daily_limit":row["daily_limit"],"revision":row["revision"],"used":count,"day_utc":day,
                "provider":"mock","model":MODEL,"sizes":list(SIZES),"real_available":True,"preview_count":previews["n"],"preview_bytes":previews["bytes"],"preview_limit":MAX_PREVIEWS,"preview_limit_bytes":MAX_PREVIEW_BYTES}

    def save_settings(self,enabled,limit,revision):
        Media(self.svc).check()
        if enabled and not limit:raise Problem("INVALID_ARGUMENT","启用图片生成需要正数日额度",400)
        with self.db.tx():
            if not self.db.execute("UPDATE image_generation_settings SET enabled=?,daily_limit=?,revision=revision+1 WHERE id=1 AND revision=?",(int(enabled),limit,revision)).rowcount:
                raise Problem("REVISION_CONFLICT","图片生成配置已变化，请刷新",409)
        return self.settings()

    def key(self):
        key=os.environ.get(KEY_ENV,"")
        if not key or len(key)>8192 or not all(33<=ord(c)<=126 for c in key):
            raise Problem("PROVIDER_AUTH","真实生成专用环境密钥不可用",403)
        return key

    def live_settings(self):
        p=self.db.one("SELECT * FROM image_generation_live WHERE id=1")
        day=now()[:10]
        d=self.db.one("SELECT COUNT(*) n,COALESCE(SUM(estimated_micros),0) cost FROM image_generation_jobs WHERE owner_id=? AND provider=? AND day_utc=?",(OWNER,LIVE,day))
        m=self.db.one("SELECT COALESCE(SUM(estimated_micros),0) cost FROM image_generation_jobs WHERE owner_id=? AND provider=? AND day_utc LIKE ?",(OWNER,LIVE,day[:7]+"%"))
        try:self.key();ready=True
        except Problem:ready=False
        return {**p,"enabled":bool(p["enabled"]),"key_ready":ready,"key_env":KEY_ENV,"day_utc":day,"used":d["n"],"daily_reserved_micros":d["cost"],"monthly_reserved_micros":m["cost"],"currency":"USD","size":1024,"quality":"low","cost_kind":"declared_reservation","global_budget_blocked":self.global_budget_blocked()}

    def global_budget_blocked(self):
        return bool(self.db.one("SELECT currency FROM money_budgets WHERE daily_nanos IS NOT NULL OR monthly_nanos IS NOT NULL LIMIT 1"))

    def save_live(self,b):
        Media(self.svc).check()
        url=b.base_url.strip();model=b.model.strip()
        if url:
            try:url=normalize_url(url)
            except ValueError:raise Problem("ENDPOINT_BLOCKED","图片生成只允许公网HTTPS API根地址",400) from None
            if not url.endswith("/v1"):raise Problem("INVALID_ARGUMENT","请输入以 /v1 结尾的 API 根地址",400)
        if b.enabled:
            if not b.confirm:raise Problem("MEDIA_APPROVAL_REQUIRED","请确认供应商协议及预留额",403)
            if not url or not model or not b.daily_limit or not 0<b.unit_micros<=min(b.daily_micros,b.monthly_micros):
                raise Problem("INVALID_ARGUMENT","启用需要地址、模型、正数单张及日/月预留额度",400)
            self.key()
        with self.db.tx():
            if not self.db.execute("UPDATE image_generation_live SET enabled=?,base_url=?,model=?,daily_limit=?,unit_micros=?,daily_micros=?,monthly_micros=?,revision=revision+1 WHERE id=1 AND revision=?",(int(b.enabled),url,model,b.daily_limit,b.unit_micros,b.daily_micros,b.monthly_micros,b.expected_revision)).rowcount:
                raise Problem("REVISION_CONFLICT","真实生成配置已变化，请刷新",409)
        return self.live_settings()

    def comfy_settings(self):
        p=self.db.one("SELECT * FROM image_generation_comfy WHERE id=1")
        day=now()[:10]
        used=self.db.one("SELECT COUNT(*) n FROM image_generation_jobs WHERE owner_id=? AND provider='comfyui' AND day_utc=?",(OWNER,day))["n"]
        return {**p,"enabled":bool(p["enabled"]),"used":used,"day_utc":day,"workflow":comfy.WORKFLOW,"size":comfy.SIZE,"timeout_seconds":comfy.TOTAL_SECONDS}

    def save_comfy(self,b):
        Media(self.svc).check()
        base=b.base_url.strip();checkpoint=b.checkpoint.strip()
        try:
            comfy.validate_config(base,checkpoint if checkpoint else "placeholder.safetensors")
        except ValueError:raise Problem("INVALID_ARGUMENT","仅允许http://127.0.0.1:端口和单个safetensors文件名",400) from None
        if b.enabled:
            if not b.confirm:raise Problem("MEDIA_APPROVAL_REQUIRED","请确认信任本地ComfyUI及checkpoint",403)
            if not checkpoint or not b.daily_limit:raise Problem("INVALID_ARGUMENT","启用需要checkpoint和正数日额度",400)
        with self.db.tx():
            if not self.db.execute("UPDATE image_generation_comfy SET enabled=?,base_url=?,checkpoint=?,daily_limit=?,revision=revision+1 WHERE id=1 AND revision=?",(int(b.enabled),base,checkpoint,b.daily_limit,b.expected_revision)).rowcount:
                raise Problem("REVISION_CONFLICT","ComfyUI配置已变化，请刷新",409)
        return self.comfy_settings()

    async def probe_comfy(self):
        Media(self.svc).check()
        p=self.comfy_settings()
        if not p["enabled"]:raise Problem("MEDIA_DISABLED","请先启用ComfyUI生成",403)
        try:return await comfy.probe(self.svc.gateway.transport,p["base_url"],p["checkpoint"])
        except (ValueError,GatewayError,httpx.HTTPError,TimeoutError):
            raise Problem("COMFY_CONNECTION_FAILED","无法连接或服务接口不兼容，请检查本机ComfyUI",502) from None

    def stop_comfy(self,jid):
        # Local stop only; older ComfyUI servers may treat /interrupt as global.
        with self.db.tx():
            row=self.row(jid)
            if row["provider"]!=comfy.PROVIDER:raise Problem("INVALID_ARGUMENT","只支持停止等待本地ComfyUI任务",400)
            if row["state"]=="running":
                self.db.execute("UPDATE image_generation_jobs SET state='unknown',error_code='LOCAL_CANCELLED',ended_at=? WHERE id=? AND state='running'",(now(),jid))
        return self.view(self.row(jid))

    def guard(self,prompt,side,provider,check_quota=True):
        Media(self.svc).check()
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>2000 or (provider=="mock" and side not in SIZES) or (provider==LIVE and side!=1024) or (provider==comfy.PROVIDER and side!=comfy.SIZE) or provider not in ("mock",LIVE,comfy.PROVIDER):
            raise Problem("INVALID_ARGUMENT","提示词1至2000字符；Mock 256/512，HTTPS 1024，ComfyUI 512",400)
        if check_quota:self.svc.check_disk(side*side*4+8192)
        if check_quota and (getattr(self.svc,"comfy_generation_active",None) or self.db.one("SELECT id FROM image_generation_jobs WHERE state='running' LIMIT 1")):
            raise Problem("MEDIA_BUSY","已有图片生成任务执行中",409)
        p=self.settings()
        if check_quota and (p["preview_count"]>=MAX_PREVIEWS or p["preview_bytes"]+side*side*4+8192>MAX_PREVIEW_BYTES):
            raise Problem("STORAGE_LIMIT","预览空间不足，请先保存或丢弃生成预览",409)
        if provider=="mock":
            if not p["enabled"]:raise Problem("MEDIA_DISABLED","请先启用本地Mock图片生成",403)
            if check_quota and p["used"]>=p["daily_limit"]:raise Problem("MEDIA_LIMIT","今日图片生成额度已用完",429)
            return {"provider":"mock","model":MODEL,"revision":p["revision"],"unit_micros":0,"endpoint":""}
        if provider==comfy.PROVIDER:
            p=self.comfy_settings()
            if not p["enabled"]:raise Problem("MEDIA_DISABLED","ComfyUI生成未启用",403)
            if check_quota and p["used"]>=p["daily_limit"]:raise Problem("MEDIA_LIMIT","ComfyUI今日生成额度已用完",429)
            try:comfy.validate_config(p["base_url"],p["checkpoint"])
            except ValueError:raise Problem("ENDPOINT_BLOCKED","ComfyUI配置无效",400) from None
            return {"provider":provider,"model":p["checkpoint"],"revision":p["revision"],"unit_micros":0,"endpoint":p["base_url"]+"/prompt","base_url":p["base_url"],"workflow":comfy.WORKFLOW}
        p=self.live_settings()
        if not p["enabled"]:raise Problem("MEDIA_DISABLED","真实图片生成未启用",403)
        if self.global_budget_blocked():raise Problem("MONEY_BUDGET_EXCEEDED","全局金额硬预算开启，禁止独立未知实际费用的生成",429)
        secret=self.key()
        if check_quota and (p["used"]>=p["daily_limit"] or p["daily_reserved_micros"]+p["unit_micros"]>p["daily_micros"] or p["monthly_reserved_micros"]+p["unit_micros"]>p["monthly_micros"]):
            raise Problem("MEDIA_LIMIT","真实生成次数或预留金额不足",429)
        try:endpoint=normalize_url(p["base_url"])+"/images/generations"
        except ValueError:raise Problem("ENDPOINT_BLOCKED","真实生成地址无效",400) from None
        return {"provider":LIVE,"model":p["model"],"revision":p["revision"],"unit_micros":p["unit_micros"],"endpoint":endpoint,
                "key_guard":hmac.new(self.svc.approval_key,secret.encode(),hashlib.sha256).hexdigest()}

    @staticmethod
    def digest(prompt,side,key,guard):
        return hashlib.sha256(encode([prompt,side,key,guard]).encode()).hexdigest()

    def preview(self,prompt,side,key,provider="mock"):
        g=self.guard(prompt,side,provider)
        if provider==comfy.PROVIDER:g["seed"]=int(hashlib.sha256(key.encode()).hexdigest()[:8],16)
        digest=self.digest(prompt,side,key,g)
        return {"approval_token":STT(self.svc).sign({"type":"image_generate","key":key,"provider":provider,"digest":digest,"guard_digest":hashlib.sha256(encode(g).encode()).hexdigest(),"input_digest":hashlib.sha256(encode([prompt,side,provider]).encode()).hexdigest(),"expires":int(time())+120}),
                "prompt":prompt,"size":side,"count":1,"provider":provider,"model":g["model"],"endpoint":g["endpoint"],"external_cost":provider==LIVE,"estimated_micros":g["unit_micros"],"currency":"USD","cost_known":False,"workflow":g.get("workflow"),"seed":g.get("seed"),"expires_in":120}

    def row(self,jid):
        return require(self.db.one("SELECT * FROM image_generation_jobs WHERE id=? AND owner_id=?",(jid,OWNER)))

    @staticmethod
    def view(row):
        return {"id":row["id"],"provider":row["provider"],"model":row["model"],"state":row["state"],"size":row["size"],"prompt_chars":row["prompt_chars"],
                "created_at":row["created_at"],"ended_at":row["ended_at"],"error_code":row["error_code"],"preview_available":row["preview_png"] is not None,
                "asset_id":row["asset_id"],"saved_at":row["saved_at"],"discarded_at":row["discarded_at"],"sha256":row["sha256"],"external_cost":row["provider"]==LIVE,
                "estimated_micros":row["estimated_micros"],"currency":"USD","endpoint":row["endpoint"],"phase":row["phase"],"remote_prompt_id":row["remote_prompt_id"]}

    def recent(self):
        rows=self.db.all("SELECT id,owner_id,state,size,prompt_chars,created_at,ended_at,error_code,CASE WHEN preview_png IS NULL THEN NULL ELSE 1 END AS preview_png,asset_id,saved_at,discarded_at,sha256,provider,model,estimated_micros,endpoint,phase,remote_prompt_id FROM image_generation_jobs WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(OWNER,))
        return {"items":[self.view(row) for row in rows]}

    async def fetch_live(self,prompt,side,g,preflight):
        transport=self.svc.gateway.transport
        endpoint=g["endpoint"];headers={"Accept":"application/json","Accept-Encoding":"identity"};extensions={}
        async with asyncio.timeout(120):
            if transport is None:
                ip=await verify_public(endpoint)
                p=urlsplit(endpoint);headers["Host"]=p.hostname;extensions["sni_hostname"]=p.hostname
                endpoint=urlunsplit(("https","["+ip+"]" if ":" in ip else ip,p.path,"",""))
            preflight()
            headers["Authorization"]="Bearer "+self.key()
            body={"model":g["model"],"prompt":prompt,"n":1,"size":str(side)+"x"+str(side),"quality":"low","output_format":"png"}
            async with httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,timeout=httpx.Timeout(100,connect=10)) as client:
                async with client.stream("POST",endpoint,headers=headers,json=body,extensions=extensions) as response:
                    if response.status_code!=200:raise GatewayError("PROVIDER_ERROR")
                    if response.headers.get("content-encoding","identity").lower()!="identity":raise GatewayError("PROVIDER_ERROR")
                    raw=bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw)+len(chunk)>MAX_RESPONSE:raise GatewayError("ASSET_TOO_LARGE")
                        raw.extend(chunk)
            try:
                obj=json.loads(raw);items=obj["data"]
                if not isinstance(items,list) or len(items)!=1 or not isinstance(items[0],dict) or items[0].get("url") or not isinstance(items[0].get("b64_json"),str):
                    raise ValueError()
                data=base64.b64decode(items[0]["b64_json"],validate=True)
                if len(data)>MAX_UPLOAD:raise ValueError()
                return data
            except (ValueError,KeyError,TypeError):raise GatewayError("ASSET_INVALID") from None

    async def generate(self,prompt,side,token,provider="mock"):
        try:b=STT(self.svc).decode(token)
        except Problem:raise Problem("MEDIA_APPROVAL_REQUIRED","图片生成确认已失效，请重新预览",403) from None
        if b.get("type")!="image_generate" or b.get("provider")!=provider or b.get("input_digest")!=hashlib.sha256(encode([prompt,side,provider]).encode()).hexdigest():
            raise Problem("MEDIA_APPROVAL_REQUIRED","提示词或参数已变化，请重新确认",403)
        with self.db.tx():
            old=self.db.one("SELECT id,request_hash FROM image_generation_jobs WHERE owner_id=? AND client_key=?",(OWNER,b["key"]))
            if old:
                if old["request_hash"]!=b["digest"]:raise Problem("IDEMPOTENCY_CONFLICT","请求编号已绑定其他图片生成任务",409)
                return self.view(self.row(old["id"]))
            g=self.guard(prompt,side,provider)
            if provider==comfy.PROVIDER:g["seed"]=int(hashlib.sha256(b["key"].encode()).hexdigest()[:8],16)
            if self.digest(prompt,side,b["key"],g)!=b["digest"]:raise Problem("MEDIA_APPROVAL_REQUIRED","图片生成配置已变化，请重新确认",403)
            jid=uid();stamp=now()
            self.db.execute("INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,provider,model,estimated_micros,endpoint) VALUES(?,?,?,?,?,?,'running',?,?,?,?,?,?)",(jid,OWNER,b["key"],b["digest"],side,len(prompt),stamp[:10],stamp,provider,g["model"],g["unit_micros"],g["endpoint"]))
        if provider==comfy.PROVIDER:self.svc.comfy_generation_active=jid
        def preflight():
            if self.row(jid)["state"]!="running":raise Problem("MEDIA_APPROVAL_REQUIRED","已停止等待",403)
            current=self.guard(prompt,side,provider,False)
            if provider==comfy.PROVIDER:current["seed"]=g["seed"]
            if current!=g:raise Problem("MEDIA_APPROVAL_REQUIRED","生成授权已撤销",403)
        def progress(phase,pid=None):
            with self.db.tx():
                self.db.execute("UPDATE image_generation_jobs SET phase=?,remote_prompt_id=? WHERE id=? AND state='running'",(phase,pid,jid))
        def finish_error(state,code):
            with self.db.tx():
                self.db.execute("UPDATE image_generation_jobs SET state=?,error_code=?,ended_at=? WHERE id=? AND state='running'",(state,code,now(),jid))
        try:
            if provider==comfy.PROVIDER:
                progress("submitting")
                data=await comfy.generate(self.svc.gateway.transport,prompt,g,jid,preflight,progress)
            else:
                data=mock_image(prompt,side) if provider=="mock" else await self.fetch_live(prompt,side,g,preflight)
            try:asset=avatar_png(data)
            except AssetError:raise GatewayError("ASSET_INVALID") from None
            if (asset["width"],asset["height"])!=(side,side):raise GatewayError("ASSET_INVALID")
            with self.db.tx():
                preflight()
                self.db.execute("UPDATE image_generation_jobs SET state='completed',preview_png=?,sha256=?,ended_at=? WHERE id=? AND state='running'",(asset["data"],asset["sha256"],now(),jid))
        except asyncio.CancelledError:
            finish_error("unknown","INTERRUPTED")
            raise
        except TimeoutError:
            finish_error("unknown" if provider!="mock" else "failed","COMFY_TIMEOUT" if provider==comfy.PROVIDER else "PROVIDER_TIMEOUT")
        except Exception as e:
            finish_error("unknown" if provider!= "mock" else "failed",getattr(e,"code","MEDIA_GENERATION_ERROR"))
        finally:
            if provider==comfy.PROVIDER:self.svc.comfy_generation_active=None
        return self.view(self.row(jid))

    def content(self,jid):
        row=self.row(jid)
        data=row["preview_png"]
        if row["state"]!="completed" or data is None:raise Problem("NOT_FOUND","生成预览已保存、丢弃或不可用",404)
        if hashlib.sha256(data).hexdigest()!=row["sha256"]:raise Problem("ASSET_INVALID","生成预览损坏",409)
        return data

    def save_image(self,jid):
        Media(self.svc).check()
        with self.db.tx():
            row=self.row(jid)
            if row["asset_id"]:return self.view(row)
            if row["saved_at"] or row["discarded_at"]:raise Problem("ASSET_INVALID","预览已处理，不能恢复或重新保存",409)
            data=self.content(jid)
            asset=avatar_png(data)
            aid=Images(self.svc).add(asset,"library")
            self.db.execute("UPDATE image_generation_jobs SET asset_id=?,saved_at=?,preview_png=NULL WHERE id=?",(aid,now(),jid))
        return self.view(self.row(jid))

    def discard(self,jid):
        Media(self.svc).check()
        with self.db.tx():
            row=self.row(jid)
            if row["discarded_at"]:return self.view(row)
            if row["state"]!="completed" or row["preview_png"] is None:
                raise Problem("ASSET_INVALID","只可丢弃尚未保存的完成预览",409)
            self.db.execute("UPDATE image_generation_jobs SET preview_png=NULL,discarded_at=? WHERE id=?",(now(),jid))
        return self.view(self.row(jid))
