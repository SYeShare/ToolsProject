"""Incremental builds for the source checkout only."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import time
import subprocess
import sys
import tomllib
from importlib import metadata

from build import compile_desktop

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "frontend"
DIST = WEB / "dist-v46-v100-rc1"
OUT = ROOT / ".desktop-build"
EXE = OUT / "CyberLife.exe"
ICON = WEB / "src/cyberlife.ico"


def fingerprint(paths):
    entries = {}
    for path in paths:
        for file in path.rglob("*") if path.is_dir() else [path]:
            if file.is_dir():
                continue
            with file.open("rb") as stream:
                entries[file.relative_to(ROOT).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def ensure(name, inputs, outputs, build, force=False):
    stamp = OUT / (name + ".sha256")
    before = fingerprint(inputs)
    if not force and stamp.is_file():
        try:
            if stamp.read_bytes() == (before + fingerprint(outputs)).encode():
                print(name + ": up to date")
                return
        except FileNotFoundError:
            pass
    print(name + ": building...", flush=True)
    stamp.write_bytes(b"")
    build()
    result = fingerprint(outputs)
    if fingerprint(inputs) != before:
        raise RuntimeError("Sources changed while building. Please run again.")
    stamp.write_bytes((before + result).encode())


def build_web():
    npm = shutil.which("npm.cmd")
    if not npm or not shutil.which("node.exe") or not all(
        (WEB / "node_modules/.bin" / cmd).is_file() for cmd in ("tsc.cmd", "vite.cmd")
    ):
        raise RuntimeError("Check Node.js and run Prepare-CyberLife.bat first.")
    subprocess.run([npm, "run", "build"], cwd=WEB, check=True)
    if not (DIST / "assets").is_dir():
        raise RuntimeError("Missing frontend assets. Check the Vite output directory.")


def controller_running(home):
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.OpenMutexW.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.LPCWSTR]
    kernel.OpenMutexW.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    digest=hashlib.sha256(str(home).upper().encode()).hexdigest().upper()
    handle=kernel.OpenMutexW(0x100000,False,"Local\\CyberLifeDesktop-"+digest)
    if not handle:
        if ctypes.get_last_error()!=2:
            raise ctypes.WinError(ctypes.get_last_error())
        return False
    kernel.CloseHandle(handle)
    return True


def reopen(cfg):
    # A running tray may lock CyberLife.exe. Leave it intact until the next cold start.
    from cyberlife.desktop import state,open_window,upgrade_idle
    print("Reusing tray controller. Checking service version...",flush=True)
    rc=upgrade_idle(cfg)
    if rc:
        raise RuntimeError({1:"Safe shutdown failed; check the tray controller.",
                            2:"Unverified, unavailable or newer service; not stopped.",
                            3:"Tasks are still active; launch again when finished."}[rc])
    if state(cfg)["state"]=="free":
        subprocess.Popen([sys.executable,"-B","-m","cyberlife","--ui"],cwd=ROOT,
                         creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            time.sleep(.4)
            if state(cfg)["state"]=="ready":
                break
    if open_window(cfg):
        raise RuntimeError("Cannot open chat. Check the tray controller and Edge.")


def prepare(desktop_only=False,launch=False):
    OUT.mkdir(exist_ok=True)
    if not desktop_only:
        spec = importlib.util.find_spec("cyberlife")
        if not spec or not spec.origin or Path(spec.origin).resolve().parent != ROOT / "backend/cyberlife":
            raise RuntimeError("Run Prepare-CyberLife.bat to register this checkout.")
        project = tomllib.loads((ROOT / "backend/pyproject.toml").read_text("utf8"))
        outdated = []
        for requirement in project["project"]["dependencies"]:
            name, version = requirement.split("==")
            if metadata.version(name) != version:
                outdated.append(name)
        package = json.loads((WEB / "package.json").read_text("utf8"))
        inputs = [ROOT / "version.json", ROOT / "CHANGELOG.md", WEB / "src", WEB / "index.html",
                  WEB / "package.json", WEB / "package-lock.json", WEB / "vite.config.ts",
                  WEB / "tsconfig.json"]
        if (WEB / "public").is_dir():
            inputs.append(WEB / "public")
        for name, version in (package["dependencies"] | package["devDependencies"]).items():
            manifest = WEB / "node_modules" / name / "package.json"
            if manifest.is_file():
                inputs.append(manifest)
                if json.loads(manifest.read_text("utf8"))["version"] != version:
                    outdated.append(name)
            else:
                raise RuntimeError(f"Missing {name}. Run Prepare-CyberLife.bat first.")
        if outdated:
            print("Dependency versions differ:", ", ".join(outdated), "- run Prepare-CyberLife.bat to update.")
        # A commit can change the build label without changing any source files.
        def git(*args):
            return subprocess.check_output(["git", *args, "--", "."], cwd=ROOT,
                                           stderr=subprocess.DEVNULL, timeout=4).strip()
        revision = None
        try:
            short = git("log", "-1", "--format=%h").decode("ascii")
            if short:
                revision = short + ("-dirty" if git("status", "--porcelain") else "")
        except (OSError, subprocess.SubprocessError):
            pass
        info = DIST / "build-info.json"
        try:
            stale = json.loads(info.read_text("utf8")).get("revision") != revision
        except (OSError, ValueError, AttributeError):
            stale = True
        ensure("frontend", inputs, [DIST, DIST / "index.html", info], build_web, stale)
    if launch:
        from cyberlife.config import Settings
        cfg=Settings.load()
        if controller_running(cfg.data_dir):
            reopen(cfg)
            return
    desktop = ROOT / "desktop"
    ensure("desktop", [ICON, desktop / "Host.cs", desktop / "Host.config",
                       desktop / "Host.manifest", desktop / "build.py"],
           [EXE, EXE.with_suffix(".exe.config")], lambda: compile_desktop(ROOT, EXE), desktop_only)


    if launch:
        subprocess.Popen([str(EXE)],cwd=ROOT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--launch",action="store_true")
    try:
        args=parser.parse_args()
        if args.launch and args.build_only:
            parser.error("Choose only one desktop action")
        prepare(args.build_only,args.launch)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError, metadata.PackageNotFoundError) as exc:
        sys.exit(f"Build stopped: {exc}\nCheck Prepare-CyberLife.bat and close any running development controller.")
