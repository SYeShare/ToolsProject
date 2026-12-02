import asyncio
import json
import threading
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import httpx
from cyberlife.image_assets import encode_png,decode_png
from cyberlife.maintenance import backup_database,restore_database
from cyberlife import comfy_generation as comfy
from test_gateway import client
from test_media import auth

P="/api/v1/media/image-generation"
PID="0a9b8247-50cd-4a34-9464-1c63fe962e9b"
def configure(c,**changes):
    s=c.get(P+"/comfy-settings").json()
    b={"enabled":True,"base_url":"http://127.0.0.1:8188","checkpoint":"fixture.safetensors","daily_limit":2,"expected_revision":s["revision"],"confirm":True,**changes}
    return c.patch(P+"/comfy-settings",json=b)
def preview(c,prompt="测试本地图",key=None):
    return c.post(P+"/preview",json={"provider":"comfyui","size":512,"prompt":prompt,"client_key":key or str(uuid4())})
def submit(c,token,prompt="测试本地图"):
    return c.post(P+"/jobs",json={"provider":"comfyui","size":512,"prompt":prompt,"approval_token":token})
def token(c):
    r=preview(c);assert r.status_code==200,r.text
    return r.json()["approval_token"]
def png():
    return encode_png(512,512,bytes([17,61,113,255])*512*512)
def history(prefix,filename=None):
    return {PID:{"status":{"completed":True,"status_str":"success"},"outputs":{"7":{"images":[{"filename":filename or prefix+"_00001_.png","subfolder":"","type":"output"}]}}}}

def test_comfy_workflow_probe_result_and_restore(tmp_path,monkeypatch):
    calls=[];prefix=None;data=png()
    def handler(req):
        nonlocal prefix
        calls.append(req.url.path)
        assert req.url.host=="127.0.0.1" and req.url.port==8188
        assert "Authorization" not in req.headers
        if req.url.path=="/object_info/CheckpointLoaderSimple":
            return httpx.Response(200,json={"CheckpointLoaderSimple":{"input":{"required":{"ckpt_name":[["fixture.safetensors"]]}}}})
        if req.url.path=="/prompt":
            b=json.loads(req.content);assert set(b)=={"prompt","client_id"}
            w=b["prompt"];assert list(w)==list("1234567")
            assert w==comfy.workflow("测试本地图","fixture.safetensors",b["client_id"],w["5"]["inputs"]["seed"])
            assert w["4"]["inputs"]=={"width":512,"height":512,"batch_size":1}
            prefix=w["7"]["inputs"]["filename_prefix"]
            return httpx.Response(200,json={"prompt_id":PID,"node_errors":{}})
        if req.url.path=="/history/"+PID:return httpx.Response(200,json=history(prefix))
        if req.url.path=="/view":
            assert dict(req.url.params)=={"filename":prefix+"_00001_.png","subfolder":"","type":"output"}
            return httpx.Response(200,content=data)
        raise AssertionError(req.url)
    with client(tmp_path,handler) as c:
        auth(c)
        assert not c.get(P+"/comfy-settings").json()["enabled"]
        assert preview(c).status_code==403
        for url in ["http://localhost:8188","http://192.168.0.1:8188","https://127.0.0.1:8188","http://127.0.0.1:8188/path","http://127.0.0.1:65536"]:
            assert configure(c,base_url=url).status_code==400
        assert configure(c,checkpoint="../bad.safetensors").status_code==400
        assert configure(c,confirm=False).status_code==403
        assert configure(c).status_code==200 and not calls
        assert c.post(P+"/comfy-probe",json={"confirm":True}).json()=={"connected":True,"checkpoint_available":True}
        p=preview(c).json();assert p["workflow"]==comfy.WORKFLOW and p["estimated_micros"]==0
        assert p["size"]==512 and p["external_cost"] is False
        assert submit(c,p["approval_token"],"changed").status_code==403
        j=submit(c,p["approval_token"]).json()
        assert j["state"]=="completed",j
        assert j["remote_prompt_id"]==PID
        assert calls==["/object_info/CheckpointLoaderSimple","/prompt","/history/"+PID,"/view"]
        assert submit(c,p["approval_token"]).json()["id"]==j["id"] and len(calls)==4
        assert c.get(P+"/comfy-settings").json()["used"]==1 and c.get(P+"/settings").json()["used"]==0
        assert c.get(P+"/live-settings").json()["used"]==0
        assert decode_png(c.get(P+"/jobs/"+j["id"]+"/preview").content)[:2]==(512,512)
        a=c.post(P+"/jobs/"+j["id"]+"/save",json={"confirm":True}).json()
        aid=a["asset_id"]
        assert c.get("/api/v1/media/images").json()["items"][0]["generation_provider"]=="comfyui"
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path,handler) as c:
        auth(c)
        assert not c.get(P+"/comfy-settings").json()["enabled"]
        assert c.get("/api/v1/media/images/"+aid+"/original").content==data
        assert c.get(P+"/comfy-settings").json()["used"]==1

