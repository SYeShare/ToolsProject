"""Bounded, local-only scheduled channel drafts; no provider calls or platform actions."""
import hashlib
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID,uuid5
from .scheduler import stamp,parse,next_due
from .service import Problem,require
from .storage import OWNER,encode

MAX_JOBS=20
DAILY_LIMIT=5

class ChannelSchedules:
    def __init__(self,channels,clock):
        self.c=channels
        self.db=channels.db
        self.clock=clock

    def get(self,jid):
        return require(self.db.one("SELECT j.* FROM channel_schedules j JOIN channels c ON c.id=j.channel_id WHERE j.id=? AND c.owner_id=?",(jid,OWNER)))

    def list(self):
        return {"items":self.db.all("SELECT j.* FROM channel_schedules j JOIN channels c ON c.id=j.channel_id WHERE c.owner_id=? ORDER BY j.created_at DESC,j.id",(OWNER,)),"history":self.db.all("SELECT o.* FROM channel_schedule_occurrences o JOIN channel_schedules j ON j.id=o.job_id JOIN channels c ON c.id=j.channel_id WHERE c.owner_id=? ORDER BY o.recorded_at DESC,o.job_id,o.scheduled_at DESC LIMIT 50",(OWNER,)),"daily_limit":DAILY_LIMIT,"max_jobs":MAX_JOBS}

    def guard(self,c):
        if c["platform"] not in ("x","bilibili") or c["mode"] not in ("mock","manual"):raise Problem("CHANNEL_SCOPE","仅X模拟及B站手工主题支持定时草稿",409)
        a,p,r,m=self.c.generation_guard(c)
        data=[c["id"],c["revision"],a["id"],a["revision"],p["revision"],r["id"],r["revision"],m["id"],m["revision"]]
        return hashlib.sha256(encode(data).encode()).hexdigest(),p

    def save(self,jid,b):
        if self.c.svc.closing or self.c.svc.storage_fault:raise Problem("STORAGE_ERROR","渠道不可用",503)
        when=self.clock();current=stamp(when)
        cid=str(b.channel_id);c=self.c.channel(cid)
        if (b.enabled or b.expected_revision==0) and (c["platform"] not in ("x","bilibili") or c["mode"] not in ("mock","manual")):raise Problem("CHANNEL_SCOPE","仅X模拟及B站手工主题支持定时草稿",409)
        title=b.title.strip();topic=b.topic.strip()
        if not title or not topic:raise Problem("INVALID_ARGUMENT","任务名称及主题不能为空")
        cfg={"frequency":b.frequency,"clock":b.clock,"offset_minutes":b.offset_minutes,"local_date":b.local_date.isoformat() if b.local_date else None}
        if (b.frequency=="once")!=bool(b.local_date):raise Problem("INVALID_ARGUMENT","单次任务须指定日期，每日任务不指定日期")
        with self.db.tx():
            old=self.db.one("SELECT * FROM channel_schedules WHERE id=?",(jid,))
            if old:
                self.get(jid)
                if old["revision"]!=b.expected_revision or old["channel_id"]!=cid:raise Problem("REVISION_CONFLICT","任务或渠道已变化",409)
            elif b.expected_revision!=0:raise Problem("REVISION_CONFLICT","任务不存在",409)
            elif self.db.one("SELECT COUNT(*) n FROM channel_schedules")["n"]>=MAX_JOBS:raise Problem("CHANNEL_LIMIT","定时草稿任务最多20项，请复用停用任务",429)
            due=None;expiry=None;guard=None
            if b.enabled:
                if c["revision"]!=b.expected_channel_revision:raise Problem("REVISION_CONFLICT","渠道已变化",409)
                guard,p=self.guard(c)
                expiry=stamp(when+timedelta(days=7))
                due=next_due(cfg,when)
                if not due or due>=expiry:raise Problem("INVALID_ARGUMENT","首次执行必须在未来7天授权期内")
            values=(cid,title,topic,cfg["frequency"],cfg["clock"],cfg["offset_minutes"],cfg["local_date"],int(b.enabled),due,expiry,guard,current)
            if old:
                self.db.execute("UPDATE channel_schedules SET channel_id=?,title=?,topic=?,frequency=?,clock=?,offset_minutes=?,local_date=?,enabled=?,next_due_at=?,expires_at=?,guard_digest=?,updated_at=?,revision=revision+1 WHERE id=?",(*values,jid))
            else:
                self.db.execute("INSERT INTO channel_schedules(id,channel_id,title,topic,frequency,clock,offset_minutes,local_date,enabled,next_due_at,expires_at,guard_digest,updated_at,created_at,revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",(jid,*values,current))
        return self.get(jid)

    def tick(self,startup=False):
        when=self.clock();current=stamp(when)
        # Expired grants with no due occurrence are disabled without creating a fictional run.
        if self.db.one("SELECT id FROM channel_schedules WHERE enabled=1 AND expires_at<=? AND next_due_at>? LIMIT 1",(current,current)):
            with self.db.tx():
                self.db.execute("UPDATE channel_schedules SET enabled=0,next_due_at=NULL,guard_digest=NULL,expires_at=NULL,revision=revision+1,updated_at=? WHERE enabled=1 AND expires_at<=? AND next_due_at>?",(current,current,current))
        for item in self.db.all("SELECT id FROM channel_schedules WHERE enabled=1 AND next_due_at<=? ORDER BY next_due_at,id",(current,)):
            with self.db.tx():
                j=self.get(item["id"]);scheduled=j["next_due_at"]
                if not j["enabled"] or not scheduled or scheduled>current:continue
                old=self.db.one("SELECT job_id FROM channel_schedule_occurrences WHERE job_id=? AND scheduled_at=?",(j["id"],scheduled))
                reason=None;oid=None;disable=False
                if not old:
                    if not j["expires_at"] or j["expires_at"]<=current:reason="authorization_expired";disable=True
                    elif startup or (when-parse(scheduled)).total_seconds()>60:reason="expired"
                    elif self.c.svc.paused or self.c.svc.closing or self.c.svc.storage_fault:reason="paused"
                    elif self.db.disk_status()["low"]:reason="disk_low"
                    elif self.db.one("SELECT COUNT(*) n FROM channel_schedule_occurrences WHERE status='generated' AND recorded_at LIKE ?",(current[:10]+"%",))["n"]>=DAILY_LIMIT:reason="daily_limit"
                    elif self.db.one("SELECT job_id FROM channel_schedule_occurrences WHERE job_id=? AND status='generated' AND recorded_at LIKE ?",(j["id"],current[:10]+"%")):reason="daily_limit"
                    else:
                        # A savepoint keeps successful draft, occurrence and advance atomic.
                        self.db.execute("SAVEPOINT channel_schedule_generation")
                        try:
                            c=self.c.channel(j["channel_id"]);g,p=self.guard(c)
                            if g!=j["guard_digest"]:raise Problem("REVISION_CONFLICT","定时授权已变化",409)
                            oid=str(uuid5(UUID(j["id"]),scheduled))
                            self.c._generate_draft(c["id"],SimpleNamespace(id=oid,source_id=None,topic=j["topic"],expected_revision=c["revision"],expected_policy_revision=p["revision"]))
                            self.db.execute("RELEASE channel_schedule_generation")
                        except Problem as e:
                            self.db.execute("ROLLBACK TO channel_schedule_generation")
                            self.db.execute("RELEASE channel_schedule_generation")
                            oid=None;reason=e.code
                            disable=reason in ("REVISION_CONFLICT","CHANNEL_DISABLED","CHANNEL_BLOCKED","CHANNEL_SCOPE","NOT_FOUND","INVALID_ARGUMENT")
                    self.db.execute("INSERT INTO channel_schedule_occurrences VALUES(?,?,?,?,?,?)",(j["id"],scheduled,current,"skipped" if reason else "generated",reason,oid))
                due=next_due(j,when) if not disable and j["frequency"]=="daily" else None
                if due and (not j["expires_at"] or due>=j["expires_at"]):due=None
                self.db.execute("UPDATE channel_schedules SET enabled=?,next_due_at=?,expires_at=?,guard_digest=?,revision=revision+1,updated_at=? WHERE id=?",(int(due is not None),due,j["expires_at"] if due else None,j["guard_digest"] if due else None,current,j["id"]))
