"""CL-603A local media profiles, independent Mock quotas and diagnostic ledger."""
import hashlib
import json
from time import monotonic
from .storage import OWNER, encode, now, uid
from .service import Problem, require
from .media_providers import MockMedia

CAPABILITIES = ("stt", "tts")
MAX_PROFILES = 20

class Media:
    def __init__(self, svc):
        self.svc, self.db = svc, svc.db
        self.adapter = MockMedia()

    def check(self):
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("MEDIA_DISABLED", "服务暂停、退出中或存储异常，不能启动媒体任务", 403)

    def profile(self, pid):
        return require(self.db.one("SELECT * FROM media_profiles WHERE id=? AND owner_id=? AND archived_at IS NULL", (pid, OWNER)))

    @staticmethod
    def view(row):
        return {"id":row["id"],"label":row["label"],"capability":row["capability"],"adapter":row["adapter"],"enabled":bool(row["enabled"]),"revision":row["revision"],"archived_at":row["archived_at"]}

    def profiles(self):
        return {"items":[self.view(row) for row in self.db.all("SELECT * FROM media_profiles WHERE owner_id=? AND archived_at IS NULL ORDER BY created_at,id",(OWNER,))],"available_adapters":[{"id":"mock","capabilities":list(CAPABILITIES),"external":False}],"real_available":False}

    def settings(self,day=None):
        row=self.db.one("SELECT * FROM media_settings WHERE id=1")
        day=day or now()[:10]
        used={kind:self.db.one("SELECT COUNT(*) n FROM media_jobs WHERE owner_id=? AND capability=? AND day_utc=?",(OWNER,kind,day))["n"] for kind in CAPABILITIES}
        used["tts"]+=self.db.one("SELECT COUNT(*) n FROM tts_requests WHERE owner_id=? AND provider='mock' AND day_utc=?",(OWNER,day))["n"]
        used["stt"]+=self.db.one("SELECT COUNT(*) n FROM stt_requests WHERE owner_id=? AND provider='mock' AND day_utc=?",(OWNER,day))["n"]
        return {"revision":row["revision"],"daily_stt_limit":row["daily_stt_limit"],"daily_tts_limit":row["daily_tts_limit"],"used":used,"day_utc":day,"real_enabled":False,"persistent_assets":False,"stage":"CL-603A"}

    def save_settings(self,stt,tts,revision):
        with self.db.tx():
            if not self.db.execute("UPDATE media_settings SET daily_stt_limit=?,daily_tts_limit=?,revision=revision+1 WHERE id=1 AND revision=?",(stt,tts,revision)).rowcount:
                raise Problem("REVISION_CONFLICT","媒体配置已变化，请刷新后重试",409)
        return self.settings()

    def create(self,pid,label,capability):
        label=label.strip()
        if not label:
            raise Problem("INVALID_ARGUMENT","名称不能为空")
        with self.db.tx():
            old=self.db.one("SELECT * FROM media_profiles WHERE id=? AND owner_id=?",(pid,OWNER))
            if old:
                if old["archived_at"] or old["label"]!=label or old["capability"]!=capability:
                    raise Problem("REVISION_CONFLICT","媒体配置编号已使用",409)
                return self.view(old)
            if self.db.one("SELECT COUNT(*) n FROM media_profiles WHERE owner_id=? AND archived_at IS NULL",(OWNER,))["n"]>=MAX_PROFILES:
                raise Problem("MEDIA_LIMIT","媒体配置数量达到上限",429)
            self.db.execute("INSERT INTO media_profiles(id,owner_id,label,capability,adapter,enabled,revision,created_at) VALUES(?,?,?,?,'mock',0,1,?)",(pid,OWNER,label,capability,now()))
            return self.view(self.profile(pid))

    def update(self,pid,label,enabled,revision):
        label=label.strip()
        if not label:
            raise Problem("INVALID_ARGUMENT","名称不能为空")
        with self.db.tx():
            row=self.profile(pid)
            if row["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","媒体配置已变化",409)
            self.db.execute("UPDATE media_profiles SET label=?,enabled=?,revision=revision+1 WHERE id=?",(label,int(enabled),pid))
            return self.view(self.profile(pid))

    def archive(self,pid,revision):
        with self.db.tx():
            row=self.profile(pid)
            if row["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","媒体配置已变化",409)
            if self.db.one("SELECT 1 n FROM character_voice WHERE profile_id=? AND provider='mock'",(pid,)):
                raise Problem("REVISION_CONFLICT","请先解除角色音色绑定",409)
            if self.db.one("SELECT 1 n FROM media_jobs WHERE profile_id=? AND state='running'",(pid,)):
                raise Problem("REVISION_CONFLICT","媒体任务执行中",409)
            self.db.execute("UPDATE media_profiles SET enabled=0,revision=revision+1,archived_at=? WHERE id=?",(now(),pid))
        return {"id":pid,"archived":True}

    def job(self,jid):
        row=require(self.db.one("SELECT j.*,u.unit,u.quantity_actual,u.status AS usage_status FROM media_jobs j JOIN media_usage u ON u.job_id=j.id WHERE j.id=? AND j.owner_id=?",(jid,OWNER)))
        return {"id":row["id"],"profile_id":row["profile_id"],"profile_label":row["profile_label"],"profile_revision":row["profile_revision"],"capability":row["capability"],"adapter":"mock","state":row["state"],"error_code":row["error_code"],"created_at":row["created_at"],"ended_at":row["ended_at"],"elapsed_ms":row["elapsed_ms"],"result":json.loads(row["result_json"]) if row["result_json"] else None,"usage":{"unit":row["unit"],"quantity":row["quantity_actual"],"status":row["usage_status"],"external_cost":False}}

    def recent(self):
        return {"items":[self.job(row["id"]) for row in self.db.all("SELECT id FROM media_jobs WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(OWNER,))]}

    def test(self,pid,revision,settings_revision,key,confirm):
        if not confirm:
            raise Problem("MEDIA_APPROVAL_REQUIRED","请确认运行本地模拟媒体测试",403)
        signature=hashlib.sha256(encode([pid,revision,settings_revision,"diagnostic"]).encode()).hexdigest()
        with self.db.tx():
            prior=self.db.one("SELECT id,request_hash FROM media_jobs WHERE owner_id=? AND client_key=?",(OWNER,key))
            if prior:
                if prior["request_hash"]!=signature:
                    raise Problem("REVISION_CONFLICT","该请求编号已绑定其他媒体测试",409)
                return self.job(prior["id"])
            self.check()
            profile=self.profile(pid)
            if not profile["enabled"]:
                raise Problem("MEDIA_DISABLED","请先启用模拟媒体配置",403)
            stamp=now()
            settings=self.settings(stamp[:10])
            if profile["revision"]!=revision or settings["revision"]!=settings_revision:
                raise Problem("REVISION_CONFLICT","媒体配置或额度已变化，请重新确认",409)
            kind=profile["capability"]
            if settings["used"][kind]>=settings["daily_"+kind+"_limit"]:
                raise Problem("MEDIA_LIMIT","本地模拟测试日额度已用完或关闭",429)
            jid=uid()
            self.db.execute("INSERT INTO media_jobs(id,owner_id,profile_id,profile_label,profile_revision,capability,client_key,request_hash,state,day_utc,created_at) VALUES(?,?,?,?,?,?,?,?,'running',?,?)",(jid,OWNER,pid,profile["label"],revision,kind,key,signature,stamp[:10],stamp))
            self.db.execute("INSERT INTO media_usage(job_id,unit,status) VALUES(?,?,'reserved')",(jid,"ms" if kind=="stt" else "characters"))
        start=monotonic()
        try:
            result=self.adapter.diagnostic(kind)
        except Exception:
            with self.db.tx():
                self.db.execute("UPDATE media_jobs SET state='failed',error_code='MEDIA_FIXTURE_ERROR',ended_at=?,elapsed_ms=? WHERE id=? AND state='running'",(now(),round((monotonic()-start)*1000),jid))
                self.db.execute("UPDATE media_usage SET status='mock_failed' WHERE job_id=?",(jid,))
            return self.job(jid)
        with self.db.tx():
            if not self.db.execute("UPDATE media_jobs SET state='completed',result_json=?,ended_at=?,elapsed_ms=? WHERE id=? AND state='running'",(encode(result),now(),round((monotonic()-start)*1000),jid)).rowcount:
                raise Problem("REVISION_CONFLICT","媒体任务状态已变化",409)
            self.db.execute("UPDATE media_usage SET status='mock',quantity_actual=? WHERE job_id=?",(result["quantity"],jid))
        return self.job(jid)
