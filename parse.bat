@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "ROOT=%~dp0"
if exist "D:\ffmpeg\bin" set "PATH=D:\ffmpeg\bin;%PATH%"
"%ROOT%.venv\Scripts\python.exe" "%ROOT%cli.py" %*
