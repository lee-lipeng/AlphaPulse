<p align="center">
  <img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="104" height="104" />
</p>

<h1 align="center">AlphaPulse</h1>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-16a34a?style=flat-square" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/React-19-087ea4?style=flat-square" alt="React 19" />
  <img src="https://img.shields.io/badge/Tauri-2.x-f59e0b?style=flat-square" alt="Tauri 2.x" />
</p>

<p align="center">
  开源、本地优先（Local-First）、零付费数据源的 <strong>A 股全周期智能投研与交易决策工作台</strong><br />
  支持 Web 端（桌面与窄屏自适应抽屉）与 Windows 原生桌面客户端（macOS / Linux 推荐 Web 或 Docker 部署）
</p>

AlphaPulse 面向进阶个人交易者与本地投研爱好者，将 **盘前计划 → 集合竞价 → 盘中策略与风控 → 期权与机构多空 → 全天候 ETF 轮动与可转债雷达 → 资金情绪与周期共振 → 趋势轮动与个股体检 → 多因子选股与防过拟合回测 → 盲测盘感训练与 MAE/MFE/R-Multiple 复盘 → 全工具感知 AI 副驾驶 → 社交软件推送** 整合在一个纯本地运行的专业终端中。所有行情、估值与交易所公开数据均来自免费渠道，所有个人账本、API Key 与推送密钥均在本地加密保存，不依赖任何付费行情接口或云端账号。

---

## 核心功能全景

