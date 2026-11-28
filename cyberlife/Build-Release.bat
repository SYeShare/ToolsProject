@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Prepare development environment first. & exit /b 1)
call npm.cmd --prefix frontend run build
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" release_tools\build_release.py
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
