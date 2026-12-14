@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"

echo ======================================================
echo   Universal Media Parser Desktop · 一键初始化环境
echo ======================================================

where python >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [错误] 未找到 Python，请先安装 Python 3.11 / 3.12 并勾选 Add to PATH。
    pause
    exit /b 1
)

if not exist "%ROOT%.venv\Scripts\python.exe" (
    echo [1/3] 正在创建独立虚拟环境 .venv ...
    python -m venv "%ROOT%.venv"
    if %ERRORLEVEL% neq 0 (
        echo [错误] 创建虚拟环境失败。
        pause
        exit /b 1
    )
) else (
    echo [1/3] 已检测到 .venv，跳过创建。
)

echo [2/3] 正在安装 Python 依赖...
"%ROOT%.venv\Scripts\python.exe" -m pip install --upgrade pip
"%ROOT%.venv\Scripts\python.exe" -m pip install -r "%ROOT%requirements.txt"
if %ERRORLEVEL% neq 0 (
    echo [错误] 依赖安装失败，请检查网络或代理设置。
    pause
    exit /b 1
)

echo [3/3] 正在检查 FFmpeg...
where ffmpeg >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [提示] 未在 PATH 中检测到 ffmpeg。B站/YouTube 音视频合流需要安装 FFmpeg 并加入系统 PATH。
) else (
    echo [OK] FFmpeg 已就绪。
)

echo.
echo 初始化完成！你可以：
echo   - 双击「启动桌面版.bat」启动原生桌面客户端
echo   - 双击「create_shortcut.bat」在桌面生成快捷方式
echo   - 双击「启动解析器.bat」在浏览器打开 Web 工作台
echo   - 终端运行「parse.bat ^<链接^>」直接命令行下载
pause
