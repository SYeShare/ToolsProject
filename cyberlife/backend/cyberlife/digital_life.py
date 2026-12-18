"""Offline discovery pilot. No remote I/O, model, chat or outbox writes."""
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from .service import Problem
from .storage import OWNER

# Stable sample IDs keep review decisions across restarts and interest changes.
SAMPLES = {
    "robot": ("小型机器人怎样学会走楼梯", "科技 机器人 人工智能 AI"),
    "night": ("夜晚的街头，用慢快门拍一条光轨", "摄影 夜景 相机"),
    "movie": ("科幻电影里的失重镜头是怎么拍的", "电影 科幻 幕后"),
    "camera": ("手机长焦镜头的夜景对比", "摄影 数码 科技 手机 评测"),
    "game": ("独立游戏的配乐如何营造紧张感", "游戏 音乐"),
    "trail": ("周末去苏州，沿着运河骑行", "旅行 运动 骑行"),
}


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0, default=0)
    interests: list[str] = Field(max_length=12, default_factory=list)
    exclude: list[str] = Field(max_length=12, default_factory=list)
    enabled: bool = False
    clock: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$", default="10:00")


class State(Profile):
    last_day: str = ""
    results: dict[str, Literal["pending","saved","ignored"]] = Field(default_factory=dict)
    times: dict[str,str] = Field(default_factory=dict)


class FileData(BaseModel):
    version: Literal[1]
    profiles: dict[str,State]


def matches(profile):
    for key,(title,tags) in SAMPLES.items():
        haystack=(title+" "+tags).casefold()
        hits=[x for x in profile.interests if x.casefold() in haystack]
        if hits and not any(x.casefold() in haystack for x in profile.exclude):
            yield key,hits


class DigitalLife:
    def __init__(self,svc,clock):
        self.svc,self.clock=svc,clock
        self.path=svc.settings.data_dir/"digital-life-v1.json"
        self.minute=None
        self.data=FileData(version=1,profiles={})
        self.invalid=False
        try:
            self.data=FileData.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            pass
        except (ValidationError,OSError):
            self.invalid=True

    def state(self,rid,revision=None):
        if self.invalid:
            raise Problem("LIFE_STORAGE","数字生活配置读取失败，原文件已保留",503)
        role=self.svc.character(rid)
        if role["archived_at"]:
            raise Problem("INVALID_ARGUMENT","角色已归档")
        p=self.data.profiles.get(rid,State())
        if revision is not None and revision!=p.revision:
            raise Problem("REVISION_CONFLICT","候选或设置已更新，请刷新后重试",409)
        return p.model_copy(deep=True)

    def commit(self,rid,p):
        p.revision+=1
        new=FileData(version=1,profiles={**self.data.profiles,rid:p})
        temp=None
        try:
            with NamedTemporaryFile(dir=self.path.parent,delete=False) as out:
                temp=Path(out.name)
                out.write(new.model_dump_json().encode())
            temp.replace(self.path)
        except OSError:
            if temp:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise Problem("LIFE_STORAGE","数字生活保存失败，原配置未更改",503) from None
        self.data=new

    def view(self,rid):
        p=self.state(rid)
        items=[dict(id=k,title=SAMPLES[k][0],hits=hits,status=p.results[k],at=p.times.get(k))
               for k,hits in matches(p) if p.results.get(k) in ("pending","saved")]
        when=self.clock().astimezone()
        due=when.replace(hour=int(p.clock[:2]),minute=int(p.clock[3:]),second=0,microsecond=0)
        if due<=when or p.last_day>=when.date().isoformat():
            due+=timedelta(days=1)
        return dict(profile=p.model_dump(include=set(Profile.model_fields)),items=items,
                    next_due=due.isoformat() if p.enabled and self.svc.character(rid)["enabled"] else None)

    def save(self,rid,profile,run):
        old=self.state(rid,profile.revision)
        p=State(**profile.model_dump(),last_day=old.last_day,results=old.results,times=old.times)
        for words in (p.interests,p.exclude):
            words[:]=list(dict.fromkeys(w.strip() for w in words if w.strip()))
            if any(len(w)>30 for w in words):
                raise Problem("INVALID_ARGUMENT","每个关键词最多 30 字")
        if (p.enabled or run) and not p.interests:
            raise Problem("INVALID_ARGUMENT","请先选择兴趣")
        if (p.enabled or run) and not self.svc.character(rid)["enabled"]:
            raise Problem("INVALID_ARGUMENT","请先启用角色")
        valid=dict(matches(p))
        for k in list(p.results):
            if k not in valid and p.results[k]=="pending":
                del p.results[k]
                p.times.pop(k,None)
        count=self.pick(p,self.clock()) if run else None
        self.commit(rid,p)
        return {**self.view(rid),"added":count}

    def pick(self,p,when):
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("RUN_BUSY","全局暂停或服务不可用，暂不筛选",409)
        keys=[k for k,_ in matches(p) if k not in p.results][:3]
        for k in keys:
            p.results[k]="pending"
            p.times[k]=when.isoformat()
        return len(keys)

    def review(self,rid,key,status,revision):
        p=self.state(rid,revision)
        if p.results.get(key)!="pending":
            raise Problem("REVISION_CONFLICT","该候选已处理",409)
        p.results[key]=status
        self.commit(rid,p)
        return self.view(rid)

    def inbox(self):
        rows=self.svc.db.all("SELECT id,name FROM characters WHERE owner_id=? AND archived_at IS NULL AND enabled=1",(OWNER,))
        return [dict(rid=r["id"],name=r["name"],revision=view["profile"]["revision"],item=item)
                for r in rows if r["id"] in self.data.profiles for view in [self.view(r["id"])]
                for item in view["items"] if item["status"]=="pending"]

    def tick(self,when):
        local=when.astimezone()
        minute=local.isoformat(timespec="minutes")
        if self.invalid or minute==self.minute or self.svc.paused:
            return
        self.minute=minute
        day=local.date().isoformat()
        for rid,p in list(self.data.profiles.items()):
            if not p.enabled or p.clock!=local.strftime("%H:%M") or day<=p.last_day:
                continue
            try:
                if not self.svc.character(rid)["enabled"]:
                    continue
                updated=self.state(rid)
                self.pick(updated,when)
                updated.last_day=day
                self.commit(rid,updated)
            except Problem:
                # Missing/archived roles or unwritable pilot state must not stop chat jobs.
                continue
