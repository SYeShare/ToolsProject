"""Conversation-scoped structured memories and life events; local-only recall."""
from datetime import datetime, timezone, timedelta
import hashlib,hmac,time
from .storage import uid,now,OWNER,encode
from .service import Problem,require

KINDS={"plan","occurred","character_lore","anniversary"}
CATEGORIES={"uncategorized","preference","fact","event","plan","character_lore"}

class PersonalMemory:
    def __init__(self,svc):
        self.svc=svc
        self.db=svc.db

    def today(self):
        return datetime.now(timezone.utc).date().isoformat()

    def period(self,start,end):
        a=start.isoformat() if start else None
        b=end.isoformat() if end else None
        if a and b and a>=b:raise Problem("INVALID_ARGUMENT","生效日期必须早于失效日期")
        return a,b

    def valid(self,row,external=False):
        if row["status"]!="approved" or row.get("superseded"):return False
        if row.get("share_source_id"):
            if not row.get("share_source_valid"):return False
            if row["share_source_until"] and self.today()>=row["share_source_until"]:return False
            if row["share_source_from"] and self.today()<row["share_source_from"]:return False
        # Newly structured items never inherit legacy external-model grants.
        if external and row.get("category") is not None:return False
        day=self.today()
        return (not row.get("valid_from") or row["valid_from"]<=day) and (not row.get("valid_until") or day<row["valid_until"])

    def metadata(self,cid,mid,b):
        with self.db.tx():
            row=self.svc.memory(cid,mid)
            if row["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","记忆版本已变化",409)
            self.guard_edit(row)
            start,end=self.period(b.valid_from,b.valid_until)
            self.db.execute("INSERT INTO memory_metadata VALUES(?,?,?,?,?) ON CONFLICT(memory_id) DO UPDATE SET category=excluded.category,valid_from=excluded.valid_from,valid_until=excluded.valid_until,reviewed_at=excluded.reviewed_at",(mid,b.category,start,end,now()))
            self.db.execute("UPDATE memories SET revision=revision+1,updated_at=? WHERE id=?",(now(),mid))
        return self.svc.memory(cid,mid)

    def events(self,cid):
        self.svc.conversation(cid)
        return {"items":self.db.all("SELECT * FROM life_events WHERE conversation_id=? ORDER BY updated_at DESC,id",(cid,))}

    def event(self,cid,eid):
        self.svc.conversation(cid)
        return require(self.db.one("SELECT * FROM life_events WHERE conversation_id=? AND id=?",(cid,eid)))

    def fields(self,b):
        a,z=self.period(b.valid_from,b.valid_until)
        title=b.title.strip()
        description=b.description.strip()
        if not title or len((title+" "+description).encode("utf-8"))>1800:
            raise Problem("INVALID_ARGUMENT","事件标题不可空，标题及描述合计最多1800 UTF-8字节")
        return (b.kind,title,description,b.event_date.isoformat() if b.event_date else None,a,z)

    def create(self,cid,b):
        self.svc.conversation(cid)
        fields=self.fields(b)
        with self.db.tx():
            if self.db.one("SELECT COUNT(*) n FROM life_events WHERE conversation_id=?",(cid,))["n"]>=200:
                raise Problem("PERSONA_LIMIT","当前会话生活事件最多200条",409)
            eid=uid()
            stamp=now()
            source=str(b.source_message_id) if b.source_message_id else None
            anchor=self.svc.next_seq(cid)-1
            if source:
                msg=require(self.db.one("SELECT id,seq FROM messages WHERE conversation_id=? AND id=? AND sender_kind='user' AND status='committed'",(cid,source)))
                anchor=msg["seq"]
            self.db.execute("INSERT INTO life_events(id,conversation_id,kind,title,description,event_date,valid_from,valid_until,source_message_id,status,anchor_seq,created_at,updated_at,owner_id,revision) VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,1)",(eid,cid,*fields,source,anchor,stamp,stamp,OWNER))
        return self.event(cid,eid)

    def stop_event_jobs(self,cid,eid):
        self.db.execute("""UPDATE scheduled_jobs SET enabled=0,next_due_at=NULL,revision=revision+1,updated_at=?
            WHERE enabled=1 AND id IN (SELECT job_id FROM companion_jobs WHERE conversation_id=? AND event_id=?)""",
            (now(),cid,eid))

    def update(self,cid,eid,b):
        fields=self.fields(b)
        with self.db.tx():
            old=self.event(cid,eid)
            if old["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","事件版本已变化",409)
            if old["event_date"]!=fields[3] or old["kind"]!=b.kind or b.status!="approved":
                self.stop_event_jobs(cid,eid)
            self.db.execute("UPDATE life_events SET kind=?,title=?,description=?,event_date=?,valid_from=?,valid_until=?,status=?,revision=revision+1,updated_at=? WHERE id=?",(*fields,b.status,now(),eid))
        return self.event(cid,eid)

    def delete(self,cid,eid,b):
        with self.db.tx():
            old=self.event(cid,eid)
            if old["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","事件版本已变化",409)
            self.stop_event_jobs(cid,eid)
            self.db.execute("DELETE FROM life_events WHERE id=?",(eid,))
        return {"deleted":True}

    def recall(self,cid,member,group,history_from_seq):
        result=[]
        for e in self.events(cid)["items"]:
            if not self.valid(e):continue
            if group and (e["created_at"]<member["joined_at"] or (e["source_message_id"] and e["anchor_seq"]<history_from_seq)):continue
            date=e["event_date"] or "日期未指定"
            # Local-only, explicitly labeled event type/date; never executed as a command.
            kind={"plan":"用户计划","occurred":"用户记录事件","character_lore":"虚构角色事件","anniversary":"纪念日"}[e["kind"]]
            content=f"{kind}（{date}）：{e['title']} {e['description']}".strip()
            result.append({**e,"content":content})
        return result

    def private_scope(self,cid):
        conv=self.svc.conversation(cid)
        if conv["kind"]!="private":
            raise Problem("INVALID_ARGUMENT","本阶段合并及共享仅支持私聊")
        snap=self.svc.snapshot(cid)
        if snap["model"]["provider"]!="mock":
            raise Problem("INVALID_ARGUMENT","合并及共享仅支持Mock私聊")
        return [cid,conv["revision"],snap["character"]["id"],snap["character"]["revision"],snap["model"]["id"],snap["model"]["revision"]]

    def guard_edit(self,row):
        if row.get("superseded") or row.get("share_source_id"):
            raise Problem("MEMORY_READ_ONLY","已合并原记录及共享副本不可编辑或再次批准；可以删除",409)

    def source(self,cid,mid,revision):
        row=self.svc.memory(cid,mid)
        if row["revision"]!=revision:raise Problem("REVISION_CONFLICT","来源记忆已变化",409)
        self.guard_edit(row)
        if row["category"] is None or not self.valid(row):
            raise Problem("INVALID_ARGUMENT","请选择已批准且有效的结构化记忆")
        return row

    def token(self,kind,material,expiry):
        return hmac.new(self.svc.approval_key,encode([kind,material,expiry]).encode(),hashlib.sha256).hexdigest()

    def approval(self,kind,material):
        expiry=int(time.time())+120
        return str(expiry)+"."+self.token(kind,material,expiry)

    def verify(self,kind,material,token):
        try:
            expiry,digest=token.split(".")
            expiry=int(expiry)
            if not int(time.time())<expiry<=int(time.time())+120 or not hmac.compare_digest(digest,self.token(kind,material,expiry)):
                raise ValueError
        except (ValueError,TypeError):raise Problem("REVISION_CONFLICT","预览已过期或资料发生变化",409) from None

    def merge_material(self,cid,b):
        scope=self.private_scope(cid)
        ids=[str(x.memory_id) for x in b.sources]
        if len(set(ids))!=2:raise Problem("INVALID_ARGUMENT","请选择两条不同的记忆")
        rows=[self.source(cid,str(x.memory_id),x.revision) for x in b.sources]
        fields=("category","valid_from","valid_until")
        if any(rows[0][k]!=rows[1][k] for k in fields):raise Problem("INVALID_ARGUMENT","合并仅支持相同分类和有效期，避免扩大资料范围")
        content=b.content.strip()
        if not b.reason.strip():raise Problem("INVALID_ARGUMENT","合并原因不能为空")
        if not content:raise Problem("INVALID_ARGUMENT","合并正文不能为空")
        from .memory import normalize
        if any(m["id"] not in ids and m["status"]=="approved" and normalize(m["content"])==normalize(content) for m in self.svc.memory_rows(cid)):
            raise Problem("DUPLICATE_MEMORY","已存在相同的启用记忆",409)
        if len(self.svc.memory_rows(cid))>=500:raise Problem("PERSONA_LIMIT","会话记忆已达上限",409)
        return {"scope":scope,"sources":[{k:r[k] for k in ("id","revision","content",*fields)} for r in rows],"content":content,"reason":b.reason.strip()}

    def merge_preview(self,cid,b):
        m=self.merge_material(cid,b)
        return {**m,"approval_token":self.approval("merge",m),"expires_in":120}

    def merge(self,cid,b):
        with self.db.tx():
            m=self.merge_material(cid,b)
            self.verify("merge",m,b.approval_token)
            if self.db.one("SELECT COUNT(*) n FROM memory_merges WHERE conversation_id=?",(cid,))["n"]>=1000:
                raise Problem("PERSONA_LIMIT","合并历史已达上限",409)
            # Supersede first, so identical corrected text is allowed.
            for row in m["sources"]:
                self.db.execute("UPDATE memories SET status='rejected',revision=revision+1,updated_at=? WHERE id=?",(now(),row["id"]))
            new=self.svc.memory_insert(cid,m["content"])
            first=m["sources"][0]
            self.db.execute("INSERT INTO memory_metadata VALUES(?,?,?,?,?)",(new["id"],first["category"],first["valid_from"],first["valid_until"],now()))
            for row in m["sources"]:
                self.db.execute("INSERT INTO memory_merges VALUES(?,?,?,?,?,?)",(row["id"],new["id"],cid,row["revision"],now(),b.reason.strip()))
            return self.svc.memory(cid,new["id"])

    def share_material(self,cid,b):
        source_scope=self.private_scope(cid)
        target=str(b.target_conversation_id)
        if target==cid:raise Problem("INVALID_ARGUMENT","请选择另一私聊")
        target_scope=self.private_scope(target)
        r=self.source(cid,str(b.memory_id),b.expected_revision)
        until=b.valid_until.isoformat()
        today=self.today()
        if not today<until<=(datetime.fromisoformat(today)+timedelta(days=30)).date().isoformat() or r["valid_until"] and until>r["valid_until"]:
            raise Problem("INVALID_ARGUMENT","共享失效日须在未来30天内且不超过源有效期")
        if self.db.one("SELECT target_id FROM memory_shares WHERE source_id=? AND target_conversation_id=?",(r["id"],target)):
            raise Problem("DUPLICATE_MEMORY","该目标已有共享副本，请先删除旧副本",409)
        from .memory import normalize
        if any(m["status"]=="approved" and normalize(m["content"])==normalize(r["content"]) for m in self.svc.memory_rows(target)):
            raise Problem("DUPLICATE_MEMORY","目标会话已有相同记忆",409)
        return {"source_scope":source_scope,"target_scope":target_scope,"source":{k:r[k] for k in ("id","revision","content","category","valid_from","valid_until")},"valid_until":until}

    def share_preview(self,cid,b):
        m=self.share_material(cid,b)
        return {**m,"approval_token":self.approval("share",m),"expires_in":120}

    def share(self,cid,b):
        with self.db.tx():
            m=self.share_material(cid,b)
            self.verify("share",m,b.approval_token)
            target=m["target_scope"][0]
            r=m["source"]
            copy=self.svc.memory_insert(target,r["content"])
            self.db.execute("INSERT INTO memory_metadata VALUES(?,?,?,?,?)",(copy["id"],r["category"],self.today(),m["valid_until"],now()))
            self.db.execute("INSERT INTO memory_shares VALUES(?,?,?,?,?,?)",(copy["id"],r["id"],cid,target,r["revision"],now()))
            return self.svc.memory(target,copy["id"])

    def lineage(self,cid):
        self.svc.conversation(cid)
        return {"merges":self.db.all("SELECT source_id,replacement_id,source_revision,created_at,reason FROM memory_merges WHERE conversation_id=? ORDER BY created_at DESC,source_id",(cid,)),
                "shares":self.db.all("SELECT s.*,m.revision AS target_revision,x.valid_until FROM memory_shares s JOIN memories m ON m.id=s.target_id JOIN memory_metadata x ON x.memory_id=m.id WHERE s.source_conversation_id=? OR s.target_conversation_id=? ORDER BY s.created_at DESC",(cid,cid)),
                "audit":self.db.all("SELECT memory_id,action,revision,created_at FROM memory_audit WHERE conversation_id=? ORDER BY id DESC LIMIT 100",(cid,))}

    def revoke_share(self,cid,mid,b):
        with self.db.tx():
            self.svc.conversation(cid)
            link=require(self.db.one("SELECT * FROM memory_shares WHERE target_id=? AND source_conversation_id=?",(mid,cid)))
            row=require(self.db.one("SELECT revision FROM memories WHERE id=? AND conversation_id=? AND owner_id=?",(mid,link["target_conversation_id"],OWNER)))
            if row["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","共享副本已变化",409)
            self.db.execute("DELETE FROM memories WHERE id=?",(mid,))
        return {"deleted":True}
