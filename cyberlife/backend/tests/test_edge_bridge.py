import hashlib
import hmac
import json
import time
from uuid import uuid4

import httpx
from test_model_tools import client,setup,config,payload,stream,chunk,usage

ROOT="/api/v1/edge/"
ORIGIN="chrome-extension://"+"a"*32
URL="https://www.zhihu.com/question/12345678/answer/87654321"


def send(c,data,key="",origin=ORIGIN):
    raw=json.dumps(data).encode()
    headers={"origin":origin,"host":"127.0.0.1:8765","content-type":"application/json",
             "sec-fetch-site":"cross-site","x-edge-proof":hmac.new(key.encode(),raw,hashlib.sha256).hexdigest()}
    request=c.build_request("POST",ROOT+"bridge",content=raw,headers=headers)
    request.headers.pop("x-session-token",None)
    return c.send(request)


def message(action="poll",**fields):
    return dict(nonce=str(uuid4()),time=int(time.time()),action=action,**fields)


def pair(c):
    code=c.post(ROOT+"pair",json={}).json()["code"]
    data={"action":"pair","code":code}
    assert send(c,data,origin="https://example.com").status_code==403
    assert send(c,{**data,"code":"invalid"}).status_code==403
    key=send(c,data).json()["key"]
    assert send(c,data).status_code==403
    assert key not in c.get(ROOT+"status").text
    return key


def test_reconnect(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    def handler(req):
        if req.url.path.endswith("/chat/completions"):
            assert "PAIRED_ANSWER" in req.content.decode()
            return stream(chunk({"content":"ok"}),chunk({},"stop"),usage(35,7))
        return httpx.Response(404)
    with client(tmp_path,handler) as c:
        setup(c,True)
        key=pair(c)
    with client(tmp_path,handler) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        status=lambda:c.get(ROOT+"status").json()
        assert status()["paired"] and not status()["online"]
        poll=message()
        assert send(c,poll,"wrong").status_code==403
        assert send(c,poll,key,ORIGIN.replace("aaa","bbb")).status_code==403
        assert send(c,{**poll,"time":0},key).status_code==403
        assert send(c,poll,key).status_code==200
        assert status()["online"]
        assert send(c,poll,key).status_code==403
        assert c.post(ROOT+"revoke",json={}).status_code==200
        assert not status()["paired"] and not status()["online"]
        assert send(c,message(),key).status_code==403


def test_paired_read(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","mock-model")
    monkeypatch.setenv("CYBERLIFE_SEARCH_DEEPSEEK_KEY","mock-search")
    def handler(req):
        if req.url.path.endswith("/chat/completions"):
            assert "PAIRED_ANSWER" in req.content.decode()
            return stream(chunk({"content":"ok"}),chunk({},"stop"),usage(35,7))
        return httpx.Response(404)
    with client(tmp_path,handler) as c:
        model,cid=setup(c,True)
        config(c)
        key=pair(c)
        assert send(c,message(),key).status_code==200
        root="/api/v1/conversations/"+cid
        p=c.patch(root+"/info-policy",json=dict(mode="auto",expected_revision=0,
            confirm=True,public_search=True,public_pages=True,fallback=True,share_title=True)).json()
        body=payload(c,model,content="私聊 "+URL,tool_mode="off",tool_confirm=False,
                     lookup_revision=p["revision"],edge_read=True)
        rid=c.post(root+"/messages",json=body).json()["run_id"]
        run="/api/v1/runs/"+rid
        poll=message()
        reply=send(c,poll,key).json()
        assert hmac.digest(key.encode(),reply["message"].encode(),"sha256").hex()==reply["proof"]
        job=json.loads(reply["message"])
        assert job["nonce"]==poll["nonce"] and job["id"]==rid and job["url"]==URL
        assert c.post(run+"/edge-read",json={"action":"claim"}).status_code==409
        result=dict(action="result",ticket=job["ticket"],url=URL,text="PAIRED_ANSWER"*40)
        assert send(c,message("result",id=rid,body={**result,"url":URL+"1"}),key).status_code==403
        assert send(c,message("result",id=rid,body=result),key).status_code==200
        assert "PAIRED_ANSWER" not in c.get(run+"/events").text
        data=c.get(run).json()
        assert data["status"]=="completed"
        assert [step["channel"] for step in data["turn_metrics"][0]["lookup"]["attempts"]]==["Edge"]
        assert send(c,message("result",id=rid,body=result),key).status_code!=200
