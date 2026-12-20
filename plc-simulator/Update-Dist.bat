@echo off
rem Update the existing portable package; keep this file ASCII + CRLF.
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=%~dp0dist\plc-simulator\runtime\python.exe"
if not exist "%PY%" (
    echo [ERROR] Portable runtime missing. Build the full package first.
    goto :fail
)
if not exist "%~dp0..\toolver\toolver.py" (
    echo [ERROR] Version tool missing.
    goto :fail
)
echo [INFO] Close the simulator completely, including the tray and CLI.
echo [INFO] Only missing scenarios are added. Existing scenarios are preserved.
echo [INFO] The runtime, last_session.json and root result.csv are preserved.
echo Press any key to update, or close this window to cancel.
pause >nul
rem Use Unicode escapes to locate the Chinese-named build script in ASCII cmd.
"%PY%" -B -c "import sys,runpy; sys.path.insert(0,r'..\toolver'); import toolver; runpy.run_path('\u6253\u5305\u4fbf\u643a\u7248.py',run_name='__main__')" --sync-only
if errorlevel 1 goto :fail
"%PY%" -B "%~dp0..\toolver\toolver.py" verify plc-simulator
if errorlevel 1 goto :fail
echo [OK] Updated and manifest verified: dist\plc-simulator
echo [INFO] Version number unchanged unless version.json was updated first.
pause
exit /b 0

:fail
echo [ERROR] Update failed. Do not deploy this package until fixed.
pause
exit /b 1
