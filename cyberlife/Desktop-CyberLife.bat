@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if /i "%~1"=="--build-only" goto build
if not "%~1"=="" (
    echo Usage: Desktop-CyberLife.bat [--build-only]
    exit /b 2
)
if not exist ".desktop-build\CyberLife.exe" goto build
if not exist ".desktop-build\CyberLife.exe.config" goto build
goto launch

:build
if not exist ".venv\Scripts\python.exe" (
    echo Run Prepare-CyberLife.bat first.
    goto failed
)
".venv\Scripts\python.exe" desktop\build.py
if errorlevel 1 goto failed
if /i "%~1"=="--build-only" exit /b 0

:launch
start "" ".desktop-build\CyberLife.exe"
if errorlevel 1 goto failed
exit /b 0

:failed
if "%~1"=="" pause
exit /b 1
