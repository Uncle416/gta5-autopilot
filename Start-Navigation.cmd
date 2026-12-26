@echo off
setlocal
cd /d "%~dp0"
title GTA5 Navigation - DeepSeek + Qwen
set "PY=python"
where py >nul 2>&1 && set "PY=py -3"
if exist "D:\Anaconda\python.exe" set "PY="D:\Anaconda\python.exe""
if exist ".venv\Scripts\python.exe" set "PY=".venv\Scripts\python.exe""
%PY% -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if errorlevel 1 (
    echo Python 3.9 or newer was not found.
    echo Get it from https://www.python.org/downloads/windows/ and tick "Add python.exe to PATH" while installing.
    echo Then start this file again.
    pause
    exit /b 1
)
%PY% -B -X utf8 -m agent.windows
pause
