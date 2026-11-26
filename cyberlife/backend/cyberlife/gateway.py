"""Explicitly configured text-only OpenAI-compatible transport."""
import asyncio
import ipaddress
import json
import os
import re
import socket
from urllib.parse import urlsplit, urlunsplit
import httpx
from .providers import ModelEvent


class GatewayError(Exception):
    def __init__(self, code):
        self.code = code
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


async def verify_public(url):
    host = urlsplit(url).hostname
    try:
        records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not records or any(not ipaddress.ip_address(r[4][0]).is_global for r in records):
            raise GatewayError("ENDPOINT_BLOCKED")
    except OSError:
        raise GatewayError("NETWORK_ERROR") from None


class OpenAICompatible:
    def __init__(self, transport=None):
        self.transport = transport

    async def endpoint(self, model):
        url = normalize_url(model["base_url"])
        if self.transport is None:
            await verify_public(url)
        ref = model["secret_ref"]
        if not valid_ref(ref):
            raise GatewayError("PROVIDER_AUTH")
        key = os.environ.get(ref, "") if ref else ""
        if ref and not key:
            raise GatewayError("PROVIDER_AUTH")
        headers = {}
        if key:
            headers["Authorization"] = "Bearer " + key
        return url, headers

    async def list_models(self, model):
        url, headers = await self.endpoint(model)
        headers["Accept"] = "application/json"
        try:
            async with httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(15, connect=10)) as client:
                async with client.stream("GET", url + "/models", headers=headers) as response:
                    if response.status_code in (401,403):
                        raise GatewayError("PROVIDER_AUTH")
                    if response.status_code == 429:
                        raise GatewayError("RATE_LIMITED")
                    if response.status_code != 200:
                        raise GatewayError("PROVIDER_ERROR")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data)+len(chunk)>1048576:
                            raise GatewayError("PROVIDER_ERROR")
                        data.extend(chunk)
                    obj=json.loads(data)
                    if not isinstance(obj,dict) or not isinstance(obj.get("data"),list):
                        raise GatewayError("PROVIDER_ERROR")
                    return sorted({m["id"] for m in obj["data"] if isinstance(m,dict) and isinstance(m.get("id"),str) and 0<len(m["id"])<=160})[:200]
        except httpx.TimeoutException:
            raise GatewayError("NETWORK_TIMEOUT") from None
        except (httpx.HTTPError,ValueError,TypeError,AttributeError,KeyError):
            raise GatewayError("PROVIDER_ERROR") from None

    async def stream(self, request):
        model = request.model
        url, headers = await self.endpoint(model)
        headers["Accept"] = "text/event-stream"
        ch = request.character
        system = "\n".join(f"{k}: {ch[k]}" for k in ("name", "persona", "style", "background", "boundaries"))
        messages = [{"role": "system", "content": system}]
        messages.extend({"role": "assistant" if m["sender_kind"] == "character" else "user",
                         "content": m["content"]} for m in request.history if m["sender_kind"] in ("character", "user"))
        body = {"model": model["model_name"], "messages": messages, "temperature": model["temperature"],
                "max_tokens": request.max_output_tokens, "stream": True, "stream_options": {"include_usage": True}}
        done = False
        reason = None
        usage = None
        try:
            async with httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(30, connect=10)) as client:
                async with client.stream("POST", url + "/chat/completions", headers=headers, json=body) as response:
                    if response.status_code in (401, 403):
                        raise GatewayError("PROVIDER_AUTH")
                    if response.status_code == 429:
                        raise GatewayError("RATE_LIMITED")
                    if response.status_code != 200 or "text/event-stream" not in response.headers.get("content-type", ""):
                        raise GatewayError("PROVIDER_ERROR")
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
                                usage = (a, b)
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
            raise GatewayError("NETWORK_TIMEOUT") from None
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
            raise GatewayError("PROVIDER_ERROR") from None
