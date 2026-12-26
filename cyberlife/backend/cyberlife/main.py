from contextlib import asynccontextmanager, contextmanager
from .role_accounts import Change as AccountChange, accounts as role_accounts
from .role_memory import ScopeChange, manage as manage_role_memory
import asyncio
import secrets
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID
from fastapi import FastAPI, Request, Depends, Query, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from .config import Settings
from .storage import Store, OWNER, TERMINAL, uid, encode, now
from .service import ChatService, Problem
from .scheduler import Scheduler, SHARE_TITLE, SHARE_CONTENT
from .digital_life import DigitalLife, Profile as LifeProfile
from .channels import Channels
from .channel_schedules import ChannelSchedules
from .media import Media
from .stt import STT, MAX_BYTES
from .tts import TTS
from .audio_resources import AudioResources
from .images import Images
from .vision import Vision
from .image_generation import ImageGeneration
from . import image_assets
from .assets import AssetError
from .auto_speech import AutoSpeech
from . import voice_engine
from .gateway import normalize_model_url, valid_ref, GatewayError
from .presets import PRESETS
from .lifecycle import IDENTITY, proof
from . import __version__

UI_CONTRACT = __version__ + "/1"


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


class MediaProfileCreate(StrictModel):
    id: UUID
    label: str=Field(min_length=1,max_length=64)
    capability: Literal["stt","tts"]
    adapter: Literal["mock"]="mock"

