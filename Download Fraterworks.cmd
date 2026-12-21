@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
 start "" ".venv\Scripts\pythonw.exe" "%~dp0download_fraterworks.py"
) else (
 py "%~dp0download_fraterworks.py"
 pause
)
