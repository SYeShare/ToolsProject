"""Manual role speech, durable bounded SQLite audio, no remote calls."""
import asyncio
import hashlib
import json
from .storage import OWNER, encode, now, uid
from .service import Problem, require
from .media import Media
from .stt import STT
from . import voice_engine as engine
from .audio_resources import AudioResources

MAX_TEXT=500

class TTS:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def settings(self,day=None):
        row=self.db.one("SELECT * FROM tts_settings WHERE id=1")
        day=day or now()[:10]
        usage=self.db.one("SELECT COUNT(*) calls,COALESCE(SUM(characters),0) characters FROM tts_requests WHERE owner_id=? AND provider='windows' AND day_utc=?",(OWNER,day))
        policy=AudioResources(self.svc).settings()
        size=policy["bytes"]
        return {"revision":row["revision"],"enabled":bool(row["enabled"]),"daily_calls":row["daily_calls"],"daily_characters":row["daily_characters"],"used":usage,"storage_bytes":size,"storage_limit":policy["limit_bytes"],"windows_available":engine.windows_available(),"mock_voices":list(engine.MOCK_VOICES),"day_utc":day,"cloud_available":False}

    def save(self,b):
        if b.enabled and (not b.daily_calls or not b.daily_characters or not engine.windows_available()):
            raise Problem("MEDIA_DISABLED","本地 Windows 语音不可用，或未设置正数额度",400)
        with self.db.tx():
            if not self.db.execute("UPDATE tts_settings SET enabled=?,daily_calls=?,daily_characters=?,revision=revision+1 WHERE id=1 AND revision=?",(int(b.enabled),b.daily_calls,b.daily_characters,b.expected_revision)).rowcount:
                raise Problem("REVISION_CONFLICT","TTS 设置已变化",409)
        return self.settings()

    def voice(self,rid):
        self.svc.character(rid)
        row=self.db.one("SELECT * FROM character_voice WHERE character_id=?",(rid,))
        if not row:return {"character_id":rid,"provider":"off","profile_id":None,"voice_id":"","rate":0,"revision":0}
        return dict(row)

    def set_voice(self,rid,b):
        with self.db.tx():
            ch=self.svc.character(rid)
            if ch["archived_at"]:raise Problem("MEDIA_DISABLED","已归档角色不能修改音色",403)
            old=self.voice(rid)
            if old["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","音色配置已变化",409)
            if b.provider=="mock":
                p=Media(self.svc).profile(b.profile_id or "")
                if p["capability"]!="tts" or b.voice_id not in engine.MOCK_VOICES:
                    raise Problem("INVALID_ARGUMENT","请选择 TTS 模拟配置及音色",400)
            elif b.provider=="windows":
                if b.profile_id is not None or not b.voice_id.strip() or not engine.windows_available():
                    raise Problem("INVALID_ARGUMENT","请选择可用 Windows 音色",400)
            elif b.profile_id is not None or b.voice_id or b.rate!=0:
                raise Problem("INVALID_ARGUMENT","关闭声音时不应指定音色",400)
            self.db.execute("INSERT INTO character_voice(character_id,provider,profile_id,voice_id,rate,revision) VALUES(?,?,?,?,?,?) ON CONFLICT(character_id) DO UPDATE SET provider=excluded.provider,profile_id=excluded.profile_id,voice_id=excluded.voice_id,rate=excluded.rate,revision=excluded.revision",(rid,b.provider,b.profile_id,b.voice_id,b.rate,old["revision"]+1))
            return self.voice(rid)

    def source(self,cid,mid):
        conv=self.svc.conversation(cid)
        msg=require(self.db.one("SELECT * FROM messages WHERE id=? AND conversation_id=? AND sender_kind='character' AND status='committed'",(mid,cid)))
        return conv,msg

    def scope(self,cid,mid,rid):
        if mid:
            conv,msg=self.source(cid,mid)
            if rid!=msg["character_id"]:
                raise Problem("INVALID_ARGUMENT","消息与角色不匹配",400)
            member=self.db.one("SELECT * FROM members WHERE conversation_id=? AND character_id=? AND left_at IS NULL",(cid,rid))
            if not member or msg["seq"]<member["history_from_seq"]:
                raise Problem("MEDIA_DISABLED","该历史角色当前不可生成语音",403)
            text=msg["content"].strip()
            revision=conv["revision"]
        else:
            if cid:raise Problem("INVALID_ARGUMENT","试听不能指定会话",400)
            text=engine.SAMPLE_TEXT;revision=None
        if not text or len(text)>MAX_TEXT:
            raise Problem("MEDIA_LIMIT","仅支持 1–500 字符的单条回复，长消息暂不可合成",400)
        return text,revision

    def guard(self,cid,mid,rid,day=None,quota=True):
        Media(self.svc).check()
        if quota:self.svc.check_disk(engine.MAX_CLIP_BYTES)
        ch=self.svc.character(rid)
        if not ch["enabled"] or ch["archived_at"]:
            raise Problem("MEDIA_DISABLED","角色不可用",403)
        text,revision=self.scope(cid,mid,rid)
        v=self.voice(rid)
        s=self.settings(day)
        if v["provider"]=="off":raise Problem("MEDIA_DISABLED","请先在角色库设置音色",403)
        p_rev=None
        if v["provider"]=="mock":
            m=Media(self.svc)
            p=m.profile(v["profile_id"])
            if not p["enabled"] or p["capability"]!="tts":raise Problem("MEDIA_DISABLED","请启用 TTS 模拟配置",403)
            ms=m.settings(day);p_rev=[p["revision"],ms["revision"]]
            if quota and ms["used"]["tts"]>=ms["daily_tts_limit"]:
                raise Problem("MEDIA_LIMIT","模拟 TTS 日额度已用完",429)
        else:
            if not s["enabled"] or not s["windows_available"]:raise Problem("MEDIA_DISABLED","请启用 Windows TTS",403)
            if quota and (s["used"]["calls"]>=s["daily_calls"] or s["used"]["characters"]+len(text)>s["daily_characters"]):
                raise Problem("MEDIA_LIMIT","本地 TTS 日次数或字符额度不足",429)
        if quota and s["storage_bytes"]+engine.MAX_CLIP_BYTES>s["storage_limit"]:
            a=AudioResources(self.svc)
            if not a.settings()["auto_cleanup"] or not a.plan(engine.MAX_CLIP_BYTES)["fits"]:
                raise Problem("STORAGE_LIMIT","音频空间不足，请先删除不需要的音频",409)
        digest=hashlib.sha256(encode([cid,mid,rid,ch["revision"],revision,v,p_rev,s["revision"],text]).encode()).hexdigest()
        return v,text,digest

    def cached(self,cid,mid,rid,digest):
        if not mid:return None
        return self.db.one("SELECT j.id FROM tts_requests j JOIN tts_audio a ON a.job_id=j.id WHERE j.owner_id=? AND j.conversation_id=? AND j.message_id=? AND j.character_id=? AND j.guard_hash=? AND j.state='completed' ORDER BY j.created_at DESC,j.id DESC LIMIT 1",(OWNER,cid,mid,rid,digest))

    def preview(self,cid,mid,rid,key,auto=False):
        v,text,digest=self.guard(cid,mid,rid,quota=False)
        cached=None if auto else self.cached(cid,mid,rid,digest)
        if not cached:self.guard(cid,mid,rid)
        cache_id=cached["id"] if cached else None
        from time import time
        token=STT(self.svc).sign({"type":"tts","cid":cid,"mid":mid,"rid":rid,"key":key,"guard":digest,"cache_id":cache_id,"policy_revision":AudioResources(self.svc).settings()["revision"],"expires":int(time())+120})
        return {"approval_token":token,"provider":v["provider"],"voice_id":v["voice_id"],"rate":v["rate"],"text":text,"characters":len(text),"external_cost":False,"cached":bool(cached)}

    @staticmethod
    def view(row):
        return {k:row[k] for k in ("id","character_id","message_id","provider","voice_id","rate","state","characters","auto_mode","error_code","created_at","ended_at","bytes","duration_ms","sha256")}

    def get(self,jid):
        return require(self.db.one("SELECT j.*,a.bytes,a.duration_ms,a.sha256 FROM tts_requests j LEFT JOIN tts_audio a ON a.job_id=j.id WHERE j.id=? AND j.owner_id=?",(jid,OWNER)))

    def list(self,cid,mid,rid):
        if mid:
            _,msg=self.source(cid,mid)
            if rid!=msg["character_id"]:raise Problem("INVALID_ARGUMENT","消息与角色不匹配",400)
        else:
            self.svc.character(rid)
            if cid:raise Problem("INVALID_ARGUMENT","试听不能指定会话",400)
        rows=self.db.all("SELECT j.*,a.bytes,a.duration_ms,a.sha256 FROM tts_requests j LEFT JOIN tts_audio a ON a.job_id=j.id WHERE j.owner_id=? AND j.character_id=? AND j.conversation_id IS ? AND j.message_id IS ? ORDER BY j.created_at DESC,j.id DESC LIMIT 50",(OWNER,rid,cid,mid))
        return {"items":[self.view(row) for row in rows]}

    def recent(self):
        return {"items":[self.view(row) for row in self.db.all("SELECT j.*,a.bytes,a.duration_ms,a.sha256 FROM tts_requests j LEFT JOIN tts_audio a ON a.job_id=j.id WHERE j.owner_id=? ORDER BY j.created_at DESC,j.id DESC LIMIT 100",(OWNER,))]}

    def authorized_job(self,jid,cid,mid,rid):
        row=self.get(jid)
        if (row["conversation_id"],row["message_id"],row["character_id"])!=(cid,mid,rid):
            raise Problem("NOT_FOUND","音频不属于当前消息或角色",404)
        if mid:self.source(cid,mid)
        else:self.svc.character(rid)
        return row

    def audio(self,jid,cid,mid,rid):
        row=self.authorized_job(jid,cid,mid,rid)
        a=require(self.db.one("SELECT data,sha256 FROM tts_audio WHERE job_id=?",(jid,)))
        if row["state"]!="completed" or hashlib.sha256(a["data"]).hexdigest()!=a["sha256"]:
            raise Problem("ASSET_INVALID","音频损坏或不可用",409)
        return a["data"]

    def delete(self,jid,cid,mid,rid):
        with self.db.tx():
            row=self.authorized_job(jid,cid,mid,rid)
            if row["state"]=="running":raise Problem("REVISION_CONFLICT","语音正在生成",409)
            a=self.db.one("SELECT bytes,sha256 FROM tts_audio WHERE job_id=?",(jid,))
            if a:AudioResources(self.svc).remove_rows([{"id":jid,**a}],"single")
        return {"id":jid,"deleted":True}

    async def generate(self,cid,mid,rid,token,auto_check=None,auto_mode=False):
        b=STT(self.svc).decode(token)
        if b.get("type")!="tts" or (b.get("cid"),b.get("mid"),b.get("rid"))!=(cid,mid,rid):
            raise Problem("MEDIA_APPROVAL_REQUIRED","语音确认与当前消息不一致",403)
        sig=hashlib.sha256(encode(b).encode()).hexdigest()
        with self.db.tx():
            hit=self.db.one("SELECT job_id,request_hash FROM audio_cache_hits WHERE owner_id=? AND client_key=?",(OWNER,b["key"]))
            if hit:
                if hit["request_hash"]!=sig:raise Problem("REVISION_CONFLICT","请求编号已使用",409)
                return {**self.view(self.get(hit["job_id"])),"cached":True}
            old=self.db.one("SELECT id,request_hash FROM tts_requests WHERE owner_id=? AND client_key=?",(OWNER,b["key"]))
            if old:
                if old["request_hash"]!=sig:raise Problem("REVISION_CONFLICT","请求编号已使用",409)
                return self.view(self.get(old["id"]))
            if auto_check:auto_check()
            stamp=now()
            v,text,digest=self.guard(cid,mid,rid,stamp[:10],quota=False)
            if AudioResources(self.svc).settings()["revision"]!=b.get("policy_revision"):raise Problem("REVISION_CONFLICT","媒体策略变化，请重新确认",409)
            if digest!=b["guard"]:raise Problem("REVISION_CONFLICT","角色、音色或额度已变化，请重新确认",409)
            if b.get("cache_id"):
                if auto_mode:raise Problem("MEDIA_APPROVAL_REQUIRED","自动任务不能使用手动缓存确认",403)
                cached=self.cached(cid,mid,rid,digest)
                if not cached or cached["id"]!=b["cache_id"]:
                    raise Problem("REVISION_CONFLICT","缓存已变化，请重新确认",409)
                AudioResources(self.svc).audio(cached["id"])
                self.db.execute("INSERT INTO audio_cache_hits VALUES(?,?,?,?,?,?)",(OWNER,b["key"],sig,cached["id"],stamp[:10],stamp))
                return {**self.view(self.get(cached["id"])),"cached":True}
            self.guard(cid,mid,rid,stamp[:10])
            jid=uid()
            self.db.execute("INSERT INTO tts_requests(id,owner_id,conversation_id,message_id,character_id,provider,voice_id,rate,characters,client_key,request_hash,guard_hash,state,day_utc,created_at,auto_mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'running',?,?,?)",(jid,OWNER,cid,mid,rid,v["provider"],v["voice_id"],v["rate"],len(text),b["key"],sig,digest,stamp[:10],stamp,int(auto_mode)))
        state,error="unknown","INTERRUPTED"
        try:
            data=await engine.synthesize(v["provider"],v["voice_id"],v["rate"],text)
            meta=engine.validate_clip(data)
            with self.db.tx():
                if auto_check:auto_check()
                _,_,after=self.guard(cid,mid,rid,quota=False)
                if after!=digest:raise Problem("MEDIA_APPROVAL_REVOKED","音色或角色设置变化，结果已丢弃",409)
                resources=AudioResources(self.svc)
                if resources.settings()["revision"]!=b["policy_revision"]:raise Problem("MEDIA_APPROVAL_REVOKED","媒体策略已变化",409)
                if resources.settings()["auto_cleanup"]:
                    plan=resources.plan(len(data))
                    if not plan["fits"]:raise Problem("STORAGE_LIMIT","音频空间不足",409)
                    resources.remove_rows(plan["items"],"auto")
                if self.settings()["storage_bytes"]+len(data)>self.settings()["storage_limit"]:
                    raise Problem("STORAGE_LIMIT","音频空间不足",409)
                self.db.execute("INSERT INTO tts_audio(job_id,data,bytes,duration_ms,sha256) VALUES(?,?,?,?,?)",(jid,data,len(data),meta["duration_ms"],meta["sha256"]))
                self.db.execute("UPDATE tts_requests SET state='completed',ended_at=? WHERE id=? AND state='running'",(now(),jid))
            state,error="completed",None
        except asyncio.CancelledError:
            raise
        except Problem as exc:
            state,error="failed",exc.code
        except Exception:
            state,error="failed","MEDIA_SYNTHESIS_ERROR"
        finally:
            if state!="completed":
                with self.db.tx():
                    self.db.execute("UPDATE tts_requests SET state=?,error_code=?,ended_at=? WHERE id=? AND state='running'",(state,error,now(),jid))
        return self.view(self.get(jid))
