# AlphaPulse 桌面端

[下载 Windows x64 安装包](https://github.com/lee-lipeng/AlphaPulse/releases/latest) · [查看安装与交互测试](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/desktop-acceptance.yml) · [返回首页](../README.md)

## 安装

| 文件 | 用途 |
| --- | --- |
| `*_x64-setup.exe` | 个人电脑推荐使用，安装到当前用户目录 |
| `*_x64_zh-CN.msi` | 使用 Windows Installer 安装，通常需要管理员权限 |
| `SHA256SUMS.txt` | 核对同一发布页的安装文件 |

选择一种安装包。下载后，在下载目录打开 PowerShell，执行以下命令，将对应文件的输出与校验清单逐项比对。

```powershell
Get-FileHash -Path .\AlphaPulse_*_x64* -Algorithm SHA256
Get-Content .\SHA256SUMS.txt
```

安装包未做 Windows 代码签名。请从项目发布页下载。桌面端使用 Microsoft Edge WebView2，安装器会在缺少运行时时尝试联网安装。应用内置 Python 后端和官方插件，无需自行安装 Python 或 Node.js。

## 日常使用

- 打开应用后，桌面端会启动本地后端。市场数据需要联网获取。首次使用可在「系统与集成中心」检查数据源和同步状态。
- 关闭窗口会隐藏到系统托盘，后台任务继续运行。要停止服务并释放数据库，右键托盘图标，选择「彻底退出 AlphaPulse」。
- 在「系统与集成中心 → 终端外观、AI 与数据湖 → 桌面端程序自动更新」中手动检查更新，或打开自动更新。自动更新默认关闭，安装前需要确认。
- 卸载应用前先退出，并按需[备份个人数据](../docs/DEPLOYMENT.md#数据目录)。在 Windows「设置 → 应用 → 已安装的应用」中卸载。

## 启动排查

| 现象 | 检查方法 |
| --- | --- |
| 一直等待后端 | 打开[健康检查](http://127.0.0.1:18000/api/v1/system/health)，核对 `app` 为 `AlphaPulse`、`status` 为 `ok`。检查是否已有其他服务占用该端口。 |
| 启动失败 | 在[桌面端配置目录](../docs/DEPLOYMENT.md#数据目录)下查看 `logs\backend.log`。托盘菜单可重启本地后端。 |
| 安装后没有主窗口 | 先检查系统托盘，再检查 Windows 中的 WebView2 Runtime。 |
| 界面能打开但没有行情 | 检查任务中心中的同步结果、数据源状态和目标交易日。后端在线不代表行情已更新。 |

## 从源码打包

Windows 构建需要 Python 3.12、uv、[Node.js](../.node-version)、Rust 稳定工具链、Visual Studio C++ 构建工具和 WebView2。在仓库根目录运行以下命令。

```powershell
.\scripts\build-desktop.ps1
```

[打包脚本](../scripts/build-desktop.ps1)会组装独立运行时、构建前端，再由 Tauri 生成安装器。使用 `-ForceBackendBundle` 可重建运行时归档。输出位于 `desktop/src-tauri/target/release/bundle/` 下的 `nsis/` 和 `msi/`。

脚本同时生成 `bundle/SHA256SUMS.txt`。发布时上传两种安装包和同次生成的清单。GitHub Actions 支持发布前构建验收和发布后下载复验，覆盖安装、页面交互、重启和卸载。操作见[测试指南](../frontend/tests/README.md#桌面安装包验收)。
