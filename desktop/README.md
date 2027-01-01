# AlphaPulse 桌面客户端指南

> [返回项目首页](../README.md) · [下载 v1.0.0 安装包 (Releases)](https://github.com/lee-lipeng/AlphaPulse/releases) · [生产部署指南](../docs/DEPLOYMENT.md)

AlphaPulse 提供基于 **Tauri 2.x (Rust)** 的轻量级原生桌面客户端，默认搭载 **Fey Atelier 暗夜画廊**界面（无边框自定义标题栏、`#08080c` 零闪烁首屏底色、6 套深浅金融主题）、**系统托盘盘中常驻守护**与**本地后端静默拉起/优雅回收**。

<p align="center">
  <img src="../docs/assets/preview-overview.png" alt="AlphaPulse 桌面终端主界面预览" width="100%" />
</p>

## 平台支持状态

| 操作系统 | 支持状态 | 获取与推荐方式 |
| :--- | :--- | :--- |
| **Windows 10 / 11 (x64)** | **正式支持（已实机验证）** | 直接在 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) 下载 `.exe` / `.msi` 安装包，或本地源码打包 |
| **macOS / Linux** | **未实机验证（实验性）** | 日常使用推荐 **本地浏览器模式**（`bash ./scripts/dev.sh`）或 **Docker Compose**；源码构建参考文末折叠说明 |

---

## 核心特性

1. **自动拉起与优雅刷盘回收**：
   - 启动时自动探测 `127.0.0.1:18000`；未运行时静默拉起本地后端（Windows 自动隐藏控制台黑框），待健康探针就绪后呈现工作台。
   - 彻底退出前自动调用 `/api/v1/system/shutdown-prepare` 完成 DuckDB `CHECKPOINT` 刷盘，再回收由桌面端托管的子进程，避免端口或数据库锁残留。
2. **系统托盘常驻守护**：
   - 点击主窗口关闭按钮（`×`）默认**隐藏至系统托盘**继续执行盘中定时竞价微结构采集、10 秒高频微观与 60 秒综合风控预警、全球宏观黑天鹅巡检、盘后龙虎榜与双环自进化任务及社交推送。
   - 左键单击托盘图标唤起主窗口；右键菜单支持快速直达「显示主窗口」「盘中实战」「市场总览」「集合竞价」「复盘进化」「检查程序更新」「重启本地后端服务」与「彻底退出 AlphaPulse」。
3. **打包态零配置通信**：
   - 内置前端页面自动识别 Tauri WebView 宿主环境，直连本地 `http://127.0.0.1:18000` 与 `ws://127.0.0.1:18000/ws/v1/market`。
4. **可控程序自动更新（GitHub Releases）**：
   - 在桌面端「系统与集成中心 → 终端外观、AI 与数据湖 → 桌面端程序自动更新」中可自主选择是否开启自动更新（默认关闭，尊重本地优先隐私；配置持久化至 `%USERPROFILE%\.alphapulse-v1\desktop-update.json`）。
   - 更新源固定对接官方 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases)，开启自动更新后将自动检测最新版本并在后台静默下载与对照 `SHA256SUMS.txt` 校验完整性；就绪后在右上角提示用户安装，点击后经二次确认即自动完成 DuckDB `CHECKPOINT` 刷盘并安全覆盖升级重启，绝不打断盘中盯盘。

---

## 普通用户：快速安装（Windows x64）