def test_comfy_unsafe_output_and_config_revocation(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        if req.url.path=="/prompt":return httpx.Response(200,json={"prompt_id":PID})
        if req.url.path=="/history/"+PID:return httpx.Response(200,json=history("bad","../private.png"))
        raise AssertionError("Unexpected request")
    with client(tmp_path,handler) as c:
        auth(c);assert configure(c,daily_limit=1).status_code==200
        t=token(c)
        assert configure(c,daily_limit=1,checkpoint="new.safetensors").status_code==200
        assert submit(c,t).status_code==403 and not calls
        t=token(c);j=submit(c,t).json()
        assert j["state"]=="unknown" and j["error_code"]=="COMFY_RESPONSE_INVALID"
        assert calls==["/prompt","/history/"+PID]
        assert submit(c,t).json()["id"]==j["id"] and len(calls)==2
        assert preview(c).status_code==429

def test_comfy_local_stop_no_interrupt_or_late_save(tmp_path,monkeypatch):
    calls=[];entered=threading.Event();release=threading.Event();prefix=None
    async def handler(req):
        nonlocal prefix
        calls.append(req.url.path)
        if req.url.path=="/prompt":
            prefix=json.loads(req.content)["prompt"]["7"]["inputs"]["filename_prefix"]
            return httpx.Response(200,json={"prompt_id":PID})
        if req.url.path=="/history/"+PID:
            entered.set()
            while not release.is_set():await asyncio.sleep(.01)
            return httpx.Response(200,json=history(prefix))
        raise AssertionError("Unexpected request")
    monkeypatch.setattr(comfy,"POLL_SECONDS",.01)
    with client(tmp_path,handler) as c:
        auth(c);assert configure(c).status_code==200
        t=token(c)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(submit,c,t)
            try:
                assert entered.wait(5)
                j=c.get(P+"/jobs").json()["items"][0]
                assert j["state"]=="running" and j["phase"]=="waiting" and j["remote_prompt_id"]==PID
                assert preview(c).status_code==409
                r=c.post(P+"/jobs/"+j["id"]+"/stop",json={"confirm":True})
                assert r.status_code==200 and r.json()["error_code"]=="LOCAL_CANCELLED"
                assert preview(c).status_code==409
            finally:release.set()
            assert future.result(timeout=5).json()["state"]=="unknown"
        assert calls==["/prompt","/history/"+PID]
        assert c.get(P+"/jobs/"+j["id"]+"/preview").status_code==404
        assert c.get(P+"/comfy-settings").json()["used"]==1
        assert preview(c).status_code==200

def test_comfy_poll_timeout_and_error(tmp_path,monkeypatch):
    calls=[]
    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200,json={"prompt_id":PID} if req.url.path=="/prompt" else {})
    monkeypatch.setattr(comfy,"TOTAL_SECONDS",.15)
    monkeypatch.setattr(comfy,"POLL_SECONDS",.02)
    with client(tmp_path,handler) as c:
        auth(c);assert configure(c,daily_limit=1).status_code==200
        t=token(c);j=submit(c,t).json()
        assert j["state"]=="unknown" and j["error_code"]=="COMFY_TIMEOUT" and not j["preview_available"]
        assert calls.count("/prompt")==1 and "/history/"+PID in calls
        assert preview(c).status_code==429


def test_populated_v27_migration(tmp_path):
    import shutil,sqlite3,hashlib
    from contextlib import closing
    from test_local import client as local_client
    with local_client(tmp_path/"new") as c:auth(c)
    old,=list((tmp_path/"new"/"backups").glob("schema-v27-*.sqlite3"))
    target=tmp_path/"legacy"/"data";target.mkdir(parents=True)
    shutil.copy2(old,target/"cyberlife.sqlite3")
    data=encode_png(1024,1024,bytes([17,61,113,255])*1024*1024)
    from cyberlife.storage import now
    stamp=now();jid=str(uuid4())
    with closing(sqlite3.connect(target/"cyberlife.sqlite3")) as db:
        db.execute("INSERT INTO image_generation_jobs(id,owner_id,client_key,request_hash,size,prompt_chars,state,day_utc,created_at,ended_at,preview_png,sha256,provider,model,estimated_micros,endpoint) VALUES(?,?,?,?,?,?,'completed',?,?,?,?,?,?,?,?,?)",(jid,"local",str(uuid4()),"a"*64,1024,3,stamp[:10],stamp,stamp,data,hashlib.sha256(data).hexdigest(),"openai_compatible","fixture-model",30000,"https://images.example.com/v1/images/generations"))
        db.commit()
    with local_client(tmp_path/"legacy") as c:
        auth(c)
        j=c.get(P+"/jobs").json()["items"][0]
        assert j["id"]==jid and j["provider"]=="openai_compatible" and j["estimated_micros"]==30000
        assert c.get(P+"/live-settings").json()["daily_reserved_micros"]==30000
        assert c.get(P+"/jobs/"+jid+"/preview").content==data
        assert not c.get(P+"/comfy-settings").json()["enabled"]
