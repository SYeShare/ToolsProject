import asyncio
import sqlite3
from datetime import datetime, date, time, timedelta, timezone
from .storage import OWNER, uid
from .service import Problem, require

UTC=timezone.utc
MAX_JOBS=50
GLOBAL_DAILY=10
ROLE_DAILY=3

def stamp(dt):
    return dt.astimezone(UTC).isoformat(timespec="microseconds")

def parse(value):
    return datetime.fromisoformat(value)

def next_due(job,after):
    tz=timezone(timedelta(minutes=job["offset_minutes"]))
    local=after.astimezone(tz)
    clock=time.fromisoformat(job["clock"])
    day=date.fromisoformat(job["local_date"]) if job["frequency"]=="once" else local.date()
    candidate=datetime.combine(day,clock,tz)
    if candidate<=local:
        if job["frequency"]=="once":
            return None
        candidate+=timedelta(days=1)
    return stamp(candidate)

def quiet(job,when):
    local=when.astimezone(timezone(timedelta(minutes=job["offset_minutes"]))).strftime("%H:%M")
    start,end=job["quiet_start"],job["quiet_end"]
    return start!=end and (start<=local<end if start<end else local>=start or local<end)

class Scheduler:
    def __init__(self,svc,clock=None):
        self.svc=svc
        self.db=svc.db
        self.clock=clock or (lambda:datetime.now(UTC))
        self.task=None

    def role(self,cid):
        if self.svc.conversation(cid)["kind"]!="private":
            raise Problem("INVALID_ARGUMENT","定时文本仅支持私聊")
        members=self.svc.members(cid)
        if len(members)!=1:
            raise Problem("INVALID_ARGUMENT","私聊成员不可用")
        role=self.svc.character(members[0]["character_id"])
        if not role["enabled"] or role["archived_at"]:
            raise Problem("INVALID_ARGUMENT","角色不可用")
        return role

    def get(self,jid):
        return require(self.db.one("SELECT * FROM scheduled_jobs WHERE id=? AND owner_id=? AND archived_at IS NULL",(jid,OWNER)))

    def list(self):
        return {"items":self.db.all("SELECT * FROM scheduled_jobs WHERE owner_id=? AND archived_at IS NULL ORDER BY created_at DESC,id",(OWNER,)),
                "history":self.db.all("SELECT o.* FROM scheduled_occurrences o JOIN scheduled_jobs j ON j.id=o.job_id WHERE j.owner_id=? ORDER BY o.recorded_at DESC,o.rowid DESC LIMIT 100",(OWNER,)),
                "global_daily_limit":GLOBAL_DAILY,"role_daily_limit":ROLE_DAILY}

    def save(self,jid,config,revision=None):
        if self.svc.closing or self.svc.storage_fault:
            raise Problem("STORAGE_ERROR","任务调度不可用",503)
        with self.db.tx():
            existing=self.db.one("SELECT * FROM scheduled_jobs WHERE id=? AND owner_id=?",(jid,OWNER))
            if revision is None and existing:
                if existing["archived_at"] or any(existing[k]!=v for k,v in config.items()):
                    raise Problem("IDEMPOTENCY_CONFLICT","任务ID已使用",409)
                return existing
            if revision is not None:
                old=self.get(jid)
                if old["revision"]!=revision:
                    raise Problem("REVISION_CONFLICT","任务已变化，请刷新",409)
            elif self.db.one("SELECT COUNT(*) n FROM scheduled_jobs WHERE owner_id=? AND archived_at IS NULL",(OWNER,))["n"]>=MAX_JOBS:
                raise Problem("INVALID_ARGUMENT","最多50个任务")
            role=self.role(config["conversation_id"]) if config["enabled"] or revision is None else None
            if role is None and config["conversation_id"]!=old["conversation_id"]:
                role=self.role(config["conversation_id"])
            rid=role["id"] if role else old["character_id"]
            due=next_due(config,self.clock()) if config["enabled"] else None
            if config["enabled"] and due is None:
                raise Problem("INVALID_ARGUMENT","单次任务时间必须在未来")
            values={**config,"character_id":rid,"next_due_at":due,"updated_at":stamp(self.clock())}
            if revision is None:
                values.update(id=jid,owner_id=OWNER,revision=1,created_at=values["updated_at"])
                self.db.execute("INSERT INTO scheduled_jobs("+",".join(values)+") VALUES("+",".join("?" for _ in values)+")",tuple(values.values()))
            else:
                self.db.execute("UPDATE scheduled_jobs SET "+",".join(k+"=?" for k in values)+",revision=revision+1 WHERE id=?",(*values.values(),jid))
            return self.get(jid)

    def remove(self,jid,revision):
        if self.svc.closing or self.svc.storage_fault:
            raise Problem("STORAGE_ERROR","任务调度不可用",503)
        with self.db.tx():
            row=self.get(jid)
            if row["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","任务已变化，请刷新",409)
            self.db.execute("UPDATE scheduled_jobs SET archived_at=?,enabled=0,next_due_at=NULL,revision=revision+1 WHERE id=?",(stamp(self.clock()),jid))
        return {"deleted":True}

    def tick(self,startup=False):
        when=self.clock()
        current=stamp(when)
        due=self.db.all("SELECT id FROM scheduled_jobs WHERE owner_id=? AND enabled=1 AND archived_at IS NULL AND next_due_at<=? ORDER BY next_due_at,id",(OWNER,current))
        for item in due:
            with self.db.tx():
                job=self.get(item["id"])
                scheduled=job["next_due_at"]
                if not job["enabled"] or not scheduled or scheduled>current:
                    continue
                # One record summarizes missed occurrences; never replay backlog.
                if self.db.one("SELECT job_id FROM scheduled_occurrences WHERE job_id=? AND scheduled_at=?",(job["id"],scheduled)):
                    self.advance(job,when)
                    continue
                reason=None
                role=None
                if startup or (when-parse(scheduled)).total_seconds()>60:
                    reason="expired"
                elif self.svc.paused or self.svc.closing or self.svc.storage_fault:
                    reason="paused"
                elif quiet(job,parse(scheduled)) or quiet(job,when):
                    reason="quiet"
                else:
                    try:
                        role=self.role(job["conversation_id"])
                        if role["id"]!=job["character_id"]:
                            reason="role_unavailable"
                    except Problem:
                        reason="role_unavailable"
                    if reason is None and self.db.one("SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','cancel_requested')",(job["conversation_id"],)):
                        reason="busy"
                    if reason is None:
                        day=current[:10]+"%"
                        count=self.db.one("SELECT COUNT(*) n FROM scheduled_occurrences WHERE status='sent' AND recorded_at LIKE ?",(day,))["n"]
                        per_role=self.db.one("SELECT COUNT(*) n FROM scheduled_occurrences WHERE status='sent' AND character_id=? AND recorded_at LIKE ?",(job["character_id"],day))["n"]
                        per_job=self.db.one("SELECT COUNT(*) n FROM scheduled_occurrences WHERE status='sent' AND job_id=? AND recorded_at LIKE ?",(job["id"],day))["n"]
                        if count>=GLOBAL_DAILY or per_role>=ROLE_DAILY or per_job>=1:
                            reason="daily_limit"
                mid=None
                if reason is None:
                    mid=uid()
                    cid=job["conversation_id"]
                    self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",(mid,cid,self.svc.next_seq(cid),"character",role["id"],role["name"],job["content"],"committed",None,None,current))
                self.db.execute("INSERT INTO scheduled_occurrences(job_id,scheduled_at,recorded_at,character_id,conversation_id,title,status,reason,message_id) VALUES(?,?,?,?,?,?,?,?,?)",
                                (job["id"],scheduled,current,job["character_id"],job["conversation_id"],job["title"],"skipped" if reason else "sent",reason,mid))
                self.advance(job,when)

    def advance(self,job,when):
        due=next_due(job,when) if job["frequency"]=="daily" else None
        self.db.execute("UPDATE scheduled_jobs SET next_due_at=?,enabled=?,revision=revision+1,updated_at=? WHERE id=?",
                        (due,int(due is not None),stamp(when),job["id"]))

    async def loop(self):
        try:
            while not self.svc.closing and not self.svc.storage_fault:
                await asyncio.sleep(2)
                if not self.svc.closing and not self.svc.storage_fault:
                    self.tick()
        except sqlite3.Error:
            self.svc.storage_fault=True
        except Exception:
            # Fail closed; avoid silently continuing after invariant violation.
            self.svc.storage_fault=True

    def start(self):
        self.tick(startup=True)
        self.task=asyncio.create_task(self.loop())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
            self.task=None
