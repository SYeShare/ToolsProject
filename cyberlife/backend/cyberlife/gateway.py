"""Explicitly configured text-only OpenAI-compatible transport."""
import asyncio
import ipaddress
import json
import os
import re
import socket
from urllib.parse import urlsplit, urlunsplit
import httpx
from .providers import ModelEvent, runtime_context


class GatewayError(Exception):
    def __init__(self, code, detail=""):
        self.code = code
        self.detail = detail
        super().__init__(code)


def normalize_url(value):
    try:
        parsed = urlsplit(value.strip())
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or "." not in host or
                parsed.username or parsed.password or parsed.query or parsed.fragment or
                parsed.port not in (None, 443) or not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or
                host.endswith(".") or any(x in parsed.path for x in ("..", "\\", "%"))):
            raise ValueError()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError()
        if host.endswith((".local", ".localhost", ".internal", ".lan", ".home", ".test")):
            raise ValueError()
        return urlunsplit(("https", host.lower(), parsed.path.rstrip("/"), "", ""))
    except (ValueError, AttributeError):
        raise ValueError("HTTPS public DNS base URL required") from None


def valid_ref(value):
    return not value or bool(re.fullmatch(r"CYBERLIFE_API_KEY_[A-Z0-9_]{1,64}", value))

def normalize_lan_url(value):
    try:
        p=urlsplit(value.strip())
        ip=ipaddress.IPv4Address(p.hostname or "")
        if (p.scheme not in ("http","https") or p.port is None or not 1<=p.port<=65535
                or not any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))
                or p.username is not None or p.password is not None or p.query or p.fragment
                or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?",p.path)
                or p.path.rstrip("/").endswith(("/keys","/models","/chat/completions"))):
            raise ValueError()
        return urlunsplit((p.scheme,str(ip)+":"+str(p.port),p.path.rstrip("/"),"",""))
    except (ValueError,AttributeError):
        raise ValueError("Explicit RFC1918 IPv4 API base URL and port required") from None

def normalize_model_url(value):
    try:
        return normalize_url(value)
    except ValueError:
        return normalize_lan_url(value)

def allowed_url(value,lan_urls=()):
    try:
        return normalize_url(value)
    except ValueError:
        try:
            url=normalize_lan_url(value)
        except ValueError:
            raise GatewayError("ENDPOINT_BLOCKED") from None
        if url not in lan_urls:
            raise GatewayError("ENDPOINT_BLOCKED")
        return url


async def verify_public(url):
    host = urlsplit(url).hostname
    try:
        records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not records or any(not ipaddress.ip_address(r[4][0]).is_global for r in records):
            raise GatewayError("ENDPOINT_BLOCKED")
        return str(ipaddress.ip_address(next((r[4][0] for r in records if r[0]==socket.AF_INET),records[0][4][0])))
    except OSError:
        raise GatewayError("NETWORK_ERROR") from None


