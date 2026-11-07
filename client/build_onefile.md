# Windows 单文件 EXE

Windows 版使用 PyInstaller onefile 构建，必须在 Windows 上运行打包脚本（不能从 macOS 交叉构建 Windows EXE）。脚本默认使用 Python 3.12 x64，并输出 `dist\视频助手.exe`：

```bat
build_windows.bat
```

需要 Python Launcher（`py`）和网络连接，以创建虚拟环境、安装 Python 依赖并下载 FFmpeg。新发版时，在客户端源码目录执行一次 `python tools/bump_version.py`，再把同一份源码用于 Mac 和 Windows 打包。两个打包脚本都读取 `app/branding.py` 中的版本，重试打包沿用同一版本。EXE 同时按版本号保存（例如 `视频助手-1.0.4.exe`），并保留 `视频助手.exe` 作为最新版固定文件名。打包脚本使用 BtbN FFmpeg Builds 的 FFmpeg 9.0 GPLv3 静态版，下载 `checksums.sha256` 并核对 ZIP 的 SHA-256。FFmpeg 与 ffprobe 被嵌入 onefile EXE，启动时由 PyInstaller 解压到临时目录，不需要用户另装 FFmpeg。因为视频输出使用 `libx264`，随 EXE 一并提供 `THIRD_PARTY_NOTICES.txt`、`ffmpeg-build-info.txt` 和完整 GPLv3 许可证文本。

可通过环境变量覆盖默认授权服务器地址：

```bat
set LICENSE_SERVER_URL=https://your-domain.example
build_windows.bat
```

默认地址为 `https://120.27.187.66`。激活失败时，窗口会显示 HTTPS 连接的具体原因及请求地址，便于区分系统证书、DNS、超时、代理和防火墙问题。

## 运行要求

- Windows 10 22H2 或 Windows 11 x64；Windows ARM64 通过 x64 仿真运行。
- 首次运行不需要安装 Python 或 FFmpeg。
- OCR/语音识别模型可能在首次使用时下载，需要网络连接和额外磁盘空间。
- 单文件 EXE 体积较大（包含 OCR/语音识别依赖、FFmpeg 和 Node.js，最终大小取决于 PyInstaller 压缩结果），启动时会先解压运行资源。

脚本使用 `--windowed` 隐藏控制台，并收集 RapidOCR、ONNX Runtime、faster-whisper、FableCut 编辑器资源及应用子模块。Windows 包另外包含约 87 MB 的 Node.js 24.14.1 运行时，因此 EXE 体积会相应增加；用户不需要单独安装 Node.js。FableCut 工程和导出文件写入 `%LOCALAPPDATA%\视频助手\FableCut`，不会写入 PyInstaller 临时解包目录。

### 将云端 EXE 同步到本地 dist

GitHub Actions 构建完成后，在客户端目录运行以下命令。脚本等待指定的运行成功，下载当前源码版本对应的 Windows x64 产物，再更新 `dist` 中的版本文件和 `视频助手.exe`。此方式需要本机已有登录该仓库的 GitHub CLI。

```bash
python3 tools/sync_windows_artifact.py --run <运行编号>
```

后续发布默认执行 `python3 tools/sync_windows_artifact.py --latest`。脚本自动匹配当前提交的 Windows 构建、等待成功、通过 GitHub API 下载 ZIP 并核对 GitHub 提供的 SHA-256，再更新 dist。GitHub CLI 支持项目本地路径 `.local-tools/gh/bin/gh`，首次需完成一次官方登录授权，后续复用系统凭据存储，不需要反复点击浏览器下载。

使用浏览器下载 Actions 产物 ZIP 时，也可直接同步，并用产物页显示的 SHA-256 校验下载文件。

```bash
python3 tools/sync_windows_artifact.py --archive <ZIP路径> --sha256 <SHA-256>
```

### 更新内置模型目录

发布前可运行 `python3 tools/update_model_catalog.py`，从无需 Key 的 `https://models.dev/api.json` 获取模型元数据，并合并脚本中由官方文档核对的补充项。目录仅保留本应用所需的文字、视觉和生图模型，不包含 Key、用户配置或聚合平台路由 ID。官方新增生图模型未进入公共目录时，需更新脚本中的 `OFFICIAL_SUPPLEMENTS`。

生成的 `app/ai_storyboard/model_catalog_data.py` 记录更新日期、来源及下载内容 SHA-256，是直接导入的 Python 模块，会由 Mac 与 Windows 的现有构建脚本一起收集。客户端离线即可显示列表，填写个人 Key 后的账号列表刷新会保留内置选项和已有选择。预置列表不代表账号已开通调用权限。
