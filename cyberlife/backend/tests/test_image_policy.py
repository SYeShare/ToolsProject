from datetime import datetime,timezone,timedelta
from cyberlife.storage import Store
from cyberlife.maintenance import backup_database,restore_database
from cyberlife.image_assets import encode_png
from test_local import client,setup,send,run_events,history
from test_images import fixture
from test_image_generation import enable,generate
from test_media import auth
import random

P="/api/v1/media/images"
POL="/api/v1/media/image-policy"
C="/api/v1/media/image-cleanup"
def add(c,data=None):
    r=c.post(P,content=fixture() if data is None else data,headers={"Content-Type":"image/png"})
    assert r.status_code==200,r.text
    return r.json()
def policy(c,mib=32,days=1,revision=None):
    if revision is None:revision=c.get(POL).json()["revision"]
    return c.patch(POL,json={"limit_mib":mib,"retention_days":days,"expected_revision":revision})
def preview(c):
    r=c.post(C+"/preview",json={});assert r.status_code==200,r.text
    return r.json()
def cleanup(c,p):
    return c.post(C,json={"confirm":True,"approval_token":p["approval_token"]})
def age(tmp_path,ids):
    db=Store(tmp_path/"data")
    day=(datetime.now(timezone.utc)-timedelta(days=40)).date().isoformat()+"T01:00:00Z"
    with db.tx():
        for aid in ids:db.execute("UPDATE image_resources SET created_at=? WHERE id=?",(day,aid))
    db.close()

def test_policy_reference_cleanup_and_audit(tmp_path):
    with client(tmp_path) as c:
        assert c.get(POL).status_code==401
        ch,cid=setup(c)
        a,b,d,today=[add(c) for _ in range(4)]
        aid,bid,did=[v["id"] for v in (a,b,d)]
        s=c.get(POL).json()
        assert s["retention_days"]==0 and s["limit_bytes"]==32*1048576 and s["count"]==4
        assert policy(c,days=1).status_code==200
        assert policy(c,revision=1).status_code==409
        assert policy(c,mib=33).status_code==400
        assert c.get(POL).json()["count"]==4
        assert c.post("/api/v1/characters/"+ch["id"]+"/avatar-select",json={"asset_id":aid,"expected_revision":1}).status_code==200
        run_events(c,send(c,cid).json()["run_id"])
        assert c.request("DELETE","/api/v1/characters/"+ch["id"]+"/avatar",json={"expected_revision":2}).status_code==200
    age(tmp_path,[aid,bid,did])
    with client(tmp_path) as c:
        auth(c)
        p=preview(c)
        assert {i["id"] for i in p["items"]}=={bid,did}
        assert p["bytes"]==b["bytes"]+d["bytes"]
        # A new current-avatar reference invalidates the previously approved plan.
        assert c.post("/api/v1/characters/"+ch["id"]+"/avatar-select",json={"asset_id":bid,"expected_revision":3}).status_code==200
        assert cleanup(c,p).status_code==409
        assert c.get(P+"/"+did+"/original").status_code==200
        p=preview(c);assert [x["id"] for x in p["items"]]==[did]
        assert c.post(C,json={"confirm":False,"approval_token":p["approval_token"]}).status_code==400
        r=cleanup(c,p);assert r.status_code==200,r.text
        assert r.json()=={"count":1,"bytes":d["bytes"]}
        assert cleanup(c,p).status_code==409
        assert c.get(P+"/"+did+"/original").status_code==404
        assert c.get(P+"/"+aid+"/original").status_code==200
        assert c.get(P+"/"+bid+"/original").status_code==200
        assert c.get(P+"/"+today["id"]+"/original").status_code==200
        assert {x["id"] for x in c.get(P+"?reference=referenced").json()["items"]}=={aid,bid}
        assert [x["id"] for x in c.get(P+"?reference=unused&source=imported").json()["items"]]==[today["id"]]
        assert c.get(POL).json()["recent_cleanup"][0]["mode"]=="manual"
        assert c.request("DELETE",P+"/"+today["id"],json={"confirm":True}).status_code==200
        assert {x["mode"] for x in c.get(POL).json()["recent_cleanup"]}=={"manual","single"}
        assert history(c,cid)[-1]["avatar_asset_id"]==aid
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c)
        s=c.get(POL).json()
        assert s["retention_days"]==1 and s["count"]==2 and len(s["recent_cleanup"])==2

def test_capacity_lowering_preserves_resources_and_preview(tmp_path):
    # Valid high-entropy PNG with an original+thumbnail size above 4MiB.
    data=encode_png(1024,1024,random.Random(42).randbytes(1024*1024*4))
    with client(tmp_path) as c:
        auth(c)
        a=add(c,data)
        assert a["bytes"]>4*1048576
        assert enable(c).status_code==200
        j=generate(c)
        assert policy(c,mib=4,days=0).status_code==200
        assert c.get(POL).json()["bytes"]>4*1048576
        assert c.get(P+"/"+a["id"]+"/original").status_code==200
        assert c.post(P,content=fixture(),headers={"Content-Type":"image/png"}).status_code==409
        r=c.post("/api/v1/media/image-generation/jobs/"+j["id"]+"/save",json={"confirm":True})
        assert r.status_code==409
        assert c.get("/api/v1/media/image-generation/jobs/"+j["id"]+"/preview").status_code==200
        p=preview(c);assert p["items"]==[] and not p["fits"]
        assert c.get(POL).json()["preview_count"]==1
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    age(tmp_path,[a["id"]])
    with client(tmp_path) as c:
        auth(c)
        assert c.post(C+"/preview",json={}).status_code==403
        assert c.post("/api/v1/runtime/pause",json={"paused":False}).status_code==200
        p=preview(c)
        assert p["fits"] and [x["reason"] for x in p["items"]]==["capacity"]
        assert cleanup(c,p).status_code==200
        r=c.post("/api/v1/media/image-generation/jobs/"+j["id"]+"/save",json={"confirm":True})
        assert r.status_code==200,r.text
        assert c.get(POL).json()["preview_count"]==0
        assert len(c.get(P+"?source=mock").json()["items"])==1
        assert c.get(P+"?source=imported").json()["items"]==[]

def test_policy_change_invalidates_preview(tmp_path):
    with client(tmp_path) as c:
        auth(c);a=add(c);assert policy(c,days=1).status_code==200
    age(tmp_path,[a["id"]])
    with client(tmp_path) as c:
        auth(c);p=preview(c)
        assert policy(c,days=2).status_code==200
        assert cleanup(c,p).status_code==409
        assert c.get(P+"/"+a["id"]+"/original").status_code==200
