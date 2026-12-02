import shutil
import sqlite3
from contextlib import closing
from uuid import uuid4
from cyberlife.storage import Store
from test_group import RecordingMock,client,roles,create,send,finish,history
from test_group_gateway import setup,body,preview,submit,response,client as gateway_client

def path(cid):
    return "/api/v1/conversations/"+cid+"/memories"

def test_memory_review_and_recall(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        cid=create(c,[a],"private")["id"]
        other=create(c,[a],"private")["id"]
        finish(c,send(c,cid,"我喜欢科幻电影"))
        r=c.post(path(cid)+"/extract",json={})
        assert r.status_code==200,r.text
        m=r.json()["items"][0]
        assert m["status"]=="pending" and m["source_message_id"]==history(c,cid)[0]["id"]
        assert c.post(path(cid)+"/extract",json={}).json()["items"]==[]
        finish(c,send(c,cid,"聊聊科幻电影"))
        assert provider.requests[-1].memories==()
        edit={"content":m["content"],"status":"approved","expected_revision":1}
        assert c.patch(path(other)+"/"+m["id"],json=edit).status_code==404
        assert c.patch(path(cid)+"/"+m["id"],json=edit).status_code==200
        assert c.patch(path(cid)+"/"+m["id"],json=edit).status_code==409
        finish(c,send(c,cid,"聊聊科幻电影"))
        assert provider.requests[-1].memories==("我喜欢科幻电影",)
        finish(c,send(c,other,"聊聊科幻电影"))
        assert provider.requests[-1].memories==()
        finish(c,send(c,cid,"天气如何"))
        assert provider.requests[-1].memories==()
        assert c.request("DELETE",path(cid)+"/"+m["id"],json={"expected_revision":2}).status_code==200
        finish(c,send(c,cid,"科幻电影"))
        assert provider.requests[-1].memories==()
    with client(tmp_path,RecordingMock()) as c:
        c.headers["X-Session-Token"]=c.get("/api/v1/session").json()["token"]
        assert c.get(path(cid)).json()["items"]==[]

def test_memory_group_join_and_scope(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        private=create(c,[a],"private")["id"]
        cid=create(c,[a,b])["id"]
        assert c.post(path(private),json={"content":"电影 私聊秘密"}).status_code==201
        finish(c,send(c,cid,"电影",turns=1))
        assert c.post(path(cid),json={"content":"电影 群聊公开记忆"}).status_code==201
        assert c.patch("/api/v1/conversations/"+cid+"/members",json={"expected_revision":1,"member_ids":[a,b,d]}).status_code==200
        finish(c,send(c,cid,"电影",turns=2,mention=d))
        assert provider.requests[-2].memories==()
        assert provider.requests[-1].memories==("电影 群聊公开记忆",)

def test_external_group_does_not_recall(tmp_path):
    import json
    calls=[]
    provider=RecordingMock()
    def handler(req):
        calls.append(json.loads(req.content))
        return response("external")
    with gateway_client(tmp_path,handler,provider) as c:
        cid,ids,_=setup(c)
        assert c.post(path(cid),json={"content":"GROUP_TEST_ONLY MEMORY_SENTINEL"}).status_code==201
        b=body()
        plan=preview(c,cid,b)
        finish(c,submit(c,cid,{**b,"group_approval":plan["approval_token"]}))
        assert provider.requests[0].memories==()
        assert len(calls)==2 and all("MEMORY_SENTINEL" not in json.dumps(x) for x in calls)

def test_manual_group_memory_before_first_message(tmp_path):
    provider=RecordingMock()
    with client(tmp_path,provider) as c:
        a,b,d=roles(c)
        cid=create(c,[a,b])["id"]
        assert c.post(path(cid),json={"content":"电影 早期记忆"}).status_code==201
        assert c.patch("/api/v1/conversations/"+cid+"/members",json={"expected_revision":1,"member_ids":[a,b,d]}).status_code==200
        finish(c,send(c,cid,"电影",turns=2,mention=d))
        assert provider.requests[-2].memories==()
        assert provider.requests[-1].memories==("电影 早期记忆",)

def test_v3_migration_backup(tmp_path):
    original=Store(tmp_path/"original"/"data")
    original.close()
    fixture=next((tmp_path/"original"/"backups").glob("schema-v3-*.sqlite3"))
    target=tmp_path/"upgrade"/"data";target.mkdir(parents=True)
    shutil.copyfile(fixture,target/"cyberlife.sqlite3")
    upgraded=Store(target)
    assert upgraded.one("PRAGMA user_version")["user_version"]==32
    assert upgraded.all("SELECT * FROM memories")==[]
    assert not upgraded.all("PRAGMA foreign_key_check")
    upgraded.close()
    with closing(sqlite3.connect(next((target.parent/"backups").glob("schema-v3-*.sqlite3")))) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==3
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='memories'").fetchone()
