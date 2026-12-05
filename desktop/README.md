# AlphaPulse 桌面客户端（Windows / macOS / Linux）

AlphaPulse 提供轻量级原生桌面客户端，开箱即享沉浸式深色交易终端体验、**系统托盘常驻**与**本地后端静默托管**。

---

## 核心桌面特性

1. **自动拉起与优雅回收本地服务**：
   - 启动桌面端时自动检测 `127.0.0.1:18000` 是否已运行；若未运行则自动静默拉起本地后端进程（Windows 下自动隐藏控制台黑框），并等待健康探针就绪后再展现工作台。
   - 当彻底退出桌面端时，先向本地后端发起 `/api/v1/system/shutdown-prepare` 刷盘握手（确保 SQLite WAL 与 DuckDB 数据湖安全落盘），再优雅回收由桌面端托管的后端子进程，避免端口残留占用或数据库锁残留。
2. **系统托盘常驻与盘中守护**：
   - 点击主窗口右上角关闭（`×`）时，默认**隐藏至系统托盘**而非直接终止进程，确保盘中定时任务（09:19/09:20/09:25 竞价切片、60 秒持仓/封单动态预警、飞书卡片推送、14:45 尾盘信号归档与 15:35 每日复盘推送）持续在线不中断。
   - 左键单击托盘图标即可随时唤起并聚焦主窗口；右键托盘菜单支持一键直达「盘中实战策略台」「市场全景」「集合竞价与盘前作战」「每日复盘」「重启本地后端服务」以及「彻底退出 AlphaPulse」。
3. **打包态零配置通信**：
   - 生产安装包内的前端页面会自动识别桌面运行环境并直连本地 `http://127.0.0.1:18000` 与 `ws://127.0.0.1:18000/ws/market`，无需手动配置跨域或代理地址。

---

## 环境前置

1. 安装 **Node.js 24 LTS**（项目根目录 `.node-version` 支持 `fnm use` 自动切换）
2. 安装 **Rust 工具链**（`rustc` + `cargo`，可通过 <https://rustup.rs> 安装）
3. 在 `../backend` 目录执行过 `uv sync`（生成本地后端可执行程序）

---

## 本地调试运行

```bash
cd desktop
npm install
npm run dev
```

也可执行静态编译检查：

```bash
cd desktop
npm run check
```

---

## 打包原生安装程序

直接使用根目录提供的一键脚本：

- **Windows（输出 `.msi` 与 `.exe` 安装包）**：
  ```powershell
  .\scripts\build-desktop.ps1
  ```
- **macOS / Linux（输出 `.dmg` / `.app` / `.AppImage` / `.deb`）**：
  ```bash
  bash ./scripts/build-desktop.sh
  ```

或手动在 `desktop/` 目录执行：

```bash
cd desktop
npm install
npm run build
```

构建完成后，安装包位于 `desktop/src-tauri/target/release/bundle/`。

---

## 本地后端程序查找顺序

桌面客户端启动时按以下顺序自动探测后端可执行文件：

1. 环境变量 `ALPHAPULSE_BACKEND_BIN` 指定的绝对路径（便携分发或自定义安装路径推荐）；
2. 桌面主程序同级目录：`./alphapulse(.exe)`、`./backend/alphapulse(.exe)`、`./resources/backend/alphapulse(.exe)`；
3. 开发工作区虚拟环境：`../backend/.venv/Scripts/alphapulse.exe`（macOS/Linux 为 `bin/alphapulse`）；
4. 系统 `PATH` 中全局可用的 `alphapulse` 命令。

> 如果你已在后台独立启动了 AlphaPulse 后端服务（监听 `127.0.0.1:18000`），桌面客户端会自动复用该已有服务，并在退出时不会误杀外部独立进程。
