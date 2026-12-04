"""User-controlled persona versioning; only text snapshots, no authorization fields."""
import json
from .storage import uid,now,encode
from .service import Problem

FIELDS=("name","persona","style","background","boundaries")
GROWTH_FIELDS={"style","background"}
MAX_VERSIONS=100
MAX_PENDING=50

def snapshot(row):
    return {k:row[k] for k in FIELDS}

class Personas:
    def __init__(self,svc):
        self.svc=svc
        self.db=svc.db

    def role(self,rid,revision=None):
        r=self.svc.character(rid)
        if self.db.one("SELECT run_id FROM diagnostic_runs WHERE character_id=?",(rid,)):
            raise Problem("NOT_FOUND","角色不存在",404)
        if revision is not None and (r["archived_at"] or r["revision"]!=revision):
            raise Problem("REVISION_CONFLICT","角色版本已变化或归档",409)
        return r

    def view(self,rid):
        r=self.role(rid)
        versions=self.db.all("SELECT * FROM character_versions WHERE character_id=? ORDER BY version_no DESC",(rid,))
        proposals=self.db.all("SELECT * FROM character_growth_proposals WHERE character_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(rid,))
        for v in versions:v["snapshot"]=json.loads(v.pop("snapshot_json"))
        for p in proposals:
            p["patch"]=json.loads(p.pop("patch_json"))
        return {"character_id":rid,"revision":r["revision"],"current":snapshot(r),"versions":versions,"proposals":proposals,"version_limit":MAX_VERSIONS,"pending_limit":MAX_PENDING}

    def record(self,rid,old,new,reason,source_kind):
        # Caller owns the transaction. Only textual changes create versions.
        if snapshot(old)==snapshot(new):return
        last=self.db.one("SELECT * FROM character_versions WHERE character_id=? ORDER BY version_no DESC LIMIT 1",(rid,))
        version=last["version_no"] if last else 0
        needed=1 if last else 2
        if version+needed>MAX_VERSIONS:raise Problem("PERSONA_LIMIT","人格历史已达100版，请保留历史并使用新角色",409)
        parent=last["id"] if last else None
        if last is None:
            parent=uid();version=1
            self.db.execute("INSERT INTO character_versions VALUES(?,?,?,?,?,?,?,?)",(parent,rid,version,None,encode(snapshot(old)),"首次记录修改前的现有设定","baseline",now()))
        self.db.execute("INSERT INTO character_versions VALUES(?,?,?,?,?,?,?,?)",(uid(),rid,version+1,parent,encode(snapshot(new)),reason,source_kind,now()))

    def propose(self,rid,b):
        with self.db.tx():
            r=self.role(rid,b.expected_revision)
            patch=b.patch.model_dump(exclude_none=True)
            if not patch or not set(patch)<=GROWTH_FIELDS or not b.reason.strip() or any(not isinstance(v,str) for v in patch.values()):
                raise Problem("INVALID_ARGUMENT","成长建议仅允许风格及背景")
            self.validate_patch(r,patch)
            if all(r[k]==v for k,v in patch.items()):raise Problem("INVALID_ARGUMENT","没有实际变化")
            n=self.db.one("SELECT COUNT(*) n FROM character_growth_proposals WHERE character_id=? AND status='pending'",(rid,))["n"]
            if n>=MAX_PENDING:raise Problem("PERSONA_LIMIT","待审建议已达50条",409)
            if self.db.one("SELECT id FROM character_growth_proposals WHERE character_id=? AND status='pending' AND patch_json=?",(rid,encode(patch))):
                raise Problem("DUPLICATE_DRAFT","相同建议已存在",409)
            pid=uid()
            self.db.execute("INSERT INTO character_growth_proposals VALUES(?,?,?,?,?,'pending',?,NULL,?)",(pid,rid,r["revision"],encode(patch),b.reason.strip(),now(),1))
        return self.view(rid)

    def validate_patch(self,r,patch):
        merged={**r,**patch}
        if not merged["name"].strip() or sum(len(merged[k]) for k in FIELDS[1:])>12000:raise Problem("INVALID_ARGUMENT","人格文本总长最多12000字符")
        return merged

    def apply(self,r,patch,reason,source):
        merged=self.validate_patch(r,patch)
        self.record(r["id"],r,merged,reason,source)
        self.db.execute("UPDATE characters SET name=?,persona=?,style=?,background=?,boundaries=?,revision=revision+1,updated_at=? WHERE id=?",tuple(merged[k] for k in FIELDS)+(now(),r["id"]))

    def review(self,rid,pid,b):
        with self.db.tx():
            r=self.role(rid,b.expected_revision)
            p=self.db.one("SELECT * FROM character_growth_proposals WHERE character_id=? AND id=?",(rid,pid))
            if not p:raise Problem("NOT_FOUND","成长建议不存在",404)
            if p["status"]!="pending" or p["revision"]!=b.expected_proposal_revision or p["base_revision"]!=r["revision"]:
                raise Problem("REVISION_CONFLICT","建议或角色版本已变化",409)
            # Set approved before role update invalidates remaining pending proposals.
            self.db.execute("UPDATE character_growth_proposals SET status=?,reviewed_at=?,revision=revision+1 WHERE id=?",("approved" if b.decision=="approve" else "rejected",now(),pid))
            if b.decision=="approve":
                patch=json.loads(p["patch_json"])
                if not patch or not set(patch)<=GROWTH_FIELDS:raise Problem("INVALID_ARGUMENT","成长建议字段无效")
                self.apply(r,patch,p["reason"],"growth")
        return self.svc.character(rid)

    def rollback(self,rid,vid,b):
        with self.db.tx():
            r=self.role(rid,b.expected_revision)
            v=self.db.one("SELECT * FROM character_versions WHERE id=? AND character_id=?",(vid,rid))
            if not v:raise Problem("NOT_FOUND","人格版本不存在",404)
            patch=json.loads(v["snapshot_json"])
            if set(patch)!=set(FIELDS):raise Problem("INVALID_ARGUMENT","历史快照无效")
            if snapshot(r)==patch:raise Problem("INVALID_ARGUMENT","当前设定已与目标一致")
            self.apply(r,patch,"回滚至版本 "+str(v["version_no"]),"rollback")
        return self.svc.character(rid)
