@echo off
setlocal
cd /d "%~dp0"
title CyberLife setup
echo Preparing CyberLife local environment...
if exist ".venv\Scripts\python.exe" goto install
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" -m venv ".venv"
) else (
    py -3.11 -m venv ".venv"
)
if errorlevel 1 goto failed
:install
".venv\Scripts\python.exe" -m pip install -c backend\runtime-lock.txt -e ".\backend[dev]"
if errorlevel 1 goto failed
call npm.cmd --prefix frontend ci --no-audit --no-fund
if errorlevel 1 goto failed
call npm.cmd --prefix frontend run build
if errorlevel 1 goto failed
echo Setup completed. Run Start-CyberLife.bat.
pause
exit /b 0
:failed
echo Setup failed. Check Python 3.11, Node.js, network and the errors above.
pause
exit /b 1
