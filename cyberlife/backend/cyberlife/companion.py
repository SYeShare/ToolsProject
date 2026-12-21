"""Explicit, bounded companion text tasks on the existing scheduler."""
from datetime import datetime,timedelta,timezone
import hashlib,hmac,time
from .storage import OWNER,encode
from .service import Problem,require
from .scheduler import stamp,next_due,quiet,parse

FOLLOWUP="生活事件跟进"


class Companion:
    def __init__(self,scheduler):
        self.scheduler=scheduler
        self.svc=scheduler.svc
        self.db=scheduler.db
        self.clock=scheduler.clock

    def scope(self,cid):
        if self.svc.conversation(cid)["kind"]!="private":
            raise Problem("INVALID_ARGUMENT","陪伴策略暂仅支持私聊")
        snap=self.svc.snapshot(cid)
        if not snap["model"]["enabled"]:
            raise Problem("INVALID_ARGUMENT","请先启用角色绑定的模型")
        return self.svc.group_guard(cid)

    def row(self,cid):
        return self.db.one("SELECT * FROM companion_policies WHERE conversation_id=?",(cid,))

    def active(self,p,when):
        if not p or not p["enabled"]:return False
        if not p["issued_at"]<=stamp(when)<p["expires_at"]:return False
        try:return encode(self.scope(p["conversation_id"]))==p["guard_json"]
        except Problem:return False

    def view(self,cid):
        self.svc.conversation(cid)
        p=self.row(cid)
        if p:
            return {k:v for k,v in p.items() if k!="guard_json"}|{"active":self.active(p,self.clock())}
        return {"conversation_id":cid,"revision":0,"enabled":0,"allow_greeting":1,"allow_event":1,"quiet_start":"22:00","quiet_end":"08:00","offset_minutes":480,"cooldown_minutes":120,"issued_at":None,"expires_at":None,"active":False}

    def save(self,cid,b):
        if self.svc.closing or self.svc.storage_fault:raise Problem("STORAGE_ERROR","陪伴策略不可用",503)
        if b.enabled and self.svc.paused:raise Problem("PAUSED","暂停时不能启用陪伴策略",409)
        if b.enabled and not (b.allow_greeting or b.allow_event):raise Problem("INVALID_ARGUMENT","至少选择一种陪伴类型")
        if b.quiet_start==b.quiet_end:raise Problem("INVALID_ARGUMENT","请保留安静时段")
        self.svc.conversation(cid)
        with self.db.tx():
            old=self.row(cid)
            if (old["revision"] if old else 0)!=b.expected_revision:raise Problem("REVISION_CONFLICT","陪伴策略已变化",409)
            when=self.clock()
            guard=encode(self.scope(cid)) if b.enabled else None
            self.db.execute("INSERT INTO companion_policies VALUES(?,?,?,?,?,?,?,?,?,?,?,1) ON CONFLICT(conversation_id) DO UPDATE SET enabled=excluded.enabled,allow_greeting=excluded.allow_greeting,allow_event=excluded.allow_event,quiet_start=excluded.quiet_start,quiet_end=excluded.quiet_end,offset_minutes=excluded.offset_minutes,cooldown_minutes=excluded.cooldown_minutes,issued_at=excluded.issued_at,expires_at=excluded.expires_at,guard_json=excluded.guard_json,revision=companion_policies.revision+1",(cid,int(b.enabled),int(b.allow_greeting),int(b.allow_event),b.quiet_start,b.quiet_end,b.offset_minutes,b.cooldown_minutes,stamp(when) if b.enabled else None,stamp(when+timedelta(days=7)) if b.enabled else None,guard))
            # Any new policy/revocation invalidates old scheduled authorizations.
            self.db.execute("UPDATE scheduled_jobs SET enabled=0,next_due_at=NULL,revision=revision+1,updated_at=? WHERE enabled=1 AND id IN (SELECT job_id FROM companion_jobs WHERE conversation_id=?)",(stamp(when),cid))
        return self.view(cid)

    def event_valid(self,e,when):
        day=when.astimezone(timezone.utc).date().isoformat()
        return e and e["status"]=="approved" and (not e["valid_from"] or e["valid_from"]<=day) and (not e["valid_until"] or day<e["valid_until"])

    def event(self,cid,eid):
        return self.db.one("SELECT * FROM life_events WHERE conversation_id=? AND id=?",(cid,eid))

    def followup_state(self,cid,e):
        rows=self.db.all("""SELECT j.enabled,x.event_revision,
            EXISTS(SELECT 1 FROM scheduled_occurrences o WHERE o.job_id=j.id AND o.status='sent') AS sent
            FROM companion_jobs x JOIN scheduled_jobs j ON j.id=x.job_id
            WHERE x.conversation_id=? AND x.event_id=? AND j.title=?""",(cid,e["id"],FOLLOWUP))
        if any(r["sent"] for r in rows):
            return "sent"
        if any(r["enabled"] and r["event_revision"]==e["revision"] for r in rows):
            return "scheduled"
        return "available"

    def suggestions(self,cid):
        p=self.view(cid)
        if not p["active"]:return {"items":[]}
        today=self.clock().astimezone(timezone(timedelta(minutes=p["offset_minutes"]))).date()
        rows=[]
        if p["allow_event"]:
            for e in self.svc.personal_memory.events(cid)["items"]:
                if e["kind"] not in ("plan","anniversary") or not e["event_date"] or not self.event_valid(e,self.clock()):continue
                day=datetime.fromisoformat(e["event_date"]).date()
                if abs((day-today).days)<=7:
                    rows.append({"id":e["id"],"revision":e["revision"],"title":e["title"],"event_date":e["event_date"],
                        "can_remind":day>=today,"followup":self.followup_state(cid,e),
                        "content":"提醒：你记录的「"+e["title"]+"」日期为 "+e["event_date"]+"。"})
        return {"items":rows[:50]}

    def material(self,b):
        cid=str(b.conversation_id)
        p=self.row(cid)
        when=self.clock()
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:raise Problem("PAUSED","当前不可创建陪伴任务",409)
        if not self.active(p,when) or p["revision"]!=b.expected_revision:
            raise Problem("REVISION_CONFLICT","陪伴策略无效或已变化",409)
        eid=str(b.event_id) if b.event_id else None
        er=None
        if b.kind in ("event","followup"):
            if not p["allow_event"] or not eid or b.event_revision is None:raise Problem("INVALID_ARGUMENT","请先授权事件提醒并选择事件")
            er=self.event(cid,eid)
            if not self.event_valid(er,when) or er["revision"]!=b.event_revision or er["kind"] not in ("plan","anniversary") or not er["event_date"]:
                raise Problem("REVISION_CONFLICT","事件未批准、已失效或发生变化",409)
            if b.kind=="followup":
                delta=(b.local_date-datetime.fromisoformat(er["event_date"]).date()).days
                if not 0<=delta<=7:
                    raise Problem("INVALID_ARGUMENT","跟进安排在事件当天至之后七天内")
                if self.followup_state(cid,er)!="available":
                    raise Problem("DUPLICATE_DRAFT","这个事件已经安排跟进或问过了",409)
                title=FOLLOWUP
                content="还记得你提过的「"+er["title"]+"」。后来怎么样了？想聊的话我在。"
            else:
                if b.local_date.isoformat()>er["event_date"]:
                    raise Problem("INVALID_ARGUMENT","提醒日期不能晚于事件日期")
                content="还记得你提过的「"+er["title"]+"」，就在 "+er["event_date"]+"。准备得怎么样了？"
                title="生活事件提醒"
        else:
            if not p["allow_greeting"] or eid or b.event_revision is not None:raise Problem("INVALID_ARGUMENT","未授权轻量问候")
            title="轻量问候"
            content="你好，祝你今天顺利。有空再来聊聊就好。"
        cfg={"conversation_id":cid,"title":title,"content":content,"kind":"reminder" if er else "greeting","frequency":"once","local_date":b.local_date.isoformat(),"clock":b.clock,"offset_minutes":p["offset_minutes"],"quiet_start":p["quiet_start"],"quiet_end":p["quiet_end"],"enabled":True,"generation":"text","window_end":None,"idle_minutes":0,"turns":1,"include_memory":False,"include_relation":False,"cooldown_minutes":p["cooldown_minutes"]}
        due=next_due(cfg,when)
        if not due or due>=p["expires_at"] or quiet(cfg,parse(due)):raise Problem("INVALID_ARGUMENT","时间必须在授权期内、未来且不在安静时段")
        if er and not self.event_valid(er,parse(due)):raise Problem("INVALID_ARGUMENT","事件在提醒时已失效")
        if self.db.one("SELECT COUNT(*) n FROM companion_jobs WHERE conversation_id=?",(cid,))["n"]>=500:
            raise Problem("PERSONA_LIMIT","陪伴任务历史已达500条",409)
        if self.db.one("SELECT 1 FROM scheduled_jobs j JOIN companion_jobs x ON x.job_id=j.id WHERE j.conversation_id=? AND x.policy_revision=? AND j.local_date=? AND j.clock=? AND j.offset_minutes=?",(cid,p["revision"],cfg["local_date"],cfg["clock"],cfg["offset_minutes"])):
            raise Problem("DUPLICATE_DRAFT","已有相同时间陪伴任务",409)
        snap=self.svc.snapshot(cid)
        return {"config":cfg,"policy_revision":p["revision"],"guard":self.scope(cid),"event_id":eid,"event_revision":er["revision"] if er else None,"due":due,"expires_at":p["expires_at"],"role_name":snap["character"]["name"],"cost":"固定文本：0次模型请求、0 Token、无供应商费用"}

    def token(self,m,expiry):
        return hmac.new(self.svc.approval_key,encode(["companion",m,expiry]).encode(),hashlib.sha256).hexdigest()

    def preview(self,b):
        m=self.material(b)
        expiry=int(time.time())+120
        return {**m,"approval_token":str(expiry)+"."+self.token(m,expiry),"expires_in":120}

    def confirm(self,b):
        m=self.material(b)
        try:
            expiry,digest=b.approval_token.split(".");expiry=int(expiry)
            if not int(time.time())<expiry<=int(time.time())+120 or not hmac.compare_digest(digest,self.token(m,expiry)):raise ValueError
        except (TypeError,ValueError):raise Problem("REVISION_CONFLICT","陪伴预览已过期或内容变化",409) from None
        return m

    def reason(self,job,when):
        x=self.db.one("SELECT * FROM companion_jobs WHERE job_id=?",(job["id"],))
        if not x:return None
        p=self.row(job["conversation_id"])
        if not self.active(p,when) or x["policy_revision"]!=p["revision"]:
            return "companion_revoked"
        if x["event_id"]:
            e=self.event(job["conversation_id"],x["event_id"])
            if not p["allow_event"] or not self.event_valid(e,when) or e["revision"]!=x["event_revision"]:
                return "companion_source_changed"
            if job["title"]==FOLLOWUP:
                cid=job["conversation_id"]
                if self.followup_state(cid,e)=="sent":
                    return "followup_sent"
                if self.scheduler.recent_context(cid,when,job["offset_minutes"],None,self.scheduler.role(cid),set())[0]:
                    return "requested_quiet"
                last=self.db.one("""SELECT m.seq FROM scheduled_occurrences o JOIN messages m ON m.id=o.message_id
                    WHERE o.conversation_id=? AND o.status='sent' ORDER BY m.seq DESC LIMIT 1""",(cid,))
                if last and not self.db.one("SELECT 1 FROM messages WHERE conversation_id=? AND sender_kind='user' AND status='committed' AND seq>?",(cid,last["seq"])):
                    return "awaiting_reply"
                recent=self.db.one("SELECT created_at FROM messages WHERE conversation_id=? ORDER BY seq DESC LIMIT 1",(cid,))
                if recent and when-parse(recent["created_at"])<timedelta(minutes=15):
                    return "not_idle"
        elif not p["allow_greeting"]:return "companion_revoked"
        # Both the existing task limits and the tighter companion-only ceilings apply.
        if self.db.one("SELECT 1 FROM scheduled_occurrences o JOIN companion_jobs x ON x.job_id=o.job_id WHERE o.status='sent' AND o.recorded_at>?",(stamp(when),)):return "companion_revoked"
        day=stamp(when)[:10]+"%"
        count=self.db.one("SELECT COUNT(*) n FROM scheduled_occurrences o JOIN companion_jobs x ON x.job_id=o.job_id WHERE o.status='sent' AND o.recorded_at LIKE ?",(day,))["n"]
        per=self.db.one("SELECT COUNT(*) n FROM scheduled_occurrences o JOIN companion_jobs x ON x.job_id=o.job_id WHERE o.status='sent' AND o.recorded_at LIKE ? AND o.conversation_id=?",(day,job["conversation_id"]))["n"]
        if count>=3 or per>=1:return "companion_daily_limit"
        return None
