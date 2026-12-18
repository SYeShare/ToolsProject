"""Role discovery. Optional public search, no chat or outbox writes."""
import asyncio
import re
from time import monotonic
from urllib.parse import urlsplit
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


RELATED={
    "科技":("机器人","芯片","数码","人工智能","科技","AI"),
    "电影":("电影","影评","预告片","科幻","影视"),
    "摄影":("摄影","拍照","相机","镜头","拍摄"),
    "游戏":("游戏","电竞","实况","手游"),
    "音乐":("音乐","演唱","翻唱","乐队","歌曲","钢琴"),
    "旅行":("旅行","旅游","攻略","徒步","游记"),
}


class Video(BaseModel):
    title: str
    snippet: str = ""
    topic: str
    provider: str


def video_id(url):
    try:
        parsed=urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme!="https" or parsed.netloc.lower() not in ("www.bilibili.com","bilibili.com","m.bilibili.com"):
        return None
    match=re.fullmatch(r"/video/(BV[a-zA-Z0-9]{10})/?",parsed.path)
    return match[1] if match else None


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0, default=0)
    interests: list[str] = Field(max_length=12, default_factory=list)
    exclude: list[str] = Field(max_length=12, default_factory=list)
    topic: Literal["","科技","电影","摄影","游戏","音乐","旅行"] = ""
    auto_judge: bool = False
    judge_binding: str = Field(default="",max_length=160)
    enabled: bool = False
    clock: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$", default="10:00")


class State(Profile):
    opinions: dict[str,str] = Field(default_factory=dict)
    videos: dict[str,Video] = Field(default_factory=dict)
    guard: str = ""
    notice: str = ""
    last_day: str = ""
    results: dict[str, Literal["pending","saved","ignored"]] = Field(default_factory=dict)
    times: dict[str,str] = Field(default_factory=dict)


class FileData(BaseModel):
    version: Literal[1,2]
    profiles: dict[str,State]
    spending: dict[str,dict[str,int]] = Field(default_factory=dict)


def matches(profile):
    pool={k:(v.title+" "+v.snippet,v.topic) for k,v in profile.videos.items()} if profile.topic else SAMPLES
    for key,(title,tags) in pool.items():
        if profile.topic and tags!=profile.topic:
            continue
        haystack=(title+" "+tags).casefold()
        hits=[x for x in profile.interests if x.casefold() in haystack]
        if hits and not any(x.casefold() in haystack for x in profile.exclude):
            yield key,hits


def judgment_scope(role,model):
    return str(role["revision"])+"|"+model["id"]+"|"+str(model["revision"])


