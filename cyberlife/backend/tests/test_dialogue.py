import json
import httpx
from uuid import uuid4
from cyberlife.providers import dialogue_guide
from test_context import setup,body,preview,submit,root,add_memory
from test_group_gateway import client,response
from test_group import finish,create
from test_memory_policy import grant


def test_guide_is_scoped():
    assert "收尾" in dialogue_guide("晚安！")
    assert "放下" in dialogue_guide("换个话题")
    assert "感受" in dialogue_guide("今天好累")
    assert "下一步" in dialogue_guide("好累怎么办")
    assert "只代表自己" in dialogue_guide("你好",True)
    assert "INJECT" not in dialogue_guide("INJECT")


def test_role_and_followup_preview(tmp_path):
    calls=[]
    with client(tmp_path,lambda r:(calls.append(json.loads(r.content)) or response("fixture"))) as c:
        cid,a,_,model=setup(c)
        assert c.patch("/api/v1/characters/"+a,json={"expected_revision":2,"changed_fields":{"style":"短句。语气示例：先歇会儿。"}}).status_code==200
        add_memory(c,cid,"我喜欢摄影 PHOTO")
        add_memory(c,cid,"我喜欢咖啡 COFFEE")
        add_memory(c,create(c,[a],"private")["id"],"摄影 PRIVATE")
        first=body(model,content="我喜欢拍照吗？")
        assert preview(c,cid,first)["memory_count"]==1
        assert finish(c,submit(c,cid,first))[0]["status"]=="completed"
        assert "先歇会儿" in calls[0]["messages"][0]["content"]
        assert "PHOTO" not in calls[0]["messages"][0]["content"]
        follow=body(model,content="后来呢？")
        p=preview(c,cid,follow)
        assert "PHOTO" in p["context_text"] and "COFFEE" not in p["context_text"] and "PRIVATE" not in p["context_text"]
        done,_=finish(c,submit(c,cid,{**follow,"context_approval":p["context_approval"]}))
        assert done["status"]=="completed"
        assert calls[-1]["messages"][0]["content"].endswith(p["context_text"])
        assert preview(c,cid,body(model,content="换个话题"))["memory_count"]==0


def test_auto_followup_retry(tmp_path):
    calls=[]
    def handler(r):
        calls.append(json.loads(r.content))
        return httpx.Response(429) if len(calls)==2 else response("fixture")
    with client(tmp_path,handler) as c:
        cid,a,_,m=setup(c)
        add_memory(c,cid,"我明天要去面试 INTERVIEW")
        grant(c,cid)
        def chat(text):
            return finish(c,submit(c,cid,{"content":text,"client_message_id":str(uuid4()),"auto_context":True}))[0]
        assert chat("复试怎么样？")["status"]=="completed"
        failed=chat("接着说")
        assert failed["status"]=="failed"
        retry=c.post("/api/v1/runs/"+failed["id"]+"/retry",json={"client_request_id":str(uuid4()),"auto_context":True})
        assert finish(c,retry)[0]["status"]=="completed"
        assert all("INTERVIEW" in call["messages"][0]["content"] for call in calls)
        assert chat("晚安")["status"]=="completed"
        assert "INTERVIEW" not in calls[-1]["messages"][0]["content"]


def test_three_bubbles_cost_one_generation(tmp_path):
    from test_group import history
    calls=[]
    def handler(req):
        calls.append(json.loads(req.content))
        return response("等等。\n\n昨天不是修好了吗？\n\n这次我来")
    with client(tmp_path,handler) as c:
        cid,_,_,model=setup(c)
        payload=body(model,content="设备又出问题了。")
        done,events=finish(c,submit(c,cid,payload))
        assert done["status"]=="completed" and done["completed_turns"]==1
        assert len(calls)==1 and "空行" in calls[0]["messages"][0]["content"]
        assert len(done["turn_metrics"])==1
        assert done["turn_metrics"][0]["output_tokens"]==5
        assert events.count("event: message.committed")==1
        replies=[m for m in history(c,cid) if m["sender_kind"]=="character"]
        assert len(replies)==1 and replies[0]["content"].split("\n\n")==["等等。","昨天不是修好了吗？","这次我来回复"]
        assert submit(c,cid,payload).json()["run_id"]==done["id"]
        assert len(calls)==1
