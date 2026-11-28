@echo off
setlocal
cd /d "%~dp0"
if not exist ".desktop-build\CyberLife.exe" (echo Run Build-Desktop.bat first. & pause & exit /b 1)
start "" ".desktop-build\CyberLife.exe"