| 动线分组 | 工作台 | 核心能力 |
| :--- | :--- | :--- |
| **盘中看盘** | 行情首页 (`/`) | **交易时钟智能驾驶舱**（按盘前/竞价/盘中/尾盘/盘后动态切换作战入口、全市场 5,300+ 涨跌分布与两市实时成交总额、核心指数跳价、自选预警与持仓止损雷达）、**多日市场深度洞察**（指数-宽度-情绪背离诊断、题材持续性追踪与多空剧本）、**大盘强弱晴雨表**（五维周期共振温标）、隔夜外盘映射；自选分组（支持 `.ebk` / 同花顺 / `.csv` 导入导出）；本地模拟持仓与**组合级量化风控**（60 日相关性热力矩阵、组合 Beta、95% 1 日 VaR、Portfolio Heat 风险热力） |
| **盘中看盘** | 盘中机会 (`/intraday`) | **大盘红绿灯总闸门**（进攻 / 结构分歧 / 退潮防守，动态给出仓位上限并锁定高风险策略）+ **七大 A 股 T+1 实战策略**（主线一字联动、早盘真·弱转强、VWAP 首踩低吸、人气股首阴反包、14:30 尾盘先手、封单防炸雷达、持仓正/倒 T 降本）+ **严格单交易日信号隔离**（盘前清空、盘中锁定首次触发价核算真实触发后涨幅、休市未归档自动切换收盘截面复盘且绝不伪造触发时刻）+ 历史信号 `T+1` 兑现胜率追踪 |
| **盘中看盘** | 集合竞价 (`/auction`) | `08:30–09:30` 自动展开盘前作战图四宫格（隔夜全球映射、持仓/自选巨潮公告红黄灯扫描、昨日观察池跨交易日真实竞价兑现核验、今日开盘定调）；支持 `09:19:50` / `09:20:08` / `09:25:05` 三阶段真实切片对比 |
| **盘中看盘** | 资金异动 (`/anomaly`) | 盘中异动脉冲流、细分主线五维共振作战矩阵、题材生命周期五阶段时钟（启动/发酵/高潮/分歧/退潮）、真实板块/个股主力资金流与量价背离 |
| **盘中看盘** | 涨停连板 (`/sentiment`) | 涨跌停四池、连板天梯、剔除 ST 真实分层晋级率、0–100 情绪周期状态机（支持权威四池历史对账回填）、严重异常波动（10日+100% / 30日+200%）监管红线测算与龙虎榜 |
| **个股与板块** | 个股分析 (`/technical`) | **241 分钟槽位精确对齐分时图**（`09:30–11:30` / `13:01–15:00` 像素级对应、科创板 `688` 手/股校准、盘后固定价格成交标注、指数独立无伪 VWAP 视图）、多周期专业 K 线（SuperTrend / MFI / CMF / TTM Squeeze / VCP / 威科夫 / 支撑阻力 + KAMA / 缠论笔与中枢 / RSRS 等外置指标插件）、**Anchored VWAP 锚定画线**、**CYQ 筹码火焰峰与 VPVR 量价分布双模视图**、**双周期联屏**、**Bar Replay 盲测训练器**；**本地 DuckDB 历史相似走势对比（`T+3/5/10` 胜率分布）**、**同题材四维身位比价弹窗**、**一站式买卖价位作战卡与一键采纳交易计划**、巨潮与结构性排雷雷达、买前反冲动风控体检与以损定仓联动 |
| **个股与板块** | 趋势与板块 (`/trend`) | 市场宽度演进、风格轮动矩阵、**行业 RRG 相对轮动四象限图**与拥挤度警示；个股左侧安全边际（融合实时快照与防接飞刀硬熔断）与右侧趋势动量（盘中已交易分钟量比折算、ATR 止损与盈亏比）同屏对比 |
| **个股与板块** | ETF 与国家队 (`/national-etf`) | 18 大宽基 ETF 交易所真实份额长周期回溯、实时 IOPV 折溢价、盘中折算量比、三因子疑似护盘监测与多季度国家队持有人穿透；内置**全天候 17 只多资产 ETF 动量轮动**与**全市场可转债四维雷达** |
| **个股与板块** | 期权与情绪 (`/options`) | 上交所/深交所 9 大 ETF 股票期权日度统计与 T 型报价 Greeks/IV、Max Pain / Call-Put 墙 / Net GEX / QVIX 波动率分位、中金所 7 大股指衍生品机构多空排名与 ETF 期权经营机构龙虎榜 |
| **个股与板块** | 资讯与公告 (`/news`) | **四源真实去重聚合**（财联社 7×24 电报 + 金十快讯 + 东方财富/巨潮上市公司正式重大公告 + 同花顺扶摇盘面热度降噪隔离），全窗口恒定计数、金融双重否定/反转语义情绪分级与盘面关联解析 |
| **选股与复盘** | 条件选股 (`/screener`) | 内置策略库 + **AI 自然语言转透明 DSL** + Python 策略插件 + **多因子加权复合打分选股**（Rank/Z-Score、行业中性与因子贡献拆解）；**组合级事件驱动回测与防过拟合实验室**（严格 A 股 T+1、分板块涨跌停、真实横截面 RPS、二维参数热力图、滚动 Walk-Forward 样本外盲测与单因子 RankIC/IC_IR 检验） |
| **选股与复盘** | AI 多空辩论 (`/agents`) | **7+N 节点多空对抗深度辩论**（支持外置专家插件并发接入与历史交易反思记忆注入）、研报归档与 `T+3/T+5/T+10` 复权胜率校准、一键导出 Markdown / HTML 研报、41+ 项统一数据工具目录与双向 MCP 生态 |
| **选股与复盘** | 每日复盘 (`/review`) | 每日复盘快照归档与任意交易日时空回放、**月度交易盈亏日历热力图与个人纪律体检洞察**、昨日观察池真实交易日兑现追踪、**券商交割单 CSV/TSV 自动列映射导入导出**、净值曲线 vs 沪深 300、R-Multiple / Playbook 归因 / MAE-MFE 诊断、交易错题本、流式 AI 复盘与报告导出 |
| **终端运维** | 预警与推送 (`/notifications`) · 系统设置 (`/settings`) | 飞书/钉钉/企微/微信/SMTP 及 **Telegram / Discord / Bark** 声明式动态表单推送管理（全量接入出站 SSRF 防护与加密脱敏）、自定义多因子告警规则、个人专属简报；AI 模型网关、数据源熔断监控、**插件中心在线热重载与加载异常诊断**、**本地隐私数据端到端加密备份还原（`.apbak`）**、一键导出脱敏系统诊断快照 |

---

## 技术栈与架构概览

