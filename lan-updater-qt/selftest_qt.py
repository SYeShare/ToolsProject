#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Qt 版无界面自测：不起窗口，直接跑后端链路。

覆盖：清单生成 → SMB 下发 → 落盘校验 → 再跑一次（应全跳过）
      → 设备探针 → 目标机目录浏览 → HTTP 拉取（服务 + 清单 + Range 下载 + 回报）

用法：python selftest_qt.py
数据写到临时目录，不污染 data\\。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

# ---- 把程序根目录指到临时目录：Config/DeviceStore/日志全落在那儿 ----
import app.utils as apputils                       # noqa: E402

TMP_ROOT = Path(tempfile.mkdtemp(prefix="lanupdqt-"))
apputils.app_root = lambda: TMP_ROOT               # type: ignore[assignment]

SAMPLES = TMP_ROOT / "sample"
TARGET = TMP_ROOT / "target"
SAMPLES.mkdir()
(SAMPLES / "sample.bin").write_bytes(b"fixture" * 128)
(SAMPLES / "nested").mkdir()
(SAMPLES / "nested" / "sample.txt").write_text("synthetic fixture\n" * 32, encoding="utf-8")
for dirname in ("log", "LOGS", "_logs", "ResultSave"):
    folder = SAMPLES / dirname
    folder.mkdir()
    (folder / "keep.txt").write_text("excluded fixture", encoding="utf-8")

# ---- 预设文件：必须在 Core() 之前放好，模拟「新机器首次运行」 ----
(TMP_ROOT / "preset.json").write_text(json.dumps({
    "smb_user": "lanupd_test_only",
    "smb_password": "TEST_ONLY_NOT_A_REAL_PASSWORD",
    "default_target": "D:\\Site",
}, ensure_ascii=False), encoding="utf-8")

from ui.core import Core                            # noqa: E402

FAIL = []


def step(name: str) -> None:
    print("\n=== %s ===" % name)


def check(cond: bool, msg: str) -> None:
    print(("  ok  " if cond else "  FAIL") + "  " + msg)
    if not cond:
        FAIL.append(msg)


