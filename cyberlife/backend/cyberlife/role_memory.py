"""Explicit, revision-bound references. No copied message or memory bodies."""
import hashlib
import hmac
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .storage import OWNER, encode
from .service import Problem
from .role_accounts import write


class ScopeChange(BaseModel):
    model_config=ConfigDict(extra="forbid")
    revisions:dict[UUID,int]=Field(min_length=1,max_length=500)
    enabled:bool=Field(strict=True)
    approval_token:str=""


class Grant(BaseModel):
    source:str
    role:str
    revision:int
    source_revision:int
    destination:str


class Index(BaseModel):
    version:int=1
    grants:dict[str,Grant]


def path(svc):
    return svc.settings.data_dir/"role-memory.json"


def load(svc,strict=False):
    try:
        result=Index.model_validate_json(path(svc).read_bytes())
        if result.version!=1:
            raise ValueError()
        return result
    except FileNotFoundError:
        pass
    except (OSError,ValueError,ValidationError):
        if strict:
            raise Problem("MEMORY_INDEX","角色记忆索引不可读，未覆盖原文件",503) from None
    return Index(grants={})


def destination(ch,model):
    return hashlib.sha256(encode([ch["id"],ch["revision"],model["id"],model["revision"],
                                 model["provider"],model["base_url"],model["model_name"]]).encode()).hexdigest()


def manage(svc,cid,change=None):
    conv=svc.conversation(cid)
    if conv["kind"]!="private":
        raise Problem("INVALID_ARGUMENT","仅支持私聊",400)
    snap=svc.snapshot(cid)
    ch,model=snap["character"],snap["model"]
    dest=destination(ch,model)
    index=load(svc,True)
    records={m["id"]:m for m in svc.memory_rows(cid)}
    def grant(m):
        return Grant(source=cid,role=ch["id"],source_revision=conv["revision"],
                     revision=m["revision"],destination=dest)
    if change:
        if svc.closing or svc.storage_fault:
            raise Problem("STORAGE_ERROR","暂不可写",503)
        if change.enabled:
            token=svc.policy_preview(cid)["approval_token"]
            if not hmac.compare_digest(change.approval_token.encode(),token.encode()):
                raise Problem("APPROVAL_REQUIRED","请重新确认模型目标",403)
        for key,revision in change.revisions.items():
            mid=str(key)
            m=records.get(mid)
            if not m or m["revision"]!=revision or m["character_id"]!=ch["id"]:
                raise Problem("REVISION_CONFLICT","记忆已变化，请刷新",409)
            if change.enabled:
                if m["share_source_id"] or not svc.personal_memory.valid(m,external=model["provider"]!="mock"):
                    raise Problem("INVALID_ARGUMENT","仅可提升有效、已批准且允许当前模型使用的原始记忆",400)
                index.grants[mid]=grant(m)
            else:
                index.grants.pop(mid,None)
        write(path(svc),index)
    return {"active":{mid:m["revision"] for mid,m in records.items() if index.grants.get(mid)==grant(m)}}


def rows(svc,cid,ch,model):
    if svc.conversation(cid)["kind"]!="private":
        return []
    dest=destination(ch,model)
    grants=load(svc).grants
    selected={mid:g for mid,g in grants.items() if g.role==ch["id"] and g.destination==dest}
    if not selected:
        return []
    result=[]
    for m in svc.db.all("""
        SELECT m.*,c.title source_title,c.revision source_revision,x.category,x.valid_from,x.valid_until
        FROM memories m JOIN conversations c ON c.id=m.conversation_id AND c.owner_id=m.owner_id
        JOIN members b ON b.conversation_id=c.id AND b.character_id=m.character_id AND b.left_at IS NULL
        LEFT JOIN memory_metadata x ON x.memory_id=m.id
        WHERE m.owner_id=? AND m.character_id=? AND c.kind='private' AND c.archived_at IS NULL
        AND m.status='approved' AND NOT EXISTS(SELECT 1 FROM memory_merges WHERE source_id=m.id)
        AND NOT EXISTS(SELECT 1 FROM memory_shares WHERE target_id=m.id)
    """,(OWNER,ch["id"])):
        g=selected.get(m["id"])
        if g and (g.source,g.source_revision,g.revision)==(m["conversation_id"],m["source_revision"],m["revision"]) and svc.personal_memory.valid(m,external=model["provider"]!="mock"):
            result.append(m)
    return result


def sources(rows):
    return [{"id":m["id"],"scope":"role" if "source_title" in m else "chat",
             "conversation":m["conversation_id"],"title":m.get("source_title","当前会话"),
             "seq":m.get("anchor_seq") if m.get("source_message_id") else None}
            for m in rows]


def combine(local,shared):
    by_id={m["id"]:m for m in local+shared}
    return list(by_id.values())
