<div align="center">

<img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="96" height="96" />

# AlphaPulse

**开源、本地优先（Local-First）、零付费数据源的 A 股全周期智能投研与交易决策工作台**

[![License: MIT](https://img.shields.io/badge/License-MIT-16a34a?style=flat-square)](LICENSE)
[![Release](https://img.shields.io/badge/Release-v1.1.0-2563eb?style=flat-square)](https://github.com/lee-lipeng/AlphaPulse/releases)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square)](backend/pyproject.toml)
[![React 19](https://img.shields.io/badge/React-19-087ea4?style=flat-square)](frontend/package.json)
[![Tauri 2 (Windows)](https://img.shields.io/badge/Desktop-Windows%20x64-f59e0b?style=flat-square)](desktop/README.md)
[![Docker Ready](https://img.shields.io/badge/Docker-Compose-0db7ed?style=flat-square)](docs/DEPLOYMENT.md)

[界面预览](#界面预览) · [快速开始](#快速开始) · [AI 一键安装](#ai-agent-一键安装与配置) · [核心亮点](#核心亮点) · [系统架构](#系统架构) · [工作台一览](#核心工作台) · [Windows 桌面端](desktop/README.md) · [生产部署指南](docs/DEPLOYMENT.md) · [插件开发](plugins/README.md)

<br />

<img src="docs/assets/preview-showcase.gif" alt="AlphaPulse 核心工作台实景演示" width="100%" />
<sub>行情首页驾驶舱 · 个股专业 K 线与历史相似走势 · AI 全工具副驾驶 · 涨停连板与情绪周期 · 宽基 ETF 与国家队监测</sub>

</div>

---

AlphaPulse 面向个人进阶交易者与本地量化投研爱好者，将 **盘前计划 → 集合竞价 → 盘中策略与风控 → 期权/ETF/可转债 → 资金情绪与个股体检 → 多因子选股与防过拟合回测 → 盲测训练与交割单复盘 → 全工具感知 AI 副驾驶 → 多渠道风控推送** 整合在一个纯本地运行的专业终端中。

> [!NOTE]
> 所有行情、估值、ETF 份额与衍生品数据均来自免密公开渠道；个人账本、API Key 与推送凭据全部在本地加密存储（`AES-256-GCM`），**无需购买商业行情接口，也不依赖任何云端账号**。

---

## 核心亮点

- **零付费多源直连与自适应容灾**：内置通达信（TDX）二进制 TCP 直连、腾讯、新浪、东方财富、巨潮资讯、上交所/深交所/中金所公开接口、AkShare 与 BaoStock，配备半开探针熔断器自动切换，可选接入免费的同花顺「扶摇」API 增强。
- **金融级数据真实性与防幻觉规范**：严格遵循中国 A 股交易日历双锚点、个股 `241` 分钟槽位分时对齐、科创板 `688` 股/手校准、指数无伪 VWAP 视图，以及盘中策略信号与次日观察池单交易日隔离。
- **本地分层数据湖与隐私加密备份**：采用 `MemoryTTLCache + DuckDB/Parquet 数据湖 + SQLite WAL (可选 PostgreSQL)` 三层本地存储，盘后静默增量补齐全市场日线与情绪对账，支持一键导出/幂等还原 `.apbak` 端到端加密备份包。
- **全工具感知 AI 副驾驶与双向 MCP 生态**：自由接入 DeepSeek / OpenAI / Claude / Gemini / 智谱 / 通义 / Ollama 或本地 Magpie 网关；**41+ 项统一量化工具**同时驱动右侧 AI 副驾驶（`Ctrl+J`）、7+N 节点多空对抗辩论、标准 MCP Server（HTTP & Stdio）与 REST Tool Gateway。
- **热插拔插件体系与多渠道风控预警**：提供六大 Python 插件扩展点并内置 **13 个官方插件**，支持在界面一键热重载；支持飞书、钉钉、企微/微信、SMTP、Telegram、Discord 与 Bark 推送，内置防刷屏冷却去重与出站 SSRF 防护。

---

## 界面预览

> 点击任意截图可查看 `1440×900` 原生高清界面细节（所有演示界面均基于真实公开市场数据渲染）。

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview.png"><img src="docs/assets/preview-overview.png" alt="行情首页驾驶舱" width="100%" /></a><br />
      <strong>行情首页驾驶舱</strong><br />
      <sub>全市场涨跌分布 · 五维晴雨表 · 跨日市场深度洞察</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-copilot.png"><img src="docs/assets/preview-copilot.png" alt="专业 K 线与 AI 副驾驶同屏" width="100%" /></a><br />
      <strong>个股 K 线与全工具 AI 副驾驶同屏</strong><br />
      <sub>多周期 K 线 · 历史相似走势 · 41+ 数据工具 Function Calling</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-sentiment.png"><img src="docs/assets/preview-sentiment.png" alt="涨停连板天梯与情绪周期" width="100%" /></a><br />
      <strong>涨停连板与情绪周期</strong><br />
      <sub>主线题材生命周期时钟 · 连板天梯 · 情绪周期双轴演进</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-etf.png"><img src="docs/assets/preview-etf.png" alt="宽基 ETF 与国家队监测" width="100%" /></a><br />
      <strong>宽基 ETF 与国家队监测</strong><br />
      <sub>18 大宽基 ETF 交易所真实份额 · 净申赎曲线 · 国家队持仓穿透</sub>
    </td>
  </tr>
</table>

<details>
<summary><strong>查看更多：个股分析全宽专业 K 线 / CYQ 筹码分布 / 历史相似走势视图</strong></summary>

<p align="center">
  <a href="docs/assets/preview-technical.png"><img src="docs/assets/preview-technical.png" alt="个股分析专业 K 线与 CYQ 筹码分布" width="100%" /></a>
</p>

</details>

---

## 快速开始

### 选择适合你的运行方式

| 运行方式 | 适用平台 | 推荐场景 | 入口 / 文档 |
| :--- | :--- | :--- | :--- |
| **AI Agent 自动安装与配置** | Windows / macOS / Linux | 交由 Claude Code / Codex / Cursor / Antigravity 自动完成环境预检、部署与初始化配置 | [复制下方提示词](#ai-agent-一键安装与配置) |
| **Windows 桌面客户端** | Windows 10/11 (x64) | 个人日常盯盘、系统托盘盘中常驻守护 | [下载安装包](https://github.com/lee-lipeng/AlphaPulse/releases) · [desktop/README.md](desktop/README.md) |
| **本地浏览器一键启动** | Windows / macOS / Linux | 本机快速体验、二次开发与插件调试 | `scripts/dev.ps1` · `scripts/dev.sh` |
| **Docker Compose 部署** | Linux 服务器 / NAS / macOS / Windows | 7×24 无人值守运行、盘后定时落湖与远程推送 | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |

### AI Agent 一键安装与配置

将以下提示词复制发送给 **Claude Code、Codex、Cursor、Antigravity、Windsurf、Cline** 等具备终端执行能力的 AI Agent，即可自动完成环境预检、项目拉取、配置加固与启动验收：

```text
请帮我自动完成 AlphaPulse（https://github.com/lee-lipeng/AlphaPulse.git）的本地拉取、环境配置与启动验收：

1. 仓库准备与规范对齐：若当前不在项目目录内，执行 git clone https://github.com/lee-lipeng/AlphaPulse.git 并进入根目录；先阅读 README.md 与 docs/DEPLOYMENT.md（Windows 桌面端另读 desktop/README.md），严格遵循仓库既有脚本与单进程架构约束（workers=1）。
2. 环境预检与部署选型：检测当前操作系统及已安装工具链（Docker Compose、uv、Python 3.12、Node.js 24 LTS / fnm），结合环境向我推荐并执行最匹配的方案：
   - Docker Compose 常驻部署（Linux 服务器 / NAS / 跨平台首选）：若 .env 不存在则基于 .env.example 创建，随后执行 docker compose up -d --build 启动容器服务。
   - 本地源码一键启动（桌面体验 / 二次开发）：确认 Python 3.12（uv）与 Node.js 24 LTS 就绪后，Windows 运行 .\scripts\dev.ps1，macOS / Linux 运行 bash ./scripts/dev.sh。
   - Windows x64 原生桌面端：执行 uv tool install ./backend（或在 backend/ 下执行 uv sync）就绪本地后端，按 desktop/README.md 引导安装 Releases 安装包或执行 .\scripts\build-desktop.ps1。
3. 配置与安全基线：保护已有 .env、./data 数据湖与 ~/.alphapulse 密钥目录不被覆盖；若需非本机或公网访问，在 .env 中设置 ALPHAPULSE_ENABLE_DOCS=false，并按实际访问源同步配置 ALPHAPULSE_CORS_ORIGINS、ALPHAPULSE_WEB_BASE_URL 及可选的 ALPHAPULSE_EXTERNAL_API_KEY。
4. 就绪验收与交付：轮询健康探针（http://127.0.0.1:15173/api/v1/system/health 或 http://127.0.0.1:18000/api/v1/system/health）确认服务正常后，输出 Web 访问地址、「系统配置 → AI 模型网关」与「推送通道」初始化指引，并生成填入当前仓库真实绝对路径的本地 MCP 配置片段（uv --directory <仓库绝对路径>/backend run alphapulse mcp-stdio）。
```

### 方式一：Docker Compose 一键部署（跨平台 / 服务器推荐）

```bash
git clone https://github.com/lee-lipeng/AlphaPulse.git
cd AlphaPulse
cp .env.example .env
docker compose up -d --build
```

启动完成后访问 `http://127.0.0.1:15173`（后端健康探针：`http://127.0.0.1:15173/api/v1/system/health`）。

### 方式二：本地浏览器一键启动（Windows / macOS / Linux）

环境要求：**Python 3.12**（推荐 [`uv`](https://docs.astral.sh/uv/)）+ **Node.js 24 LTS**（支持 `fnm use` 自动切换）。

```powershell
# Windows（同时拉起后端 18000 与前端 15173）
.\scripts\dev.ps1
```

```bash
# macOS / Linux
bash ./scripts/dev.sh
```

启动后浏览器打开 `http://127.0.0.1:15173`（开发态 OpenAPI 文档位于 `http://127.0.0.1:18000/docs`）。

### 方式三：Windows 原生桌面客户端（当前仅正式验证 Windows x64）

1. 在本机准备 Python 3.12 后端环境（首次在仓库 `backend/` 目录执行 `uv sync`，或通过 `uv tool install ./backend` 全局安装）；
2. 前往 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) 下载 `AlphaPulse_<version>_x64-setup.exe`（NSIS 简体中文安装向导，推荐）或 `.msi` 安装包直接安装；
3. 或在本地通过 `.\scripts\build-desktop.ps1` 自行编译打包（需要 Rust 工具链与 Visual Studio C++ Build Tools）。

> [!NOTE]
> macOS / Linux 原生桌面端尚未完成实机适配与预编译测试，推荐直接使用上方的 **本地浏览器模式** 或 **Docker Compose** 部署；如需基于 Tauri 2.x 自行源码构建实验性版本，请参见 [desktop/README.md](desktop/README.md)。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Sources["零付费公开数据源"]
        S1["TDX TCP / 腾讯 / 新浪"]
        S2["东财 / 巨潮 / 交易所 / 中金所"]
        S3["AkShare / BaoStock / 扶摇(可选)"]
    end

    subgraph Core["本地后端微内核 (Python 3.12 · FastAPI)"]
        R["DataRouter 多源路由 & 半开熔断"]
        L["分层存储: TTL缓存 / DuckDB+Parquet / SQLite"]
        E["量化引擎: 盘中策略 / 竞价 / 技术 / 回测 / 衍生品"]
        P["PluginManager 六大热插拔扩展 (13 个内置插件)"]
        AI["AI 副驾驶 / 7+N 多空辩论 / MCP & Tool Gateway"]
    end

    subgraph Clients["终端与生态输出"]
        W["React 19 Web 终端 (Nginx / Vite)"]
        D["Windows Tauri 2 桌面端 (系统托盘常驻)"]
        N["多渠道风控推送 (飞书 / 钉钉 / 企微 / TG / Discord / Bark)"]
        M["外部 AI 客户端 (Claude Desktop / Cursor / Magpie)"]
    end

    Sources --> R --> E
    E <--> L
    P --> E
    P --> AI
    E --> AI
    Core --> W
    Core --> D
    Core --> N
    AI <--> M
```

> 完整模块分层、数据真实性约束与存储设计请参阅 [系统概要架构设计 (docs/HLD.md)](docs/HLD.md)。

---

## 核心工作台

| 动线分组 | 页面路由 | 核心定位与代表能力 |
| :--- | :--- | :--- |
| **盘中看盘** | **行情首页** `/` | 交易时钟智能驾驶舱、全市场 5,300+ 涨跌分布、多日市场深度洞察、大盘五维晴雨表、自选股与组合级量化风控（Beta / VaR / 相关性热力图） |
| **盘中看盘** | **盘中机会** `/intraday` | 大盘红绿灯总闸门 + 七大 A 股 T+1 实战策略 + 严格单交易日信号隔离与历史 `T+1` 胜率追踪 |
| **盘中看盘** | **集合竞价** `/auction` | `08:30–09:30` 盘前四宫格作战图（隔夜映射 / 公告排雷 / 昨日观察池兑现 / 开盘定调）与 `09:19/09:20/09:25` 三阶段切片对比 |
| **盘中看盘** | **资金异动** `/anomaly` | 盘中异动脉冲流、细分主线五维共振矩阵、题材五阶段生命周期时钟与真实主力资金流 |
| **盘中看盘** | **涨停连板** `/sentiment` | 涨跌停四池、连板天梯、剔除 ST 真实分层晋级率、0–100 情绪周期状态机、严重异动红线测算与龙虎榜 |
| **个股与板块** | **个股分析** `/technical` | 241 槽位精确分时、多周期专业 K 线 + 外置指标（KAMA / RSRS / 缠论）、Anchored VWAP、CYQ/VPVR、双周期联屏、Bar Replay 盲测训练、DuckDB 历史相似形态检索与一站式买卖作战卡 |
| **个股与板块** | **趋势与板块** `/trend` | 市场宽度演进、风格轮动矩阵、行业 RRG 相对轮动四象限与个股左右侧同屏评测 |
| **个股与板块** | **ETF 与国家队** `/national-etf` | 18 大宽基 ETF 交易所真实份额与 IOPV 折溢价、疑似护盘监测、国家队持有人穿透、全天候多资产 ETF 轮动与可转债四维雷达 |
| **个股与板块** | **期权与情绪** `/options` | 沪深 9 大 ETF 股票期权 Greeks/IV/Max Pain/Net GEX/QVIX 与中金所 7 大股指期货机构多空持仓 |
| **个股与板块** | **资讯与公告** `/news` | 财联社 / 金十 / 东财巨潮公告 / 扶摇四源去重聚合与金融反转语义情绪分级 |
| **选股与复盘** | **条件选股** `/screener` | 内置策略库 + AI 自然语言转透明 DSL + 多因子打分选股 + 严格 T+1 组合回测、参数热力图、Walk-Forward 样本外盲测与 RankIC 检验 |
| **选股与复盘** | **AI 多空辩论** `/agents` | 7+N 节点多空对抗深度辩论（支持反思记忆注入与外置专家插件）、研报归档与 `T+3/5/10` 复权胜率回填、双向 MCP 生态 |
| **选股与复盘** | **每日复盘** `/review` | 任意交易日快照回放、月度盈亏热力日历、券商交割单 CSV/TSV 自动列映射导入、净值曲线、R-Multiple / MAE-MFE 归因、错题本与流式 AI 复盘 |
| **终端运维** | **推送与设置** `/notifications` · `/settings` | 7 大推送渠道与盘中 60 秒动态风控预警、AI 模型网关、数据源熔断监控、插件中心热重载、`.apbak` 加密备份与脱敏诊断导出 |

<details>
<summary><strong>展开查看：常用全局键盘快捷键一览</strong></summary>

- `Ctrl + K`：全局命令面板（搜代码/名称/拼音首字母、跨页跳转、一键诊股/辩论）
- `Ctrl + J`：展开 / 收起右侧全工具感知 AI 副驾驶
- `Ctrl + S`：保存当前复盘手记或配置表单
- `[`：折叠 / 展开左侧导航栏 · `R`：刷新当前页面 · `?`：查看完整快捷键
- `G` 组合直达键：
  - 盘中盯盘：`G X` 盘中机会 · `G O` 行情首页 · `G A` 集合竞价 · `G M` 资金异动 · `G S` 涨停连板
  - 深度投研：`G D` 趋势与板块 · `G E` ETF 与国家队 · `G Q` 期权与情绪 · `G N` 资讯与公告 · `G T` 个股分析
  - 策略运维：`G F` 条件选股 · `G I` AI 多空辩论 · `G V` 每日复盘 · `G P` 推送通道 · `G C` 系统配置
- Bar Replay 盲测训练：`Space` / `→` 推进下一根 K 线 · `B` 半仓买入 · `S` 全部清仓

</details>

---

## AI 网关、MCP 开放生态与风控推送

### 1. AI 模型网关（BYOK / 本地模型 / Magpie）

进入 **「系统配置 → AI 模型网关」** 即可配置模型，密钥仅在本地加密保存：
- **直连模式（LiteLLM Direct）**：支持 DeepSeek、OpenAI、Anthropic Claude、Google Gemini、智谱 GLM、通义千问、硅基流动、OpenRouter 以及本地 Ollama，可按场景分设 Default / Fast / Reasoning 三档模型。
- **Magpie 本地统一网关**：一键探测本地 [Magpie](https://github.com/yetone/magpie)（默认 `http://127.0.0.1:3425`），或安装仓库内置的 [integrations/magpie-plugin-alphapulse](integrations/magpie-plugin-alphapulse/README.md) 实现托盘切换模型实时热重载。

### 2. 双向 MCP 与 Open REST Tool Gateway

AlphaPulse 通过单一工具注册表将全部内置与 `plugins/tools/` 插件工具统一暴露（可在 `.env` 中设置 `ALPHAPULSE_EXTERNAL_API_KEY` 开启 Bearer / `X-API-Key` 鉴权）：
- **HTTP MCP**：`http://127.0.0.1:18000/api/v1/mcp/rpc`（完整实现 Tools / Resources / Prompts，兼容 MCP `2024-11-05` / `2025-03-26`）
- **Open REST Tool Gateway**：`GET /api/v1/tools`、`GET /api/v1/tools/openai-schema`、`POST /api/v1/tools/{tool_name}/invoke`、`POST /api/v1/tools/batch`
- **Stdio MCP 桥接**（Claude Desktop / Cursor 直接接入）：

<details>
<summary><strong>展开查看：Claude Desktop / Cursor MCP Stdio 配置示例</strong></summary>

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

> 默认轻量代理模式会复用运行中的本地 AlphaPulse 后端（零冷启动、共享数据湖）；如需不预先启动后端服务，可在 `args` 末尾追加 `"--standalone"`。

</details>

### 3. 社交软件推送与盘中自动化风控

内置 **飞书（Card 2.0）、钉钉、企业微信/微信、SMTP 邮箱**，并通过官方插件开箱支持 **Telegram、Discord、Bark (iOS)**，全部配备防刷屏冷却去重与出站 SSRF 校验。

<details>
<summary><strong>展开查看：7 大推送渠道配置项与盘中自动化任务清单</strong></summary>

| 渠道 | 必填配置项 | 获取说明 |
| :--- | :--- | :--- |
| **飞书机器人** | `Webhook URL`、可选 `Secret` | 飞书群 → 设置 → 群机器人 → 自定义机器人（推荐开启签名校验） |
| **钉钉机器人** | `Webhook URL`、`加签 Secret` | 钉钉群 → 智能群助手 → 自定义机器人 → 安全设置勾选「加签」 |
| **企业微信 / 微信** | 企微 `Webhook URL`，或 PushPlus / Server酱 `Token` | 企业微信群机器人，或绑定微信的 PushPlus / Server酱令牌 |
| **电子邮箱 (SMTP)** | SMTP 主机、端口、发件箱、授权码、收件箱 | QQ / 163 / Gmail 开启 SMTP 后生成应用授权码 |
| **Telegram（插件）** | `Bot Token`、`Chat ID`、可选 `API Base` | 通过 `@BotFather` 获取 Token，支持自定义反代地址 |
| **Discord（插件）** | `Webhook URL` | 频道设置 → 整合 → 创建 Webhook，自动发送富卡片 Embed |
| **Bark iOS（插件）** | `Device Key`、可选自建 `Server URL` | 从 iOS Bark App 获取 Key，P0 紧急信号自动启用时效提醒 |

**核心自动化任务（严格按 A 股交易日历调度）**：
- `09:26` 早盘集合竞价简报（竞价定调、爆量先锋与弱转强名单）
- 盘中 `60s` 动态风控预警（自选价格触达、持仓连续跌破 VWAP、硬止损/`2×ATR14` 追踪止损、涨停买一封单骤降防炸、全市场炸板率与期指贴水异动、自定义多因子告警）
- `15:20` AI 研报 `T+3/5/10` 复权胜率回填 & `15:35` 每日收盘复盘简报推送

</details>

### 4. 六大热插拔插件体系（内置 13 个官方插件）

无需修改核心源码，在 `plugins/` 对应目录放置 `.py` 模块导出 `register(manager)`，即可在 **「系统设置 → 插件中心」** 热重载并动态启停：

`plugins/providers/`（数据源） · `plugins/indicators/`（技术指标：`kama`、`rsrs`、`chan`） · `plugins/strategies/`（选股与回测：`shrink_pullback_low_risk`） · `plugins/notifiers/`（推送：`telegram`、`discord`、`bark`） · `plugins/agents/`（专家辩手：`fundamental_auditor`） · `plugins/tools/`（数据工具：另类因子 / 反思记忆 / ETF 轮动 / 可转债雷达 / 因子 IC 实验室）。

> 完整开发模板与基类契约请参见 [第三方插件开发指南 (plugins/README.md)](plugins/README.md)。

---

## 文档导航与仓库结构

| 文档 | 内容说明 |
| :--- | :--- |
| [生产环境部署与运维指南](docs/DEPLOYMENT.md) | Docker Compose 双容器、低配服务器防 OOM 离线导入、环境变量、加密备份、反向代理与排障 |
| [Windows 桌面客户端指南](desktop/README.md) | Windows x64 安装包使用、托盘守护、源码打包、后端探测排障与 macOS/Linux 实验性构建说明 |
| [第三方插件开发手册](plugins/README.md) | 六大插件扩展点契约、13 个内置插件清单、代码示例与热重载调试 |
| [系统概要架构设计](docs/HLD.md) | 工程分层、数据真实性状态机、DuckDB 数据湖、MCP 工具网关与安全基线 |
| [Magpie LLM 网关插件](integrations/magpie-plugin-alphapulse/README.md) | 接入 Magpie 本地多模型池与热切换配置说明 |

<details>
<summary><strong>展开查看：项目仓库目录结构与技术栈</strong></summary>

```text
AlphaPulse/
├── backend/              # Python 3.12 · FastAPI · SQLAlchemy Async · DuckDB/Parquet · Polars · LiteLLM · APScheduler
├── frontend/             # React 19 · TypeScript · Vite 6 · Tailwind v4 · Lightweight Charts · ECharts 5 · Zustand
├── desktop/              # Tauri 2.x (Rust) 原生桌面端与系统托盘（当前正式支持 Windows x64）
├── plugins/              # 六大热插拔插件目录与 13 个开箱官方插件
├── integrations/         # 外部生态集成（含 Magpie LLM 网关插件）
├── scripts/              # 本地一键开发与桌面端打包脚本
├── docs/                 # 架构设计、生产部署运维与工程规范文档
├── docker-compose.yml    # 生产级双容器编排配置（非 root 自适应降权 + Nginx 动态 DNS / 流式 / WS 反代）
├── .dockerignore         # 容器构建上下文白名单与敏感凭据/跨平台依赖隔离
└── .env.example          # 环境变量配置模板
```

</details>

---

## 开源协议与免责声明

- 本项目基于 [MIT License](LICENSE) 开源。

> [!CAUTION]
> **合规与投资风险免责声明**：本系统所有行情数据、期权/期指统计、可转债/ETF 指标、策略回测、盘中信号、封单预警与 AI 研报均基于公开免费渠道自动生成，**仅供本地学习研究与风控辅助参考，不构成任何投资建议**。本系统**不包含也不支持任何实盘自动下单或券商委托交易接口**；股市有风险，决策请独立审慎判断。