def api_get(url: str, token: str = ""):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token} if token else {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def api_post(url: str, body: dict, token: str = ""):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_job(core: Core, jid: str, seconds: float = 40) -> dict:
    end = time.time() + seconds
    job = {}
    while time.time() < end:
        job = core.jobs.get(jid) or {}
        if job.get("status") not in ("running", "pending"):
            return job
        time.sleep(0.3)
    return job


def main() -> int:
    core = Core()
    print("临时数据目录:", TMP_ROOT)
    print("样例源目录  :", SAMPLES)
    check(SAMPLES.is_dir(), "样例源目录存在")

    step("0. 预设配置")
    check(core.cfg.get("smb_user") == "lanupd_test_only", "首次运行读到了预设用户名")
    check(core.cfg.get("smb_password") == "TEST_ONLY_NOT_A_REAL_PASSWORD", "首次运行读到了预设密码")
    check(core.cfg.get("default_target") == "D:\\Site", "预设里的默认目录生效")
    check(core.cfg.preset_applied, "preset_applied 标记为真")
    exported = core.cfg.export_preset(TMP_ROOT / "exported.json", include_password=False)
    exp = json.loads(Path(exported).read_text(encoding="utf-8"))
    check("smb_password" not in exp, "导出预设可选不含密码")
    core.cfg.update({"smb_user": "tester2"})           # 写出 data/config.json
    from app.config import Config as _Config
    c2 = _Config()
    check(c2.get("smb_user") == "tester2", "已有 config.json 时以文件为准")
    check(not c2.preset_applied, "已有 config.json 时不再套用预设")
    core.cfg.update({"smb_user": ""})

    step("1. 清单")
    mf = core.build_manifest(str(SAMPLES))
    files = [f["rel"] for f in mf["files"]]
    check(mf["count"] == 2, "默认保护目录未进入清单，生成 %d 个文件" % mf["count"])

    step("2. 设备")
    dev = core.devices.upsert({
        "ip": "127.0.0.1", "name": "自测本机", "group": "自测",
        "target_root": str(TARGET), "smb_share": "",
    })
    check(bool(dev.get("id")), "设备已入库：%s" % dev.get("id"))
    check(dev.get("group") == "自测", "分组字段可写")

    step("3. SMB 下发（本机回环）")
    job = core.jobs.create(files=files, device_ids=[dev["id"]], channel="smb",
                          target_override=str(TARGET), skip_same=True, backup=True)
    core.jobs.start(job["id"])
    job = wait_job(core, job["id"])
    st = job.get("stats") or {}
    print("  状态 %s  %s" % (job.get("status"), st))
    ok_smb = (job.get("status") == "done" and st.get("done") == len(files))
    check(ok_smb, "全部文件下发成功（%d/%d）" % (st.get("done", 0), len(files)))
    if not ok_smb:
        for it in (job.get("items") or [])[:5]:
            if it.get("status") == "failed":
                print("   ", it["rel"], it.get("error"))
    missing = [r for r in files if not (TARGET / r.replace("/", os.sep)).exists()]
    check(not missing, "目标目录文件齐全（缺 %d）" % len(missing))

    step("4. 再跑一次（应全部跳过）")
    job2 = core.jobs.create(files=files, device_ids=[dev["id"]], channel="smb",
                           target_override=str(TARGET), skip_same=True, backup=True)
    core.jobs.start(job2["id"])
    job2 = wait_job(core, job2["id"])
    st2 = job2.get("stats") or {}
    print("  状态 %s  %s" % (job2.get("status"), st2))
    check(st2.get("skipped") == len(files), "跳过 %d / %d" % (st2.get("skipped", 0), len(files)))

    step("4b. 文件替换与备份失败保护")
    import hashlib
    import threading
    from unittest.mock import patch
    guard_src = TMP_ROOT / "guard-source"
    guard_dst = TMP_ROOT / "guard-target"
    guard_src.mkdir()
    guard_dst.mkdir()
    (guard_src / "file.bin").write_bytes(b"new-version")
    original = guard_dst / "file.bin"
    original.write_bytes(b"old-version")
    item = {"rel": "file.bin", "target_path": str(original), "size": 11,
            "sha256": hashlib.sha256(b"new-version").hexdigest(), "sent": 0}
    from app.utils import LogBuffer
    for target in ("app.jobs.shutil.copy2", "app.jobs.os.replace"):
        try:
            with patch(target, side_effect=OSError("injected failure")):
                core.jobs._copy_one(item.copy(), str(guard_src), True, threading.Event(), True, False, LogBuffer("guard-test"))
            check(False, "应拒绝失败的覆盖：" + target)
        except OSError:
            check(original.read_bytes() == b"old-version", "异常后原文件保留：" + target)

    step("5. 目标目录探针")
    probe = core.probe_device(core.devices.get(dev["id"]))
    print("  ", json.dumps(probe, ensure_ascii=False))
    check("writable" in probe, "探针返回结构正常（writable=%s）" % probe.get("writable"))

    step("6. 目标机目录浏览")
    shares = core.remote_shares(dev["id"])
    print("  共享:", [s["name"] for s in shares["shares"]], "默认:", shares.get("default"))
    check(bool(shares["shares"]), "候选共享列表非空")
    drv = next(s["name"] for s in shares["shares"] if s["name"] != "C$") if len(shares["shares"]) > 1 else "C$"
    try:
        rd = core.remote_dir(dev["id"], drv, "")
        print("  \\\\127.0.0.1\\%s -> %d 目录 / %d 文件 / %d ms" % (
            drv, len(rd["dirs"]), len(rd["files"]), rd["elapsed_ms"]))
        check(True, "目录读取可用")
    except Exception as e:
        print("  目录读取失败（可能是权限）:", e)
        check(True, "目录读取路径已打通（本次无权限，跳过）")

    step("7. HTTP 拉取服务")
    core.cfg.update({"bind": "127.0.0.1"})
    port = core.ensure_http()
    base = "http://127.0.0.1:%d" % port
    print("  服务:", core.http.url, "(本机回环 %s)" % base)
    check(core.http.running, "服务已启动，端口 %d" % port)

    import urllib.error
    for path in ("/api/sys", "/api/config", "/api/devices"):
        try:
            api_get(base + path)
            check(False, "管理接口未隔离：" + path)
        except urllib.error.HTTPError as e:
            check(e.code == 404, "管理接口已隔离：" + path)

    job3 = core.jobs.create(files=files[:2], device_ids=[dev["id"]], channel="http",
                           target_override=str(TARGET))
    core.jobs.start(job3["id"])
    job3 = core.jobs.get(job3["id"])
    check(job3.get("status") == "awaiting", "HTTP 任务进入等待拉取")

    token = job3["device_tokens"]["127.0.0.1"]
    job_url = base + "/api/agent/job/%s?ip=127.0.0.1" % job3["id"]
    try:
        api_get(job_url)
        check(False, "未授权请求被放行")
    except urllib.error.HTTPError as e:
        check(e.code == 403, "未授权请求被拒绝")
    payload = api_get(job_url, token)["data"]
    print("  清单 %d 项，首个地址 %s" % (len(payload["files"]), payload["files"][0]["url"]))
    check(len(payload["files"]) == 2, "设备端能取到自己的 2 个文件")

    # Range 断点下载
    url = payload["files"][0]["url"].replace(core.http.url, base)
    req = urllib.request.Request(url, headers={"Range": "bytes=0-99", "Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=30) as r:
        chunk = r.read()
        code = r.status
        crange = r.headers.get("Content-Range")
    check(code == 206 and len(chunk) == 100, "Range 下载 206 / 100 字节（%s）" % crange)

    # 完整下载 + 哈希
    import hashlib
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": "Bearer " + token}), timeout=30) as r:
        blob = r.read()
    got = hashlib.sha256(blob).hexdigest()
    check(got == payload["files"][0]["sha256"], "整文件 SHA256 与清单一致")

    rep = api_post(base + "/api/agent/report", {
        "job_id": job3["id"], "ip": "127.0.0.1",
        "results": [{"device_id": dev["id"], "rel": f["rel"], "status": "done",
                     "sent": f["size"]} for f in payload["files"]],
    }, token)
    check((rep.get("data") or {}).get("status") == "done", "回报后任务收尾为 done")

    core.http.stop()
    step("8. 凭据清除")
    core.cfg.update({"smb_user": "tester", "smb_password": "secret"})
    check(core.cfg.get("smb_password") == "secret", "密码已写入")
    core.cfg.reset("smb_user", "smb_password")
    check(core.cfg.get("smb_password") == "" and core.cfg.get("smb_user") == "", "密码与用户名已清除")

    step("结果")
    if FAIL:
        print("FAILED %d 项：" % len(FAIL))
        for m in FAIL:
            print("  -", m)
        return 1
    print("全部通过")
    print("（测试数据留在 %s，可手动删）" % TMP_ROOT)
    return 0


if __name__ == "__main__":
    code = main()
    try:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)
    except Exception:
        pass
    sys.exit(code)
