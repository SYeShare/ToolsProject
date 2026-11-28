@echo off
REM ============================================================
REM  LAN Updater - prepare this TARGET machine
REM  Run once on every industrial PC that will receive updates.
REM  Requires: right click -> Run as administrator
REM ============================================================
chcp 437 >nul 2>&1
setlocal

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
echo  ============================================
echo   LAN Updater - target machine preparation
echo  ============================================
echo.

echo  [1/5] Ensure admin shares for all fixed drives ...
reg add "HKLM\SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters" /v AutoShareWks /t REG_DWORD /d 1 /f >nul 2>&1
for %%d in (C D E F G H) do (
    if exist %%d:\ (
        net share %%d$ >nul 2>&1
        if errorlevel 1 (
            net share %%d$=%%d:\ /grant:administrators,FULL >nul 2>&1
            if errorlevel 1 (
                echo        %%d$ could not be created - check permissions
            ) else (
                echo        %%d$ created -^> %%d:\
            )
        ) else (
            echo        %%d$ already exists
        )
    )
)

echo  [2/4] Allow remote admin token for local accounts ...
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System" /v LocalAccountTokenFilterPolicy /t REG_DWORD /d 1 /f >nul 2>&1
echo        LocalAccountTokenFilterPolicy = 1

echo  [3/4] Open firewall for file sharing ...
netsh advfirewall firewall add rule name="LANUpdater SMB 445" dir=in action=allow protocol=TCP localport=445 >nul 2>&1
netsh advfirewall firewall add rule name="LANUpdater SMB 139" dir=in action=allow protocol=TCP localport=139 >nul 2>&1
netsh advfirewall firewall add rule name="LANUpdater ICMP" dir=in action=allow protocol=icmpv4:8,any >nul 2>&1
echo        TCP 445 / 139 / ICMP echo allowed

echo  [4/5] Service status ...
sc query LanmanServer | findstr /C:"RUNNING" >nul
if errorlevel 1 (
    net start LanmanServer >nul 2>&1
    echo        LanmanServer started
) else (
    echo        LanmanServer already running
)

echo  [5/5] Checking account password ...
set PWDSTATE=UNKNOWN
for /f "delims=" %%r in ('powershell -NoProfile -Command "$o=Get-LocalUser -Name $env:USERNAME -ErrorAction SilentlyContinue; if ($o -and -not $o.PasswordLastSet) { 'BLANK' } else { 'SET' }"') do set PWDSTATE=%%r
if "%PWDSTATE%"=="BLANK" (
    echo        [WARN] this account has NO password.
    echo               Windows blocks network logon for blank passwords,
    echo               Administrator included, so SMB push will fail.
    echo               Run the password script in this folder once, then retry.
) else (
    echo        password is set - ok
)

echo.
echo  --------------------------------------------
echo   Done. Now verify from the control machine:
echo     net use \\%COMPUTERNAME%\D$ /user:administrator
echo   or just click the "Test" button in LAN Updater.
echo.
echo   NOTE: the account used for the connection must
echo         have a NON-EMPTY password.
echo  --------------------------------------------
echo.
pause
