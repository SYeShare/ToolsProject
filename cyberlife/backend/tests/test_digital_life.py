from datetime import datetime, timedelta, timezone
from test_gateway import client
from cyberlife.storage import MOCK


def role(c,name):
    c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
    rid=c.post("/api/v1/characters",json={"name":name,"model_profile_id":MOCK}).json()["id"]
    return "/api/v1/characters/"+rid+"/digital-life"


def test_life_profiles_and_review(tmp_path):
    with client(tmp_path,None) as c:
        a,b=role(c,"A"),role(c,"B")
        profile=c.get(a).json()["profile"]
        assert not profile["enabled"]
        assert c.post(a+"?run=true",json=profile).status_code==400
        first=c.post(a+"?run=true",json={**profile,"interests":["科技"],"exclude":["手机"]}).json()
        assert [i["id"] for i in first["items"]]==["robot"]
        assert c.post(a,json=profile).status_code==409
        second=c.post(b+"?run=true",json={**profile,"interests":["摄影"]}).json()
        assert [i["id"] for i in second["items"]]==["night","camera"]
        assert c.post(a+"/night/saved?revision=1",json={}).status_code==409
        assert c.post(a+"/robot/saved?revision=1",json={}).status_code==200
        assert c.post(b+"/night/ignored?revision=1",json={}).status_code==200
        assert [x["item"]["id"] for x in c.get("/api/v1/digital-life/inbox").json()]==["camera"]
        assert c.post(a+"?run=true",json=c.get(a).json()["profile"]).json()["added"]==0
    with client(tmp_path,None) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert c.get(a).json()["items"][0]["status"]=="saved"
        assert c.post(b+"?run=true",json=c.get(b).json()["profile"]).json()["added"]==0


def test_life_ticks_and_stop(tmp_path):
    with client(tmp_path,None) as c:
        a=role(c,"A")
        when=datetime(2030,1,1,8,35,tzinfo=timezone.utc)
        life=c.app.state.chat.life
        c.post(a,json=dict(enabled=True,clock=when.astimezone().strftime("%H:%M"),interests=["电影"]))
        c.portal.call(life.tick,when-timedelta(minutes=1))
        assert not c.get(a).json()["items"]
        c.portal.call(life.tick,when)
        c.portal.call(life.tick,when)
        view=c.get(a).json()
        assert view["profile"]["revision"]==2 and len(view["items"])==1
        assert c.post(a,json={**view["profile"],"enabled":False}).status_code==200
        c.portal.call(life.tick,when+timedelta(days=1))
        assert c.get(a).json()["profile"]["revision"]==3


def test_life_pause_and_bad_state(tmp_path):
    with client(tmp_path,None) as c:
        a=role(c,"A")
        c.portal.call(setattr,c.app.state.chat,"paused",True)
        assert c.post(a+"?run=true",json={"interests":["科技"]}).status_code==409
        assert c.get(a).json()["profile"]["revision"]==0
        path=c.app.state.chat.life.path
    path.write_bytes(b"broken")
    with client(tmp_path,None) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert c.get(a).status_code==503
        assert c.post(a,json={"interests":["摄影"]}).status_code==503
        assert path.read_bytes()==b"broken"
        assert c.get("/api/v1/characters").status_code==200


def test_video_search_isolation_cache_and_review(tmp_path,monkeypatch):
    import json,httpx
    from test_model_tools import setup,config
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        assert req.headers["Authorization"]=="Bearer mock-a"
        assert json.loads(req.content)["query"]=="site:www.bilibili.com/video/ 科技 近期热门视频"
        return httpx.Response(200,json={"results":[
            {"title":"机器人","url":"https://www.bilibili.com/video/BV1xH3Ez3EVo/?tracking=1"},
            {"title":"科技","url":"https://m.bilibili.com/video/BV1xH3Ez3EVo"},
            {"title":"手机科技","url":"https://www.bilibili.com/video/BV1xH3Ez3EVa"},
            {"title":"科技","url":"https://www.bilibili.com.evil.example/video/BV1xH3Ez3EVb"},
            {"title":"无关结果","url":"https://www.bilibili.com/video/BV1xH3Ez3EVc"}]})
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        assert config(c,provider="auto").status_code==200
        rid=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        other=c.post("/api/v1/characters",json={"name":"B","model_profile_id":model["id"]}).json()["id"]
        a="/api/v1/characters/"+rid+"/digital-life"
        b="/api/v1/characters/"+other+"/digital-life"
        profile=dict(topic="科技",interests=["科技","私人兴趣"],exclude=["手机"])
        assert c.post(a+"?run=true",json={**profile,"topic":"私人兴趣"}).status_code==400
        v=c.post(a+"?run=true",json=profile).json()
        assert v["added"]==1 and v["items"][0]["url"]=="https://www.bilibili.com/video/BV1xH3Ez3EVo/"
        other_view=c.post(b+"?run=true",json={**profile,"interests":["科技","手机"],"exclude":[]}).json()
        assert other_view["added"]==2 and other_view["items"][0]["title"]=="手机科技"
        assert c.post(a+"?run=true",json=v["profile"]).json()["added"]==0
        assert c.post(a+"/BV1xH3Ez3EVo/saved?revision=2",json={}).status_code==200
        assert len(c.get("/api/v1/digital-life/inbox").json())==2
        assert calls==["/v1/tools/search"]