class DigitalLife:
    def __init__(self,svc,clock):
        self.svc,self.clock=svc,clock
        self.path=svc.settings.data_dir/"digital-life-v2.json"
        self.judging=set()
        self.cache={}
        self.queue=asyncio.Lock()
        self.worker=None
        self.scheduled=[]
        self.minute=None
        self.data=FileData(version=2,profiles={})
        self.invalid=False
        try:
            source=self.path if self.path.exists() else self.path.with_name("digital-life-v1.json")
            self.data=FileData.model_validate_json(source.read_bytes())
            if source!=self.path:
                for profile in self.data.profiles.values():
                    profile.topic=""
                    profile.guard=""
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

    def commit(self,rid,p,spending=None):
        p.revision+=1
        new=FileData(version=2,spending=self.data.spending if spending is None else spending,profiles={**self.data.profiles,rid:p})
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
        items=[dict(id=k,title=p.videos[k].title if p.topic else SAMPLES[k][0],
                    provider=p.videos[k].provider if p.topic else None,
                    url="https://www.bilibili.com/video/"+k+"/" if p.topic else None,
                    opinion=p.opinions.get(k),hits=hits,status=p.results[k],at=p.times.get(k))
               for k,hits in matches(p) if p.results.get(k) in ("pending","saved")]
        when=self.clock().astimezone()
        due=when.replace(hour=int(p.clock[:2]),minute=int(p.clock[3:]),second=0,microsecond=0)
        if due<=when or p.last_day>=when.date().isoformat():
            due+=timedelta(days=1)
        role=self.svc.character(rid)
        model=self.svc.model(role["model_profile_id"])
        return dict(judge_model=model["label"],judge_mock=model["provider"]=="mock",
                    judge_scope=judgment_scope(role,model),notice=p.notice,profile=p.model_dump(include=set(Profile.model_fields)),items=items,
                    next_due=due.isoformat() if p.enabled and self.svc.character(rid)["enabled"] else None)

    async def save(self,rid,profile,run):
        old=self.state(rid,profile.revision)
        p=old.model_copy(update=profile.model_dump())
        p.notice=""
        p.guard=""
        for words in (p.interests,p.exclude):
            words[:]=list(dict.fromkeys(w.strip() for w in words if w.strip()))
            if any(len(w)>30 for w in words):
                raise Problem("INVALID_ARGUMENT","每个关键词最多 30 字")
        if (p.enabled or run) and not p.interests:
            raise Problem("INVALID_ARGUMENT","请先选择兴趣")
        if (p.enabled or run) and not self.svc.character(rid)["enabled"]:
            raise Problem("INVALID_ARGUMENT","请先启用角色")
        if p.topic and (run or p.enabled):
            if p.topic not in p.interests:
                raise Problem("INVALID_ARGUMENT","请将所选公开主题加入兴趣词")
            tools,p.guard=self.scope(rid)
            tools.require_provider(tools.provider())
        if p.auto_judge:
            role=self.svc.character(rid)
            model=self.svc.model(role["model_profile_id"])
            if not (p.enabled and p.topic and model["provider"]!="mock"):
                raise Problem("INVALID_ARGUMENT","自动判断需要每日公开搜索和已启用的外部模型")
            if p.judge_binding!=judgment_scope(role,model):
                raise Problem("REVISION_CONFLICT","绑定已变更，请重新读取后开启",409)
        else:
            p.judge_binding=""
        valid=dict(matches(p))
        for k in list(p.results):
            same_source=(p.topic and k in p.videos and p.videos[k].topic==p.topic) or (not p.topic and k in SAMPLES)
            if same_source and k not in valid and p.results[k]=="pending":
                del p.results[k]
                p.times.pop(k,None)
                p.videos.pop(k,None)
                p.opinions.pop(k,None)
        count=None
        if run:
            count=await self.online(rid,p,p.revision) if p.topic else self.pick(p,self.clock())
        self.commit(rid,p)
        return {**self.view(rid),"added":count}

    def scope(self,rid):
        role=self.svc.character(rid)
        model=self.svc.model(role["model_profile_id"])
        if not role["enabled"] or role["archived_at"] or not model["enabled"]:
            raise Problem("REVISION_CONFLICT","角色或模型未启用",409)
        tools=self.svc.get_info_tools().for_model(model)
        return tools,"|".join(map(str,(role["revision"],model["id"],model["revision"],
                                       tools.provider(),tools.config_row()["revision"])))

    def check_online(self,rid,p,revision):
        self.state(rid,revision)
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("PAUSED","服务暂停或不可用",409)
        tools,guard=self.scope(rid)
        if not p.guard or guard!=p.guard:
            raise Problem("REVISION_CONFLICT","角色、模型或联网配置已变更，请重新保存数字生活",409)
        return tools

    async def online(self,rid,p,revision):
        async with self.queue:
            tools=self.check_online(rid,p,revision)
            cache_key=(tools.provider(),tools.config_row()["revision"],p.topic)
            expiry,data=self.cache.get(cache_key,(0,None))
            cached=expiry>monotonic()
            if not cached:
                data=await tools.search("site:www.bilibili.com/video/ "+p.topic+" 近期热门视频")
                self.check_online(rid,p,revision)
                self.cache={k:v for k,v in self.cache.items() if v[0]>monotonic()}
                self.cache[cache_key]=(monotonic()+600,data)
            added=valid=0
            # Prefer personal interests without sending any free text to search.
            def priority(item):
                text=(item["title"]+" "+item["description"]).casefold()
                return sum(word.casefold() in text for word in p.interests if word!=p.topic)
            for item in sorted(data["items"],key=priority,reverse=True):
                key=video_id(item["url"])
                if not key:
                    continue
                valid+=1
                if key in p.results:
                    continue
                text=(item["title"]+" "+item["description"]).casefold()
                if not any(word.casefold() in text for word in RELATED[p.topic]):
                    continue
                if any(x.casefold() in text or x.casefold() in p.topic.casefold() for x in p.exclude):
                    continue
                if len(p.videos)>=300:
                    expired=next((k for k in p.videos if p.results.get(k)=="ignored"),None)
                    if not expired:
                        raise Problem("LIFE_FULL","候选与留存已满，请先忽略部分候选",409)
                    p.opinions.pop(expired,None)
                    del p.videos[expired],p.results[expired],p.times[expired]
                p.videos[key]=Video(title=item["title"],snippet=item["description"],topic=p.topic,provider=tools.search_name())
                p.results[key]="pending"
                p.times[key]=data["retrieved_at"]
                added+=1
                if added==3:
                    break
            p.notice=("复用缓存" if cached else tools.search_name())+(" · 未找到可用的 B 站视频链接" if not valid else " · 新增 "+str(added)+" 条")
            return added

    async def drain(self):
        while self.scheduled:
            rid,revision=self.scheduled.pop(0)
            try:
                p=self.state(rid,revision)
                if not p.enabled or not p.topic:
                    continue
                try:
                    previous=set(p.videos)
                    await self.online(rid,p,revision)
                    fresh=set(p.videos)-previous
                except Problem as exc:
                    p=self.state(rid,revision)
                    p.notice="定时搜索未完成 · "+exc.code
                    if exc.code=="REVISION_CONFLICT":
                        p.enabled=False
                        p.auto_judge=False
                        p.notice+=" · 请重新保存"
                    self.commit(rid,p)
                    continue
                self.commit(rid,p)
                if fresh and p.auto_judge:
                    from .life_judgment import judge
                    try:
                        await judge(self,rid,p.revision,p.judge_binding,fresh)
                    except Problem as exc:
                        current=self.state(rid)
                        if current.revision==p.revision:
                            current.notice="已完成搜索，自动判断跳过 · "+exc.code
                            self.commit(rid,current)
            except Problem:
                continue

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
        if key not in dict(matches(p)):
            raise Problem("REVISION_CONFLICT","来源或兴趣已变更",409)
        p.results[key]=status
        self.commit(rid,p)
        return self.view(rid)

    def experience(self,rid,key,revision,*,allow_pick=False):
        p=self.state(rid,revision)
        video=p.videos.get(key)
        opinion=p.opinions.get(key)
        if (not video or not opinion or p.results.get(key) not in (("pending","saved") if allow_pick else ("saved",)) or
                not re.fullmatch(r"BV[A-Za-z0-9]{10}",key) or opinion.startswith("模拟选择，")):
            raise Problem("INVALID_ARGUMENT","仅支持已留存并有真实角色看法的 B 站候选")
        date=p.times[key][:10]
        return (f"【角色新发现｜{date} UTC 检索｜B站·{video.topic}·{key}】"
                f"当时看到的搜索摘要标题《{video.title}》。角色当时的想法：{opinion}"
                "（仅依据摘要，未观看视频，不代表用户偏好或当前榜单。）")

    def destinations(self,rid,key,revision):
        text=self.experience(rid,key,revision)
        chats=self.svc.db.all("""
            SELECT c.id,c.title FROM conversations c JOIN members m ON c.id=m.conversation_id
            WHERE c.owner_id=? AND c.archived_at IS NULL AND c.kind='private'
            AND m.left_at IS NULL AND m.character_id=? ORDER BY c.rowid DESC
        """,(OWNER,rid))
        return {"content":text,"chats":chats}

    def remember(self,rid,key,revision,cid):
        with self.svc.db.tx():
            data=self.destinations(rid,key,revision)
            if not any(chat["id"]==cid for chat in data["chats"]):
                raise Problem("INVALID_ARGUMENT","只能记入本角色的有效私聊",409)
            return self.svc.memory_insert(cid,data["content"])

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
                if updated.topic:
                    updated.notice="本次定时搜索已登记，若中断不补发"
                else:
                    self.pick(updated,when)
                updated.last_day=day
                self.commit(rid,updated)
                if updated.topic:
                    self.scheduled.append((rid,updated.revision))
                    if not self.worker or self.worker.done():
                        self.worker=asyncio.create_task(self.drain())
            except Problem:
                # Missing/archived roles or unwritable pilot state must not stop chat jobs.
                continue
