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

    def records(self,cid,kind,status,limit,offset):
        self.c.channel(cid)
        tables={
            "events":("inbound_events e LEFT JOIN channel_redactions x ON x.event_id=e.id","e.id AS entry_id,e.id AS record_id,e.received_at AS created_at,CASE WHEN x.event_id IS NULL THEN 'retained' ELSE 'redacted' END AS state,e.source AS action","e.channel_id"),
            "drafts":("outbox o","o.id AS entry_id,o.id AS record_id,o.created_at,o.status AS state,o.platform AS action","o.channel_id"),
            "audit":("channel_audit a","a.id AS entry_id,a.record_id,a.created_at,a.state,a.action","a.channel_id")
        }
        table,fields,scope=tables[kind]
        query=f"SELECT * FROM (SELECT {fields} FROM {table} WHERE {scope}=?)"
        args=[cid]
        if status:
            query+=" WHERE state=?";args.append(status)
        rows=self.db.all(query+" ORDER BY created_at DESC,entry_id DESC LIMIT ? OFFSET ?",(*args,limit+1,offset))
        return {"channel_id":cid,"kind":kind,"status":status,"offset":offset,"limit":limit,"items":rows[:limit],"has_more":len(rows)>limit,"metadata_only":True}

    def candidates(self,cid,days):
        self.c.channel(cid)
        cutoff=(datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days)).isoformat()
        rows=self.db.all("SELECT e.id,e.received_at FROM inbound_events e WHERE e.channel_id=? AND e.received_at<? AND NOT EXISTS(SELECT 1 FROM channel_redactions x WHERE x.event_id=e.id) AND NOT EXISTS(SELECT 1 FROM outbox o WHERE o.source_id=e.id) ORDER BY e.received_at,e.id LIMIT 100",(cid,cutoff))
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
