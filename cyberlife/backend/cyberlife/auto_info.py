"""Conversation-scoped, explicit-intent lookup. No model-supplied tool calls."""
import re
import hashlib
import secrets
from datetime import datetime,timezone,timedelta
from time import monotonic
from .storage import now,uid,encode
from .service import Problem

def intent(text):
    value=text.strip()
    # Explicit search plus bounded natural-language public lookup; never use history.
    blocked=r"[\r\n\x00-\x1f]|https?://|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\b(?:\d{7,}|sk-|Bearer\s)|(?:密码|密钥|账号|身份证|住址|我的|我家|我公司|我们公司|附近|定位|聊天记录|内部|私有|保密)"
    if re.search(blocked,value,re.I):
        return None
    m=re.fullmatch(r"(?:联网搜索|网页搜索|搜索)[：:\s]+([^\r\n]{2,200})[？?]?",value)
    if m:
        q=m[1].strip()
        if len(q)>=2 and not re.search(r"https?://|\b(?:sk-|Bearer\s)|[\x00-\x1f]",q,re.I):
            return {"kind":"search","query":q}
    # Short city names only. No arbitrary narrative, contact info or location lookup.
    v=re.sub(r"[？?。！!]+$","",value)
    forecast=any(x in v for x in ("明天","后天","昨天","前天","下周","未来","预报"))
    city=r"([\u4e00-\u9fff]{2,10}?|[A-Za-z][A-Za-z .-]{1,40}?)"
    suffix=r"(?:的)?(?:实时|当前)?天气(?:怎么样|如何|情况|是多少)?"
    for pattern in (r"(?:请问|查询|查一下|帮我查)?(?:今天|现在|当前|实时)?"+city+r"(?:市)?(?:今天|现在|当前|实时)?"+suffix,):
        m=re.fullmatch(pattern,v)
        if m and not forecast:
            q=m[1]
            q=re.sub(r"(?:今天|现在|当前|实时)$","",q).removesuffix("市")
            if len(q)>=2 and not any(x in q for x in ("我","你","他","她","这里","那里","附近","家","公司","地址","天气","查询","帮忙")):
                return {"kind":"weather","query":q}
    # General public queries may be diverse; explicit temporal/lookup cues only.
    # Never infer a query from personal conversational context.
    if not 2<=len(v)<=200 or re.search(r"[\r\n\x00-\x1f]|https?://|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\b(?:\d{7,}|sk-|Bearer\s)|(?:密码|密钥|账号|身份证|住址|我的|我家|我公司|我们公司|附近|定位|聊天记录|内部|私有|保密)",v,re.I):
        return None
    if re.search(r"我|你|心情|开心|累了|好累|在干嘛|吃饭|过得|睡得",v) and not re.search(r"搜索|查一下|查询|帮我查|帮我找|新闻|价格|天气|官网|文档|推荐",v):
        return None
    cues=r"最新|近期|最近|实时|当前|现在|今天|今年|本周|本月|新闻|发布|更新|价格|报价|行情|官网|文档|资料|教程|版本|政策|开源|推荐|查一下|查询|帮我查|帮我找|查找|搜索|联网|\blatest\b|\bcurrent\b|\bnews\b|\bsearch\b|\bfind\b|\bdocs\b"
    public_cue=r"天气|新闻|发布|更新|价格|报价|行情|官网|文档|资料|教程|版本|政策|开源|推荐|比赛|赛事|汇率|股价|电影|产品|上市|历史|百科|赛事|气温|指数|票价|油价|金价|比分|票房|放假|节假日|\blatest\b|\bnews\b|\bdocs\b"
    lookup=r"^(?:请问|请|帮我|麻烦你)?(?:联网搜索|网页搜索|搜索|查一下|查询|查找|找一下|找|查查)|帮我查|帮我找|\bsearch\b|\bfind\b"
    if (forecast and "天气" in v) or re.search(lookup,v,re.I) or (re.search(cues,v,re.I) and re.search(public_cue,value,re.I)):
        q=re.sub(r"^(?:请问|请|帮我|麻烦你)?(?:联网搜索|网页搜索|搜索|查一下|查询|查找|找一下|找)\s*[：:]?\s*","",v).strip()
        if len(q)>=2:
            return {"kind":"search","query":q,"natural":True}
    return None

