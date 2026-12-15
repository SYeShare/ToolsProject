@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not "%~2"=="" goto usage
set "MODE="
if /i "%~1"=="--build-only" set "MODE=--build-only"
if not "%~1"=="" if not defined MODE if /i not "%~1"=="--prepare-only" goto usage
if not exist ".venv\Scripts\python.exe" (
    echo Run Prepare-CyberLife.bat first.
    goto failed
)
".venv\Scripts\python.exe" -B desktop\prepare.py %MODE%
if errorlevel 1 goto failed
if not "%~1"=="" exit /b 0

start "" ".desktop-build\CyberLife.exe"
if errorlevel 1 goto failed
exit /b 0

:usage
echo Usage: Desktop-CyberLife.bat [--build-only ^| --prepare-only]
exit /b 2

:failed
if "%~1"=="" pause
exit /b 1
