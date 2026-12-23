"""Explicit user-initiated information lookup, independent from the model gateway."""
import asyncio
import tempfile
from copy import copy
from pathlib import Path
from .gateway import GatewayError, DEEPSEEK_TUN_RANGE
import json
import math
import os
import re
import html
import ipaddress
import socket
import ssl
from time import monotonic
from urllib.request import getproxies, proxy_bypass
from urllib.parse import urlsplit
import httpx
from .service import Problem
from .storage import now,uid

WEATHER_SOURCE="https://open-meteo.com/"
BRAVE_SOURCE="https://search.brave.com/"
SEARCH_PROVIDERS={"brave":("Brave Search","CYBERLIFE_SEARCH_BRAVE_KEY",BRAVE_SOURCE),"tavily":("Tavily","CYBERLIFE_SEARCH_TAVILY_KEY","https://tavily.com/"),"deepseek":("DeepSeek Search","CYBERLIFE_SEARCH_DEEPSEEK_KEY","https://api-docs.deepseek.com/guides/search/")}
CURRENT="temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,precipitation"

def clean(value,limit):
    if not isinstance(value,str):
        return ""
    return " ".join(html.unescape(re.sub(r"<[^>]*>","",value[:limit*2])).split())[:limit]

def number(value,lo,hi):
    if type(value) not in (int,float) or not math.isfinite(value) or not lo<=value<=hi:
        raise ValueError("invalid numeric data")
    return value

def public_link(value):
    if not isinstance(value,str) or len(value)>1000:
        return ""
    try:
        p=urlsplit(value)
        if p.scheme in ("http","https") and p.hostname and not p.username and not p.password:
            return value
    except ValueError:
        pass
    return ""

def public_page_host(url):
    # Only explicitly supplied public HTTPS page URLs, no IP literals,
    # nonstandard ports, userinfo, query strings or fragments.
    try:
        if len(url)>1000 or any(ord(c)<=32 or ord(c)==127 for c in url) or "\\" in url or "?" in url or "#" in url:
            raise ValueError()
        p=urlsplit(url)
        host=(p.hostname or "").lower()
        if p.scheme!="https" or p.username is not None or p.password is not None or p.port not in (None,443) or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host):
            raise ValueError()
        if host.endswith((".local",".internal",".localhost",".test",".invalid",".lan",".home",".onion")) or host in ("localhost","localdomain"):
            raise ValueError()
    except ValueError:
        raise Problem("INVALID_ARGUMENT","仅支持公开 HTTPS 网页地址，不允许内网、账号凭据、查询参数或片段",400) from None
    return host

def weather_code(code):
    if code==0:return "晴"
    if code in (1,2,3):return {1:"大部晴朗",2:"局部多云",3:"阴"}[code]
    if code in (45,48):return "雾"
    if code in (51,53,55,56,57):return "毛毛雨或冻毛毛雨"
    if code in (61,63,65,66,67,80,81,82):return "雨或阵雨"
    if code in (71,73,75,77,85,86):return "雪或阵雪"
    if code in (95,96,99):return "雷暴（可能伴冰雹）"
    return "未知天气代码"

HOSTS={"geocoding-api.open-meteo.com":"/v1/search","api.open-meteo.com":"/v1/forecast","api.search.brave.com":"/res/v1/web/search","api.tavily.com":"/search"}
DEEPSEEK_PATHS=frozenset(("/v1/tools/search","/v1/tools/fetch"))
TOTAL_TIMEOUT=45
CONNECT_TIMEOUT=15
READ_TIMEOUT=20
CACHE_TTL=300

def normalize_proxy(value):
    # Only explicit credential-free local/private HTTP CONNECT proxies.
    try:
        p=urlsplit(value.strip())
        host=p.hostname
        if p.scheme!="http" or not host or p.port is None or not 1<=p.port<=65535 or p.username is not None or p.password is not None or p.path not in ("","/") or p.query or p.fragment:
            raise ValueError()
        if host=="localhost":
            host="127.0.0.1"
        ip=ipaddress.ip_address(host)
        if not (ip.is_loopback or (ip.version==4 and any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")))):
            raise ValueError()
        return "http://"+("["+str(ip)+"]" if ip.version==6 else str(ip))+":"+str(p.port)
    except (ValueError,AttributeError):
        raise Problem("INVALID_ARGUMENT","代理须为无账号密码的本机或可信局域网 HTTP 地址，例如 http://127.0.0.1:7890") from None

async def resolve_addresses(host):
    try:
        records=await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host,443,type=socket.SOCK_STREAM),8)
    except (OSError,TimeoutError):
        raise Problem("INFO_DNS_ERROR",host+"：DNS 解析失败或超时",502) from None
    return list(dict.fromkeys(ipaddress.ip_address(r[4][0]) for r in records))


