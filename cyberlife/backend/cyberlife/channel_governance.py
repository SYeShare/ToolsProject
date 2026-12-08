"""Local channel metadata and explicit logical redaction. No external requests."""
import hashlib
import hmac
import time
from datetime import datetime,timedelta,timezone
from .storage import encode,now
from .service import Problem

class ChannelGovernance:
    def __init__(self,channels):
        self.c=channels
        self.db=channels.db
        self.clock=lambda:datetime.now(timezone.utc)

    def records(self,cid,kind,status,limit,offset):
        self.c.channel(cid)
        tables={
            "events":("inbound_events e LEFT JOIN channel_redactions x ON x.event_id=e.id","e.id AS entry_id,e.id AS record_id,e.received_at AS created_at,CASE WHEN x.event_id IS NULL THEN 'retained' ELSE 'redacted' END AS state,e.source AS action","e.channel_id"),
            "drafts":("outbox o LEFT JOIN channel_draft_redactions x ON x.outbox_id=o.id","o.id AS entry_id,o.id AS record_id,o.created_at,CASE WHEN x.outbox_id IS NULL THEN o.status ELSE 'redacted' END AS state,o.platform AS action","o.channel_id"),
            "audit":("channel_audit a","a.id AS entry_id,a.record_id,a.created_at,a.state,a.action","a.channel_id")
        }
        table,fields,scope=tables[kind]
        query=f"SELECT * FROM (SELECT {fields} FROM {table} WHERE {scope}=?)"
        args=[cid]
        if status:
            query+=" WHERE state=?";args.append(status)
        rows=self.db.all(query+" ORDER BY created_at DESC,entry_id DESC LIMIT ? OFFSET ?",(*args,limit+1,offset))
        return {"channel_id":cid,"kind":kind,"status":status,"offset":offset,"limit":limit,"items":rows[:limit],"has_more":len(rows)>limit,"metadata_only":True}

    def candidates(self,cid,days,when=None):
        self.c.channel(cid)
        cutoff=((when or datetime.now(timezone.utc)).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days)).isoformat()
        rows=self.db.all("SELECT e.id,e.received_at FROM inbound_events e WHERE e.channel_id=? AND e.received_at<? AND NOT EXISTS(SELECT 1 FROM channel_redactions x WHERE x.event_id=e.id) AND NOT EXISTS(SELECT 1 FROM outbox o WHERE o.source_id=e.id AND NOT EXISTS(SELECT 1 FROM channel_draft_redactions d WHERE d.outbox_id=o.id)) ORDER BY e.received_at,e.id LIMIT 100",(cid,cutoff))
        return rows

    def signature(self,cid,days,rows,expiry):
        return hmac.new(self.c.svc.approval_key,encode(["channel_redaction",cid,days,rows,expiry]).encode(),hashlib.sha256).hexdigest()

    def preview(self,cid,days):
        rows=self.candidates(cid,days)
        expiry=int(time.time())+120
        return {"items":rows,"count":len(rows),"retention_days":days,"approval_token":str(expiry)+"."+self.signature(cid,days,rows,expiry),"expires_at":expiry}

    def redact(self,cid,body):
        if self.c.svc.closing or self.c.svc.storage_fault:raise Problem("STORAGE_ERROR","渠道不可用",503)
        if self.c.models.active:raise Problem("CHANNEL_LIMIT","模型草稿生成期间不能清理收件",409)
        with self.db.tx():
            rows=self.candidates(cid,body.retention_days)
            try:
                expiry,mac=body.approval_token.split(".")
                expiry=int(expiry)
                if not int(time.time())<expiry<=int(time.time())+120 or not hmac.compare_digest(mac,self.signature(cid,body.retention_days,rows,expiry)):raise ValueError
            except (ValueError,TypeError):raise Problem("REVISION_CONFLICT","清理预览已变化或过期，请重新预览",409) from None
            for row in rows:
                self.db.execute("UPDATE inbound_events SET content='',actor_id='' WHERE id=?",(row["id"],))
                self.db.execute("INSERT INTO channel_redactions VALUES(?,?)",(row["id"],now()))
        return {"redacted":len(rows),"logical_only":True}

    def retention(self,cid):
        self.c.channel(cid)
        return self.db.one("SELECT * FROM channel_retention WHERE channel_id=?",(cid,)) or {"channel_id":cid,"days":30,"enabled":0,"expires_at":None,"last_run_day":None,"revision":0}

    def save_retention(self,cid,b):
        if self.c.svc.closing or self.c.svc.storage_fault:raise Problem("STORAGE_ERROR","渠道不可用",503)
        if b.enabled:self.c.check()
        with self.db.tx():
            p=self.retention(cid)
            if p["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","保留策略已变化",409)
            if b.enabled and b.days<30:raise Problem("INVALID_ARGUMENT","自动脱敏至少保留30天")
            expiry=(self.clock()+timedelta(days=7)).isoformat() if b.enabled else None
            self.db.execute("INSERT INTO channel_retention VALUES(?,?,?,?,NULL,1) ON CONFLICT(channel_id) DO UPDATE SET days=excluded.days,enabled=excluded.enabled,expires_at=excluded.expires_at,revision=channel_retention.revision+1",(cid,b.days,int(b.enabled),expiry))
        return self.retention(cid)

    def draft_candidates(self,cid,days,when=None):
        self.c.channel(cid)
        cutoff=((when or datetime.now(timezone.utc)).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days)).isoformat()
        return self.db.all("SELECT o.id,o.updated_at,o.revision,o.status,s.revision AS submission_revision FROM outbox o LEFT JOIN bilibili_submissions s ON s.outbox_id=o.id WHERE o.channel_id=? AND o.updated_at<? AND o.status IN ('rejected','sent','failed','confirmed_sent','confirmed_failed','manual_done') AND NOT EXISTS(SELECT 1 FROM channel_draft_redactions x WHERE x.outbox_id=o.id) AND (s.outbox_id IS NULL OR (s.state IN ('published','rejected') AND s.updated_at<?)) ORDER BY o.updated_at,o.id LIMIT 100",(cid,cutoff,cutoff))

    def draft_preview(self,cid,days):
        rows=self.draft_candidates(cid,days)
        expiry=int(time.time())+120
        return {"items":rows,"count":len(rows),"retention_days":days,"approval_token":str(expiry)+"."+self.draft_signature(cid,days,rows,expiry),"expires_at":expiry}

    def draft_signature(self,cid,days,rows,expiry):
        return hmac.new(self.c.svc.approval_key,encode(["draft_redaction",cid,days,rows,expiry]).encode(),hashlib.sha256).hexdigest()

    def apply_drafts(self,rows):
        for row in rows:
            oid=row["id"]
            self.db.execute("UPDATE outbox SET title='',content='',resolution_note=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE id=?",(now(),oid))
            self.db.execute("UPDATE bilibili_article_params SET summary=?,tags='' WHERE outbox_id=?",("■"*200,oid))
            self.db.execute("UPDATE bilibili_submissions SET note='[已脱敏]',revision=revision+1,updated_at=? WHERE outbox_id=?",(now(),oid))
            self.db.execute("INSERT INTO channel_draft_redactions VALUES(?,?)",(oid,now()))

    def redact_drafts(self,cid,b):
        if self.c.svc.closing or self.c.svc.storage_fault:raise Problem("STORAGE_ERROR","渠道不可用",503)
        if self.c.models.active:raise Problem("CHANNEL_LIMIT","模型草稿生成期间不能清理",409)
        with self.db.tx():
            rows=self.draft_candidates(cid,b.retention_days)
            try:
                expiry,mac=b.approval_token.split(".");expiry=int(expiry)
                if not int(time.time())<expiry<=int(time.time())+120 or not hmac.compare_digest(mac,self.draft_signature(cid,b.retention_days,rows,expiry)):raise ValueError
            except (ValueError,TypeError):raise Problem("REVISION_CONFLICT","草稿清理预览已变化或过期",409) from None
            self.apply_drafts(rows)
        return {"redacted":len(rows),"logical_only":True}

    def tick(self,when,revoke_only=False):
        if self.c.svc.paused or self.c.svc.closing or self.c.svc.storage_fault or self.c.models.active:return
        when=when.astimezone(timezone.utc)
        current=when.isoformat();day=current[:10]
        latest=(when+timedelta(days=7)).isoformat()
        condition="(expires_at<=? OR expires_at>?)" if revoke_only else "(expires_at<=? OR expires_at>? OR last_run_day IS NULL OR last_run_day<?)"
        p=self.db.one("SELECT * FROM channel_retention WHERE enabled=1 AND "+condition+" ORDER BY channel_id LIMIT 1",(current,latest) if revoke_only else (current,latest,day))
        if not p:return
        cid=p["channel_id"]
        with self.db.tx():
            if p["expires_at"]<=current or p["expires_at"]>latest:
                self.db.execute("UPDATE channel_retention SET enabled=0,expires_at=NULL,revision=revision+1 WHERE channel_id=?",(cid,))
                return
            self.apply_drafts(self.draft_candidates(cid,p["days"],when))
            for row in self.candidates(cid,p["days"],when):
                self.db.execute("UPDATE inbound_events SET content='',actor_id='' WHERE id=?",(row["id"],))
                self.db.execute("INSERT INTO channel_redactions VALUES(?,?)",(row["id"],now()))
            self.db.execute("UPDATE channel_retention SET last_run_day=? WHERE channel_id=?",(day,cid))
