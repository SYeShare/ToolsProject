import hashlib
import json
import os
import re
import secrets
import time
from . import qq_protocol as qq
from datetime import datetime,timedelta,timezone
import httpx
from .storage import OWNER,uid,now,encode
from .service import Problem,require

PREFIX="[AI辅助] "
ID=re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
NUM=re.compile(r"^[0-9]{1,24}$")
MAX_CHANNELS=20

def stamp_after(minutes):
    return (datetime.now(timezone.utc)+timedelta(minutes=minutes)).isoformat()

def digest(row):
    return hashlib.sha256(encode([row[k] for k in ("id","channel_id","channel_revision","platform","mode","account_id","destination","title","content","source_id")]).encode()).hexdigest()

class ChannelError(Exception):
    def __init__(self,code,unknown=False):
        self.code=code;self.unknown=unknown

class XAdapter:
    def __init__(self,transport=None,token_loader=None):
        self.transport=transport
        self.token_loader=token_loader or (lambda:os.environ.get("CYBERLIFE_X_USER_TOKEN",""))

    async def request(self,method,path,token,body=None):
        try:
            async with httpx.AsyncClient(transport=self.transport,trust_env=False,follow_redirects=False,timeout=httpx.Timeout(20,connect=8)) as client:
                async with client.stream(method,"https://api.x.com/2/"+path,headers={"Authorization":"Bearer "+token,"Accept":"application/json"},json=body) as r:
                    if r.status_code not in (200,201):
                        raise ChannelError("HTTP_"+str(r.status_code),method=="POST" and (r.status_code>=500 or r.status_code in (408,409) or 300<=r.status_code<400))
                    buf=bytearray()
                    async for chunk in r.aiter_bytes():
                        if len(buf)+len(chunk)>1048576:
                            raise ChannelError("RESPONSE_LIMIT",method=="POST")
                        buf.extend(chunk)
                    obj=json.loads(buf)
                    if not isinstance(obj,dict) or not isinstance(obj.get("data"),dict):
                        raise ChannelError("INVALID_RESPONSE",method=="POST")
                    return obj["data"]
        except (httpx.HTTPError,ValueError,TypeError):
            raise ChannelError("NETWORK_OR_RESPONSE",method=="POST") from None

    def token(self):
        key=self.token_loader()
        if not key or len(key)>8192 or any(not 33<=ord(c)<=126 for c in key):
            raise ChannelError("X_TOKEN_REQUIRED")
        return key

    async def identity(self,account):
        token=self.token()
        me=await self.request("GET","users/me",token)
        if me.get("id")!=account:
            raise ChannelError("ACCOUNT_MISMATCH")
        return token

    async def lookup(self,post_id,token):
        result=await self.request("GET","tweets/"+post_id+"?tweet.fields=author_id,created_at",token)
        if result.get("id")!=post_id or not isinstance(result.get("text"),str) or not 1<=len(result["text"])<=40000:
            raise ChannelError("INVALID_RESPONSE")
        author=result.get("author_id","")
        if not isinstance(author,str) or not NUM.fullmatch(author):
            raise ChannelError("INVALID_RESPONSE")
        return result

    async def publish(self,text,token):
        result=await self.request("POST","tweets",token,{"text":text})
        mid=result.get("id")
        if not isinstance(mid,str) or not NUM.fullmatch(mid):
            raise ChannelError("INVALID_RESPONSE",True)
        return mid

