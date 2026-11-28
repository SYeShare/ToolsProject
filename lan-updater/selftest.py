"""本地自测脚本：跑通设备、清单、任务、分发全链路。"""
import json
import os
import shutil
import sys
import time
import urllib.request
import urllib.error

BASE = os.environ.get("LANUP_BASE", "http://127.0.0.1:8787")
ROOT = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(ROOT, "packages", "sample")
TARGET = os.path.join(os.environ.get("TEMP", "C:/Temp"), "lanupd-test")


def call(path, body=None, method=None):
    url = BASE + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"))
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode("utf-8"))


def step(name):
    print("\n=== %s ===" % name)


def main():
    ok_all = True

    step("1. sys")
    r = call("/api/sys")
    print("ips:", r["data"]["ips"], "port:", r["data"]["port"])

    step("2. 清空并添加设备")
    for d in call("/api/devices")["data"]:
        call("/api/devices/" + d["id"], method="DELETE")
    r = call("/api/devices", {
        "ip": "127.0.0.1", "name": "本机测试", "group": "测试",
        "target_root": TARGET,
    })
    print(json.dumps(r, ensure_ascii=False))
    dev = r.get("data") or {}
    if not dev:
        print("FAIL: 设备创建失败")
        return 1

    step("3. 生成清单")
    r = call("/api/manifest/build", {"source_dir": SAMPLE})
    print("ok:", r.get("ok"), "count:", (r.get("data") or {}).get("count"))
    files = [f["rel"] for f in r["data"]["files"]]

    step("4. 创建并执行 SMB 任务")
    if os.path.isdir(TARGET):
        shutil.rmtree(TARGET, ignore_errors=True)
    r = call("/api/jobs", {
        "files": files, "device_ids": [dev["id"]], "channel": "smb",
        "target": TARGET, "skip_same": True, "backup": True, "auto_start": True,
    })
    if not r.get("ok"):
        print("FAIL:", r)
        return 1
    jid = r["data"]["id"]
    print("job:", jid, "status:", r["data"]["status"])

    for _ in range(60):
        time.sleep(0.5)
        j = call("/api/jobs/" + jid)["data"]
        if j["status"] not in ("running", "pending"):
            break
    print("final status:", j["status"], "stats:", j["stats"])
    for it in j["items"]:
        print("  ", it["rel"], it["status"], it["error"])

    step("5. 校验落盘内容")
    expect = {f["rel"]: f for f in call("/api/manifest")["data"]["files"]}
    bad = 0
    for rel, meta in expect.items():
        p = os.path.join(TARGET, rel.replace("/", os.sep))
        if not os.path.exists(p):
            print("  缺失:", rel)
            bad += 1
            continue
        size = os.path.getsize(p)
        if size != meta["size"]:
            print("  大小不符:", rel, size, meta["size"])
            bad += 1
    print("落盘文件数:", len(expect) - bad, "/", len(expect))
    if bad:
        ok_all = False

    step("6. 再跑一次（应全部跳过）")
    r = call("/api/jobs", {
        "files": files, "device_ids": [dev["id"]], "channel": "smb",
        "target": TARGET, "skip_same": True, "auto_start": True,
    })
    jid2 = r["data"]["id"]
    for _ in range(40):
        time.sleep(0.4)
        j2 = call("/api/jobs/" + jid2)["data"]
        if j2["status"] not in ("running", "pending"):
            break
    print("status:", j2["status"], "stats:", j2["stats"])
    if j2["stats"]["skipped"] != len(files):
        print("WARN: 预期全部跳过，实际 skipped =", j2["stats"]["skipped"])
        ok_all = False

    step("7. HTTP 通道 agent 流程")
    r = call("/api/jobs", {
        "files": files[:2], "device_ids": [dev["id"]], "channel": "http",
        "target": TARGET, "auto_start": True,
    })
    jid3 = r["data"]["id"]
    payload = call("/api/agent/job/%s?ip=127.0.0.1" % jid3)["data"]
    print("payload files:", len(payload["files"]), "first url:", payload["files"][0]["url"])
    # 下载第一个文件，走 Range 断点
    u = payload["files"][0]["url"].replace(BASE, "")
    req = urllib.request.Request(BASE + u, headers={"Range": "bytes=0-99"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        chunk = resp.read()
        print("range 请求:", resp.status, "收到", len(chunk), "字节, Content-Range:", resp.headers.get("Content-Range"))
    # 上报
    rep = call("/api/agent/report", {
        "job_id": jid3, "token": payload["token"],
        "results": [{"device_id": dev["id"], "rel": f["rel"], "status": "done", "sent": f["size"]}
                    for f in payload["files"]],
    })
    print("report status:", rep["data"]["status"], rep["data"]["stats"])

    step("8. 远端目录浏览")
    sh = call("/api/remote/shares?device_id=" + dev["id"])["data"]
    print("shares:", [s["name"] for s in sh["shares"]], "default:", sh["default"])
    rd = call("/api/remote/dir?device_id=%s&share=C$&path=Users" % dev["id"])["data"]
    print("C:\\Users ->", rd["unc"], "| dirs", len(rd["dirs"]), "|", rd["elapsed_ms"], "ms")
    if not rd["dirs"]:
        print("WARN: C:\\Users 下没有列出目录")
        ok_all = False
    # 浏览到目标目录里，确认刚下发的文件可见
    rel_target = os.path.relpath(TARGET, "C:\\").replace("\\", "/")
    rd2 = call("/api/remote/dir?device_id=%s&share=C$&path=%s" % (dev["id"], rel_target))["data"]
    names = [f["name"] for f in rd2["files"]] + [d["name"] for d in rd2["dirs"]]
    print("目标目录内容:", names)
    if "VisionFlowMaster.exe" not in names:
        print("WARN: 目标目录里没看到已下发的文件")
        ok_all = False

    step("结果")
    print("全部通过" if ok_all else "有失败项")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
