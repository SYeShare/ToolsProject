"""One user URL, bounded attempts. Never transmit surrounding dialogue."""
import asyncio
import re
from copy import copy
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import urlsplit

import httpx

from .info_tools import public_page_host,resolve_addresses,tls_failure
from .page_dns import verify
from .service import Problem


class Article(HTMLParser):
    skip={"script","style","nav","footer","noscript","svg","template","form","aside","head"}

    def __init__(self):
        super().__init__()
        self.hidden=[]
        self.parts=[]

    def handle_starttag(self,tag,attrs):
        if tag in self.skip:
            self.hidden.append(tag)
        elif not self.hidden and tag in ("p","br","div","li","h1","h2","h3","article"):
            self.parts.append("\n")

    def handle_endtag(self,tag):
        if self.hidden and self.hidden[-1]==tag:
            self.hidden.pop()

    def handle_data(self,data):
        if not self.hidden:
            self.parts.append(data)


async def local(tools,url,check,step):
    host=public_page_host(url)
    if tools.lock.locked():
        raise Problem("RUN_BUSY","联网查询忙",409)
    async with tools.lock, asyncio.timeout(18):
        settings=tools.settings()
        proxy=tools.proxy_for(host,settings)
        # Isolated transports must never resolve user domains on the real network.
        ip=await verify(host,await resolve_addresses(host),tools,pin=True) if tools.transport is None else None
        address=("[%s]"%ip if ip.version==6 else str(ip)) if ip else host
        check()
        call=tools.quota("search","local","fetch")
        started=monotonic()
        ok=False
        try:
            async with httpx.AsyncClient(transport=tools.transport,proxy=None if tools.transport else proxy,
                    trust_env=False,follow_redirects=False,timeout=10) as client:
                target="https://"+address+(urlsplit(url).path or "/")
                async with client.stream("GET",target,headers={"Host":host,"Accept-Encoding":"identity"},
                                         extensions={"sni_hostname":host}) as response:
                    step.update(http=response.status_code,size=0)
                    if response.status_code!=200:
                        raise Problem("PAGE_HTTP","站点未返回正文",502)
                    mime=response.headers.get("content-type","").split(";")[0].strip().lower()
                    if mime not in ("text/html","text/plain","application/xhtml+xml") or response.headers.get("content-encoding","identity")!="identity":
                        raise Problem("PAGE_FORMAT","不支持的内容格式",502)
                    data=bytearray()
                    async for chunk in response.aiter_bytes():
                        step["size"]+=len(chunk)
                        if step["size"]>524288:
                            raise Problem("PAGE_TOO_LARGE","响应过大",502)
                        data.extend(chunk)
                    encoding=response.charset_encoding or "utf-8"
                    text=data.decode(encoding if encoding.lower() in ("gbk","gb18030","big5","gb2312") else "utf-8","replace")
                    if mime!="text/plain":
                        parser=Article()
                        try:
                            parser.feed(text)
                            parser.close()
                        except AssertionError:
                            raise Problem("PAGE_FORMAT","无法解析网页",502) from None
                        text="\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
                    ok=True
                    limit=getattr(tools,"article_limit",16000)
                    return {"text":text[:limit],"truncated":len(text)>limit}
        finally:
            tools.finish_call(call,"completed" if ok else "failed",started,0)


def answer_id(url):
    p=urlsplit(url)
    if p.hostname in ("zhihu.com","www.zhihu.com","m.zhihu.com"):
        m=re.fullmatch(r"/(?:question/\d+/)?answer/(\d+)/?",p.path)
        if m:
            return m[1]


def same_page(url,candidate):
    try:
        target=urlsplit(url)
        found=urlsplit(candidate)
        if found.scheme!="https" or found.username is not None or found.port not in (None,443):
            return False
        if answer_id(url):
            return answer_id(url)==answer_id(candidate)
        return (target.hostname==found.hostname and (target.path or "/")== (found.path or "/")
                and not found.query)
    except ValueError:
        return False


