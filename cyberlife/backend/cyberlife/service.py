import asyncio
import json
from .storage import Store, OWNER, MOCK, ACTIVE, TERMINAL, uid, now, encode
from .providers import ModelRequest, MockProvider
from .gateway import OpenAICompatible, GatewayError


class Problem(Exception):
    def __init__(self, code, message, status=400, retryable=False):
        self.code, self.message, self.status, self.retryable = code,message,status,retryable
        super().__init__(message)


def require(row):
    if row is None:
        raise Problem("NOT_FOUND","资源不存在",404)
    return row


class ChatService:
    def __init__(self, store, settings, provider=None, gateway=None):
        self.db, self.settings = store,settings
        self.provider = provider or MockProvider()
        self.gateway = gateway or OpenAICompatible()
        self.probe_lock = asyncio.Lock()
        self.slots = asyncio.Semaphore(settings.max_parallel_runs)
        self.tasks = {}
        self.closing = False

    def conversation(self,cid):
        return require(self.db.one("SELECT * FROM conversations WHERE id=? AND owner_id=? AND archived_at IS NULL",(cid,OWNER)))

    def run(self,rid):
        return require(self.db.one("SELECT r.* FROM runs r JOIN conversations c ON c.id=r.conversation_id WHERE r.id=? AND c.owner_id=?",(rid,OWNER)))

    def character(self,cid):
        return require(self.db.one("SELECT * FROM characters WHERE id=? AND owner_id=?",(cid,OWNER)))

    def model(self,mid):
        return require(self.db.one("SELECT * FROM model_profiles WHERE id=? AND owner_id=?",(mid,OWNER)))

    def create_model(self,draft):
        mid=uid()
        self.db.execute("INSERT INTO model_profiles(id,owner_id,label,provider,model_name,context_tokens,temperature,max_output_tokens,enabled,revision,base_url,secret_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (mid,OWNER,draft["label"],"openai_compatible",draft["model_name"],draft["context_tokens"],draft["temperature"],draft["max_output_tokens"],0,1,draft["base_url"],draft["secret_ref"]))
        return self.model(mid)

    def update_model(self,mid,revision,draft):
        with self.db.tx():
            old=self.model(mid)
            if old["provider"]=="mock":
                raise Problem("INVALID_ARGUMENT","默认 Mock 不允许修改")
            if old["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","模型配置已修改，请刷新",409)
            self.db.execute("UPDATE model_profiles SET label=?,model_name=?,context_tokens=?,temperature=?,max_output_tokens=?,enabled=?,base_url=?,secret_ref=?,revision=revision+1 WHERE id=?",
                tuple(draft[k] for k in ("label","model_name","context_tokens","temperature","max_output_tokens","enabled","base_url","secret_ref"))+(mid,))
        return self.model(mid)

    def create_character(self, draft):
        self.model(draft["model_profile_id"])
        stamp, cid = now(),uid()
        self.db.execute("INSERT INTO characters VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid,OWNER,draft["name"],draft["persona"],draft["style"],draft["background"],draft["boundaries"],draft["model_profile_id"],int(draft["enabled"]),None,1,stamp,stamp))
        return self.character(cid)

    def update_character(self,cid,revision,fields):
        with self.db.tx():
            old = self.character(cid)
            if old["archived_at"] or old["revision"] != revision:
                raise Problem("REVISION_CONFLICT","角色已修改或归档",409)
            merged = {**old,**fields}
            self.model(merged["model_profile_id"])
            if sum(len(merged[k]) for k in ("persona","style","background","boundaries"))>12000:
                raise Problem("INVALID_ARGUMENT","角色配置无效")
            self.db.execute("UPDATE characters SET name=?,persona=?,style=?,background=?,boundaries=?,model_profile_id=?,enabled=?,revision=revision+1,updated_at=? WHERE id=?",
                tuple(merged[k] for k in ("name","persona","style","background","boundaries","model_profile_id","enabled"))+(now(),cid))
        return self.character(cid)

    def archive_character(self,cid,revision):
        with self.db.tx():
            old = self.character(cid)
            if old["revision"] != revision or old["archived_at"]:
                raise Problem("REVISION_CONFLICT","角色版本冲突",409)
            self.db.execute("UPDATE characters SET archived_at=?,enabled=0,revision=revision+1,updated_at=? WHERE id=?",(now(),now(),cid))
        return self.character(cid)

    def create_conversation(self,title,member):
        with self.db.tx():
            ch = self.character(member)
            if not ch["enabled"] or ch["archived_at"]:
                raise Problem("INVALID_ARGUMENT","角色不可用")
            cid = uid()
            self.db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?)",(cid,OWNER,"private",title,now(),None,1))
            self.db.execute("INSERT INTO members VALUES(?,?,?,?,NULL)",(cid,member,now(),1))
        return self.conversation(cid)

    def next_seq(self,cid):
        return self.db.one("SELECT COALESCE(MAX(seq),0)+1 AS n FROM messages WHERE conversation_id=?",(cid,))["n"]

    def snapshot(self,cid):
        ch = require(self.db.one("SELECT c.* FROM characters c JOIN members m ON c.id=m.character_id WHERE m.conversation_id=? AND m.left_at IS NULL AND c.owner_id=?",(cid,OWNER)))
        if not ch["enabled"] or ch["archived_at"]:
            raise Problem("INVALID_ARGUMENT","角色不可用")
        model = require(self.db.one("SELECT * FROM model_profiles WHERE id=? AND owner_id=? AND enabled=1",(ch["model_profile_id"],OWNER)))
        return {"character":ch,"model":model}

    def approve(self,snapshot,model_id,model_revision):
        model=snapshot["model"]
        if model["provider"]!="mock" and (model_id!=model["id"] or model_revision!=model["revision"]):
            raise Problem("APPROVAL_REQUIRED","需要确认当前模型地址及配置版本后再发送",403)

    def check_capacity(self,cid):
        if self.closing:
            raise Problem("QUEUE_FULL","服务正在关闭",429,True)
        if self.db.one("SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','cancel_requested')",(cid,)):
            raise Problem("RUN_BUSY","会话已有运行",409,True)
        if len(self.tasks) >= self.settings.max_parallel_runs+self.settings.queue_capacity:
            raise Problem("QUEUE_FULL","运行队列已满",429,True)

    def create_run(self,cid,mid,snapshot,retry_of=None,retry_key=None):
        rid = uid()
        self.db.execute("INSERT INTO runs(id,conversation_id,trigger_message_id,status,created_at,retry_of,retry_key) VALUES(?,?,?,?,?,?,?)",(rid,cid,mid,"queued",now(),retry_of,retry_key))
        self.db.execute("INSERT INTO turns(id,run_id,turn_index,character_id,character_revision,model_snapshot_json,status) VALUES(?,?,?,?,?,?,?)",(uid(),rid,1,snapshot["character"]["id"],snapshot["character"]["revision"],encode(snapshot),"queued"))
        self.db.event(rid,"run.queued",status="queued")
        return rid

    def submit(self,cid,client_id,content,approved_model_id=None,approved_model_revision=None):
        self.conversation(cid)
        if not content.strip() or len(content)>self.settings.max_input_chars:
            raise Problem("INVALID_ARGUMENT","消息为空或超过长度限制")
        with self.db.tx():
            previous = self.db.one("SELECT m.id,m.content,r.id AS run_id FROM messages m JOIN runs r ON r.trigger_message_id=m.id AND r.retry_of IS NULL WHERE m.conversation_id=? AND m.client_message_id=?",(cid,client_id))
            if previous:
                if previous["content"]!=content:
                    raise Problem("IDEMPOTENCY_CONFLICT","相同消息ID的内容不同",409)
                return self.accepted(previous["run_id"])
            self.check_capacity(cid)
            snap = self.snapshot(cid)
            self.approve(snap,approved_model_id,approved_model_revision)
            mid = uid()
            self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",(mid,cid,self.next_seq(cid),"user",None,"我",content,"committed",client_id,None,now()))
            rid = self.create_run(cid,mid,snap)
            self.db.execute("UPDATE messages SET run_id=? WHERE id=?",(rid,mid))
        self.schedule(rid)
        return self.accepted(rid)

    def accepted(self,rid):
        row = self.run(rid)
        return {"message_id":row["trigger_message_id"],"run_id":rid,"status":row["status"]}

    def retry(self,rid,key,approved_model_id=None,approved_model_revision=None):
        with self.db.tx():
            old = self.run(rid)
            previous = self.db.one("SELECT id FROM runs WHERE retry_of=? AND retry_key=?",(rid,key))
            if previous:
                return self.accepted(previous["id"])
            if old["status"] not in ("failed","interrupted"):
                raise Problem("INVALID_ARGUMENT","仅失败或中断的运行可重试",409)
            cid = old["conversation_id"]
            self.conversation(cid)
            self.check_capacity(cid)
            latest = self.db.one("SELECT id FROM messages WHERE conversation_id=? AND sender_kind='user' ORDER BY seq DESC LIMIT 1",(cid,))
            if latest["id"] != old["trigger_message_id"]:
                raise Problem("INVALID_ARGUMENT","旧消息已被后续会话覆盖，请重新发送",409)
            if self.db.one("SELECT id FROM runs WHERE trigger_message_id=? AND status='completed'",(old["trigger_message_id"],)):
                raise Problem("INVALID_ARGUMENT","该消息已经完成",409)
            snap=self.snapshot(cid)
            self.approve(snap,approved_model_id,approved_model_revision)
            new = self.create_run(cid,old["trigger_message_id"],snap,rid,key)
        self.schedule(new)
        return self.accepted(new)

    def schedule(self,rid):
        task = asyncio.create_task(self.worker(rid))
        self.tasks[rid] = task
        task.add_done_callback(lambda _: self.tasks.pop(rid,None))

    def cancel(self,rid):
        with self.db.tx():
            row = self.run(rid)
            if row["status"] in ACTIVE:
                self.finish(rid,"cancelled","CANCELLED")
        task = self.tasks.get(rid)
        if task and not task.done():
            task.cancel()
        return self.run(rid)

    def finish(self,rid,status,error=None):
        # Caller owns transaction. Never change a terminal run.
        row = self.run(rid)
        if row["status"] not in ACTIVE:
            return
        self.db.execute("UPDATE runs SET status=?,error_code=?,ended_at=? WHERE id=?",(status,error,now(),rid))
        self.db.execute("UPDATE turns SET status=?,error_code=? WHERE run_id=? AND status!='completed'",(status,error,rid))
        self.db.execute("UPDATE usage SET status='unknown' WHERE status='reserved' AND turn_id IN (SELECT id FROM turns WHERE run_id=?)",(rid,))
        self.db.event(rid,"run."+status,status=status,error_code=error)

    def reserve(self,turn,amount):
        stamp=now()
        for prefix,limit in ((stamp[:10],self.settings.daily_token_limit),(stamp[:7],self.settings.monthly_token_limit)):
            consumed=self.db.one("SELECT COALESCE(SUM(reserved_tokens),0) AS n FROM usage WHERE created_at LIKE ?",(prefix+"%",))["n"]
            if consumed+amount>limit:
                raise Problem("BUDGET_EXCEEDED","本地 token 预算不足",429)
        self.db.execute("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?,?)",(uid(),turn,1,None,None,None,None,"reserved",amount,stamp))

    async def worker(self,rid):
        try:
            async with self.slots:
                with self.db.tx():
                    run=self.run(rid)
                    if run["status"]!="queued":
                        return
                    turn=require(self.db.one("SELECT * FROM turns WHERE run_id=?",(rid,)))
                    snap=json.loads(turn["model_snapshot_json"])
                    ch,model=snap["character"],snap["model"]
                    current=self.model(model["id"])
                    if not current["enabled"] or current["revision"]!=model["revision"]:
                        raise Problem("REVISION_CONFLICT","排队期间模型配置已修改",409)
                    cid=run["conversation_id"]
                    trigger=require(self.db.one("SELECT seq FROM messages WHERE id=?",(run["trigger_message_id"],)))
                    history=list(reversed(self.db.all("SELECT sender_kind,content FROM messages WHERE conversation_id=? AND status='committed' AND seq<=? ORDER BY seq DESC LIMIT 100",(cid,trigger["seq"]))))
                    limit=min(model["max_output_tokens"],self.settings.max_output_tokens)
                    size=lambda x:len(x.encode("utf-8"))
                    base=sum(size(ch[k]) for k in ("name","persona","style","background","boundaries"))+256
                    estimate=lambda:base+sum(size(x["content"])+16 for x in history)+limit
                    while len(history)>1 and estimate()>model["context_tokens"]:
                        history.pop(0)
                    if estimate()>model["context_tokens"]:
                        raise Problem("CONTEXT_LIMIT","角色或当前消息超过上下文限制",422)
                    self.reserve(turn["id"],estimate())
                    token=uid()
                    self.db.execute("UPDATE runs SET status='running',current_turn=1,execution_token=?,started_at=? WHERE id=?",(token,now(),rid))
                    self.db.execute("UPDATE turns SET status='running' WHERE id=?",(turn["id"],))
                    self.db.event(rid,"run.started",status="running")
                    self.db.event(rid,"turn.started",character_id=ch["id"],turn_index=1)
                parts=[]
                output_size=0
                finished=False
                usage=None
                adapter=self.provider if model["provider"]=="mock" else self.gateway
                async with asyncio.timeout(self.settings.turn_timeout_sec):
                    async for event in adapter.stream(ModelRequest(ch,history,limit,model)):
                        if finished:
                            raise Problem("PROVIDER_ERROR","终止事件后出现额外数据",502)
                        if event.kind=="finish":
                            finished=True
                        elif event.kind=="usage":
                            usage=event.usage
                        elif event.kind=="delta":
                            output_size+=size(event.delta)
                            if output_size>(limit if model["provider"]=="mock" else min(262144,limit*32)):
                                raise Problem("CONTEXT_LIMIT","输出超出本地安全限制",422)
                            parts.append(event.delta)
                            with self.db.tx():
                                live=self.run(rid)
                                if live["status"]!="running" or live["execution_token"]!=token:
                                    return
                                self.db.event(rid,"message.delta",delta=event.delta,character_id=ch["id"],turn_index=1)
                        else:
                            raise Problem("PROVIDER_ERROR","未知模型事件",502)
                if not finished or not parts:
                    raise Problem("PROVIDER_ERROR","模型未正常结束",502)
                with self.db.tx():
                    live=self.run(rid)
                    if live["status"]!="running" or live["execution_token"]!=token:
                        return
                    mid=uid()
                    self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?)",(mid,cid,self.next_seq(cid),"character",ch["id"],ch["name"],"".join(parts),"committed",None,rid,now()))
                    self.db.execute("UPDATE turns SET status='completed',message_id=? WHERE id=?",(mid,turn["id"]))
                    if model["provider"]=="mock":
                        self.db.execute("UPDATE usage SET status='mock_estimate' WHERE turn_id=?",(turn["id"],))
                    elif usage is not None:
                        self.db.execute("UPDATE usage SET status='reported',input_tokens=?,output_tokens=?,reserved_tokens=? WHERE turn_id=?",(usage[0],usage[1],sum(usage),turn["id"]))
                    else:
                        self.db.execute("UPDATE usage SET status='unknown' WHERE turn_id=?",(turn["id"],))
                    self.db.event(rid,"message.committed",message_id=mid,character_id=ch["id"],turn_index=1)
                    self.finish(rid,"completed")
        except asyncio.CancelledError:
            with self.db.tx():
                self.finish(rid,"cancelled","CANCELLED")
            raise
        except Exception as error:
            code=error.code if isinstance(error,(Problem,GatewayError)) else "NETWORK_TIMEOUT" if isinstance(error,TimeoutError) else "STORAGE_ERROR" if isinstance(error,__import__("sqlite3").Error) else "PROVIDER_ERROR"
            with self.db.tx():
                self.finish(rid,"failed",code)

    async def shutdown(self):
        self.closing=True
        pending=list(self.tasks.values())
        for rid in list(self.tasks):
            self.cancel(rid)
        if pending:
            await asyncio.gather(*pending,return_exceptions=True)
