"""Conversation-scoped structured memories and life events; local-only recall."""
from datetime import datetime, timezone
from .storage import uid,now,OWNER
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
        if row["status"]!="approved":return False
        # Newly structured items never inherit legacy external-model grants.
        if external and row.get("category") is not None:return False
        day=self.today()
        return (not row.get("valid_from") or row["valid_from"]<=day) and (not row.get("valid_until") or day<row["valid_until"])

    def metadata(self,cid,mid,b):
        with self.db.tx():
            row=self.svc.memory(cid,mid)
            if row["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","记忆版本已变化",409)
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

    def update(self,cid,eid,b):
        fields=self.fields(b)
        with self.db.tx():
            old=self.event(cid,eid)
            if old["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","事件版本已变化",409)
            self.db.execute("UPDATE life_events SET kind=?,title=?,description=?,event_date=?,valid_from=?,valid_until=?,status=?,revision=revision+1,updated_at=? WHERE id=?",(*fields,b.status,now(),eid))
        return self.event(cid,eid)

    def delete(self,cid,eid,b):
        with self.db.tx():
            old=self.event(cid,eid)
            if old["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","事件版本已变化",409)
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
