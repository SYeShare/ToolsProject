import json
from uuid import uuid4
import httpx
import pytest
from test_gateway import client,draft,sse
from test_provider_compatibility import auth

QUESTION="Qt latest public release"
def setup(c,native=False):
    auth(c)
    cfg=draft(model_name="deepseek-flash" if native else "fake-model",base_url="https://api.deepseek.com/v1" if native else "https://provider.example.com/v1")
    model=c.post("/api/v1/models",json=cfg).json()
    model=c.patch("/api/v1/models/"+model["id"],json={"expected_revision":1,"config":{**cfg,"enabled":True}}).json()
    role=c.post("/api/v1/characters",json={"name":"角色","persona":"PRIVATE_ROLE_FIXTURE","model_profile_id":model["id"]}).json()
    cid=c.post("/api/v1/conversations",json={"title":"test","member_ids":[role["id"]]}).json()["id"]
    return model,cid

def config(c,**kwargs):
    status=c.get("/api/v1/info/status").json()
    return c.patch("/api/v1/info/config",json={"provider":"deepseek","daily_search_limit":5,"daily_weather_limit":20,"daily_native_limit":2,"fetch_enabled":True,"expected_revision":status["revision"],"confirm":True,**kwargs})

def payload(c,model,**kwargs):
    return {"client_message_id":str(uuid4()),"content":QUESTION,"approved_model_id":model["id"],"approved_model_revision":model["revision"],"tool_mode":"universal","tool_confirm":True,"tool_revision":c.get("/api/v1/info/status").json()["revision"],**kwargs}

def run(c,cid,body):
    r=c.post("/api/v1/conversations/"+cid+"/messages",json=body)
    assert r.status_code==202,r.text
    rid=r.json()["run_id"]
    events=c.get("/api/v1/runs/"+rid+"/events").text
    return c.get("/api/v1/runs/"+rid).json(),events

def stream(*chunks):
    return httpx.Response(200,headers={"Content-Type":"text/event-stream"},text=sse(*chunks,"[DONE]"))

def chunk(delta,reason=None):
    return {"choices":[{"index":0,"delta":delta,"finish_reason":reason}]}

def usage(a,b,**kwargs):
    return {"choices":[],"usage":{"prompt_tokens":a,"completion_tokens":b,**kwargs}}

