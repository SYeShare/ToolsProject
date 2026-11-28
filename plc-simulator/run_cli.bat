@echo off
rem PLC TCP concurrent simulator - CLI launcher.
rem Keep this file ASCII-only with CRLF line endings (see README).
rem Edit SCENARIO below to point at another scenario file.
set SCENARIO=scenarios/example.json
cd /d "%~dp0"

call "%~dp0_find_python.bat"
if errorlevel 1 (
    pause
    exit /b 1
)

"%PY%" -m plc_simulator.cli --scenario %SCENARIO% --duration 300 --csv result.csv
pause
