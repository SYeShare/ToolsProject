"""Local identity notes. No login credentials or channel grants."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID, uuid4
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .service import Problem


class Record(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    platform:str=Field(min_length=1,max_length=40)
    identifier:str=Field(min_length=1,max_length=160)
    ownership:Literal["mine","role"]
    label:str=Field(default="",max_length=60)
    homepage:str=Field(default="",max_length=500)
    note:str=Field(default="",max_length=300)
    status:Literal["unverified","confirmed","disabled"]="unverified"

    @field_validator("homepage")
    @classmethod
    def public_page(cls,value):
        if value:
            url=urlsplit(value)
            if url.scheme!="https" or not url.hostname or url.username is not None or "\\" in value or any(c.isspace() for c in value):
                raise ValueError("invalid homepage")
        return value

    def identity(self):
        site=self.platform.casefold()
        return ({"b站":"bilibili","哔哩哔哩":"bilibili","知乎":"zhihu","邮箱":"email"}.get(site,site),
                self.identifier.casefold())


class Change(BaseModel):
    model_config=ConfigDict(extra="forbid")
    revision:int=Field(strict=True,ge=0)
    id:UUID|None=None
    record:Record|None


class Entry(Record):
    id:UUID
    role_id:UUID


class Registry(BaseModel):
    model_config=ConfigDict(extra="forbid")
    version:Literal[1]
    revision:int=Field(ge=0)
    items:list[Entry]


def read(path):
    try:
        return Registry.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Registry(version=1,revision=0,items=[])
    except (OSError,ValueError):
        raise Problem("ACCOUNT_FILE","账号资料无法读取，已停止覆盖，请检查文件或备份",503) from None


def write(path:Path,data):
    temp=None
    try:
        with NamedTemporaryFile(dir=path.parent,delete=False,mode="w",encoding="utf8") as handle:
            temp=Path(handle.name)
            handle.write(data.model_dump_json())
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
    except OSError:
        raise Problem("ACCOUNT_FILE","账号资料保存失败，请检查存储空间和权限",503) from None
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def accounts(svc,rid,change=None):
    # Synchronous on the single local service loop. No await between revision check and replace.
    role=svc.character(str(rid))
    path=svc.settings.data_dir/"role-accounts.json"
    data=read(path)
    if change is not None:
        if svc.closing or svc.storage_fault:
            raise Problem("STORAGE_ERROR","服务暂不可写",503)
        if data.revision!=change.revision:
            raise Problem("REVISION_CONFLICT","账号资料已变化，请重新打开",409)
        old=next((x for x in data.items if x.id==change.id and x.role_id==rid),None)
        if change.id and not old:
            raise Problem("NOT_FOUND","找不到该角色的关联",404)
        if old:
            data.items.remove(old)
        record=change.record
        if record:
            if role["archived_at"]:
                raise Problem("INVALID_ARGUMENT","归档角色仅可解除关联",409)
            for entry in data.items:
                if entry.identity()==record.identity() and (entry.role_id==rid or "role" in (entry.ownership,record.ownership)):
                    raise Problem("ACCOUNT_CONFLICT","本角色已关联该账号，或与其他角色的专属归属冲突",409)
            data.items.append(Entry(id=change.id or uuid4(),role_id=rid,**record.model_dump()))
        elif not old:
            raise Problem("INVALID_ARGUMENT","请选择要解除的账号",400)
        data.revision+=1
        write(path,data)
    return {"revision":data.revision,"items":[item for item in data.items if item.role_id==rid]}
