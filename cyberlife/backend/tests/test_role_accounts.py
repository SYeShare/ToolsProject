from test_channels import client,channel,auth
from test_group import roles

MINE={"platform":"知乎","identifier":"demo-handle","ownership":"mine"}
PRIVATE={**MINE,"ownership":"role"}


def test_accounts(tmp_path):
    with client(tmp_path) as c:
        a,b=["/api/v1/characters/"+rid+"/accounts" for rid in roles(c,2)]
        assert c.get(a).json()=={"revision":0,"items":[]}
        def add(path,rev,record):
            return c.patch(path,json=dict(record=record,revision=rev))
        assert add(a,0,dict(MINE,password="invalid")).status_code==400
        assert add(a,0,dict(MINE,homepage="javascript:alert(1)")).status_code==400
        first=add(a,0,PRIVATE).json()["items"][0]
        assert add(b,1,dict(MINE,platform="Zhihu")).status_code==409
        assert add(a,1,PRIVATE).status_code==409
        assert c.get(b).json()["items"]==[]
        edit=dict(id=first["id"],revision=1,record=dict(MINE,label="备注"))
        assert c.patch(b,json=edit).status_code==404
        assert c.patch(a,json=edit).status_code==200
        assert c.patch(a,json=edit).status_code==409
        assert add(b,2,MINE).status_code==200
        assert c.patch(a,json={**edit,"revision":3,"record":PRIVATE}).status_code==409
    with client(tmp_path) as c:
        assert c.get(a).status_code==401
        auth(c)
        assert c.get(a).json()["items"][0]["label"]=="备注"
        assert c.patch(a,json=dict(id=first["id"],revision=3)).status_code==400
        assert c.patch(a,json=dict(id=first["id"],revision=3,record=None)).json()["items"]==[]
        assert len(c.get(b).json()["items"])==1
        assert "demo-handle" not in c.get("/api/v1/characters").text


def test_channel_independent(tmp_path):
    with client(tmp_path) as c:
        rid=roles(c,1)[0]
        ch,_=channel(c)
        binding="/api/v1/channels/"+ch["id"]+"/binding"
        bound=c.patch(binding,json=dict(expected_revision=ch["revision"],character_id=rid)).json()
        before=c.get("/api/v1/channel-accounts").json()
        path="/api/v1/characters/"+rid+"/accounts"
        item=c.patch(path,json=dict(revision=0,record=dict(MINE,platform="qq",identifier=ch["account_id"]))).json()["items"][0]
        assert c.patch(path,json=dict(revision=1,record=None,id=item["id"])).status_code==200
        assert c.get(binding).json()==bound
        assert c.patch(binding,json=dict(expected_revision=bound["channel_revision"],character_id=None)).json()["binding"] is None
        assert c.get("/api/v1/channel-accounts").json()==before


def test_corruption(tmp_path):
    with client(tmp_path) as c:
        path="/api/v1/characters/"+roles(c,1)[0]+"/accounts"
        file=tmp_path/"role-accounts.json"
        file.write_bytes(b"invalid")
        assert c.patch(path,json=dict(revision=0,record=MINE)).status_code==503
        assert file.read_bytes()==b"invalid"
        assert c.get("/api/v1/characters").status_code==200
