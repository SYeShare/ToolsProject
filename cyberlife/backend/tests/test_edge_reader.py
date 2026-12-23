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


@pytest.mark.parametrize("case",["success","offline","old","cancel"])
def test_edge(tmp_path,monkeypatch,case):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    requests=[]
    def handler(req):
        requests.append(req.url.path)
        if req.url.path.endswith("/chat/completions"):
            assert ("EDGE_SENTINEL" in req.content.decode())==(case=="success")
            return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
        if req.url.path.endswith("/tools/search"):
            return httpx.Response(200,json={"results":[{"title":"Title","url":URL,"snippet":"摘要"}]})
        return httpx.Response(404)
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        config(c)
        root="/api/v1/conversations/"+cid
        p=c.patch(root+"/info-policy",json=dict(mode="auto",expected_revision=0,
            confirm=True,public_search=True,public_pages=True,fallback=True)).json()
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
            assert job["url"]==URL and set(job)=={"url","ticket"}
            assert c.post(endpoint,json={"action":"claim"}).status_code==409
            result=dict(action="result",**job)
            assert c.post(endpoint,json={**result,"url":URL+"1"}).status_code==403
            assert c.post(endpoint,json={**result,"ticket":"wrong"}).status_code==403
            if case=="cancel":
                c.patch(root+"/info-policy",json=dict(mode="off",expected_revision=p["revision"],confirm=True))
                assert c.post(endpoint,json={**result,"text":"EDGE_SENTINEL"}).status_code!=200
                return
            if case=="success":result["text"]="EDGE_SENTINEL"
            else:result["error"]="EDGE_OFF"
            assert c.post(endpoint,json=result).status_code==200
            assert c.post(endpoint,json=result).status_code==409
        events=c.get(run+"/events").text
        assert "EDGE_SENTINEL" not in events+c.get(root+"/messages").text
        data=c.get(run).json()
        assert data["status"]=="completed",data
        lookup=data["turn_metrics"][0]["lookup"]
        assert lookup["summary"]==(case!="success")
        assert bool(lookup["attempts"][-1].get("edge_skipped"))==(case=="old")
        assert any(a["channel"]=="Edge" for a in lookup["attempts"])==(case!="old")
        assert c.post(root+"/messages",json=body).json()["run_id"]==rid
