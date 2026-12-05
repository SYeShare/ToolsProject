"""Foreground-only, expiring local auto speech grants. No autonomous scheduler."""
import hashlib
from time import monotonic
from .storage import OWNER, encode, now, uid
from .service import Problem
from .media import Media
from .tts import TTS

MAX_SECONDS=600
HEARTBEAT_SECONDS=20
DAILY_LIMIT=5
PER_RUN_LIMIT=3

class AutoSpeech:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db
        self.tts=TTS(svc)

    def scope(self,cid,continuous):
        Media(self.svc).check()
        conv=self.svc.conversation(cid)
        if continuous and conv["kind"]!="private":
            raise Problem("CAPABILITY_UNSUPPORTED","连续语音模式仅支持私聊",400)
        roles=[]
        s=self.tts.settings()
        for member in self.svc.members(cid):
            rid=member["character_id"]
            ch=self.svc.character(rid)
            v=self.tts.voice(rid)
            if not ch["enabled"] or ch["archived_at"] or v["provider"]=="off":
                raise Problem("MEDIA_DISABLED","请为当前会话全部角色启用并配置声音",403)
            extra=None
            if v["provider"]=="mock":
                m=Media(self.svc)
                p=m.profile(v["profile_id"])
                ms=m.settings()
                if not p["enabled"] or p["capability"]!="tts" or not ms["daily_tts_limit"]:
                    raise Problem("MEDIA_DISABLED","模拟 TTS 未启用或额度为0",403)
                extra=[p["revision"],ms["revision"]]
            elif v["provider"]=="windows":
                if not s["enabled"] or not s["windows_available"] or not s["daily_calls"] or not s["daily_characters"]:
                    raise Problem("MEDIA_DISABLED","Windows TTS 未启用或额度为0",403)
            else:
                raise Problem("MEDIA_DISABLED","自动朗读仅允许本地引擎",403)
            roles.append({"character_id":rid,"name":ch["name"],"provider":v["provider"],"voice_id":v["voice_id"],"rate":v["rate"],"revision":v["revision"],"profile":extra})
        if not roles:
            raise Problem("MEDIA_DISABLED","当前没有可朗读角色",403)
        digest=hashlib.sha256(encode([self.svc.group_guard(cid),s["revision"],roles,continuous]).encode()).hexdigest()
        return digest,roles

    def highwater(self,cid):
        return self.db.one("SELECT COALESCE(MAX(seq),0) n FROM messages WHERE conversation_id=?",(cid,))["n"]

    def idle(self,cid):
        if self.db.one("SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','cancel_requested')",(cid,)):
            raise Problem("MEDIA_DISABLED","请在本轮聊天结束后启用自动朗读",409)

    def daily(self,cid):
        return self.db.one("SELECT COUNT(*) n FROM tts_requests WHERE owner_id=? AND conversation_id=? AND auto_mode=1 AND day_utc=?",(OWNER,cid,now()[:10]))["n"]

    def revoke(self,cid,gid):
        g=getattr(self.svc,"auto_speech_grant",None)
        if g and (g["cid"],g["id"])==(cid,gid):
            self.svc.auto_speech_grant=None
        return {"active":False}

    def current(self,cid,gid,heartbeat=False):
        g=getattr(self.svc,"auto_speech_grant",None)
        if not g or (g["cid"],g["id"])!=(cid,gid):
            raise Problem("MEDIA_APPROVAL_REQUIRED","自动朗读授权已关闭",403)
        try:
            t=monotonic()
            if t>=g["expires"] or t-g["heartbeat"]>HEARTBEAT_SECONDS:
                raise Problem("MEDIA_APPROVAL_REQUIRED","自动朗读授权已过期或前台连接中断",403)
            digest,_=self.scope(cid,g["continuous"])
            if digest!=g["guard"]:
                raise Problem("MEDIA_APPROVAL_REVOKED","角色、音色或额度设置已变化，请重新授权",409)
        except Problem:
            self.revoke(cid,gid)
            raise
        if heartbeat:g["heartbeat"]=t
        return g

    def preview(self,cid,continuous):
        existing=getattr(self.svc,"auto_speech_grant",None)
        if existing:
            try:self.current(existing["cid"],existing["id"])
            except Problem:pass
            else:raise Problem("MEDIA_LIMIT","已有前台自动朗读授权，请先停止",409)
        self.idle(cid)
        digest,roles=self.scope(cid,continuous)
        remaining=DAILY_LIMIT-self.daily(cid)
        if remaining<=0:raise Problem("MEDIA_LIMIT","本会话今日自动朗读次数已用完",429)
        p={"id":uid(),"cid":cid,"continuous":continuous,"guard":digest,"baseline":self.highwater(cid),"expires":monotonic()+120}
        self.svc.auto_speech_preview=p
        return {"preview_id":p["id"],"roles":roles,"continuous":continuous,"max_seconds":MAX_SECONDS,"max_calls":remaining,"per_run_limit":PER_RUN_LIMIT,"local_only":True}

    def start(self,cid,pid):
        p=getattr(self.svc,"auto_speech_preview",None)
        if not p or (p["id"],p["cid"])!=(pid,cid) or monotonic()>=p["expires"]:
            raise Problem("MEDIA_APPROVAL_REQUIRED","自动朗读预览已失效",403)
        self.svc.auto_speech_preview=None
        self.idle(cid)
        digest,_=self.scope(cid,p["continuous"])
        if digest!=p["guard"] or self.highwater(cid)!=p["baseline"]:
            raise Problem("REVISION_CONFLICT","会话或设置已变化，请重新授权",409)
        existing=getattr(self.svc,"auto_speech_grant",None)
        if existing:
            try:self.current(existing["cid"],existing["id"])
            except Problem:pass
            else:raise Problem("MEDIA_LIMIT","已有自动朗读授权",409)
        limit=DAILY_LIMIT-self.daily(cid)
        if limit<=0:raise Problem("MEDIA_LIMIT","本会话今日自动朗读次数已用完",429)
        t=monotonic()
        g={"id":uid(),"cid":cid,"continuous":p["continuous"],"guard":digest,"baseline":p["baseline"],"cursor":p["baseline"],"expires":t+MAX_SECONDS,"heartbeat":t,"limit":limit,"used":0}
        self.svc.auto_speech_grant=g
        return self.view(g)

    def view(self,g):
        return {"active":True,"grant_id":g["id"],"continuous":g["continuous"],"seconds_left":max(0,int(g["expires"]-monotonic())),"remaining":max(0,min(g["limit"]-g["used"],DAILY_LIMIT-self.daily(g["cid"])))}

    async def next(self,cid,gid):
        g=self.current(cid,gid,True)
        if g["used"]>=g["limit"] or self.daily(cid)>=DAILY_LIMIT:
            self.revoke(cid,gid)
            return {"state":"exhausted"}
        # Only replies to a newly submitted user message, in successfully completed runs.
        # Exclude proactive/diagnostic runs, historical retry, unfinished/failed turns.
        msg=self.db.one("""SELECT m.id,m.seq,m.character_id
            FROM messages m JOIN runs r ON r.id=m.run_id
            JOIN messages u ON u.id=r.trigger_message_id
            WHERE m.conversation_id=? AND r.conversation_id=m.conversation_id
              AND u.conversation_id=m.conversation_id AND u.sender_kind='user'
              AND u.seq>? AND m.seq>? AND m.sender_kind='character'
              AND m.status='committed' AND r.status='completed' AND r.retry_of IS NULL
              AND NOT EXISTS(SELECT 1 FROM proactive_runs p WHERE p.run_id=r.id)
              AND NOT EXISTS(SELECT 1 FROM role_exchanges x WHERE x.run_id=r.id)
              AND NOT EXISTS(SELECT 1 FROM diagnostic_runs d WHERE d.run_id=r.id)
              AND NOT EXISTS(SELECT 1 FROM tts_requests t WHERE t.message_id=m.id AND t.auto_mode=1)
              AND (SELECT COUNT(*) FROM messages x WHERE x.run_id=m.run_id AND x.sender_kind='character' AND x.status='committed' AND x.seq<=m.seq)<=?
            ORDER BY m.seq LIMIT 1""",(cid,g["baseline"],g["cursor"],PER_RUN_LIMIT))
        if not msg:return {"state":"idle"}
        rid,mid=msg["character_id"],msg["id"]
        # No queue of pending syntheses: generate exactly one only when player requests.
        try:
            p=self.tts.preview(cid,mid,rid,uid(),auto=True)
            g["cursor"]=msg["seq"]
            g["used"]+=1
            clip=await self.tts.generate(cid,mid,rid,p["approval_token"],auto_check=lambda:self.current(cid,gid),auto_mode=True)
            self.current(cid,gid)
        except Problem:
            self.revoke(cid,gid)
            raise
        if clip["state"]!="completed":
            self.revoke(cid,gid)
            raise Problem(clip["error_code"] or "MEDIA_SYNTHESIS_ERROR","自动合成未完成，已停止；原文字保留",409)
        return {"state":"ready","seq":msg["seq"],"clip":clip}