class MediaProfilePatch(StrictModel):
    label: str=Field(min_length=1,max_length=64)
    enabled: bool=Field(strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class MediaSettingsPatch(StrictModel):
    daily_stt_limit: int=Field(ge=0,le=100,strict=True)
    daily_tts_limit: int=Field(ge=0,le=100,strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class MediaTest(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    settings_revision: int=Field(ge=1,strict=True)
    client_key: UUID
    confirm: bool=Field(strict=True)

class STTSettingsPatch(StrictModel):
    enabled: bool=Field(strict=True)
    daily_calls: int=Field(ge=0,le=100,strict=True)
    daily_seconds: int=Field(ge=0,le=3600,strict=True)
    daily_budget_micros: int=Field(ge=0,le=1000000,strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class AutoSpeechPreview(StrictModel):
    continuous: bool=Field(strict=True)

class AutoSpeechStart(StrictModel):
    preview_id: UUID

class AutoSpeechGrant(StrictModel):
    grant_id: UUID

class AudioPolicyPatch(StrictModel):
    capacity_mib: int=Field(ge=4,le=64,strict=True)
    retention_days: int=Field(ge=0,le=365,strict=True)
    auto_cleanup: bool=Field(strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class TTSSettingsPatch(StrictModel):
    enabled: bool=Field(strict=True)
    daily_calls: int=Field(ge=0,le=100,strict=True)
    daily_characters: int=Field(ge=0,le=50000,strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class VoicePatch(StrictModel):
    provider: Literal["off","mock","windows"]
    profile_id: str|None=Field(default=None,max_length=64)
    voice_id: str=Field(max_length=128)
    rate: int=Field(ge=-5,le=5,strict=True)
    expected_revision: int=Field(ge=0,strict=True)

class TTSPreview(StrictModel):
    client_key: UUID

class TTSGenerate(StrictModel):
    approval_token: str=Field(min_length=1,max_length=8192)

class AvatarSelect(StrictModel):
    asset_id: UUID
    expected_revision: int=Field(ge=1,strict=True)

class TTSDelete(StrictModel):
    confirm: Literal[True]

class STTPreview(StrictModel):
    provider: Literal["mock","openai"]
    profile_id: str=Field(min_length=1,max_length=64)
    client_key: UUID
    sha256: str=Field(pattern="^[0-9a-f]{64}$")
    bytes: int=Field(ge=46,le=MAX_BYTES,strict=True)
    duration_ms: int=Field(ge=1,le=60000,strict=True)

class MediaArchive(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)

class LifeJudgment(StrictModel):
    revision: int = Field(ge=0,strict=True)
    scope: str = Field(max_length=160)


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


class GrowthPatch(StrictModel):
    style: str | None=Field(default=None,max_length=2000)
    background: str | None=Field(default=None,max_length=2000)

class GrowthProposal(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    patch: GrowthPatch
    reason: str=Field(min_length=1,max_length=500)

class GrowthReview(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    expected_proposal_revision: int=Field(ge=1,strict=True)
    decision: Literal["approve","reject"]
    confirm: Literal[True]

class PersonaRollback(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]

class CharacterPatch(StrictModel):
    expected_revision: int=Field(ge=1)
    changed_fields: dict


class Archive(StrictModel):
    expected_revision: int=Field(ge=1)


class PrivacyExport(StrictModel):
    sections: list[Literal["memories","events","social"]]=Field(min_length=1,max_length=3)

class PrivacyMutation(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    action: Literal["delete","revoke"]
    sections: list[Literal["memories","events","social"]]=Field(max_length=3)

class PrivacyConfirm(PrivacyMutation):
    approval_token: str=Field(max_length=100)
    confirm: Literal[True]

class PrivacyImportMemory(StrictModel):
    content: str=Field(min_length=1,max_length=1000)
    category: Literal["uncategorized","preference","fact","event","plan","character_lore"]="uncategorized"
    valid_from: date | None=None
    valid_until: date | None=None

class PrivacyImportEvent(StrictModel):
    kind: Literal["plan","occurred","character_lore","anniversary"]
    title: str=Field(min_length=1,max_length=100)
    description: str=Field(default="",max_length=1000)
    event_date: date | None=None
    valid_from: date | None=None
    valid_until: date | None=None

class PrivacyImport(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    memories: list[PrivacyImportMemory]=Field(default_factory=list,max_length=20)
    events: list[PrivacyImportEvent]=Field(default_factory=list,max_length=20)

class PrivacyImportConfirm(PrivacyImport):
    approval_token: str=Field(max_length=100)
    confirm: Literal[True]

class RoleExchangePreview(StrictModel):
    request_id: UUID
    topic: str=Field(min_length=1,max_length=1000)
    participant_ids: list[UUID]=Field(min_length=2,max_length=10)
    turns: int=Field(ge=2,le=10,strict=True)
    include_context: bool=Field(default=False,strict=True)

class RoleExchangeConfirm(RoleExchangePreview):
    approval_token: str=Field(max_length=100)
    confirm: Literal[True]

class CompanionPolicyPatch(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    enabled: bool=Field(strict=True)
    allow_greeting: bool=Field(strict=True)
    allow_event: bool=Field(strict=True)
    quiet_start: str=Field(pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    quiet_end: str=Field(pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    offset_minutes: int=Field(ge=-720,le=840,strict=True)
    cooldown_minutes: int=Field(ge=120,le=10080,strict=True)
    confirm: Literal[True]

class CompanionPreview(StrictModel):
    conversation_id: UUID
    expected_revision: int=Field(ge=1,strict=True)
    kind: Literal["greeting","event","followup"]
    event_id: UUID | None=None
    event_revision: int | None=Field(default=None,ge=1,strict=True)
    local_date: date
    clock: str=Field(pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")

class CompanionConfirm(CompanionPreview):
    id: UUID
    approval_token: str=Field(max_length=100)
    confirm: Literal[True]

class BehaviorScene(StrictModel):
    local: str=Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")
    idle: int=Field(ge=0,le=525600)
    state: Literal["ready","empty","waiting"]
    recent: str=Field(max_length=1000)
    persona: str=Field(max_length=500)
    topic: str=Field(min_length=1,max_length=1000)
    context: str=Field(default="",max_length=1000)
    model_id: UUID | None=None
    raw: str | None=Field(default=None,max_length=4096)
    approval: str | None=Field(default=None,pattern="^[a-f0-9]{64}$")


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
    include_memory: bool=False
    include_relation: bool=False
    autonomous: bool=Field(default=False,strict=True)
    cooldown_minutes: int=Field(default=0,ge=0,le=10080,strict=True)

    @model_validator(mode="after")
    def check(self):
        if self.window_end is not None and (self.frequency!="daily" or self.clock>=self.window_end):
            raise ValueError("Invalid random window")
        if self.generation=="text" and (self.include_memory or self.include_relation or self.autonomous):
            raise ValueError("Context requires AI task")
        if self.generation=="text" and self.turns!=1:
            raise ValueError("Text task must have one turn")
        if not self.title.strip() or not self.content.strip() or (self.frequency=="once" and self.local_date is None):
            raise ValueError("Invalid job")
        if self.local_date and not 2000<=self.local_date.year<=2099:
            raise ValueError("Invalid date")
        if self.frequency=="daily":
            self.local_date=None
        return self

class LifeShare(StrictModel):
    window_end: str | None=Field(default=None,pattern="^(?:0[89]|1[0-9]|2[01]):[0-5][0-9]$|^22:00$")
    preferences: list[str]=Field(default_factory=list,max_length=10)
    allow_pick: bool=Field(default=False,strict=True)
    remember: bool=Field(default=False,strict=True)
    smalltalk: bool=Field(default=False,strict=True)
    contextual: bool=Field(default=False,strict=True)
    id: UUID
    conversation_id: UUID
    character_id: UUID
    clock: str=Field(pattern="^(?:0[89]|1[0-9]|2[01]):[0-5][0-9]$")
    offset_minutes: int=Field(ge=-720,le=840,strict=True)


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

class ChannelAccountPatch(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    enabled: bool=Field(strict=True)
    allow_read: bool=Field(strict=True)
    allow_write: bool=Field(strict=True)
    daily_read: int=Field(ge=0,le=20,strict=True)
    daily_write: int=Field(ge=0,le=20,strict=True)

class ChannelBindingPatch(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    character_id: UUID | None

class QQSandboxEvent(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    kind: Literal["private","group"]
    message_id: str=Field(pattern=r"^[A-Za-z0-9_.!:-]{1,256}$")
    actor_id: str=Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    destination: str=Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    content: str=Field(min_length=1,max_length=4000)
    event_at: str=Field(min_length=1,max_length=40)
    scenario: Literal["normal","tampered","stale_signature"]="normal"

class InboundDraft(StrictModel):
    event_id: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    actor_id: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    destination: str=Field(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    content: str=Field(min_length=1,max_length=4000)

class XSandboxPolicy(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    expected_account_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    enabled: bool=Field(strict=True)
    fixture_identity: str=Field(pattern=r"^[0-9]{0,24}$")
    users_read: bool=Field(strict=True)
    tweet_read: bool=Field(strict=True)
    tweet_write: bool=Field(strict=True)
    identity_micros: int=Field(ge=0,le=10000000,strict=True)
    read_micros: int=Field(ge=0,le=10000000,strict=True)
    write_micros: int=Field(ge=0,le=10000000,strict=True)
    daily_micros: int=Field(ge=0,le=200000000,strict=True)
    monthly_micros: int=Field(ge=0,le=1000000000,strict=True)

class XLookup(StrictModel):
    post_id: str=Field(pattern="^[0-9]{1,24}$")
    expected_revision: int=Field(ge=1)
    confirm: Literal[True]

class ChannelDraftPolicy(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    expected_account_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    enabled: bool=Field(strict=True)
    daily_limit: int=Field(ge=0,le=20,strict=True)

class ChannelModelPolicy(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    expected_account_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    enabled: bool=Field(strict=True)
    daily_calls: int=Field(ge=0,le=5,strict=True)
    daily_tokens: int=Field(ge=0,le=1000000,strict=True)
    monthly_tokens: int=Field(ge=0,le=10000000,strict=True)
    currency: Literal["CNY","USD","JPY","EUR","HKD"]
    daily_nanos: int=Field(ge=0,le=1000000000000,strict=True)
    monthly_nanos: int=Field(ge=0,le=10000000000000,strict=True)

class ChannelModelGenerate(StrictModel):
    id: UUID
    expected_revision: int=Field(ge=1,strict=True)
    expected_policy_revision: int=Field(ge=1,strict=True)
    source_id: UUID | None=None
    topic: str=Field(default="",max_length=500)
    approval_token: str | None=Field(default=None,pattern=r"^[0-9]{10}\.[0-9a-f]{64}$")

class ChannelRetentionSave(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    days: int=Field(ge=1,le=365,strict=True)
    enabled: bool=Field(strict=True)
    confirm: Literal[True]

class ChannelRedactionPreview(StrictModel):
    retention_days: int=Field(ge=1,le=365,strict=True)

class ChannelRedactionConfirm(ChannelRedactionPreview):
    confirm: Literal[True]
    approval_token: str=Field(pattern=r"^[0-9]{10}\.[0-9a-f]{64}$")

class ChannelScheduleSave(StrictModel):
    channel_id: UUID
    expected_revision: int=Field(ge=0,strict=True)
    expected_channel_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    title: str=Field(min_length=1,max_length=80)
    topic: str=Field(min_length=1,max_length=500)
    frequency: Literal["once","daily"]="daily"
    clock: str=Field(pattern="^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    offset_minutes: int=Field(ge=-720,le=840,strict=True)
    local_date: date | None=None
    enabled: bool=Field(default=False,strict=True)

class ChannelDraftGenerate(StrictModel):
    id: UUID
    expected_revision: int=Field(ge=1,strict=True)
    expected_policy_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    source_id: UUID | None=None
    topic: str=Field(default="",max_length=500)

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

class ArticleParams(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    category: int=Field(ge=1,le=2147483647,strict=True)
    summary: str=Field(min_length=200,max_length=2000)
    tags: list[str]=Field(max_length=10)
    original: bool=Field(strict=True)
    close_reply: bool=Field(strict=True)

class ArticleSubmit(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    article_id: str=Field(pattern=r"^[1-9][0-9]{0,23}$")
    note: str=Field(min_length=1,max_length=500)

class ArticleStatus(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]
    state: Literal["reviewing","published","rejected"]
    note: str=Field(min_length=1,max_length=500)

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

class ImageGenerationSettingsPatch(StrictModel):
    enabled: bool=Field(strict=True)
    daily_limit: int=Field(ge=0,le=20,strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class ImageGenerationLivePatch(StrictModel):
    enabled: bool=Field(strict=True)
    base_url: str=Field(max_length=512)
    model: str=Field(max_length=128)
    daily_limit: int=Field(ge=0,le=20,strict=True)
    unit_micros: int=Field(ge=0,le=10000000,strict=True)
    daily_micros: int=Field(ge=0,le=200000000,strict=True)
    monthly_micros: int=Field(ge=0,le=1000000000,strict=True)
    expected_revision: int=Field(ge=1,strict=True)
    confirm: bool=Field(default=False,strict=True)

class ImageGenerationComfyPatch(StrictModel):
    enabled: bool=Field(strict=True)
    base_url: str=Field(max_length=64)
    checkpoint: str=Field(max_length=128)
    daily_limit: int=Field(ge=0,le=20,strict=True)
    expected_revision: int=Field(ge=1,strict=True)
    confirm: bool=Field(default=False,strict=True)

class ImagePolicyPatch(StrictModel):
    limit_mib: int=Field(ge=4,le=32,strict=True)
    retention_days: int=Field(ge=0,le=365,strict=True)
    expected_revision: int=Field(ge=1,strict=True)

class FileDelete(StrictModel):
    confirm: Literal[True]
    expected_sha256: str=Field(pattern=r"^[0-9a-f]{64}$")

class ImageCleanupSubmit(StrictModel):
    approval_token: str=Field(min_length=1,max_length=8192)
    confirm: Literal[True]

class ImageGenerationPreview(StrictModel):
    prompt: str=Field(min_length=1,max_length=2000)
    size: Literal[256,512,1024]
    provider: Literal["mock","openai_compatible","comfyui"]="mock"
    client_key: UUID

class ImageGenerationSubmit(StrictModel):
    prompt: str=Field(min_length=1,max_length=2000)
    size: Literal[256,512,1024]
    provider: Literal["mock","openai_compatible","comfyui"]="mock"
    approval_token: str=Field(min_length=1,max_length=8192)

class VisionCapabilityPatch(StrictModel):
    enabled: bool=Field(strict=True)
    confirm: bool=Field(default=False,strict=True)
    expected_revision: int=Field(ge=0,strict=True)
    model_revision: int=Field(ge=1,strict=True)

class MessageDraft(StrictModel):
    attachment_ids: list[UUID]=Field(default_factory=list,max_length=4)
    vision_approval: str|None=Field(default=None,max_length=8192)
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
    tool_mode: Literal["off","native","native_read","universal","auto"]="off"
    lookup_revision: int|None=Field(default=None,ge=1,strict=True)
    page_url: str|None=Field(default=None,min_length=1,max_length=1000)
    edge_read: bool=Field(default=False,strict=True)
    tool_confirm: bool=False
    tool_revision: int|None=Field(default=None,ge=0,strict=True)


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

class TokenBudgetPatch(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    enabled: bool=Field(strict=True)
    daily_limit: int=Field(ge=1,le=10**9,strict=True)
    monthly_limit: int=Field(ge=1,le=10**9,strict=True)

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
    new_key: str|None=Field(default=None,min_length=1,max_length=8192,repr=False)
    clear_stored_key: bool=Field(default=False,strict=True)
    expected_revision: int=Field(ge=1)
    config: ModelDraft


class AutoInfoPolicy(StrictModel):
    public_search: bool = False
    public_pages: bool = False
    fallback: bool = False
    share_title: bool = False
    split_read: bool=Field(default=False,strict=True)
    mode: Literal["off","confirm","auto"]
    expected_revision: int=Field(ge=0,strict=True)
    confirm: Literal[True]

class AutoInfoPlan(StrictModel):
    text: str=Field(min_length=1,max_length=8000)

class ToolPreview(AutoInfoPlan):
    mode: Literal["auto","native","native_read","universal"]

class AutoInfoExecute(AutoInfoPlan):
    expected_provider: Literal["brave","tavily","deepseek","off"]="brave"
    approval_token: str=Field(pattern="^[0-9a-f]{64}$")
    confirm: bool=False

class InfoNetworkPatch(StrictModel):
    mode: Literal["direct","system","manual"]
    proxy: str=Field(default="",max_length=256)
    expected_revision: int=Field(ge=0,strict=True)
    confirm: Literal[True]

class SearchModelRef(StrictModel):
    id: UUID
    revision: int=Field(ge=1,strict=True)

class InfoConfigPatch(StrictModel):
    search_model: SearchModelRef | None=None
    provider: Literal["auto","brave","tavily","deepseek","off"]
    daily_search_limit: int=Field(ge=0,le=1000,strict=True)
    daily_weather_limit: int=Field(ge=0,le=1000,strict=True)
    fetch_enabled: bool
    daily_native_limit: int=Field(ge=0,le=100,strict=True)
    expected_revision: int=Field(ge=0,strict=True)
    confirm: Literal[True]

class InfoTest(StrictModel):
    expected_provider: Literal["brave","tavily","deepseek","off"]="brave"
    service: Literal["weather","search"]
    confirm: Literal[True]

class InfoQuery(StrictModel):
    expected_provider: Literal["brave","tavily","deepseek","off"]="brave"
    query: str=Field(min_length=2,max_length=200)
    confirm: Literal[True]

    @model_validator(mode='after')
    def check_query(self):
        self.query=self.query.strip()
        if len(self.query)<2:
            raise ValueError('Query is empty')
        return self

class InfoFetch(StrictModel):
    url: str=Field(min_length=1,max_length=1000)
    expected_provider: Literal["deepseek"]
    confirm: Literal[True]

class EdgeTransfer(StrictModel):
    action: Literal["claim","result"]
    ticket: str=Field(default="",max_length=48)
    url: str=Field(default="",max_length=160)
    text: str=Field(default="",max_length=40000)
    truncated: bool=False
    error: Literal["EDGE_MISSING","EDGE_TIMEOUT","EDGE_OFF","EDGE_LOGIN"]|None=None

class PageTest(InfoFetch):
    search_model: SearchModelRef | None=None
    expected_revision: int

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

class MemorySourceRef(StrictModel):
    memory_id: UUID
    revision: int=Field(ge=1,strict=True)

class MemoryMergePreview(StrictModel):
    sources: list[MemorySourceRef]=Field(min_length=2,max_length=2)
    content: str=Field(min_length=1,max_length=1000)
    reason: str=Field(min_length=1,max_length=500)

class MemoryMergeConfirm(MemoryMergePreview):
    approval_token: str=Field(max_length=100)
    confirm: Literal[True]

class MemorySharePreview(StrictModel):
    memory_id: UUID
    expected_revision: int=Field(ge=1,strict=True)
    target_conversation_id: UUID
    valid_until: date

class MemoryShareConfirm(MemorySharePreview):
    approval_token: str=Field(max_length=100)
    confirm: Literal[True]

class MemoryMetadataPatch(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    category: Literal["uncategorized","preference","fact","event","plan","character_lore"]
    valid_from: date | None=None
    valid_until: date | None=None
    confirm: Literal[True]

class LifeEventFields(StrictModel):
    kind: Literal["plan","occurred","character_lore","anniversary"]
    title: str=Field(min_length=1,max_length=100)
    description: str=Field(default="",max_length=1000)
    event_date: date | None=None
    valid_from: date | None=None
    valid_until: date | None=None

class LifeEventCreate(LifeEventFields):
    source_message_id: UUID | None=None

class LifeEventUpdate(LifeEventFields):
    expected_revision: int=Field(ge=1,strict=True)
    status: Literal["pending","approved","rejected"]
    confirm: Literal[True]

class LifeEventDelete(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    confirm: Literal[True]

class MemoryDraft(StrictModel):
    content: str=Field(min_length=1,max_length=1000)

class MemoryPatch(MemoryDraft):
    expected_revision: int=Field(ge=1)
    status: Literal["pending","approved","rejected"]

class CharacterStatePatch(StrictModel):
    expected_revision: int=Field(ge=0,strict=True)
    action: Literal["set","clear","unlock"]
    mood: Literal["neutral","cheerful","quiet","busy"]="neutral"
    energy: int=Field(default=50,ge=0,le=100,strict=True)
    activity: str=Field(default="",max_length=200)
    enabled: bool=False
    locked: bool=False
    hours: int=Field(default=24,ge=1,le=24,strict=True)
    confirm: Literal[True]

class RelationEventProposal(StrictModel):
    target: str=Field(min_length=1,max_length=64)
    expected_revision: int=Field(ge=1,strict=True)
    label: str=Field(min_length=1,max_length=64)
    affinity: int=Field(ge=0,le=100,strict=True)
    reason: str=Field(min_length=1,max_length=500)

class RelationEventReview(StrictModel):
    expected_revision: int=Field(ge=1,strict=True)
    decision: Literal["approve","reject"]
    confirm: Literal[True]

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
    idle_only: bool=Field(default=False,strict=True)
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
                from .file_assets import check_files
                check_files(db.conn,cfg.data_dir)
                db.recover()
                from .edge_bridge import Bridge
                app.state.chat=ChatService(db,cfg,provider,gateway)
                app.state.chat.edge_bridge=Bridge(app.state.chat)
                app.state.stt_active=False
                app.state.tts_active=False
                app.state.scheduler=Scheduler(app.state.chat,scheduler_clock)
                app.state.chat.life=DigitalLife(app.state.chat,app.state.scheduler.clock)
                app.state.channels=Channels(app.state.chat,channel_adapter)
                app.state.channel_schedules=ChannelSchedules(app.state.channels,app.state.scheduler.clock)
                app.state.scheduler.channel_schedules=app.state.channel_schedules
                app.state.channels.governance.clock=app.state.scheduler.clock
                app.state.scheduler.channel_governance=app.state.channels.governance
                app.state.token=secrets.token_urlsafe(32)
                app.state.settings=cfg
                app.state.instance_key=secrets.token_bytes(32) if stop_callback else None
                if stop_callback:
                    (cfg.data_dir/IDENTITY).write_bytes(app.state.instance_key)
                app.state.scheduler.start()
                async def audio_cleanup_loop():
                    while True:
                        await asyncio.sleep(60)
                        svc=app.state.chat
                        if app.state.tts_active or app.state.stt_active:continue
                        try:
                            if AudioResources(svc).active_grant():continue
                            AudioResources(svc).automatic()
                        except Exception:
                            # Never repeatedly delete on a failing maintenance path.
                            svc.storage_fault=True
                            return
                app.state.audio_cleanup_task=asyncio.create_task(audio_cleanup_loop())
                yield
            finally:
                try:
                    if hasattr(app.state,"audio_cleanup_task"):
                        app.state.audio_cleanup_task.cancel()
                        await asyncio.gather(app.state.audio_cleanup_task,return_exceptions=True)
                    if hasattr(app.state,"scheduler"):
                        await app.state.scheduler.stop()
                        worker=app.state.chat.life.worker
                        if worker:
                            worker.cancel()
                            await asyncio.gather(worker,return_exceptions=True)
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
        from .edge_bridge import extension
        bridge=extension(request)
        if not bridge and origin and origin not in ("http://"+request.headers.get("host",""),):
            return fail("UNAUTHORIZED","不允许跨源访问",403)
        if not bridge and request.headers.get("sec-fetch-site") in ("cross-site","same-site"):
            return fail("UNAUTHORIZED","不允许跨站访问",403)
        raw_stt=request.method=="POST" and re.fullmatch(r"/api/v1/conversations/[0-9a-fA-F-]{36}/stt-transcribe",request.url.path)
        raw_avatar=request.method=="POST" and re.fullmatch(r"/api/v1/characters/[0-9a-fA-F-]{36}/avatar",request.url.path)
        raw_image=request.method=="POST" and request.url.path=="/api/v1/media/images"
        raw_file=request.method=="POST" and request.url.path=="/api/v1/media/files"
        expected_type="application/octet-stream" if raw_file else "audio/wav" if raw_stt else "image/png" if raw_avatar or raw_image else "application/json"
        if request.method in ("POST","PATCH","DELETE") and request.headers.get("content-type","").split(";")[0].lower()!=expected_type:
            return fail("INVALID_ARGUMENT","请求内容类型不正确",415)
        response=await call_next(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.exception_handler(Problem)
    async def on_problem(request,exc):
        if exc.code in ("DISK_LOW","STORAGE_UNAVAILABLE"):
            from .storage_log import record
            record(request.app.state.settings.data_dir,exc.code)
        return fail(exc.code,exc.message,exc.status,exc.retryable)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request,exc):
        return fail("INVALID_ARGUMENT","请求字段无效",400)

    @app.exception_handler(sqlite3.Error)
    async def on_storage(request,exc):
        from .storage import sqlite_primary
        from .storage_log import record
        code=sqlite_primary(exc)
        if code==sqlite3.SQLITE_FULL:
            request.app.state.chat.storage_fault=True
            record(request.app.state.settings.data_dir,"DISK_FULL")
            return fail("DISK_FULL","本地存储写满，请释放磁盘空间并安全重启",507,False)
        if code in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
            record(request.app.state.settings.data_dir,"STORAGE_BUSY")
            return fail("STORAGE_BUSY","本地存储正忙，请稍后重试",503,True)
        record(request.app.state.settings.data_dir,"STORAGE_ERROR")
        return fail("STORAGE_ERROR","本地存储操作失败",503,True)

    async def local(request: Request, x_session_token: Annotated[str|None,Header()]=None):
        if not x_session_token or not secrets.compare_digest(x_session_token,request.app.state.token):
            raise Problem("UNAUTHORIZED","本地会话授权无效",401)
        # Old native API clients keep their v1 contract. Browser writes must
        # identify the UI contract on every request, not just at connection.
        if request.method not in ("GET","HEAD","OPTIONS"):
            supplied=request.headers.get("x-cyberlife-ui")
            browser=any(name in request.headers for name in ("origin","sec-fetch-site","sec-fetch-mode"))
            path=request.url.path
            stopping=request.method=="POST" and (
                path=="/api/v1/runtime/stop" or
                re.fullmatch(r"/api/v1/(runs/[0-9a-fA-F-]{36}/cancel|media/image-generation/jobs/[0-9a-fA-F-]{36}/stop)",path)
            )
            if not stopping and (browser or supplied is not None) and supplied!=UI_CONTRACT:
                raise Problem("UI_VERSION_MISMATCH","前后端版本不一致，请更新完整程序包并刷新网页（Ctrl+F5）。",409)
        return request.app.state.chat

    Auth=Annotated[ChatService,Depends(local)]
    prefix="/api/v1"

    @app.get(prefix+"/health")
    async def health(request:Request):
        return {"edge_reader":True,"version":__version__,"ui_contract":UI_CONTRACT,"readiness":"ready","db_schema":46,"privacy_governance":True,"role_exchange":True,"companion_policy":True,"character_evolution":True,"memory_lineage":True,"structured_memory":True,"life_events":True,"persona_versions":True,"channel_retention":True,"channel_governance":True,"channel_scheduled_drafts":True,"channel_model_drafts":True,"channel_mock_drafts":True,"bilibili_article_workflow":True,"x_protocol_sandbox":True,"qq_protocol_sandbox":True,"channel_accounts":True,"local_file_assets":True,"image_resource_policy":True,"comfyui_image_generation":True,"live_image_generation":True,"mock_image_generation":True,"mock_vision_attachments":True,"vision_chat_completions":True,"image_library":True,"local_avatar_assets":True,"audio_resources":True,"tts_playback":True,"auto_speech":True,"media_foundation":True,"stt_recording":True,"provider":"mock","model_gateway":True,"group_chat":True,"memory":True,"social":True,"provider_presets":True,"private_context":True,"ai_drafts":True,"scheduled_tasks":True,"proactive_tasks":True,"channel_review":True}

    @app.get(prefix+"/session")
    async def session(request:Request):
        return {"token":request.app.state.token}

    @app.get(prefix+"/instance/proof")
    async def instance_proof(request:Request,nonce:str=Query(pattern="^[0-9a-f]{64}$")):
        key=request.app.state.instance_key
        if key is None:
            raise Problem("NOT_FOUND","非管理实例",404)
        return {"proof":proof(key,nonce),"ui":ui_dir is not None}

    def update_busy(request,svc,stats):
        return bool(stats["queued"] or stats["executing"] or svc.closing or svc.storage_fault
                    or request.app.state.tts_active or request.app.state.stt_active
                    or svc.probe_lock.locked() or getattr(getattr(svc,"auto_info",None),"pending",None)
                    or (hasattr(svc,"info_tools") and svc.info_tools.lock.locked())
                    or svc.db.one("SELECT 1 FROM image_generation_jobs WHERE state='running' LIMIT 1"))

    @app.get(prefix+"/runtime")
    async def runtime(request:Request,svc:Auth):
        stats=svc.runtime()
        return {**stats,"managed":stop_callback is not None,"update_busy":update_busy(request,svc,stats)}

    @app.get(prefix+"/storage/backups")
    async def storage_backups(svc:Auth):
        from .maintenance import backup_inventory
        try:
            return backup_inventory(svc.settings.data_dir)
        except (OSError,RuntimeError):
            raise Problem("STORAGE_UNAVAILABLE","无法读取本地备份目录",503,True) from None

    @app.post(prefix+"/runtime/pause")
    async def pause(body:PauseDraft,request:Request,svc:Auth):
        with svc.db.tx():
            svc.db.execute("UPDATE scheduler_state SET paused=? WHERE id=1",(int(body.paused),))
        svc.paused=body.paused
        if body.paused:
            svc.auto_speech_grant=None
            svc.auto_speech_preview=None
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
        if body.idle_only and update_busy(request,svc,svc.runtime()):
            raise Problem("RUN_BUSY","仍有任务，稍后再启动更新",409)
        svc.closing=True
        await request.app.state.scheduler.stop()
        await svc.shutdown()
        asyncio.get_running_loop().call_later(.2,stop_callback)
        return {"stopping":True}

    @app.get(prefix+"/desktop/notifications")
    async def desktop_notifications(svc:Auth):
        from .desktop import notification_count
        return notification_count(svc)

    @app.post(prefix+"/conversations/{cid}/privacy/export")
    async def privacy_export(cid:UUID,body:PrivacyExport,svc:Auth):
        return svc.privacy.export(str(cid),body.sections)

    @app.get(prefix+"/conversations/{cid}/privacy/audit")
    async def privacy_history(cid:UUID,svc:Auth):
        return svc.privacy.history(str(cid))

    @app.post(prefix+"/conversations/{cid}/privacy/preview")
    async def privacy_preview(cid:UUID,body:PrivacyMutation,svc:Auth):
        return svc.privacy.preview(str(cid),body.model_dump(mode="json"))

    @app.post(prefix+"/conversations/{cid}/privacy/apply")
    async def privacy_apply(cid:UUID,body:PrivacyConfirm,svc:Auth):
        return svc.privacy.apply(str(cid),body.model_dump(mode="json",exclude={"approval_token","confirm"}),body.approval_token)

    @app.post(prefix+"/conversations/{cid}/privacy/import-preview")
    async def privacy_import_preview(cid:UUID,body:PrivacyImport,svc:Auth):
        return svc.privacy.import_preview(str(cid),body.model_dump(mode="json"))

    @app.post(prefix+"/conversations/{cid}/privacy/import")
    async def privacy_import(cid:UUID,body:PrivacyImportConfirm,svc:Auth):
        return svc.privacy.import_apply(str(cid),body.model_dump(mode="json",exclude={"approval_token","confirm"}),body.approval_token)

    @app.post(prefix+"/conversations/{cid}/role-exchange/preview")
    async def role_exchange_preview(cid:UUID,body:RoleExchangePreview,svc:Auth):
        return svc.role_exchange.preview(str(cid),body.model_dump(mode="json"))

    @app.post(prefix+"/conversations/{cid}/role-exchange",status_code=202)
    async def role_exchange_start(cid:UUID,body:RoleExchangeConfirm,svc:Auth):
        return svc.role_exchange.submit(str(cid),body.model_dump(mode="json",exclude={"approval_token","confirm"}),body.approval_token)

    @app.get(prefix+"/conversations/{cid}/companion-policy")
    async def companion_policy(cid:UUID,request:Request,svc:Auth):
        return request.app.state.scheduler.companion.view(str(cid))

    @app.patch(prefix+"/conversations/{cid}/companion-policy")
    async def companion_policy_save(cid:UUID,body:CompanionPolicyPatch,request:Request,svc:Auth):
        return request.app.state.scheduler.companion.save(str(cid),body)

    @app.get(prefix+"/conversations/{cid}/companion-suggestions")
    async def companion_suggestions(cid:UUID,request:Request,svc:Auth):
        return request.app.state.scheduler.companion.suggestions(str(cid))

    @app.post(prefix+"/companion-jobs/preview")
    async def companion_preview(body:CompanionPreview,request:Request,svc:Auth):
        return request.app.state.scheduler.companion.preview(body)

    @app.post(prefix+"/companion-jobs",status_code=201)
    async def companion_create(body:CompanionConfirm,request:Request,svc:Auth):
        return request.app.state.scheduler.save(str(body.id),None,companion_request=body)

    @app.post(prefix+"/digital-life/sharing",status_code=201)
    async def enable_life_share(body:LifeShare,request:Request,svc:Auth):
        if body.window_end and body.window_end<=body.clock:
            raise Problem("INVALID_ARGUMENT","结束时间应晚于开始时间")
        if any(not word.strip() or len(word)>30 for word in body.preferences):
            raise Problem("INVALID_ARGUMENT","偏好词应为 1 至 30 字")
        config=JobConfig(window_end=body.window_end,conversation_id=body.conversation_id,title=SHARE_TITLE,content=SHARE_CONTENT,
                         clock=body.clock,offset_minutes=body.offset_minutes,enabled=True,
                         idle_minutes=15,cooldown_minutes=60)
        return request.app.state.scheduler.save(str(body.id),config.model_dump(mode="json"),share_role=str(body.character_id),
            share_options=body.model_dump(include={"preferences","allow_pick","remember","smalltalk","contextual"}))

    @app.get(prefix+"/scheduled-jobs")
    async def scheduled_jobs(request:Request,svc:Auth):
        return request.app.state.scheduler.list()

    @app.post(prefix+"/behavior-debug")
    async def behavior_debug(body:BehaviorScene,svc:Auth):
        from .behavior_debug import simulate
        result=await simulate(svc,body)
        return JSONResponse(result,status_code=202) if body.approval else result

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

    @app.get(prefix+"/characters/{rid}/accounts")
    async def character_accounts(rid:UUID,svc:Auth):
        return role_accounts(svc,rid)

    @app.patch(prefix+"/characters/{rid}/accounts")
    async def change_character_accounts(rid:UUID,body:AccountChange,svc:Auth):
        return role_accounts(svc,rid,body)

    @app.get(prefix+"/conversations/{cid}/role-memory")
    async def role_scope(cid:UUID,svc:Auth):
        return manage_role_memory(svc,str(cid))

    @app.patch(prefix+"/conversations/{cid}/role-memory")
    async def change_role_scope(cid:UUID,body:ScopeChange,svc:Auth):
        return manage_role_memory(svc,str(cid),body)

    @app.get(prefix+"/characters")
    async def characters(svc:Auth,cursor:str="",limit:int=Query(50,ge=1,le=100)):
        rows=svc.db.all("SELECT c.*,(SELECT a.id FROM role_avatars v JOIN image_resources a ON a.id=v.asset_id WHERE v.character_id=c.id AND a.owner_id=c.owner_id) AS avatar_asset_id FROM characters c WHERE c.owner_id=? AND c.id>? AND NOT EXISTS(SELECT 1 FROM diagnostic_runs d WHERE d.character_id=c.id) ORDER BY c.id LIMIT ?",(OWNER,cursor,limit+1))
        return {"items":rows[:limit],"next_cursor":rows[limit-1]["id"] if len(rows)>limit else None}

    @app.get(prefix+"/channels/capabilities")
    async def channel_capabilities(request:Request,svc:Auth):
        return request.app.state.channels.capabilities()

    @app.get(prefix+"/channel-accounts")
    async def channel_accounts(request:Request,svc:Auth):
        return request.app.state.channels.accounts()

    @app.patch(prefix+"/channel-accounts/{aid}")
    async def channel_account_patch(aid:UUID,body:ChannelAccountPatch,request:Request,svc:Auth):
        return request.app.state.channels.save_account(str(aid),body)

    @app.get(prefix+"/channel-accounts/{aid}/x-sandbox")
    async def x_sandbox_policy(aid:UUID,request:Request,svc:Auth):
        return request.app.state.channels.x_policy_view(str(aid))

    @app.patch(prefix+"/channel-accounts/{aid}/x-sandbox")
    async def x_sandbox_policy_patch(aid:UUID,body:XSandboxPolicy,request:Request,svc:Auth):
        return request.app.state.channels.save_x_policy(str(aid),body)

    @app.post(prefix+"/channels/{cid}/x-sandbox-read")
    async def x_sandbox_read(cid:UUID,body:XLookup,request:Request,svc:Auth):
        return await request.app.state.channels.sandbox_read(str(cid),body.post_id,body.expected_revision)

    @app.get(prefix+"/channels/{cid}/binding")
    async def channel_binding(cid:UUID,request:Request,svc:Auth):
        return request.app.state.channels.binding(str(cid))

    @app.patch(prefix+"/channels/{cid}/binding")
    async def channel_bind(cid:UUID,body:ChannelBindingPatch,request:Request,svc:Auth):
        return request.app.state.channels.bind(str(cid),body.expected_revision,str(body.character_id) if body.character_id else None)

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

    @app.post(prefix+"/channels/{cid}/qq-sandbox")
    async def qq_sandbox(cid:UUID,body:QQSandboxEvent,request:Request,svc:Auth):
        return request.app.state.channels.qq_sandbox(str(cid),body)

    @app.post(prefix+"/channels/{cid}/mock-event")
    async def mock_event(cid:UUID,body:InboundDraft,request:Request,svc:Auth):
        return request.app.state.channels.mock_event(str(cid),body.event_id,body.actor_id,body.destination,body.content)

    @app.post(prefix+"/channels/{cid}/read-x")
    async def read_x(cid:UUID,body:XLookup,request:Request,svc:Auth):
        return await request.app.state.channels.read_x(str(cid),body.post_id,body.expected_revision)

    @app.patch(prefix+"/channel-accounts/{aid}/draft-policy")
    async def channel_draft_policy(aid:UUID,body:ChannelDraftPolicy,request:Request,svc:Auth):
        return request.app.state.channels.save_draft_policy(str(aid),body)

    @app.post(prefix+"/channels/{cid}/generate-draft")
    async def channel_generate_draft(cid:UUID,body:ChannelDraftGenerate,request:Request,svc:Auth):
        return request.app.state.channels.generate_draft(str(cid),body)

    @app.patch(prefix+"/channel-accounts/{aid}/model-draft-policy")
    async def channel_model_policy(aid:UUID,body:ChannelModelPolicy,request:Request,svc:Auth):
        return request.app.state.channels.models.save(str(aid),body)

    @app.post(prefix+"/channels/{cid}/model-draft-preview")
    async def channel_model_preview(cid:UUID,body:ChannelModelGenerate,request:Request,svc:Auth):
        return request.app.state.channels.models.preview(str(cid),body)

    @app.post(prefix+"/channels/{cid}/model-draft-generate")
    async def channel_model_generate(cid:UUID,body:ChannelModelGenerate,request:Request,svc:Auth):
        return await request.app.state.channels.models.generate(str(cid),body)

    @app.get(prefix+"/channels/{cid}/governance")
    async def channel_governance(cid:UUID,request:Request,svc:Auth,kind:Literal["events","drafts","audit"]="audit",status:str=Query(default="",max_length=40),limit:int=Query(default=50,ge=1,le=100),offset:int=Query(default=0,ge=0,le=100000)):
        return request.app.state.channels.governance.records(str(cid),kind,status,limit,offset)

    @app.post(prefix+"/channels/{cid}/redaction-preview")
    async def channel_redaction_preview(cid:UUID,body:ChannelRedactionPreview,request:Request,svc:Auth):
        return request.app.state.channels.governance.preview(str(cid),body.retention_days)

    @app.post(prefix+"/channels/{cid}/redact")
    async def channel_redact(cid:UUID,body:ChannelRedactionConfirm,request:Request,svc:Auth):
        return request.app.state.channels.governance.redact(str(cid),body)

    @app.get(prefix+"/channels/{cid}/retention")
    async def channel_retention(cid:UUID,request:Request,svc:Auth):
        return request.app.state.channels.governance.retention(str(cid))

    @app.put(prefix+"/channels/{cid}/retention")
    async def channel_retention_save(cid:UUID,body:ChannelRetentionSave,request:Request,svc:Auth):
        return request.app.state.channels.governance.save_retention(str(cid),body)

    @app.post(prefix+"/channels/{cid}/draft-redaction-preview")
    async def channel_draft_redaction_preview(cid:UUID,body:ChannelRedactionPreview,request:Request,svc:Auth):
        return request.app.state.channels.governance.draft_preview(str(cid),body.retention_days)

    @app.post(prefix+"/channels/{cid}/redact-drafts")
    async def channel_redact_drafts(cid:UUID,body:ChannelRedactionConfirm,request:Request,svc:Auth):
        return request.app.state.channels.governance.redact_drafts(str(cid),body)

    @app.get(prefix+"/channel-schedules")
    async def channel_schedule_list(request:Request,svc:Auth):
        return request.app.state.channel_schedules.list()

    @app.put(prefix+"/channel-schedules/{jid}")
    async def channel_schedule_save(jid:UUID,body:ChannelScheduleSave,request:Request,svc:Auth):
        return request.app.state.channel_schedules.save(str(jid),body)

    @app.get(prefix+"/outbox")
    async def outbox(request:Request,svc:Auth):
        return request.app.state.channels.drafts()

    @app.post(prefix+"/outbox",status_code=201)
    async def create_outbox(body:OutboxCreate,request:Request,svc:Auth):
        return request.app.state.channels.create(str(body.id),str(body.channel_id),body.title,body.content,str(body.source_id) if body.source_id else None)

    @app.patch(prefix+"/outbox/{oid}")
    async def edit_outbox(oid:UUID,body:OutboxPatch,request:Request,svc:Auth):
        return request.app.state.channels.edit(str(oid),body.expected_revision,body.title,body.content)

    @app.patch(prefix+"/outbox/{oid}/article")
    async def edit_article(oid:UUID,body:ArticleParams,request:Request,svc:Auth):
        return request.app.state.channels.save_article(str(oid),body)

    @app.get(prefix+"/outbox/{oid}/approved-copy")
    async def approved_copy(oid:UUID,revision:int,request:Request,svc:Auth):
        return request.app.state.channels.approved_article(str(oid),revision)

    @app.post(prefix+"/outbox/{oid}/article-submission")
    async def submit_article(oid:UUID,body:ArticleSubmit,request:Request,svc:Auth):
        return request.app.state.channels.submit_article(str(oid),body)

    @app.patch(prefix+"/outbox/{oid}/article-submission")
    async def article_status(oid:UUID,body:ArticleStatus,request:Request,svc:Auth):
        return request.app.state.channels.article_status(str(oid),body)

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
        return svc.update_character(str(cid),body.expected_revision,merged,auto_info(svc))

    @app.get(prefix+"/digital-life/inbox")
    async def life_inbox(svc:Auth):
        return svc.life.inbox()

    @app.get(prefix+"/characters/{cid}/digital-life")
    async def life_profile(cid:UUID,svc:Auth):
        return svc.life.view(str(cid))

    @app.post(prefix+"/characters/{cid}/digital-life")
    async def life_save(cid:UUID,body:LifeProfile,svc:Auth,run:bool=False):
        return await svc.life.save(str(cid),body,run)

    @app.post(prefix+"/characters/{cid}/digital-life/judge")
    async def life_judge(cid:UUID,body:LifeJudgment,svc:Auth):
        from .life_judgment import judge
        return await judge(svc.life,str(cid),body.revision,body.scope)

    @app.get(prefix+"/characters/{cid}/digital-life/{key}/memory")
    async def life_memory_preview(cid:UUID,key:str,revision:int,svc:Auth):
        return svc.life.destinations(str(cid),key,revision)

    @app.post(prefix+"/characters/{cid}/digital-life/{key}/memory")
    async def life_memory(cid:UUID,key:str,revision:int,conversation_id:UUID,svc:Auth):
        return svc.life.remember(str(cid),key,revision,str(conversation_id))

    @app.post(prefix+"/characters/{cid}/digital-life/{key}/{decision}")
    async def life_review(cid:UUID,key:str,decision:Literal["saved","ignored"],revision:int,svc:Auth):
        return svc.life.review(str(cid),key,decision,revision)

    @app.get(prefix+"/characters/{cid}/persona-history")
    async def persona_history(cid:UUID,svc:Auth):
        return svc.personas.view(str(cid))

    @app.post(prefix+"/characters/{cid}/growth-proposals")
    async def growth_propose(cid:UUID,body:GrowthProposal,svc:Auth):
        return svc.personas.propose(str(cid),body)

    @app.post(prefix+"/characters/{cid}/growth-proposals/{pid}/review")
    async def growth_review(cid:UUID,pid:UUID,body:GrowthReview,svc:Auth):
        return svc.personas.review(str(cid),str(pid),body)

    @app.post(prefix+"/characters/{cid}/persona-versions/{vid}/rollback")
    async def persona_rollback(cid:UUID,vid:UUID,body:PersonaRollback,svc:Auth):
        return svc.personas.rollback(str(cid),str(vid),body)

    @app.delete(prefix+"/characters/{cid}")
    async def archive_character(cid:UUID,body:Archive,svc:Auth):
        return svc.archive_character(str(cid),body.expected_revision)

    def info(svc):
        return svc.get_info_tools()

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
        return auto_info(svc).save(str(cid),body.mode,body.expected_revision,body.public_search,body.public_pages,body.fallback,body.share_title,body.split_read)

    @app.get(prefix+"/info/page-preview/{key}")
    async def read_page_preview(key:str,svc:Auth):
        from .auto_info import page_preview
        from fastapi.responses import JSONResponse
        return JSONResponse(page_preview(svc,key),headers={"Cache-Control":"no-store"})

    @app.post(prefix+"/conversations/{cid}/tool-preview")
    async def tool_preview(cid:UUID,body:ToolPreview,svc:Auth):
        from .tool_runtime import preview_route
        key=str(cid)
        if svc.conversation(key)["kind"]!="private":
            raise Problem("INVALID_ARGUMENT","自主联网仅支持私聊")
        return preview_route(body.mode,body.text,svc.snapshot(key)["model"],info(svc))

    @app.post(prefix+"/conversations/{cid}/info-preview")
    async def info_preview(cid:UUID,body:AutoInfoPlan,svc:Auth):
        return auto_info(svc).preview(str(cid),body.text)

    @app.post(prefix+"/conversations/{cid}/info-execute")
    async def info_execute(cid:UUID,body:AutoInfoExecute,svc:Auth):
        return await auto_info(svc).execute(str(cid),body.text,body.approval_token,body.confirm,body.expected_provider)

    @app.get(prefix+"/conversations/{cid}/info-audit")
    async def info_audit(cid:UUID,svc:Auth):
        return {"items":auto_info(svc).audit(str(cid))}

    @app.post(prefix+"/conversations/{cid}/voice-policy/preview")
    async def auto_speech_preview(cid:UUID,body:AutoSpeechPreview,svc:Auth):
        return AutoSpeech(svc).preview(str(cid),body.continuous)

    @app.post(prefix+"/conversations/{cid}/voice-policy")
    async def auto_speech_start(cid:UUID,body:AutoSpeechStart,svc:Auth):
        return AutoSpeech(svc).start(str(cid),str(body.preview_id))

    @app.get(prefix+"/conversations/{cid}/voice-policy/{gid}")
    async def auto_speech_status(cid:UUID,gid:UUID,svc:Auth):
        a=AutoSpeech(svc)
        return a.view(a.current(str(cid),str(gid),True))

    @app.delete(prefix+"/conversations/{cid}/voice-policy")
    async def auto_speech_stop(cid:UUID,body:AutoSpeechGrant,svc:Auth):
        return AutoSpeech(svc).revoke(str(cid),str(body.grant_id))

    @app.post(prefix+"/conversations/{cid}/voice-next")
    async def auto_speech_next(cid:UUID,body:AutoSpeechGrant,request:Request,svc:Auth):
        if request.app.state.tts_active or request.app.state.stt_active:
            raise Problem("MEDIA_LIMIT","已有语音操作执行中",429)
        request.app.state.tts_active=True
        try:
            return await AutoSpeech(svc).next(str(cid),str(body.grant_id))
        finally:
            request.app.state.tts_active=False

    @app.get(prefix+"/media/audio")
    async def audio_resources(svc:Auth,offset:int=Query(default=0,ge=0,le=1000000)):
        return AudioResources(svc).list(offset)

    @app.patch(prefix+"/media/audio-policy")
    async def audio_policy(body:AudioPolicyPatch,svc:Auth):
        return AudioResources(svc).save(body)

    @app.get(prefix+"/media/audio-usage")
    async def audio_usage(svc:Auth):
        return AudioResources(svc).usage()

    @app.get(prefix+"/media/audio/{jid}/wav")
    async def audio_resource_wav(jid:UUID,svc:Auth):
        return Response(AudioResources(svc).audio(str(jid)),media_type="audio/wav",headers={"Content-Disposition":"inline; filename=speech.wav"})

    @app.delete(prefix+"/media/audio/{jid}")
    async def audio_resource_delete(jid:UUID,body:TTSDelete,svc:Auth,request:Request):
        if request.app.state.tts_active or AudioResources(svc).active_grant():
            raise Problem("MEDIA_LIMIT","请先停止朗读与合成",409)
        return AudioResources(svc).delete(str(jid))

    @app.post(prefix+"/media/audio-cleanup/preview")
    async def audio_cleanup_preview(svc:Auth):
        return AudioResources(svc).preview()

    @app.post(prefix+"/media/audio-cleanup")
    async def audio_cleanup(body:TTSGenerate,svc:Auth,request:Request):
        if request.app.state.tts_active or AudioResources(svc).active_grant():
            raise Problem("MEDIA_LIMIT","请先停止朗读与合成",409)
        return AudioResources(svc).cleanup(body.approval_token)

    @app.get(prefix+"/media/tts-settings")
    async def tts_settings(svc:Auth):
        return TTS(svc).settings()

    @app.patch(prefix+"/media/tts-settings")
    async def tts_save(body:TTSSettingsPatch,svc:Auth):
        return TTS(svc).save(body)

    @app.get(prefix+"/media/tts-voices")
    async def tts_voices(request:Request,svc:Auth):
        if request.app.state.tts_active or request.app.state.stt_active:raise Problem("MEDIA_LIMIT","已有语音操作执行中",429)
        request.app.state.tts_active=True
        try:
            return {"items":await voice_engine.voices()}
        except Exception:
            raise Problem("MEDIA_SYNTHESIS_ERROR","无法读取 Windows 已安装音色",502)
        finally:
            request.app.state.tts_active=False

    @app.get(prefix+"/media/tts-requests")
    async def tts_requests(svc:Auth):
        return TTS(svc).recent()

    async def read_png(request,x=None,y=None,size=None):
        if getattr(request.app.state,"avatar_active",False):
            raise Problem("MEDIA_LIMIT","已有图片处理任务",429)
        request.app.state.avatar_active=True
        try:
            buf=bytearray()
            try:
                async with asyncio.timeout(15):
                    async for part in request.stream():
                        if len(buf)+len(part)>image_assets.MAX_UPLOAD:
                            raise Problem("ASSET_TOO_LARGE","PNG 最大5MiB",413)
                        buf.extend(part)
            except TimeoutError:
                raise Problem("MEDIA_LIMIT","图片上传超时",408)
            try:
                from .resource_guard import guarded_thread
                return await guarded_thread(image_assets.avatar_png,bytes(buf),x,y,size)
            except AssetError:
                raise Problem("ASSET_INVALID","仅支持最长边1024、8位 RGB/RGBA 非交错 PNG，有效方形裁剪；不支持动画或损坏图片",400)
        finally:
            request.app.state.avatar_active=False

    @app.get(prefix+"/media/image-generation/settings")
    async def image_generation_settings(svc:Auth):
        return ImageGeneration(svc).settings()

    @app.patch(prefix+"/media/image-generation/settings")
    async def image_generation_settings_save(body:ImageGenerationSettingsPatch,svc:Auth):
        return ImageGeneration(svc).save_settings(body.enabled,body.daily_limit,body.expected_revision)

    @app.get(prefix+"/media/image-generation/live-settings")
    async def image_generation_live_settings(svc:Auth):
        return ImageGeneration(svc).live_settings()

    @app.patch(prefix+"/media/image-generation/live-settings")
    async def image_generation_live_save(body:ImageGenerationLivePatch,svc:Auth):
        return ImageGeneration(svc).save_live(body)

    @app.get(prefix+"/media/image-generation/comfy-settings")
    async def image_generation_comfy_settings(svc:Auth):
        return ImageGeneration(svc).comfy_settings()

    @app.patch(prefix+"/media/image-generation/comfy-settings")
    async def image_generation_comfy_save(body:ImageGenerationComfyPatch,svc:Auth):
        return ImageGeneration(svc).save_comfy(body)

    @app.post(prefix+"/media/image-generation/comfy-probe")
    async def image_generation_comfy_probe(body:TTSDelete,svc:Auth):
        return await ImageGeneration(svc).probe_comfy()

    @app.post(prefix+"/media/image-generation/jobs/{jid}/stop")
    async def image_generation_comfy_stop(jid:UUID,body:TTSDelete,svc:Auth):
        return ImageGeneration(svc).stop_comfy(str(jid))

    @app.get(prefix+"/media/image-generation/jobs")
    async def image_generation_recent(svc:Auth):
        return ImageGeneration(svc).recent()

    @app.post(prefix+"/media/image-generation/preview")
    async def image_generation_preview(body:ImageGenerationPreview,svc:Auth):
        return ImageGeneration(svc).preview(body.prompt,body.size,str(body.client_key),body.provider)

    @app.post(prefix+"/media/image-generation/jobs")
    async def image_generation_submit(body:ImageGenerationSubmit,svc:Auth):
        return await ImageGeneration(svc).generate(body.prompt,body.size,body.approval_token,body.provider)

    @app.get(prefix+"/media/image-generation/jobs/{jid}/preview")
    async def image_generation_content(jid:UUID,svc:Auth):
        return Response(ImageGeneration(svc).content(str(jid)),media_type="image/png")

    @app.post(prefix+"/media/image-generation/jobs/{jid}/save")
    async def image_generation_save(jid:UUID,body:TTSDelete,svc:Auth):
        return ImageGeneration(svc).save_image(str(jid))

    @app.post(prefix+"/media/image-generation/jobs/{jid}/discard")
    async def image_generation_discard(jid:UUID,body:TTSDelete,svc:Auth):
        return ImageGeneration(svc).discard(str(jid))

    @app.get(prefix+"/media/files")
    async def file_list(svc:Auth):
        from .file_assets import Files
        return Files(svc).listing()

    @app.post(prefix+"/media/files")
    async def file_import(request:Request,svc:Auth,name:str=Query(min_length=1,max_length=160)):
        from .file_assets import Files,MAX_FILE,safe_name
        Media(svc).check()
        if not safe_name(name):raise Problem("INVALID_ARGUMENT","文件名不合法",400)
        if getattr(request.app.state,"file_upload_active",False):raise Problem("MEDIA_BUSY","已有文件导入任务",409)
        request.app.state.file_upload_active=True
        try:
            buf=bytearray()
            try:
                async with asyncio.timeout(30):
                    async for part in request.stream():
                        if len(buf)+len(part)>MAX_FILE:raise Problem("ASSET_TOO_LARGE","单文件最大32MiB",413)
                        buf.extend(part)
            except TimeoutError:raise Problem("MEDIA_LIMIT","文件上传超时",408) from None
            return Files(svc).add(name,buf)
        finally:request.app.state.file_upload_active=False

    @app.post(prefix+"/media/files/orphans/preview")
    async def file_orphans_preview(request:Request,svc:Auth):
        from .file_assets import Files
        if getattr(request.app.state,"file_upload_active",False):raise Problem("MEDIA_BUSY","文件导入中",409)
        return Files(svc).orphan_preview()

    @app.post(prefix+"/media/files/orphans/cleanup")
    async def file_orphans_cleanup(body:ImageCleanupSubmit,request:Request,svc:Auth):
        from .file_assets import Files
        if getattr(request.app.state,"file_upload_active",False):raise Problem("MEDIA_BUSY","文件导入中",409)
        return Files(svc).orphan_cleanup(body.approval_token)

    @app.delete(prefix+"/media/files/{aid}")
    async def file_delete(aid:UUID,body:FileDelete,request:Request,svc:Auth):
        from .file_assets import Files
        if getattr(request.app.state,"file_upload_active",False):raise Problem("MEDIA_BUSY","文件导入中",409)
        return Files(svc).delete(str(aid),body.expected_sha256)

    @app.get(prefix+"/media/files/{aid}")
    async def file_download(aid:UUID,svc:Auth):
        from .file_assets import Files
        from urllib.parse import quote
        row,data=Files(svc).content(str(aid))
        return Response(data,media_type="application/octet-stream",headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(row["name"],safe="")})

    @app.get(prefix+"/media/image-policy")
    async def image_policy(svc:Auth):
        return Images(svc).usage()

    @app.patch(prefix+"/media/image-policy")
    async def image_policy_save(body:ImagePolicyPatch,svc:Auth):
        return Images(svc).save_policy(body.limit_mib*1048576,body.retention_days,body.expected_revision)

    @app.post(prefix+"/media/image-cleanup/preview")
    async def image_cleanup_preview(svc:Auth):
        return Images(svc).cleanup_preview()

    @app.post(prefix+"/media/image-cleanup")
    async def image_cleanup(body:ImageCleanupSubmit,svc:Auth):
        return Images(svc).cleanup(body.approval_token)

    @app.get(prefix+"/media/images")
    async def image_library(svc:Auth,offset:int=Query(default=0,ge=0,le=1000000),library_only:bool=False,reference:Literal["all","unused","referenced"]="all",source:Literal["all","role","imported","mock","openai_compatible","comfyui"]="all"):
        return Images(svc).list(offset,library_only,reference,source)

    @app.post(prefix+"/media/images")
    async def image_import(request:Request,svc:Auth):
        Media(svc).check()
        return Images(svc).import_image(await read_png(request))

    @app.get(prefix+"/media/images/{aid}/{kind}")
    async def image_resource(aid:UUID,kind:Literal["original","thumbnail"],svc:Auth):
        return Response(Images(svc).resource(str(aid),kind),media_type="image/png")

    @app.delete(prefix+"/media/images/{aid}")
    async def image_remove(aid:UUID,body:TTSDelete,svc:Auth):
        return Images(svc).delete(str(aid))

    @app.post(prefix+"/characters/{rid}/avatar-select")
    async def avatar_select(rid:UUID,body:AvatarSelect,svc:Auth):
        return Images(svc).select(str(rid),body.expected_revision,str(body.asset_id))

    @app.get(prefix+"/characters/{rid}/avatar")
    async def avatar_info(rid:UUID,svc:Auth):
        return Images(svc).info(str(rid))

    @app.post(prefix+"/characters/{rid}/avatar")
    async def avatar_save(rid:UUID,request:Request,svc:Auth,expected_revision:int=Query(ge=1),x:int|None=None,y:int|None=None,size:int|None=None):
        images=Images(svc)
        images.guard(str(rid),expected_revision)
        if (x is None or y is None or size is None) and any(v is not None for v in (x,y,size)):
            raise Problem("INVALID_ARGUMENT","裁剪参数必须完整",400)
        asset=await read_png(request,x,y,size)
        return images.save(str(rid),expected_revision,asset)

    @app.get(prefix+"/characters/{rid}/avatar/{kind}")
    async def avatar_content(rid:UUID,kind:Literal["original","thumbnail"],svc:Auth):
        return Response(Images(svc).content(str(rid),kind),media_type="image/png")

    @app.delete(prefix+"/characters/{rid}/avatar")
    async def avatar_remove(rid:UUID,body:MediaArchive,svc:Auth):
        return Images(svc).remove(str(rid),body.expected_revision)

    @app.get(prefix+"/characters/{rid}/voice")
    async def character_voice(rid:UUID,svc:Auth):
        return TTS(svc).voice(str(rid))

    @app.patch(prefix+"/characters/{rid}/voice")
    async def character_voice_save(rid:UUID,body:VoicePatch,svc:Auth):
        return TTS(svc).set_voice(str(rid),body)

    # Both audition and committed-message generation have explicit, scoped IDs.
    @app.get(prefix+"/characters/{rid}/speech")
    async def tts_list(rid:UUID,svc:Auth,cid:UUID|None=None,mid:UUID|None=None):
        return TTS(svc).list(str(cid) if cid else None,str(mid) if mid else None,str(rid))

    @app.post(prefix+"/characters/{rid}/speech/preview")
    async def tts_preview(rid:UUID,body:TTSPreview,svc:Auth,cid:UUID|None=None,mid:UUID|None=None):
        return TTS(svc).preview(str(cid) if cid else None,str(mid) if mid else None,str(rid),str(body.client_key))

    @app.post(prefix+"/characters/{rid}/speech")
    async def tts_generate(rid:UUID,body:TTSGenerate,request:Request,svc:Auth,cid:UUID|None=None,mid:UUID|None=None):
        if request.app.state.tts_active or request.app.state.stt_active:
            raise Problem("MEDIA_LIMIT","已有语音操作执行中",429)
        request.app.state.tts_active=True
        try:
            return await TTS(svc).generate(str(cid) if cid else None,str(mid) if mid else None,str(rid),body.approval_token)
        finally:
            request.app.state.tts_active=False

    @app.get(prefix+"/characters/{rid}/speech/{jid}/audio")
    async def tts_audio(rid:UUID,jid:UUID,svc:Auth,cid:UUID|None=None,mid:UUID|None=None):
        data=TTS(svc).audio(str(jid),str(cid) if cid else None,str(mid) if mid else None,str(rid))
        return Response(data,media_type="audio/wav",headers={"Content-Disposition":"inline; filename=speech.wav"})

    @app.delete(prefix+"/characters/{rid}/speech/{jid}")
    async def tts_delete(rid:UUID,jid:UUID,body:TTSDelete,svc:Auth,request:Request,cid:UUID|None=None,mid:UUID|None=None):
        if request.app.state.tts_active or AudioResources(svc).active_grant():
            raise Problem("MEDIA_LIMIT","请先停止朗读与合成",409)
        return TTS(svc).delete(str(jid),str(cid) if cid else None,str(mid) if mid else None,str(rid))

    @app.get(prefix+"/media/stt-settings")
    async def stt_settings(svc:Auth):
        return STT(svc).settings()

    @app.patch(prefix+"/media/stt-settings")
    async def stt_save(body:STTSettingsPatch,svc:Auth):
        return STT(svc).save(body)

    @app.get(prefix+"/media/stt-requests")
    async def stt_requests(svc:Auth):
        return STT(svc).recent()

    @app.post(prefix+"/conversations/{cid}/stt-preview")
    async def stt_preview(cid:UUID,body:STTPreview,svc:Auth):
        return STT(svc).preview(str(cid),body)

    @app.post(prefix+"/conversations/{cid}/stt-transcribe")
    async def stt_transcribe(cid:UUID,request:Request,svc:Auth,x_media_approval:Annotated[str|None,Header()]=None):
        stt=STT(svc)
        approved=stt.decode(x_media_approval)
        if approved.get("type") is not None or approved.get("cid")!=str(cid):
            raise Problem("MEDIA_APPROVAL_REQUIRED","确认不属于当前会话",403)
        if request.app.state.stt_active or request.app.state.tts_active:
            raise Problem("MEDIA_LIMIT","已有录音识别执行中",429)
        length=request.headers.get("content-length")
        if length is not None and (len(length)>8 or not length.isdecimal() or int(length)!=approved["bytes"]):
            raise Problem("ASSET_INVALID","录音长度与确认不一致",400)
        request.app.state.stt_active=True
        try:
            data=bytearray()
            try:
                async with asyncio.timeout(10):
                    async for chunk in request.stream():
                        if len(data)+len(chunk)>min(MAX_BYTES,approved["bytes"]):
                            raise Problem("ASSET_TOO_LARGE","录音大小超限",413)
                        data.extend(chunk)
            except TimeoutError:
                raise Problem("ASSET_INVALID","录音上传超时",408)
            return await stt.transcribe(str(cid),x_media_approval,bytes(data))
        finally:
            request.app.state.stt_active=False

    @app.get(prefix+"/media/profiles")
    async def media_profiles(svc:Auth):
        return Media(svc).profiles()

    @app.post(prefix+"/media/profiles",status_code=201)
    async def media_create(body:MediaProfileCreate,svc:Auth):
        return Media(svc).create(str(body.id),body.label,body.capability)

    @app.patch(prefix+"/media/profiles/{pid}")
    async def media_patch(pid:str,body:MediaProfilePatch,svc:Auth):
        return Media(svc).update(pid,body.label,body.enabled,body.expected_revision)

    @app.delete(prefix+"/media/profiles/{pid}")
    async def media_archive(pid:str,body:MediaArchive,svc:Auth):
        return Media(svc).archive(pid,body.expected_revision)

    @app.get(prefix+"/media/settings")
    async def media_settings(svc:Auth):
        return Media(svc).settings()

    @app.patch(prefix+"/media/settings")
    async def media_settings_patch(body:MediaSettingsPatch,svc:Auth):
        return Media(svc).save_settings(body.daily_stt_limit,body.daily_tts_limit,body.expected_revision)

    @app.post(prefix+"/media/profiles/{pid}/test")
    async def media_test(pid:str,body:MediaTest,svc:Auth):
        return Media(svc).test(pid,body.expected_revision,body.settings_revision,str(body.client_key),body.confirm)

    @app.get(prefix+"/media/jobs")
    async def media_jobs(svc:Auth):
        return Media(svc).recent()

    @app.get(prefix+"/media/jobs/{jid}")
    async def media_job(jid:UUID,svc:Auth):
        return Media(svc).job(str(jid))

    @app.get(prefix+"/info/status")
    async def info_status(svc:Auth):
        return info(svc).status()

    @app.get(prefix+"/info/requests")
    async def info_requests(svc:Auth):
        return {"items":info(svc).recent_requests()}

    @app.patch(prefix+"/info/config")
    async def save_info_config(body:InfoConfigPatch,svc:Auth):
        return info(svc).save_config(body.provider,body.daily_search_limit,body.daily_weather_limit,body.fetch_enabled,body.daily_native_limit,body.expected_revision,body.search_model.model_dump(mode="json") if body.search_model else None)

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
            info(svc).require_provider(body.expected_provider)
            await info(svc).search("DeepSeek API")
        return {"ok":True,"service":body.service,"elapsed_ms":round((monotonic()-start)*1000)}

    @app.post(prefix+"/info/geocode")
    async def geocode(body:InfoQuery,svc:Auth):
        return await info(svc).geocode(body.query.strip())

    @app.post(prefix+"/info/weather")
    async def weather(body:WeatherQuery,svc:Auth):
        return await info(svc).weather(body.latitude,body.longitude)

    @app.post(prefix+"/info/page-dns")
    async def page_dns(body:InfoFetch,svc:Auth):
        return {"mode":await info(svc).check_page_dns(body.url)}

    @app.get(prefix+"/edge/status")
    async def edge_status(svc:Auth):
        return svc.edge_bridge.status()

    @app.post(prefix+"/edge/pair")
    async def edge_pair(svc:Auth):
        return svc.edge_bridge.start()

    @app.post(prefix+"/edge/revoke")
    async def edge_revoke(svc:Auth):
        return svc.edge_bridge.revoke()

    @app.post(prefix+"/edge/bridge")
    async def edge_bridge(request:Request):
        return await request.app.state.chat.edge_bridge.exchange(request,EdgeTransfer)

    @app.post(prefix+"/runs/{rid}/edge-read")
    async def edge_read(rid:UUID,body:EdgeTransfer,svc:Auth):
        from .edge_reader import transfer
        if getattr(svc,"edge_jobs",{}).get(str(rid),{}).get("paired"):
            raise Problem("EDGE_BUSY","由已配对扩展处理",409)
        return transfer(svc,str(rid),body)

    @app.post(prefix+"/info/page-test")
    async def page_test(body:PageTest,svc:Auth):
        from .page_read import read
        from fastapi.responses import JSONResponse
        tools=info(svc)
        if tools.follows_role():
            ref=body.search_model
            if not ref:
                raise Problem("SEARCH_MODEL_INVALID","请选择测试模型",400)
            model=svc.model(str(ref.id))
            if not tools.official(model) or model["revision"]!=ref.revision:
                raise Problem("SEARCH_MODEL_INVALID","请重新选择官方模型",409)
            tools=tools.for_model(model)
        def check():
            if tools.settings()["revision"]!=body.expected_revision or not tools.fetch_enabled():
                raise Problem("APPROVAL_REQUIRED","请检查已保存的网页阅读设置",409)
        attempts=[]
        try:
            page=await read(tools,body.url,check,attempts,True)
            data={"text":page["text"],"source":page["channel"],"truncated":page["truncated"]}
        except Problem as exc:
            data={"code":exc.code}
        return JSONResponse(dict(data,attempts=attempts),headers={"Cache-Control":"no-store"})

    @app.post(prefix+"/info/fetch")
    async def fetch_page(body:InfoFetch,svc:Auth):
        info(svc).require_provider(body.expected_provider)
        return await info(svc).fetch(body.url)

    @app.post(prefix+"/info/search")
    async def search(body:InfoQuery,svc:Auth):
        info(svc).require_provider(body.expected_provider)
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

    @app.get(prefix+"/models/{mid}/vision-capability")
    async def vision_capability(mid:str,svc:Auth):
        return Vision(svc).capability(str(mid))

    @app.patch(prefix+"/models/{mid}/vision-capability")
    async def vision_capability_save(mid:str,body:VisionCapabilityPatch,svc:Auth):
        return Vision(svc).save(str(mid),body.enabled,body.expected_revision,body.model_revision,body.confirm)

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
        return svc.update_model(str(mid),body.expected_revision,body.config.model_dump(),clear_stored_key=body.clear_stored_key,new_key=body.new_key)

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

    @app.get(prefix+"/conversations/{cid}/social/{rid}/state")
    async def character_state(cid:UUID,rid:UUID,svc:Auth):
        return svc.evolution.state(str(cid),str(rid))

    @app.patch(prefix+"/conversations/{cid}/social/{rid}/state")
    async def save_character_state(cid:UUID,rid:UUID,body:CharacterStatePatch,svc:Auth):
        return svc.evolution.save_state(str(cid),str(rid),body)

    @app.get(prefix+"/conversations/{cid}/social/{rid}/relation-events")
    async def relation_events(cid:UUID,rid:UUID,svc:Auth):
        return svc.evolution.events(str(cid),str(rid))

    @app.post(prefix+"/conversations/{cid}/social/{rid}/relation-events")
    async def propose_relation_event(cid:UUID,rid:UUID,body:RelationEventProposal,svc:Auth):
        return svc.evolution.propose(str(cid),str(rid),body)

    @app.post(prefix+"/conversations/{cid}/social/{rid}/relation-events/{pid}/review")
    async def review_relation_event(cid:UUID,rid:UUID,pid:UUID,body:RelationEventReview,svc:Auth):
        return svc.evolution.review(str(cid),str(rid),str(pid),body)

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

    @app.get(prefix+"/conversations/{cid}/memory-lineage")
    async def memory_lineage(cid:UUID,svc:Auth):
        return svc.personal_memory.lineage(str(cid))

    @app.post(prefix+"/conversations/{cid}/memories/merge-preview")
    async def memory_merge_preview(cid:UUID,body:MemoryMergePreview,svc:Auth):
        return svc.personal_memory.merge_preview(str(cid),body)

    @app.post(prefix+"/conversations/{cid}/memories/merge")
    async def memory_merge(cid:UUID,body:MemoryMergeConfirm,svc:Auth):
        return svc.personal_memory.merge(str(cid),body)

    @app.post(prefix+"/conversations/{cid}/memories/share-preview")
    async def memory_share_preview(cid:UUID,body:MemorySharePreview,svc:Auth):
        return svc.personal_memory.share_preview(str(cid),body)

    @app.post(prefix+"/conversations/{cid}/memories/share")
    async def memory_share(cid:UUID,body:MemoryShareConfirm,svc:Auth):
        return svc.personal_memory.share(str(cid),body)

    @app.delete(prefix+"/conversations/{cid}/memory-shares/{mid}")
    async def revoke_memory_share(cid:UUID,mid:UUID,body:LifeEventDelete,svc:Auth):
        return svc.personal_memory.revoke_share(str(cid),str(mid),body)

    @app.patch(prefix+"/conversations/{cid}/memories/{mid}/metadata")
    async def memory_metadata(cid:UUID,mid:UUID,body:MemoryMetadataPatch,svc:Auth):
        return svc.personal_memory.metadata(str(cid),str(mid),body)

    @app.get(prefix+"/conversations/{cid}/life-events")
    async def life_events(cid:UUID,svc:Auth):
        return svc.personal_memory.events(str(cid))

    @app.post(prefix+"/conversations/{cid}/life-events",status_code=201)
    async def create_life_event(cid:UUID,body:LifeEventCreate,svc:Auth):
        return svc.personal_memory.create(str(cid),body)

    @app.patch(prefix+"/conversations/{cid}/life-events/{eid}")
    async def update_life_event(cid:UUID,eid:UUID,body:LifeEventUpdate,svc:Auth):
        return svc.personal_memory.update(str(cid),str(eid),body)

    @app.delete(prefix+"/conversations/{cid}/life-events/{eid}")
    async def delete_life_event(cid:UUID,eid:UUID,body:LifeEventDelete,svc:Auth):
        return svc.personal_memory.delete(str(cid),str(eid),body)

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
        return svc.history_page(str(cid),before_seq,limit)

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
        if body.attachment_ids:
            if body.tool_mode!="off" or body.auto_context or body.context_approval or body.include_group_memory or body.group_approval or body.mention_ids or body.max_turns not in (None,1):
                raise Problem("CAPABILITY_UNSUPPORTED","图片消息不支持工具、额外记忆或群聊",400)
            return Vision(svc).preview(str(cid),str(body.client_message_id),body.content,[str(a) for a in body.attachment_ids])
        return svc.preview_send(str(cid),str(body.client_message_id),body.content,body.max_turns,str(body.mention_ids[0]) if body.mention_ids else None,body.include_group_memory)

    @app.post(prefix+"/conversations/{cid}/messages",status_code=202)
    async def send(cid:UUID,body:MessageDraft,svc:Auth):
        return svc.submit(str(cid),str(body.client_message_id),body.content,body.approved_model_id,body.approved_model_revision,body.max_turns,str(body.mention_ids[0]) if body.mention_ids else None,body.group_approval,body.context_approval,body.include_group_memory,body.auto_context,body.tool_mode,body.tool_confirm,body.tool_revision,[str(a) for a in body.attachment_ids],body.vision_approval,body.lookup_revision,body.page_url,body.edge_read)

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

    @app.patch(prefix+"/token-budget")
    async def token_budget(body:TokenBudgetPatch,svc:Auth):
        svc.billing.save_limits(body)
        return await usage(svc)

    @app.get(prefix+"/usage")
    async def usage(svc:Auth):
        stamp=now()
        totals=svc.billing.token_usage(stamp)
        actual=svc.db.one("SELECT COALESCE(SUM(input_tokens),0) AS input_tokens, COALESCE(SUM(output_tokens),0) AS output_tokens, COUNT(*) AS reported_count FROM usage WHERE status='reported' AND created_at LIKE ?",(stamp[:10]+"%",))
        return {**totals,**actual,
                "daily_limit":svc.billing.limits["daily_limit"],"monthly_limit":svc.billing.limits["monthly_limit"],
                "token_budget_enabled":svc.billing.limits["enabled"],"token_budget_revision":svc.billing.limits["revision"],
                "unit":"mixed_estimate_and_reported" if svc.db.one("SELECT 1 FROM model_profiles WHERE provider='openai_compatible' LIMIT 1") else "mock_utf8_estimate",
                "cost":None,"estimated_costs":svc.billing.summarize(svc.billing.rows("today"))}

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
