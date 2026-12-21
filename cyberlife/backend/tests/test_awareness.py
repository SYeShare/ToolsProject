from datetime import datetime, timedelta, timezone
import json
import httpx
import pytest
from cyberlife.awareness import calendar_note, memory_note
from cyberlife.auto_info import validate_page
from cyberlife.service import Problem
from test_model_tools import client,setup,config,payload,run,stream,chunk,usage

URL="https://www.zhihu.com/question/12345678/answer/87654321"
TEXT="示例标题 - 知乎\n"+URL+" 你能看到这条内容吗？"


def test_calendar_and_scope():
    dt=datetime(2026,12,21,23,59,tzinfo=timezone(timedelta(hours=8)))
    assert "星期一，今天无节气，明天冬至" in calendar_note(dt)
    assert "星期二，今天冬至" in calendar_note(dt+timedelta(minutes=1))
    assert "冬至" not in calendar_note(dt.astimezone(timezone.utc))
    assert "冬至" not in calendar_note(dt.replace(year=2028))
    assert "关闭" in memory_note("off",None)
    assert "未授权" in memory_note("confirm",None)
    assert "没有匹配" in memory_note("auto",dict(memories=[],relation=None))
    assert "1 条" in memory_note("auto",dict(memories=[1],relation=None))


def test_bad_links():
    for url in ["http://example.com/a","https://127.0.0.1/a",URL+"?key=a",URL+"#id","https://a:b@example.com/a"]:
        with pytest.raises(Problem):
            validate_page(url,url)
    for text in [URL+" "+URL,URL+"?key=a","其他文字"]:
        with pytest.raises(Problem):
            validate_page(text,URL)


@pytest.mark.parametrize("mode",["full","blocked","partial","off","unchecked","stale","empty"])
def test_chat_link(tmp_path,monkeypatch,mode):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    calls=[]
    def handler(req):
        data=json.loads(req.content)
        calls.append(data)
        if req.url.path.endswith("/tools/fetch"):
            assert data=={"url":URL}
            assert req.headers["Authorization"]=="Bearer mock-search"
            content={"empty":"","blocked":"请先登录后查看","partial":"SOURCE_SENTINEL"+"长"*5000}.get(mode,"SOURCE_SENTINEL")
            return httpx.Response(200,json={"content":content})
        assert req.url.path.endswith("/chat/completions")
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        assert config(c,fetch_enabled=mode!="off").status_code==200
        path="/api/v1/conversations/"+cid
        policy=c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True,"public_search":True,"public_pages":mode!="unchecked"}).json()
        body=payload(c,model,content=TEXT,tool_mode="off",tool_confirm=False,lookup_revision=policy["revision"]+int(mode=="stale"))
        if mode=="full":
            body["page_url"]=URL
        result,_=run(c,cid,body)
        assert result["status"]=="completed",result
        assert "重开可接续" in calls[-1]["messages"][0]["content"]
        assert len(calls)==(1 if mode in ("unchecked","stale","off") else 2)
        assert ("SOURCE_SENTINEL" in str(calls[-1]))==(mode in ("full","partial"))
        lookup=result["turn_metrics"][0]["lookup"]
        if mode=="unchecked":
            assert lookup["code"]=="PAGE_GRANT"
        else:
            assert lookup["kind"]=="page"
            assert lookup["status"]==("skipped" if mode in ("off","stale") else "failed" if mode in ("empty","blocked") else "completed")
        if mode in ("full","partial"):
            preview=c.get("/api/v1/info/page-preview/"+lookup["preview"])
            assert preview.json()["text"].startswith("SOURCE_SENTINEL")
            assert preview.headers["cache-control"]=="no-store"
            assert lookup["received"]>=lookup["supplied"]>0
        if mode=="empty":
            assert lookup["code"]=="PAGE_EMPTY"
        if mode=="blocked":
            assert lookup["code"]=="PAGE_RESTRICTED"
        messages=c.get(path+"/messages").text
        assert "SOURCE_SENTINEL" not in messages
        if lookup.get("preview"):
            assert lookup["preview"] in messages
        assert c.post(path+"/messages",json=body).json()["run_id"]==result["id"]
        assert len(calls)==(1 if mode in ("unchecked","stale","off") else 2)
        if mode=="full":
            for text,revision,code in [
                ("继续读 "+URL,policy["revision"],None),
                (URL+"?token=private",policy["revision"],"INVALID_ARGUMENT"),
                (URL+" "+URL,policy["revision"],"INVALID_ARGUMENT"),
                (URL,None,"PAGE_OFF"),
            ]:
                before=len(calls)
                again,_=run(c,cid,payload(c,model,content=text,tool_mode="off",tool_confirm=False,lookup_revision=revision))
                info=again["turn_metrics"][0]["lookup"]
                assert info.get("code")==code and info["kind"]=="page"
                assert len(calls)-before==(1 if code else 2)
