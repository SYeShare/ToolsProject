import json
import httpx
import pytest
from test_model_tools import client,setup,config,payload,run,stream,chunk,usage

URL="https://www.zhihu.com/question/12345678/answer/87654321"


@pytest.mark.parametrize("status",[200,403,429])
def test_edge_timeout_then_provider(monkeypatch,status):
    import asyncio
    from cyberlife import page_read,edge_reader
    from cyberlife.service import Problem

    async def timeout(*args):
        raise Problem("EDGE_TIMEOUT","timeout",504)

    class Tools:
        async def fetch(self,url,recheck):
            self.page_trace["http"]=status
            if status!=200:
                raise Problem("INFO_PROVIDER_ERROR","denied",status)
            return {"text":"公开正文"}

    monkeypatch.setattr(edge_reader,"request",timeout)
    attempts=[]
    task=page_read.read(Tools(),URL,lambda:None,attempts,True,edge_run="run")
    if status==200:
        assert asyncio.run(task)["text"]=="公开正文"
    else:
        with pytest.raises(Problem) as caught:
            asyncio.run(task)
        assert caught.value.code=="INFO_PROVIDER_ERROR"
    assert [s["channel"] for s in attempts]==["Edge","DeepSeek"]


@pytest.mark.parametrize("case",["local","search","quota","denied","chat","redirect"])
def test_read(tmp_path,monkeypatch,case):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    calls=[]
    def handler(req):
        calls.append(req)
        if req.url.path.endswith("/tools/fetch"):
            return httpx.Response(403 if case=="denied" else 404,text="PRIVATE_ERROR")
        if req.method=="GET":
            assert str(req.url)==URL and "authorization" not in req.headers and "cookie" not in req.headers
            if case=="redirect":
                return httpx.Response(302,headers={"location":"https://127.0.0.1/"})
            if case in ("search","chat"):
                return httpx.Response(403)
            return httpx.Response(200,headers={"Content-Type":"text/html"},text="<script>secret()</script><p>真实正文</p>")
        if req.url.path.endswith("/tools/search"):
            assert json.loads(req.content)["query"]==URL
            return httpx.Response(200,json={"results":[{"title":"Title","url":URL,"snippet":"摘要片段"}]})
        assert "未读到原文" in req.content.decode() and "摘要片段" in req.content.decode()
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        saved=config(c,daily_search_limit=1 if case=="quota" else 5).json()
        if case=="chat":
            p=c.patch("/api/v1/conversations/"+cid+"/info-policy",json=dict(mode="auto",expected_revision=0,
                confirm=True,public_search=True,public_pages=True,fallback=True)).json()
            result,_=run(c,cid,payload(c,model,content="私密文字 "+URL,tool_mode="off",tool_confirm=False,lookup_revision=p["revision"]))
            lookup=result["turn_metrics"][0]["lookup"]
            assert lookup["summary"] and len(lookup["attempts"])==3
            return
        res=c.post("/api/v1/info/page-test",json=dict(url=URL,expected_provider="deepseek",confirm=True,expected_revision=saved["revision"]))
        assert res.status_code==200,res.text
        data=res.json()
        assert "PRIVATE_ERROR" not in res.text
        assert data["attempts"][0]["http"]==(403 if case=="denied" else 404)
        if case in ("denied","quota"):
            assert len(calls)==1 and data["code"]==("INFO_ACCESS_DENIED" if case=="denied" else "BUDGET_EXCEEDED")
        elif case=="local":
            assert len(calls)==2 and data["text"]=="真实正文"
        else:
            assert len(calls)==3 and data["source"]=="搜索摘要" and "摘要片段" in data["text"]


def test_pin():
    import asyncio
    from ipaddress import ip_address
    from cyberlife.page_dns import verify
    from cyberlife.service import Problem
    public=ip_address("1.1.1.1")
    assert asyncio.run(verify("example.org",[public],None,pin=True))==public
    for ip in ("127.0.0.1","169.254.169.254","::1","::ffff:127.0.0.1","224.0.0.1"):
        with pytest.raises(Problem) as error:
            asyncio.run(verify("example.org",[public,ip_address(ip)],None,pin=True))
        assert error.value.code=="PAGE_NONPUBLIC"


def test_share_match():
    from cyberlife.page_read import same_page,search_terms
    assert same_page(URL,"https://m.zhihu.com/answer/87654321?from=share")
    for other in [URL+"1",URL.replace("www.zhihu.com","evil.example"),URL.split("/answer")[0]]:
        assert not same_page(URL,other)
    text="每天想刷手机，怎么办？ - 茅不明的回答 - 知乎\n"+URL+" 这是私人附言"
    query=search_terms(URL,text)
    assert "茅不明" in query and "87654321" in query and "私人附言" not in query
    assert search_terms(URL,"隐私\n"+text)==URL
    assert search_terms(URL,text.replace("每天","密码"))==URL


def test_browser_and_unrelated(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/chat/completions"):
            assert "无关摘要" not in req.content.decode()
            return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
        if req.url.path.endswith("/tools/search"):
            assert "茅不明" in json.loads(req.content)["query"]
            return httpx.Response(200,json={"results":[{"title":"Title","url":URL+"1","snippet":"无关摘要"}]})
        return httpx.Response(404)
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        config(c)
        path="/api/v1/conversations/"+cid
        p=c.patch(path+"/info-policy",json=dict(mode="auto",expected_revision=0,
            confirm=True,public_search=True,public_pages=True,fallback=True,share_title=True)).json()
        for text in ["【浏览器摘录】\n"+URL+"\n正文\n【摘录结束】","每天想刷手机，怎么办？ - 茅不明的回答 - 知乎\n"+URL]:
            body=payload(c,model,content=text,tool_mode="off",tool_confirm=False,lookup_revision=p["revision"])
            result,_=run(c,cid,body)
            assert result["status"]=="completed"
            assert c.post(path+"/messages",json=body).json()["run_id"]==result["id"]
            lookup=result["turn_metrics"][0]["lookup"]
            if text.startswith("【"):
                assert not lookup and len(calls)==1
            else:
                assert lookup["code"]=="PAGE_UNRELATED" and lookup["attempts"][-1]["matched"]==0
