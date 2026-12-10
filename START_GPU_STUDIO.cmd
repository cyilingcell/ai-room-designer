@echo off
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" "%~dp0tools\connect_gpu.py"
if errorlevel 1 pause
