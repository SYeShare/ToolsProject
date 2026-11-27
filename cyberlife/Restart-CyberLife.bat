@echo off
setlocal
cd /d "%~dp0"
call Stop-CyberLife.bat
if errorlevel 1 exit /b 1
call Start-CyberLife.bat
