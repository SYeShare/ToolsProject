@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "FILE=%~1"
if not defined FILE set /p "FILE=Enter backup file path (without quotes): "
if not defined FILE exit /b 1
choice /C YN /N /M "Replace database and revoke external grants? [Y/N] "
if errorlevel 2 exit /b 1
runtime\python.exe -I -B -m cyberlife --restore-db "%FILE%" --confirm-restore
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