def test_legacy_profiles_stay_offline(tmp_path):
    import json
    with client(tmp_path,None) as c:
        a=role(c,"A")
        rid=a.split("/")[-2]
    legacy=tmp_path/"digital-life-v1.json"
    legacy.write_text(json.dumps({"version":1,"profiles":{rid:{"interests":["游戏"],"revision":3}}}))
    with client(tmp_path,None) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        p=c.get(a).json()["profile"]
        assert p["topic"]=="" and p["revision"]==3
        assert c.post(a+"?run=true",json=p).json()["added"]==1
        assert legacy.exists() and (tmp_path/"digital-life-v2.json").exists()


def test_scheduled_search_checks_scope_and_day(tmp_path,monkeypatch):
    import httpx
    from test_model_tools import setup,config
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,json={"results":[]})
    with client(tmp_path,handler) as c:
        _,cid=setup(c,True)
        assert config(c,provider="auto").status_code==200
        rid=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        a="/api/v1/characters/"+rid+"/digital-life"
        when=datetime.now(timezone.utc)+timedelta(minutes=10)
        life=c.app.state.chat.life
        async def tick(t):
            life.tick(t)
            if life.worker:
                await life.worker
        profile=dict(topic="电影",interests=["电影"],enabled=True,clock=when.astimezone().strftime("%H:%M"))
        assert c.post(a,json=profile).status_code==200
        assert not calls
        c.portal.call(tick,when)
        c.portal.call(tick,when)
        assert "未找到" in c.get(a).json()["notice"]
        assert config(c,provider="off").status_code==200
        c.portal.call(tick,when+timedelta(days=1))
        assert c.get(a).json()["profile"]["enabled"] is False
        assert calls==["/v1/tools/search"]


def test_life_judge_one_batch(tmp_path,monkeypatch):
    import json
    from test_model_tools import setup,stream,chunk,usage
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    calls=[]
    def handler(req):
        body=json.loads(req.content)
        calls.append(req.url.path)
        assert len(body["messages"])==2 and "tools" not in body
        assert "PRIVATE_ROLE_FIXTURE" in str(body)
        assert "secret-interest" not in str(body)
        assert len(json.loads(body["messages"][1]["content"]))==2
        return stream(chunk({"content":json.dumps(dict(pick=1,thought="我想知道它怎么保持平衡。"),ensure_ascii=False)}),chunk({},"stop"),usage(100,20))
    with client(tmp_path,handler) as c:
        _,cid=setup(c,True)
        rid=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        a="/api/v1/characters/"+rid+"/digital-life"
        v=c.post(a+"?run=true",json=dict(interests=["科技","secret-interest"])).json()
        def payload(v):
            return dict(revision=v["profile"]["revision"],scope=v["judge_scope"])
        old=payload(v)
        assert c.post(a+"/judge",json={**old,"scope":"wrong"}).status_code==409
        r=c.post(a+"/judge",json=old)
        assert r.status_code==200,r.text
        assert [i["opinion"] for i in r.json()["items"]]==["我想知道它怎么保持平衡。",""]
        assert c.post(a+"/judge",json=old).status_code==409
        assert c.post(a+"/judge",json=payload(r.json())).status_code==200
        assert len(calls)==1
        assert c.get("/api/v1/usage").json()["global_daily_reserved"]==120
        assert len(c.get("/api/v1/digital-life/inbox").json())==2
        assert not c.get("/api/v1/conversations/"+cid+"/messages").json()["items"]


def test_no_pick_and_bad_index():
    import pytest
    from cyberlife.life_judgment import parse_answer
    from cyberlife.service import Problem
    assert parse_answer('{"pick":0,"thought":""}',3)==(0,"")
    for raw in ('{"pick":4,"thought":"bad"}','{"pick":true,"thought":"bad"}','{"pick":1,"thought":"ok","send":true}'):
        with pytest.raises(Problem):
            parse_answer(raw,3)


def test_judge_budget_blocks_before_io(tmp_path,monkeypatch):
    from test_model_tools import setup
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    calls=[]
    with client(tmp_path,lambda req:calls.append(req)) as c:
        _,cid=setup(c,True)
        rid=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        a="/api/v1/characters/"+rid+"/digital-life"
        v=c.post(a+"?run=true",json=dict(interests=["科技"])).json()
        c.app.state.chat.billing.limits["daily_limit"]=1
        res=c.post(a+"/judge",json=dict(revision=v["profile"]["revision"],scope=v["judge_scope"]))
        assert res.status_code==429 and not calls
        assert c.get(a).json()["profile"]==v["profile"]


