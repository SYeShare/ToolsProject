import json
from uuid import uuid4
from cyberlife.memory import relevant
from test_context import setup,body,root,submit,add_memory
from test_group_gateway import client
from test_group import finish,history,create
from test_drafts import draft_body,draft_preview,draft_start,end,text_response

def prepare(c):
    cid,a,b,m=setup(c)
    for text in ["我喜欢摄影","我喜欢羽毛球","今天下雨"]:
        finish(c,submit(c,cid,body(m,content=text)))
    sources=c.get(root(cid)+"/drafts/sources?kind=memory").json()["items"]
    return cid,a,m,sources

def test_batch_success_scope_and_duplicate(tmp_path):
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append(data)
        if "逐条处理" in data["messages"][0]["content"]:
            rows=json.loads(data["messages"][-1]["content"])
            return text_response(json.dumps([
                {"seq":r["seq"],"content":None if r["content"]=="今天下雨" else "我喜欢摄影" if r["content"]=="我喜欢摄影" else "用户喜欢羽毛球"} for r in reversed(rows)
            ],ensure_ascii=False))
        return text_response("普通回复")
    with client(tmp_path,handler) as c:
        cid,a,m,sources=prepare(c)
        other=create(c,[a],"private")["id"]
        finish(c,submit(c,other,body(m,content="OTHER_SENTINEL")))
        add_memory(c,cid,"我喜欢摄影")
        b={**draft_body(),"source_ids":[s["id"] for s in sources]}
        p=draft_preview(c,cid,b)
        assert len(json.loads(p["source_text"]))==3 and "OTHER_SENTINEL" not in p["source_text"]
        assert len(calls)==4
        assert c.post(root(cid)+"/drafts",json=b).status_code==403
        assert c.post(root(cid)+"/drafts",json={**b,"source_ids":b["source_ids"][::-1],"approval_token":p["approval_token"]}).status_code==403
        bad={**b,"source_ids":[sources[0]["id"],history(c,other)[0]["id"]]}
        assert c.post(root(cid)+"/drafts/preview",json=bad).status_code==400
        assert c.post(root(cid)+"/drafts/preview",json={**b,"source_ids":[sources[0]["id"]]*2}).status_code==400
        rid=draft_start(c,cid,b,p)
        done=end(c,rid)
        assert done["status"]=="completed" and done["draft"]["created_count"]==1
        assert [x["outcome"] for x in done["draft"]["results"]]==["no_candidate","created","duplicate"]
        assert calls[-1]["messages"][-1]["content"]==p["source_text"] and len(calls)==5
        rows=c.get(root(cid)+"/memories").json()["items"]
        generated=next(x for x in rows if x["id"]==done["draft"]["result_id"])
        assert generated["status"]=="pending" and generated["source_message_id"]==sources[1]["id"]
        assert draft_start(c,cid,b,p)==rid and len(calls)==5
        assert c.post(root(cid)+"/drafts",json={**b,"source_ids":b["source_ids"][::-1],"approval_token":p["approval_token"]}).status_code==409
        assert len(history(c,cid))==6
        assert c.get(root(cid)+"/drafts?kind=memory").json()["run"]["draft"]["created_count"]==1

def test_batch_invalid_response_atomic(tmp_path):
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append(data)
        if "逐条处理" in data["messages"][0]["content"]:
            rows=json.loads(data["messages"][-1]["content"])
            return text_response(json.dumps([{"seq":rows[0]["seq"],"content":"合法候选"},{"seq":99999,"content":"无效来源"}]))
        return text_response("普通回复")
    with client(tmp_path,handler) as c:
        cid,a,m,sources=prepare(c)
        b={**draft_body(),"source_ids":[s["id"] for s in sources[:2]]}
        p=draft_preview(c,cid,b)
        done=end(c,draft_start(c,cid,b,p))
        assert done["status"]=="failed" and done["error_code"]=="PROVIDER_ERROR"
        assert c.get(root(cid)+"/memories").json()["items"]==[]
        assert len(history(c,cid))==6

def test_local_sparse_synonyms():
    rows=[{"id":"a","content":"用户喜欢摄影","updated_at":"1"},{"id":"b","content":"用户喜欢咖啡","updated_at":"2"}]
    assert [m["id"] for m in relevant(rows,"拍照")] == ["a"]
    assert [m["id"] for m in relevant(rows,"photography")] == ["a"]
    assert relevant(rows,"天气")==[]

def test_batch_budget_cancel_and_source_limit(tmp_path):
    import asyncio
    import httpx
    from test_gateway import sse
    from test_runtime import wait_for
    calls=[]
    def handler(req):
        data=json.loads(req.content);calls.append(data)
        return text_response("普通回复")
    # The ordinary prompt varies with calendar and memory context. Apply the
    # small test budget only after all source messages have been generated.
    with client(tmp_path/"budget",handler) as c:
        cid,a,m,sources=prepare(c)
        assert len(calls)==3 and len(sources)==3
        assert c.patch("/api/v1/token-budget",json=dict(enabled=True,daily_limit=1700,
            monthly_limit=100000,expected_revision=0)).status_code==200
        b={**draft_body(),"source_ids":[s["id"] for s in sources[:2]]}
        p=draft_preview(c,cid,b)
        done=end(c,draft_start(c,cid,b,p))
        assert done["error_code"]=="BUDGET_EXCEEDED" and len(calls)==3
        assert c.get(root(cid)+"/memories").json()["items"]==[]
    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield sse({"choices":[{"delta":{"content":"["},"finish_reason":None}]}).encode()
            await asyncio.sleep(10)
            yield sse({"choices":[{"delta":{},"finish_reason":"stop"}]},"[DONE]").encode()
    calls.clear()
    def slow(req):
        data=json.loads(req.content);calls.append(data)
        if "逐条处理" in data["messages"][0]["content"]:
            return httpx.Response(200,headers={"content-type":"text/event-stream"},stream=SlowStream())
        return text_response("普通回复")
    with client(tmp_path/"cancel",slow) as c:
        cid,a,m,sources=prepare(c)
        b={**draft_body(),"source_ids":[s["id"] for s in sources[:2]]}
        rid=draft_start(c,cid,b,draft_preview(c,cid,b))
        wait_for(c,rid,"running")
        assert c.post("/api/v1/runs/"+rid+"/cancel",json={}).json()["status"]=="cancelled"
        assert end(c,rid)["status"]=="cancelled"
        assert c.get(root(cid)+"/memories").json()["items"]==[]
        # Long messages can exist locally, but batch mode never silently truncates them.
        finish(c,submit(c,cid,body(m,content="资料"*1100)))
        finish(c,submit(c,cid,body(m,content="内容"*1100)))
        recent=c.get(root(cid)+"/drafts/sources?kind=memory").json()["items"]
        oversized={**draft_body(),"source_ids":[s["id"] for s in recent[:2]]}
        before=len(calls)
        assert c.post(root(cid)+"/drafts/preview",json=oversized).status_code==400
        assert len(calls)==before
