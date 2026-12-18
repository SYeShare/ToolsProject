from uuid import uuid4
import httpx
from test_gateway import client,configure
from test_info_network import weather_response
from cyberlife.auto_info import intent
from test_provider_compatibility import auth

def test_explicit_intent():
    assert intent("今天常州天气怎么样？")=={"kind":"weather","query":"常州"}
    assert intent("常州今天的实时天气")=={"kind":"weather","query":"常州"}
    assert intent("当前常州市天气")=={"kind":"weather","query":"常州"}
    assert intent("搜索：公开新闻")=={"kind":"search","query":"公开新闻"}
    for text in ("我家附近天气","你知道我家地址吗","以前的聊天记录","搜索： https://example.com","最近好累","搜索：我的密码","晚安"):
        assert intent(text) is None,text

def test_confirm_auto_policy_and_replay(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req)
        assert "Authorization" not in req.headers
        if req.url.host=="geocoding-api.open-meteo.com":
            assert req.url.params["name"]=="常州"
            return httpx.Response(200,json={"results":[{"name":"常州","admin1":"江苏","country":"中国","latitude":31.81,"longitude":119.97}]})
        assert req.url.host=="api.open-meteo.com"
        return weather_response()
    with client(tmp_path,handler) as c:
        auth(c)
        role=c.post("/api/v1/characters",json={"name":"测试"}).json()
        cid=c.post("/api/v1/conversations",json={"title":"测试","member_ids":[role["id"]]}).json()["id"]
        path="/api/v1/conversations/"+cid
        body={"text":"今天常州天气怎么样？"}
        assert c.post(path+"/info-preview",json=body).json()["plan"] is None and not calls
        def mode(value,revision):
            return c.patch(path+"/info-policy",json={"mode":value,"expected_revision":revision,"confirm":True})
        assert mode("confirm",0).status_code==200
        p=c.post(path+"/info-preview",json=body).json()
        def run(p,confirm=False,**extra):
            return c.post(path+"/info-execute",json={**body,"approval_token":p["approval_token"],"confirm":confirm,**extra})
        assert run(p).status_code==403 and not calls
        p=c.post(path+"/info-preview",json=body).json()
        r=run(p,True)
        assert r.status_code==200,r.text
        assert "12°C" in r.json()["text"] and len(calls)==2
        assert run(p,True).status_code==403
        assert mode("auto",1).json()["valid"]
        p=c.post(path+"/info-preview",json=body).json()
        assert run(p).status_code==200 and len(calls)==3
        audit=c.get(path+"/info-audit").json()["items"]
        assert len(audit)==2 and all(a["status"]=="completed" for a in audit)
        p=c.post(path+"/info-preview",json=body).json()
        assert c.patch("/api/v1/info/settings",json={"mode":"direct","expected_revision":0,"confirm":True}).status_code==200
        assert run(p).status_code==403 and len(calls)==3
        assert not c.get(path+"/info-policy").json()["valid"]
        assert c.post(path+"/info-preview",json=body).status_code==403
        assert mode("off",2).status_code==200
        assert c.post(path+"/info-preview",json=body).json()["plan"] is None

def test_ambiguous_weather_no_second_request(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(200,json={"results":[{"name":"常州","country":"中国","latitude":31.81,"longitude":119.97},{"name":"常州","country":"中国","latitude":30.81,"longitude":119.97}]})
    with client(tmp_path,handler) as c:
        auth(c)
        role=c.post("/api/v1/characters",json={"name":"测试"}).json()
        cid=c.post("/api/v1/conversations",json={"title":"测试","member_ids":[role["id"]]}).json()["id"]
        path="/api/v1/conversations/"+cid
        c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True})
        body={"text":"常州天气"}
        plan=c.post(path+"/info-preview",json=body).json()
        r=c.post(path+"/info-execute",json={**body,"approval_token":plan["approval_token"]})
        assert r.json()["error"]["code"]=="INFO_LOCATION_AMBIGUOUS" and len(calls)==1
        assert c.get(path+"/info-audit").json()["items"][0]["status"]=="failed"

def test_search_only_explicit_keyword(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY","fixture")
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.host=="api.search.brave.com" and req.url.params["q"]=="公开新闻"
        assert req.headers["X-Subscription-Token"]=="fixture"
        return httpx.Response(200,json={"web":{"results":[{"title":"结果","description":"公开摘要","url":"https://example.com"}]}})
    with client(tmp_path,handler) as c:
        auth(c)
        role=c.post("/api/v1/characters",json={"name":"测试","persona":"private persona"}).json()
        cid=c.post("/api/v1/conversations",json={"title":"测试","member_ids":[role["id"]]}).json()["id"]
        path="/api/v1/conversations/"+cid
        c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True})
        body={"text":"搜索：公开新闻"}
        plan=c.post(path+"/info-preview",json=body).json()
        r=c.post(path+"/info-execute",json={**body,"approval_token":plan["approval_token"]})
        assert r.status_code==200 and "公开摘要" in r.json()["text"] and len(calls)==1
        assert "private persona" not in str(calls[0].url)

