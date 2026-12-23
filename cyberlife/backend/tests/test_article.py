import json
import pytest
import httpx
from cyberlife.article import split_article
from test_model_tools import client,setup,config,payload,run,stream,chunk,usage

URL="https://www.zhihu.com/question/343772291/answer/2114556995261023431"


def test_lossless():
    for body in ["甲"*11235,("第一段🌏。\n"*5000)+"结尾"]:
        parts,tail,limit=split_article(body,30747,32768)
        assert "".join(parts)+tail==body
        assert len(tail.encode())+len(parts)*(limit+32)<=30747
        assert len(parts)<=5 and all(len(p.encode())<=30000 for p in parts)
    assert not split_article("中"*40000,7000,8192)


@pytest.mark.parametrize("case",["full","multiple","short","old","failed","unknown","budget"])
def test_article(tmp_path,monkeypatch,case):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    body="首"+"文"*(30000 if case=="multiple" else 100 if case=="short" else 11233)+"尾"
    calls=[]
    def handler(req):
        if req.url.path.endswith("/tools/fetch"):
            return httpx.Response(200,json={"content":body})
        data=json.loads(req.content)
        msg=data["messages"][-1]["content"]
        calls.append(msg)
        if URL not in msg:
            assert "PRIVATE_ROLE_FIXTURE" not in str(data) and "私聊" not in str(data)
            if case=="failed":return httpx.Response(500)
            return stream(chunk({"content":"首段笔记"}),chunk({},"stop"),*(() if case=="unknown" else (usage(35,7),)))
        return stream(chunk({"content":"回答"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        config(c)
        if case=="budget":
            assert c.patch("/api/v1/token-budget",json=dict(enabled=True,daily_limit=33000,monthly_limit=300000,expected_revision=0)).status_code==200
        if case=="multiple":
            assert c.patch("/api/v1/token-budget",json=dict(enabled=True,daily_limit=200000,monthly_limit=300000,expected_revision=0)).status_code==200
        root="/api/v1/conversations/"+cid
        policy=c.patch(root+"/info-policy",json=dict(mode="auto",expected_revision=0,confirm=True,
            public_search=True,public_pages=True,fallback=True,share_title=True,split_read=case!="old")).json()
        assert policy["split_read"]==(case!="old")
        data=payload(c,model,content="私聊 "+URL,tool_mode="off",tool_confirm=False,lookup_revision=policy["revision"])
        result,events=run(c,cid,data)
        assert result["status"]=="completed",result
        t=result["turn_metrics"][0]
        lookup=t["lookup"]
        assert "首段笔记" not in events+c.get(root+"/messages").text
        if case=="budget":
            assert "预算" in lookup["split_skip"]
        if case in ("short","old","failed","budget"):
            assert len(calls)==(2 if case=="failed" else 1)
            assert bool(lookup["cut_reason"])==(case!="short")
        else:
            assert lookup["supplied"]==len(body) and lookup["sections"]==len(calls)>1
            assert "首段笔记" in calls[-1] and "尾" in calls[-1]
            assert "".join(calls[:-1])+calls[-1].split("末段原文：\n")[-1]==body
            assert "integrate" in events
            if case=="unknown":assert t["input_tokens"] is None
            else:assert t["input_tokens"]==35*len(calls)
        assert c.post(root+"/messages",json=data).json()["run_id"]==result["id"]
