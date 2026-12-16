"""Explicit, public-question-only model tool runs."""
import json
import re
from contextlib import aclosing
from .service import Problem
from .providers import ModelEvent

BLOCKED=r"[\r\n\x00-\x1f]|https?://|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\b(?:\d{7,}|sk-|Bearer\s)|(?:密码|密钥|账号|身份证|住址|我的|我家|我公司|我们公司|附近|定位|聊天记录|内部|私有|保密)"

def public_question(text):
    return 2<=len(text.strip())<=200 and not re.search(BLOCKED,text,re.I)

def native_capable(model):
    return model["provider"]=="openai_compatible" and model["model_name"]=="deepseek-flash" and model["base_url"].rstrip("/") in ("https://api.deepseek.com","https://api.deepseek.com/v1")

def select_mode(mode,model,tools):
    if mode=="auto":
        mode="native" if native_capable(model) and tools.native_limit()>0 else "universal"
    if mode not in ("native","native_read","universal") or model["provider"]!="openai_compatible":
        raise Problem("INVALID_ARGUMENT","当前模型不支持此联网执行方式")
    if mode in ("native","native_read") and not native_capable(model):
        raise Problem("INVALID_ARGUMENT","原生联网仅支持官方 DeepSeek Flash")
    if mode in ("native","native_read") and tools.native_limit()<=0:
        raise Problem("SEARCH_DISABLED","原生联网未启用（每日原生请求额度为0）",403)
    if mode=="native_read" and not tools.fetch_enabled():
        raise Problem("SEARCH_DISABLED","网页阅读未启用",403)
    if tools.provider()=="off" or tools.limits()["search"]==0:
        raise Problem("SEARCH_DISABLED","搜索已关闭",403)
    return mode

def preview_route(mode,text,model,tools):
    """Local decision only. Execution still validates model, revision and consent."""
    from .auto_info import intent
    from .info_tools import public_page_host
    if mode=="native_read":
        public_page_host(text)
    else:
        explicit=re.match(r"^\s*(?:联网搜索|网页搜索|搜索|查询|帮我查|查一下|search\b|find\b)",text,re.I)
        if not public_question(text):
            if explicit or re.search(r"https?://",text,re.I):
                raise Problem("INVALID_ARGUMENT","请只输入简短公开关键词；阅读网页请选原生阅读链接。")
            return {"route":"chat"}
        if not intent(text) and not re.search(r"\b(?:latest|news|price|release|weather|search|find|current)\b|实时汇率|今日金价|今天几度|最新消息",text,re.I):
            return {"route":"chat"}
    route=select_mode(mode,model,tools)
    if route in ("native","native_read") and tools.native_used()>=tools.native_limit():
        raise Problem("SEARCH_DISABLED","原生联网今日额度已用完，可切换通用工具或普通聊天。",403)
    return {"route":route,"revision":tools.settings()["revision"],"provider":tools.provider(),
            "provider_name":tools.search_name(),"model_id":model["id"],"model_revision":model["revision"]}

def parse_query(call,text,tools):
    try:
        args=json.loads(call["arguments"],object_pairs_hook=unique_object)
        if not isinstance(args,dict) or set(args)!={"query"} or not isinstance(args["query"],str):
            raise ValueError()
        query=args["query"]
        if query!=query.strip() or not public_question(query) or query not in text:
            raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise Problem("TOOL_ARGUMENT_REJECTED","工具查询必须是已确认公开问题中的原文片段",400) from None
    tools.validate_search_query(query)
    return query

def unique_object(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError()
        result[k]=v
    return result

def combined_usage(first,second):
    if first is None or second is None:return None
    total=(first[0]+second[0],first[1]+second[1])
    return total+(first[2]+second[2],) if len(first)==len(second)==3 else total

async def execute(svc,request,guard):
    """At most one client tool call, two model requests. No fallback/retry."""
    from .info_tools import public_link,public_page_host,public_addresses
    if request.tool_mode=="native_read":
        host=public_page_host(request.history[-1]["content"])
        if svc.gateway.transport is None:await public_addresses(host)
        guard()
    first=None
    call=None
    summary=None
    async with aclosing(svc.gateway.stream(request)) as events:
        async for event in events:
            guard()
            if event.kind=="usage":
                first=event.usage
            elif event.kind=="tool_call":
                if call is not None:raise Problem("PROVIDER_ERROR","重复工具调用",502)
                call=event.data
            elif event.kind=="tool_summary":
                summary=event.data
            elif event.kind!="finish":
                yield event
    if call is None:
        if first is not None:yield ModelEvent("usage",usage=first)
        yield ModelEvent("tool_summary",data=summary or {"mode":request.tool_mode,"counts":{"tool_search":0},"sources":[]})
        yield ModelEvent("finish")
        return
    if request.tool_mode!="universal":
        raise Problem("PROVIDER_ERROR","未授权的客户端工具",502)
    guard()
    tools=svc.get_info_tools()
    query=parse_query(call,request.history[-1]["content"],tools)
    yield ModelEvent("tool_progress",data={"phase":"searching"})
    result=await tools.search(query)
    yield ModelEvent("tool_progress",data={"phase":"completed"})
    guard()
    sources=[]
    for item in result["items"]:
        url=public_link(item.get("url"))
        if url:
            sources.append({"url":url,"title":item["title"]})
    # Bounded UTF-8 data, not instructions; do not include provider credentials.
    content=json.dumps({"untrusted_public_search":result},ensure_ascii=False)
    if len(content.encode("utf-8"))>4000:
        content=content.encode("utf-8")[:4000].decode("utf-8","ignore")+"\n[truncated]"
    followup=[{"role":"assistant","content":None,"tool_calls":[{"id":call["id"],"type":"function","function":{"name":"web_search","arguments":call["arguments"]}}]},{"role":"tool","tool_call_id":call["id"],"content":content}]
    second=None
    async with aclosing(svc.gateway.stream(request,followup)) as events:
        async for event in events:
            guard()
            if event.kind=="usage":second=event.usage
            elif event.kind=="delta":yield event
            elif event.kind!="finish":raise Problem("PROVIDER_ERROR","第二次模型请求不得继续调用工具",502)
    usage=combined_usage(first,second)
    if usage is not None:yield ModelEvent("usage",usage=usage)
    yield ModelEvent("tool_summary",data={"mode":"universal","counts":{"tool_search":1},"sources":sources,"provider":tools.search_name()})
    yield ModelEvent("finish")