def test_saved_discovery_private_recall(tmp_path,monkeypatch):
    import httpx,json
    from test_model_tools import setup,config,stream,chunk,usage
    from test_group import create
    from test_context import preview,body
    from test_memory_policy import grant
    from test_model_tools import run
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/search"):
            return httpx.Response(200,json={"results":[{"title":"机器人测试","url":"https://www.bilibili.com/video/BV1xH3Ez3EVo/","snippet":"PRIVATE_RAW_SNIPPET"}]})
        output='{"pick":1,"thought":"我好奇它怎么保持平衡。"}'
        if len(calls)==3:
            system=json.loads(req.content)["messages"][0]["content"]
            assert "机器人测试" in system and "我好奇" in system and "PRIVATE_RAW_SNIPPET" not in system
            output="好奇它的平衡控制。"
        return stream(chunk({"content":output}),chunk({},"stop"),usage(80,20))
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        assert config(c,provider="auto").status_code==200
        rid=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        other=create(c,[rid],"private")["id"]
        another=c.post("/api/v1/characters",json={"name":"Other"}).json()["id"]
        wrong=create(c,[another],"private")["id"]
        a="/api/v1/characters/"+rid+"/digital-life"
        v=c.post(a+"?run=true",json=dict(topic="科技",interests=["科技"])).json()
        v=c.post(a+"/judge",json=dict(revision=v["profile"]["revision"],scope=v["judge_scope"])).json()
        key=a+"/BV1xH3Ez3EVo/"
        rev=v["profile"]["revision"]
        assert c.get(key+"memory?revision="+str(rev)).status_code==400
        res=c.post(key+"saved?revision="+str(rev),json={}).json()
        route=key+"memory?revision="+str(res["profile"]["revision"])
        details=c.get(route).json()
        assert {x["id"] for x in details["chats"]}=={cid,other}
        assert c.post(route+"&conversation_id="+wrong,json={}).status_code==409
        saved=c.post(route+"&conversation_id="+cid,json={})
        assert saved.status_code==200,saved.text
        assert c.post(route+"&conversation_id="+cid,json={}).status_code==409
        q=body(model,content="你最近有什么新发现？")
        assert "机器人测试" in preview(c,cid,q)["context_text"]
        assert "机器人测试" not in preview(c,other,q)["context_text"]
        assert "机器人测试" not in preview(c,cid,body(model,content="我喜欢什么？"))["context_text"]
        assert "机器人测试" in preview(c,cid,body(model,content="聊聊机器人"))["context_text"]
        grant(c,cid)
        result,_=run(c,cid,{"content":q["content"],"client_message_id":q["client_message_id"],"auto_context":True})
        assert result["status"]=="completed" and len(calls)==3


def test_scheduled_pick_only_fresh_once(tmp_path,monkeypatch):
    import httpx,json
    from test_model_tools import setup,config,stream,chunk,usage
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-a")
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/search"):
            return httpx.Response(200,json={"results":[{"title":"机器人","url":"https://www.bilibili.com/video/BV1xH3Ez3EVo/"}]})
        assert "机器人" in str(json.loads(req.content)) and "私人兴趣" not in str(json.loads(req.content))
        return stream(chunk({"content":'{"pick":1,"thought":"想知道它如何保持平衡。"}'}),chunk({},"stop"),usage(70,10))
    with client(tmp_path,handler) as c:
        _,cid=setup(c,True)
        assert config(c,provider="auto").status_code==200
        rid=c.get("/api/v1/conversations/"+cid).json()["member_ids"][0]
        a="/api/v1/characters/"+rid+"/digital-life"
        when=datetime.now(timezone.utc)+timedelta(minutes=10)
        life=c.app.state.chat.life
        async def tick(t):
            life.tick(t)
            if life.worker:
                await life.worker
        v=c.get(a).json()
        assert not v["profile"]["auto_judge"]
        p=dict(topic="科技",interests=["科技","私人兴趣"],enabled=True,auto_judge=True,clock=when.astimezone().strftime("%H:%M"))
        assert c.post(a,json=p).status_code==409
        assert c.post(a,json={**p,"judge_binding":v["judge_scope"]}).status_code==200
        assert not calls
        c.portal.call(tick,when)
        item=c.get(a).json()["items"][0]
        assert item["opinion"]=="想知道它如何保持平衡。" and item["status"]=="pending"
        c.portal.call(tick,when+timedelta(days=1))
        assert calls==["/v1/tools/search","/v1/chat/completions"]