def test_general_search_natural_confirmation_and_scope(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY","fixture")
    for q in ("Qt 最新版本是什么？","今天有哪些新闻？","帮我查一下 OpenCV 文档","明天常州天气怎么样","常州天气预报","推荐开源 CSV 工具"):
        p=intent(q)
        assert p and p["kind"]=="search" and p["natural"],q
    calls=[]
    def handler(req):
        calls.append(req)
        assert req.url.host=="api.search.brave.com"
        assert req.url.params["q"]=="Qt 最新版本是什么"
        return httpx.Response(200,json={"web":{"results":[{"title":"公开结果","description":"公开摘要","url":"https://example.com"}]}})
    with client(tmp_path,handler) as c:
        auth(c)
        role=c.post("/api/v1/characters",json={"name":"测试","persona":"PRIVATE_PERSONA"}).json()
        cid=c.post("/api/v1/conversations",json={"title":"测试","member_ids":[role["id"]]}).json()["id"]
        path="/api/v1/conversations/"+cid
        c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True})
        body={"text":"Qt 最新版本是什么？"}
        p=c.post(path+"/info-preview",json=body).json()
        assert p["plan"]["natural"] is True and not calls
        assert c.post(path+"/info-execute",json={**body,"approval_token":p["approval_token"]}).status_code==403
        assert not calls
        p=c.post(path+"/info-preview",json=body).json()
        r=c.post(path+"/info-execute",json={**body,"approval_token":p["approval_token"],"confirm":True})
        assert r.status_code==200,r.text
        assert "公开摘要" in r.json()["text"] and len(calls)==1
        assert "PRIVATE_PERSONA" not in str(calls[0].url)
        assert c.post(path+"/info-preview",json={"text":"最近好累"}).json()["plan"] is None

def test_binding_and_public_lookup(tmp_path,monkeypatch):
    from test_gateway import draft
    from test_memory_policy import grant
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY","fixture")
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(200,json={"web":{"results":[{"title":"新闻","description":"摘要","url":"https://example.com"}]}})
    with client(tmp_path,handler) as c:
        model,cid=configure(c)
        path="/api/v1/conversations/"+cid
        role="/api/v1/characters/"+c.get(path).json()["member_ids"][0]
        grant(c,cid)
        network=c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True,"public_search":True}).json()
        assert network["valid"] and network["public_search"]
        for text in ("你今天心情怎么样？","最近过得如何？","今天好吗？","我最近失眠怎么办？","晚安"):
            assert c.post(path+"/info-preview",json={"text":text}).json()["plan"] is None
        assert not calls
        cfg=draft(label="模型二",model_name="second")
        mid=c.post("/api/v1/models",json=cfg).json()["id"]
        assert c.patch("/api/v1/models/"+mid,json={"expected_revision":1,"config":{**cfg,"enabled":True}}).status_code==200
        def switch(revision,target):
            r=c.patch(role,json={"expected_revision":revision,"changed_fields":{"model_profile_id":target}})
            assert r.status_code==200,r.text
        switch(1,mid)
        assert c.get(path+"/memory-policy").json()["valid"]
        assert c.get(path+"/info-policy").json()==network
        body={"text":"最近有什么科技新闻？"}
        plan=c.post(path+"/info-preview",json=body).json()
        result=c.post(path+"/info-execute",json={**body,"approval_token":plan["approval_token"]})
        assert result.status_code==200 and "https://example.com" in result.json()["text"]
        assert calls==["api.search.brave.com"]
        switch(2,"mock-default")
        for name in ("memory","info"):
            assert not c.get(path+"/"+name+"-policy").json()["valid"]


def test_suzhou_current_temperature():
    for text in ("苏州今天的天气怎么样","苏州今天多少度？","今天苏州气温是多少","苏州现在的温度"):
        assert intent(text)=={"kind":"weather","query":"苏州"}
    for text in ("我家今天多少度","我的体温多少度","附近温度","白酒多少度","电脑温度","空调现在多少度"):
        assert intent(text) is None


def test_public_charts_are_bounded():
    for text in ("你可以到B站上看看最新的热度视频有哪些吗？","帮我看看B站热门视频","今天热搜有哪些","微博热搜榜","哔哩哔哩排行榜","知乎热榜"):
        plan=intent(text)
        assert plan["natural"] and plan["query"] in text and plan["kind"]=="search"
    for text in ("你不是可以联网吗？","你能联网搜索吗","我今天刷了B站","别查B站热门视频","你可以到B站看看我的收藏吗","我的账号 B站热搜","最近有点累","B站热榜 user@example.com"):
        assert intent(text) is None,text


def test_public_news_and_private_messages():
    for text in ("看看最新科技消息","看下b站热门信息","帮我看看今天的科技资讯","看下B站热门视频"):
        assert intent(text)["kind"]=="search"
    for text in ("看下我的最新消息","看看聊天记录","看下b站私信","帮我看看消息","看看最新内部科技消息"):
        assert intent(text) is None


def test_chart_synonyms():
    for suffix in ("消息","信息","资讯","动态","新闻","内容","视频","榜单"):
        assert intent("看下 B 站 热门"+suffix+"？")["query"]=="B站热门"+suffix
    for text in ("看看我的B站热门消息","我收到B站消息了","我的消息","别看B站热门消息"):
        assert intent(text) is None
