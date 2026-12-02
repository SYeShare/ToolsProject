"""Fixed built-in ComfyUI text-to-image workflow; loopback only, no global cancellation."""
import asyncio
import json
import re
from uuid import UUID
import httpx
from .gateway import GatewayError

PROVIDER="comfyui"
WORKFLOW="sd15-basic-v1"
SIZE=512
POLL_SECONDS=2
TOTAL_SECONDS=180
BASE_RE=r"http://127\.0\.0\.1:([1-9][0-9]{0,4})"
CHECKPOINT_RE=r"[A-Za-z0-9][A-Za-z0-9_. -]{0,119}\.safetensors"

def validate_config(base,checkpoint):
    match=re.fullmatch(BASE_RE,base)
    if not match or int(match[1])>65535 or not re.fullmatch(CHECKPOINT_RE,checkpoint) or ".." in checkpoint:
        raise ValueError("Only numeric IPv4 loopback and a single safetensors checkpoint filename are supported")

def workflow(prompt,checkpoint,jid,seed):
    return {
        "1":{"class_type":"CheckpointLoaderSimple","inputs":{"ckpt_name":checkpoint}},
        "2":{"class_type":"CLIPTextEncode","inputs":{"text":prompt,"clip":["1",1]}},
        "3":{"class_type":"CLIPTextEncode","inputs":{"text":"","clip":["1",1]}},
        "4":{"class_type":"EmptyLatentImage","inputs":{"width":SIZE,"height":SIZE,"batch_size":1}},
        "5":{"class_type":"KSampler","inputs":{"model":["1",0],"positive":["2",0],"negative":["3",0],"latent_image":["4",0],"seed":seed,"steps":20,"cfg":7.0,"sampler_name":"euler","scheduler":"normal","denoise":1.0}},
        "6":{"class_type":"VAEDecode","inputs":{"samples":["5",0],"vae":["1",2]}},
        "7":{"class_type":"SaveImage","inputs":{"images":["6",0],"filename_prefix":"cyberlife_"+jid}}
    }

async def request(client,method,path,limit,**kwargs):
    async with client.stream(method,path,**kwargs) as response:
        if response.status_code!=200:raise GatewayError("COMFY_HTTP_ERROR")
        if response.headers.get("content-encoding","identity").lower()!="identity":raise GatewayError("COMFY_RESPONSE_INVALID")
        out=bytearray()
        async for chunk in response.aiter_bytes():
            if len(out)+len(chunk)>limit:raise GatewayError("ASSET_TOO_LARGE")
            out.extend(chunk)
        return bytes(out)

def obj(raw):
    try:
        result=json.loads(raw)
        if not isinstance(result,dict):raise ValueError()
        return result
    except (ValueError,TypeError):raise GatewayError("COMFY_RESPONSE_INVALID") from None

async def probe(transport,base,checkpoint):
    validate_config(base,checkpoint)
    async with asyncio.timeout(10):
        async with httpx.AsyncClient(base_url=base,transport=transport,trust_env=False,follow_redirects=False,headers={"Accept-Encoding":"identity"},timeout=httpx.Timeout(8,connect=3)) as client:
            info=obj(await request(client,"GET","/object_info/CheckpointLoaderSimple",1048576))
    try:
        names=info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
        if not isinstance(names,list):raise ValueError()
    except (KeyError,IndexError,TypeError,ValueError):raise GatewayError("COMFY_RESPONSE_INVALID") from None
    return {"connected":True,"checkpoint_available":checkpoint in names}

async def generate(transport,prompt,g,jid,preflight,progress):
    validate_config(g["base_url"],g["model"])
    async with asyncio.timeout(TOTAL_SECONDS):
        async with httpx.AsyncClient(base_url=g["base_url"],transport=transport,trust_env=False,follow_redirects=False,headers={"Accept-Encoding":"identity"},timeout=httpx.Timeout(10,connect=3)) as client:
            preflight()
            # Seed derived from approved request key; no arbitrary workflow or node inputs.
            body={"prompt":workflow(prompt,g["model"],jid,g["seed"]),"client_id":jid}
            reply=obj(await request(client,"POST","/prompt",65536,json=body))
            try:
                pid=reply["prompt_id"]
                if str(UUID(pid))!=pid or reply.get("node_errors"):raise ValueError()
            except (KeyError,ValueError,TypeError,AttributeError):raise GatewayError("COMFY_RESPONSE_INVALID") from None
            preflight()
            progress("waiting",pid)
            while True:
                preflight()
                history=obj(await request(client,"GET","/history/"+pid,1048576))
                preflight()
                if pid not in history:
                    await asyncio.sleep(POLL_SECONDS)
                    continue
                entry=history[pid]
                if not isinstance(entry,dict):raise GatewayError("COMFY_RESPONSE_INVALID")
                status=entry.get("status")
                if not isinstance(status,dict):raise GatewayError("COMFY_RESPONSE_INVALID")
                if status.get("status_str")=="error":raise GatewayError("COMFY_EXECUTION_ERROR")
                if status.get("completed") is not True or status.get("status_str")!="success":
                    raise GatewayError("COMFY_RESPONSE_INVALID")
                outputs=entry.get("outputs")
                if not isinstance(outputs,dict) or set(outputs)!={"7"}:raise GatewayError("COMFY_RESPONSE_INVALID")
                node=outputs["7"]
                items=node.get("images") if isinstance(node,dict) else None
                if not isinstance(items,list) or len(items)!=1 or not isinstance(items[0],dict):raise GatewayError("COMFY_RESPONSE_INVALID")
                image=items[0];name=image.get("filename")
                if not isinstance(name,str) or not re.fullmatch("cyberlife_"+re.escape(jid)+r"_[0-9]{5,10}_\.png",name) or image.get("subfolder")!="" or image.get("type")!="output":
                    raise GatewayError("COMFY_RESPONSE_INVALID")
                preflight()
                progress("downloading",pid)
                data=await request(client,"GET","/view",5*1024*1024,params={"filename":name,"subfolder":"","type":"output"})
                preflight()
                return data
