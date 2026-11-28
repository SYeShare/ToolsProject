from contextlib import asynccontextmanager, contextmanager
import asyncio
import secrets
import sqlite3
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID
from fastapi import FastAPI, Request, Depends, Query, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from .config import Settings
from .storage import Store, OWNER, TERMINAL, uid, encode, now
from .service import ChatService, Problem
from .scheduler import Scheduler
from .channels import Channels
from .gateway import normalize_model_url, valid_ref, GatewayError
from .presets import PRESETS
from .lifecycle import IDENTITY, proof
from . import __version__


@contextmanager
def instance_lock(root):
    root.mkdir(parents=True,exist_ok=True)
    with (root / "instance.lock").open("a+b") as lock:
        if __import__("os").name=="nt":
            import msvcrt
            lock.seek(0,2)
            if lock.tell()==0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(lock,fcntl.LOCK_UN)


class StrictModel(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=False)


class CharacterDraft(StrictModel):
    name: str=Field(min_length=1,max_length=64)
    persona: str=Field(default="",max_length=12000)
    style: str=Field(default="",max_length=12000)
    background: str=Field(default="",max_length=12000)
    boundaries: str=Field(default="",max_length=12000)
    model_profile_id: str="mock-default"
    enabled: bool=True

    @model_validator(mode="after")
    def check(self):
        if not self.name.strip() or sum(len(getattr(self,k)) for k in ("persona","style","background","boundaries"))>12000:
            raise ValueError("Invalid character fields")
        return self


class CharacterPatch(StrictModel):
    expected_revision: int=Field(ge=1)
    changed_fields: dict


class Archive(StrictModel):
    expected_revision: int=Field(ge=1)


