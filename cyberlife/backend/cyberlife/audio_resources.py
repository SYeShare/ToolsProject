"""Bounded audio resource library. Metadata and BLOBs stay in the same database."""
from datetime import datetime, timedelta, timezone
import hashlib
from .storage import OWNER, now, encode, uid
from .service import Problem, require
from .stt import STT
from . import voice_engine as engine

class AudioResources:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def settings(self):
        p=dict(self.db.one("SELECT * FROM audio_policy WHERE id=1"))
        p["auto_cleanup"]=bool(p["auto_cleanup"])
        p["bytes"]=self.db.one("SELECT COALESCE(SUM(bytes),0) n FROM tts_audio")["n"]
        p["limit_bytes"]=min(p["capacity_mib"]*1048576,engine.MAX_TOTAL_BYTES)
        p["count"]=self.db.one("SELECT COUNT(*) n FROM tts_audio")["n"]
        return p

    def save(self,b):
        with self.db.tx():
            if not self.db.execute("UPDATE audio_policy SET capacity_mib=?,retention_days=?,auto_cleanup=?,revision=revision+1 WHERE id=1 AND revision=?",(b.capacity_mib,b.retention_days,int(b.auto_cleanup),b.expected_revision)).rowcount:
                raise Problem("REVISION_CONFLICT","媒体策略已变化",409)
        self.svc.auto_speech_grant=None
        self.svc.auto_speech_preview=None
        return self.settings()

    def rows(self,offset=0,limit=50):
        return self.db.all("""SELECT j.id,j.character_id,j.conversation_id,j.message_id,j.provider,j.voice_id,j.rate,j.auto_mode,
          j.created_at,j.ended_at,a.bytes,a.duration_ms,a.sha256,c.name AS character_name,c.archived_at AS character_archived,
          v.title AS conversation_title,v.archived_at AS conversation_archived
          FROM tts_audio a JOIN tts_requests j ON j.id=a.job_id JOIN characters c ON c.id=j.character_id
          LEFT JOIN conversations v ON v.id=j.conversation_id
          WHERE j.owner_id=? AND j.state='completed' ORDER BY j.created_at DESC,j.id DESC LIMIT ? OFFSET ?""",(OWNER,limit,offset))

    def list(self,offset=0):
        rows=self.rows(offset,51)
        return {"items":rows[:50],"next_offset":offset+50 if len(rows)>50 else None,"settings":self.settings()}

    def asset(self,jid):
        return require(self.db.one("SELECT a.data,a.bytes,a.sha256 FROM tts_audio a JOIN tts_requests j ON j.id=a.job_id WHERE j.id=? AND j.owner_id=? AND j.state='completed'",(jid,OWNER)))

    def audio(self,jid):
        a=self.asset(jid)
        if len(a["data"])!=a["bytes"] or hashlib.sha256(a["data"]).hexdigest()!=a["sha256"]:
            raise Problem("ASSET_INVALID","音频损坏",409)
        return a["data"]

    def plan(self,reserve=0):
        p=self.settings()
        stamp=datetime.now(timezone.utc)
        today=stamp.date().isoformat()
        cutoff=(stamp.date()-timedelta(days=p["retention_days"])).isoformat()
        total=p["bytes"]
        items=[]
        rows=self.db.all("""SELECT j.id,j.created_at,a.bytes,a.sha256 FROM tts_audio a
          JOIN tts_requests j ON j.id=a.job_id WHERE j.owner_id=? AND j.state='completed'
          AND substr(j.created_at,1,10)<? ORDER BY j.created_at,j.id LIMIT 200""",(OWNER,today))
        for row in rows:
            if len(items)>=200:break
            expired=p["retention_days"]>0 and row["created_at"][:10]<cutoff
            if expired or total+reserve>p["limit_bytes"]:
                items.append({**row,"reason":"retention" if expired else "capacity"})
                total-=row["bytes"]
        return {"revision":p["revision"],"items":items,"bytes":p["bytes"]-total,"remaining_bytes":total,"limit_bytes":p["limit_bytes"],"fits":total+reserve<=p["limit_bytes"]}

    def digest(self,plan):
        return hashlib.sha256(encode(plan).encode()).hexdigest()

    def preview(self):
        p=self.plan()
        from time import time
        token=STT(self.svc).sign({"type":"audio_cleanup","guard":self.digest(p),"expires":int(time())+120})
        return {**p,"approval_token":token}

    def remove_rows(self,items,mode):
        size=0
        for a in items:
            if self.db.execute("DELETE FROM tts_audio WHERE job_id=? AND sha256=? AND bytes=?",(a["id"],a["sha256"],a["bytes"])).rowcount!=1:
                raise Problem("REVISION_CONFLICT","音频清理对象已变化，请重新预览",409)
            size+=a["bytes"]
        if items:
            self.db.execute("INSERT INTO audio_cleanup_log(id,mode,count,bytes,created_at) VALUES(?,?,?,?,?)",(uid(),mode,len(items),size,now()))
        return {"count":len(items),"bytes":size}

    def cleanup(self,token):
        b=STT(self.svc).decode(token)
        if b.get("type")!="audio_cleanup":
            raise Problem("MEDIA_APPROVAL_REQUIRED","清理确认无效",403)
        with self.db.tx():
            p=self.plan()
            if self.digest(p)!=b["guard"]:
                raise Problem("REVISION_CONFLICT","清理对象或策略变化，请重新预览",409)
            return self.remove_rows(p["items"],"manual")

    def delete(self,jid):
        with self.db.tx():
            a=self.asset(jid)
            return self.remove_rows([{"id":jid,"sha256":a["sha256"],"bytes":a["bytes"]}],"single")

    def active_grant(self):
        from .auto_speech import AutoSpeech
        g=getattr(self.svc,"auto_speech_grant",None)
        if not g:return False
        try:AutoSpeech(self.svc).current(g["cid"],g["id"])
        except Problem:return False
        return True

    def automatic(self,reserve=0):
        if self.svc.paused or self.svc.closing or self.svc.storage_fault or not self.settings()["auto_cleanup"]:
            return {"count":0,"bytes":0}
        with self.db.tx():
            p=self.plan(reserve)
            # Do not destroy history in a failed capacity reservation.
            if reserve and not p["fits"]:
                return {"count":0,"bytes":0}
            return self.remove_rows(p["items"],"auto")

    def usage(self):
        from .media import Media
        from .tts import TTS
        from .stt import STT
        m=Media(self.svc).settings();s=STT(self.svc).settings();t=TTS(self.svc).settings()
        day=now()[:10]
        stt=self.db.all("SELECT provider,state,COUNT(*) calls,SUM(duration_ms) duration_ms,SUM(estimated_micros) estimated_micros FROM stt_requests WHERE owner_id=? AND day_utc=? GROUP BY provider,state",(OWNER,day))
        tts=self.db.all("SELECT provider,state,auto_mode,COUNT(*) calls,SUM(characters) characters FROM tts_requests WHERE owner_id=? AND day_utc=? GROUP BY provider,state,auto_mode",(OWNER,day))
        hits=self.db.one("SELECT COUNT(*) n FROM audio_cache_hits WHERE owner_id=? AND day_utc=?",(OWNER,day))["n"]
        return {"day_utc":day,"mock":m["used"],"mock_limits":{"stt":m["daily_stt_limit"],"tts":m["daily_tts_limit"]},"real_stt":s["used"],"local_tts":t["used"],"stt_details":stt,"tts_details":tts,"cache_hits":hits,"cleanup_log":self.db.all("SELECT mode,count,bytes,created_at FROM audio_cleanup_log ORDER BY created_at DESC,id DESC LIMIT 20")}
