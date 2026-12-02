"""Bounded local Windows speech engine; no shell interpolation or network client."""
import asyncio
import base64
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import wave

from .assets import inspect_wav, AssetError

MAX_CLIP_BYTES=4*1024*1024
MAX_TOTAL_BYTES=64*1024*1024
MOCK_VOICES=("mock-soft","mock-bright")
SAMPLE_TEXT="你好，很高兴与你交流。"

_SCRIPT=r'''
$ErrorActionPreference="Stop"
[Console]::InputEncoding=New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Speech
$r=[Console]::In.ReadToEnd() | ConvertFrom-Json
$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voices=@($s.GetInstalledVoices() | Where-Object {$_.Enabled} | ForEach-Object { @{id=$_.VoiceInfo.Name;language=$_.VoiceInfo.Culture.Name} })
  if ($r.op -eq 'list') { ConvertTo-Json -InputObject $voices -Compress }
  elseif ($r.op -eq 'speak') {
    if (-not ($voices | Where-Object {$_.id -ceq [string]$r.voice})) {throw 'Voice unavailable'}
    $s.SelectVoice([string]$r.voice)
    $s.Rate=[int]$r.rate
    $ms=New-Object IO.MemoryStream
    try {
      $s.SetOutputToWaveStream($ms)
      $s.Speak([string]$r.text)
      $s.SetOutputToNull()
      if ($ms.Length -gt 4194304) {throw 'Audio exceeds bound'}
      [Console]::Write([Convert]::ToBase64String($ms.ToArray()))
    } finally {$ms.Dispose()}
  } else {throw 'Unsupported operation'}
} finally {$s.Dispose()}
'''

def windows_available():
    return os.name=="nt" and _exe().is_file()

def _exe():
    return Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"

def _run(payload):
    if not windows_available():raise RuntimeError("Windows speech unavailable")
    encoded=base64.b64encode(_SCRIPT.encode("utf-16le")).decode("ascii")
    # Only fixed script is in argv; text and voice are data on stdin. No SSML.
    proc=subprocess.run([str(_exe()),"-NoLogo","-NoProfile","-NonInteractive","-EncodedCommand",encoded],input=json.dumps(payload,ensure_ascii=True).encode("ascii"),capture_output=True,timeout=25,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if proc.returncode or len(proc.stdout)>6*1024*1024:raise RuntimeError("Windows speech failed")
    return proc.stdout.decode("utf-8-sig").strip()

async def _bounded_run(payload):
    task=asyncio.create_task(asyncio.to_thread(_run,payload))
    try:return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Keep the single-operation guard until the bounded child has exited.
        try:await asyncio.shield(task)
        except Exception:pass
        raise

async def voices():
    data=json.loads(await _bounded_run({"op":"list"}))
    if not isinstance(data,list):raise RuntimeError("Invalid Windows voices")
    return [{"id":v["id"],"language":v["language"]} for v in data[:100] if isinstance(v,dict) and isinstance(v.get("id"),str) and 0<len(v["id"])<=128 and isinstance(v.get("language"),str)]

def mock_audio(voice,rate):
    if voice not in MOCK_VOICES:raise ValueError("Unsupported simulated voice")
    hz=330 if voice=="mock-soft" else 520
    samples=int(16000*.45*(1-rate*.06))
    out=io.BytesIO()
    with wave.open(out,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h",int(2500*math.sin(2*math.pi*hz*i/16000)*min(1,i/300,(samples-i)/300))) for i in range(samples)))
    return out.getvalue()

def validate_clip(data):
    if len(data)>MAX_CLIP_BYTES:raise AssetError("Audio exceeds bound")
    return inspect_wav(data)

async def synthesize(provider,voice,rate,text):
    if provider=="mock":
        return mock_audio(voice,rate)
    if provider!="windows":raise RuntimeError("Unsupported provider")
    raw=await _bounded_run({"op":"speak","voice":voice,"rate":rate,"text":text})
    data=base64.b64decode(raw,validate=True)
    validate_clip(data)
    return data
