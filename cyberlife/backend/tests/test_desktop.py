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
    assert desktop.open_window(cfg,browser=True)==1 and not spawn.called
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
    assert "--disable-extensions" in args
    assert desktop.open_window(cfg,browser=True)==0
    assert spawn.call_args.args[0]==[str(tmp_path/"msedge.exe"),"http://127.0.0.1:54321/?mode=local"]


def test_dotted_release_candidates():
    versions=["1.0.0-rc.27","1.0.0-rc.27.8","1.0.0-rc.27.9","1.0.0-rc.27.10","1.0.0-rc.28","1.0.0"]
    order=list(map(desktop.version_order,versions))
    assert all(a<b for a,b in zip(order,order[1:]))
    assert desktop.version_order("1.0.0-rc.27.bad") is None


def test_launch_only_updates_verified_older_idle_ui(tmp_path,monkeypatch):
    cfg=Settings(tmp_path)
    identity={"ui":True,"local_key":b"x"*32}
    health={"version":"1.0.0-rc.8","readiness":"ready"}
    stats=dict(managed=True,closing=False,executing=0,queued=0,storage_fault=False,update_busy=False)
    states={"/health":health,"/session":{"token":"test"},"/runtime":stats}
    stop=Mock(return_value=0)
    monkeypatch.setattr(desktop,"stop",stop)
    monkeypatch.setattr(desktop,"port_available",lambda port:False)
    monkeypatch.setattr(desktop,"identify",lambda cfg:identity)
    monkeypatch.setattr(desktop,"request",lambda port,path,**kw:states[path])
    monkeypatch.setattr(desktop,"__version__","1.0.0-rc.9")
    for version,result in [("1.0.0-rc.9",0),("1.0.0-rc.10",2),("unknown",2),("1.0.0",2)]:
        health["version"]=version
        assert desktop.upgrade_idle(cfg)==result
    health["version"]="1.0.0-rc.8"
    for key in ("queued","executing","update_busy"):
        stats[key]=1
        assert desktop.upgrade_idle(cfg,0)==3
        stats[key]=False if key=="update_busy" else 0
    identity["ui"]=False
    assert desktop.upgrade_idle(cfg)==2
    identity["ui"]=True
    stop.assert_not_called()
    assert desktop.upgrade_idle(cfg)==0
    stop.assert_called_once_with(cfg,expected_key=identity["local_key"],idle_only=True)
    del stats["update_busy"]
    stop.reset_mock()
    assert desktop.upgrade_idle(cfg)==0
    stop.assert_called_once_with(cfg,expected_key=identity["local_key"],idle_only=False)


def test_isolated_upgrade_roundtrip(tmp_path,monkeypatch):
    import subprocess,sys,time,os
    from cyberlife.lifecycle import identify,request,port_available
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    cfg=Settings(tmp_path,port=port)
    (tmp_path/"config.toml").write_text("[server]\nport="+str(port)+"\n")
    code=("import cyberlife.main as app;app.__version__='0.9.0-rc.1';"
          "from cyberlife.__main__ import main;raise SystemExit(main())")
    server=subprocess.Popen([sys.executable,"-c",code,"--ui"],env={**os.environ,"CYBERLIFE_HOME":str(tmp_path)},
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+15
        while time.monotonic()<deadline and not identify(cfg):
            assert server.poll() is None
            time.sleep(.15)
        assert request(port,"/health")["version"]=="0.9.0-rc.1"
        assert desktop.upgrade_idle(cfg)==0
        assert server.wait(timeout=12)==0
        assert port_available(port)
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=10)


def test_launch_reuses_existing_tray_without_rebuild(tmp_path,monkeypatch):
    from pathlib import Path
    import sys
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"desktop"))
    import prepare
    cfg=Settings(tmp_path)
    opened=Mock(return_value=0)
    launch=Mock()
    monkeypatch.setattr(desktop,"open_window",opened)
    monkeypatch.setattr(desktop,"state",lambda cfg:{"state":"ready"})
    monkeypatch.setattr(desktop,"subprocess",SimpleNamespace(Popen=launch))
    monkeypatch.setattr(desktop,"upgrade_idle",lambda cfg:0)
    prepare.reopen(cfg)
    opened.assert_called_once_with(cfg)
    launch.assert_not_called()


def test_update_refuses_changed_identity(tmp_path,monkeypatch):
    from cyberlife import lifecycle
    monkeypatch.setattr(lifecycle,"port_available",lambda port:False)
    monkeypatch.setattr(lifecycle,"identify",lambda cfg:{"local_key":b"replacement"})
    request=Mock()
    monkeypatch.setattr(lifecycle,"request",request)
    assert lifecycle.stop(Settings(tmp_path),expected_key=b"original",idle_only=True)==1
    request.assert_not_called()