| 层级 | 目录 | 核心技术 |
| :--- | :--- | :--- |
| **本地后端引擎** | `backend/` | Python 3.12 · FastAPI · SQLAlchemy Async (SQLite WAL) · DuckDB + Parquet 数据湖 · Polars / NumPy · LiteLLM · APScheduler · Cryptography (AES-256-GCM) |
| **Web 终端界面** | `frontend/` | React 19 · TypeScript · Vite 6 · Tailwind CSS v4 · TradingView Lightweight Charts · ECharts 5 · TanStack Query · Zustand |
| **原生桌面客户端** | `desktop/` | Tauri 2.x (Rust) · 系统托盘常驻 · 本地后端进程自动拉起与退出回收 |
| **扩展与集成生态** | `plugins/` · `integrations/` | 六大热插拔 Python 插件扩展点（内置 13 个官方插件）· Magpie LLM 网关插件 · MCP (HTTP & Stdio) · Open Tool Gateway |

---

## 快速上手

### 环境要求

- **后端**：Python `3.12` + [`uv`](https://docs.astral.sh/uv/)（推荐）
- **前端**：Node.js `24 LTS`（根目录 `.node-version` 支持 `fnm use` 自动切换）
- **桌面端打包（可选）**：Rust 稳定版工具链 + 对应系统编译工具（Windows 需 Visual Studio C++ Build Tools，详见 [desktop/README.md](desktop/README.md)）

### 方式一：Windows 原生桌面客户端（推荐日常盯盘使用）

> **平台支持说明**：原生桌面客户端当前**仅在 Windows (x64) 实机完成编译、打包与验证**（可直接从 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) 下载 `.exe` / `.msi` 安装包）。macOS / Linux 原生桌面端尚未完成实机适配与预编译测试，推荐使用下方「方式二：本地浏览器一键启动」或「方式三：Docker Compose 一键部署」（如需自行在 macOS / Linux 源码构建实验性客户端，请参考 [desktop/README.md](desktop/README.md)）。

桌面客户端内置 **系统托盘常驻** 与 **本地服务自动拉起/回收**。点击窗口关闭按钮会默认最小化到托盘，继续执行盘中定时预警与社交软件推送，左键单击托盘图标随时唤起。

```powershell
# 1. 初始化本地后端依赖（首次运行执行一次）
cd backend && uv sync

# 2. 启动桌面端调试
cd ../desktop && npm ci && npm run dev
```

打包 Windows 原生安装程序（生成简体中文 NSIS `setup.exe` 与 `.msi` 安装包，并自动记录本机后端路径使安装后开箱即用）：

```powershell
.\scripts\build-desktop.ps1
```

详细桌面端环境前置、后端查找优先级、日志排障（`%USERPROFILE%\.alphapulse\logs\backend.log`）以及 macOS / Linux 实验性源码构建参考请参见 [desktop/README.md](desktop/README.md)。

### 方式二：本地浏览器一键启动

```powershell
# Windows 一键启动（同时拉起后端 18000 与前端 15173）
.\scripts\dev.ps1

# macOS / Linux 一键启动
bash ./scripts/dev.sh
```

启动后浏览器访问：`http://127.0.0.1:15173`（后端 OpenAPI 文档位于 `http://127.0.0.1:18000/docs`）。

### 方式三：Docker Compose 一键部署

```bash
cp .env.example .env
docker compose up -d --build
```

启动后访问 `http://127.0.0.1:15173`。生产运维、低配云服务器离线镜像导入（防 OOM）、反向代理、HTTPS、备份与故障排查请参见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

---

## 功能使用与配置指南

### 1. 配置 AI 助手与全工具感知副驾驶

AlphaPulse 的 AI 能力（右侧 `Ctrl+J` 全局副驾驶、个股流式诊股、每日 AI 复盘、自然语言选股、7+N 节点多空对抗辩论）完全由你自行选择模型。副驾驶统一挂载 **41+ 项内置与插件数据工具**（含另类预期差因子、全天候 ETF 轮动、可转债雷达、单因子 IC 检验与个人历史交易反思记忆召回），支持多轮并行 Function Calling 与双层韧性降级（模型不支持 `tools` 时自动降级为意图与页面预取注入；离线或未配置 Key 时依然拉取本地真实数据生成结构化量化分析）。

#### 方式 A：直连各大模型厂商（LiteLLM Direct）

