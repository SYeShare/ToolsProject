"""Compile the native tray controller using Windows' existing .NET Framework compiler."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

def compile_desktop(root,output):
    csc=Path(os.environ["WINDIR"])/"Microsoft.NET"/"Framework64"/"v4.0.30319"/"csc.exe"
    if not csc.is_file():
        raise RuntimeError("Windows .NET Framework x64 C# compiler not found")
    output.parent.mkdir(parents=True,exist_ok=True)
    icon=root/"frontend"/"src"/"cyberlife.ico"
    subprocess.run([str(csc),"/win32icon:"+str(icon),"/resource:"+str(icon)+",CyberLife.ico","/nologo","/target:winexe","/platform:x64","/optimize+","/codepage:65001","/r:System.Windows.Forms.dll","/r:System.Drawing.dll","/r:System.Web.Extensions.dll","/win32manifest:"+str(root/"desktop"/"Host.manifest"),"/out:"+str(output),str(root/"desktop"/"Host.cs")],check=True,cwd=root)
    shutil.copyfile(root/"desktop"/"Host.config",str(output)+".config")
    subprocess.run([str(output),"--self-test"],check=True,cwd=root,timeout=20)

if __name__=="__main__":
    root=Path(__file__).resolve().parents[1]
    compile_desktop(root,root/".desktop-build"/"CyberLife.exe")
    print("Desktop controller compiled and self-test passed")
