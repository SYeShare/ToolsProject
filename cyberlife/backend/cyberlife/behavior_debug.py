"""Synthetic private dialogue. Only an approved diagnostic may create a run."""
import secrets
from datetime import datetime, timezone
from time import monotonic
from .scheduler import AI_OUTPUT, autonomy_prompt, decision, quiet_feedback, quiet
from .providers import ModelRequest, MockProvider
from .gateway import request_messages
from .service import Problem


def skip_reason(scene, local):
    if quiet(dict(offset_minutes=0,quiet_start="22:00",quiet_end="08:00"),local):
        return "quiet"
    if scene.state=="empty" or not scene.recent.strip():
        return "no_dialogue"
    if scene.state=="waiting":
        return "awaiting_reply"
    if scene.idle<15:
        return "not_idle"
    if scene.idle<7*1440 and quiet_feedback(scene.recent.strip().casefold()):
        return "requested_quiet"


async def simulate(svc, scene):
    try:
        local=datetime.fromisoformat(scene.local).astimezone()
    except ValueError:
        raise Problem("INVALID_ARGUMENT","请检查模拟日期和时间") from None
    if not scene.topic.strip():
        raise Problem("INVALID_ARGUMENT","请填写交流主题")
    reason=skip_reason(scene,local.replace(tzinfo=timezone.utc))
    if reason:
        return {"status":"skipped","reason":reason}
    model=svc.model(str(scene.model_id)) if scene.model_id else {"provider":"mock","max_output_tokens":AI_OUTPUT}
    limit=min(AI_OUTPUT,model["max_output_tokens"],svc.settings.max_output_tokens)
    character=dict(name="模拟角色",persona=scene.persona,style="",background="",boundaries="")
    extra=autonomy_prompt(local)+("\n\n"+scene.context if scene.context else "")
    req=ModelRequest(character,[dict(sender_kind="user",content=scene.topic)],limit,model,(),extra)
    result={"messages":request_messages(req),"max_tokens":limit}
    if scene.model_id:
        if scene.raw is not None or not model["enabled"] or model["provider"]=="mock":
            raise Problem("INVALID_ARGUMENT","请选用已启用的外部模型")
        result.update(model=model["model_name"],base_url=model["base_url"],temperature=model["temperature"])
        key=(scene.model_dump_json(exclude={"approval"}),model["revision"],limit)
        if scene.approval is None:
            token=secrets.token_hex(32)
            svc.behavior_preview=(token,key,monotonic()+300)
            return dict(result,status="preview",approval=token)
        grant=getattr(svc,"behavior_preview",None)
        if not grant or not secrets.compare_digest(scene.approval,grant[0]) or key!=grant[1] or monotonic()>grant[2]:
            raise Problem("REVISION_CONFLICT","预览已变化或过期，请重新预览",409)
        svc.behavior_preview=None
        if svc.paused or svc.closing:
            raise Problem("PAUSED","服务已暂停",409)
        return svc.diagnostic_test(model["id"],model["revision"],simulation=req)
    if scene.approval:
        raise Problem("INVALID_ARGUMENT","本地模拟无需授权")
    raw=scene.raw
    if raw is None:
        raw="".join([event.delta async for event in MockProvider().stream(req) if event.kind=="delta"])
    result["raw"]=raw
    try:
        message=decision(raw)
    except Problem:
        return dict(result,status="invalid")
    return dict(result,status="silence" if message is None else "message",message=message)
