from test_channels import client,auth
from cyberlife.maintenance import backup_database,restore_database

def create(c,name="角色版本"):
    r=c.post("/api/v1/characters",json={"name":name,"persona":"核心设定","style":"简洁","background":"初始背景","boundaries":"核心边界"})
    assert r.status_code==201,r.text
    return r.json()

def root(r):return "/api/v1/characters/"+r["id"]
def history(c,r):return c.get(root(r)+"/persona-history").json()
def patch(c,r,fields):return c.patch(root(r),json={"expected_revision":r["revision"],"changed_fields":fields})
def propose(c,r,fields):return c.post(root(r)+"/growth-proposals",json={"expected_revision":r["revision"],"patch":fields,"reason":"本地人工建议"})
def review(c,r,p,decision="approve"):return c.post(root(r)+"/growth-proposals/"+p["id"]+"/review",json={"expected_revision":r["revision"],"expected_proposal_revision":p["revision"],"decision":decision,"confirm":True})
def rollback(c,r,v):return c.post(root(r)+"/persona-versions/"+v["id"]+"/rollback",json={"expected_revision":r["revision"],"confirm":True})

def test_persona_manual_snapshot_and_rollback(tmp_path):
    with client(tmp_path) as c:
        auth(c);r=create(c);other=create(c,"其他角色")
        assert not history(c,r)["versions"]
        x=patch(c,r,{"style":"详细","enabled":False})
        assert x.status_code==200,x.text
        updated=x.json();h=history(c,r);assert len(h["versions"])==2
        latest,baseline=h["versions"]
        assert latest["snapshot"]["style"]=="详细" and baseline["snapshot"]["style"]=="简洁"
        assert set(latest["snapshot"])=={"name","persona","style","background","boundaries"}
        assert latest["parent_id"]==baseline["id"]
        assert rollback(c,other,baseline).status_code==404
        assert rollback(c,r,baseline).status_code==409
        x=rollback(c,updated,baseline);assert x.status_code==200,x.text
        restored=x.json()
        assert restored["style"]=="简洁" and not restored["enabled"] and restored["model_profile_id"]==updated["model_profile_id"]
        assert len(history(c,r)["versions"])==3
        assert history(c,r)["versions"][0]["source_kind"]=="rollback"

def test_growth_review_validation_stale_and_reject(tmp_path):
    with client(tmp_path) as c:
        auth(c);r=create(c)
        assert propose(c,r,{"boundaries":"绕过限制"}).status_code==400
        assert propose(c,r,{"model_profile_id":"other"}).status_code==400
        h=propose(c,r,{"style":"温和"}).json()
        p=h["proposals"][0]
        assert h["current"]["style"]=="简洁" and p["status"]=="pending"
        assert propose(c,r,{"style":"温和"}).status_code==409
        q=propose(c,r,{"background":"成长背景"}).json()["proposals"][0]
        x=review(c,r,p);assert x.status_code==200,x.text
        current=x.json()
        assert current["style"]=="温和" and current["persona"]==r["persona"] and current["boundaries"]==r["boundaries"]
        assert review(c,current,q).status_code==409
        states={p["id"]:p["status"] for p in history(c,r)["proposals"]}
        assert states[p["id"]]=="approved" and states[q["id"]]=="stale"
        p=propose(c,current,{"style":"新的建议"}).json()["proposals"][0]
        assert review(c,current,p,"reject").status_code==200
        assert history(c,r)["current"]["style"]=="温和"

def test_persona_restore_revokes_pending(tmp_path):
    with client(tmp_path) as c:
        auth(c);r=create(c)
        r=patch(c,r,{"background":"修改"}).json()
        p=propose(c,r,{"style":"待审建议"}).json()["proposals"][0]
    b=backup_database(tmp_path);restore_database(tmp_path,b)
    with client(tmp_path) as c:
        auth(c);h=history(c,r)
        assert len(h["versions"])==2 and h["proposals"][0]["status"]=="stale"
        assert review(c,r,p).status_code==409
