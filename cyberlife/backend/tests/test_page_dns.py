import asyncio
import ipaddress
import httpx
import pytest
from cyberlife import info_tools as info
from cyberlife.service import Problem
from cyberlife.memory import relevant
from test_scheduler import client,Clock,auth


def test_link_relevance():
    lake={"id":"lake","updated_at":"1","content":"【角色新发现｜2026-12-18 UTC 检索｜B站·旅行·BV1234567890】当时看到的搜索摘要标题《悬空湖瀑布，还是海水？》。角色当时的想法：每天刷手机，这到底是怎么回事？（仅依据摘要，未观看视频。）"}
    habit={"id":"daily","updated_at":"2","content":"我每天早上散步"}
    url="https://www.zhihu.com/question/12345678/answer/123456789"
    query="每天什么都不想做，只想躺着，刷手机，该怎么办？ - 示例的回答 - 知乎\n"+url+" 你能看到这条内容吗"
    assert relevant([lake,habit],query)==[]
    assert relevant([lake,habit],url+" 你能看到这条内容吗")==[]
    for q in ("聊聊悬空湖","你最近有什么新发现？","最近旅游怎么样",url+" 这个悬空湖瀑布怎么样？"):
        assert relevant([lake],q)==[lake]
    assert relevant([habit],"我的习惯")==[habit]


@pytest.mark.parametrize("local,answer,expected",[
    (["1.1.1.1"],None,"public"),
    (["198.18.0.186"],"1.1.1.1","verified_fake_ip"),
    (["198.19.1.1"],"1.1.1.1","verified_fake_ip"),
    (["127.0.0.1"],None,"PAGE_NONPUBLIC"),
    (["10.0.0.1","198.18.0.186"],None,"PAGE_NONPUBLIC"),
    (["::1"],None,"PAGE_NONPUBLIC"),
    (["198.18.0.186"],"192.168.1.1","PAGE_NONPUBLIC"),
    (["198.18.0.186"],"timeout","PAGE_DNS_UNVERIFIED"),
    (["198.18.0.186"],"none","PAGE_DNS_UNVERIFIED"),
    (["198.18.0.186"],"redirect","PAGE_DNS_UNVERIFIED"),
    (["198.18.0.186"],"bad6","PAGE_NONPUBLIC")])
def test_dns_preflight(monkeypatch,local,answer,expected):
    from cyberlife.page_dns import verify
    seen=[]
    host="www.zhihu.com"
    class Routing:
        def settings(self):return {}
        def proxy_for(self,name,settings):
            assert name=="dns.google"
            return "http://127.0.0.1:7890"
    original=httpx.AsyncClient
    def handler(req):
        seen.append(req)
        assert req.url.host=="dns.google" and req.url.params["name"]==host
        assert not req.headers.get("Authorization")
        if answer=="timeout":raise httpx.ReadTimeout("timeout")
        if answer=="redirect":return httpx.Response(302,headers={"Location":"https://example.com"})
        kind=int(req.url.params["type"])
        data={"Status":0,"TC":False,"Question":[{"name":host+".","type":kind}]}
        if answer=="bad6":
            data["Answer"]=[{"type":kind,"data":"1.1.1.1" if kind==1 else "::1"}]
        elif kind==1 and answer!="none":
            data["Answer"]=[{"type":1,"data":answer}]
        return httpx.Response(200,json=data)
    def factory(**kwargs):
        assert kwargs.pop("proxy")=="http://127.0.0.1:7890"
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return original(transport=httpx.MockTransport(handler),**kwargs)
    monkeypatch.setattr(httpx,"AsyncClient",factory)
    try:
        result=asyncio.run(verify(host,list(map(ipaddress.ip_address,local)),Routing()))
    except Problem as exc:
        result=exc.code
    assert result==expected
    if answer is None:assert not seen


def test_remote_fetch_after_verification(tmp_path,monkeypatch):
    from contextlib import closing
    from cyberlife.config import Settings
    from cyberlife.storage import Store
    from cyberlife.service import ChatService
    url="https://www.zhihu.com/question/123/answer/456"
    calls=[]
    async def resolve(host):
        assert host=="www.zhihu.com"
        return [ipaddress.ip_address("198.18.0.186")]
    original=httpx.AsyncClient
    def answer(req):
        assert req.url.params["name"]=="www.zhihu.com" and "question" not in str(req.url)
        assert "Authorization" not in req.headers
        kind=int(req.url.params["type"])
        calls.append(kind)
        return httpx.Response(200,json={"Status":0,"TC":False,"Question":[{"name":"www.zhihu.com","type":kind}],
            "Answer":[{"type":1,"data":"1.1.1.1"}] if kind==1 else []})
    async def post(host,path,*args,**kwargs):
        assert (host,path)==("api.deepseek.com","/v1/tools/fetch")
        assert kwargs["json_body"]=={"url":url}
        calls.append("remote")
        return {"content":"正文"}
    monkeypatch.setattr(info,"resolve_addresses",resolve)
    monkeypatch.setattr(httpx,"AsyncClient",lambda **kw:original(transport=httpx.MockTransport(answer),**kw))
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","fixture")
    with closing(Store(tmp_path/"data")) as store:
        tools=info.InfoTools(ChatService(store,Settings(tmp_path,search_provider="deepseek",deepseek_fetch_enabled=True)))
        monkeypatch.setattr(tools,"get",post)
        assert asyncio.run(tools.fetch(url,recheck=lambda:calls.append("check")))["text"]=="正文"
        assert calls==[1,28,"check","remote"]


def test_diagnostic_is_free(tmp_path,monkeypatch):
    async def resolve(host):
        assert host=="www.zhihu.com"
        return [ipaddress.ip_address("1.1.1.1")]
    monkeypatch.setattr(info,"resolve_addresses",resolve)
    with client(tmp_path,Clock()) as c:
        auth(c)
        before=c.get("/api/v1/info/status").json()["used"]
        body=dict(url="https://www.zhihu.com",expected_provider="deepseek",confirm=True)
        assert c.post("/api/v1/info/page-dns",json=body).json()=={"mode":"public"}
        assert c.post("/api/v1/info/page-dns",json={**body,"url":"https://localhost/"}).status_code==400
        assert c.get("/api/v1/info/status").json()["used"]==before
