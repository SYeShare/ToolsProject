"""Short-lived, authenticated handoff for one approved user URL."""
import asyncio
import re
import secrets
from time import monotonic
from .service import Problem


def eligible(url):
    return bool(re.fullmatch(r"https://www\.zhihu\.com/question/[0-9]{1,24}/answer/[0-9]{1,24}/?",url))


async def request(tools,rid,url,check):
    svc=tools.svc
    if not eligible(url):
        raise Problem("EDGE_MISSING","不支持此页面",400)
    check()
    jobs=vars(svc).setdefault("edge_jobs",{})
    future=asyncio.get_running_loop().create_future()
    job={"future":future,"check":check,"url":url,"ticket":None,"tools":tools,"start":monotonic()}
    jobs[rid]=job
    bridge=getattr(svc,"edge_bridge",None)
    if bridge and bridge.status()["online"]:
        job["paired"]=True
        bridge.wake.set()
    try:
        with svc.db.tx():
            svc.db.event(rid,"tool.progress",phase="edge",turn_index=1)
        try:
            response=await asyncio.wait_for(future,16)
        except TimeoutError:
            raise Problem("EDGE_TIMEOUT","扩展未及时返回",504) from None
        check()
        if job.get("paired") and not bridge.key:
            raise Problem("EDGE_OFF","配对已解除",403)
        if response.error:
            raise Problem(response.error,"浏览器未提供正文",502)
        text=response.text.strip()
        if not text:
            raise Problem("EDGE_MISSING","未定位目标回答",404)
        job["success"]=True
        return {"text":text,"truncated":response.truncated}
    finally:
        jobs.pop(rid,None)
        if job.get("call"):
            tools.finish_call(job["call"],"completed" if job.get("success") else "failed",job["start"],0)


def transfer(svc,rid,body):
    job=getattr(svc,"edge_jobs",{}).get(rid)
    if not job or job["future"].done() or monotonic()-job["start"]>=16:
        raise Problem("EDGE_EXPIRED","任务已失效",409)
    job["check"]()
    if body.action=="claim":
        if job["ticket"]:
            raise Problem("EDGE_BUSY","已领取",409)
        tools=job["tools"]
        job["call"]=tools.quota("search","local","fetch")
        job["ticket"]=secrets.token_hex(24)
        return {"ticket":job["ticket"],"url":job["url"],**({"extended":True} if tools.article_limit>16000 else {})}
    if not job["ticket"] or body.ticket!=job["ticket"] or body.url!=job["url"]:
        raise Problem("EDGE_MISMATCH","任务或回答不匹配",403)
    if len(body.text)>job["tools"].article_limit:
        raise Problem("EDGE_MISMATCH","超出允许阅读长度",403)
    job["future"].set_result(body)
    return {"ok":True}
