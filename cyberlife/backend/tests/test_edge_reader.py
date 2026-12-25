import time
import httpx
import pytest
from test_model_tools import client,setup,config,payload,stream,chunk,usage
from cyberlife.edge_reader import eligible


URL="https://www.zhihu.com/question/12345678/answer/87654321"


def test_allowlist():
    assert eligible(URL) and eligible(URL+"/")
    for bad in ("?token=1","#a","/more","%00"):
        assert not eligible(URL+bad)
    assert not eligible(URL.replace("zhihu.com","zhihu.com.example.org"))
    assert not eligible(URL.replace("https","http"))


@pytest.mark.parametrize("case",["success","offline","restricted","old","cancel","split"])
def test_edge(tmp_path,monkeypatch,case):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    requests=[]
    article="EDGE_SENTINEL"+"网页内容"*1500+"END_MARKER"
    def handler(req):
        requests.append(req.url.path)
        if req.url.path.endswith("/chat/completions"):
            if case=="split":
                if URL in req.content.decode():
                    assert "Answer" in req.content.decode() and "END_MARKER" in req.content.decode()
                else:
                    assert "EDGE_SENTINEL" in req.content.decode()
            elif case=="success" and URL in req.content.decode():
                assert article in req.content.decode()
                assert "EARLY_HISTORY" not in req.content.decode()
            else:
                assert "EDGE_SENTINEL" not in req.content.decode()
            return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
        if req.url.path.endswith("/tools/search"):
            return httpx.Response(200,json={"results":[{"title":"Title","url":URL,"snippet":"摘要"}]})
        return httpx.Response(404)
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        config(c)
        root="/api/v1/conversations/"+cid
        if case=="success":
            from test_model_tools import run as chat
            for i in range(3):
                m=payload(c,model,content=("EARLY_HISTORY" if not i else "聊天")+"长"*3500,tool_mode="off",tool_confirm=False)
                assert chat(c,cid,m)[0]["status"]=="completed"
        p=c.patch(root+"/info-policy",json=dict(mode="auto",expected_revision=0,
            confirm=True,public_search=True,public_pages=True,fallback=True,share_title=True,split_read=case=="split")).json()
        body=payload(c,model,content="私聊 "+URL,tool_mode="off",tool_confirm=False,
                     lookup_revision=p["revision"],edge_read=case!="old")
        response=c.post(root+"/messages",json=body)
        assert response.status_code==202,response.text
        rid=response.json()["run_id"]
        run="/api/v1/runs/"+rid
        endpoint=run+"/edge-read"
        if case!="old":
            for _ in range(80):
                res=c.post(endpoint,json={"action":"claim"})
                if res.status_code==200:break
                time.sleep(.03)
            assert res.status_code==200,res.text
            job=res.json()
            assert job.pop("extended",False)==(case=="split")
            assert job["url"]==URL and set(job)=={"url","ticket"}
            assert c.post(endpoint,json={"action":"claim"}).status_code==409
            result=dict(action="result",**job)
            assert c.post(endpoint,json={**result,"url":URL+"1"}).status_code==403
            assert c.post(endpoint,json={**result,"ticket":"wrong"}).status_code==403
            if case=="cancel":
                c.patch(root+"/info-policy",json=dict(mode="off",expected_revision=p["revision"],confirm=True))
                assert c.post(endpoint,json={**result,"text":"EDGE_SENTINEL"}).status_code!=200
                return
            if case=="split":result["text"]="EDGE_SENTINEL"+"中"*11212+"END_MARKER"
            elif case=="success":result["text"]=article
            elif case=="restricted":result["text"]="请输入验证码"
            else:result["error"]="EDGE_OFF"
            assert c.post(endpoint,json=result).status_code==200
            assert c.post(endpoint,json=result).status_code==409
        events=c.get(run+"/events").text
        assert "EDGE_SENTINEL" not in events+c.get(root+"/messages").text
        data=c.get(run).json()
        assert data["status"]=="completed",data
        lookup=data["turn_metrics"][0]["lookup"]
        if case=="success":
            assert lookup["received"]==lookup["supplied"]==len(article)
            assert lookup["omitted"]>0 and not lookup["cut_reason"]
            assert "EARLY_HISTORY" in c.get(root+"/messages").text
        if case=="split":
            assert lookup["sections"]==2 and lookup["supplied"]==11235
        assert lookup["summary"]==(case not in ("success","split"))
        assert bool(lookup["attempts"][-1].get("edge_skipped"))==(case=="old")
        channels=[a["channel"] for a in lookup["attempts"]]
        original=["DeepSeek","本地读取","搜索摘要"]
        if case in ("success","split"):
            assert channels==["Edge"]
            assert all(path.endswith("/chat/completions") for path in requests)
        else:
            assert channels==(original if case=="old" else ["Edge",*original])
        assert c.post(root+"/messages",json=body).json()["run_id"]==rid


def test_page_budget():
    from types import SimpleNamespace
    from cyberlife.auto_info import page_budget
    from cyberlife.service import Problem
    def check(model,amount,stamp):
        if amount>model.get("money",100000):
            raise Problem("MONEY_BUDGET_EXCEEDED","budget",429)
    svc=SimpleNamespace(billing=SimpleNamespace(check_money=check))
    model={"context_tokens":32768}
    assert page_budget(svc,model,31214,26000,50000)==(32768,1170,27170,"CONTEXT_LIMIT")
    assert page_budget(svc,model,8000,0,10500)==(10500,2116,2116,"TOKEN_LIMIT")
    assert page_budget(svc,dict(model,money=9700),8000,3000,50000)==(9700,1316,4316,"MONEY_BUDGET_EXCEEDED")
