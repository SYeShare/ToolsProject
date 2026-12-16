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
            assert data["query"] in (question,"Qt 版本")
            assert "PRIVATE_ROLE_FIXTURE" not in str(data)
            return httpx.Response(200,json={"results":[{"title":"Release","url":"https://example.com/qt","snippet":"Public source"}]})
        assert "PRIVATE_ROLE_FIXTURE" in str(data["messages"])
        assert ("tools" in data)==(choose and len(calls)==1)
        if choose and search and len(calls)==1:
            return function_call("PRIVATE_ROLE_FIXTURE")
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
