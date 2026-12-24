@echo off
setlocal
cd /d "%~dp0"
title GTA5 Navigation - DeepSeek + Qwen
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -X utf8 -m agent.windows
) else if exist "D:\Anaconda\python.exe" (
    "D:\Anaconda\python.exe" -B -X utf8 -m agent.windows
) else (
    where py >nul 2>&1
    if errorlevel 1 (
        python -B -X utf8 -m agent.windows
    ) else (
        py -3 -B -X utf8 -m agent.windows
    )
)
pause