1. 进入左侧导航 **「系统配置 → AI 模型网关」**，选择 **直连模式（LiteLLM Direct）**；
2. 填入任意已支持厂商的 API Key（支持 **DeepSeek、OpenAI、Anthropic Claude、Google Gemini、智谱 GLM、通义千问、硅基流动、OpenRouter** 以及本地 **Ollama**）；
3. 可按任务复杂度分别指定三档模型以兼顾速度与成本：
   - **默认模型（Default）**：用于副驾驶对话、个股诊股与每日复盘（如 `deepseek/deepseek-chat`）；
   - **极速模型（Fast）**：用于自然语言选股编译与快速摘要；
   - **推理模型（Reasoning）**：用于多智能体多空对抗深度辩论（如 `deepseek/deepseek-reasoner`）；
4. 点击 **保存配置** 与 **测试连通性** 即可生效。所有密钥均经本地加密保存，界面仅展示脱敏掩码。

#### 方式 B：一键接入本地 Magpie 统一网关

如果你使用 [Magpie](https://github.com/yetone/magpie) 管理多账号与模型池：

1. 在 **「系统配置 → AI 模型网关」** 填写 Magpie 地址（默认 `http://127.0.0.1:3425`），点击 **「一键探测并切入 Magpie 网关」**；
2. 也可将仓库内 [integrations/magpie-plugin-alphapulse](integrations/magpie-plugin-alphapulse/README.md) 添加至 Magpie 插件目录，之后在 Magpie 托盘中切换模型时，AlphaPulse 会实时监听 `~/.alphapulse/llm.json` 变更自动热重载，无需重启。

---

### 2. 接入外部 AI 客户端（MCP & Open Tool Gateway）

AlphaPulse 统一将全部内置与 `plugins/tools/` 插件数据工具通过三种标准接口对外开放（支持在 `.env` 中设置 `ALPHAPULSE_EXTERNAL_API_KEY` 开启 Bearer / `X-API-Key` 鉴权）：

- **HTTP MCP 端点**：`http://127.0.0.1:18000/api/v1/mcp/rpc`（兼容 MCP `2024-11-05` / `2025-03-26`，完整实现 Tools / Resources / Prompts 三大原语，可在 **「多角色投研 → 双向 MCP」** 一键复制配置）。
- **标准 MCP Stdio 桥接**（供 Claude Desktop、Cursor 等直接以子进程挂载）：

```json
{
  "mcpServers": {
    "alphapulse": {
      "command": "uv",
      "args": ["--directory", "/path/to/AlphaPulse/backend", "run", "alphapulse", "mcp-stdio"]
    }
  }
}
```

> 默认轻量代理模式会复用运行中的本地 AlphaPulse 后端（零冷启动、共享缓存与数据湖）；若希望不预先启动后端服务，可在 `args` 末尾追加 `"--standalone"` 以独立进程模式运行。

- **Open REST Tool Gateway**：提供 `GET /api/v1/tools`、`GET /api/v1/tools/openai-schema`、`POST /api/v1/tools/{tool_name}/invoke` 与 `POST /api/v1/tools/batch`，便于自建脚本、工作流或第三方 Agent 直接调用。

---

### 3. 接入社交软件推送与自动化风控预警

进入左侧导航 **「推送通道」**，点击 **新建通道** 即可接入一个或多个推送渠道，支持按主题与优先级订阅，全部内置防刷屏冷却去重：

| 渠道 | 必填配置项 | 说明与获取方式 |
| :--- | :--- | :--- |
| **飞书机器人（交互卡片 2.0）** | `Webhook URL`、可选 `签名密钥 Secret` | 飞书群 → 设置 → 群机器人 → 添加自定义机器人；建议开启「签名校验」 |
| **钉钉机器人** | `Webhook URL`、`加签密钥 Secret` | 钉钉群 → 群设置 → 智能群助手 → 自定义机器人 → 安全设置勾选「加签」 |
| **企业微信 / 微信推送** | 企微群 `Webhook URL`，或 PushPlus / Server酱 `Token` | 企业微信群机器人，或绑定微信的 PushPlus / Server酱推送令牌 |
| **电子邮箱（SMTP）** | SMTP 主机、端口、发件邮箱、授权码、收件邮箱 | QQ 邮箱 / 163 邮箱 / Gmail 开启 SMTP 后生成的应用授权码 |
| **Telegram 机器人（插件）** | `Bot Token`、`Chat ID`、可选 `API Base` | 通过 `@BotFather` 创建机器人获取 Token，支持配置自建反代地址 |
| **Discord Webhook（插件）** | `Webhook URL` | Discord 频道 → 编辑频道 → 整合 → 创建 Webhook，自动发送富卡片 Embed |
| **Bark iOS 推送（插件）** | `Device Key`、可选自建 `Server URL` / 分组 | 从 iOS Bark App 获取设备 Key，P0 紧急信号自动启用 `timeSensitive` 时效提醒 |

点击 **「发送测试卡片」** 验证连通性后，可在同页启停自动化任务与规则：

- **09:26 早盘竞价简报**：自动推送竞价定调、爆量先锋与弱转强名单；
- **盘中 60 秒动态结构预警**（同事件冷却去重）：
  1. 自选股上下界价格触达预警；
  2. 本地模拟持仓股连续 ≥10 分钟跌破分时 `VWAP` 超 `-1.5%`；
  3. 持仓股跌破预设硬止损价或 `2 × ATR14` 追踪止损位；
  4. 持仓/自选涨停股买一封单 1 分钟内骤降 `≥ 50%` 防炸提醒；
  5. 全市场炸板率 `≥ 40%` 或 `IM` 期指贴水急扩系统性风险预警，以及国家队三因子疑似护盘触发；
  6. **自定义多因子条件告警规则**与**个人自选/持仓专属简报**一键生成或定时推送；
- **15:20 研报胜率校准 & 15:35 每日复盘简报**：收盘后自动回填历史 AI 研报 `T+3/T+5/T+10` 复权收益，并推送当日情绪周期、连板高度、主力方向与次日锚定观察池。

---

### 4. 数据源、数据真实性保障、数据湖与加密备份

- **零付费多路数据源**：默认内置**通达信（TDX）2026 新版二进制 TCP 直连（含桌面级仿射复权）**、腾讯、新浪、东方财富、巨潮资讯、上交所/深交所/中金所公开接口、AkShare、BaoStock 等多路免密通道，配备半开探针自适应熔断器与健康打分，**开箱即用，无需购买任何商业行情权限**。
- **可选增强**：进入 **「系统设置 → 数据源管理」** 填入免费的同花顺「扶摇」API Key（`fuyao.aicubes.cn`），即可额外解锁扶摇竞价/龙虎榜/飙升异动与远端 MCP 能力；未填写时系统无缝走免密公共通道。
- **全链路数据真实性与防幻觉规范**：
  - 原生解析交易所行情时间戳，非交易时段统一归口至最近有效交易日 `15:00` 收盘时刻，绝不将周末/夜盘拉取时刻冒充实时行情时间；
  - 个股分时严格对齐 A 股 `09:30–11:30` / `13:01–15:00` 标准 241 分钟槽位，科创板 `688` 股/手量纲自动校准，指数分时独立剥离股数 VWAP；
  - 盘中策略信号与复盘次日观察池严格执行单交易日隔离，休市绝不跨日串信号或伪算次日兑现胜率；跨源滚动市盈率 `PE(TTM)` 与盘中已交易分钟量比折算口径保持全局自洽。
- **静默自动追赶数据湖**：启动自检与每日收盘后由 `AutoLakeSyncService` 静默补齐核心指数、全市场 5,300+ 标的复权日线、市场宽度、权威涨跌停情绪对账、18 大宽基 ETF 官方份额及期权日度统计，落盘本地 DuckDB + Parquet 数据湖。
- **隐私数据加密备份与安全防线**：支持通过 `PBKDF2-HMAC-SHA256` + `AES-256-GCM` 一键导出/幂等还原 `.apbak` 本地隐私数据包；所有自定义 Webhook、反代与网关地址均内置 SSRF 出站安全守卫，主密钥 `.master.key` 具备防静默覆盖损坏保护。

---

### 5. 常用全局键盘快捷键

- `Ctrl + K`：全局命令面板（搜证券代码/名称/拼音首字母、快速跳转页面、一键诊股/辩论）
- `Ctrl + J`：展开 / 收起右侧全工具感知 AI 副驾驶
- `Ctrl + S`：保存当前复盘手记或配置表单
- `[`：折叠 / 展开左侧导航栏
- `R`：刷新当前工作台数据
- `G` 后紧跟单键快速直达各工作台：
  - 盘中盯盘：`G X` 盘中实战策略 · `G O` 市场全景 · `G A` 集合竞价 · `G M` 异动与资金 · `G S` 连板与情绪
  - 深度投研：`G D` 趋势与左右侧 · `G E` 国家队与多资产 · `G Q` 期权与机构多空 · `G N` 消息与公告 · `G T` 个股分析
  - 策略与运维：`G F` 策略选股工厂 · `G I` 多角色投研 · `G V` 每日复盘 · `G P` 推送通道 · `G C` 系统配置
- Bar Replay 盲测训练快捷键：`Space` / `→` 推进下一根 K 线 · `B` 半仓买入 · `S` 全部清仓
- `?`：查看完整键盘快捷键一览

---

## 插件扩展体系与开箱官方插件

AlphaPulse 采用热插拔插件架构。**无需修改核心源码**，在 `plugins/` 对应子目录下新建 `.py` 文件并导出 `register(manager)` 函数后，在 **「系统配置 → 插件中心」** 点击 **「热重载插件」** 即可即时生效并动态启停。

支持**六大插件扩展点**（仓库已内置 13 个开箱即用官方插件）：

- `plugins/providers/`：自定义行情或公告数据源（继承 `BaseDataProvider`）
- `plugins/indicators/`：自定义技术指标（继承 `BaseIndicator`，自动接入 K 线主图叠加或副图切换；内置 `kama`、`rsrs`、`chan` 缠论笔与中枢）
- `plugins/strategies/`：自定义量化选股与回测策略（继承 `BaseStrategy`，同时支持选股与组合回测；内置 `shrink_pullback_low_risk`）
- `plugins/notifiers/`：自定义推送渠道（继承 `BaseNotifier`；内置 `telegram`、`discord`、`bark`）
- `plugins/agents/`：自定义 AI 投研分析师角色（继承 `BaseAnalystAgent`，并发接入多空辩论；内置 `fundamental_auditor` 财报审计官）
- `plugins/tools/`：自定义统一数据工具（继承 `BaseDataTool`，自动同步暴露至 AI 副驾驶、MCP Server 与 Open Tool Gateway；内置 `alt_alpha_factors`、`reflective_memory_tool`、`etf_rotation_plugin`、`convertible_bond_radar`、`factor_ic_lab`）

> 完整六类插件基类签名、字段清单与开箱模板请参见 [plugins/README.md](plugins/README.md)。

---

## 项目目录结构

```text
AlphaPulse/
├── backend/              # FastAPI 本地投研引擎、量化计算、DuckDB 数据湖、AI 副驾驶与 MCP Server
├── frontend/             # React 19 + TypeScript + ECharts / Lightweight Charts 专业交易终端
├── desktop/              # Tauri 2 原生桌面端外壳与系统托盘集成（当前正式支持 Windows x64）
├── plugins/              # 六大热插拔插件目录与 13 个开箱官方插件
├── integrations/         # 外部生态集成（含 Magpie LLM 网关插件）
├── scripts/              # Windows / macOS / Linux 本地开发与桌面端打包脚本
├── docs/                 # 架构设计、部署运维与工程规范文档
├── docker-compose.yml    # 生产级双容器编排配置（非 root 自适应降权 + Nginx 流式/WS 反代）
├── .dockerignore         # 容器构建上下文白名单与敏感凭据/跨平台产物隔离
└── .env.example          # 环境变量配置模板
```

---

## 相关文档

- 系统概要架构与模块设计蓝图：[docs/HLD.md](docs/HLD.md)
- 桌面客户端使用与打包指南：[desktop/README.md](desktop/README.md)
- 生产环境部署与运维指南：[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- 第三方插件开发手册（六大扩展点）：[plugins/README.md](plugins/README.md)
- Magpie LLM 网关插件说明：[integrations/magpie-plugin-alphapulse/README.md](integrations/magpie-plugin-alphapulse/README.md)
- 参与开源贡献：[CONTRIBUTING.md](CONTRIBUTING.md)

---

## 开源协议与免责声明

- 本项目基于 [MIT License](LICENSE) 开源。
- **合规免责声明**：本系统所有行情数据、期权/期指统计、可转债/ETF 指标、策略回测、盘中信号、封单预警与 AI 研报均基于公开免费渠道自动生成，**仅供本地学习研究与风控辅助参考，不构成任何投资建议**。本系统**不包含也不支持任何实盘自动下单或券商委托交易接口**；股市有风险，决策请独立审慎判断。
