import shutil
import sqlite3
from contextlib import closing
from cyberlife.storage import Store
from test_group import RecordingMock,client,roles,create,send,finish

def path(cid,rid):
    return "/api/v1/conversations/"+cid+"/social/"+rid

def relation(**kw):
    return {"label":"朋友","affinity":65,"note":"虚构设定","enabled":True,"expected_revision":0,**kw}

def test_relationship_direction_revision_and_scope(tmp_path):
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c)
        cid=create(c,[a,b])["id"]
        other=create(c,[a],"private")["id"]
        root=path(cid,a)
        assert c.get(root).json()=={"relations":[],"diaries":[]}
        assert c.post(root+"/relations/"+a,json=relation()).status_code==400
        assert c.post(root+"/relations/"+d,json=relation()).status_code==404
        assert c.post(root+"/relations/"+b,json=relation(affinity=101)).status_code==400
        assert c.post(root+"/relations/"+b,json=relation()).status_code==200
        assert c.post(root+"/relations/"+b,json=relation()).status_code==409
        assert c.post(root+"/relations/user",json=relation()).status_code==200
        assert c.get(path(cid,b)).json()["relations"]==[]
        assert c.get(path(other,a)).json()["relations"]==[]
        r=c.post(root+"/relations/"+b,json=relation(expected_revision=1,enabled=False)).json()
        assert r["revision"]==2 and r["enabled"]==0
        assert c.request("DELETE",root+"/relations/"+b,json={"expected_revision":1}).status_code==409
        assert c.request("DELETE",root+"/relations/"+b,json={"expected_revision":2}).status_code==200
        finish(c,send(c,cid,turns=2))
        assert c.get(root).json()["relations"][0]["affinity"]==65
    with client(tmp_path,RecordingMock()) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert c.get(root).json()["relations"][0]["label"]=="朋友"

def test_diary_review_source_and_isolation(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        cid=create(c,[a,b])["id"]
        other=create(c,[a],"private")["id"]
        root=path(cid,a)
        assert c.post(root+"/diaries/extract",json={}).json()["item"] is None
        finish(c,send(c,other,"私聊测试"))
        assert c.post(root+"/diaries/extract",json={}).json()["item"] is None
        finish(c,send(c,cid,turns=2,mention=a))
        diary=c.post(root+"/diaries/extract",json={}).json()["item"]
        assert diary["status"]=="pending" and diary["source_message_id"]
        assert c.post(root+"/diaries/extract",json={}).json()["item"] is None
        assert c.get(path(cid,b)).json()["diaries"]==[]
        draft={"title":"测试日记","content":"本地草稿","status":"approved","expected_revision":1}
        assert c.patch(path(cid,b)+"/diaries/"+diary["id"],json=draft).status_code==404
        r=c.patch(root+"/diaries/"+diary["id"],json=draft).json()
        assert r["status"]=="approved" and r["revision"]==2
        assert c.patch(root+"/diaries/"+diary["id"],json=draft).status_code==409
        m=c.post(root+"/diaries",json={"title":"新日记","content":"手工测试"}).json()
        assert m["status"]=="pending"
        assert c.request("DELETE",root+"/diaries/"+diary["id"],json={"expected_revision":2}).status_code==200
        assert len(c.get(root).json()["diaries"])==1
        finish(c,send(c,cid,turns=1))
        assert not provider.requests[-1].memories
        assert "本地草稿" not in str(provider.requests[-1].history)

def test_rejoin_filters_old_relationships_and_diaries(tmp_path):
    with client(tmp_path,RecordingMock()) as c:
        a,b,d=roles(c)
        conv=create(c,[a,b,d]);cid=conv["id"]
        assert c.post(path(cid,a)+"/relations/"+b,json=relation()).status_code==200
        assert c.post(path(cid,b)+"/relations/user",json=relation()).status_code==200
        finish(c,send(c,cid,turns=1,mention=b))
        assert c.post(path(cid,b)+"/diaries/extract",json={}).json()["item"]
        route="/api/v1/conversations/"+cid+"/members"
        assert c.patch(route,json={"member_ids":[a,d],"expected_revision":1}).status_code==200
        assert c.get(path(cid,b)).status_code==404
        assert c.get(path(cid,a)).json()["relations"]==[]
        assert c.patch(route,json={"member_ids":[a,b,d],"expected_revision":2}).status_code==200
        assert c.get(path(cid,b)).json()=={"relations":[],"diaries":[]}
        assert c.post(path(cid,b)+"/diaries/extract",json={}).json()["item"] is None
        assert c.get(path(cid,a)).json()["relations"]==[]
        assert c.post(path(cid,a)+"/relations/"+b,json=relation()).status_code==200

def test_v4_backup_migration(tmp_path):
    store=Store(tmp_path/"old"/"data")
    store.close()
    fixture=next((tmp_path/"old"/"backups").glob("schema-v4-*.sqlite3"))
    target=tmp_path/"new"/"data";target.mkdir(parents=True)
    shutil.copyfile(fixture,target/"cyberlife.sqlite3")
    db=Store(target)
    assert db.one("PRAGMA user_version")["user_version"]==29
    assert db.all("SELECT * FROM relations")==[]
    assert db.all("SELECT * FROM diaries")==[]
    assert not db.all("PRAGMA foreign_key_check")
    db.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v4-*.sqlite3")))) as backup:
        assert backup.execute("PRAGMA user_version").fetchone()[0]==4
        assert backup.execute("SELECT name FROM sqlite_master WHERE name='memories'").fetchone()
        assert not backup.execute("SELECT name FROM sqlite_master WHERE name='diaries'").fetchone()