class JobConfig(StrictModel):
    conversation_id: UUID
    title: str=Field(min_length=1,max_length=80)
    content: str=Field(min_length=1,max_length=500)
    kind: Literal["greeting","reminder"]="greeting"
    frequency: Literal["daily","once"]="daily"
    local_date: date | None=None
    clock: str=Field(pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    offset_minutes: int=Field(default=480,ge=-720,le=840,strict=True)
    quiet_start: str=Field(default="22:00",pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    quiet_end: str=Field(default="08:00",pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    enabled: bool=False
    generation: Literal["text","ai"]="text"
    window_end: str | None=Field(default=None,pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    idle_minutes: int=Field(default=0,ge=0,le=10080,strict=True)
    turns: int=Field(default=1,ge=1,le=3,strict=True)

    @model_validator(mode="after")
    def check(self):
        if self.window_end is not None and (self.frequency!="daily" or self.clock>=self.window_end):
            raise ValueError("Invalid random window")
        if self.generation=="text" and self.turns!=1:
            raise ValueError("Text task must have one turn")
        if not self.title.strip() or not self.content.strip() or (self.frequency=="once" and self.local_date is None):
            raise ValueError("Invalid job")
        if self.local_date and not 2000<=self.local_date.year<=2099:
            raise ValueError("Invalid date")
        if self.frequency=="daily":
            self.local_date=None
        return self

class JobCreate(StrictModel):
    id: UUID
    config: JobConfig
    approval_token: str | None=Field(default=None,pattern="^[0-9a-f]{64}$")

class JobPatch(StrictModel):
    expected_revision: int=Field(ge=1)
    config: JobConfig
    approval_token: str | None=Field(default=None,pattern="^[0-9a-f]{64}$")

class ChannelConfig(StrictModel):
    platform: Literal["qq","x","bilibili"]
    mode: Literal["mock","manual","x_api"]
    label: str=Field(min_length=1,max_length=80)
    account_id: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    destination: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    enabled: bool=False
    allow_read: bool=False
    allow_write: bool=False

class ChannelCreate(StrictModel):
    id: UUID
    config: ChannelConfig

class ChannelPatch(StrictModel):
    expected_revision: int=Field(ge=1)
    config: ChannelConfig

class InboundDraft(StrictModel):
    event_id: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    actor_id: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    destination: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    content: str=Field(min_length=1,max_length=4000)

class XLookup(StrictModel):
    post_id: str=Field(pattern="^[0-9]{1,24}$")
    expected_revision: int=Field(ge=1)
    confirm: Literal[True]

class OutboxCreate(StrictModel):
    id: UUID
    channel_id: UUID
    title: str=Field(default="",max_length=80)
    content: str=Field(min_length=1,max_length=40000)
    source_id: UUID | None=None

class OutboxPatch(StrictModel):
    expected_revision: int=Field(ge=1)
    title: str=Field(default="",max_length=80)
    content: str=Field(min_length=1,max_length=40000)

class OutboxReview(StrictModel):
    expected_revision: int=Field(ge=1)
    decision: Literal["approve","reject"]
    review_digest: str=Field(pattern="^[0-9a-f]{64}$")

class OutboxSend(StrictModel):
    expected_revision: int=Field(ge=1)
    confirm: Literal[True]
    mock_outcome: Literal["sent","failed","unknown"]="sent"

class OutboxResolve(StrictModel):
    expected_revision: int=Field(ge=1)
    decision: Literal["confirmed_sent","confirmed_failed","manual_done"]
    note: str=Field(min_length=1,max_length=500)

class ConversationDraft(StrictModel):
    kind: Literal["private","group"]="private"
    title: str=Field(min_length=1,max_length=128)
    member_ids: list[UUID]=Field(min_length=1,max_length=10)


class MemberPatch(StrictModel):
    member_ids: list[UUID]=Field(min_length=2,max_length=10)
    expected_revision: int=Field(ge=1)


class MemoryDefault(StrictModel):
    mode: Literal["off","confirm","auto"]

class MemoryPolicyPatch(MemoryDefault):
    expected_revision: int=Field(ge=0)
    approval_token: str | None=Field(default=None,pattern="^[0-9a-f]{64}$")

class MessageDraft(StrictModel):
    client_message_id: UUID
    content: str=Field(min_length=1,max_length=8000)
    mention_ids: list[UUID]=Field(default_factory=list,max_length=1)
    max_turns: int | None=Field(default=None,ge=1,le=10)
    approved_model_id: str | None = None
    approved_model_revision: int | None = Field(default=None,ge=1)
    group_approval: str | None = Field(default=None,pattern="^[0-9a-f]{64}$")
    context_approval: str | None = Field(default=None,pattern="^[0-9a-f]{64}$")
    include_group_memory: bool=False
    auto_context: bool=False


class DraftRequest(StrictModel):
    kind: Literal["memory","diary"]
    request_key: UUID
    source_id: UUID | None=None
    source_ids: list[UUID] | None=Field(default=None,min_length=2,max_length=5)
    approval_token: str | None = Field(default=None,pattern="^[0-9a-f]{64}$")

class RetryDraft(StrictModel):
    client_request_id: UUID
    approved_model_id: str | None = None
    approved_model_revision: int | None = Field(default=None,ge=1)
    group_approval: str | None = Field(default=None,pattern="^[0-9a-f]{64}$")
    context_approval: str | None = Field(default=None,pattern="^[0-9a-f]{64}$")
    include_group_memory: bool=False
    auto_context: bool=False


class ModelDraft(StrictModel):
    label: str=Field(min_length=1,max_length=64)
    model_name: str=Field(default="",max_length=160)
    base_url: str=Field(min_length=1,max_length=512)
    secret_ref: str=Field(default="",max_length=82)
    context_tokens: int=Field(default=32768,ge=1024,le=2000000)
    temperature: float=Field(default=0.7,ge=0,le=2)
    max_output_tokens: int=Field(default=1024,ge=128,le=2048)
    enabled: bool=False
    include_usage: bool=True

    @model_validator(mode="after")
    def check(self):
        self.base_url=normalize_model_url(self.base_url)
        self.model_name=self.model_name.strip()
        if not self.label.strip() or (self.enabled and not self.model_name) or not valid_ref(self.secret_ref) or self.max_output_tokens>=self.context_tokens:
            raise ValueError("Invalid model configuration")
        return self


class LanDraft(StrictModel):
    urls: list[Annotated[str,Field(min_length=1,max_length=512)]]=Field(max_length=16)
    expected_revision: int=Field(ge=0,strict=True)
    confirm: Literal[True]

Currency=Literal["CNY","USD","JPY","EUR","HKD"]
Rate=Annotated[int,Field(ge=0,le=100000000,strict=True)]
MoneyLimit=Annotated[int,Field(ge=0,le=1000000000000000,strict=True)]

class PriceDraft(StrictModel):
    currency: Currency
    input_mills: Rate
    output_mills: Rate
    cache_mills: Rate | None=None

class PricePatch(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    model_revision: int=Field(ge=1,strict=True)
    price: PriceDraft | None

class MoneyBudgetPatch(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    daily_nanos: MoneyLimit | None
    monthly_nanos: MoneyLimit | None

class BackfillDraft(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    model_revision: int=Field(ge=1,strict=True)
    confirm: bool=False
    preview_token: str | None=Field(default=None,pattern="^[0-9a-f]{64}$")

class ModelPatch(StrictModel):
    expected_revision: int=Field(ge=1)
    config: ModelDraft


class AutoInfoPolicy(StrictModel):
    mode: Literal["off","confirm","auto"]
    expected_revision: int=Field(ge=0,strict=True)
    confirm: Literal[True]

class AutoInfoPlan(StrictModel):
    text: str=Field(min_length=1,max_length=8000)

class AutoInfoExecute(AutoInfoPlan):
    approval_token: str=Field(pattern="^[0-9a-f]{64}$")
    confirm: bool=False

class InfoNetworkPatch(StrictModel):
    mode: Literal["direct","system","manual"]
    proxy: str=Field(default="",max_length=256)
    expected_revision: int=Field(ge=0,strict=True)
    confirm: Literal[True]

class InfoTest(StrictModel):
    service: Literal["weather","search"]
    confirm: Literal[True]

class InfoQuery(StrictModel):
    query: str=Field(min_length=2,max_length=200)
    confirm: Literal[True]

    @model_validator(mode='after')
    def check_query(self):
        self.query=self.query.strip()
        if len(self.query)<2:
            raise ValueError('Query is empty')
        return self

class WeatherQuery(StrictModel):
    latitude: float=Field(ge=-90,le=90,allow_inf_nan=False)
    longitude: float=Field(ge=-180,le=180,allow_inf_nan=False)
    confirm: Literal[True]

class ModelProbe(StrictModel):
    approved_revision: int=Field(ge=1)

class CredentialDraft(StrictModel):
    expected_revision: int=Field(ge=1)
    key: str=Field(min_length=1,max_length=8192)

class PauseDraft(StrictModel):
    paused: bool

class MemoryDraft(StrictModel):
    content: str=Field(min_length=1,max_length=1000)

class MemoryPatch(MemoryDraft):
    expected_revision: int=Field(ge=1)
    status: Literal["pending","approved","rejected"]

class RelationDraft(StrictModel):
    expected_revision: int=Field(ge=0)
    label: str=Field(min_length=1,max_length=64)
    affinity: int=Field(ge=0,le=100)
    note: str=Field(default="",max_length=1000)
    enabled: bool=True

class DiaryDraft(StrictModel):
    title: str=Field(min_length=1,max_length=128)
    content: str=Field(min_length=1,max_length=2000)

class DiaryPatch(DiaryDraft):
    expected_revision: int=Field(ge=1)
    status: Literal["pending","approved","rejected"]

class StopDraft(StrictModel):
    instance_proof: str | None=Field(default=None,max_length=64)


def create_app(settings=None,provider=None,ui_dir=None,gateway=None,stop_callback=None,scheduler_clock=None,channel_adapter=None):
    @asynccontextmanager
    async def lifespan(app):
        cfg=settings or Settings.load()
        with instance_lock(cfg.data_dir):
            existed=(cfg.data_dir/"data"/"cyberlife.sqlite3").is_file()
            db=Store(cfg.data_dir / "data")
            try:
                if existed:
                    from .maintenance import daily_backup
                    daily_backup(db,cfg.data_dir)
                db.recover()
                app.state.chat=ChatService(db,cfg,provider,gateway)
                app.state.scheduler=Scheduler(app.state.chat,scheduler_clock)
                app.state.channels=Channels(app.state.chat,channel_adapter)
                app.state.token=secrets.token_urlsafe(32)
                app.state.settings=cfg
                app.state.instance_key=secrets.token_bytes(32) if stop_callback else None
                if stop_callback:
                    (cfg.data_dir/IDENTITY).write_bytes(app.state.instance_key)
                app.state.scheduler.start()
                yield
            finally:
                try:
                    if hasattr(app.state,"scheduler"):
                        await app.state.scheduler.stop()
                    if hasattr(app.state,"chat"):
                        await app.state.chat.shutdown()
                finally:
                    try:
                        if stop_callback:
                            (cfg.data_dir/IDENTITY).unlink(missing_ok=True)
                    finally:
                        db.close()

    app=FastAPI(title="CyberLife",version=__version__,lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost"])

    def fail(code,message,status,retryable=False):
        return JSONResponse({"error":{"code":code,"message":message,"request_id":uid(),"retryable":retryable}},status_code=status)

    @app.middleware("http")
    async def boundary(request,call_next):
        # No cross-origin browser access or CORS. Loopback host and session token
        # are independent protections, not an Internet-facing auth scheme.
        origin=request.headers.get("origin")
        if origin and origin not in ("http://"+request.headers.get("host",""),):
            return fail("UNAUTHORIZED","不允许跨源访问",403)
        if request.headers.get("sec-fetch-site") in ("cross-site","same-site"):
            return fail("UNAUTHORIZED","不允许跨站访问",403)
        if request.method in ("POST","PATCH","DELETE") and request.headers.get("content-type","").split(";")[0].lower()!="application/json":
            return fail("INVALID_ARGUMENT","需要 JSON 请求",415)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.exception_handler(Problem)
    async def on_problem(request,exc):
        return fail(exc.code,exc.message,exc.status,exc.retryable)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request,exc):
        return fail("INVALID_ARGUMENT","请求字段无效",400)

    @app.exception_handler(sqlite3.Error)
    async def on_storage(request,exc):
        return fail("STORAGE_ERROR","本地存储操作失败",503,True)

    async def local(request: Request, x_session_token: Annotated[str|None,Header()]=None):
        if not x_session_token or not secrets.compare_digest(x_session_token,request.app.state.token):
            raise Problem("UNAUTHORIZED","本地会话授权无效",401)
        return request.app.state.chat

    Auth=Annotated[ChatService,Depends(local)]
    prefix="/api/v1"

    @app.get(prefix+"/health")
    async def health(request:Request):
        return {"version":__version__,"readiness":"ready","db_schema":15,"provider":"mock","model_gateway":True,"group_chat":True,"memory":True,"social":True,"provider_presets":True,"private_context":True,"ai_drafts":True,"scheduled_tasks":True,"proactive_tasks":True,"channel_review":True}

    @app.get(prefix+"/session")
    async def session(request:Request):
        return {"token":request.app.state.token}

    @app.get(prefix+"/instance/proof")
    async def instance_proof(request:Request,nonce:str=Query(pattern="^[0-9a-f]{64}$")):
        key=request.app.state.instance_key
        if key is None:
            raise Problem("NOT_FOUND","非管理实例",404)
        return {"proof":proof(key,nonce),"ui":ui_dir is not None}

    @app.get(prefix+"/runtime")
    async def runtime(svc:Auth):
        return {**svc.runtime(),"managed":stop_callback is not None}

    @app.post(prefix+"/runtime/pause")
    async def pause(body:PauseDraft,request:Request,svc:Auth):
        with svc.db.tx():
            svc.db.execute("UPDATE scheduler_state SET paused=? WHERE id=1",(int(body.paused),))
        svc.paused=body.paused
        if body.paused:
            request.app.state.scheduler.cancel_active()
        return {**svc.runtime(),"managed":stop_callback is not None}

    @app.post(prefix+"/runtime/stop")
    async def stop(body:StopDraft,request:Request,svc:Auth):
        if stop_callback is None:
            raise Problem("INVALID_ARGUMENT","请通过服务控制台退出",409)
        if body.instance_proof is not None:
            expected=proof(request.app.state.instance_key,"stop:"+request.app.state.token)
            if not secrets.compare_digest(body.instance_proof,expected):
                raise Problem("UNAUTHORIZED","实例身份已变化",403)
        svc.closing=True
        await request.app.state.scheduler.stop()
        await svc.shutdown()
        asyncio.get_running_loop().call_later(.2,stop_callback)
        return {"stopping":True}

    @app.get(prefix+"/desktop/notifications")
    async def desktop_notifications(svc:Auth):
        from .desktop import notification_count
        return notification_count(svc)

    @app.get(prefix+"/scheduled-jobs")
    async def scheduled_jobs(request:Request,svc:Auth):
        return request.app.state.scheduler.list()

    @app.post(prefix+"/scheduled-jobs/preview")
    async def preview_job(body:JobConfig,request:Request,svc:Auth):
        return request.app.state.scheduler.preview(body.model_dump(mode="json"))

    @app.post(prefix+"/scheduled-jobs",status_code=201)
    async def create_job(body:JobCreate,request:Request,svc:Auth):
        return request.app.state.scheduler.save(str(body.id),body.config.model_dump(mode="json"),approval=body.approval_token)

    @app.patch(prefix+"/scheduled-jobs/{jid}")
    async def edit_job(jid:UUID,body:JobPatch,request:Request,svc:Auth):
        return request.app.state.scheduler.save(str(jid),body.config.model_dump(mode="json"),body.expected_revision,body.approval_token)

    @app.delete(prefix+"/scheduled-jobs/{jid}")
    async def delete_job(jid:UUID,body:Archive,request:Request,svc:Auth):
        return request.app.state.scheduler.remove(str(jid),body.expected_revision)

    @app.get(prefix+"/conversations/{cid}/scheduled-messages")
    async def scheduled_messages(cid:UUID,svc:Auth,after_seq:int=Query(0,ge=0,le=2**63-1)):
        svc.conversation(str(cid))
        return {"items":[svc.message_view(m) for m in svc.db.all("SELECT m.*,t.turn_index FROM messages m LEFT JOIN turns t ON t.message_id=m.id WHERE m.conversation_id=? AND m.seq>? AND (EXISTS(SELECT 1 FROM scheduled_occurrences o WHERE o.message_id=m.id) OR EXISTS(SELECT 1 FROM proactive_runs p WHERE p.run_id=m.run_id)) ORDER BY m.seq LIMIT 100",(str(cid),after_seq))]}

    @app.get(prefix+"/characters")
    async def characters(svc:Auth,cursor:str="",limit:int=Query(50,ge=1,le=100)):
        rows=svc.db.all("SELECT * FROM characters WHERE owner_id=? AND id>? AND NOT EXISTS(SELECT 1 FROM diagnostic_runs d WHERE d.character_id=characters.id) ORDER BY id LIMIT ?",(OWNER,cursor,limit+1))
        return {"items":rows[:limit],"next_cursor":rows[limit-1]["id"] if len(rows)>limit else None}

    @app.get(prefix+"/channels")
    async def channels(request:Request,svc:Auth):
        return request.app.state.channels.list()

    @app.post(prefix+"/channels",status_code=201)
    async def create_channel(body:ChannelCreate,request:Request,svc:Auth):
        return request.app.state.channels.save(str(body.id),body.config.model_dump(mode="json"))

    @app.patch(prefix+"/channels/{cid}")
    async def edit_channel(cid:UUID,body:ChannelPatch,request:Request,svc:Auth):
        return request.app.state.channels.save(str(cid),body.config.model_dump(mode="json"),body.expected_revision)

    @app.get(prefix+"/channels/{cid}/inbox")
    async def inbox(cid:UUID,request:Request,svc:Auth):
        return request.app.state.channels.inbox(str(cid))

    @app.post(prefix+"/channels/{cid}/mock-event")
    async def mock_event(cid:UUID,body:InboundDraft,request:Request,svc:Auth):
        return request.app.state.channels.mock_event(str(cid),body.event_id,body.actor_id,body.destination,body.content)

    @app.post(prefix+"/channels/{cid}/read-x")
    async def read_x(cid:UUID,body:XLookup,request:Request,svc:Auth):
        return await request.app.state.channels.read_x(str(cid),body.post_id,body.expected_revision)

    @app.get(prefix+"/outbox")
    async def outbox(request:Request,svc:Auth):
        return request.app.state.channels.drafts()

    @app.post(prefix+"/outbox",status_code=201)
    async def create_outbox(body:OutboxCreate,request:Request,svc:Auth):
        return request.app.state.channels.create(str(body.id),str(body.channel_id),body.title,body.content,str(body.source_id) if body.source_id else None)

    @app.patch(prefix+"/outbox/{oid}")
    async def edit_outbox(oid:UUID,body:OutboxPatch,request:Request,svc:Auth):
        return request.app.state.channels.edit(str(oid),body.expected_revision,body.title,body.content)

    @app.post(prefix+"/outbox/{oid}/review")
    async def review_outbox(oid:UUID,body:OutboxReview,request:Request,svc:Auth):
        return request.app.state.channels.review(str(oid),body.expected_revision,body.decision,body.review_digest)

    @app.post(prefix+"/outbox/{oid}/send")
    async def send_outbox(oid:UUID,body:OutboxSend,request:Request,svc:Auth):
        return await request.app.state.channels.send(str(oid),body.expected_revision,body.mock_outcome)

    @app.post(prefix+"/outbox/{oid}/resolve")
    async def resolve_outbox(oid:UUID,body:OutboxResolve,request:Request,svc:Auth):
        return request.app.state.channels.resolve(str(oid),body.expected_revision,body.decision,body.note)


    @app.post(prefix+"/characters",status_code=201)
    async def add_character(body:CharacterDraft,svc:Auth):
        return svc.create_character(body.model_dump())

    @app.patch(prefix+"/characters/{cid}")
    async def patch_character(cid:UUID,body:CharacterPatch,svc:Auth):
        old=svc.character(str(cid))
        allowed=set(CharacterDraft.model_fields)
        if not body.changed_fields or not set(body.changed_fields)<=allowed:
            raise Problem("INVALID_ARGUMENT","角色字段无效")
        try:
            merged=CharacterDraft.model_validate({**{k:old[k] for k in allowed},**body.changed_fields}).model_dump()
        except ValueError:
            raise Problem("INVALID_ARGUMENT","角色字段无效")
        return svc.update_character(str(cid),body.expected_revision,merged)

    @app.delete(prefix+"/characters/{cid}")
    async def archive_character(cid:UUID,body:Archive,svc:Auth):
        return svc.archive_character(str(cid),body.expected_revision)

    def info(svc):
        from .info_tools import InfoTools
        if not hasattr(svc,"info_tools"):
            svc.info_tools=InfoTools(svc,svc.gateway.transport)
        return svc.info_tools

    def auto_info(svc):
        from .auto_info import AutoInfo
        if not hasattr(svc,"auto_info"):
            svc.auto_info=AutoInfo(svc,info(svc))
        return svc.auto_info

    @app.get(prefix+"/conversations/{cid}/info-policy")
    async def info_policy(cid:UUID,svc:Auth):
        return auto_info(svc).policy(str(cid))

    @app.patch(prefix+"/conversations/{cid}/info-policy")
    async def set_info_policy(cid:UUID,body:AutoInfoPolicy,svc:Auth):
        return auto_info(svc).save(str(cid),body.mode,body.expected_revision)

    @app.post(prefix+"/conversations/{cid}/info-preview")
    async def info_preview(cid:UUID,body:AutoInfoPlan,svc:Auth):
        return auto_info(svc).preview(str(cid),body.text)

    @app.post(prefix+"/conversations/{cid}/info-execute")
    async def info_execute(cid:UUID,body:AutoInfoExecute,svc:Auth):
        return await auto_info(svc).execute(str(cid),body.text,body.approval_token,body.confirm)

    @app.get(prefix+"/conversations/{cid}/info-audit")
    async def info_audit(cid:UUID,svc:Auth):
        return {"items":auto_info(svc).audit(str(cid))}

    @app.get(prefix+"/info/settings")
    async def info_settings(svc:Auth):
        return info(svc).settings()

    @app.patch(prefix+"/info/settings")
    async def save_info_settings(body:InfoNetworkPatch,svc:Auth):
        return info(svc).save_settings(body.mode,body.proxy,body.expected_revision)

    @app.post(prefix+"/info/test")
    async def test_info(body:InfoTest,svc:Auth):
        from time import monotonic
        start=monotonic()
        if body.service=="weather":
            await info(svc).weather(31.81,119.97,force=True)
        else:
            await info(svc).search("Open-Meteo")
        return {"ok":True,"service":body.service,"elapsed_ms":round((monotonic()-start)*1000)}

    @app.post(prefix+"/info/geocode")
    async def geocode(body:InfoQuery,svc:Auth):
        return await info(svc).geocode(body.query.strip())

    @app.post(prefix+"/info/weather")
    async def weather(body:WeatherQuery,svc:Auth):
        return await info(svc).weather(body.latitude,body.longitude)

    @app.post(prefix+"/info/search")
    async def search(body:InfoQuery,svc:Auth):
        return await info(svc).search(body.query.strip())

    @app.get(prefix+"/models")
    async def models(svc:Auth):
        return {"items":[svc.model_view(m) for m in svc.db.all("SELECT * FROM model_profiles WHERE owner_id=? AND archived_at IS NULL",(OWNER,))],"next_cursor":None}

    @app.get(prefix+"/model-presets")
    async def model_presets(svc:Auth):
        return {"items":PRESETS,"trusted_lan_base_urls":svc.gateway.lan_urls,"local_encryption":__import__("os").name=="nt"}

    @app.get(prefix+"/lan-settings")
    async def lan_settings(svc:Auth):
        return svc.billing.lan()

    @app.patch(prefix+"/lan-settings")
    async def set_lan_settings(body:LanDraft,svc:Auth):
        return svc.billing.save_lan(body.urls,body.expected_revision)

    @app.get(prefix+"/models/{mid}/price")
    async def model_price(mid:UUID,svc:Auth):
        return svc.billing.price(str(mid))

    @app.patch(prefix+"/models/{mid}/price")
    async def set_model_price(mid:UUID,body:PricePatch,svc:Auth):
        return svc.billing.save_price(str(mid),body.model_revision,body.expected_revision,body.price.model_dump() if body.price else None)

    @app.post(prefix+"/models/{mid}/price/backfill")
    async def backfill_price(mid:UUID,body:BackfillDraft,svc:Auth):
        return svc.billing.backfill(str(mid),body.expected_revision,body.model_revision,body.confirm,body.preview_token)

    @app.get(prefix+"/money-budgets")
    async def money_budgets(svc:Auth):
        return svc.billing.budgets()

    @app.patch(prefix+"/money-budgets/{currency}")
    async def set_money_budget(currency:Currency,body:MoneyBudgetPatch,svc:Auth):
        return svc.billing.set_budget(currency,body.expected_revision,body.daily_nanos,body.monthly_nanos)

    @app.get(prefix+"/billing/report")
    async def billing_report(svc:Auth,period:Literal["today","month","all"]="month",dimension:Literal["date","model","character","supplier"]="model"):
        return svc.billing.report(period,dimension)

    @app.get(prefix+"/billing/export")
    async def billing_export(svc:Auth,period:Literal["today","month","all"]="month"):
        return {"csv":svc.billing.export_csv(period)}

    @app.post(prefix+"/models",status_code=201)
    async def add_model(body:ModelDraft,svc:Auth):
        return svc.create_model(body.model_dump())

    @app.patch(prefix+"/models/{mid}")
    async def patch_model(mid:UUID,body:ModelPatch,svc:Auth):
        return svc.update_model(str(mid),body.expected_revision,body.config.model_dump())

    @app.delete(prefix+"/models/{mid}")
    async def archive_model(mid:UUID,body:Archive,svc:Auth):
        return svc.archive_model(str(mid),body.expected_revision)

    @app.post(prefix+"/models/{mid}/chat-test",status_code=202)
    async def chat_test(mid:UUID,body:ModelProbe,svc:Auth):
        return svc.diagnostic_test(str(mid),body.approved_revision)

    @app.post(prefix+"/models/{mid}/credential")
    async def set_credential(mid:UUID,body:CredentialDraft,svc:Auth):
        return svc.set_credential(str(mid),body.expected_revision,body.key)

    @app.delete(prefix+"/models/{mid}/credential")
    async def clear_credential(mid:UUID,body:Archive,svc:Auth):
        return svc.set_credential(str(mid),body.expected_revision,None)

    @app.post(prefix+"/models/{mid}/probe")
    async def probe_model(mid:UUID,body:ModelProbe,svc:Auth):
        model=svc.model(str(mid))
        if model["revision"]!=body.approved_revision:
            raise Problem("REVISION_CONFLICT","模型配置已修改，请刷新",409)
        if svc.probe_lock.locked():
            raise Problem("QUEUE_FULL","已有模型连接检查运行中",429,True)
        async with svc.probe_lock:
            try:
                async with asyncio.timeout(20):
                    ids=await svc.gateway.list_models(model)
            except TimeoutError:
                raise Problem("NETWORK_TIMEOUT","模型列表请求超时："+model["base_url"]+"/models",504) from None
            except GatewayError as exc:
                message="模型列表获取失败："+model["base_url"]+"/models · "+exc.code+" · "+(exc.detail or "请核对接口地址、/v1 前缀、密钥及网络")
                raise Problem(exc.code,message,502) from None
        return {"model_ids":ids,"configured_model_found":model["model_name"] in ids,
                "scope":"models_only","revision":model["revision"]}

    @app.get(prefix+"/conversations")
    async def conversations(svc:Auth,cursor:str="",limit:int=Query(50,ge=1,le=100)):
        rows=svc.db.all("SELECT * FROM conversations WHERE owner_id=? AND archived_at IS NULL AND id>? AND NOT EXISTS(SELECT 1 FROM diagnostic_runs d WHERE d.conversation_id=conversations.id) ORDER BY id LIMIT ?",(OWNER,cursor,limit+1))
        for row in rows[:limit]:
            row["member_ids"]=[m["character_id"] for m in svc.members(row["id"])]
        return {"items":rows[:limit],"next_cursor":rows[limit-1]["id"] if len(rows)>limit else None}

    @app.get(prefix+"/conversations/{cid}")
    async def conversation_detail(cid:UUID,svc:Auth):
        row=svc.conversation(str(cid))
        row["member_ids"]=[m["character_id"] for m in svc.members(str(cid))]
        latest=svc.db.one("SELECT * FROM runs WHERE conversation_id=? AND NOT EXISTS(SELECT 1 FROM draft_jobs d WHERE d.run_id=runs.id) ORDER BY created_at DESC,rowid DESC LIMIT 1",(str(cid),))
        row["latest_run"]=svc.run_view(latest)
        return row

    @app.post(prefix+"/conversations",status_code=201)
    async def add_conversation(body:ConversationDraft,svc:Auth):
        if not body.title.strip():
            raise Problem("INVALID_ARGUMENT","会话标题不能为空")
        row=svc.create_conversation(body.title,[str(x) for x in body.member_ids],body.kind)
        row["member_ids"]=[m["character_id"] for m in svc.members(row["id"])]
        return row

    @app.patch(prefix+"/conversations/{cid}/members")
    async def patch_members(cid:UUID,body:MemberPatch,svc:Auth):
        row=svc.update_members(str(cid),body.expected_revision,[str(x) for x in body.member_ids])
        row["member_ids"]=[m["character_id"] for m in svc.members(str(cid))]
        return row

    @app.get(prefix+"/conversations/{cid}/social/{rid}")
    async def social(cid:UUID,rid:UUID,svc:Auth):
        return svc.social_view(str(cid),str(rid))

    @app.post(prefix+"/conversations/{cid}/social/{rid}/relations/{target}")
    async def save_relation(cid:UUID,rid:UUID,target:str,body:RelationDraft,svc:Auth):
        return svc.save_relation(str(cid),str(rid),target,body.model_dump())

    @app.delete(prefix+"/conversations/{cid}/social/{rid}/relations/{target}")
    async def delete_relation(cid:UUID,rid:UUID,target:str,body:Archive,svc:Auth):
        svc.delete_relation(str(cid),str(rid),target,body.expected_revision)
        return {"deleted":True}

    @app.post(prefix+"/conversations/{cid}/social/{rid}/diaries",status_code=201)
    async def add_diary(cid:UUID,rid:UUID,body:DiaryDraft,svc:Auth):
        return svc.create_diary(str(cid),str(rid),body.title,body.content)

    @app.post(prefix+"/conversations/{cid}/social/{rid}/diaries/extract")
    async def extract_diary(cid:UUID,rid:UUID,body:StrictModel,svc:Auth):
        return {"item":svc.extract_diary(str(cid),str(rid))}

    @app.patch(prefix+"/conversations/{cid}/social/{rid}/diaries/{did}")
    async def edit_diary(cid:UUID,rid:UUID,did:UUID,body:DiaryPatch,svc:Auth):
        return svc.edit_diary(str(cid),str(rid),str(did),body.model_dump())

    @app.delete(prefix+"/conversations/{cid}/social/{rid}/diaries/{did}")
    async def delete_diary(cid:UUID,rid:UUID,did:UUID,body:Archive,svc:Auth):
        svc.delete_diary(str(cid),str(rid),str(did),body.expected_revision)
        return {"deleted":True}

    @app.get(prefix+"/conversations/{cid}/drafts")
    async def latest_draft(cid:UUID,kind:Literal["memory","diary"],svc:Auth):
        return {"run":svc.latest_draft(str(cid),kind)}

    @app.get(prefix+"/conversations/{cid}/drafts/sources")
    async def draft_sources(cid:UUID,kind:Literal["memory","diary"],svc:Auth,before_seq:int=Query(2**63-1,ge=1,le=2**63-1)):
        return svc.draft_sources(str(cid),kind,before_seq)

    @app.post(prefix+"/conversations/{cid}/drafts/preview")
    async def preview_draft(cid:UUID,body:DraftRequest,svc:Auth):
        return svc.draft_preview(str(cid),body.kind,str(body.request_key),str(body.source_id) if body.source_id else None,[str(x) for x in body.source_ids] if body.source_ids is not None else None)

    @app.post(prefix+"/conversations/{cid}/drafts",status_code=202)
    async def start_draft(cid:UUID,body:DraftRequest,svc:Auth):
        return svc.start_draft(str(cid),body.kind,str(body.request_key),body.approval_token,str(body.source_id) if body.source_id else None,[str(x) for x in body.source_ids] if body.source_ids is not None else None)

    @app.get(prefix+"/conversations/{cid}/memories")
    async def memories(cid:UUID,svc:Auth):
        return {"items":svc.memory_rows(str(cid))}

    @app.post(prefix+"/conversations/{cid}/memories",status_code=201)
    async def add_memory(cid:UUID,body:MemoryDraft,svc:Auth):
        return svc.create_memory(str(cid),body.content)

    @app.post(prefix+"/conversations/{cid}/memories/extract")
    async def extract_memories(cid:UUID,body:StrictModel,svc:Auth):
        return {"items":svc.extract_memories(str(cid))}

    @app.patch(prefix+"/conversations/{cid}/memories/{mid}")
    async def edit_memory(cid:UUID,mid:UUID,body:MemoryPatch,svc:Auth):
        return svc.edit_memory(str(cid),str(mid),body.expected_revision,body.content,body.status)

    @app.delete(prefix+"/conversations/{cid}/memories/{mid}")
    async def delete_memory(cid:UUID,mid:UUID,body:Archive,svc:Auth):
        svc.delete_memory(str(cid),str(mid),body.expected_revision)
        return {"deleted":True}

    @app.get(prefix+"/conversations/{cid}/messages")
    async def messages(cid:UUID,svc:Auth,before_seq:int=Query(2**63-1,ge=1,le=2**63-1),limit:int=Query(50,ge=1,le=100)):
        svc.conversation(str(cid))
        rows=svc.db.all("SELECT m.*,t.turn_index FROM messages m LEFT JOIN turns t ON t.message_id=m.id WHERE m.conversation_id=? AND m.seq<? ORDER BY m.seq DESC LIMIT ?",(str(cid),before_seq,limit+1))
        return {"items":[svc.message_view(m) for m in reversed(rows[:limit])],"next_cursor":rows[limit-1]["seq"] if len(rows)>limit else None}

    @app.get(prefix+"/conversations/{cid}/export")
    async def export(cid:UUID,svc:Auth):
        conversation=svc.conversation(str(cid))
        return {"conversation":conversation,"messages":svc.db.all("SELECT * FROM messages WHERE conversation_id=? ORDER BY seq",(str(cid),))}

    @app.get(prefix+"/memory-policy-default")
    async def memory_default(svc:Auth):
        return {"mode":svc.memory_default()}

    @app.patch(prefix+"/memory-policy-default")
    async def set_memory_default(body:MemoryDefault,svc:Auth):
        return svc.set_memory_default(body.mode)

    @app.get(prefix+"/conversations/{cid}/memory-policy")
    async def memory_policy(cid:UUID,svc:Auth):
        return svc.memory_policy(str(cid))

    @app.post(prefix+"/conversations/{cid}/memory-policy/preview")
    async def preview_policy(cid:UUID,svc:Auth):
        return svc.policy_preview(str(cid))

    @app.patch(prefix+"/conversations/{cid}/memory-policy")
    async def set_policy(cid:UUID,body:MemoryPolicyPatch,svc:Auth):
        return svc.set_memory_policy(str(cid),body.mode,body.expected_revision,body.approval_token)

    @app.post(prefix+"/conversations/{cid}/preview")
    async def preview_send(cid:UUID,body:MessageDraft,svc:Auth):
        return svc.preview_send(str(cid),str(body.client_message_id),body.content,body.max_turns,str(body.mention_ids[0]) if body.mention_ids else None,body.include_group_memory)

    @app.post(prefix+"/conversations/{cid}/messages",status_code=202)
    async def send(cid:UUID,body:MessageDraft,svc:Auth):
        return svc.submit(str(cid),str(body.client_message_id),body.content,body.approved_model_id,body.approved_model_revision,body.max_turns,str(body.mention_ids[0]) if body.mention_ids else None,body.group_approval,body.context_approval,body.include_group_memory,body.auto_context)

    @app.get(prefix+"/runs/{rid}")
    async def snapshot(rid:UUID,svc:Auth):
        row=svc.run_view(svc.run(str(rid)))
        row["last_seq"]=svc.db.one("SELECT COALESCE(MAX(seq),0) AS n FROM events WHERE run_id=?",(str(rid),))["n"]
        return row

    @app.post(prefix+"/runs/{rid}/cancel")
    async def cancel(rid:UUID,svc:Auth):
        return svc.run_view(svc.cancel(str(rid)))

    @app.post(prefix+"/runs/{rid}/retry/preview")
    async def preview_retry(rid:UUID,body:RetryDraft,svc:Auth):
        return svc.preview_retry(str(rid),str(body.client_request_id),body.include_group_memory)

    @app.post(prefix+"/runs/{rid}/retry",status_code=202)
    async def retry(rid:UUID,body:RetryDraft,svc:Auth):
        return svc.retry(str(rid),str(body.client_request_id),body.approved_model_id,body.approved_model_revision,body.group_approval,body.context_approval,body.include_group_memory,body.auto_context)

    @app.get(prefix+"/runs/{rid}/events")
    async def events(rid:UUID,request:Request,svc:Auth,last_event_id:Annotated[str|None,Header()]=None):
        key=str(rid)
        svc.run(key)
        try:
            pos=int(last_event_id or "0")
            if pos<0:
                raise ValueError()
        except ValueError:
            raise Problem("INVALID_ARGUMENT","事件序号无效")
        max_seq=svc.db.one("SELECT COALESCE(MAX(seq),0) AS n FROM events WHERE run_id=?",(key,))["n"]
        async def stream():
            nonlocal pos
            if pos>max_seq:
                yield "event: resync\ndata: "+encode({"run_id":key,"seq":max_seq})+"\n\n"
                return
            ticks=0
            while not await request.is_disconnected():
                rows=svc.db.all("SELECT seq,name,payload FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 128",(key,pos))
                for row in rows:
                    pos=row["seq"]
                    yield f"id: {pos}\nevent: {row['name']}\ndata: {row['payload']}\n\n"
                if not rows and svc.run(key)["status"] in TERMINAL:
                    return
                if not rows:
                    ticks+=1
                    if ticks>=60:
                        yield ": heartbeat\n\n"
                        ticks=0
                    await asyncio.sleep(0.25)
        return StreamingResponse(stream(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})

    @app.get(prefix+"/usage")
    async def usage(svc:Auth):
        stamp=now()
        def total(prefix):
            return svc.db.one("SELECT COALESCE(SUM(reserved_tokens),0) AS n FROM usage WHERE created_at LIKE ?",(prefix+"%",))["n"]
        actual=svc.db.one("SELECT COALESCE(SUM(input_tokens),0) AS input_tokens, COALESCE(SUM(output_tokens),0) AS output_tokens, COUNT(*) AS reported_count FROM usage WHERE status='reported' AND created_at LIKE ?",(stamp[:10]+"%",))
        return {"daily_reserved":total(stamp[:10]),"monthly_reserved":total(stamp[:7]),"daily_limit":svc.settings.daily_token_limit,"monthly_limit":svc.settings.monthly_token_limit,"unit":"mixed_estimate_and_reported" if svc.db.one("SELECT 1 FROM model_profiles WHERE provider='openai_compatible' LIMIT 1") else "mock_utf8_estimate","cost":None,"estimated_costs":svc.billing.summarize(svc.billing.rows("today")),**actual}

    if ui_dir is not None:
        ui = Path(ui_dir).resolve()
        if not (ui / "index.html").is_file() or not (ui / "assets").is_dir():
            raise RuntimeError("Frontend build missing; run Prepare-CyberLife.bat")

        @app.get("/", include_in_schema=False)
        async def index():
            return FileResponse(ui / "index.html", media_type="text/html")

        app.mount("/assets", StaticFiles(directory=ui / "assets"), name="ui-assets")

    return app


app=create_app()
