@echo off
rem Locate a usable Python interpreter for the launchers in this folder.
rem On success sets PY (either "py" or a full path) plus PYW (the matching
rem windowless GUI interpreter, when one exists) and returns 0; otherwise
rem prints a diagnosis and returns 1.
rem
rem Usage:  _find_python.bat         - any working Python (CLI mode)
rem         _find_python.bat gui     - only an interpreter that can import
rem                                    PySide6 (GUI mode)
rem
rem Keep this file ASCII-only with CRLF line endings: cmd.exe mis-parses
rem UTF-8 comments combined with LF line endings.
rem
rem Why GUI mode probes the import instead of trusting the first "python":
rem a machine usually has several interpreters and only one of them carries
rem PySide6. Taking the first one on PATH made run_gui.bat abort with
rem "import check failed" while a perfectly usable interpreter sat one PATH
rem entry further down. Probe each candidate, keep the first that imports.
rem
rem Why this file exists at all: on a machine without a real Python install,
rem "python" resolves to the 0-byte Microsoft Store alias stub under
rem WindowsApps. That stub exits silently, so the launcher window just sits at
rem "pause" and nothing ever appears - the "double-click does nothing" symptom.

setlocal
set "NEED_GUI="
if /i "%~1"=="gui" set "NEED_GUI=1"
set "PY="
set "PYW="

rem 0) portable runtime shipped next to this script (offline / no-Python machine)
call :try "%~dp0runtime\python.exe"

rem 1) every "python" on PATH, skipping the Microsoft Store alias stub
for /f "delims=" %%I in ('where python 2^>nul') do call :try "%%I"

rem 2) the py launcher, if installed
if not defined PY call :try_launcher

rem 3) bundled portable Python of the local toolchain
for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do call :try "%%D\python.exe"

if defined PY (
    echo [INFO] Python interpreter: %PY%
    if defined PYW echo [INFO] Windowless GUI interpreter: %PYW%
    endlocal & set "PY=%PY%" & set "PYW=%PYW%"
    exit /b 0
)

if defined NEED_GUI (
    echo [ERROR] No Python with PySide6 found on this machine.
    echo         Tried the bundled runtime, every "python" on PATH, the py
    echo         launcher and %%USERPROFILE%%\.workbuddy\binaries\python.
    echo         Install it for the interpreter you want to use:
    echo             python -m pip install -r requirements.txt
    endlocal
    exit /b 1
)

echo [ERROR] No usable Python interpreter found on this machine.
echo         "python" on PATH is only the Microsoft Store alias stub.
echo         Install Python 3.11+ and add it to PATH, then run:
echo             pip install -r requirements.txt
endlocal
exit /b 1

rem --------------------------------------------------------------- helpers
:try
if defined PY exit /b 0
set "CAND=%~1"
if not exist "%CAND%" exit /b 0
rem Skip the Microsoft Store alias stub (...\WindowsApps\python.exe). Compare the
rem directory text instead of piping into find.exe: find.exe is not guaranteed to
rem be the one on PATH and a failed lookup must not decide the outcome.
set "CDIR=%~dp1"
if /i "%CDIR:~-12%"=="\WindowsApps\" exit /b 0
if defined NEED_GUI (
    "%CAND%" -c "import PySide6" >nul 2>&1
    if errorlevel 1 exit /b 0
)
set "PY=%CAND%"
if exist "%CDIR%pythonw.exe" set "PYW=%CDIR%pythonw.exe"
exit /b 0

:try_launcher
where py >nul 2>nul
if errorlevel 1 exit /b 0
if defined NEED_GUI (
    py -c "import PySide6" >nul 2>&1
    if errorlevel 1 exit /b 0
)
set "PY=py"
where pyw >nul 2>nul
if not errorlevel 1 set "PYW=pyw"
exit /b 0
