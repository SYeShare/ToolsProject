@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Prepare CyberLife first. & pause & exit /b 1)
".venv\Scripts\python.exe" desktop\build.py
if errorlevel 1 (pause & exit /b 1)