def function_call(query=QUESTION):
    return stream(chunk({"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"web_search","arguments":'{"query":'}}]}),chunk({"tool_calls":[{"index":0,"function":{"arguments":json.dumps(query)+"}"}}]}),chunk({},"tool_calls"),usage(20,3))

def test_universal_two_requests_usage_and_privacy(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        data=json.loads(req.content)
        if req.url.path.endswith("/tools/search"):
            assert data["query"]==QUESTION and req.headers["Authorization"]=="Bearer mock-search"
            return httpx.Response(200,json={"results":[{"title":"Release","url":"https://example.com/qt","snippet":"Public source"}]})
        assert req.headers["Authorization"]=="Bearer mock-model"
        assert "PRIVATE_ROLE_FIXTURE" not in json.dumps(data)
        assert data["messages"][1]["content"]==QUESTION
        if len(calls)==1:
            assert data["tools"][0]["function"]["name"]=="web_search"
            return function_call()
        assert len(data["messages"])==4 and "tools" not in data
        assert data["messages"][-1]["role"]=="tool" and data["messages"][-1]["tool_call_id"]=="call_1"
        assert "Public source" in data["messages"][-1]["content"]
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c)
        assert config(c).status_code==200
        body=payload(c,model)
        result,events=run(c,cid,body)
        assert result["status"]=="completed",result
        assert "tool.progress" in events
        metric=result["turn_metrics"][0]
        assert metric["input_tokens"]==55 and metric["output_tokens"]==10
        assert metric["tool_summary"]["counts"]["tool_search"]==1
        assert metric["tool_summary"]["sources"][0]["url"]=="https://example.com/qt"
        assert c.get("/api/v1/info/status").json()["used"]["search"]==1
        assert c.get("/api/v1/info/requests").json()["items"][0]["cost_mills"]==5
        again=c.post("/api/v1/conversations/"+cid+"/messages",json=body)
        assert again.status_code==202 and again.json()["run_id"]==result["id"]
        assert c.post("/api/v1/conversations/"+cid+"/messages",json={**body,"tool_mode":"off"}).status_code==409
    assert len(calls)==3

def test_universal_reject_unapproved_query_no_search(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        return function_call("unapproved secret")
    with client(tmp_path,handler) as c:
        model,cid=setup(c)
        assert config(c).status_code==200
        for kwargs in ({"tool_confirm":False},{"tool_revision":0},{"content":"我的密码 12345678"}):
            assert c.post("/api/v1/conversations/"+cid+"/messages",json=payload(c,model,**kwargs)).status_code in (403,409)
        assert not calls
        result,_=run(c,cid,payload(c,model))
        assert result["status"]=="failed" and result["error_code"]=="TOOL_ARGUMENT_REJECTED"
        assert c.get("/api/v1/info/status").json()["used"]["search"]==0
        assert c.post("/api/v1/runs/"+result["id"]+"/retry",json={"client_request_id":str(uuid4())}).status_code==409
    assert len(calls)==1

def test_native_counts_citations_and_request_cap(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock")
    calls=[]
    def handler(req):
        calls.append(req)
        data=json.loads(req.content)
        assert req.url.host=="api.deepseek.com"
        assert data["tools"]==[{"type":"deepseek_web_search"}]
        assert data["thinking"]=={"type":"disabled"}
        assert "PRIVATE_ROLE_FIXTURE" not in json.dumps(data)
        event={"choices":[{"index":0,"delta":{},"finish_reason":None,"server_tool_event":{"type":"call_started","step":0,"call":{"id":"x"}}}]}
        end=chunk({"server_tool_calls":[{"index":0,"calls":[]}],"annotations":[{"type":"url_citation","url_citation":{"url":"https://example.com/release","title":"Official"}}]},"stop")
        return stream(event,chunk({"content":"Native answer"}),end,usage(100,10,server_tool_use={"tool_search":2,"tool_fetch":1}))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        assert c.post("/api/v1/conversations/"+cid+"/messages",json=payload(c,model,tool_mode="native")).status_code==403
        assert config(c,daily_native_limit=1).status_code==200
        result,events=run(c,cid,payload(c,model,tool_mode="auto"))
        assert result["status"]=="completed",result
        assert "tool.progress" in events
        summary=result["turn_metrics"][0]["tool_summary"]
        assert summary["mode"]=="native" and summary["counts"]["tool_search"]==2
        assert summary["counts"]["tool_fetch"]==1 and summary["sources"]==[{"url":"https://example.com/release","title":"Official"}]
        assert c.get("/api/v1/info/status").json()["native_used"]==1
        result,_=run(c,cid,payload(c,model,tool_mode="native"))
        assert result["status"]=="failed" and result["error_code"]=="BUDGET_EXCEEDED"
    assert len(calls)==1

def test_native_read_and_config_persistence(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock")
    calls=[]
    def handler(req):
        calls.append(req)
        data=json.loads(req.content)
        assert data["tools"]==[{"type":"deepseek_read_url"}]
        assert data["messages"][-1]["content"]=="https://example.com/"
        return stream(chunk({"content":"Page summary"}),chunk({},"stop"),usage(50,4,server_tool_use={"tool_fetch":1}))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        assert config(c).status_code==200
        assert config(c,expected_revision=0).status_code==409
        assert c.post("/api/v1/conversations/"+cid+"/messages",json=payload(c,model,tool_mode="native_read",content="https://127.0.0.1/")).status_code==400
        result,_=run(c,cid,payload(c,model,tool_mode="native_read",content="https://example.com/"))
        assert result["status"]=="completed",result
        assert result["turn_metrics"][0]["tool_summary"]["counts"]["tool_fetch"]==1
    with client(tmp_path,handler) as c:
        auth(c)
        status=c.get("/api/v1/info/status").json()
        assert status["provider"]=="deepseek" and status["native_limit"]==2 and status["native_used"]==1
    assert len(calls)==1


def test_preview_routes_without_external_requests(tmp_path):
    calls=[]
    with client(tmp_path,lambda req:calls.append(req)) as c:
        model,cid=setup(c,True)
        def preview(text,mode="auto"):
            return c.post("/api/v1/conversations/"+cid+"/tool-preview",json={"mode":mode,"text":text})
        for mode in ("auto","native","universal"):
            for text in ("测试","你好","今天好累","最近过得怎么样？"):
                assert preview(text,mode).json()=={"route":"chat"}
        assert preview("测试","native_read").status_code==400
        assert preview("搜索：我的密码").status_code==400
        assert config(c).status_code==200
        assert preview("最近有什么科技新闻？").json()["route"]=="native"
        assert preview("Qt public release","universal").json()["route"]=="universal"
        assert preview("https://example.com/a","native_read").json()["route"]=="native_read"
        assert preview("https://example.com/a?key=test","native_read").status_code==400
        assert not calls


@pytest.mark.parametrize("question,choose,search",[
    ("你可以到B站上看看最新的热度视频有哪些吗？",False,True),
    ("看下b站热门消息",False,True),("看看最新科技消息",False,True),("看下b站热门信息",False,True),
    ("你不是可以联网吗？",False,False),
    ("我今天有点累",False,False),("最近有什么电影推荐",True,True),
    ("最近有什么电影推荐",True,False),("搜索：Qt 版本",False,True)])
def test_role_lookup(tmp_path,monkeypatch,question,choose,search):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    calls=[]
    def handler(req):
        data=json.loads(req.content)
        calls.append(req.url.path)
        if req.url.path.endswith("/tools/search"):
            expected="B站上看看最新的热度视频" if "B站" in question else question
            expected={"看下b站热门消息":"b站热门消息","看看最新科技消息":"最新科技消息","看下b站热门信息":"b站热门信息"}.get(question,expected)
            assert data["query"] in (expected,"Qt 版本")
            assert "PRIVATE_ROLE_FIXTURE" not in str(data)
            return httpx.Response(200,json={"results":[{"title":"Release","url":"https://example.com/qt","snippet":"Public source"}]})
        assert "PRIVATE_ROLE_FIXTURE" in str(data["messages"])
        assert ("tools" in data)==(choose and len(calls)==1)
        if choose and search and len(calls)==1:
            return function_call("PRIVATE_ROLE_FIXTURE")
        if search:
            assert "不是用户粘贴" in data["messages"][0]["content"]
        if question=="你不是可以联网吗？":
            assert "可按需搜索公开网页" in data["messages"][0]["content"]
        assert ("Public source" in str(data))==search
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        assert config(c).status_code==200
        path="/api/v1/conversations/"+cid
        policy=c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True,"public_search":True}).json()
        body=payload(c,model,content=question,tool_mode="off",tool_confirm=False,lookup_revision=policy["revision"])
        result,events=run(c,cid,body)
        assert result["status"]=="completed",result
        assert len(calls)==1+int(search)+int(search and choose)
        assert ("tool.progress" in events)==search
        assert "Public source" not in c.get(path+"/messages").text


@pytest.mark.parametrize("available",[True,False])
def test_lookup_memory_and_failure(tmp_path,monkeypatch,available):
    from test_memory_policy import grant
    from test_context import add_memory
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    calls=[]
    def handler(req):
        data=json.loads(req.content)
        calls.append(data)
        if req.url.path.endswith("/tools/search"):
            assert "SENTINEL" not in str(data) and data["query"]=="科幻电影推荐"
            if not available:
                return httpx.Response(503)
            return httpx.Response(200,json={"results":[{"title":"Release","url":"https://example.com/film","snippet":"Public source"}]})
        assert "SENTINEL" in data["messages"][0]["content"]
        assert ("Public source" if available else "未能获取实时资料") in str(data)
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(30,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c)
        assert config(c).status_code==200
        add_memory(c,cid,"科幻电影 SENTINEL")
        grant(c,cid)
        path="/api/v1/conversations/"+cid
        p=c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True,"public_search":True}).json()
        body={"client_message_id":str(uuid4()),"content":"科幻电影推荐","auto_context":True,"lookup_revision":p["revision"]}
        result,_=run(c,cid,body)
        assert result["status"]=="completed" and result["context_memory_count"]==1,result
        assert len(calls)==2


def test_budget_switch_persistence_and_conflict(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    def handler(req):
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    path="/api/v1/token-budget"
    limits=dict(enabled=True,daily_limit=10,monthly_limit=200,expected_revision=0)
    with client(tmp_path,handler) as c:
        model,cid=setup(c)
        assert c.patch(path,json={**limits,"daily_limit":0}).status_code in (400,422)
        assert c.patch(path,json=limits).json()["daily_limit"]==10
        assert c.patch(path,json=limits).status_code==409
        def send():
            return run(c,cid,payload(c,model,tool_mode="off",tool_confirm=False))[0]
        assert send()["error_code"]=="BUDGET_EXCEEDED"
        assert c.patch(path,json={**limits,"enabled":False,"expected_revision":1}).status_code==200
        assert send()["status"]=="completed"
    with client(tmp_path,handler) as c:
        auth(c)
        current=c.get("/api/v1/usage").json()
        assert current["token_budget_enabled"] is False and current["daily_limit"]==10
        assert current["global_daily_reserved"]>0
        assert c.patch(path,json={**limits,"expected_revision":2}).json()["token_budget_enabled"]


@pytest.mark.parametrize("scenario",["success","ambiguous","skipped","trim","unknown","quota"])
def test_shanghai_lookup_result(tmp_path,monkeypatch,scenario):
    from test_info_network import weather_response
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        if req.url.host=="geocoding-api.open-meteo.com":
            assert req.url.params["name"]=="上海"
            if scenario=="unknown":
                return httpx.Response(200,json={"results":[]})
            place={"name":"上海市","latitude":31.2,"longitude":121.5}
            return httpx.Response(200,json={"results":[place,{**place,"name":"上海","latitude":32 if scenario=="ambiguous" else 31.2}]})
        if req.url.host=="api.open-meteo.com":
            return weather_response()
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c)
        path="/api/v1/conversations/"+cid
        p=c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":0,"confirm":True,"public_search":True}).json()
        if scenario=="quota":
            assert config(c,provider="brave",daily_weather_limit=0).status_code==200
            p=c.patch(path+"/info-policy",json={"mode":"auto","expected_revision":p["revision"],"confirm":True,"public_search":True}).json()
        if scenario=="trim":
            run(c,cid,payload(c,model,content="前文"*1000,tool_mode="off",tool_confirm=False))
            assert c.patch("/api/v1/token-budget",json=dict(enabled=True,daily_limit=6000,monthly_limit=100000,expected_revision=0)).status_code==200
        if scenario=="skipped":
            c.patch(path+"/info-policy",json={"mode":"off","expected_revision":p["revision"],"confirm":True})
        body=payload(c,model,content="上海今天天气怎么样？",tool_mode="off",tool_confirm=False,lookup_revision=p["revision"])
        result,_=run(c,cid,body)
        assert result["status"]=="completed",result
        info=result["turn_metrics"][0]["lookup"]
        if scenario=="ambiguous":
            assert info["code"]=="INFO_LOCATION_AMBIGUOUS"
        elif scenario=="unknown":
            assert info["code"]=="INFO_CITY_NOT_FOUND"
        elif scenario=="quota":
            assert info["status"]=="failed" and info["code"]=="BUDGET_EXCEEDED"
        elif scenario=="skipped":
            assert info["status"]=="skipped" and len(calls)==1
        else:
            assert info=={"status":"completed","kind":"weather","source":"Open-Meteo"}
        assert info["status"] in c.get(path+"/messages").text


@pytest.mark.parametrize("mode",["active","revoked","renewed","offline"])
def test_budget_retry_respects_original_network_scope(tmp_path,monkeypatch,mode):
    from test_info_network import weather_response
    from test_group import finish
    from test_memory_policy import grant
    from test_context import add_memory
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    hosts=[]
    def handler(req):
        hosts.append(req.url.host)
        if req.url.host=="geocoding-api.open-meteo.com":
            assert req.url.params["name"]=="上海"
            return httpx.Response(200,json={"results":[{"name":"上海","latitude":31.2,"longitude":121.5}]})
        if req.url.host=="api.open-meteo.com":
            return weather_response()
        assert "PRIVATE_ROLE_FIXTURE" in str(json.loads(req.content))
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c)
        add_memory(c,cid,"上海天气 出门带伞")
        grant(c,cid)
        path="/api/v1/conversations/"+cid
        def policy(revision,on):
            r=c.patch(path+"/info-policy",json=dict(mode="auto" if on else "off",expected_revision=revision,confirm=True,public_search=on))
            assert r.status_code==200,r.text
            return r.json()["revision"]
        rev=policy(0,True)
        def budget(n,revision):
            r=c.patch("/api/v1/token-budget",json=dict(enabled=True,daily_limit=n,monthly_limit=100000,expected_revision=revision))
            assert r.status_code==200
        budget(1,0)
        body=dict(content="上海今天天气怎么样？",auto_context=True,client_message_id=str(uuid4()))
        if mode!="offline":
            body["lookup_revision"]=rev
        failed,_=run(c,cid,body)
        assert failed["error_code"]=="BUDGET_EXCEEDED" and not hosts
        if mode in ("revoked","renewed"):
            rev=policy(rev,False)
            if mode=="renewed":
                policy(rev,True)
        budget(50000,1)
        url="/api/v1/runs/"+failed["id"]+"/retry"
        retry=dict(client_request_id=str(uuid4()),auto_context=True)
        done,_=finish(c,c.post(url,json=retry))
        assert done["status"]=="completed",done
        assert done["trigger_message_id"]==failed["trigger_message_id"]
        assert c.post(url,json=retry).json()["run_id"]==done["id"]
        assert len(hosts)==(3 if mode=="active" else 1)
        assert bool(done["turn_metrics"][0]["lookup"])==(mode=="active")


