# AlphaPulse 桌面客户端（当前正式支持 Windows x64）

AlphaPulse 提供轻量级原生桌面客户端，开箱即享沉浸式深色交易终端体验、**系统托盘常驻**与**本地后端静默托管**。

> **平台支持说明**
> - **Windows 10 / 11 (x64)**：已完成实机编译、简体中文安装包（NSIS `.exe` / WiX `.msi`）构建与托盘运行验证，可直接前往 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) 下载安装，或按本文在本地源码打包。
> - **macOS / Linux**：目前**尚未完成实机适配、专用图标（如 `.icns`）与预编译验证**，暂不提供官方安装包。macOS / Linux 用户推荐直接使用本地 Web 端（`bash ./scripts/dev.sh`）或 Docker Compose 部署；如需基于 Tauri 2.x 自行尝试源码构建，可参考文末「[实验性：在 macOS / Linux 自行源码构建](#实验性在-macos--linux-自行源码构建未实机验证)」。

---

## 核心桌面特性

1. **自动拉起与优雅回收本地服务**：
   - 启动桌面端时自动检测 `127.0.0.1:18000` 是否已运行；若未运行则自动静默拉起本地后端进程（Windows 下自动隐藏控制台黑框），并等待健康探针就绪后再展现工作台。
   - 当彻底退出桌面端时，先向本地后端发起 `/api/v1/system/shutdown-prepare` 刷盘握手（确保 SQLite WAL 与 DuckDB 数据湖安全落盘），再优雅回收由桌面端托管的后端子进程，避免端口残留占用或数据库锁残留。
2. **系统托盘常驻与盘中守护**：
   - 点击主窗口右上角关闭（`×`）时，默认**隐藏至系统托盘**而非直接终止进程，确保盘中定时任务（09:19/09:20/09:25 竞价切片、60 秒持仓/封单动态预警、飞书卡片推送、14:45 尾盘信号归档与 15:35 每日复盘推送）持续在线不中断。
   - 左键单击托盘图标即可随时唤起并聚焦主窗口；右键托盘菜单支持一键直达「显示主窗口」「盘中机会」「行情首页」「集合竞价」「每日复盘」「重启本地后端服务」以及「彻底退出 AlphaPulse」。
3. **打包态零配置通信**：
   - 生产安装包内的前端页面会自动识别桌面运行环境并直连本地 `http://127.0.0.1:18000` 与 `ws://127.0.0.1:18000/ws/market`，无需手动配置跨域或代理地址。

---

## 环境前置（Windows x64）

1. **Node.js 24 LTS**（项目根目录 `.node-version` 支持 `fnm use` 自动切换）
2. **Rust 稳定版工具链**（`rustc` + `cargo`，可通过 <https://rustup.rs> 安装）
3. **Windows 原生编译依赖**：安装 [Visual Studio C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/)（勾选「使用 C++ 的桌面开发」）及系统自带 WebView2 Runtime（WiX 与 NSIS 打包组件由 Tauri CLI 自动缓存）
4. **本地 Python 后端环境**：在 `../backend` 目录执行过 `uv sync`（或使用一键打包脚本自动同步）

---

## 本地调试运行

```powershell
cd desktop
npm ci
npm run dev
```

也可执行静态编译检查：

```powershell
cd desktop
npm run check
```

---

## 打包 Windows 原生安装程序

直接使用根目录提供的一键打包脚本（自动同步后端、校验工具链并记录本机后端路径至 `%USERPROFILE%\.alphapulse\backend_bin`）：

```powershell
.\scripts\build-desktop.ps1
```

或手动在 `desktop/` 目录执行：

```powershell
cd desktop
npm ci
npm run build
```

构建完成后，编译产物位于 `desktop/src-tauri/target/release/`：

- NSIS 简体中文安装向导（推荐，当前用户免管理员权限安装）：`bundle/nsis/AlphaPulse_<version>_x64-setup.exe`
- WiX 简体中文 MSI 安装包：`bundle/msi/AlphaPulse_<version>_x64_zh-CN.msi`
- 原生桌面主程序：`alphapulse-desktop.exe`

---

## 本地后端程序查找顺序与排障

桌面客户端启动时按以下优先级自动探测本地后端可执行文件：

1. 环境变量 `ALPHAPULSE_BACKEND_BIN` 指定的绝对路径（自定义部署或便携分发最高优先级）；
2. 桌面主程序同级目录：`./alphapulse.exe`、`./backend/alphapulse.exe`、`./resources/backend/alphapulse.exe`；
3. 开发工作区虚拟环境：当前程序祖先目录或相对目录中的 `backend/.venv/Scripts/alphapulse.exe`；
4. 用户级指针文件 `%USERPROFILE%\.alphapulse\backend_bin`（运行 `.\scripts\build-desktop.ps1` 时会自动将本机工作区后端路径写入该文件，确保将安装包安装至 `AppData` / `Program Files` 后双击即可免配置拉起本地后端）；
5. 用户级与系统 CLI 目录：`%USERPROFILE%\.local\bin\alphapulse.exe`（兼容 `uv tool install ./backend` 全局安装）及系统 `PATH`。

### 运维与排障提示

- **复用外部已运行后端**：如果你已通过终端或 Docker 在本机监听了 `127.0.0.1:18000`，桌面客户端会自动检测并复用该服务，且在退出桌面端时不会误关外部独立进程。
- **查看受管后端日志**：由桌面客户端自动拉起的本地后端，其标准输出与错误日志统一追加写入 `%USERPROFILE%\.alphapulse\logs\backend.log`。若出现端口冲突或启动异常，可直接检查该文件。

---

## 实验性：在 macOS / Linux 自行源码构建（未实机验证）

本项目桌面端底层采用 Tauri 2.x，但**目前仅在 Windows 上完成了实际编译与运行验证**，尚未在 macOS / Linux 上做实机适配与打包测试。日常使用建议直接通过浏览器模式（`bash ./scripts/dev.sh`）或 Docker Compose 运行；如希望自行在 macOS / Linux 源码构建桌面端，可按以下步骤尝试：

1. **安装系统编译依赖**：
   - **macOS**：安装 Xcode Command Line Tools（`xcode-select --install`）；
   - **Linux（Debian / Ubuntu）**：
     ```bash
     sudo apt-get update && sudo apt-get install -y \
       libwebkit2gtk-4.1-dev build-essential curl wget file \
       libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev
     ```
2. **补齐平台图标（macOS 打包 `.app`/`.dmg` 需 `.icns`）**：
   当前仓库 `desktop/src-tauri/icons/` 仅内置 PNG 与 Windows `.ico` 图标，在 macOS 上打包前请先基于主图标生成全套平台图标：
   ```bash
   cd desktop
   npm ci
   npx tauri icon src-tauri/icons/icon.png
   ```
3. **执行参考构建脚本**：
   ```bash
   bash ./scripts/build-desktop.sh
   ```
   构建成功后的产物默认位于 `desktop/src-tauri/target/release/bundle/`（macOS 为 `dmg/`、`macos/`；Linux 为 `appimage/`、`deb/`），运行期后端自动探测 `backend/.venv/bin/alphapulse`、`~/.alphapulse/backend_bin`、`~/.local/bin/alphapulse`、`/opt/homebrew/bin/alphapulse` 及 `/usr/local/bin/alphapulse`，日志输出至 `~/.alphapulse/logs/backend.log`。
