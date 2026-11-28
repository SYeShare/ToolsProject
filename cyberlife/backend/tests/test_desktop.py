from types import SimpleNamespace
from unittest.mock import Mock
import socket
from cyberlife import desktop
from cyberlife.config import Settings
from test_scheduler import client,Clock,roles,create,add,tick,history

def test_desktop_notification_count_no_body(tmp_path):
    clock=Clock()
    with client(tmp_path,clock) as c:
        assert c.get("/api/v1/desktop/notifications").status_code==401
        a,b=roles(c,2)
        cid=create(c,[a],"private")["id"]
        add(c,cid)
        assert c.get("/api/v1/desktop/notifications").json()=={"count":0}
        clock.move(1);tick(c);tick(c)
        assert len(history(c,cid))==1
        assert c.get("/api/v1/desktop/notifications").json()=={"count":1}

def test_desktop_verified_state_and_no_unknown_open(tmp_path,monkeypatch):
    cfg=Settings(tmp_path,port=54321)
    monkeypatch.setattr(desktop,"port_available",lambda _:True)
    assert desktop.state(cfg)=={"state":"free","port":54321}
    monkeypatch.setattr(desktop,"port_available",lambda _:False)
    monkeypatch.setattr(desktop,"identify",lambda _:None)
    spawn=Mock()
    monkeypatch.setattr(desktop.subprocess,"Popen",spawn)
    assert desktop.state(cfg)["state"]=="blocked"
    assert desktop.open_window(cfg)==1 and not spawn.called
    monkeypatch.setattr(desktop,"identify",lambda _:{"ui":True})
    monkeypatch.setattr(desktop,"request",lambda *a,**k:{"version":"older"})
    assert desktop.state(cfg)["state"]=="version_mismatch"
    assert desktop.open_window(cfg)==1 and not spawn.called
    def request(port,path,**kw):
        if path=="/health":return {"version":desktop.__version__}
        if path=="/session":return {"token":"fixture"}
        assert path=="/desktop/notifications" and kw["token"]=="fixture"
        return {"count":3}
    monkeypatch.setattr(desktop,"request",request)
    monkeypatch.setattr(desktop,"edge_path",lambda:tmp_path/"msedge.exe")
    assert desktop.state(cfg)=={"state":"ready","port":54321,"notification_count":3}
    assert desktop.open_window(cfg)==0
    args=spawn.call_args.args[0]
    assert "--app=http://127.0.0.1:54321/?mode=local" in args
    assert "--user-data-dir="+str(tmp_path/"desktop-browser") in args
    assert all("fixture" not in x for x in args)