def test_deepseek_model_reference_and_general_weather(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-authorized-model")
    monkeypatch.delenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY",raising=False)
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        assert req.url.host=="api.deepseek.com"
        assert req.headers["Authorization"]=="Bearer mock-authorized-model"
        data=json.loads(req.content)
        if req.url.path=="/v1/tools/search":
            assert data["query"]=="苏州 今日天气" and "PRIVATE_ROLE_FIXTURE" not in str(data)
            return httpx.Response(200,json={"results":[{"title":"Weather","url":"https://example.com/sz","summary":"Public forecast"}]})
        assert "Public forecast" in str(data) and "PRIVATE_ROLE_FIXTURE" in str(data)
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        ref=dict(id=model["id"],revision=model["revision"])
        assert config(c,search_model={**ref,"revision":ref["revision"]+1}).status_code==409
        res=config(c,search_model=ref)
        assert res.status_code==200,res.text
        assert res.json()["search_model"]==ref and "mock-authorized-model" not in res.text
        assert "mock-authorized-model" not in (tmp_path/"deepseek-search-model.json").read_text()
        path="/api/v1/conversations/"+cid
        p=c.patch(path+"/info-policy",json=dict(mode="auto",expected_revision=0,confirm=True,public_search=True)).json()
        result,_=run(c,cid,payload(c,model,content="苏州今天的天气怎么样",tool_mode="off",tool_confirm=False,lookup_revision=p["revision"]))
        assert result["status"]=="completed",result
        assert result["turn_metrics"][0]["lookup"]["kind"]=="search"
        assert calls==["/v1/tools/search","/v1/chat/completions"]
    with client(tmp_path,handler) as c:
        auth(c)
        assert c.get("/api/v1/info/status").json()["search_model"]==ref
        assert config(c,search_model=None).is_success
        assert not (tmp_path/"deepseek-search-model.json").exists()


def test_no_search_key_reuse_for_custom_endpoint(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-custom")
    with client(tmp_path,lambda req:pytest.fail("unexpected outbound request")) as c:
        model,_=setup(c)
        assert config(c,search_model={"id":model["id"],"revision":model["revision"]}).status_code==409
        assert not (tmp_path/"deepseek-search-model.json").exists()


def test_follow_role_isolated_rebind_and_group_first_speaker(tmp_path,monkeypatch):
    from test_group import create
    from test_group_gateway import preview
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    monkeypatch.setenv("CYBERLIFE_API_KEY_SECOND","mock-b")
    monkeypatch.delenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY",raising=False)
    searches=[]
    def handler(req):
        if req.url.path=="/v1/tools/search":
            assert req.url.host=="api.deepseek.com"
            searches.append(req.headers["Authorization"])
            return httpx.Response(200,json={"results":[{"title":"Test","url":"https://example.com","snippet":"Public"}]})
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        first,cid=setup(c,True)
        assert c.get("/api/v1/info/status").json()["follow_role"]
        assert config(c,provider="auto",daily_search_limit=10,fetch_enabled=False).json()["follow_role"]
        data=draft(label="Second",model_name="deepseek-pro",base_url="https://api.deepseek.com",secret_ref="CYBERLIFE_API_KEY_SECOND")
        mid=c.post("/api/v1/models",json=data).json()["id"]
        second=c.patch("/api/v1/models/"+mid,json={"expected_revision":1,"config":{**data,"enabled":True}}).json()
        a=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        b=c.post("/api/v1/characters",json={"name":"B","model_profile_id":mid}).json()["id"]
        other=create(c,[b],"private")["id"]
        def enable(conv):
            path="/api/v1/conversations/"+conv
            return c.patch(path+"/info-policy",json=dict(mode="auto",expected_revision=0,confirm=True,public_search=True)).json()["revision"]
        one,two=enable(cid),enable(other)
        # Keep both previews outstanding and consume them in reverse order.
        paths=["/api/v1/conversations/"+x for x in (cid,other)]
        query={"text":"搜索：公开资料"}
        pending=[c.post(path+"/info-preview",json=query).json() for path in paths]
        for i in (1,0):
            assert pending[i]["plan"]["provider"]=="deepseek"
            r=c.post(paths[i]+"/info-execute",json={**query,"approval_token":pending[i]["approval_token"],"expected_provider":"deepseek"})
            assert r.status_code==200,r.text
        assert searches==["Bearer mock-b","Bearer mock-a"]
        searches.clear()
        def ask(conv,m,rev):
            result,_=run(c,conv,payload(c,m,content="搜索：公开资料",tool_mode="off",tool_confirm=False,lookup_revision=rev))
            assert result["status"]=="completed",result
            assert result["turn_metrics"][0]["lookup"]["source"]=="DeepSeek Search"
        ask(cid,first,one)
        ask(other,second,two)
        ask(cid,first,one)
        group=create(c,[a,b])["id"]
        rev=enable(group)
        body=dict(content="搜索：公开资料",client_message_id=str(uuid4()),mention_ids=[b],max_turns=2)
        body["group_approval"]=preview(c,group,body)["approval_token"]
        body["lookup_revision"]=rev
        assert run(c,group,body)[0]["status"]=="completed"
        assert c.patch("/api/v1/characters/"+a,json={"expected_revision":1,"changed_fields":{"model_profile_id":mid}}).status_code==200
        ask(cid,second,one)
        assert searches==["Bearer mock-a","Bearer mock-b","Bearer mock-a","Bearer mock-b","Bearer mock-b"]
        assert not (tmp_path/"deepseek-search-model.json").exists()


def test_fixed_search_and_off_override_role(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-chat")
    monkeypatch.setenv("CYBERLIFE_SEARCH_BRAVE_KEY","mock-brave")
    calls=[]
    def handler(req):
        calls.append(req.url.host)
        if req.url.host=="api.search.brave.com":
            assert req.headers["X-Subscription-Token"]=="mock-brave" and "authorization" not in req.headers
            return httpx.Response(200,json={"web":{"results":[{"title":"Result","url":"https://example.com"}]}})
        return stream(chunk({"content":"Answer"}),chunk({},"stop"),usage(35,7))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        path="/api/v1/conversations/"+cid
        for rev,provider in enumerate(["brave","off","auto"]):
            r=config(c,provider=provider,fetch_enabled=False)
            assert r.json()["follow_role"]==(provider=="auto"),r.text
            policy=c.patch(path+"/info-policy",json=dict(mode="auto",expected_revision=rev,confirm=True,public_search=True)).json()
            result,_=run(c,cid,payload(c,model,content="搜索：公开新闻",tool_mode="off",tool_confirm=False,lookup_revision=policy["revision"]))
            assert result["status"]=="completed"
        assert calls==["api.search.brave.com","api.deepseek.com","api.deepseek.com","api.deepseek.com","api.deepseek.com"]