class OpenAICompatible:
    def __init__(self, transport=None):
        self.transport = transport
        self.lan_urls=()
        self.resolve_secret=None

    async def endpoint(self, model):
        url = allowed_url(model["base_url"],self.lan_urls)
        headers = {}
        extensions = {}
        if self.transport is None and url not in self.lan_urls:
            ip=await verify_public(url)
            parsed=urlsplit(url)
            headers["Host"]=parsed.hostname
            extensions["sni_hostname"]=parsed.hostname
            url=urlunsplit(("https","["+ip+"]" if ":" in ip else ip,parsed.path,"",""))
        ref = model["secret_ref"]
        if not valid_ref(ref):
            raise GatewayError("PROVIDER_AUTH")
        key = self.resolve_secret(model) if self.resolve_secret else os.environ.get(ref, "") if ref else ""
        if (ref or model.get("secret_source")=="dpapi") and not key:
            raise GatewayError("PROVIDER_AUTH")
        if key and (len(key)>8192 or not all(33<=ord(c)<=126 for c in key)):
            raise GatewayError("PROVIDER_AUTH")
        if key:
            headers["Authorization"] = "Bearer " + key
        return url, headers, extensions

    async def list_models(self, model):
        url, headers, extensions = await self.endpoint(model)
        headers["Accept"] = "application/json"
        try:
            async with httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(15, connect=10)) as client:
                async with client.stream("GET", url + "/models", headers=headers, extensions=extensions) as response:
                    status="HTTP "+str(response.status_code)
                    if response.status_code in (401,403):
                        raise GatewayError("PROVIDER_AUTH",status+"：密钥或权限错误")
                    if response.status_code == 429:
                        raise GatewayError("RATE_LIMITED","HTTP 429：请求频率或配额限制")
                    if response.status_code in (404,405,501):
                        raise GatewayError("MODELS_UNSUPPORTED",status+"：路径不存在或不支持模型列表，检查 /v1 前缀")
                    if response.status_code != 200:
                        raise GatewayError("PROVIDER_ERROR",status+"：接口拒绝请求或发生重定向")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data)+len(chunk)>1048576:
                            raise GatewayError("PROVIDER_ERROR")
                        data.extend(chunk)
                    if "text/html" in response.headers.get("content-type","").lower() or bytes(data).lstrip().startswith(b"<"):
                        raise GatewayError("PROVIDER_ERROR",status+"：返回网页而非 JSON，请检查 /v1 前缀")
                    try:
                        obj=json.loads(data)
                    except ValueError:
                        raise GatewayError("PROVIDER_ERROR",status+"：响应不是有效 JSON") from None
                    if not isinstance(obj,dict) or not isinstance(obj.get("data"),list):
                        raise GatewayError("PROVIDER_ERROR",status+"：JSON 缺少兼容的 data 模型列表")
                    return sorted({m["id"] for m in obj["data"] if isinstance(m,dict) and isinstance(m.get("id"),str) and 0<len(m["id"])<=160})[:200]
        except httpx.TimeoutException:
            raise GatewayError("NETWORK_TIMEOUT","连接或响应超时") from None
        except httpx.HTTPError:
            raise GatewayError("PROVIDER_ERROR","网络连接失败，请检查服务、端口及 TLS") from None
        except (ValueError,TypeError,AttributeError,KeyError):
            raise GatewayError("PROVIDER_ERROR","响应格式不兼容") from None

    async def stream(self, request):
        model = request.model
        url, headers, extensions = await self.endpoint(model)
        headers["Accept"] = "text/event-stream"
        ch = request.character
        system = "\n".join(f"{k}: {ch[k]}" for k in ("name", "persona", "style", "background", "boundaries"))
        system += runtime_context(model)
        if request.extra_context:
            system += "\n\n" + request.extra_context
        messages = [{"role": "system", "content": system}]
        messages.extend({"role": "assistant" if m["sender_kind"] == "character" else "user",
                         "content": m["content"]} for m in request.history if m["sender_kind"] in ("character", "user"))
        body = {"model": model["model_name"], "messages": messages, "temperature": model["temperature"],
                "max_tokens": request.max_output_tokens, "stream": True}
        if model.get("include_usage",True):
            body["stream_options"]={"include_usage":True}
        done = False
        reason = None
        usage = None
        try:
            async with httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(30, connect=10)) as client:
                async with client.stream("POST", url + "/chat/completions", headers=headers, json=body, extensions=extensions) as response:
                    status="HTTP "+str(response.status_code)
                    if response.status_code in (401, 403):
                        raise GatewayError("PROVIDER_AUTH",status+"：密钥或权限错误")
                    if response.status_code == 429:
                        raise GatewayError("RATE_LIMITED","HTTP 429：请求频率或配额限制")
                    if response.status_code == 402:
                        raise GatewayError("PROVIDER_BALANCE","HTTP 402：余额不足")
                    if response.status_code != 200:
                        raise GatewayError("PROVIDER_ERROR",status+"：检查模型 ID、路径、权限或请求参数")
                    if "text/event-stream" not in response.headers.get("content-type", ""):
                        raise GatewayError("PROVIDER_ERROR",status+"：未返回 SSE 流式响应")
                    data = []
                    event_size = 0
                    async for line in response.aiter_lines():
                        if len(line) > 262144:
                            raise GatewayError("PROVIDER_ERROR")
                        if line.startswith("data:"):
                            event_size += len(line)
                            if event_size > 262144:
                                raise GatewayError("PROVIDER_ERROR")
                            data.append(line[5:].lstrip())
                            continue
                        if line or not data:
                            continue
                        raw = "\n".join(data)
                        data.clear()
                        event_size = 0
                        if raw == "[DONE]":
                            done = True
                            break
                        obj = json.loads(raw)
                        if not isinstance(obj, dict) or obj.get("error"):
                            raise GatewayError("PROVIDER_ERROR")
                        u = obj.get("usage")
                        if isinstance(u, dict):
                            a, b = u.get("prompt_tokens"), u.get("completion_tokens")
                            if type(a) is int and type(b) is int and 0 <= a <= 10**9 and 0 <= b <= 10**9:
                                cached=None
                                details=u.get("prompt_tokens_details")
                                if isinstance(details,dict):
                                    c=details.get("cached_tokens")
                                    if type(c) is int and 0<=c<=a:
                                        cached=c
                                hit,miss=u.get("prompt_cache_hit_tokens"),u.get("prompt_cache_miss_tokens")
                                if type(hit) is int and type(miss) is int and 0<=hit<=a and 0<=miss<=a and hit+miss==a:
                                    cached=hit if cached is None or cached==hit else None
                                usage = (a, b) if cached is None else (a,b,cached)
                        choices = obj.get("choices", [])
                        if not isinstance(choices, list) or len(choices) > 1:
                            raise GatewayError("PROVIDER_ERROR")
                        for choice in choices:
                            delta = choice.get("delta") or {}
                            if delta.get("tool_calls") or delta.get("function_call"):
                                raise GatewayError("PROVIDER_ERROR")
                            content = delta.get("content")
                            if content is not None and not isinstance(content, str):
                                raise GatewayError("PROVIDER_ERROR")
                            if content:
                                if reason:
                                    raise GatewayError("PROVIDER_ERROR")
                                yield ModelEvent("delta", content)
                            if choice.get("finish_reason") is not None:
                                reason = choice["finish_reason"]
            if not done or reason not in ("stop", "length"):
                raise GatewayError("PROVIDER_ERROR")
            if usage is not None:
                yield ModelEvent("usage", usage=usage)
            yield ModelEvent("finish")
        except httpx.TimeoutException:
            raise GatewayError("NETWORK_TIMEOUT","连接或响应超时") from None
        except httpx.HTTPError:
            raise GatewayError("PROVIDER_ERROR","网络连接失败，请检查服务、端口及 TLS") from None
        except (ValueError, TypeError, AttributeError, KeyError):
            raise GatewayError("PROVIDER_ERROR","SSE 响应格式不兼容") from None
