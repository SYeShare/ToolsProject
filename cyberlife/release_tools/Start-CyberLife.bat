@echo off
setlocal
cd /d "%~dp0"
runtime\python.exe -I -B -m cyberlife --verify-release
if errorlevel 1 (pause & exit /b 1)
runtime\python.exe -I -B -m cyberlife --ui --open-browser
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
