@echo off
cd /d "%~dp0"
if exist "runtime\python\pythonw.exe" (
  start "" "runtime\python\pythonw.exe" main.py
) else (
  start "" ".venv\Scripts\pythonw.exe" main.py
)