> [!IMPORTANT]
> 桌面端安装包为**全量一体自包含安装程序**（内置独立 CPython 3.12 运行时、全部后端生产依赖与 14 个官方插件），**无需目标电脑预先安装 Python、`uv` 或 Node.js**。NSIS 与 MSI 安装器均会在**安装阶段自动预解压内置后端引擎**至安装目录 `runtime\` 并清理大归档，安装完成后双击桌面图标即可**零解压直启**。

1. **安装桌面客户端**：
   - 前往 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) 下载（或本机运行 `.\scripts\build-desktop.ps1` 构建）：
     - `AlphaPulse_<version>_x64-setup.exe`（**推荐**：NSIS 简体中文向导，当前用户免管理员权限安装）
     - `AlphaPulse_<version>_x64_zh-CN.msi`（WiX 简体中文 MSI 安装包）
   - 安装完成后直接双击桌面图标启动即可，个人数据湖、数据库与自定义插件自动保存在 `%USERPROFILE%\.alphapulse-v1\`。

---

## 开发者：源码调试与本地打包（Windows x64）

### 环境前置

1. **Python 3.12 + `uv`**（在 `../backend` 同步本地后端依赖）
2. **Node.js 24 LTS**（根目录 `.node-version` 支持 `fnm use` 自动切换）
3. **Rust 稳定版工具链**（`rustc` + `cargo`，安装自 <https://rustup.rs>）
4. **Visual Studio C++ Build Tools**（勾选「使用 C++ 的桌面开发」）与系统自带 WebView2 Runtime（WiX / NSIS 由 Tauri CLI 自动缓存）

### 调试与检查

```powershell
cd desktop
npm ci
npm run dev    # 启动桌面端开发调试
npm run check  # 仅执行 Rust 侧 cargo check 静态检查
```

### 一键打包安装程序

```powershell
# 在仓库根目录执行（自动组装全量独立 Python 后端归档、编译前端与 Tauri Release 安装包）
.\scripts\build-desktop.ps1
# 如需忽略缓存强制重打内置后端运行时：
.\scripts\build-desktop.ps1 -ForceBackendBundle
```

打包完成后，输出产物位于 `desktop/src-tauri/target/release/`：
- NSIS 简体中文安装向导：`bundle/nsis/AlphaPulse_<version>_x64-setup.exe`
- WiX 简体中文 MSI 安装包：`bundle/msi/AlphaPulse_<version>_x64_zh-CN.msi`
- 免安装单文件原生主程序：`alphapulse-desktop.exe`

---

## 本地后端探测优先级与排障

桌面客户端按以下优先级依次查找并拉起本地后端程序：

| 优先级 | 查找来源 | 适用场景 |
| :---: | :--- | :--- |
| 1 | 环境变量 `ALPHAPULSE_BACKEND_BIN` | 显式指定自定义外部后端路径（覆盖内置后端） |
| 2 | 安装目录同级预解压运行时 `runtime\python.exe`（NSIS/MSI 安装期自动部署）及归档兜底 `resources/backend-runtime.tar.gz` | **全量一体安装包默认模式**：安装即就绪、首次启动零解压、免 Python/uv 开箱即用 |
| 3 | 当前程序同级/祖先目录中的 `backend/.venv/Scripts/alphapulse.exe` | 源码工作区开发调试（`npm run dev`） |
| 4 | 指针文件 `%USERPROFILE%\.alphapulse-v1\backend_bin`、`%USERPROFILE%\.local\bin\alphapulse.exe` 及系统 `PATH` | 仅调试构建自动查找。正式包缺少匹配的清单或内置运行时会提示重新安装 |

> [!TIP]
> - **复用外部后端**：若本机已有独立运行的后端监听 `127.0.0.1:18000`（如 Docker 或命令行启动），桌面端会自动复用并在退出时避免误关外部进程。
> - **排障日志位置**：受管后端的标准输出与错误日志统一记录在 `%USERPROFILE%\.alphapulse-v1\logs\backend.log`，遇到端口占用或启动失败时优先查阅此文件。

---

<details>
<summary><strong>实验性：在 macOS / Linux 自行源码构建（未实机验证）</strong></summary>

由于目前尚未在 macOS / Linux 上完成实机适配与预编译测试，日常推荐直接使用本地 Web 端（`bash ./scripts/dev.sh`）或 Docker Compose。如需基于 Tauri 2.x 自行尝试从源码构建：

1. **安装系统原生编译依赖**：
   - **macOS**：安装 Xcode Command Line Tools（`xcode-select --install`）；
   - **Linux（Debian / Ubuntu）**：
     ```bash
     sudo apt-get update && sudo apt-get install -y \
       libwebkit2gtk-4.1-dev build-essential curl wget file \
       libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev
     ```
2. **补齐平台图标（macOS 需 `.icns`）**：
   仓库 `desktop/src-tauri/icons/` 当前仅内置 PNG 与 `.ico`，macOS 打包前请先执行：
   ```bash
   cd desktop && npm ci && npx tauri icon src-tauri/icons/icon.png
   ```
3. **运行参考构建脚本**：
   ```bash
   bash ./scripts/build-desktop.sh
   ```
   产物默认输出至 `desktop/src-tauri/target/release/bundle/`（macOS 为 `dmg/`、`macos/`；Linux 为 `appimage/`、`deb/`），运行期日志位于 `~/.alphapulse-v1/logs/backend.log`。

</details>
