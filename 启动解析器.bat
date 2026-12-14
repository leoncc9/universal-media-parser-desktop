@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "ROOT=%~dp0"
set "PORT=8780"
if exist "D:\ffmpeg\bin" set "PATH=D:\ffmpeg\bin;%PATH%"

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 'http://127.0.0.1:%PORT%/api/health'; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [万能解析器] 服务已在 http://127.0.0.1:%PORT% 运行，正在打开浏览器...
    start "" "http://127.0.0.1:%PORT%/"
    exit /b 0
)

echo ==================================================
echo   本机万能媒体解析工作台 (18 平台 · 零 AI 消耗)
echo   地址: http://127.0.0.1:%PORT%/
echo   按 Ctrl+C 关闭服务
echo ==================================================
"%ROOT%.venv\Scripts\python.exe" "%ROOT%server.py" --port %PORT% --open
pause
