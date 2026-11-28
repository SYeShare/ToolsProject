# LAN Updater Qt - build script
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\build_qt.ps1
#   powershell -ExecutionPolicy Bypass -File .\build_qt.ps1 -Onedir     (faster start)
#   powershell -ExecutionPolicy Bypass -File .\build_qt.ps1 -Python C:\Python312\python.exe
#
# The backend lives in ../lan-updater/app - --paths makes PyInstaller pick it up
# so the produced exe is self-contained.

param(
    [switch]$SkipInstall,
    [switch]$Onedir,
    [string]$Python = "",
    [switch]$UpdateRelease
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
if ($UpdateRelease -and $Onedir) {
    throw "-UpdateRelease requires a single-file build."
}

Write-Host "== LAN Updater Qt build ==" -ForegroundColor Cyan

$buildVenv = Join-Path $PSScriptRoot ".build-venv"
$venvPython = Join-Path $buildVenv "Scripts\python.exe"
$localConfig = Join-Path $PSScriptRoot "build-python.local"

function Resolve-Python {
    param([string]$Explicit)
    $candidates = @()
    if ($Explicit) { $candidates += $Explicit }
    if ($env:LANUPD_PY) { $candidates += $env:LANUPD_PY }
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) { $candidates += $venvPython }
    if (Test-Path -LiteralPath $localConfig -PathType Leaf) {
        $localPython = Get-Content -LiteralPath $localConfig -Encoding UTF8 -TotalCount 1
        if ($localPython) { $candidates += $localPython.Trim() }
    }
    $candidates += @("py", "python")
    if ($env:LOCALAPPDATA) {
        $installRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"
        $candidates += @(Get-ChildItem -LiteralPath $installRoot -Directory -Filter "Python*" -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName "python.exe" })
    }

    foreach ($candidate in $candidates) {
        try {
            $probe = @(& $candidate -B -c "import sys; print(sys.executable); print(sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3, 9) else 1)" 2>$null)
            if ($LASTEXITCODE -eq 0 -and $probe.Count -eq 2) {
                return @{ Exe = $probe[0]; Version = $probe[1] }
            }
        } catch { }
    }
    return $null
}

function Test-BuildDependencies {
    param([string]$Executable)
    try {
        $null = & $Executable -B -c "import PySide6, PyInstaller, _pyinstaller_hooks_contrib" 2>$null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

$found = Resolve-Python -Explicit $Python
if (-not $found) {
    throw "No working Python 3.9+ found. Set its full path in build-python.local or pass -Python <path>."
}
$pyExe = $found.Exe
Write-Host ("Found Python {0}: {1}" -f $found.Version, $pyExe)
if (-not (Test-BuildDependencies -Executable $pyExe)) {
    if ($SkipInstall) {
        throw "Build dependencies missing for $pyExe. Run again without -SkipInstall."
    }

    if ($pyExe -ne $venvPython) {
        Write-Host "Preparing build environment: $buildVenv"
        & $pyExe -m venv $buildVenv
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
            throw "Could not create the build environment using $pyExe."
        }
        $pyExe = $venvPython
    }

    Write-Host "Installing build dependencies into $buildVenv ..." -ForegroundColor Yellow
    & $pyExe -m pip install PySide6 PyInstaller pyinstaller-hooks-contrib
    if ($LASTEXITCODE -ne 0) {
        throw "Build dependency installation failed (exit $LASTEXITCODE). See pip output above."
    }
    if (-not (Test-BuildDependencies -Executable $pyExe)) {
        throw "Build dependencies could not be imported from $pyExe."
    }
}
Write-Host "Build Python: $pyExe"

$coreDir = Join-Path (Split-Path $PSScriptRoot -Parent) "lan-updater"
if (-not (Test-Path (Join-Path $coreDir "app"))) {
    throw "backend not found: $coreDir\app"
}
Write-Host "backend: $coreDir"

$mode = if ($Onedir) { "--onedir" } else { "--onefile" }
$pyargs = @(
    "--noconfirm",
    "--clean",
    $mode,
    "--windowed",
    "--name", "LanUpdaterQt",
    "--paths", $coreDir,
    "--add-data", "$PSScriptRoot\version.json;.",
    "--distpath", "dist",
    "--workpath", "build"
)
$iconPath = Join-Path $PSScriptRoot "app.ico"
if (Test-Path $iconPath) {
    $pyargs += @("--icon", $iconPath)      # 由 make_icon.py 生成，多尺寸
}
$pyargs += "main.py"

Write-Host "Building ($mode) ..." -ForegroundColor Yellow
& $pyExe -m PyInstaller @pyargs
if ($LASTEXITCODE -ne 0) { throw "build failed (exit $LASTEXITCODE), scroll up for PyInstaller output" }

$exe = Join-Path $PSScriptRoot "dist\LanUpdaterQt.exe"
if (Test-Path $exe) {
    $size = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host ""
    Write-Host "OK: $exe ($size MB)" -ForegroundColor Green
} else {
    Write-Host "OK, output in dist" -ForegroundColor Green
}

if ($UpdateRelease) {
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
        throw "Build output missing: $exe"
    }
    & $pyExe (Join-Path $PSScriptRoot "make_release_qt.py") --update-existing
    if ($LASTEXITCODE -ne 0) {
        throw "Release folder update failed (exit $LASTEXITCODE)."
    }
}
