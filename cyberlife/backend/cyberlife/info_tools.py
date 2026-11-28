"""Explicit user-initiated information lookup, independent from the model gateway."""
import asyncio
import json
import math
import os
import re
import html
from urllib.parse import urlsplit
import httpx
from .gateway import verify_public, GatewayError
from .service import Problem
from .storage import now,uid

WEATHER_SOURCE="https://open-meteo.com/"
BRAVE_SOURCE="https://search.brave.com/"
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

def weather_code(code):
    if code==0:return "晴"
    if code in (1,2,3):return {1:"大部晴朗",2:"局部多云",3:"阴"}[code]
    if code in (45,48):return "雾"
    if code in (51,53,55,56,57):return "毛毛雨或冻毛毛雨"
    if code in (61,63,65,66,67,80,81,82):return "雨或阵雨"
    if code in (71,73,75,77,85,86):return "雪或阵雪"
    if code in (95,96,99):return "雷暴（可能伴冰雹）"
    return "未知天气代码"

class InfoTools:
    def __init__(self,svc,transport=None):
        self.svc=svc
        self.transport=transport
        self.lock=asyncio.Lock()

    def quota(self,kind):
        if self.svc.paused or self.svc.closing or self.svc.storage_fault:
            raise Problem("PAUSED","服务暂停或不可用",409)
        with self.svc.db.tx():
            n=self.svc.db.one("SELECT COUNT(*) AS n FROM info_calls WHERE kind=? AND created_at LIKE ?",(kind,now()[:10]+"%"))["n"]
            if n>=(5 if kind=="search" else 20):
                raise Problem("BUDGET_EXCEEDED","联网工具当日次数已达上限",429)
            self.svc.db.execute("INSERT INTO info_calls VALUES(?,?,?)",(uid(),kind,now()))

    async def get(self,host,path,params,kind,headers=None):
        if self.lock.locked():
            raise Problem("RUN_BUSY","已有联网查询正在执行",409)
        async with self.lock:
            self.quota(kind)
            headers={"Accept":"application/json",**(headers or {})}
            extensions={}
            url="https://"+host+path
            try:
                async with asyncio.timeout(20):
                    if self.transport is None:
                        ip=await verify_public(url)
                        headers["Host"]=host
                        extensions["sni_hostname"]=host
                        url="https://"+("["+ip+"]" if ":" in ip else ip)+path
                    async with httpx.AsyncClient(transport=self.transport,trust_env=False,follow_redirects=False,timeout=httpx.Timeout(12,connect=8)) as client:
                        async with client.stream("GET",url,params=params,headers=headers,extensions=extensions) as response:
                            if response.status_code!=200:
                                raise Problem("INFO_PROVIDER_ERROR","联网服务返回 HTTP "+str(response.status_code),502)
                            data=bytearray()
                            async for chunk in response.aiter_bytes():
                                if len(data)+len(chunk)>524288:
                                    raise Problem("INFO_PROVIDER_ERROR","联网响应超出限制",502)
                                data.extend(chunk)
                            obj=json.loads(data)
                            if not isinstance(obj,dict) or obj.get("error"):
                                raise ValueError("invalid result")
                            return obj
            except (TimeoutError,httpx.TimeoutException):
                raise Problem("NETWORK_TIMEOUT","联网查询超时",504) from None
            except (GatewayError,httpx.HTTPError,ValueError,TypeError):
                raise Problem("INFO_PROVIDER_ERROR","联网服务不可达或返回格式不兼容",502) from None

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

    async def weather(self,lat,lon):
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
        return {"text":f"天气模型当前值（非气象站实测）：{c['time']} {zone}；{weather_code(code)}，气温 {temp}°C，体感 {apparent}°C，湿度 {humidity}%，风速 {wind} km/h，降水 {rain} mm。\n来源：Open-Meteo（CC BY 4.0，整理展示） {WEATHER_SOURCE}","source":WEATHER_SOURCE,"retrieved_at":now()}

    async def search(self,query):
        key=os.environ.get("CYBERLIFE_SEARCH_BRAVE_KEY","")
        if not key or len(key)>8192 or not all(33<=ord(c)<=126 for c in key):
            raise Problem("SEARCH_KEY_REQUIRED","请配置 CYBERLIFE_SEARCH_BRAVE_KEY 环境变量并重启",400)
        obj=await self.get("api.search.brave.com","/res/v1/web/search",{"q":query,"count":5,"safesearch":"moderate","text_decorations":"false"},"search",{"X-Subscription-Token":key})
        web=obj.get("web")
        results=web.get("results") if isinstance(web,dict) else []
        items=[]
        if isinstance(results,list):
            for r in results[:5]:
                if not isinstance(r,dict):continue
                url=public_link(r.get("url"));title=clean(r.get("title"),180)
                if url and title:items.append({"title":title,"url":url,"description":clean(r.get("description"),350)})
        return {"items":items,"source":BRAVE_SOURCE,"retrieved_at":now()}
