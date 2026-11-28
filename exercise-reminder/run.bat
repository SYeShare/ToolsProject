@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 工位微动启动器

set "PYW="

rem 1) 同目录 python_exe.txt 手工指定优先
if exist "python_exe.txt" (
    for /f "usebackq delims=" %%P in ("python_exe.txt") do (
        if not defined PYW set "PYW=%%~P"
    )
    if defined PYW if not exist "!PYW!" set "PYW="
)

rem 2) PATH 里的 pyw / pythonw
if not defined PYW where pyw >nul 2>nul && set "PYW=pyw"
if not defined PYW where pythonw >nul 2>nul && set "PYW=pythonw"

rem 3) 常见安装位置
if not defined PYW (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if not defined PYW if exist "%%D\pythonw.exe" set "PYW=%%D\pythonw.exe"
    )
)

rem 4) 本机兜底：WorkBuddy 内置解释器
if not defined PYW (
    for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do (
        if not defined PYW if exist "%%D\pythonw.exe" set "PYW=%%D\pythonw.exe"
    )
)

if not defined PYW goto nopython

start "DeskMove" "!PYW!" "main.py"
exit /b 0

:nopython
echo.
echo   [X] 找不到 Python 解释器，程序无法启动。
echo.
echo   任选一种解决办法：
echo     1. 安装 Python 3.10+ 并勾选 "Add python.exe to PATH"
echo     2. 在本目录新建 python_exe.txt，只写一行 pythonw.exe 完整路径
echo     3. 改用打包好的 DeskMove.exe（不依赖 Python）
echo.
pause
exit /b 1
