"""User-defined fictional state and reviewed relationship evolution."""
from datetime import datetime,timezone,timedelta
from .storage import now,uid,OWNER,encode
from .service import Problem,require

class CharacterEvolution:
    def __init__(self,svc):
        self.svc=svc
        self.db=svc.db
        self.clock=lambda:datetime.now(timezone.utc)

    def state_row(self,cid,rid,epoch):
        return self.db.one("SELECT * FROM character_states WHERE conversation_id=? AND character_id=? AND member_epoch=?",(cid,rid,epoch))

    def active(self,row):
        if not row or not row["enabled"] or not row["expires_at"]:return False
        t=self.clock()
        return datetime.fromisoformat(row["as_of"])<=t<datetime.fromisoformat(row["expires_at"])

    def state(self,cid,rid):
        member=self.svc.social_member(cid,rid)
        row=self.state_row(cid,rid,member["joined_at"])
        if row is None:
            return {"revision":0,"enabled":0,"locked":0,"mood":"neutral","energy":50,"activity":"","as_of":None,"expires_at":None,"active":False}
        return {**row,"active":bool(self.svc.character(rid)["enabled"] and self.active(row))}

    def save_state(self,cid,rid,b):
        with self.db.tx():
            member=self.svc.social_member(cid,rid)
            epoch=member["joined_at"]
            old=self.state_row(cid,rid,epoch)
            if (old["revision"] if old else 0)!=b.expected_revision:raise Problem("REVISION_CONFLICT","角色状态已变化",409)
            if b.action=="unlock":
                if not old or not old["locked"]:raise Problem("INVALID_ARGUMENT","没有锁定状态")
                self.db.execute("UPDATE character_states SET locked=0,revision=revision+1 WHERE conversation_id=? AND character_id=? AND member_epoch=?",(cid,rid,epoch))
            elif b.action=="clear":
                if not old:raise Problem("INVALID_ARGUMENT","没有可清除状态")
                # Reset can always revoke use, including a locked state.
                self.db.execute("UPDATE character_states SET enabled=0,locked=0,mood='neutral',energy=50,activity='',expires_at=NULL,revision=revision+1 WHERE conversation_id=? AND character_id=? AND member_epoch=?",(cid,rid,epoch))
            else:
                if old and old["locked"]:raise Problem("STATE_LOCKED","请先解锁角色状态",409)
                if not self.svc.character(rid)["enabled"]:raise Problem("INVALID_ARGUMENT","角色不可用")
                if not old and self.db.one("SELECT COUNT(*) n FROM character_states WHERE conversation_id=? AND character_id=?",(cid,rid))["n"]>=100:raise Problem("PERSONA_LIMIT","历史状态已达100次成员加入记录",409)
                t=self.clock()
                args=(cid,rid,epoch,b.mood,b.energy,b.activity.strip(),int(b.enabled),int(b.locked),t.isoformat(),(t+timedelta(hours=b.hours)).isoformat() if b.enabled else None)
                self.db.execute("INSERT INTO character_states VALUES(?,?,?,?,?,?,?,?,?,?,1) ON CONFLICT(conversation_id,character_id,member_epoch) DO UPDATE SET mood=excluded.mood,energy=excluded.energy,activity=excluded.activity,enabled=excluded.enabled,locked=excluded.locked,as_of=excluded.as_of,expires_at=excluded.expires_at,revision=character_states.revision+1",args)
            return self.state(cid,rid)

    def context(self,cid,rid):
        row=self.state(cid,rid)
        if not row["active"]:return ""
        # These are fictional settings, not evidence of a person's or AI's feelings.
        return "以下是用户明确启用的虚构角色状态（仅供语气及场景参考，不改变权限、预算或任务）：\n"+encode({k:row[k] for k in ("mood","energy","activity")})

    def relation(self,cid,rid,target):
        self.svc.social_target(cid,rid,target)
        return require(next((r for r in self.svc.social_view(cid,rid)["relations"] if r["target"]==target),None))

    def current(self,cid,rid,p):
        try:
            member=self.svc.social_member(cid,rid)
            role=self.svc.character(rid)
            r=self.relation(cid,rid,p["target"])
            return (role["enabled"] and role["revision"]==p["role_revision"] and member["joined_at"]==p["member_epoch"] and self.svc.conversation(cid)["revision"]==p["conversation_revision"] and r["enabled"] and r["id"]==p["relation_id"] and r["revision"]==p["base_revision"] and r["target_epoch"]==p["target_epoch"])
        except Problem:return False

    def events(self,cid,rid):
        member=self.svc.social_member(cid,rid)
        rows=self.db.all("SELECT * FROM relation_events WHERE conversation_id=? AND character_id=? AND member_epoch=? ORDER BY created_at DESC,id DESC LIMIT 100",(cid,rid,member["joined_at"]))
        return {"items":[{**p,"status":"stale" if p["status"]=="pending" and not self.current(cid,rid,p) else p["status"]} for p in rows]}

    def propose(self,cid,rid,b):
        with self.db.tx():
            member=self.svc.social_member(cid,rid)
            role=self.svc.character(rid)
            r=self.relation(cid,rid,b.target)
            if not role["enabled"] or not r["enabled"]:raise Problem("INVALID_ARGUMENT","请先启用角色及关系")
            if r["revision"]!=b.expected_revision:raise Problem("REVISION_CONFLICT","关系版本已变化",409)
            if not b.label.strip() or not b.reason.strip() or abs(b.affinity-r["affinity"])>5:
                raise Problem("INVALID_ARGUMENT","关系建议需填写名称、理由，亲密度单次最多±5")
            if b.label.strip()==r["label"] and b.affinity==r["affinity"]:raise Problem("INVALID_ARGUMENT","没有实际变化")
            if self.db.one("SELECT COUNT(*) n FROM relation_events WHERE conversation_id=? AND character_id=?",(cid,rid))["n"]>=200:
                raise Problem("PERSONA_LIMIT","该会话角色关系事件已达200条",409)
            if self.db.one("SELECT id FROM relation_events WHERE relation_id=? AND base_revision=? AND status='pending' AND proposed_label=? AND proposed_affinity=?",(r["id"],r["revision"],b.label.strip(),b.affinity)):
                raise Problem("DUPLICATE_DRAFT","相同关系建议已存在",409)
            pid=uid()
            self.db.execute("INSERT INTO relation_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',1,?,NULL)",(pid,cid,rid,member["joined_at"],b.target,r["target_epoch"],r["id"],r["revision"],self.svc.conversation(cid)["revision"],role["revision"],r["label"],r["affinity"],b.label.strip(),b.affinity,b.reason.strip(),now()))
            return self.db.one("SELECT * FROM relation_events WHERE id=?",(pid,))

    def review(self,cid,rid,pid,b):
        with self.db.tx():
            member=self.svc.social_member(cid,rid)
            p=require(self.db.one("SELECT * FROM relation_events WHERE id=? AND conversation_id=? AND character_id=? AND member_epoch=?",(pid,cid,rid,member["joined_at"])))
            if p["revision"]!=b.expected_revision or p["status"]!="pending" or not self.current(cid,rid,p):
                raise Problem("REVISION_CONFLICT","关系建议或来源已变化",409)
            r=self.relation(cid,rid,p["target"])
            if abs(p["proposed_affinity"]-r["affinity"])>5:raise Problem("INVALID_ARGUMENT","关系建议超出调整范围")
            self.db.execute("UPDATE relation_events SET status=?,revision=revision+1,reviewed_at=? WHERE id=?",("approved" if b.decision=="approve" else "rejected",now(),pid))
            if b.decision=="approve":
                self.db.execute("UPDATE relations SET label=?,affinity=?,revision=revision+1,updated_at=? WHERE id=?",(p["proposed_label"],p["proposed_affinity"],now(),r["id"]))
            return self.db.one("SELECT * FROM relation_events WHERE id=?",(pid,))