class AutoInfo:
    def __init__(self,svc,tools):
        self.svc=svc;self.db=svc.db;self.tools=tools
        self.pending=set()
        self.previews={}

    def guard(self,cid):
        return hashlib.sha256(encode(["general-search-v2",self.svc.group_guard(cid),self.tools.settings()["revision"],self.tools.provider(),self.tools.limits()]).encode()).hexdigest()

    def policy(self,cid):
        self.svc.conversation(cid)
        row=self.db.one("SELECT * FROM info_policies WHERE conversation_id=?",(cid,))
        if not row:
            return {"mode":"off","revision":0,"valid":False,"expires_at":None}
        valid=False
        if row["mode"]=="auto" and row["expires_at"] and row["expires_at"]>now():
            try:
                guard=self.guard(cid)
                valid=row["guard"] in (guard,"public:"+guard)
            except Problem:pass
        return {"public_search":valid and row["guard"].startswith("public:"),"mode":row["mode"],"revision":row["revision"],"valid":valid,"expires_at":row["expires_at"]}

    def save(self,cid,mode,revision,public_search=False):
        if cid in self.pending:
            raise Problem("RUN_BUSY","查询正在执行",409)
        with self.db.tx():
            if self.policy(cid)["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","联网授权已变化",409)
            guard=(("public:" if public_search else "")+self.guard(cid)) if mode=="auto" else None
            expires=(datetime.now(timezone.utc)+timedelta(days=7)).isoformat() if guard else None
            self.db.execute("INSERT INTO info_policies VALUES(?,?,?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET mode=excluded.mode,revision=excluded.revision,guard=excluded.guard,expires_at=excluded.expires_at",(cid,mode,revision+1,guard,expires))
        return self.policy(cid)

    def preview(self,cid,text):
        policy=self.policy(cid)
        plan=intent(text)
        if not plan or policy["mode"]=="off":
            return {"plan":None,"policy":policy}
        if policy["mode"]=="auto" and not policy["valid"]:
            raise Problem("APPROVAL_REQUIRED","联网自动授权已失效，请重新授权或切换策略",403)
        if plan["kind"]=="search":
            self.tools.require_provider(self.tools.provider())
            self.tools.validate_search_query(plan["query"])
            plan={**plan,"provider":self.tools.provider(),"provider_name":self.tools.search_name()}
        self.previews={k:v for k,v in self.previews.items() if v[0]>monotonic()}
        if len(self.previews)>=64:
            self.previews.pop(next(iter(self.previews)))
        token=secrets.token_hex(32)
        self.previews[token]=(monotonic()+120,cid,policy["revision"],self.guard(cid),text,plan)
        return {"plan":plan,"policy":policy,"approval_token":token}

    async def execute(self,cid,text,token,confirmed,expected_provider="brave"):
        record=self.previews.pop(token,None)
        policy=self.policy(cid)
        if not record or record[0]<monotonic() or record[1:5]!=(cid,policy["revision"],self.guard(cid),text) or policy["mode"]=="off" or (policy["mode"]=="auto" and not policy["valid"]) or ((policy["mode"]=="confirm" or (record[5].get("natural") and not policy.get("public_search"))) and not confirmed):
            raise Problem("APPROVAL_REQUIRED","需要确认准确查询范围",403)
        if cid in self.pending:
            raise Problem("RUN_BUSY","已有查询",409)
        if record[5]["kind"]=="search":
            self.tools.require_provider(expected_provider)
        self.pending.add(cid)
        def revalidate():
            current=self.policy(cid)
            if current["revision"]!=record[2] or self.guard(cid)!=record[3] or (current["mode"]=="auto" and not current["valid"]) or self.svc.paused or self.svc.closing or self.svc.storage_fault:
                raise Problem("APPROVAL_REQUIRED","联网配置变化或服务暂停",403)
        plan=record[5];kind=plan["kind"];query=plan["query"]
        rid=uid();started=monotonic()
        source="Open-Meteo" if kind=="weather" else self.tools.search_name()
        try:
            with self.db.tx():
                self.db.execute("INSERT INTO info_audit VALUES(?,?,?,?,?,?,?,?,?)",(rid,cid,kind,query,"started",source,None,None,now()))
                self.db.execute("DELETE FROM info_audit WHERE conversation_id=? AND id NOT IN (SELECT id FROM info_audit WHERE conversation_id=? ORDER BY created_at DESC,id DESC LIMIT 100)",(cid,cid))
            if kind=="weather":
                found=(await self.tools.geocode(query))["items"]
                # Never silently choose one of several plausible places.
                exact=[x for x in found if x["label"].split(" · ")[0].removesuffix("市").casefold()==query.casefold()]
                if len(exact)!=1:
                    raise Problem("INFO_LOCATION_AMBIGUOUS","城市不明确，请通过手动联网查询选择地点")
                # Revalidate authorization between the two outbound calls.
                revalidate()
                place=exact[0]
                result=await self.tools.weather(place["latitude"],place["longitude"])
                content=place["label"]+" · "+result["text"]+"\n获取时间 UTC："+result["retrieved_at"]+("（缓存）" if result.get("cached") else "")+"\nhttps://open-meteo.com/"
            else:
                result=await self.tools.search(query)
                content="网页摘要（未核实全文） · "+result["retrieved_at"]+"\n"+"\n".join(x["title"]+"\n"+x["description"]+"\n"+x["url"] for x in result["items"])
            revalidate()
            self.db.execute("UPDATE info_audit SET status='completed',elapsed_ms=? WHERE id=?",(round((monotonic()-started)*1000),rid))
            return {"text":content[:5000],"id":rid,"source":source}
        except BaseException as e:
            self.db.execute("UPDATE info_audit SET status='failed',elapsed_ms=?,error_code=? WHERE id=?",(round((monotonic()-started)*1000),e.code if isinstance(e,Problem) else "INTERRUPTED",rid))
            raise
        finally:self.pending.discard(cid)

    def audit(self,cid):
        self.svc.conversation(cid)
        return self.db.all("SELECT * FROM info_audit WHERE conversation_id=? ORDER BY created_at DESC,id DESC LIMIT 100",(cid,))
