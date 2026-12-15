"""Build a relocatable Windows x64 folder/ZIP from existing, locked dependencies."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
import runpy
from pathlib import Path
import shutil
import re
import stat
import struct
import subprocess
import sys
from datetime import datetime, timezone
from uuid import uuid4
import zipfile

ROOT=Path(__file__).resolve().parents[1]
DIST="dist-v46-v100-rc1"
RUNTIME=dict(line.split("==",1) for line in (ROOT/"backend"/"runtime-lock.txt").read_text(encoding="utf-8").splitlines() if line)
FRONTEND=("react","react-dom","scheduler","lucide-react")

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def ignore(folder,names):
    return [n for n in names if n in ("__pycache__","test","tests",".pytest_cache","site-packages","ensurepip","idlelib","tkinter") or n.endswith((".pyc",".pyo"))]

def prune_releases(out):
    """Only remove unchanged local build outputs. Never follow Windows junctions."""
    def linked(path):
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    if linked(out):
        raise ValueError("Unexpected release root")
    def fail(error):
        raise error

    builds=[]
    for archive in out.glob("CyberLife-v*.zip"):
        match=re.fullmatch(r"CyberLife-v\d+\.\d+\.\d+(?:-rc\.\d+)?-win64-(\d{8}-\d{6})-[0-9a-f]{6}\.zip",archive.name)
        checksum=archive.with_suffix(".zip.sha256")
        if match and checksum.is_file() and not linked(archive) and not linked(checksum):
            builds.append((match[1],archive,checksum))
    for _,archive,checksum in sorted(builds,reverse=True)[3:]:
        folder=archive.with_suffix("")
        try:
            if linked(folder) or not folder.is_dir():
                raise ValueError("Unexpected folder")
            if checksum.read_text("ascii").split()!=[digest(archive),archive.name]:
                raise ValueError("Checksum mismatch")
            files={}
            directories=[]
            for base,dirs,names in os.walk(folder,onerror=fail):
                directories.append(Path(base))
                for name in dirs+names:
                    if linked(Path(base)/name):
                        raise ValueError("Linked entry")
                for name in names:
                    path=Path(base)/name
                    files[path.relative_to(out).as_posix()]=path
            with zipfile.ZipFile(archive) as z:
                if folder.name+"/manifest.json" not in files or set(z.namelist())!=files.keys():
                    raise ValueError("File list changed")
                for name,path in files.items():
                    with z.open(name) as stream:
                        if hashlib.file_digest(stream,"sha256").hexdigest()!=digest(path):
                            raise ValueError("Modified file")
            for path in files.values():
                path.unlink()
            for directory in reversed(directories):
                directory.rmdir()
            archive.unlink()
            checksum.unlink()
            print("PRUNED="+folder.name)
        except (OSError,ValueError,zipfile.BadZipFile) as exc:
            print("PRUNE_WARNING",folder.name,exc,file=sys.stderr)

def build(frontend_root=None):
    if os.name!="nt" or sys.version_info[:3]!=(3,11,9) or struct.calcsize("P")!=8:
        raise RuntimeError("Build requires the locked Python 3.11.9 Windows x64 runtime")
    if sys.prefix==sys.base_prefix:
        raise RuntimeError("Use the prepared CyberLife virtual environment")
    version=json.loads((ROOT/"version.json").read_text(encoding="utf-8"))
    frontend_root=Path(frontend_root).resolve() if frontend_root else ROOT/"frontend"
    dist=frontend_root/DIST
    info=json.loads((dist/"build-info.json").read_text(encoding="utf-8"))
    if info["version"]!=version["version"] or info["stage"]!=version["stage"] or info["kind"]!="build":
        raise RuntimeError("Build frontend for the current version first")
    for name,v in RUNTIME.items():
        if metadata.version(name)!=v:
            raise RuntimeError("Runtime dependency version mismatch: "+name)
    out=ROOT/"releases"
    out.mkdir(exist_ok=True)
    label="CyberLife-v"+version["version"]+"-win64-"+datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")+"-"+uuid4().hex[:6]
    package=out/label
    package.mkdir()
    runtime=package/"runtime"
    runtime.mkdir()
    base=Path(sys.base_prefix)
    for name in ("python.exe","python3.dll","python311.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"):
        shutil.copy2(base/name,runtime/name)
    shutil.copytree(base/"DLLs",runtime/"DLLs",ignore=ignore)
    lib=runtime/"Lib"
    lib.mkdir()
    # Copy standard library only, never the base installation's third-party packages.
    for src in (base/"Lib").iterdir():
        if src.name in ignore(str(src.parent),[src.name]):
            continue
        if src.stem not in sys.stdlib_module_names:
            continue
        if src.is_dir():
            shutil.copytree(src,lib/src.name,ignore=ignore)
        elif src.is_file():
            shutil.copy2(src,lib/src.name)
    site=lib/"site-packages"
    site.mkdir()
    for name in RUNTIME:
        d=metadata.distribution(name)
        origin=Path(d.locate_file("")).resolve()
        if origin!=Path(sys.prefix,"Lib","site-packages").resolve():
            raise RuntimeError("Dependency outside CyberLife virtual environment: "+name)
        files=list(d.files or ())
        if not any("license" in str(f).lower() or "copying" in str(f).lower() for f in files):
            raise RuntimeError("Missing distribution license: "+name)
        for item in files:
            rel=Path(str(item))
            if rel.is_absolute() or ".." in rel.parts or rel.suffix in (".pyc",".pyo") or "__pycache__" in rel.parts:
                continue
            src=Path(d.locate_file(item)).resolve()
            if not src.is_relative_to(origin) or not src.is_file():
                raise RuntimeError("Invalid runtime file: "+str(item))
            target=site/rel
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(src,target)
    # _pth disables ambient Python installation, user site and PYTHONPATH.
    (runtime/"python311._pth").write_text(".\nDLLs\nLib\nLib/site-packages\n../app\n",encoding="ascii")
    shutil.copytree(ROOT/"backend"/"cyberlife",package/"app"/"cyberlife",ignore=ignore)
    shutil.copytree(dist,package/"frontend"/DIST)
    for name in ("version.json","config.example.toml"):
        shutil.copy2(ROOT/name,package/name)
    shutil.copy2(ROOT/"doc"/"deployment"/"deployment.md",package/"deployment.md")
    if version["version"]=="0.7.0-rc.1":
        shutil.copy2(ROOT/"doc"/"deployment"/"rc1_quickcheck.md",package/"rc1_quickcheck.md")
    if version["version"]=="0.7.1-rc.1":
        shutil.copy2(ROOT/"doc"/"deployment"/"v071_rc1_quickcheck.md",package/"v071_rc1_quickcheck.md")
    if version["version"]=="0.8.0-rc.1":
        shutil.copy2(ROOT/"doc"/"deployment"/"v080_rc1_quickcheck.md",package/"v080_rc1_quickcheck.md")
    if version["version"]=="0.9.0-rc.1":
        shutil.copy2(ROOT/"doc"/"deployment"/"v090_rc1_quickcheck.md",package/"v090_rc1_quickcheck.md")
    if version["version"]=="1.0.0-rc.1":
        shutil.copy2(ROOT/"doc"/"testing"/"manual_quickcheck_v100.md",package/"manual_quickcheck_v100.md")
    shutil.copy2(dist/"build-info.json",package/"build-info.json")
    licenses=package/"licenses"
    licenses.mkdir()
    web={}
    for name in FRONTEND:
        source=frontend_root/"node_modules"/name
        web[name]=json.loads((source/"package.json").read_text(encoding="utf-8"))["version"]
        locked=json.loads((ROOT/"frontend"/"package-lock.json").read_text(encoding="utf-8"))["packages"]["node_modules/"+name]["version"]
        if web[name]!=locked:
            raise RuntimeError("Frontend dependency version mismatch: "+name)
        shutil.copy2(source/"LICENSE",licenses/(name+".LICENSE.txt"))
    (package/"dependencies.json").write_text(json.dumps({"python":"3.11.9","backend":RUNTIME,"frontend":web},indent=2),encoding="utf-8")
    for name in ("Start","Stop","Restart","Backup","Restore","Verify"):
        shutil.copy2(ROOT/"release_tools"/(name+"-CyberLife.bat"),package/(name+"-CyberLife.bat"))
    shutil.copy2(ROOT/"release_tools"/"使用说明.txt",package/"使用说明.txt")
    runpy.run_path(str(ROOT/"desktop"/"build.py"))["compile_desktop"](ROOT,package/"CyberLife.exe")
    manifest={f.relative_to(package).as_posix():digest(f) for f in sorted(package.rglob("*")) if f.is_file()}
    (package/"manifest.json").write_text(json.dumps({"version":version["version"],"sha256":manifest},indent=2,ensure_ascii=False),encoding="utf-8")
    subprocess.run([str(runtime/"python.exe"),"-I","-B","-m","cyberlife","--verify-release"],cwd=package,check=True)
    archive=out/(label+".zip")
    with zipfile.ZipFile(archive,"x",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in sorted(package.rglob("*")):
            if path.is_file():
                z.write(path,label+"/"+path.relative_to(package).as_posix())
    (out/(archive.name+".sha256")).write_text(digest(archive)+"  "+archive.name+"\n",encoding="ascii")
    print("RELEASE_DIR="+str(package))
    print("RELEASE_ZIP="+str(archive))
    print("ZIP_BYTES="+str(archive.stat().st_size))
    print("ZIP_SHA256="+digest(archive))
    prune_releases(out)
    return package

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--frontend-root",type=Path)
    build(parser.parse_args().frontend_root)
