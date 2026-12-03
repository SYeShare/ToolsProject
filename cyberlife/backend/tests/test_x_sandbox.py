from test_channels import client,channel,draft,review,send,account,auth

def setup(c):
    ch,_=channel(c,platform="x",mode="mock",account_id="123",destination="public")
    return ch,account(c,"123")

def current(c,ch):
    return next(x for x in c.get("/api/v1/channels").json()["items"] if x["id"]==ch["id"])

def settings(c,a,**changes):
    path="/api/v1/channel-accounts/"+a["id"]+"/x-sandbox"
    p=c.get(path).json()
    body={"expected_revision":p["revision"],"expected_account_revision":account(c,"123")["revision"],"confirm":True,"enabled":True,"fixture_identity":"123","users_read":True,"tweet_read":True,"tweet_write":True,"identity_micros":10,"read_micros":20,"write_micros":50,"daily_micros":90,"monthly_micros":90,**changes}
    res=c.patch(path,json=body)
    assert res.status_code==200,res.text
    return res.json()

def read(c,ch,post="456"):
    return c.post("/api/v1/channels/"+ch["id"]+"/x-sandbox-read",json={"post_id":post,"expected_revision":ch["revision"],"confirm":True})

def test_x_sandbox_read_fee_and_unknown_write(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch,a=setup(c)
        assert read(c,ch).status_code==409
        p=settings(c,a);assert p["daily_used"]==0 and p["simulation"] and not p["actual_cost_known"]
        ch=current(c,ch)
        r=read(c,ch);assert r.status_code==200,r.text
        ev=r.json();assert ev["source"]=="x_sandbox" and ev["external_id"]=="xsim:456"
        assert read(c,ch).json()["id"]==ev["id"]
        a=account(c,"123");assert a["reads"]==1 and a["x_sandbox"]["daily_used"]==30
        d=draft(c,ch,ev["id"])
        assert d["x_sandbox_estimate"]==60
        assert send(c,d).status_code==409
        approved=review(c,d).json()
        res=send(c,approved,mock_outcome="unknown")
        assert res.status_code==200,res.text
        assert res.json()["status"]=="unknown" and res.json()["x_sandbox_attempt"]=={"estimated_micros":60,"state":"unknown"}
        assert send(c,approved).status_code==409
        assert read(c,ch,"457").status_code==429
        assert account(c,"123")["x_sandbox"]["monthly_used"]==90
        assert account(c,"123")["writes"]==1

def test_x_sandbox_scope_identity_and_no_retry(tmp_path):
    with client(tmp_path) as c:
        auth(c);ch,a=setup(c)
        settings(c,a,users_read=False)
        ch=current(c,ch);assert read(c,ch).status_code==409
        assert account(c,"123")["reads"]==0
        settings(c,a,fixture_identity="999",daily_micros=200,monthly_micros=200)
        ch=current(c,ch);r=read(c,ch)
        assert r.status_code==409,r.text
        assert "ACCOUNT_MISMATCH" in r.text
        assert read(c,ch).status_code==409
        assert account(c,"123")["x_sandbox"]["daily_used"]==30
        settings(c,a,tweet_write=False,daily_micros=200,monthly_micros=200)
        ch=current(c,ch)
        assert read(c,ch,"457").status_code==200
        assert review(c,draft(c,ch)).status_code==409
        assert account(c,"123")["writes"]==0

def test_x_sandbox_shared_budget_revocation_restore(tmp_path):
    from cyberlife.maintenance import backup_database,restore_database
    with client(tmp_path) as c:
        auth(c);ch,a=setup(c);other,_=channel(c,platform="x",mode="mock",account_id="123",destination="public",label="同账号")
        settings(c,a,daily_micros=1000,monthly_micros=90)
        ch=current(c,ch);other=current(c,other)
        assert read(c,ch).status_code==200
        d=review(c,draft(c,other)).json()
        res=send(c,d)
        assert res.status_code==200,res.text
        assert res.json()["external_id"].startswith("mock-x-")
        assert read(c,other,"789").status_code==429
        d=review(c,draft(c,ch)).json()
        settings(c,a,enabled=False)
        assert send(c,d).status_code==409
        assert account(c,"123")["x_sandbox"]["daily_used"]==90
    backup=backup_database(tmp_path);restore_database(tmp_path,backup)
    with client(tmp_path) as c:
        auth(c);a=account(c,"123")
        assert not a["enabled"] and not a["x_sandbox"]["enabled"]
        assert a["x_sandbox"]["monthly_used"]==90
        assert not current(c,ch)["enabled"]
        assert send(c,d).status_code==409
