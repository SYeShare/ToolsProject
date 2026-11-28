@echo off
setlocal
cd /d "%~dp0"
runtime\python.exe -I -B -m cyberlife --verify-release
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
