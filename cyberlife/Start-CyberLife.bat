@echo off
setlocal
cd /d "%~dp0"
title CyberLife
if not exist ".venv\Scripts\python.exe" goto prepare
if not exist "frontend\dist-v28-comfy-image-generation\index.html" goto prepare
".venv\Scripts\python.exe" -m cyberlife --ui --open-browser
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo CyberLife exited with error %RC%. Check the output above.
    pause
)
exit /b %RC%
:prepare
echo CyberLife is not prepared. Run Prepare-CyberLife.bat first.
pause
exit /b 1
