"""Bounded, offline image generation. No chat, network or automatic publishing."""
import hashlib
from time import time
from .storage import OWNER, now, uid, encode
from .service import Problem, require
from .stt import STT
from .media import Media
from .images import Images
from .image_assets import encode_png, avatar_png, MAX_TOTAL

MAX_PREVIEWS=8
MAX_PREVIEW_BYTES=8*1024*1024
SIZES=(256,512)
MODEL="mock-pattern-v1"

def mock_image(prompt,side):
    """A deterministic geometric placeholder, not AI-generated semantic imagery."""
    seed=hashlib.sha256(prompt.encode("utf-8")).digest()
    palette=[bytes((48+seed[i]%176,48+seed[i+1]%176,48+seed[i+2]%176,255)) for i in range(0,24,3)]
    tile=side//8
    rows=[]
    for y in range(side):
        rows.append(b"".join(palette[(x+y//tile+(1 if y%tile<tile//4 else 0))%8]*tile for x in range(8)))
    return encode_png(side,side,b"".join(rows))

class ImageGeneration:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def settings(self):
        row=self.db.one("SELECT * FROM image_generation_settings WHERE id=1")
        day=now()[:10]
        count=self.db.one("SELECT COUNT(*) n FROM image_generation_jobs WHERE owner_id=? AND day_utc=?",(OWNER,day))["n"]
        previews=self.db.one("SELECT COUNT(*) n,COALESCE(SUM(length(preview_png)),0) bytes FROM image_generation_jobs WHERE owner_id=? AND preview_png IS NOT NULL",(OWNER,))
        return {"enabled":bool(row["enabled"]),"daily_limit":row["daily_limit"],"revision":row["revision"],"used":count,"day_utc":day,
                "provider":"mock","model":MODEL,"sizes":list(SIZES),"real_available":False,"preview_count":previews["n"],"preview_bytes":previews["bytes"],"preview_limit":MAX_PREVIEWS,"preview_limit_bytes":MAX_PREVIEW_BYTES}

    def save_settings(self,enabled,limit,revision):
        Media(self.svc).check()
        if enabled and not limit:raise Problem("INVALID_ARGUMENT","启用图片生成需要正数日额度",400)
        with self.db.tx():
            if not self.db.execute("UPDATE image_generation_settings SET enabled=?,daily_limit=?,revision=revision+1 WHERE id=1 AND revision=?",(int(enabled),limit,revision)).rowcount:
                raise Problem("REVISION_CONFLICT","图片生成配置已变化，请刷新",409)
        return self.settings()

    def guard(self,prompt,side):
        Media(self.svc).check()
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>2000 or side not in SIZES:
            raise Problem("INVALID_ARGUMENT","提示词1至2000字符，尺寸256或512",400)
        p=self.settings()
        if not p["enabled"]:raise Problem("MEDIA_DISABLED","请先启用本地Mock图片生成",403)
        if p["used"]>=p["daily_limit"]:raise Problem("MEDIA_LIMIT","今日图片生成额度已用完",429)
        # PNG upper bound for chosen side plus small encoding overhead.
        if p["preview_count"]>=MAX_PREVIEWS or p["preview_bytes"]+side*side*4+8192>MAX_PREVIEW_BYTES:
            raise Problem("STORAGE_LIMIT","预览空间不足，请先保存或丢弃生成预览",409)
        return p["revision"]

    @staticmethod
    def digest(prompt,side,key,revision):
        return hashlib.sha256(encode([MODEL,prompt,side,key,revision]).encode()).hexdigest()

    def preview(self,prompt,side,key):
        revision=self.guard(prompt,side)
        digest=self.digest(prompt,side,key,revision)
        return {"approval_token":STT(self.svc).sign({"type":"image_generate","key":key,"revision":revision,"digest":digest,"expires":int(time())+120}),
                "prompt":prompt,"size":side,"count":1,"provider":"mock","model":MODEL,"external_cost":False,"expires_in":120}

    def row(self,jid):
        return require(self.db.one("SELECT * FROM image_generation_jobs WHERE id=? AND owner_id=?",(jid,OWNER)))

    @staticmethod
    def view(row):
        return {"id":row["id"],"provider":"mock","model":MODEL,"state":row["state"],"size":row["size"],"prompt_chars":row["prompt_chars"],
                "created_at":row["created_at"],"ended_at":row["ended_at"],"error_code":row["error_code"],"preview_available":row["preview_png"] is not None,
                "asset_id":row["asset_id"],"saved_at":row["saved_at"],"discarded_at":row["discarded_at"],"sha256":row["sha256"],"external_cost":False}

    def recent(self):
        rows=self.db.all("SELECT id,owner_id,state,size,prompt_chars,created_at,ended_at,error_code,CASE WHEN preview_png IS NULL THEN NULL ELSE 1 END AS preview_png,asset_id,saved_at,discarded_at,sha256 FROM image_generation_jobs WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(OWNER,))
        return {"items":[self.view(row) for row in rows]}

    def generate(self,prompt,side,token):
        try:b=STT(self.svc).decode(token)
        except Problem:raise Problem("MEDIA_APPROVAL_REQUIRED","图片生成确认已失效，请重新预览",403) from None
        if b.get("type")!="image_generate" or b.get("digest")!=self.digest(prompt,side,b.get("key"),b.get("revision")):
            raise Problem("MEDIA_APPROVAL_REQUIRED","提示词或尺寸已变化，请重新确认",403)
        with self.db.tx():
            old=self.db.one("SELECT id,request_hash FROM image_generation_jobs WHERE owner_id=? AND client_key=?",(OWNER,b["key"]))
            if old:
                if old["request_hash"]!=b["digest"]:raise Problem("IDEMPOTENCY_CONFLICT","请求编号已绑定其他图片生成任务",409)
                return self.view(self.row(old["id"]))
            revision=self.guard(prompt,side)
            if revision!=b["revision"]:raise Problem("MEDIA_APPROVAL_REQUIRED","图片生成配置已变化，请重新确认",403)
            jid=uid();stamp=now()
            self.db.execute("INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at) VALUES(?,?,?,?,?,?,'running',?,?)",(jid,OWNER,b["key"],b["digest"],side,len(prompt),stamp[:10],stamp))
        try:
            asset=avatar_png(mock_image(prompt,side))
            with self.db.tx():
                Media(self.svc).check()
                self.db.execute("UPDATE image_generation_jobs SET state='completed',preview_png=?,sha256=?,ended_at=? WHERE id=? AND state='running'",(asset["data"],asset["sha256"],now(),jid))
        except Exception:
            with self.db.tx():
                self.db.execute("UPDATE image_generation_jobs SET state='failed',error_code='MEDIA_GENERATION_ERROR',ended_at=? WHERE id=? AND state='running'",(now(),jid))
        return self.view(self.row(jid))

    def content(self,jid):
        row=self.row(jid)
        data=row["preview_png"]
        if row["state"]!="completed" or data is None:raise Problem("NOT_FOUND","生成预览已保存、丢弃或不可用",404)
        if hashlib.sha256(data).hexdigest()!=row["sha256"]:raise Problem("ASSET_INVALID","生成预览损坏",409)
        return data

    def save_image(self,jid):
        Media(self.svc).check()
        with self.db.tx():
            row=self.row(jid)
            if row["asset_id"]:return self.view(row)
            if row["saved_at"] or row["discarded_at"]:raise Problem("ASSET_INVALID","预览已处理，不能恢复或重新保存",409)
            data=self.content(jid)
            asset=avatar_png(data)
            aid=Images(self.svc).add(asset,"library")
            self.db.execute("UPDATE image_generation_jobs SET asset_id=?,saved_at=?,preview_png=NULL WHERE id=?",(aid,now(),jid))
        return self.view(self.row(jid))

    def discard(self,jid):
        Media(self.svc).check()
        with self.db.tx():
            row=self.row(jid)
            if row["discarded_at"]:return self.view(row)
            if row["state"]!="completed" or row["preview_png"] is None:
                raise Problem("ASSET_INVALID","只可丢弃尚未保存的完成预览",409)
            self.db.execute("UPDATE image_generation_jobs SET preview_png=NULL,discarded_at=? WHERE id=?",(now(),jid))
        return self.view(self.row(jid))
