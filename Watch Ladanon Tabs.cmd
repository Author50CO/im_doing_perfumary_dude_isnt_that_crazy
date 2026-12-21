@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "watch_ladanon_tabs.py"
) else (
  py -3 "watch_ladanon_tabs.py"
)
if errorlevel 1 pause
