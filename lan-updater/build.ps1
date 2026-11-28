# LAN Updater - build script
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
#   powershell -ExecutionPolicy Bypass -File .\build.ps1 -Onedir
#   powershell -ExecutionPolicy Bypass -File .\build.ps1 -SkipInstall

param(
    [switch]$SkipInstall,
    [switch]$Onedir
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

Write-Host "== LAN Updater build ==" -ForegroundColor Cyan

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    throw "python not found. Install Python 3.9+ and enable 'Add to PATH'."
}
$ver = & python --version 2>&1
Write-Host "$ver"

if (-not $SkipInstall) {
    Write-Host "Installing PyInstaller ..." -ForegroundColor Yellow
    & python -m pip install --upgrade pip --quiet
    & python -m pip install pyinstaller --quiet
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller install failed" }
}

$mode = if ($Onedir) { "--onedir" } else { "--onefile" }
$pyargs = @(
    "--noconfirm",
    "--clean",
    $mode,
    "--name", "LanUpdater",
    "--add-data", "web;web",
    "--add-data", "agent;agent",
    "--add-data", "version.json;.",
    "--console",
    "--distpath", "dist",
    "--workpath", "build",
    "run.py"
)

Write-Host "Building ($mode) ..." -ForegroundColor Yellow
& python -m PyInstaller @pyargs
if ($LASTEXITCODE -ne 0) { throw "build failed" }

# ship the device-side script next to the exe
$dist = Join-Path $PSScriptRoot "dist"
if (Test-Path (Join-Path $PSScriptRoot "agent")) {
    Copy-Item -Path (Join-Path $PSScriptRoot "agent\*") -Destination $dist -Recurse -Force
}
$readme = Join-Path $PSScriptRoot "README.md"
if (Test-Path $readme) {
    Copy-Item -Path $readme -Destination $dist -Force -ErrorAction SilentlyContinue
}

$exe = Join-Path $dist "LanUpdater.exe"
if (Test-Path $exe) {
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host ""
    Write-Host "OK: $exe ($size MB)" -ForegroundColor Green
    Write-Host "First run creates data\ and logs\ next to the exe. Keep them."
} else {
    Write-Host "OK, output in $dist" -ForegroundColor Green
}
