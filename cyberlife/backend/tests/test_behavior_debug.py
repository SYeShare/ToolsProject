import json
from test_gateway import client,configure
from test_billing import response,result,set_price

URL="/api/v1/behavior-debug"
scene=dict(local="2026-12-21T12:00",idle=15,state="ready",recent="今天要面试",persona="慢热",topic="面试",context="模拟经历")


def test_offline(tmp_path):
    with client(tmp_path,lambda _:None) as c:
        from test_provider_compatibility import auth
        auth(c)
        before=c.get("/api/v1/scheduled-jobs").json()
        def run(**kw):
            r=c.post(URL,json=scene|kw)
            assert r.status_code==200,r.text
            return r.json()
        for kw,reason in [({"idle":14},"not_idle"),({"recent":"别打扰"},"requested_quiet"),
                          ({"state":"empty"},"no_dialogue"),({"state":"waiting"},"awaiting_reply"),
                          ({"local":"2026-12-21T22:00"},"quiet")]:
            assert run(**kw)==dict(status="skipped",reason=reason)
        assert run()["status"]=="message"
        assert run(raw="broken")["status"]=="invalid"
        assert run(raw='{"message":null}')["status"]=="silence"
        assert c.get("/api/v1/scheduled-jobs").json()==before
        assert not c.get("/api/v1/conversations").json()["items"]


def test_approved(tmp_path,monkeypatch):
    monkeypatch.setenv("CYBERLIFE_API_KEY_TEST","test-only")
    calls=[]
    def handler(req):
        calls.append(json.loads(req.content))
        return response({"prompt_tokens":20,"completion_tokens":5})
    with client(tmp_path,handler) as c:
        m,cid=configure(c)
        set_price(c,m)
        body=scene|dict(model_id=m["id"])
        view=c.post(URL,json=body).json()
        assert not calls and "test-only" not in str(view)
        assert scene["recent"] not in str(view)
        body.update(approval=view["approval"])
        assert c.post(URL,json=body|dict(topic="其他")).status_code==409
        done=result(c,c.post(URL,json=body))
        assert done["diagnostic"]["reply"]=="fixture",done
        assert c.post(URL,json=body).status_code==409
        assert len(calls)==1 and calls[0]["messages"]==view["messages"]
        assert calls[0]["max_tokens"]==view["max_tokens"]
        assert not c.get("/api/v1/conversations/"+cid+"/messages").json()["items"]
        assert len(c.get("/api/v1/conversations").json()["items"])==1
