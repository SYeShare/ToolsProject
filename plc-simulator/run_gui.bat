@echo off
rem PLC TCP concurrent simulator - GUI launcher.
rem Keep this file ASCII-only with CRLF line endings (see README).
rem
rem The GUI is started detached through pythonw.exe (no console), so this
rem window closes immediately and closing it later cannot kill the app.
rem
rem The GUI is single-instance: clicking this script again while it runs does
rem not open a second window - the running window is brought to the front and
rem the new process exits (see plc_simulator\instance.py).
cd /d "%~dp0"

rem "gui" makes the probe skip interpreters that cannot import PySide6, so a
rem machine-wide Python 3.x without PySide6 on PATH no longer wins by accident.
call "%~dp0_find_python.bat" gui
if errorlevel 1 (
    pause
    exit /b 1
)

rem Pre-flight check: a detached pythonw process has no console, so a broken
rem dependency would die silently. Validate the imports here first.
"%PY%" -c "import PySide6, plc_simulator.gui" 2>nul
if errorlevel 1 (
    echo [ERROR] Cannot start the GUI - import check failed.
    echo         Interpreter: %PY%
    echo         Fix with:   "%PY%" -m pip install -r requirements.txt
    echo.
    "%PY%" -c "import PySide6, plc_simulator.gui"
    echo.
    pause
    exit /b 1
)

rem Restore the previous session: last_session.json (written when the window
rem closes) already holds the scenario as it was, so do NOT force a scenario
rem here - otherwise the snapshot is bypassed on every launch. Only a first
rem launch (no snapshot yet) falls back to the bundled example.
rem Override explicitly: run_gui.bat --scenario scenarios\example.json
set "DEFAULT_SCENARIO="
rem Only when the caller passed nothing AND there is no snapshot yet.
if "%~1"=="" if not exist "%~dp0last_session.json" set "DEFAULT_SCENARIO=--scenario scenarios/example.json"

if defined PYW (
    start "" "%PYW%" -m plc_simulator.gui %DEFAULT_SCENARIO% %*
    exit /b 0
)

rem Fallback: no windowless interpreter available, keep the console attached.
"%PY%" -m plc_simulator.gui %DEFAULT_SCENARIO% %*
pause
