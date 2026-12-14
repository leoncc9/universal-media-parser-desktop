@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"

if not exist "%ROOT%\.venv\Scripts\pythonw.exe" (
    echo [错误] 请先运行 install.bat 初始化虚拟环境。
    pause
    exit /b 1
)

powershell -NoProfile -Command "$desktop = [Environment]::GetFolderPath('Desktop'); $lnk = Join-Path $desktop '万能解析器.lnk'; $ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut($lnk); $sc.TargetPath = '%ROOT%\.venv\Scripts\pythonw.exe'; $sc.Arguments = '\"%ROOT%\desktop_app.py\"'; $sc.WorkingDirectory = '%ROOT%'; $sc.IconLocation = '%ROOT%\assets\app.ico,0'; $sc.Description = '万能媒体解析台（18平台去水印解析与本地保存）'; $sc.Save(); Write-Host ('已创建桌面快捷方式: ' + $lnk)"
pause
