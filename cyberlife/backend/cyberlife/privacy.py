"""Local conversation privacy management; explicit bounded portable data."""
import hashlib,hmac,time
from datetime import date
from .storage import OWNER,now,uid,encode
from .service import Problem,require
from .memory import normalize

class Privacy:
    def __init__(self,svc):
        self.svc=svc
        self.db=svc.db

    def busy(self,cid):
        if self.svc.closing or self.svc.storage_fault:raise Problem("STORAGE_ERROR","当前不可修改资料",503)
        if self.db.one("SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','cancel_requested')",(cid,)):
            raise Problem("RUN_BUSY","请先停止本会话运行",409)

    def inventory(self,cid,sections):
        conv=self.svc.conversation(cid)
        if not sections or len(set(sections))!=len(sections):raise Problem("INVALID_ARGUMENT","请选择不同的资料范围")
        data={}
        if "memories" in sections:
            data["memories"]=self.svc.memory_rows(cid)
            data["merges"]=self.db.all("SELECT * FROM memory_merges WHERE conversation_id=? ORDER BY source_id",(cid,))
            data["outgoing_copies"]=self.db.all("SELECT s.*,m.revision AS target_revision FROM memory_shares s JOIN memories m ON m.id=s.target_id WHERE s.source_conversation_id=? ORDER BY s.target_id",(cid,))
        if "events" in sections:data["events"]=self.db.all("SELECT * FROM life_events WHERE conversation_id=? ORDER BY id",(cid,))
        if "social" in sections:
            for table in ("relations","diaries","character_states","relation_events"):
                data[table]=self.db.all(f"SELECT * FROM {table} WHERE conversation_id=? ORDER BY rowid",(cid,))
        return conv,data

    def export(self,cid,sections):
        conv,data=self.inventory(cid,sections)
        # Explicit allowlists; no model config, credentials, messages, approvals or channel content.
        fields={"memories":("id","content","status","category","valid_from","valid_until","source_message_id","revision","superseded","share_source_id"),
                "events":("id","kind","title","description","event_date","valid_from","valid_until","status","source_message_id","revision"),
                "relations":("id","character_id","target","label","affinity","note","enabled","revision"),
                "diaries":("id","character_id","title","content","status","revision"),
                "character_states":("character_id","mood","energy","activity","as_of","expires_at","revision"),
                "relation_events":("id","character_id","target","previous_label","previous_affinity","proposed_label","proposed_affinity","reason","status","revision"),
                "merges":("source_id","replacement_id","source_revision","reason"),
                "outgoing_copies":("source_id","target_id","target_conversation_id","source_revision")}
        result={"format":"cyberlife-personal-data-v1","exported_at":now(),"conversation":{"id":cid,"title":conv["title"],"kind":conv["kind"]},"sections":{k:[{f:r.get(f) for f in fields[k]} for r in v] for k,v in data.items()},"notice":"本地资料快照，不含聊天正文、模型配置、凭据、授权、媒体及渠道。导入仅支持手工选择记忆/事件，待审核。"}
        if len(encode(result).encode())>2*1024*1024:raise Problem("PERSONA_LIMIT","导出超过2MiB，请缩小范围",409)
        return result

    def revoke(self,cid):
        stamp=now()
        # Revision increment invalidates previous exact previews and group/role plans.
        self.db.execute("UPDATE conversations SET revision=revision+1 WHERE id=?",(cid,))
        self.db.execute("INSERT INTO conversation_memory_policies VALUES(?,'off',1,NULL,?) ON CONFLICT(conversation_id) DO UPDATE SET mode='off',grant_json=NULL,revision=conversation_memory_policies.revision+1,updated_at=excluded.updated_at",(cid,stamp))
        self.db.execute("INSERT INTO info_policies VALUES(?,'off',1,NULL,NULL) ON CONFLICT(conversation_id) DO UPDATE SET mode='off',guard=NULL,expires_at=NULL,revision=info_policies.revision+1",(cid,))
        self.db.execute("UPDATE scheduled_jobs SET enabled=0,next_due_at=NULL,approval_json=NULL,revision=revision+1,updated_at=? WHERE conversation_id=? AND (enabled=1 OR approval_json IS NOT NULL)",(stamp,cid))
        self.db.execute("UPDATE companion_policies SET enabled=0,issued_at=NULL,expires_at=NULL,guard_json=NULL,revision=revision+1 WHERE conversation_id=? AND enabled=1",(cid,))
        self.db.execute("UPDATE character_states SET enabled=0,locked=0,expires_at=NULL,revision=revision+1 WHERE conversation_id=? AND (enabled=1 OR locked=1)",(cid,))
        self.db.execute("UPDATE memories SET status='rejected',revision=revision+1,updated_at=? WHERE status='approved' AND id IN (SELECT target_id FROM memory_shares WHERE source_conversation_id=? OR target_conversation_id=?)",(stamp,cid,cid))

    def grant_snapshot(self,cid):
        return {"memory":self.db.one("SELECT * FROM conversation_memory_policies WHERE conversation_id=?",(cid,)),
                "info":self.db.one("SELECT * FROM info_policies WHERE conversation_id=?",(cid,)),
                "jobs":self.db.all("SELECT id,revision,enabled FROM scheduled_jobs WHERE conversation_id=? ORDER BY id",(cid,)),
                "companion":self.db.one("SELECT * FROM companion_policies WHERE conversation_id=?",(cid,)),
                "states":self.db.all("SELECT character_id,member_epoch,revision FROM character_states WHERE conversation_id=? ORDER BY character_id,member_epoch",(cid,)),
                "shares":self.db.all("SELECT s.*,m.revision AS target_revision FROM memory_shares s JOIN memories m ON m.id=s.target_id WHERE s.source_conversation_id=? OR s.target_conversation_id=? ORDER BY s.target_id",(cid,cid))}

    def digest(self,cid,action,body,data,expiry):
        return hmac.new(self.svc.approval_key,encode(["privacy",cid,action,body,data,expiry]).encode(),hashlib.sha256).hexdigest()

    def sign(self,cid,action,body,data):
        expiry=int(time.time())+120
        return str(expiry)+"."+self.digest(cid,action,body,data,expiry)

    def verify(self,cid,action,body,data,token):
        try:
            expiry,digest=token.split(".");expiry=int(expiry)
            if not int(time.time())<expiry<=int(time.time())+120 or not hmac.compare_digest(digest,self.digest(cid,action,body,data,expiry)):raise ValueError
        except (TypeError,ValueError):raise Problem("REVISION_CONFLICT","资料或授权已变化，请重新预览",409) from None

    def material(self,cid,b):
        self.busy(cid)
        conv=self.svc.conversation(cid)
        if b["expected_revision"]!=conv["revision"]:raise Problem("REVISION_CONFLICT","会话已变化",409)
        if b["action"]=="delete":
            _,data=self.inventory(cid,b["sections"])
        else:
            if b["sections"]:raise Problem("INVALID_ARGUMENT","撤权不删除资料")
            data={}
        grants=self.grant_snapshot(cid)
        affected=set(x["target_conversation_id"] for x in grants["shares"] if x["source_conversation_id"]==cid)
        for target in affected:self.busy(target)
        return {"data":data,"grants":grants,"revision":conv["revision"]}

    def preview(self,cid,b):
        m=self.material(cid,b)
        return {"counts":{k:len(v) for k,v in m["data"].items()},"jobs":sum(x["enabled"] for x in m["grants"]["jobs"]),"shared_copies":len(m["grants"]["shares"]),"approval_token":self.sign(cid,"mutate",b,m),"expires_in":120,"preserved":["聊天及运行快照","费用记录","已生成任务正文及执行历史","媒体、渠道与角色设定","旧备份及已外发数据"],"revokes":["本会话记忆/联网自动授权","本会话定时及陪伴任务","虚构状态","关联共享副本","本会话自动朗读"]}

    def audit(self,cid,action,counts):
        self.db.execute("INSERT INTO privacy_audit VALUES(?,?,?,?,?)",(uid(),cid,action,encode(counts),now()))
        self.db.execute("DELETE FROM privacy_audit WHERE conversation_id=? AND id NOT IN (SELECT id FROM privacy_audit WHERE conversation_id=? ORDER BY created_at DESC,id DESC LIMIT 1000)",(cid,cid))

    def apply(self,cid,b,token):
        with self.db.tx():
            m=self.material(cid,b)
            self.verify(cid,"mutate",b,m,token)
            self.revoke(cid)
            counts={k:len(v) for k,v in m["data"].items()}
            if b["action"]=="delete":
                if "memories" in b["sections"]:
                    self.db.execute("DELETE FROM memories WHERE id IN (SELECT target_id FROM memory_shares WHERE source_conversation_id=?)",(cid,))
                    self.db.execute("DELETE FROM memories WHERE conversation_id=?",(cid,))
                    self.db.execute("DELETE FROM memory_merges WHERE conversation_id=?",(cid,))
                if "events" in b["sections"]:self.db.execute("DELETE FROM life_events WHERE conversation_id=?",(cid,))
                if "social" in b["sections"]:
                    for table in ("relations","diaries","character_states","relation_events"):self.db.execute(f"DELETE FROM {table} WHERE conversation_id=?",(cid,))
            self.audit(cid,b["action"],counts)
        for attr in ("auto_speech_grant","auto_speech_preview"):
            g=getattr(self.svc,attr,None)
            if g and g.get("cid")==cid:setattr(self.svc,attr,None)
        return {"counts":counts,"revoked":True,"revision":self.svc.conversation(cid)["revision"]}

    def import_material(self,cid,b):
        self.busy(cid)
        conv=self.svc.conversation(cid)
        if conv["kind"]!="private" or self.svc.snapshot(cid)["model"]["provider"]!="mock":
            raise Problem("INVALID_ARGUMENT","导入仅支持Mock私聊")
        if conv["revision"]!=b["expected_revision"]:raise Problem("REVISION_CONFLICT","目标会话已变化",409)
        mem=b["memories"];events=b["events"]
        if not 1<=len(mem)+len(events)<=20:raise Problem("INVALID_ARGUMENT","每批导入1至20条")
        old=self.svc.memory_rows(cid)
        old_events=self.svc.personal_memory.events(cid)["items"]
        if len(old)+len(mem)>500 or len(old_events)+len(events)>200:raise Problem("PERSONA_LIMIT","目标资料容量不足",409)
        seen={normalize(x["content"]) for x in old}
        for x in mem:
            k=normalize(x["content"])
            if not k or k in seen:raise Problem("DUPLICATE_MEMORY","导入记忆与现有或本批重复",409)
            seen.add(k)
        es={(x["kind"],x["title"],x["event_date"]) for x in old_events}
        for x in events:
            k=(x["kind"],x["title"].strip(),x["event_date"])
            if not k[1] or k in es or len((x["title"].strip()+" "+x["description"].strip()).encode())>1800:raise Problem("INVALID_ARGUMENT","事件重复或长度不合规")
            es.add(k)
        for x in mem+events:
            if x["valid_from"] and x["valid_until"] and x["valid_from"]>=x["valid_until"]:raise Problem("INVALID_ARGUMENT","有效期不合规")
        return {"guard":self.svc.group_guard(cid),"memories":[(x["id"],x["revision"]) for x in old],"events":[(x["id"],x["revision"]) for x in old_events]}

    def import_preview(self,cid,b):
        m=self.import_material(cid,b)
        return {"memories":b["memories"],"events":b["events"],"approval_token":self.sign(cid,"import",b,m),"expires_in":120,"status":"pending"}

    def import_apply(self,cid,b,token):
        with self.db.tx():
            m=self.import_material(cid,b)
            self.verify(cid,"import",b,m,token)
            for x in b["memories"]:
                row=self.svc.memory_insert(cid,x["content"],status="pending")
                self.db.execute("INSERT INTO memory_metadata VALUES(?,?,?,?,?)",(row["id"],x["category"],x["valid_from"],x["valid_until"],now()))
            for x in b["events"]:
                stamp=now()
                self.db.execute("INSERT INTO life_events(id,conversation_id,kind,title,description,event_date,valid_from,valid_until,source_message_id,status,anchor_seq,created_at,updated_at,owner_id,revision) VALUES(?,?,?,?,?,?,?,?,NULL,'pending',?,?,?,?,1)",(uid(),cid,x["kind"],x["title"].strip(),x["description"].strip(),x["event_date"],x["valid_from"],x["valid_until"],self.svc.next_seq(cid)-1,stamp,stamp,OWNER))
            counts={"memories":len(b["memories"]),"events":len(b["events"])}
            self.audit(cid,"import",counts)
        return {"counts":counts,"status":"pending"}

    def history(self,cid):
        self.svc.conversation(cid)
        return {"items":self.db.all("SELECT id,action,counts_json,created_at FROM privacy_audit WHERE conversation_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(cid,))}
