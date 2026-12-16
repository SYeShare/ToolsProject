"""Local managed-instance identification; no process killing or redirects."""
import hashlib
import hmac
import http.client
import json
import secrets
import socket
import time

IDENTITY = "instance.identity"

def proof(key, nonce):
    return hmac.new(key, nonce.encode("ascii"), hashlib.sha256).hexdigest()

def request(port, path, method="GET", body=None, token=None):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=2)
    try:
        headers={}
        if body is not None:
            headers["Content-Type"]="application/json"
        if token:
            headers["X-Session-Token"]=token
        conn.request(method,"/api/v1"+path,json.dumps(body) if body is not None else None,headers)
        response=conn.getresponse()
        if response.status!=200:
            return None
        raw=response.read(65537)
        if len(raw)>65536:
            return None
        value=json.loads(raw)
        return value if isinstance(value,dict) else None
    except (OSError,ValueError,http.client.HTTPException):
        return None
    finally:
        conn.close()

def identify(cfg):
    try:
        key=(cfg.data_dir/IDENTITY).read_bytes()
        if len(key)!=32:
            return None
        nonce=secrets.token_hex(32)
        result=request(cfg.port,"/instance/proof?nonce="+nonce)
        if result and isinstance(result.get("proof"),str) and hmac.compare_digest(result["proof"],proof(key,nonce)):
            return {**result,"local_key":key}
    except OSError:
        pass
    return None

def port_available(port):
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        try:
            sock.bind(("127.0.0.1",port))
            return True
        except OSError:
            return False

def stop(cfg,*,expected_key=None,idle_only=False):
    if port_available(cfg.port):
        print("CyberLife port is free; no service needs stopping.",flush=True)
        return 0
    identity=identify(cfg)
    if not identity or (expected_key is not None and identity["local_key"]!=expected_key):
        print("Cannot verify a managed CyberLife instance. Use its own console Ctrl+C; no process stopped.",flush=True)
        return 1
    session=request(cfg.port,"/session")
    if not session or not isinstance(session.get("token"),str):
        return 1
    body={"instance_proof":proof(identity["local_key"],"stop:"+session["token"])}
    if idle_only:
        body["idle_only"]=True
    result=request(cfg.port,"/runtime/stop","POST",body,session["token"])
    if not result or not result.get("stopping"):
        print("Stop not confirmed. No process will be killed.",flush=True)
        return 1
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            if hasattr(socket,"SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            try:
                sock.bind(("127.0.0.1",cfg.port))
                print("CyberLife stopped.",flush=True)
                return 0
            except OSError:
                pass
        time.sleep(.2)
    print("Stop requested but port still occupied. Check the original console.",flush=True)
    return 1
