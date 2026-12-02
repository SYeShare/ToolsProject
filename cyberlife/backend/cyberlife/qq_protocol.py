"""QQ text-event protocol foundation. No network or public webhook listener.
Real Ed25519 is optional and fail-closed; the local simulator is deliberately separate.
"""
import hashlib
import hmac
import json
import re
from datetime import datetime,timezone,timedelta

MAX_BODY=32768
OPENID=re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MSGID=re.compile(r"^[A-Za-z0-9_.!:-]{1,256}$")
TYPES={"C2C_MESSAGE_CREATE":"private","GROUP_AT_MESSAGE_CREATE":"group"}
WINDOW=300

class QQProtocolError(ValueError):pass

def timestamp_guard(stamp,clock):
    if not isinstance(stamp,str) or not re.fullmatch(r"[0-9]{10}",stamp) or abs(clock-int(stamp))>WINDOW:
        raise QQProtocolError("签名时间戳超出5分钟窗口")

def signed_bytes(stamp,body,clock):
    timestamp_guard(stamp,clock)
    if not isinstance(body,bytes) or not 1<=len(body)<=MAX_BODY:raise QQProtocolError("回调正文大小无效")
    return stamp.encode("ascii")+body

def verify_official(secret,stamp,body,signature,clock):
    """Future official adapter; never called from simulation or a public route."""
    msg=signed_bytes(stamp,body,clock)
    if not isinstance(secret,bytes) or not 1<=len(secret)<=1024:raise QQProtocolError("官方凭据不可用")
    if not isinstance(signature,str) or not re.fullmatch(r"[0-9a-fA-F]{128}",signature):raise QQProtocolError("官方签名格式无效")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.exceptions import InvalidSignature
    except ImportError:raise QQProtocolError("缺少受信Ed25519依赖，官方验签不可用") from None
    seed=(secret*((32+len(secret)-1)//len(secret)))[:32]
    try:Ed25519PrivateKey.from_private_bytes(seed).public_key().verify(bytes.fromhex(signature),msg)
    except (InvalidSignature,ValueError):raise QQProtocolError("官方签名校验失败") from None

def sign_simulation(key,stamp,body):
    return hmac.new(key,stamp.encode("ascii")+body,hashlib.sha256).hexdigest()

def verify_simulation(key,stamp,body,signature,clock):
    signed_bytes(stamp,body,clock)
    if not isinstance(signature,str) or not re.fullmatch(r"[0-9a-f]{64}",signature) or not hmac.compare_digest(sign_simulation(key,stamp,body),signature):
        raise QQProtocolError("本地模拟签名校验失败")

def unique_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise QQProtocolError("重复JSON字段")
        out[k]=v
    return out

def normalize(body,clock):
    if not isinstance(body,bytes) or not 1<=len(body)<=MAX_BODY:raise QQProtocolError("正文大小无效")
    try:obj=json.loads(body.decode("utf-8"),object_pairs_hook=unique_pairs)
    except (ValueError,UnicodeError,RecursionError):raise QQProtocolError("事件JSON无效") from None
    if not isinstance(obj,dict) or type(obj.get("op")) is not int or obj["op"]!=0 or not isinstance(obj.get("t"),str) or obj["t"] not in TYPES or not isinstance(obj.get("d"),dict):
        raise QQProtocolError("只支持私聊文本和群@文本事件")
    d=obj["d"];kind=TYPES[obj["t"]];author=d.get("author")
    if not isinstance(author,dict):raise QQProtocolError("缺少发送者")
    actor=author.get("user_openid" if kind=="private" else "member_openid")
    target=actor if kind=="private" else d.get("group_openid")
    mid=d.get("id");text=d.get("content");stamp=d.get("timestamp")
    if not isinstance(actor,str) or not OPENID.fullmatch(actor) or not isinstance(target,str) or not OPENID.fullmatch(target) or not isinstance(mid,str) or not MSGID.fullmatch(mid):
        raise QQProtocolError("消息或目标标识不合法")
    if not isinstance(text,str) or not text.strip() or len(text)>4000 or any(d.get(k) for k in ("attachments","ark","ark_data","msg_elements","markdown","embeds")):
        raise QQProtocolError("仅支持有界纯文本，不获取附件")
    try:
        if not isinstance(stamp,str) or len(stamp)>40:raise ValueError
        event=datetime.fromisoformat(stamp.replace("Z","+00:00"))
        if event.tzinfo is None:raise ValueError
        event=event.astimezone(timezone.utc)
        if event.timestamp()>clock+30 or event.timestamp()+WINDOW<=clock:raise ValueError
    except (ValueError,OverflowError,OSError):raise QQProtocolError("事件已过期或时间无效") from None
    return {"message_id":mid,"event_type":obj["t"],"actor":actor,"destination":target,"content":text,"event_at":event.isoformat(),"expires_at":(event+timedelta(seconds=WINDOW)).isoformat(),"payload_digest":hashlib.sha256(body).hexdigest()}

def fixture(kind,mid,actor,target,text,stamp):
    d={"id":mid,"content":text,"timestamp":stamp,"author":{"user_openid" if kind=="private" else "member_openid":actor}}
    if kind=="group":d["group_openid"]=target
    return json.dumps({"op":0,"t":"C2C_MESSAGE_CREATE" if kind=="private" else "GROUP_AT_MESSAGE_CREATE","d":d},ensure_ascii=False,separators=(",",":")).encode()

def reply(event,text):
    kind=TYPES[event["event_type"]]
    target=event["destination"]
    if not OPENID.fullmatch(target) or not MSGID.fullmatch(event["message_id"]):raise QQProtocolError("回复目标无效")
    return {"simulation":True,"method":"POST","path":"/v2/"+("users" if kind=="private" else "groups")+"/"+target+"/messages","body":{"content":text,"msg_type":0,"msg_id":event["message_id"],"msg_seq":1}}
