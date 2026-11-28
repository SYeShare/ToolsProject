@echo off
setlocal
cd /d "%~dp0"
runtime\python.exe -I -B -m cyberlife --stop
if errorlevel 1 (pause & exit /b 1)
exit /b 0