async def public_addresses(host, *, official_tool=False):
    ips=await resolve_addresses(host)
    # Never extend the gateway exception to links supplied by users.
    tun = official_tool and host == "api.deepseek.com"
    if not ips or any(not ip.is_global and not (tun and ip in DEEPSEEK_TUN_RANGE) for ip in ips):
        raise Problem("ENDPOINT_BLOCKED",host+"：DNS 返回非公网地址，直连已阻止；可信代理模式可由代理解析",502)
    return [str(ip) for ip in sorted(ips,key=lambda ip:ip.version)]

def tls_failure(exc):
    seen=set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc,ssl.SSLError):
            return True
        exc=exc.__cause__ or exc.__context__
    return False

class InfoTools:
    def __init__(self,svc,transport=None):
        self.svc=svc
        self.transport=transport
        self.lock=asyncio.Lock()
        self.cache={}

    def settings(self):
        return self.svc.db.one('SELECT mode,proxy,revision FROM info_network WHERE id=1')

    def save_settings(self,mode,proxy,revision):
        proxy=normalize_proxy(proxy) if mode=='manual' else ''
        if self.lock.locked():
            raise Problem('RUN_BUSY','查询中，请完成后修改网络设置',409)
        with self.svc.db.tx():
            if self.settings()['revision']!=revision:
                raise Problem('REVISION_CONFLICT','联网设置已变化，请重新打开',409)
            self.svc.db.execute('UPDATE info_network SET mode=?,proxy=?,revision=revision+1 WHERE id=1',(mode,proxy))
        self.cache.clear()
        return self.settings()

    def proxy_for(self,host,settings):
        if settings['mode']=='manual':
            return normalize_proxy(settings['proxy'])
        if settings['mode']=='system':
            raw=getproxies()
            proxy=raw.get('https') or raw.get('all')
            if not proxy or proxy_bypass(host):
                raise Problem('INFO_PROXY_REQUIRED',host+'：未发现适用的 HTTPS 环境/系统代理，或该域名被代理排除；请选择直连或手动代理',502)
            if '://' not in proxy:
                proxy='http://'+proxy
            return normalize_proxy(proxy)
        return None

    def config_row(self):
        return self.svc.db.one("SELECT * FROM info_network WHERE id=1")

    _role_binding=None

    def follows_role(self):
        return self.config_row()["search_provider"] is None and self.svc.settings.search_provider!="off"

    def for_model(self,model):
        # Never assign a model or its secret to the shared transport. Keep the
        # same lock, usage ledger and weather cache across simultaneous chats.
        if not self.follows_role() or not self.official(model):
            return self
        scoped=copy(self)
        scoped._role_binding={"id":model["id"],"revision":model["revision"]}
        return scoped

    @staticmethod
    def official(model):
        return (model["provider"]=="openai_compatible" and model["enabled"]
                and model["base_url"].rstrip("/") in ("https://api.deepseek.com","https://api.deepseek.com/v1"))

    def provider(self):
        if self._role_binding is not None:
            return "deepseek"
        return self.config_row()["search_provider"] or self.svc.settings.search_provider

    @property
    def binding_file(self):
        return self.svc.settings.data_dir/"deepseek-search-model.json"

    def binding(self):
        if self._role_binding is not None:
            return self._role_binding
        try:
            data=json.loads(self.binding_file.read_text("utf8"))
        except FileNotFoundError:
            return None
        except (OSError,ValueError):
            return {"id":"","revision":0}
        if isinstance(data,dict) and isinstance(data.get("id"),str) and type(data.get("revision")) is int:
            return {"id":data["id"],"revision":data["revision"]}
        return {"id":"","revision":0}

    def save_binding(self,binding):
        path=self.binding_file
        tmp=None
        try:
            if binding is None:
                path.unlink(missing_ok=True)
                return
            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
                tmp=Path(f.name)
                f.write(json.dumps(binding).encode())
            tmp.replace(path)
        except OSError:
            raise Problem("STORAGE_ERROR","无法保存搜索密钥来源",500) from None
        finally:
            if tmp:tmp.unlink(missing_ok=True)

    def model_key(self,binding):
        try:
            model=self.svc.model(binding["id"])
            if self.official(model) and model["revision"]==binding["revision"]:
                key=self.svc.resolve_secret(model)
                if key and len(key)<=8192 and all(33<=ord(c)<=126 for c in key):
                    return key
        except (GatewayError,Problem):
            pass
        raise Problem("SEARCH_MODEL_INVALID","请重新选择已启用且配置密钥的 DeepSeek 官方模型",409)

    def save_config(self,provider,search_limit,weather_limit,fetch,native_limit,revision,binding=None):
        if self.lock.locked():
            raise Problem("RUN_BUSY","查询执行中，请稍后修改",409)
        with self.svc.db.tx():
            if self.settings()["revision"]!=revision:
                raise Problem("REVISION_CONFLICT","联网设置已变化，请重新打开",409)
            if binding is not None:
                if provider!="deepseek":
                    raise Problem("INVALID_ARGUMENT","仅 DeepSeek Search 可使用官方模型密钥")
                self.model_key(binding)
            self.svc.db.execute("UPDATE info_network SET search_provider=?,daily_search_limit=?,daily_weather_limit=?,fetch_enabled=?,daily_native_limit=?,revision=revision+1 WHERE id=1",(None if provider=="auto" else provider,search_limit,weather_limit,int(fetch),native_limit))
            if binding or self.binding_file.exists():self.save_binding(binding)
        self.cache.clear()
        return self.status()

    def native_limit(self):
        return self.config_row()["daily_native_limit"]

    def native_used(self):
        return self.svc.db.one("SELECT COUNT(*) AS n FROM native_tool_runs WHERE created_at LIKE ?",(now()[:10]+"%",))["n"]

    def reserve_native(self,rid):
        if self.native_used()>=self.native_limit():
            raise Problem("BUDGET_EXCEEDED","原生联网请求额度不足或未启用",429)
        self.svc.db.execute("INSERT INTO native_tool_runs VALUES(?,?)",(rid,now()))

    def search_name(self):
        return SEARCH_PROVIDERS.get(self.provider(),("关闭","",""))[0]

    def limits(self):
        row=self.config_row()
        return {k:row["daily_"+k+"_limit"] if row["daily_"+k+"_limit"] is not None else getattr(self.svc.settings,"daily_"+k+"_limit") for k in ("search","weather")}

    def usage(self,kind):
        return self.svc.db.one("SELECT COUNT(*) AS n FROM info_calls WHERE kind=? AND created_at LIKE ?",(kind,now()[:10]+"%"))["n"]

    def fetch_enabled(self):
        return self.provider()=="deepseek" and self.fetch_preference()

    def fetch_preference(self):
        value=self.config_row()["fetch_enabled"]
        return bool(value) if value is not None else self.svc.settings.deepseek_fetch_enabled

    def validate_search_query(self,query):
        if self.provider()=="deepseek" and len(query)>128:
            raise Problem("INVALID_ARGUMENT","DeepSeek 搜索词最多128字符，请缩短后重试",400)

    def request_stats(self):
        rows=self.svc.db.all("SELECT d.provider,d.operation,d.status,COUNT(*) AS count,SUM(d.cost_mills) AS cost_mills FROM info_request_details d JOIN info_calls c ON c.id=d.call_id WHERE c.created_at LIKE ? GROUP BY d.provider,d.operation,d.status ORDER BY d.provider,d.operation,d.status",(now()[:10]+"%",))
        return rows

    def recent_requests(self):
        return self.svc.db.all("SELECT d.*,c.created_at FROM info_request_details d JOIN info_calls c ON c.id=d.call_id ORDER BY c.created_at DESC,c.id DESC LIMIT 100")

    def weather_proxy_issue(self):
        # Reuse routing checks without contacting either endpoint or exposing proxy URLs.
        settings=self.settings()
        if settings["mode"]=="system":
            for host in ("geocoding-api.open-meteo.com","api.open-meteo.com"):
                try:
                    self.proxy_for(host,settings)
                except Problem as exc:
                    return exc.code
        return None

    def status(self):
        binding=self.binding() if self.provider()=="deepseek" else None
        return {"follow_role":self.follows_role(),"search_model":binding,"weather_proxy_issue":None if self.provider()=="deepseek" else self.weather_proxy_issue(),"request_stats":self.request_stats(),"revision":self.settings()["revision"],"native_limit":self.native_limit(),"native_used":self.native_used(),"fetch_preference":self.fetch_preference(),"provider":self.provider(),"provider_name":self.search_name(),"fetch_enabled":self.fetch_enabled(),"search_max_chars":128 if self.provider()=="deepseek" else 200,"providers":[{"id":k,"name":v[0],"key_env":v[1]} for k,v in SEARCH_PROVIDERS.items()],"limits":self.limits(),"used":{k:self.usage(k) for k in self.limits()},"day_utc":now()[:10]}

    def require_provider(self,expected):
        if self.provider()=="off":
            raise Problem("SEARCH_DISABLED","网页搜索已关闭",403)
        if expected!=self.provider():
            raise Problem("APPROVAL_REQUIRED","搜索供应商已变化，请重新确认",403)

    def quota(self,kind,provider,operation):
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("PAUSED","服务暂停或不可用",409)
        self.svc.check_disk()
        with self.svc.db.tx():
            n=self.usage(kind)
            if n>=self.limits()[kind]:
                raise Problem("BUDGET_EXCEEDED","联网工具当日次数已达上限",429)
            call_id=uid()
            self.svc.db.execute("INSERT INTO info_calls VALUES(?,?,?)",(call_id,kind,now()))
            self.svc.db.execute("INSERT INTO info_request_details VALUES(?,?,?,?,?,?)",(call_id,provider,operation,"started",None,None))
        return call_id

    def finish_call(self,call_id,status,started,cost=None):
        self.svc.db.execute("UPDATE info_request_details SET status=?,elapsed_ms=?,cost_mills=? WHERE call_id=? AND status='started'",(status,round((monotonic()-started)*1000),cost,call_id))

    async def get(self,host,path,params,kind,headers=None,json_body=None):
        official_tool = (host=="api.deepseek.com" and path in DEEPSEEK_PATHS and kind=="search" and json_body is not None)
        if not official_tool and (host not in HOSTS or HOSTS[host]!=path):
            raise Problem("ENDPOINT_BLOCKED","未知联网服务")
        if self.lock.locked():
            raise Problem("RUN_BUSY","已有联网查询正在执行",409)
        async with self.lock:
            provider="open-meteo" if kind=="weather" else self.provider()
            operation="fetch" if path.endswith("/fetch") else "geocode" if host.startswith("geocoding") else kind
            call_id=self.quota(kind,provider,operation)
            attempt_started=monotonic()
            settings=self.settings()
            mode=settings["mode"]
            headers={"Accept":"application/json",**(headers or {})}
            label=host+path+"（"+{"direct":"直连","system":"系统代理","manual":"手动代理"}[mode]+"）"
            started=monotonic()
            try:
                async with asyncio.timeout(TOTAL_TIMEOUT):
                    proxy=self.proxy_for(host,settings)
                    # Mock transports never make real network requests.
                    ips=[None]
                    if self.transport is None and not proxy:
                        ips=await public_addresses(host,official_tool=True) if official_tool else await public_addresses(host)
                    attempts=2 if kind=="weather" else 1
                    for attempt in range(attempts):
                        if attempt:
                            self.finish_call(call_id,"failed",attempt_started)
                            call_id=self.quota(kind,provider,operation) # Count each outbound retry.
                            attempt_started=monotonic()
                        ip=ips[attempt%len(ips)]
                        url="https://"+host+path
                        request_headers=dict(headers)
                        extensions={}
                        if ip:
                            request_headers["Host"]=host
                            extensions["sni_hostname"]=host
                            url="https://"+("["+ip+"]" if ":" in ip else ip)+path
                        try:
                            async with httpx.AsyncClient(transport=self.transport,proxy=proxy if self.transport is None else None,trust_env=False,follow_redirects=False,timeout=httpx.Timeout(READ_TIMEOUT,connect=CONNECT_TIMEOUT)) as client:
                                async with client.stream("POST" if json_body is not None else "GET",url,params=params,json=json_body,headers=request_headers,extensions=extensions) as response:
                                    trace=getattr(self,"page_trace",None)
                                    if trace is not None:
                                        trace.update(http=response.status_code,size=0)
                                    if response.status_code!=200:
                                        self.finish_call(call_id,"failed",attempt_started,0 if provider=="deepseek" else None)
                                        if kind=="weather" and response.status_code in (502,503,504) and attempt+1<attempts:
                                            continue
                                        if kind=="search" and response.status_code in (401,403):
                                            raise Problem("INFO_ACCESS_DENIED",label+"：HTTP "+str(response.status_code),502)
                                        raise Problem("INFO_PROVIDER_ERROR",label+"：HTTP "+str(response.status_code),502)
                                    data=bytearray()
                                    async for chunk in response.aiter_bytes():
                                        if trace is not None:
                                            trace["size"]=len(data)+len(chunk)
                                        if len(data)+len(chunk)>524288:
                                            if trace is not None:
                                                raise Problem("PAGE_TOO_LARGE","响应超过512 KiB",502)
                                            raise Problem("INFO_PROVIDER_ERROR",label+"：联网响应超出限制",502)
                                        data.extend(chunk)
                                    obj=json.loads(data)
                                    if not isinstance(obj,dict) or obj.get("error"):
                                        raise ValueError("invalid result")
                                    cost=None
                                    if provider=="deepseek":
                                        data=obj.get("content") if operation=="fetch" else obj.get("results")
                                        valid=isinstance(data,str) if operation=="fetch" else isinstance(data,list)
                                        if valid:cost=5 if data else 0
                                    self.finish_call(call_id,"completed",attempt_started,cost)
                                    return obj
                        except httpx.ProxyError:
                            raise Problem("INFO_PROXY_ERROR",label+"：代理连接或 CONNECT 失败，请检查代理端口和协议",502) from None
                        except (httpx.TimeoutException,httpx.ConnectError,httpx.ReadError,httpx.RemoteProtocolError) as exc:
                            if tls_failure(exc):
                                raise Problem("INFO_TLS_ERROR",label+"：TLS 证书或握手验证失败",502) from None
                            phase="连接超时" if isinstance(exc,httpx.ConnectTimeout) else "响应读取超时" if isinstance(exc,httpx.ReadTimeout) else "连接或通信失败"
                            if attempt+1<attempts and monotonic()-started<TOTAL_TIMEOUT-1:
                                continue
                            raise Problem("NETWORK_TIMEOUT" if isinstance(exc,httpx.TimeoutException) else "INFO_NETWORK_ERROR",label+"："+phase+"（尝试 "+str(attempt+1)+" 次）",504 if isinstance(exc,httpx.TimeoutException) else 502) from None
                        except (httpx.HTTPError,ValueError,TypeError):
                            raise Problem("INFO_PROVIDER_ERROR",label+"：网络异常或返回格式不兼容",502) from None
            except TimeoutError:
                raise Problem("NETWORK_TIMEOUT",label+"：整体查询超过45秒",504) from None
            finally:
                self.finish_call(call_id,"unknown",attempt_started)

    async def geocode(self,query):
        obj=await self.get("geocoding-api.open-meteo.com","/v1/search",{"name":query,"count":5,"language":"zh","format":"json"},"weather")
        items=[]
        if isinstance(obj.get("results"),list):
            for r in obj["results"][:5]:
                if not isinstance(r,dict):
                    continue
                try:
                    lat=number(r.get("latitude"),-90,90);lon=number(r.get("longitude"),-180,180)
                except ValueError:
                    continue
                label=" · ".join(dict.fromkeys(clean(r.get(k),100) for k in ("name","admin1","country") if clean(r.get(k),100)))
                if label:items.append({"label":label,"latitude":lat,"longitude":lon})
        return {"items":items,"source":WEATHER_SOURCE}

    async def weather(self,lat,lon,force=False):
        if self.limits()["weather"]==0:
            raise Problem("BUDGET_EXCEEDED","天气查询已关闭",429)
        key=(lat,lon,self.settings()["revision"])
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("PAUSED","服务暂停或不可用",409)
        entry=self.cache.get(key)
        if not force and entry and monotonic()-entry[0]<CACHE_TTL:
            return {**entry[1],"cached":True}
        obj=await self.get("api.open-meteo.com","/v1/forecast",{"latitude":lat,"longitude":lon,"current":CURRENT,"timezone":"auto","forecast_days":1},"weather")
        c=obj.get("current")
        try:
            if not isinstance(c,dict) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?",str(c.get("time",""))):
                raise ValueError()
            temp=number(c.get("temperature_2m"),-100,100)
            apparent=number(c.get("apparent_temperature"),-150,150)
            humidity=number(c.get("relative_humidity_2m"),0,100)
            wind=number(c.get("wind_speed_10m"),0,500)
            rain=number(c.get("precipitation"),0,1000)
            code=number(c.get("weather_code"),0,99)
            if type(code) is not int:raise ValueError()
        except ValueError:
            raise Problem("INFO_PROVIDER_ERROR","天气数据缺失或格式无效",502) from None
        zone=clean(obj.get("timezone"),80)
        result={"text":f"天气模型当前值（非气象站实测）：{c['time']} {zone}；{weather_code(code)}，气温 {temp}°C，体感 {apparent}°C，湿度 {humidity}%，风速 {wind} km/h，降水 {rain} mm。\n来源：Open-Meteo（CC BY 4.0，整理展示） {WEATHER_SOURCE}","source":WEATHER_SOURCE,"retrieved_at":now(),"cached":False}
        if len(self.cache)>=64:
            self.cache.pop(next(iter(self.cache)))
        self.cache[key]=(monotonic(),result)
        return result

    @staticmethod
    def search_key(key_env):
        key=os.environ.get(key_env,"")
        if not key or len(key)>8192 or not all(33<=ord(c)<=126 for c in key):
            raise Problem("SEARCH_KEY_REQUIRED","请配置 "+key_env+" 环境变量并重启",400)
        return key

    async def check_page_dns(self,url):
        from .page_dns import verify
        host=public_page_host(url)
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("PAUSED","服务暂停或不可用",409)
        return await verify(host,await resolve_addresses(host),self)

    async def fetch(self,url,*,recheck=None):
        self.require_provider("deepseek")
        if not self.fetch_enabled():
            raise Problem("SEARCH_DISABLED","网页阅读未启用",403)
        host=public_page_host(url)
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("PAUSED","服务暂停或不可用",409)
        binding=self.binding()
        key=self.model_key(binding) if binding else self.search_key("CYBERLIFE_SEARCH_DEEPSEEK_KEY")
        # Verify public DNS before transmitting a URL; isolated Mock never resolves externally.
        if self.transport is None:
            await self.check_page_dns(url)
        if recheck:
            recheck()
        self.require_provider("deepseek")
        if not self.fetch_enabled() or self.binding()!=binding:
            raise Problem("APPROVAL_REQUIRED","阅读配置已变化",403)
        obj=await self.get("api.deepseek.com","/v1/tools/fetch",None,"search",{"Authorization":"Bearer "+key},json_body={"url":url})
        content=obj.get("content")
        if not isinstance(content,str) or not content.strip():
            raise Problem("PAGE_EMPTY","DeepSeek 网页阅读未返回正文",502)
        # Plain text preview; do not render remote HTML or automatically execute links.
        limit=getattr(self,"article_limit",16000) if recheck else 4000
        text=content[:limit]
        return {"title":clean(obj.get("title"),180),"text":text,"url":url,"source":SEARCH_PROVIDERS["deepseek"][2],"retrieved_at":now(),"truncated":len(content)>limit}

    async def search(self,query):
        provider=self.provider()
        self.require_provider(provider)
        self.validate_search_query(query)
        _,key_env,source=SEARCH_PROVIDERS[provider]
        binding=self.binding() if provider=="deepseek" else None
        key=self.model_key(binding) if binding else self.search_key(key_env)
        if provider=="brave":
            obj=await self.get("api.search.brave.com","/res/v1/web/search",{"q":query,"count":5,"safesearch":"moderate","text_decorations":"false"},"search",{"X-Subscription-Token":key})
            web=obj.get("web")
            results=web.get("results") if isinstance(web,dict) else []
            description_field="description"
        elif provider=="tavily":
            obj=await self.get("api.tavily.com","/search",None,"search",{"Authorization":"Bearer "+key},json_body={"query":query,"search_depth":"basic","max_results":5,"auto_parameters":False,"include_answer":False,"include_raw_content":False,"include_images":False})
            results=obj.get("results",[])
            description_field="content"
        else:
            obj=await self.get("api.deepseek.com","/v1/tools/search",None,"search",{"Authorization":"Bearer "+key},json_body={"query":query,"count":5,"need_content":False})
            results=obj.get("results")
            if not isinstance(results,list):
                raise Problem("INFO_PROVIDER_ERROR","DeepSeek 搜索响应缺少结果列表",502)
            description_field="snippet"
        items=[]
        if isinstance(results,list):
            for r in results[:5]:
                if not isinstance(r,dict):continue
                url=public_link(r.get("url"));title=clean(r.get("title"),180)
                if url and title:items.append({"title":title,"url":url,"description":clean(r.get(description_field) or (r.get("summary") if provider=="deepseek" else ""),350)})
        return {"items":items,"source":source,"retrieved_at":now()}
