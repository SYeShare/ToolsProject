"""Explicitly approved, bounded PNG vision requests. No automatic external calls."""
import hashlib
import hmac
from .gateway import normalize_url, GatewayError
from .billing import rate_for
from time import time
from .storage import OWNER,encode
from .service import Problem
from .images import Images
from .stt import STT
from .media import Media

class Vision:
    def __init__(self,svc):
        self.svc,self.db=svc,svc.db

    def capability(self,mid):
        m=self.svc.model(mid)
        row=self.db.one("SELECT enabled,revision,model_revision FROM vision_capabilities WHERE model_id=?",(mid,))
        supported=m["provider"]=="mock"
        if m["provider"]=="openai_compatible":
            try:
                normalize_url(m["base_url"])
                supported=True
            except ValueError:
                pass
        return {"enabled":bool(row and row["enabled"] and row["model_revision"]==m["revision"] and supported),
                "revision":row["revision"] if row else 0,"supported":supported,"model_revision":m["revision"],
                "protocol":"mock" if m["provider"]=="mock" else "chat_completions_image_url" if supported else "none"}

    def save(self,mid,enabled,revision,model_revision,confirm=False):
        Media(self.svc).check()
        with self.db.tx():
            p=self.capability(mid)
            if p["revision"]!=revision or p["model_revision"]!=model_revision:raise Problem("REVISION_CONFLICT","模型视觉设置已变化",409)
            if enabled and not p["supported"]:raise Problem("CAPABILITY_UNSUPPORTED","真实视觉仅支持明确配置的公网HTTPS Chat Completions接口",400)
            if enabled and p["protocol"]!="mock" and not confirm:raise Problem("APPROVAL_REQUIRED","请确认模型支持图片输入及费用风险",403)
            self.db.execute("INSERT INTO vision_capabilities VALUES(?,?,?,?) ON CONFLICT(model_id) DO UPDATE SET enabled=excluded.enabled,revision=excluded.revision,model_revision=excluded.model_revision",(mid,int(enabled),revision+1,model_revision))
        return self.capability(mid)

    def attachments(self,ids):
        if not 1<=len(ids)<=4 or len(set(ids))!=len(ids):raise Problem("INVALID_ARGUMENT","请选择1至4张不同图片",400)
        assets=[]
        images=Images(self.svc)
        for aid in ids:
            a=images.metadata(aid)
            if a["scope"]!="library":raise Problem("ASSET_INVALID","仅允许明确选择图片库中的图片",400)
            data=images.resource(aid,"original")
            assets.append({"asset_id":aid,"sha256":a["sha256"],"width":a["width"],"height":a["height"],"bytes":len(data),"mime":"image/png"})
        if sum(a["bytes"] for a in assets)>20*1024*1024:raise Problem("ASSET_TOO_LARGE","附件总量最大20MiB",413)
        return assets

    def guard(self,cid,ids):
        Media(self.svc).check()
        if self.svc.conversation(cid)["kind"]!="private":raise Problem("CAPABILITY_UNSUPPORTED","图片附件仅支持普通私聊",400)
        snap=self.svc.snapshot(cid)
        p=self.capability(snap["model"]["id"])
        if not p["enabled"]:raise Problem("CAPABILITY_UNSUPPORTED","当前模型未启用视觉能力，请移除图片或切换模型",400)
        assets=self.attachments(ids)
        model=snap["model"]
        out={"model_id":model["id"],"guard":self.svc.group_guard(cid),"capability":p,"assets":assets}
        if model["provider"]!="mock":
            if self.db.one("SELECT currency FROM money_budgets WHERE daily_nanos IS NOT NULL OR monthly_nanos IS NOT NULL LIMIT 1"):
                raise Problem("MONEY_BUDGET_EXCEEDED","通用视觉协议无法保证金额硬预算，已阻止图片外发",429)
            try:
                secret=self.svc.resolve_secret(model)
            except GatewayError:
                raise Problem("PROVIDER_AUTH","视觉模型密钥不可用",403) from None
            if (model.get("secret_ref") or model.get("secret_source")=="dpapi") and not secret:
                raise Problem("PROVIDER_AUTH","视觉模型密钥不可用",403)
            out.update({"endpoint":model["base_url"],"model_name":model["model_name"],"token_reservation":model["context_tokens"],
                        "price":rate_for(self.db,model),"credential_guard":hmac.new(self.svc.approval_key,secret.encode(),hashlib.sha256).hexdigest(),
                        "output_limit":min(model["max_output_tokens"],self.svc.settings.max_output_tokens)})
        return out

    def preview(self,cid,key,content,ids):
        if not content.strip() or len(content)>self.svc.settings.max_input_chars:raise Problem("INVALID_ARGUMENT","消息为空或超限",400)
        self.svc.check_capacity(cid)
        p=self.guard(cid,ids)
        if "token_reservation" in p:
            from .storage import now
            stamp=now()
            for prefix,limit in ((stamp[:10],self.svc.settings.daily_token_limit),(stamp[:7],self.svc.settings.monthly_token_limit)):
                used=self.db.one("SELECT COALESCE(SUM(reserved_tokens),0) n FROM usage WHERE created_at LIKE ?",(prefix+"%",))["n"]
                if used+p["token_reservation"]>limit:raise Problem("BUDGET_EXCEEDED","视觉请求按配置的整个上下文窗口预留Token，当前预算不足",429)
        digest=hashlib.sha256(encode([cid,key,content,p]).encode()).hexdigest()
        return {**{k:v for k,v in p.items() if k not in ("credential_guard","guard","price")},"approval_token":STT(self.svc).sign({"type":"vision","digest":digest,"expires":int(time())+120}),"local_only":p["capability"]["protocol"]=="mock","cost_known":False}

    def approve(self,cid,key,content,ids,token):
        p=self.guard(cid,ids)
        try:b=STT(self.svc).decode(token)
        except Problem:raise Problem("MEDIA_APPROVAL_REQUIRED","图片确认缺失或已过期，请重新预览",403) from None
        if b.get("type")!="vision" or b.get("digest")!=hashlib.sha256(encode([cid,key,content,p]).encode()).hexdigest():
            raise Problem("MEDIA_APPROVAL_REQUIRED","图片或模型配置已变化，请重新确认",403)
        return p

    def saved(self,mid):
        return self.db.all("SELECT a.asset_id,a.position,r.width,r.height,r.sha256 FROM message_assets a JOIN image_resources r ON r.id=a.asset_id WHERE a.message_id=? ORDER BY a.position",(mid,))

    def verify(self,cid,mid,p):
        ids=[a["asset_id"] for a in self.saved(mid)]
        if self.guard(cid,ids)!=p:raise Problem("MEDIA_APPROVAL_REVOKED","图片授权已变化",409)
        return tuple(p["assets"])

    def data(self,assets):
        return tuple(Images(self.svc).resource(a["asset_id"],"original") for a in assets)
