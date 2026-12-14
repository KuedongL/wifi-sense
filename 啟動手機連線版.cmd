@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" web\serve.py --port 8081 --host 0.0.0.0 --open
if errorlevel 1 pause
