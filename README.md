# ⚡ Universal Media Parser Desktop（万能媒体解析台）

把热门多平台无水印解析引擎搬到 **Windows 本机桌面**：提供 **原生轻量桌面客户端（Edge WebView2）+ 浏览器 Web 工作台 + 命令行 CLI** 三合一形态，纯本地解析、零大模型/API 费用，一键无水印预览与归档保存。

## ✨ 核心特性

- **18 个主流平台开箱即用**：支持直接粘贴单条链接、批量多条链接，或 App 整段分享文案自动提取解析。
- **默认最高画质 & 多档清晰度切换**：解锁了原 Bot 插件的 `720P` 上限，默认优先拉取 `原画 / 最高可用 (4K/8K)`，主界面与设置页均可一键切换 `原画最高 / 4K / 1080P 60帧 / 1080P / 720P / 480P` 与 B 站编码优先级（`AVC / HEV / AV1`）。
- **原生轻量桌面客户端（非 Electron）**：基于 Windows 内置 Edge WebView2（`pywebview`），暗黑标题栏、自定义图标、无黑框启动；支持 **Win32 原生剪贴板读取** 与 **原生文件夹选择对话框**；关闭窗口自动清理内嵌服务不留残留。
- **所见即所得本地工作台**：页面内直接无水印播放视频（支持进度拖拽 Seeking）、音频试听、高清灯箱看图集、生成精美信息渲染卡片 PNG、自动归档至 `平台/日期_作者_标题/` 并附带 `info.txt` 元数据。
- **智能代理与隐私保护**：自动读取 Windows 当前系统代理，国内平台默认直连、海外平台默认走代理；所有 Cookie 与配置仅保存在本机 `config.json`（已加入 `.gitignore`），绝不上传，前端亦不回显明文 Cookie。
- **历史记录与缓存管理**：SQLite WAL 持久化历史搜索与按平台筛选，一键清理临时预览缓存而不影响已保存媒体。

## 🌐 支持平台一览（18 平台默认启用）

| 分组 | 平台 | 默认网络 | 说明 |
|---|---|---|---|
| **国内** | 哔哩哔哩 (B站) | 直连 | DASH 音视频 FFmpeg 无损合流；填 Cookie 解锁 1080P+/4K/8K |
| **国内** | 抖音 / 小红书 / 微博 / 快手 | 直连 | 无水印视频/实况图/高清图集；小红书填 Cookie 可去部分水印 |
| **国内** | 小黑盒 / 知乎 / A站 / 网易云 / NGA / CPP / 微信视频号 | 直连 | 知乎需填 Cookie；微信视频号需填元宝 Cookie |
| **海外** | X (Twitter) / YouTube / TikTok / Instagram / Pixiv / Iwara | 走本地代理 | YouTube/Instagram/Pixiv 按需填 Cookie；支持原画最高清晰度 |

> 另内置 QQ 空间解析器（默认关闭，可在设置页手动配置 Cookie 后启用）。

## 🚀 快速开始（Windows）

### 前置条件
- **Python 3.11 / 3.12**（安装时勾选 `Add Python to PATH`）
- **FFmpeg**（用于 B 站 / YouTube 等音视频 DASH 无损合流，建议将 `ffmpeg.exe` 所在 `bin` 目录加入系统 `PATH`）

### 1. 一键安装
```bat
git clone https://github.com/leoncc9/universal-media-parser-desktop.git
cd universal-media-parser-desktop
install.bat
```

### 2. 三种使用方式
- **原生桌面客户端（推荐）**：
  - 双击 **`启动桌面版.bat`** 启动独立桌面窗口；
  - 双击 **`create_shortcut.bat`** 可自动在桌面生成带图标的 **「万能解析器」** 快捷方式。
- **浏览器 Web 工作台**：
  - 双击 **`启动解析器.bat`**，自动启动本地服务 `http://127.0.0.1:8780` 并打开默认浏览器。
- **命令行 CLI (`parse.bat`)**：
  ```bat
  :: 解析并自动保存到配置的下载目录
  parse.bat "https://www.bilibili.com/video/BV1GJ411x7h7"

  :: 读取 Windows 剪贴板链接，按最高画质下载并打开保存目录
  parse.bat --clip --quality best --open

  :: 临时指定输出目录并生成信息渲染卡片 PNG
  parse.bat --out "D:\Downloads\Temp" --card "抖音/小红书/B站分享文案..."

  :: 查看已启用的平台列表
  parse.bat --platforms
  ```

## ⚙️ 配置说明

- 首次运行会自动在项目根目录生成本机私有配置 `config.json`（不纳入 Git）：
  - **保存目录**：默认为当前用户 `Downloads\UniversalParser`（可通过环境变量 `PARSER_DOWNLOAD_DIR` 或界面设置页随时更改）。
  - **本地代理**：自动探测 Windows 系统代理，可在设置页随时修改或留空直连，每个平台支持独立开关“走代理”。
  - **Cookie**：直接在「平台与代理设置」对应平台填入并点保存即可热重载生效。

## 🧪 运行测试

```bat
set PYTHONPATH=.
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 🙏 致谢与协议

- 本项目核心多平台解析模块基于 [Zhalslar/astrbot_plugin_parser](https://github.com/Zhalslar/astrbot_plugin_parser)（MIT License）进行 Windows 桌面独立化适配与高画质解锁。
- 本仓库代码遵循 [MIT License](LICENSE)，仅供个人学习与离线备份使用，请尊重各平台内容创作者版权。
