"""Role avatar and reusable local image resources; no external image requests."""
import hashlib
from .storage import OWNER, now, uid, encode
from datetime import datetime, timezone, timedelta
from time import time
from .stt import STT
from .service import Problem, require
from . import image_assets as img
from .media import Media

class Images:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def info(self,rid):
        ch=self.svc.character(rid)
        row=self.db.one("SELECT a.id,a.width,a.height,a.thumb_side,a.bytes,a.sha256,a.created_at FROM image_resources a JOIN role_avatars r ON r.asset_id=a.id WHERE r.character_id=? AND a.owner_id=?",(rid,OWNER))
        return {"character_id":rid,"revision":ch["revision"],"asset":row}

    def guard(self,rid,revision):
        Media(self.svc).check()
        ch=self.svc.character(rid)
        if ch["archived_at"]:raise Problem("MEDIA_DISABLED","归档角色不可修改头像",403)
        if ch["revision"]!=revision:raise Problem("REVISION_CONFLICT","角色设置已变化，请刷新",409)

    def total(self):
        return self.db.one("SELECT COALESCE(SUM(bytes),0) n FROM image_resources WHERE owner_id=?",(OWNER,))["n"]

    def asset(self,aid):
        return require(self.db.one("SELECT * FROM image_resources WHERE id=? AND owner_id=?",(aid,OWNER)))

    def metadata(self,aid):
        return require(self.db.one("""SELECT a.id,a.scope,a.scope_id,a.width,a.height,a.thumb_side,a.bytes,a.sha256,a.created_at,
            (SELECT COUNT(*) FROM role_avatars r WHERE r.asset_id=a.id) AS roles,
            ((SELECT COUNT(*) FROM message_avatars m WHERE m.asset_id=a.id)+(SELECT COUNT(*) FROM message_assets m WHERE m.asset_id=a.id)) AS messages,EXISTS(SELECT 1 FROM image_generation_jobs j WHERE j.asset_id=a.id) AS generated,(SELECT j.provider FROM image_generation_jobs j WHERE j.asset_id=a.id LIMIT 1) AS generation_provider
            FROM image_resources a WHERE a.owner_id=? AND a.id=?""",(OWNER,aid)))

    def list(self,offset=0,library_only=False,reference="all",source="all"):
        rows=self.db.all("""SELECT a.id,a.scope,a.scope_id,a.width,a.height,a.thumb_side,a.bytes,a.sha256,a.created_at,
            (SELECT COUNT(*) FROM role_avatars r WHERE r.asset_id=a.id) AS roles,
            ((SELECT COUNT(*) FROM message_avatars m WHERE m.asset_id=a.id)+(SELECT COUNT(*) FROM message_assets m WHERE m.asset_id=a.id)) AS messages,EXISTS(SELECT 1 FROM image_generation_jobs j WHERE j.asset_id=a.id) AS generated,(SELECT j.provider FROM image_generation_jobs j WHERE j.asset_id=a.id LIMIT 1) AS generation_provider
            FROM image_resources a WHERE a.owner_id=? AND (?=0 OR a.scope='library')
            AND (?='all' OR (?='unused' AND NOT EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=a.id) AND NOT EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=a.id) AND NOT EXISTS(SELECT 1 FROM message_assets WHERE asset_id=a.id))
            OR (?='referenced' AND (EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=a.id) OR EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=a.id) OR EXISTS(SELECT 1 FROM message_assets WHERE asset_id=a.id))))
            AND (?='all' OR (?='role' AND a.scope='role') OR (?='imported' AND a.scope='library' AND NOT EXISTS(SELECT 1 FROM image_generation_jobs WHERE asset_id=a.id)) OR EXISTS(SELECT 1 FROM image_generation_jobs WHERE asset_id=a.id AND provider=?))
            ORDER BY a.created_at DESC,a.id DESC LIMIT 51 OFFSET ?""",(OWNER,int(library_only),reference,reference,reference,source,source,source,source,offset))
        return {"items":rows[:50],"next_offset":offset+50 if len(rows)>50 else None,"bytes":self.total(),"limit_bytes":self.policy()["limit_bytes"]}

    def add(self,asset,scope,scope_id=None):
        self.svc.check_disk(asset["bytes"])
        if self.total()+asset["bytes"]>self.policy()["limit_bytes"]:raise Problem("STORAGE_LIMIT","图片资源容量不足，请删除未引用资源",409)
        aid=uid()
        self.db.execute("INSERT INTO image_resources(id,owner_id,scope,scope_id,width,height,thumb_side,data,thumbnail,bytes,sha256,thumbnail_sha256,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(aid,OWNER,scope,scope_id,asset["width"],asset["height"],asset["thumb_side"],asset["data"],asset["thumbnail"],asset["bytes"],asset["sha256"],asset["thumbnail_sha256"],now()))
        return aid

    def import_image(self,asset):
        Media(self.svc).check()
        with self.db.tx():
            aid=self.add(asset,"library")
        return self.metadata(aid)

    def unbind(self,rid):
        old=self.db.one("SELECT asset_id FROM role_avatars WHERE character_id=?",(rid,))
        if not old:return False
        self.db.execute("DELETE FROM role_avatars WHERE character_id=?",(rid,))
        # Role-uploaded images without historical refs can be reclaimed. Library images
        # remain until an explicit resource deletion.
        self.db.execute("""DELETE FROM image_resources WHERE id=? AND owner_id=? AND scope='role'
            AND NOT EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=image_resources.id)
            AND NOT EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=image_resources.id)""",(old["asset_id"],OWNER))
        return True

    def set_binding(self,rid,aid):
        self.db.execute("INSERT INTO role_avatars(character_id,asset_id) VALUES(?,?)",(rid,aid))
        self.db.execute("UPDATE characters SET revision=revision+1,updated_at=? WHERE id=?",(now(),rid))

    def save(self,rid,revision,asset):
        with self.db.tx():
            self.guard(rid,revision)
            self.unbind(rid)
            aid=self.add(asset,"role",rid)
            self.set_binding(rid,aid)
        return self.info(rid)

    def select(self,rid,revision,aid):
        with self.db.tx():
            self.guard(rid,revision)
            a=self.metadata(aid)
            if a["scope"]!="library":
                raise Problem("INVALID_ARGUMENT","只可选择图片库中的共享本地图片",400)
            old=self.db.one("SELECT asset_id FROM role_avatars WHERE character_id=?",(rid,))
            if old and old["asset_id"]==aid:return self.info(rid)
            self.unbind(rid)
            self.set_binding(rid,aid)
        return self.info(rid)

    def remove(self,rid,revision):
        with self.db.tx():
            self.guard(rid,revision)
            if self.unbind(rid):
                self.db.execute("UPDATE characters SET revision=revision+1,updated_at=? WHERE id=?",(now(),rid))
        return self.info(rid)

    def policy(self):
        row=self.db.one("SELECT * FROM image_policy WHERE id=1")
        return {**row,"limit_bytes":min(row["limit_bytes"],img.MAX_TOTAL)}

    def usage(self):
        p=self.policy()
        rows=self.db.one("""SELECT COUNT(*) count,COALESCE(SUM(bytes),0) bytes,
          COALESCE(SUM(CASE WHEN NOT EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=a.id)
            AND NOT EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=a.id)
            AND NOT EXISTS(SELECT 1 FROM message_assets WHERE asset_id=a.id) THEN bytes ELSE 0 END),0) unused_bytes,
          COALESCE(SUM(CASE WHEN NOT EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=a.id)
            AND NOT EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=a.id)
            AND NOT EXISTS(SELECT 1 FROM message_assets WHERE asset_id=a.id) THEN 1 ELSE 0 END),0) unused_count
          FROM image_resources a WHERE owner_id=?""",(OWNER,))
        previews=self.db.one("SELECT COUNT(*) count,COALESCE(SUM(length(preview_png)),0) bytes FROM image_generation_jobs WHERE owner_id=? AND preview_png IS NOT NULL",(OWNER,))
        return {**p,**rows,"preview_count":previews["count"],"preview_bytes":previews["bytes"],"hard_limit_bytes":img.MAX_TOTAL,"recent_cleanup":self.db.all("SELECT * FROM image_cleanup_log ORDER BY created_at DESC,id DESC LIMIT 20")}

    def save_policy(self,limit,days,revision):
        Media(self.svc).check()
        with self.db.tx():
            if not self.db.execute("UPDATE image_policy SET limit_bytes=?,retention_days=?,revision=revision+1 WHERE id=1 AND revision=?",(limit,days,revision)).rowcount:
                raise Problem("REVISION_CONFLICT","图片容量策略已变化，请刷新",409)
        return self.usage()

    def cleanup_guard(self):
        Media(self.svc).check()
        if getattr(self.svc,"comfy_generation_active",None) or self.db.one("SELECT id FROM image_generation_jobs WHERE state='running' LIMIT 1"):
            raise Problem("MEDIA_BUSY","请先等待图片生成结束",409)

    def plan(self):
        p=self.policy();total=self.total();remaining=total
        day=datetime.now(timezone.utc).date()
        today=day.isoformat()
        cutoff=(day-timedelta(days=p["retention_days"])).isoformat()
        items=[]
        rows=self.db.all("""SELECT id,created_at,bytes,sha256 FROM image_resources a WHERE owner_id=?
          AND substr(created_at,1,10)<? AND NOT EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=a.id)
          AND NOT EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=a.id)
          AND NOT EXISTS(SELECT 1 FROM message_assets WHERE asset_id=a.id) ORDER BY created_at,id LIMIT 200""",(OWNER,today))
        for row in rows:
            expired=p["retention_days"]>0 and row["created_at"][:10]<cutoff
            if expired or remaining>p["limit_bytes"]:
                items.append({**row,"reason":"retention" if expired else "capacity"})
                remaining-=row["bytes"]
        return {"revision":p["revision"],"items":items,"bytes":total-remaining,"remaining_bytes":remaining,"limit_bytes":p["limit_bytes"],"fits":remaining<=p["limit_bytes"]}

    def cleanup_preview(self):
        self.cleanup_guard()
        p=self.plan()
        return {**p,"approval_token":STT(self.svc).sign({"type":"image_cleanup","guard":hashlib.sha256(encode(p).encode()).hexdigest(),"expires":int(time())+120})}

    def log_cleanup(self,count,size,mode):
        if count:self.db.execute("INSERT INTO image_cleanup_log(id,mode,count,bytes,created_at) VALUES(?,?,?,?,?)",(uid(),mode,count,size,now()))

    def cleanup(self,token):
        self.cleanup_guard()
        b=STT(self.svc).decode(token)
        if b.get("type")!="image_cleanup":raise Problem("MEDIA_APPROVAL_REQUIRED","图片清理确认无效",403)
        with self.db.tx():
            p=self.plan()
            if b.get("guard")!=hashlib.sha256(encode(p).encode()).hexdigest():
                raise Problem("REVISION_CONFLICT","图片清理对象或策略已变化，请重新预览",409)
            for a in p["items"]:
                if self.db.execute("""DELETE FROM image_resources WHERE id=? AND owner_id=? AND bytes=? AND sha256=?
                    AND NOT EXISTS(SELECT 1 FROM role_avatars WHERE asset_id=image_resources.id)
                    AND NOT EXISTS(SELECT 1 FROM message_avatars WHERE asset_id=image_resources.id)
                    AND NOT EXISTS(SELECT 1 FROM message_assets WHERE asset_id=image_resources.id)""",(a["id"],OWNER,a["bytes"],a["sha256"])).rowcount!=1:
                    raise Problem("REVISION_CONFLICT","图片引用已变化，请重新预览",409)
            self.log_cleanup(len(p["items"]),p["bytes"],"manual")
        return {"count":len(p["items"]),"bytes":p["bytes"]}

    def delete(self,aid):
        Media(self.svc).check()
        with self.db.tx():
            a=self.metadata(aid)
            if a["roles"] or a["messages"]:
                raise Problem("ASSET_REFERENCED","图片正在被角色或历史消息引用，不能删除",409)
            self.db.execute("DELETE FROM image_resources WHERE id=? AND owner_id=?",(aid,OWNER))
            self.log_cleanup(1,a["bytes"],"single")
        return {"id":aid,"deleted":True}

    def resource(self,aid,kind):
        row=self.asset(aid)
        data,digest=(row["thumbnail"],row["thumbnail_sha256"]) if kind=="thumbnail" else (row["data"],row["sha256"])
        if hashlib.sha256(data).hexdigest()!=digest:raise Problem("ASSET_INVALID","图片资源已损坏",409)
        return data

    def content(self,rid,kind):
        self.svc.character(rid)
        row=require(self.db.one("SELECT asset_id FROM role_avatars WHERE character_id=?",(rid,)))
        return self.resource(row["asset_id"],kind)