def search_terms(url,share):
    # Only accept the exact two-line Zhihu share layout. No trailing chat or arbitrary prefix.
    if answer_id(url) and share.count("\n")==1:
        title,line=share.split("\n")
        m=re.fullmatch(r"([\w ，。！？、：·《》？?！!]{4,70}) - ([\w·]{1,18})的回答 - 知乎",title.strip())
        if m and line.startswith(url) and not re.search(r"密码|密钥|账号|身份证|隐私|手机号码|\d{7,}",title):
            return f"site:zhihu.com {m[1]} {m[2]} {answer_id(url)}"[:128]
    return url


async def read(tools,url,check,attempts,fallback,share="",*,edge_run=None,extended=False):
    tools=copy(tools)
    tools.article_limit=40000 if extended else 16000
    channels=["DeepSeek"]+(["本地读取","搜索摘要"] if fallback else [])
    if edge_run and fallback:
        channels.insert(0,"Edge")
    for index,channel in enumerate(channels):
        step={"channel":channel}
        attempts.append(step)
        tools.page_trace=step
        start=monotonic()
        try:
            check()
            if channel=="DeepSeek":
                page=await tools.fetch(url,recheck=check)
            elif channel=="本地读取":
                page=await local(tools,url,check,step)
            elif channel=="Edge":
                from .edge_reader import request
                page=await request(tools,edge_run,url,check)
            else:
                if not edge_run and re.fullmatch(r"https://www\.zhihu\.com/question/[0-9]{1,24}/answer/[0-9]{1,24}/?",url):
                    step["edge_skipped"]=True
                query=search_terms(url,share)
                step["query_kind"]="title" if query!=url else "url"
                if len(query)>128:
                    raise Problem("PAGE_QUERY_LONG","网址超过搜索词上限",400)
                items=(await tools.search(query))["items"]
                matched=[i for i in items if same_page(url,i["url"]) and i["description"]]
                step.update(total=len(items),matched=len(matched))
                if items and not matched:
                    raise Problem("PAGE_UNRELATED","没有与目标页面一致的可用摘要",404)
                items=matched[:1]
                snippets=[f'{i["title"]} {i["url"]}\n{i["description"]}' for i in items if i["description"]]
                if not snippets:
                    raise Problem("INFO_NO_RESULTS","无摘要",404)
                text="\n\n".join(snippets)
                page={"text":text[:4000],"truncated":len(text)>4000,"summary":True}
            check()
            body=page["text"].strip()
            if not body:
                raise Problem("PAGE_EMPTY","正文为空",502)
            if re.search(r"登录后(查看|阅读|才能)|请先登录|请输入验证码|安全验证|访问受限|sign in to continue|verify you are human",body[:300],re.I):
                raise Problem("PAGE_RESTRICTED","网页要求验证",403)
            step["chars"]=len(body)
            return dict(page,channel=channel)
        except (Problem,httpx.HTTPError,TimeoutError,ValueError) as exc:
            if isinstance(exc,Problem):
                err=exc
            else:
                code="INFO_NETWORK_ERROR"
                if isinstance(exc,httpx.ProxyError):
                    code="INFO_PROXY_ERROR"
                elif isinstance(exc,(TimeoutError,httpx.TimeoutException)):
                    code="NETWORK_TIMEOUT"
                elif isinstance(exc,ValueError):
                    code="PAGE_FORMAT"
                elif tls_failure(exc):
                    code="INFO_TLS_ERROR"
                err=Problem(code,"读取失败",502)
            step["code"]=err.code
            if index+1==len(channels) or err.code not in {
                "EDGE_TIMEOUT","EDGE_OFF","EDGE_MISSING","EDGE_LOGIN",
                "PAGE_EMPTY","PAGE_RESTRICTED","INFO_PROVIDER_ERROR","PAGE_HTTP","PAGE_FORMAT",
                "NETWORK_TIMEOUT","INFO_NETWORK_ERROR","PAGE_TOO_LARGE"
            } or (channel=="DeepSeek" and step.get("http") in (400,401,402,403,429)):
                raise err from None
        finally:
            step["ms"]=round((monotonic()-start)*1000)
