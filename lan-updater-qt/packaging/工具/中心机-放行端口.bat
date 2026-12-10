@echo off
REM ============================================================
REM  LAN Updater - open the control port on THIS machine
REM  Run once on the machine that runs LanUpdater.exe
REM  Requires: right click -> Run as administrator
REM ============================================================
chcp 437 >nul 2>&1
setlocal

set PORT=8787
if not "%~1"=="" set PORT=%~1

net session >nul 2>&1
if errorlevel 1 (
    echo.
    echo  [ERROR] Administrator privileges required.
    echo  Right click this file and choose "Run as administrator".
    echo.
    pause
    exit /b 1
)

echo.
echo  Opening inbound TCP port %PORT% ...
netsh advfirewall firewall delete rule name="LANUpdater port %PORT%" >nul 2>&1
netsh advfirewall firewall add rule name="LANUpdater port %PORT%" dir=in action=allow protocol=TCP localport=%PORT% >nul 2>&1

if errorlevel 1 (
    echo  [FAIL] Could not add the firewall rule.
) else (
    echo  [OK]  TCP %PORT% is open for inbound connections.
    echo.
    echo  Other machines on the LAN can now open:
    for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /C:"IPv4"') do (
        for /f "tokens=* delims= " %%b in ("%%a") do echo        http://%%b:%PORT%
    )
)

echo.
pause
