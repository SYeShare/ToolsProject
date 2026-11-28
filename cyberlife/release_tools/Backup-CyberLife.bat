@echo off
setlocal
cd /d "%~dp0"
runtime\python.exe -I -B -m cyberlife --backup-db
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
