@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m harness desktop %*
) else (
    python -m harness desktop %*
)
if errorlevel 1 pause
