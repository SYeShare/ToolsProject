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