class Channels:
    def __init__(self,svc,adapter=None):
        self.svc=svc
        self.db=svc.db
        self.x=adapter or XAdapter()
        self.qq_simulation_key=secrets.token_bytes(32)
        from .channel_models import ChannelModels
        self.models=ChannelModels(self)
        from .channel_governance import ChannelGovernance
        self.governance=ChannelGovernance(self)

    def channel(self,cid):
        return require(self.db.one("SELECT * FROM channels WHERE id=? AND owner_id=?",(cid,OWNER)))

    def outbox(self,oid):
        return require(self.db.one("SELECT o.* FROM outbox o JOIN channels c ON c.id=o.channel_id WHERE o.id=? AND c.owner_id=?",(oid,OWNER)))

    def check(self):
        if self.svc.closing or self.svc.storage_fault:
            raise Problem("STORAGE_ERROR","渠道不可用",503)
        if self.svc.paused:
            raise Problem("PAUSED","全局暂停中",409)
        self.svc.check_disk()

    def capabilities(self):
        return {"items":[
            {"platform":"qq","mode":"mock","state":"local","read":True,"write":True,"reason":"本地模拟及QQ协议沙箱（非官方验签）"},
            {"platform":"qq","mode":"official","state":"blocked","read":False,"write":False,"reason":"待官方应用资格及事件验签"},
            {"platform":"x","mode":"mock","state":"local","read":True,"write":True,"reason":"本地模拟与X协议沙箱（身份、scope及模拟费用）"},
            {"platform":"x","mode":"x_api","state":"blocked","read":False,"write":False,"reason":"待独立身份、scope及费用核验"},
            {"platform":"bilibili","mode":"manual","state":"manual","read":False,"write":True,"reason":"手工草稿及提交标记"},
            {"platform":"bilibili","mode":"official","state":"blocked","read":False,"write":False,"reason":"待官方应用及投稿授权"}
        ]}

    def account_for(self,c):
        return require(self.db.one("SELECT * FROM channel_accounts WHERE owner_id=? AND platform=? AND mode=? AND external_account_id=?",(OWNER,c["platform"],c["mode"],c["account_id"])))

    def account(self,aid):
        return require(self.db.one("SELECT * FROM channel_accounts WHERE owner_id=? AND id=?",(OWNER,aid)))

    def account_view(self,a):
        usage=self.db.one("SELECT COALESCE(SUM(op='read'),0) reads,COALESCE(SUM(op IN ('write','manual')),0) writes FROM channel_account_calls WHERE account_id=? AND created_at LIKE ?",(a["id"],now()[:10]+"%"))
        return {**a,**usage,"draft_policy":self.draft_policy(a["id"]),"model_draft_policy":self.models.policy(a["id"]),"x_sandbox":{**self.x_policy(a["id"]),**self.x_usage(a["id"])} if a["platform"]=="x" and a["mode"]=="mock" else None,"auth_state":"blocked" if a["mode"]=="x_api" else "local_only","credential_ref":"CYBERLIFE_X_USER_TOKEN" if a["mode"]=="x_api" else None,"cost_known":a["mode"]!="x_api","day_utc":now()[:10]}

    def accounts(self):
        return {"items":[self.account_view(a) for a in self.db.all("SELECT * FROM channel_accounts WHERE owner_id=? ORDER BY created_at,id",(OWNER,))]}

    def invalidate(self,cid):
        self.db.execute("UPDATE channels SET revision=revision+1,updated_at=? WHERE id=?",(now(),cid))
        self.db.execute("UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE channel_id=? AND status='approved'",(now(),cid))

    def save_account(self,aid,body):
        if self.svc.closing or self.svc.storage_fault:raise Problem("STORAGE_ERROR","渠道不可用",503)
        with self.db.tx():
            a=self.account(aid)
            if a["revision"]!=body.expected_revision:raise Problem("REVISION_CONFLICT","账户策略已变化",409)
            if body.enabled and a["mode"]=="x_api":raise Problem("CHANNEL_BLOCKED","真实X待官方身份及权限核验",409)
            if a["mode"]=="manual" and body.allow_read:raise Problem("INVALID_ARGUMENT","手工渠道不支持读取")
            self.db.execute("UPDATE channel_accounts SET enabled=?,allow_read=?,allow_write=?,daily_read=?,daily_write=?,revision=revision+1 WHERE id=?",(int(body.enabled),int(body.allow_read),int(body.allow_write),body.daily_read,body.daily_write,aid))
            for c in self.db.all("SELECT id FROM channels WHERE owner_id=? AND platform=? AND mode=? AND account_id=?",(OWNER,a["platform"],a["mode"],a["external_account_id"])):
                self.invalidate(c["id"])
        return self.account_view(self.account(aid))

    def binding(self,cid):
        c=self.channel(cid)
        b=self.db.one("SELECT * FROM channel_role_bindings WHERE channel_id=?",(cid,))
        return {"channel_id":cid,"channel_revision":c["revision"],"binding":b}

    def bind(self,cid,revision,role_id):
        if self.svc.closing or self.svc.storage_fault:raise Problem("STORAGE_ERROR","渠道不可用",503)
        with self.db.tx():
            c=self.channel(cid)
            if c["revision"]!=revision:raise Problem("REVISION_CONFLICT","渠道已变化",409)
            if role_id:
                role=self.svc.character(role_id)
                if not role["enabled"] or role["archived_at"]:raise Problem("INVALID_ARGUMENT","角色不可用",409)
                self.db.execute("INSERT INTO channel_role_bindings VALUES(?,?,?) ON CONFLICT(channel_id) DO UPDATE SET character_id=excluded.character_id,character_revision=excluded.character_revision",(cid,role_id,role["revision"]))
            else:self.db.execute("DELETE FROM channel_role_bindings WHERE channel_id=?",(cid,))
            self.invalidate(cid)
        return self.binding(cid)

    def guard_account(self,c,write=False):
        a=self.account_for(c)
        if c["mode"]=="x_api":raise Problem("CHANNEL_BLOCKED","真实X未开放；待官方身份、scope及费用核验",409)
        if not a["enabled"] or not a["allow_write" if write else "allow_read"]:
            raise Problem("CHANNEL_DISABLED","账户或对应权限未启用",409)
        b=self.db.one("SELECT * FROM channel_role_bindings WHERE channel_id=?",(c["id"],))
        if b:
            role=self.svc.character(b["character_id"])
            if not role["enabled"] or role["archived_at"] or role["revision"]!=b["character_revision"]:raise Problem("REVISION_CONFLICT","绑定角色已变化，请重新绑定",409)
        return a

    def reserve(self,c,op,ref):
        a=self.guard_account(c,op!="read")
        used=self.account_view(a)["reads" if op=="read" else "writes"]
        if used>=a["daily_read" if op=="read" else "daily_write"]:
            raise Problem("CHANNEL_LIMIT","账户每日额度已用完",429)
        self.db.execute("INSERT INTO channel_account_calls VALUES(?,?,?,?,?,?)",(uid(),a["id"],c["id"],op,ref,now()))

    def live(self,cid,write=False):
        c=self.channel(cid)
        if not c["enabled"] or not c["allow_write" if write else "allow_read"]:
            raise Problem("CHANNEL_DISABLED","渠道或对应权限未启用",409)
        self.guard_account(c,write)
        return c

    def list(self):
        return {"items":[{**c,"account_policy_id":self.account_for(c)["id"],"binding":self.binding(c["id"])["binding"]} for c in self.db.all("SELECT * FROM channels WHERE owner_id=? ORDER BY created_at DESC,id",(OWNER,))],
                "x_token_configured":False}

    def save(self,cid,config,revision=None):
        if self.svc.closing or self.svc.storage_fault:
            raise Problem("STORAGE_ERROR","渠道不可用",503)
        if config["mode"]=="x_api" and (config["platform"]!="x" or not NUM.fullmatch(config["account_id"]) or config["destination"]!="public"):
            raise Problem("INVALID_ARGUMENT","X API 模式需要数字账号ID，目标为 public")
        if config["platform"]=="bilibili" and config["mode"]!="manual":
            raise Problem("INVALID_ARGUMENT","B站当前仅手工草稿模式")
        if config["platform"]=="qq" and config["mode"]!="mock":
            raise Problem("INVALID_ARGUMENT","QQ当前仅模拟模式")
        if config["platform"]=="x" and config["mode"] not in ("mock","x_api"):
            raise Problem("INVALID_ARGUMENT","X 模式无效")
        if config["platform"]=="bilibili" and config["allow_read"]:
            raise Problem("INVALID_ARGUMENT","B站草稿不支持读取")
        if config["mode"]=="x_api" and config["enabled"]:raise Problem("CHANNEL_BLOCKED","真实X尚未开放",409)
        with self.db.tx():
            existing=self.db.one("SELECT * FROM channels WHERE id=? AND owner_id=?",(cid,OWNER))
            if revision is None and existing:
                if any(existing[k]!=v for k,v in config.items()):
                    raise Problem("IDEMPOTENCY_CONFLICT","渠道ID已使用",409)
                return existing
            if revision is not None:
                old=self.channel(cid)
                if old["revision"]!=revision:
                    raise Problem("REVISION_CONFLICT","渠道已修改",409)
                # Platform/target changes invalidate old draft snapshots.
                if any(old[k]!=config[k] for k in ("platform","mode","account_id","destination")):
                    self.db.execute("DELETE FROM channel_role_bindings WHERE channel_id=?",(cid,))
                self.db.execute("UPDATE channels SET "+",".join(k+"=?" for k in config)+",revision=revision+1,updated_at=? WHERE id=?",(*config.values(),now(),cid))
            else:
                if self.db.one("SELECT COUNT(*) n FROM channels WHERE owner_id=?",(OWNER,))["n"]>=MAX_CHANNELS:
                    raise Problem("INVALID_ARGUMENT","最多20个渠道")
                values={**config,"id":cid,"owner_id":OWNER,"revision":1,"created_at":now(),"updated_at":now()}
                self.db.execute("INSERT INTO channels("+",".join(values)+") VALUES("+",".join("?" for _ in values)+")",tuple(values.values()))
            if not self.db.one("SELECT id FROM channel_accounts WHERE owner_id=? AND platform=? AND mode=? AND external_account_id=?",(OWNER,config["platform"],config["mode"],config["account_id"])) and self.db.one("SELECT COUNT(*) n FROM channel_accounts WHERE owner_id=?",(OWNER,))["n"]>=100:
                raise Problem("CHANNEL_LIMIT","最多100个账户身份",409)
            # First explicit channel configuration initializes its local account;
            # later channels never silently widen an existing account's policy.
            self.db.execute("INSERT OR IGNORE INTO channel_accounts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(uid(),OWNER,config["platform"],config["mode"],config["account_id"],int(config["enabled"] and config["mode"]!="x_api"),int(config["allow_read"] and config["mode"]!="x_api"),int(config["allow_write"] and config["mode"]!="x_api"),5,3,1,now()))
            if revision is not None:
                self.db.execute("UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE channel_id=? AND status='approved'",(now(),cid))
            return self.channel(cid)

    def inbox(self,cid):
        self.channel(cid)
        return {"items":self.db.all("SELECT e.*,x.redacted_at,q.event_type AS qq_event_type,q.message_id AS qq_message_id,q.event_at AS qq_event_at,q.expires_at AS qq_expires_at FROM inbound_events e LEFT JOIN qq_sandbox_events q ON q.inbound_id=e.id LEFT JOIN channel_redactions x ON x.event_id=e.id WHERE e.channel_id=? ORDER BY e.received_at DESC,e.id LIMIT 100",(cid,))}

    def qq_sandbox(self,cid,body):
        self.check()
        c=self.live(cid)
        if c["platform"]!="qq" or c["mode"]!="mock":raise Problem("CHANNEL_SCOPE","仅QQ本地模拟渠道可使用协议沙箱",403)
        if c["revision"]!=body.expected_revision:raise Problem("REVISION_CONFLICT","渠道已变化",409)
        if body.destination!=c["destination"] or (body.kind=="private" and body.actor_id!=body.destination):
            raise Problem("CHANNEL_SCOPE","不在绑定目标范围内",403)
        clock=time.time()
        stamp=str(int(clock)-(600 if body.scenario=="stale_signature" else 0))
        raw=qq.fixture(body.kind,body.message_id,body.actor_id,body.destination,body.content,body.event_at)
        sig=qq.sign_simulation(self.qq_simulation_key,stamp,raw)
        if body.scenario=="tampered":sig="0"*64
        try:
            qq.verify_simulation(self.qq_simulation_key,stamp,raw,sig,clock)
            event=qq.normalize(raw,clock)
        except qq.QQProtocolError as e:raise Problem("QQ_SANDBOX_REJECTED",str(e),400) from None
        if event["destination"]!=c["destination"]:raise Problem("CHANNEL_SCOPE","目标未绑定",403)
        a=self.account_for(c)
        with self.db.tx():
            existing=self.db.one("SELECT e.*,q.payload_digest FROM qq_sandbox_events q JOIN inbound_events e ON e.id=q.inbound_id WHERE q.account_id=? AND q.message_id=?",(a["id"],event["message_id"]))
            if existing:
                self.reject_redacted(existing["id"])
                if existing["channel_id"]!=cid or existing["channel_revision"]!=c["revision"] or existing["payload_digest"]!=event["payload_digest"]:
                    raise Problem("IDEMPOTENCY_CONFLICT","账号内消息ID已使用或事件内容变化",409)
                return {"id":existing["id"],"duplicate":True,"simulation":True,"expires_at":event["expires_at"]}
            mid=uid()
            ext="qqsim:"+hashlib.sha256((a["id"]+":"+event["message_id"]).encode()).hexdigest()
            self.reserve(c,"read",mid)
            self.db.execute("INSERT INTO inbound_events VALUES(?,?,?,?,?,?,?,?,?)",(mid,cid,ext,event["actor"],event["destination"],event["content"],"qq_sandbox",now(),c["revision"]))
            self.db.execute("INSERT INTO qq_sandbox_events VALUES(?,?,?,?,?,?,?)",(mid,a["id"],event["message_id"],event["event_type"],event["event_at"],event["expires_at"],event["payload_digest"]))
        return {"id":mid,"duplicate":False,"simulation":True,"expires_at":event["expires_at"]}

    def reject_redacted(self,eid):
        if self.db.one("SELECT event_id FROM channel_redactions WHERE event_id=?",(eid,)):
            raise Problem("SOURCE_REDACTED","收件已脱敏，不允许恢复正文或再次生成回复",409)

    def qq_source(self,source_id):
        if not source_id:return None
        return self.db.one("SELECT q.*,e.destination FROM qq_sandbox_events q JOIN inbound_events e ON e.id=q.inbound_id WHERE q.inbound_id=?",(source_id,))

    def ingest(self,cid,event_id,actor,destination,text,source):
        c=self.live(cid)
        if destination!=c["destination"]:
            raise Problem("CHANNEL_SCOPE","不在绑定目标范围内",403)
        if not isinstance(text,str) or not text.strip() or len(text)>40000:
            raise Problem("INVALID_ARGUMENT","来源文本无效")
        with self.db.tx():
            old=self.db.one("SELECT * FROM inbound_events WHERE channel_id=? AND external_id=?",(cid,event_id))
            if old:
                self.reject_redacted(old["id"])
                if old["channel_revision"]!=c["revision"] or old["actor_id"]!=actor or old["destination"]!=destination or old["content"]!=text or old["source"]!=source:
                    raise Problem("IDEMPOTENCY_CONFLICT","重复事件正文不同",409)
                return old
            mid=uid()
            self.reserve(c,"read",mid)
            self.db.execute("INSERT INTO inbound_events VALUES(?,?,?,?,?,?,?,?,?)",(mid,cid,event_id,actor,destination,text,source,now(),c["revision"]))
            return require(self.db.one("SELECT * FROM inbound_events WHERE id=?",(mid,)))

    def mock_event(self,cid,event_id,actor,destination,text):
        self.check()
        c=self.live(cid)
        if c["mode"]!="mock":
            raise Problem("INVALID_ARGUMENT","仅模拟渠道可注入测试事件")
        if event_id.startswith(("qqsim:","xsim:")):raise Problem("INVALID_ARGUMENT","保留的协议沙箱事件标识")
        return self.ingest(cid,event_id,actor,destination,text,"mock")

    def x_policy(self,aid):
        return self.db.one("SELECT * FROM x_sandbox_policy WHERE account_id=?",(aid,)) or {"account_id":aid,"enabled":0,"fixture_identity":"","users_read":0,"tweet_read":0,"tweet_write":0,"identity_micros":0,"read_micros":0,"write_micros":0,"daily_micros":0,"monthly_micros":0,"revision":0}

    def x_usage(self,aid):
        stamp=now()
        return self.db.one("SELECT COALESCE(SUM(CASE WHEN created_at LIKE ? THEN estimated_micros ELSE 0 END),0) daily_used,COALESCE(SUM(CASE WHEN created_at LIKE ? THEN estimated_micros ELSE 0 END),0) monthly_used FROM x_sandbox_attempts WHERE account_id=?",(stamp[:10]+"%",stamp[:7]+"%",aid))

    def x_policy_view(self,aid):
        a=self.account(aid)
        if a["platform"]!="x" or a["mode"]!="mock":raise Problem("CHANNEL_SCOPE","仅X本地模拟账户支持协议沙箱",403)
        return {**self.x_policy(aid),**self.x_usage(aid),"simulation":True,"actual_cost_known":False,"account_revision":a["revision"]}

    def save_x_policy(self,aid,body):
        self.check()
        with self.db.tx():
            a=self.account(aid);p=self.x_policy_view(aid)
            if p["revision"]!=body.expected_revision or a["revision"]!=body.expected_account_revision:
                raise Problem("REVISION_CONFLICT","账户或沙箱策略已变化",409)
            if body.enabled and (not NUM.fullmatch(a["external_account_id"]) or not a["enabled"] or not body.fixture_identity or min(body.identity_micros,body.read_micros,body.write_micros,body.daily_micros,body.monthly_micros)<=0):
                raise Problem("INVALID_ARGUMENT","启用沙箱需要数字测试账号、已启用账户及正数模拟费用和限额")
            values=body.model_dump(exclude={"expected_revision","expected_account_revision","confirm"})
            values={k:int(v) if isinstance(v,bool) else v for k,v in values.items()}
            self.db.execute("INSERT INTO x_sandbox_policy(account_id,"+",".join(values)+",revision) VALUES("+",".join("?" for _ in range(len(values)+2))+") ON CONFLICT(account_id) DO UPDATE SET "+",".join(k+"=excluded."+k for k in values)+",revision=x_sandbox_policy.revision+1",(aid,*values.values(),1))
            for c in self.db.all("SELECT id FROM channels WHERE owner_id=? AND platform='x' AND mode='mock' AND account_id=?",(OWNER,a["external_account_id"])):
                self.invalidate(c["id"])
        return self.x_policy_view(aid)

    def sandbox_guard(self,c,write=False):
        a=self.guard_account(c,write)
        p=self.x_policy(a["id"])
        if c["platform"]!="x" or c["mode"]!="mock" or not p["enabled"] or not p["users_read"] or not p["tweet_read"] or (write and not p["tweet_write"]):
            raise Problem("CHANNEL_SCOPE","X沙箱未启用或缺少模拟scope",409)
        return p

    def sandbox_reserve(self,c,op,reference):
        p=self.sandbox_guard(c,op=="write")
        if self.db.one("SELECT id FROM x_sandbox_attempts WHERE channel_id=? AND op=? AND reference_id=?",(c["id"],op,reference)):
            raise Problem("IDEMPOTENCY_CONFLICT","此沙箱操作已尝试，不自动重试",409)
        cost=p["identity_micros"]+p["write_micros" if op=="write" else "read_micros"]
        usage=self.x_usage(p["account_id"])
        if cost<=0 or usage["daily_used"]+cost>p["daily_micros"] or usage["monthly_used"]+cost>p["monthly_micros"]:
            raise Problem("CHANNEL_LIMIT","X沙箱模拟费用额度不足",429)
        aid=uid()
        self.db.execute("INSERT INTO x_sandbox_attempts VALUES(?,?,?,?,?,?,'reserved',?)",(aid,p["account_id"],c["id"],op,reference,cost,now()))
        return aid,p

    def sandbox_adapter(self,p,post_id="1",outcome="sent",receipt="999"):
        # Never use self.x or a real credential/transport for these paths.
        def handler(req):
            path=req.url.path
            if req.method=="GET" and path=="/2/users/me":
                return httpx.Response(200,json={"data":{"id":p["fixture_identity"]}})
            if req.method=="GET" and path=="/2/tweets/"+post_id:
                return httpx.Response(200,json={"data":{"id":post_id,"author_id":"777","text":"X协议沙箱测试帖子 "+post_id}})
            if req.method=="POST" and path=="/2/tweets":
                if outcome=="unknown":return httpx.Response(503)
                if outcome=="failed":return httpx.Response(403)
                return httpx.Response(201,json={"data":{"id":receipt}})
            raise AssertionError("Unexpected sandbox route")
        return XAdapter(httpx.MockTransport(handler),lambda:"local-fixture")

    def sandbox_recheck(self,c,p,write=False):
        self.check()
        current=self.live(c["id"],write)
        if current["revision"]!=c["revision"] or self.sandbox_guard(current,write)!=p:
            raise Problem("REVISION_CONFLICT","X沙箱授权已变化",409)

    async def sandbox_read(self,cid,post_id,revision):
        self.check()
        c=self.live(cid)
        if c["revision"]!=revision or c["destination"]!="public":raise Problem("REVISION_CONFLICT","X沙箱渠道配置不符",409)
        self.sandbox_guard(c)
        ext="xsim:"+post_id
        with self.db.tx():
            old=self.db.one("SELECT * FROM inbound_events WHERE channel_id=? AND external_id=?",(cid,ext))
            if old:
                self.reject_redacted(old["id"])
                if old["source"]!="x_sandbox" or old["channel_revision"]!=revision:raise Problem("REVISION_CONFLICT","旧来源绑定变化",409)
                return old
            attempt,p=self.sandbox_reserve(c,"read",post_id)
            mid=uid()
            self.reserve(c,"read",mid)
        try:
            adapter=self.sandbox_adapter(p,post_id)
            token=await adapter.identity(c["account_id"])
            self.sandbox_recheck(c,p)
            post=await adapter.lookup(post_id,token)
            self.sandbox_recheck(c,p)
            with self.db.tx():
                self.db.execute("INSERT INTO inbound_events VALUES(?,?,?,?,?,?,?,?,?)",(mid,cid,ext,post["author_id"],c["destination"],post["text"],"x_sandbox",now(),revision))
                self.db.execute("UPDATE x_sandbox_attempts SET state='completed' WHERE id=?",(attempt,))
            return require(self.db.one("SELECT * FROM inbound_events WHERE id=?",(mid,)))
        except ChannelError as e:
            self.db.execute("UPDATE x_sandbox_attempts SET state=? WHERE id=?",("unknown" if e.unknown else "failed",attempt))
            raise Problem(e.code,"X沙箱模拟请求失败",409) from None
        except BaseException:
            self.db.execute("UPDATE x_sandbox_attempts SET state='unknown' WHERE id=?",(attempt,))
            raise

    async def read_x(self,cid,post_id,revision):
        self.check()
        c=self.live(cid)
        if c["mode"]!="x_api" or c["revision"]!=revision:
            raise Problem("REVISION_CONFLICT","X渠道配置已变化",409)
        old=self.db.one("SELECT * FROM inbound_events WHERE channel_id=? AND external_id=?",(cid,post_id))
        if old:
            self.reject_redacted(old["id"])
            if old["channel_revision"]!=revision:
                raise Problem("REVISION_CONFLICT","旧来源绑定已变化，请创建新渠道",409)
            return old
        with self.db.tx():
            count=self.db.one("SELECT COUNT(*) n FROM channel_reads WHERE created_at LIKE ?",(now()[:10]+"%",))["n"]
            if count>=5:
                raise Problem("CHANNEL_LIMIT","每日X读取尝试已达上限",429)
            self.db.execute("INSERT INTO channel_reads VALUES(?,?,?,?)",(uid(),cid,post_id,now()))
        try:
            token=await self.x.identity(c["account_id"])
            self.check()
            if self.live(cid)["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","渠道已变化",409)
            post=await self.x.lookup(post_id,token)
            self.check()
            if self.live(cid)["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","渠道已变化",409)
            return self.ingest(cid,post_id,post["author_id"],c["destination"],post["text"],"x_api")
        except ChannelError as e:
            raise Problem(e.code,"X读取失败；请检查官方权限或费用",502) from None

    def validate_source(self,c,source_id,require_fresh=False):
        if c["platform"]=="qq" and not source_id:
            raise Problem("INVALID_ARGUMENT","QQ仅支持关联收件事件的被动回复")
        if not source_id:
            return
        source=require(self.db.one("SELECT * FROM inbound_events WHERE id=? AND channel_id=?",(source_id,c["id"])))
        self.reject_redacted(source["id"])
        if source["channel_revision"]!=c["revision"] or source["destination"]!=c["destination"]:
            raise Problem("REVISION_CONFLICT","来源绑定已变化",409)
        meta=self.qq_source(source_id)
        if source["source"]=="qq_sandbox":
            if not meta or c["platform"]!="qq" or c["mode"]!="mock" or meta["account_id"]!=self.account_for(c)["id"]:
                raise Problem("CHANNEL_SCOPE","协议沙箱来源无效",409)
            if datetime.fromisoformat(meta["expires_at"])<=datetime.now(timezone.utc):
                raise Problem("SOURCE_EXPIRED","QQ协议沙箱回复期限已过",409)
        if require_fresh and c["platform"]=="qq" and datetime.fromisoformat(source["received_at"])+timedelta(minutes=5)<=datetime.now(timezone.utc):
            raise Problem("SOURCE_EXPIRED","QQ回复来源已过期",409)

    def reject_redacted_draft(self,oid):
        if self.db.one("SELECT outbox_id FROM channel_draft_redactions WHERE outbox_id=?",(oid,)):
            raise Problem("SOURCE_REDACTED","草稿已脱敏，不允许再次编辑或审核",409)

    def article_params(self,oid):
        return self.db.one("SELECT category,summary,tags,original,close_reply FROM bilibili_article_params WHERE outbox_id=?",(oid,))

    def review_digest(self,r):
        p=self.article_params(r["id"])
        return hashlib.sha256(encode([digest(r),p]).encode()).hexdigest() if p else digest(r)

    def article_payload(self,r,p):
        # A preview only, not an HTTP request or evidence of platform admission.
        if len(r["title"].strip())>40 or len(r["content"].strip())<200 or len(PREFIX+r["content"])>40000:
            raise Problem("INVALID_ARGUMENT","结构化文章标题最多40字，正文至少200字且含AI标识不超过40000字")
        return {"title":r["title"],"category":p["category"],"template_id":5,"summary":p["summary"],"content":PREFIX+r["content"],"tags":p["tags"],"original":p["original"],"up_closed_reply":p["close_reply"]}

    def save_article(self,oid,body):
        self.reject_redacted_draft(oid)
        self.check()
        with self.db.tx():
            r=self.outbox(oid)
            if r["platform"]!="bilibili" or r["mode"]!="manual":raise Problem("CHANNEL_SCOPE","仅B站手工文章支持投稿参数",403)
            if r["revision"]!=body.expected_revision or r["status"] not in ("pending","approved","rejected") or self.channel(r["channel_id"])["revision"]!=r["channel_revision"]:
                raise Problem("REVISION_CONFLICT","草稿或渠道版本已变化",409)
            tags=[x.strip() for x in body.tags]
            if len(set(tags))!=len(tags) or any(not t or len(t)>20 or "," in t or any(ord(ch)<32 for ch in t) for t in tags):
                raise Problem("INVALID_ARGUMENT","标签须唯一、非空、最多20字且无逗号/控制字符")
            p={"category":body.category,"summary":body.summary.strip(),"tags":",".join(tags),"original":int(body.original),"close_reply":int(body.close_reply)}
            if len(p["summary"])<200:raise Problem("INVALID_ARGUMENT","简介至少200字")
            self.article_payload(r,p)
            self.db.execute("INSERT INTO bilibili_article_params VALUES(?,?,?,?,?,?) ON CONFLICT(outbox_id) DO UPDATE SET category=excluded.category,summary=excluded.summary,tags=excluded.tags,original=excluded.original,close_reply=excluded.close_reply",(oid,*p.values()))
            self.db.execute("UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE id=?",(now(),oid))
        return self.view(self.outbox(oid))

    def approved_article(self,oid,revision):
        r=self.outbox(oid)
        if r["status"]!="approved" or r["mode"]!="manual":raise Problem("APPROVAL_REQUIRED","只允许复制已批准手工草稿",409)
        self.validate_send(r,revision)
        p=self.article_params(oid)
        return {"text":(r["title"]+"\n\n" if r["title"] else "")+PREFIX+r["content"],"payload":self.article_payload(r,p) if p else None,"manual":True}

    def submit_article(self,oid,body):
        self.reject_redacted_draft(oid)
        with self.db.tx():
            r=self.outbox(oid)
            if r["status"]!="approved" or r["platform"]!="bilibili" or r["mode"]!="manual":raise Problem("APPROVAL_REQUIRED","仅已批准结构化文章可登记人工提交",409)
            c=self.validate_send(r,body.expected_revision)
            p=self.article_params(oid)
            if not p:raise Problem("INVALID_ARGUMENT","请先配置文章投稿参数")
            self.article_payload(r,p)
            a=self.account_for(c)
            if self.db.one("SELECT outbox_id FROM bilibili_submissions WHERE account_id=? AND article_id=?",(a["id"],body.article_id)):
                raise Problem("IDEMPOTENCY_CONFLICT","该账号文章ID已登记",409)
            if not body.note.strip():raise Problem("INVALID_ARGUMENT","请填写人工核实说明")
            self.reserve(c,"manual",oid)
            stamp=now()
            self.db.execute("INSERT INTO bilibili_submissions VALUES(?,?,?,?,'submitted',1,?,?,?)",(oid,a["id"],body.article_id,r["approved_digest"],body.note.strip(),stamp,stamp))
            self.db.execute("UPDATE outbox SET status='manual_done',resolution_note=?,revision=revision+1,updated_at=? WHERE id=?",(body.note.strip(),stamp,oid))
        return self.view(self.outbox(oid))

    def article_status(self,oid,body):
        self.reject_redacted_draft(oid)
        self.outbox(oid)
        with self.db.tx():
            s=require(self.db.one("SELECT * FROM bilibili_submissions WHERE outbox_id=?",(oid,)))
            allowed={"submitted":("reviewing","published","rejected"),"reviewing":("published","rejected")}
            if s["revision"]!=body.expected_revision or body.state not in allowed.get(s["state"],()):
                raise Problem("REVISION_CONFLICT","投稿记录状态或版本已变化",409)
            if not body.note.strip():raise Problem("INVALID_ARGUMENT","请填写人工核实说明")
            self.db.execute("UPDATE bilibili_submissions SET state=?,note=?,revision=revision+1,updated_at=? WHERE outbox_id=?",(body.state,body.note.strip(),now(),oid))
        return self.view(self.outbox(oid))

    def draft_policy(self,aid):
        p=self.db.one("SELECT * FROM channel_draft_policy WHERE account_id=?",(aid,)) or {"account_id":aid,"enabled":0,"daily_limit":0,"revision":0}
        used=self.db.one("SELECT COUNT(*) n FROM channel_draft_generations WHERE account_id=? AND created_at LIKE ?",(aid,now()[:10]+"%"))["n"]
        return {**p,"used":used,"simulation":True}

    def save_draft_policy(self,aid,body):
        self.check()
        with self.db.tx():
            a=self.account(aid);p=self.draft_policy(aid)
            if a["mode"] not in ("mock","manual"):raise Problem("CHANNEL_SCOPE","仅本地渠道支持Mock草稿",403)
            if p["revision"]!=body.expected_revision or a["revision"]!=body.expected_account_revision:
                raise Problem("REVISION_CONFLICT","账户或生成策略已变化",409)
            if body.enabled and (not a["enabled"] or not a["allow_write"] or not body.daily_limit):
                raise Problem("INVALID_ARGUMENT","启用需要账户写权限及正数生成额度")
            self.db.execute("INSERT INTO channel_draft_policy VALUES(?,?,?,1) ON CONFLICT(account_id) DO UPDATE SET enabled=excluded.enabled,daily_limit=excluded.daily_limit,revision=channel_draft_policy.revision+1",(aid,int(body.enabled),body.daily_limit))
            self.db.execute("UPDATE outbox SET status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE status='approved' AND id IN (SELECT outbox_id FROM channel_draft_generations WHERE account_id=?)",(now(),aid))
        return self.draft_policy(aid)

    def generation_guard(self,c):
        self.check()
        self.live(c["id"],True)
        a=self.account_for(c)
        p=self.draft_policy(a["id"])
        if c["mode"] not in ("mock","manual") or not p["enabled"]:
            raise Problem("CHANNEL_DISABLED","本地草稿生成策略未启用",409)
        b=self.binding(c["id"])["binding"]
        if not b:raise Problem("CHANNEL_SCOPE","请先绑定角色",409)
        role=self.svc.character(b["character_id"])
        m=self.svc.model(role["model_profile_id"])
        if not m["enabled"] or m["provider"]!="mock":
            raise Problem("CHANNEL_BLOCKED","当前仅支持已启用Mock模型，不调用真实模型",409)
        return a,p,role,m

    def generation_current(self,c,r):
        self.models.current(c,r)
        g=self.db.one("SELECT * FROM channel_draft_generations WHERE outbox_id=?",(r["id"],))
        if not g:return
        a,p,role,m=self.generation_guard(c)
        if any(g[k]!=v for k,v in {"account_id":a["id"],"policy_revision":p["revision"],"character_id":role["id"],"character_revision":role["revision"],"model_id":m["id"],"model_revision":m["revision"]}.items()):
            raise Problem("REVISION_CONFLICT","生成授权或角色模型版本已变化，请新建草稿",409)

    def generate_draft(self,cid,body):
        with self.db.tx():
            return self._generate_draft(cid,body)

    def _generate_draft(self,cid,body):
        oid=str(body.id)
        source_id=str(body.source_id) if body.source_id else None
        topic=body.topic.strip()
        request_hash=hashlib.sha256(encode([cid,body.expected_revision,body.expected_policy_revision,source_id,topic]).encode()).hexdigest()
        c=self.channel(cid)
        a,p,role,m=self.generation_guard(c)
        if c["revision"]!=body.expected_revision or p["revision"]!=body.expected_policy_revision:
            raise Problem("REVISION_CONFLICT","渠道或生成策略已变化",409)
        old=self.db.one("SELECT * FROM channel_draft_generations WHERE outbox_id=?",(oid,))
        if old:
            if old["input_digest"]!=request_hash:raise Problem("IDEMPOTENCY_CONFLICT","生成ID已使用",409)
            row=self.outbox(oid)
            self.generation_current(c,row)
            return self.view(row)
        if self.db.one("SELECT id FROM outbox WHERE id=?",(oid,)) or self.db.one("SELECT id FROM channel_model_attempts WHERE id=?",(oid,)):raise Problem("IDEMPOTENCY_CONFLICT","草稿ID已使用",409)
        if p["used"]>=p["daily_limit"]:raise Problem("CHANNEL_LIMIT","账户每日草稿生成额度已用完",429)
        if bool(source_id)==bool(topic) or (c["platform"]=="qq" and not source_id) or (c["platform"]=="bilibili" and source_id):
            raise Problem("INVALID_ARGUMENT","请选择单一有效消息或主题")
        self.validate_source(c,source_id,True)
        if c["platform"]=="qq" and self.db.one("SELECT id FROM outbox WHERE channel_id=? AND source_id=?",(cid,source_id)):
            raise Problem("DUPLICATE_DRAFT","此QQ来源已有草稿",409)
        value=self.db.one("SELECT content FROM inbound_events WHERE id=? AND channel_id=?",(source_id,cid))["content"] if source_id else topic
        # Deterministic local fixture, never a real model or prompt execution.
        excerpt=" ".join(value.split())[:40]
        name=" ".join(role["name"].split())[:24]
        friendly=any(x in role["style"] for x in ("活泼","温柔","轻松","亲切"))
        lead="你好呀，" if friendly else "你好，"
        title=""
        if c["platform"]=="bilibili":
            title="Mock文章："+excerpt[:30]
            content=f"【Mock / {name}】关于「{excerpt}」的本地文章草稿。"+("这是离线示例段落，用于验证文章组织、人工修改、投稿参数和审核流程。实际观点、事实、引用及正文请由用户补充核实。本段不是实际模型生成的文章，也未发布。"*4)
        elif source_id:content=f"【Mock / {name}】{lead}收到「{excerpt}」。这是一条本地模拟回复，请审核后修改。"
        else:content=f"【Mock / {name}】{lead}关于「{excerpt}」的本地模拟帖子，请补充实际内容后审核。"
        if c["platform"]=="x":
            while sum(1 if ord(x)<128 else 2 for x in PREFIX+content)>280:content=content[:-1]
        self.check_text(c,title,content)
        stamp=now()
        self.db.execute("INSERT INTO outbox(id,channel_id,channel_revision,platform,mode,account_id,destination,title,content,source_id,status,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',1,?,?)",(oid,cid,c["revision"],c["platform"],c["mode"],c["account_id"],c["destination"],title,content,source_id,stamp,stamp))
        self.db.execute("INSERT INTO channel_draft_generations VALUES(?,?,?,?,?,?,?,?,?)",(oid,a["id"],role["id"],role["revision"],m["id"],m["revision"],p["revision"],request_hash,stamp))
        return self.view(self.outbox(oid))

    def check_text(self,c,title,content):
        if not content.strip():
            raise Problem("INVALID_ARGUMENT","草稿不能为空")
        if c["platform"]=="x" and sum(1 if ord(x)<128 else 2 for x in PREFIX+content)>280:
            raise Problem("INVALID_ARGUMENT","X草稿含AI标识超过保守280字符权重")
        if c["platform"]=="qq" and len(content)>1000:
            raise Problem("INVALID_ARGUMENT","QQ草稿最多1000字符")
        if c["platform"]=="bilibili" and not title.strip():
            raise Problem("INVALID_ARGUMENT","B站文章需要标题")

    def drafts(self):
        rows=self.db.all("SELECT o.* FROM outbox o JOIN channels c ON c.id=o.channel_id WHERE c.owner_id=? ORDER BY o.created_at DESC,o.id LIMIT 100",(OWNER,))
        return {"items":[self.view(r) for r in rows]}

    def view(self,row):
        meta=self.qq_source(row["source_id"])
        attempt=self.db.one("SELECT estimated_micros,state FROM x_sandbox_attempts WHERE channel_id=? AND op='write' AND reference_id=?",(row["channel_id"],row["id"]))
        c=self.channel(row["channel_id"])
        policy=self.x_policy(self.account_for(c)["id"]) if c["platform"]=="x" and c["mode"]=="mock" and c["revision"]==row["channel_revision"] else None
        estimate=policy["identity_micros"]+policy["write_micros"] if policy and policy["enabled"] else None
        redaction=self.db.one("SELECT redacted_at FROM channel_draft_redactions WHERE outbox_id=?",(row["id"],))
        p=None if redaction else self.article_params(row["id"])
        return {**row,"redacted_at":redaction["redacted_at"] if redaction else None,"scheduled_generation":self.db.one("SELECT job_id,scheduled_at,recorded_at FROM channel_schedule_occurrences WHERE outbox_id=?",(row["id"],)),"model_generation":self.db.one("SELECT character_id,model_id,model_revision,currency,tokens,nanos,input_tokens,output_tokens,actual_nanos,state FROM channel_model_attempts WHERE id=?",(row["id"],)),"mock_generation":self.db.one("SELECT character_id,character_revision,model_id,model_revision,created_at FROM channel_draft_generations WHERE outbox_id=?",(row["id"],)),"bilibili_params":p,"bilibili_submission":self.db.one("SELECT article_id,state,revision,note,created_at,updated_at FROM bilibili_submissions WHERE outbox_id=?",(row["id"],)),"review_digest":self.review_digest(row),"x_sandbox_estimate":estimate,"x_sandbox_attempt":attempt,"send_text":"[正文已逻辑脱敏]" if redaction else PREFIX+row["content"],"current_channel_revision":self.channel(row["channel_id"])["revision"],"qq_reply_preview":qq.reply(meta,PREFIX+row["content"]) if meta and not redaction else None,"qq_expires_at":meta["expires_at"] if meta else None}

    def create(self,oid,cid,title,content,source_id):
        c=self.channel(cid)
        self.check_text(c,title,content)
        self.validate_source(c,source_id)
        with self.db.tx():
            if self.db.one("SELECT id FROM channel_model_attempts WHERE id=?",(oid,)):raise Problem("IDEMPOTENCY_CONFLICT","生成ID已使用",409)
            existing=self.db.one("SELECT * FROM outbox WHERE id=?",(oid,))
            if existing:
                self.reject_redacted_draft(oid)
                if any(existing[k]!=v for k,v in {"channel_id":cid,"title":title,"content":content,"source_id":source_id}.items()):
                    raise Problem("IDEMPOTENCY_CONFLICT","草稿ID已使用",409)
                return self.view(existing)
            if c["platform"]=="qq" and self.db.one("SELECT id FROM outbox WHERE channel_id=? AND source_id=?",(cid,source_id)):
                raise Problem("DUPLICATE_DRAFT","此QQ来源已有草稿",409)
            self.db.execute("INSERT INTO outbox(id,channel_id,channel_revision,platform,mode,account_id,destination,title,content,source_id,status,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',1,?,?)",(oid,cid,c["revision"],c["platform"],c["mode"],c["account_id"],c["destination"],title,content,source_id,now(),now()))
            return self.view(self.outbox(oid))

    def edit(self,oid,revision,title,content):
        self.reject_redacted_draft(oid)
        with self.db.tx():
            r=self.outbox(oid)
            if r["revision"]!=revision or r["status"] not in ("pending","approved","rejected"):
                raise Problem("REVISION_CONFLICT","草稿状态或版本已变化",409)
            c=self.channel(r["channel_id"])
            if c["revision"]!=r["channel_revision"]:
                raise Problem("REVISION_CONFLICT","目标已变化，请新建草稿",409)
            self.check_text(c,title,content)
            self.db.execute("UPDATE outbox SET title=?,content=?,status='pending',approved_digest=NULL,approved_until=NULL,revision=revision+1,updated_at=? WHERE id=?",(title,content,now(),oid))
        return self.view(self.outbox(oid))

    def review(self,oid,revision,decision,review_digest):
        self.reject_redacted_draft(oid)
        with self.db.tx():
            r=self.outbox(oid)
            if r["revision"]!=revision or r["status"] not in ("pending","approved","rejected") or review_digest!=self.review_digest(r):
                raise Problem("REVISION_CONFLICT","草稿内容或审核版本已变化",409)
            if decision=="approve":
                self.check()
                c=self.live(r["channel_id"],True)
                if c["revision"]!=r["channel_revision"]:
                    raise Problem("REVISION_CONFLICT","目标已变化，请新建草稿",409)
                self.validate_source(c,r["source_id"],True)
                self.generation_current(c,r)
                if c["platform"]=="x" and c["mode"]=="mock" and self.x_policy(self.account_for(c)["id"])["enabled"]:
                    self.sandbox_guard(c,True)
                    if c["destination"]!="public":raise Problem("CHANNEL_SCOPE","X沙箱发布目标必须为public",409)
                if c["platform"]=="bilibili" and len(r["content"].strip())<200:
                    raise Problem("INVALID_ARGUMENT","B站纯文本文章正文至少200字符")
            if decision=="approve" and self.article_params(oid):self.article_payload(r,self.article_params(oid))
            until=stamp_after(10)
            meta=self.qq_source(r["source_id"])
            if meta:until=min(until,meta["expires_at"])
            self.db.execute("UPDATE outbox SET status=?,approved_digest=?,approved_until=?,revision=revision+1,updated_at=? WHERE id=?",("approved" if decision=="approve" else "rejected",review_digest if decision=="approve" else None,until if decision=="approve" else None,now(),oid))
        return self.view(self.outbox(oid))

    def validate_send(self,r,revision=None):
        self.reject_redacted_draft(r["id"])
        self.check()
        c=self.live(r["channel_id"],True)
        if revision is not None and r["revision"]!=revision:
            raise Problem("REVISION_CONFLICT","草稿版本变化",409)
        if c["revision"]!=r["channel_revision"] or r["approved_digest"]!=self.review_digest(r) or not r["approved_until"] or r["approved_until"]<=now():
            raise Problem("APPROVAL_REQUIRED","授权已变化或过期",409)
        self.validate_source(c,r["source_id"],True)
        self.generation_current(c,r)
        return c

    async def send(self,oid,revision,mock_outcome):
        with self.db.tx():
            r=self.outbox(oid)
            if r["status"]!="approved":
                raise Problem("APPROVAL_REQUIRED","仅已审核草稿可发送；已尝试的请求不可重试",409)
            c=self.validate_send(r,revision)
            if c["mode"]=="manual":
                raise Problem("CHANNEL_MANUAL","此渠道仅支持手工提交",409)
            if mock_outcome!="sent" and c["mode"]!="mock":
                raise Problem("INVALID_ARGUMENT","真实渠道不能注入模拟结果")
            day=now()[:10]+"%"
            count=self.db.one("SELECT COUNT(*) n FROM outbox WHERE attempted_at LIKE ?",(day,))["n"]
            if count>=5:
                raise Problem("CHANNEL_LIMIT","每日发送尝试已达上限",429)
            x_attempt=None;x_policy=None
            if c["platform"]=="x" and c["mode"]=="mock" and self.x_policy(self.account_for(c)["id"])["enabled"]:
                if c["destination"]!="public":raise Problem("CHANNEL_SCOPE","X沙箱发布目标必须为public",409)
                x_attempt,x_policy=self.sandbox_reserve(c,"write",oid)
            self.reserve(c,"write",oid)
            self.db.execute("UPDATE outbox SET status='sending',attempted_at=?,revision=revision+1,updated_at=? WHERE id=?",(now(),now(),oid))
        status="sent";external=None;error=None
        try:
            if x_attempt:
                adapter=self.sandbox_adapter(x_policy,outcome=mock_outcome,receipt=str(int(oid.replace("-",""),16) % 10**24))
                token=await adapter.identity(c["account_id"])
                self.sandbox_recheck(c,x_policy,True)
                self.validate_send(self.outbox(oid))
                external="mock-x-"+await adapter.publish(PREFIX+r["content"],token)
            elif c["mode"]=="mock":
                meta=self.qq_source(r["source_id"])
                if meta:qq.reply(meta,PREFIX+r["content"]) # validate exact passive-only payload; no HTTP
                status=mock_outcome
                external="mock-"+uid() if status=="sent" else None
                error=None if status=="sent" else "MOCK_"+status.upper()
            else:
                token=await self.x.identity(c["account_id"])
                self.validate_send(self.outbox(oid))
                external=await self.x.publish(PREFIX+r["content"],token)
        except ChannelError as e:
            status="unknown" if e.unknown else "failed";error=e.code
        except Problem as e:
            status="failed";error=e.code
        except BaseException:
            # A cancellation or process exit after claim is never safe to replay.
            with self.db.tx():
                self.db.execute("UPDATE outbox SET status='unknown',error_code='INTERRUPTED',revision=revision+1,updated_at=? WHERE id=? AND status='sending'",(now(),oid))
                if x_attempt:self.db.execute("UPDATE x_sandbox_attempts SET state='unknown' WHERE id=?",(x_attempt,))
            raise
        with self.db.tx():
            if x_attempt:self.db.execute("UPDATE x_sandbox_attempts SET state=? WHERE id=?",("completed" if status=="sent" else status,x_attempt))
            self.db.execute("UPDATE outbox SET status=?,external_id=?,error_code=?,revision=revision+1,updated_at=? WHERE id=? AND status='sending'",(status,external,error,now(),oid))
        return self.view(self.outbox(oid))

    def resolve(self,oid,revision,decision,note):
        self.reject_redacted_draft(oid)
        with self.db.tx():
            r=self.outbox(oid)
            if r["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","草稿状态变化",409)
            if r["status"]=="unknown" and decision in ("confirmed_sent","confirmed_failed"):
                target=decision
            elif r["mode"]=="manual" and r["status"]=="approved" and decision=="manual_done":
                if self.article_params(oid):raise Problem("INVALID_ARGUMENT","结构化文章须登记文章ID及人工提交状态",409)
                c=self.validate_send(r,revision)
                self.reserve(c,"manual",oid)
                target="manual_done"
            else:
                raise Problem("INVALID_ARGUMENT","当前状态不能人工标记",409)
            if not note.strip():
                raise Problem("INVALID_ARGUMENT","请填写人工核实说明")
            self.db.execute("UPDATE outbox SET status=?,resolution_note=?,revision=revision+1,updated_at=? WHERE id=?",(target,note,now(),oid))
        return self.view(self.outbox(oid))
