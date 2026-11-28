@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_qt.ps1" -UpdateRelease %*
set "update_result=%errorlevel%"
if not "%update_result%"=="0" echo Update failed. See the output above.
pause
exit /b %update_result%
