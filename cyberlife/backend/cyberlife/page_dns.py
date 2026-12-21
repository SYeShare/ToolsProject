"""Validate all records before returning a pinned public address for TLS."""
import asyncio
import ipaddress
import json

import httpx

from .service import Problem


FAKE=ipaddress.ip_network("198.18.0.0/15")


def public(ip):
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified
            and not getattr(ip,"ipv4_mapped",None))


async def query(client,host,kind):
    params={"name":host,"type":kind,"edns_client_subnet":"0.0.0.0/0"}
    async with client.stream("GET","https://dns.google/resolve",params=params) as response:
        response.raise_for_status()
        data=bytearray()
        async for part in response.aiter_bytes():
            if len(data)+len(part)>65536:
                raise ValueError
            data.extend(part)
    obj=json.loads(data)
    if not isinstance(obj,dict) or obj.get("Status")!=0 or obj.get("TC") is not False:
        raise ValueError
    q=obj.get("Question")
    if not isinstance(q,list) or len(q)!=1 or not isinstance(q[0],dict) or q[0].get("type")!=kind or str(q[0].get("name")).rstrip(".").lower()!=host:
        raise ValueError
    records=obj.get("Answer",[])
    if not isinstance(records,list):
        raise ValueError
    addresses=[]
    for record in records:
        if not isinstance(record,dict):
            raise ValueError
        if record.get("type")==5:
            continue
        if record.get("type")!=kind or not isinstance(record.get("data"),str):
            raise ValueError
        ip=ipaddress.ip_address(record["data"])
        if ip.version!=(4 if kind==1 else 6):
            raise ValueError
        addresses.append(ip)
    return addresses


async def verify(host,ips,tools,*,pin=False):
    if ips and all(public(ip) for ip in ips):
        return ips[0] if pin else "public"
    if not ips or not all(ip in FAKE for ip in ips):
        raise Problem("PAGE_NONPUBLIC","目标域名含非公网地址，已阻止阅读",502)
    proxy=tools.proxy_for("dns.google",tools.settings())
    try:
        async with asyncio.timeout(8):
            async with httpx.AsyncClient(trust_env=False,proxy=proxy,follow_redirects=False,timeout=5) as client:
                addresses=await query(client,host,1)
                addresses.extend(await query(client,host,28))
                if not addresses:
                    raise ValueError
    except httpx.ProxyError:
        raise Problem("INFO_PROXY_ERROR","公共 DNS 复核的代理连接失败",502) from None
    except (ValueError,TimeoutError,httpx.HTTPError,RecursionError):
        raise Problem("PAGE_DNS_UNVERIFIED","检测到 Fake-IP，公网 DNS 复核未成功，已停止阅读",502) from None
    if not all(public(ip) for ip in addresses):
        raise Problem("PAGE_NONPUBLIC","公网复核含非公网地址，已阻止阅读",502)
    return addresses[0] if pin else "verified_fake_ip"
