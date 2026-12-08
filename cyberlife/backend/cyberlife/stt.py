"""Short, explicitly approved STT jobs. Audio and unsubmitted transcripts never persist."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import struct
from time import time
import httpx
from .assets import inspect_wav, AssetError
from .media import Media
from .service import Problem
from .storage import OWNER, encode, now, uid

ENDPOINT = "https://api.openai.com/v1/audio/transcriptions"
MODEL = "gpt-transcribe"
KEY_ENV = "CYBERLIFE_STT_OPENAI_KEY"
RATE_MICROS_PER_SECOND = 75  # local estimate, USD 0.0045/min; not a provider invoice
MAX_BYTES = 44 + 48000 * 60 * 2
MAX_RESPONSE = 128 * 1024

def check_audio(data):
    # Canonical mono signed PCM16 WAV, no ancillary chunks or metadata.
    meta=inspect_wav(data)
    if len(data)<46 or data[12:16]!=b"fmt " or data[36:40]!=b"data":
        raise AssetError("Unsupported WAV layout")
    size,fmt,channels,rate,byte_rate,align,bits=struct.unpack_from("<IHHIIHH",data,16)
    payload=struct.unpack_from("<I",data,40)[0]
    if (size,fmt,channels,align,bits)!=(16,1,1,2,16) or byte_rate!=rate*2 or payload!=len(data)-44 or payload%2:
        raise AssetError("Unsupported WAV layout")
    if len(data)>MAX_BYTES:
        raise AssetError("WAV too large")
    return meta

def key():
    value=os.environ.get(KEY_ENV,"").strip()
    return value if value and len(value)<=2048 and value.isascii() and all(33<=ord(c)<=126 for c in value) else ""

def fingerprint(secret):
    return hashlib.sha256(secret.encode()).hexdigest()

class STT:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def settings(self,day=None):
        row=self.db.one("SELECT * FROM stt_settings WHERE id=1")
        day=day or now()[:10]
        counts=self.db.one("SELECT COUNT(*) AS calls,COALESCE(SUM(duration_ms),0) AS ms,COALESCE(SUM(estimated_micros),0) AS micros FROM stt_requests WHERE owner_id=? AND provider='openai' AND day_utc=?",(OWNER,day))
        mock=Media(self.svc).settings(day)
        return {"revision":row["revision"],"enabled":bool(row["enabled"]),"daily_calls":row["daily_calls"],"daily_seconds":row["daily_seconds"],"daily_budget_micros":row["daily_budget_micros"],"used":counts,"day_utc":day,"endpoint":ENDPOINT,"model":MODEL,"key_env":KEY_ENV,"has_key":bool(key()),"estimated_micros_per_second":RATE_MICROS_PER_SECOND,"mock_limit":mock["daily_stt_limit"],"mock_used":mock["used"]["stt"]}

    def save(self,body):
        if body.enabled and (not body.daily_calls or not body.daily_seconds or not body.daily_budget_micros):
            raise Problem("MEDIA_LIMIT","启用真实识别前须设置正数次数、时长和本地估算预算",400)
        if body.enabled and not key():
            raise Problem("MEDIA_KEY_MISSING","请先配置独立 STT 环境变量并重启服务",400)
        with self.db.tx():
            if not self.db.execute("UPDATE stt_settings SET enabled=?,daily_calls=?,daily_seconds=?,daily_budget_micros=?,revision=revision+1 WHERE id=1 AND revision=?",(int(body.enabled),body.daily_calls,body.daily_seconds,body.daily_budget_micros,body.expected_revision)).rowcount:
                raise Problem("REVISION_CONFLICT","语音识别配置已变化",409)
        return self.settings()

    def guard(self,cid,provider,pid,ms,day=None,check_quota=True):
        Media(self.svc).check()
        if check_quota:self.svc.check_disk()
        conv=self.svc.conversation(cid)
        if conv["kind"]!="private":
            raise Problem("CAPABILITY_UNSUPPORTED","本阶段仅支持私聊语音输入",400)
        if self.db.one("SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','cancel_requested')",(cid,)):
            raise Problem("MEDIA_DISABLED","请等待当前聊天运行结束",409)
        s=self.settings(day)
        media=Media(self.svc)
        if provider=="mock":
            p=media.profile(pid)
            if p["capability"]!="stt" or not p["enabled"]:
                raise Problem("MEDIA_DISABLED","请先启用 STT 模拟配置",403)
            if check_quota and s["mock_used"]>=s["mock_limit"]:
                raise Problem("MEDIA_LIMIT","模拟 STT 日额度已用完",429)
            return [self.svc.group_guard(cid),p["revision"],media.settings(day)["revision"]],0,""
        secret=key()
        if pid!="openai-stt" or not s["enabled"]:
            raise Problem("MEDIA_DISABLED","真实 STT 尚未启用",403)
        if not secret:
            raise Problem("MEDIA_KEY_MISSING","缺少独立 STT 密钥",400)
        cost=((ms+999)//1000)*RATE_MICROS_PER_SECOND
        u=s["used"]
        if check_quota and (u["calls"]>=s["daily_calls"] or u["ms"]+ms>s["daily_seconds"]*1000 or u["micros"]+cost>s["daily_budget_micros"]):
            raise Problem("MEDIA_LIMIT","真实 STT 日次数、录音时长或本地估算预算不足",429)
        return [self.svc.group_guard(cid),s["revision"],fingerprint(secret)],cost,secret

    def sign(self,body):
        raw=base64.urlsafe_b64encode(encode(body).encode()).decode().rstrip("=")
        return raw+"."+hmac.new(self.svc.approval_key,raw.encode(),hashlib.sha256).hexdigest()

    def decode(self,token):
        try:
            if not token or len(token)>8192:raise ValueError()
            raw,sig=token.split(".")
            if not hmac.compare_digest(sig,hmac.new(self.svc.approval_key,raw.encode(),hashlib.sha256).hexdigest()):
                raise ValueError()
            b=json.loads(base64.urlsafe_b64decode(raw+"="*(-len(raw)%4)))
            if b["expires"]<time():raise ValueError()
            return b
        except (ValueError,KeyError,TypeError):
            raise Problem("MEDIA_APPROVAL_REQUIRED","转写确认已失效，请重新预览",403)

    def preview(self,cid,body):
        guard,cost,_=self.guard(cid,body.provider,body.profile_id,body.duration_ms)
        # Only a digest of the guard is transmitted; no credential fingerprint in the approval token.
        digest=hashlib.sha256(encode(guard).encode()).hexdigest()
        payload={"cid":cid,"provider":body.provider,"pid":body.profile_id,"sha":body.sha256,"bytes":body.bytes,"ms":body.duration_ms,"key":str(body.client_key),"guard":digest,"expires":int(time())+120}
        return {"approval_token":self.sign(payload),"provider":body.provider,"endpoint":ENDPOINT if body.provider=="openai" else None,"model":MODEL if body.provider=="openai" else "mock","estimated_micros":cost,"duration_ms":body.duration_ms,"bytes":body.bytes,"expires_in":120}

    def recent(self):
        return {"items":self.db.all("SELECT id,provider,profile_id,state,duration_ms,estimated_micros,created_at,ended_at,error_code FROM stt_requests WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(OWNER,))}

    async def transcribe(self,cid,token,data):
        b=self.decode(token)
        if b["cid"]!=cid:
            raise Problem("MEDIA_APPROVAL_REQUIRED","确认不属于当前会话",403)
        try:meta=check_audio(data)
        except AssetError:raise Problem("ASSET_INVALID","录音格式、大小或时长无效",400)
        if (meta["sha256"],meta["bytes"],meta["duration_ms"])!=(b["sha"],b["bytes"],b["ms"]):
            raise Problem("MEDIA_APPROVAL_REQUIRED","录音已变化，请重新确认",403)
        sig=hashlib.sha256(encode(b).encode()).hexdigest()
        with self.db.tx():
            old=self.db.one("SELECT id,request_hash,state FROM stt_requests WHERE owner_id=? AND client_key=?",(OWNER,b["key"]))
            if old:
                if old["request_hash"]!=sig:
                    raise Problem("REVISION_CONFLICT","请求编号已使用",409)
                return {"id":old["id"],"state":old["state"],"text":None,"replayed":True,"simulated":b["provider"]=="mock"}
            stamp=now()
            guard,cost,secret=self.guard(cid,b["provider"],b["pid"],meta["duration_ms"],stamp[:10])
            if hashlib.sha256(encode(guard).encode()).hexdigest()!=b["guard"]:
                raise Problem("REVISION_CONFLICT","会话或语音配置已变化，请重新确认",409)
            jid=uid()
            self.db.execute("INSERT INTO stt_requests(id,owner_id,conversation_id,provider,profile_id,client_key,request_hash,state,day_utc,duration_ms,estimated_micros,created_at) VALUES(?,?,?,?,?,?,?,'running',?,?,?,?)",(jid,OWNER,cid,b["provider"],b["pid"],b["key"],sig,stamp[:10],meta["duration_ms"],cost,stamp))
        simulated=b["provider"]=="mock"
        state,error,text="unknown","MEDIA_RESULT_UNKNOWN",None
        try:
            if simulated:
                text="模拟录音转写（非实际语音识别）"
            else:
                text=await self.external(data,secret)
            # Scope/config/credential can change while an external request awaits.
            post_guard,_,_=self.guard(cid,b["provider"],b["pid"],meta["duration_ms"],check_quota=False)
            if hashlib.sha256(encode(post_guard).encode()).hexdigest()!=b["guard"]:
                raise Problem("MEDIA_APPROVAL_REVOKED","语音权限或配置已变化，结果不再交付",409)
            state,error="completed",None
        except asyncio.CancelledError:
            raise
        except Problem as exc:
            state,error=("failed" if simulated else "unknown"),exc.code
        except Exception:
            state,error=("failed" if simulated else "unknown"),"MEDIA_RESULT_UNKNOWN"
        finally:
            with self.db.tx():
                self.db.execute("UPDATE stt_requests SET state=?,error_code=?,ended_at=? WHERE id=? AND state='running'",(state,error,now(),jid))
        if state!="completed":
            raise Problem(error,"语音识别未完成；已发外部请求可能计费，请查看记录，不自动重试",502)
        return {"id":jid,"state":state,"text":text,"simulated":simulated,"replayed":False}

    async def external(self,data,secret):
        # Only fixed official HTTPS endpoint, no proxy inheritance or redirects.
        # Transport injection is solely for isolated protocol tests.
        async with asyncio.timeout(65):
            async with httpx.AsyncClient(transport=self.svc.gateway.transport,trust_env=False,follow_redirects=False,timeout=httpx.Timeout(30,connect=10)) as c:
                async with c.stream("POST",ENDPOINT,headers={"Authorization":"Bearer "+secret,"Accept":"application/json"},data={"model":MODEL},files={"file":("recording.wav",data,"audio/wav")}) as response:
                    if response.status_code!=200:
                        raise Problem("MEDIA_PROVIDER_ERROR","语音服务请求失败",502)
                    raw=bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw)+len(chunk)>MAX_RESPONSE:raise Problem("MEDIA_PROVIDER_ERROR","语音响应超限",502)
                        raw.extend(chunk)
        try:
            value=json.loads(raw)["text"]
            if not isinstance(value,str) or not value.strip() or len(value)>8000:
                raise ValueError()
            return value.strip()
        except (ValueError,TypeError,KeyError):
            raise Problem("MEDIA_PROVIDER_ERROR","语音返回结果无效",502)
