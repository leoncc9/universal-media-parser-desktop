@echo off
setlocal
set "ROOT=%~dp0"
start "" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%desktop_app.py"
