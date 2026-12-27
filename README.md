<div align="center">

<img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="96" height="96" />

# AlphaPulse

**开源、本地优先（Local-First）、零付费数据源的 A 股全周期智能投研与交易决策终端**

[![License: MIT](https://img.shields.io/badge/License-MIT-16a34a?style=flat-square)](LICENSE)
[![Release](https://img.shields.io/badge/Release-v2.0.0-6366f1?style=flat-square)](https://github.com/lee-lipeng/AlphaPulse/releases)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square)](backend/pyproject.toml)
[![React 19](https://img.shields.io/badge/React-19-087ea4?style=flat-square)](frontend/package.json)
[![Tauri 2 (Windows)](https://img.shields.io/badge/Desktop-Windows%20x64-f59e0b?style=flat-square)](desktop/README.md)
[![Docker Ready](https://img.shields.io/badge/Docker-Compose-0db7ed?style=flat-square)](docs/DEPLOYMENT.md)

[界面预览](#界面预览) · [快速开始](#快速开始) · [AI 一键安装](#ai-agent-一键安装与配置) · [核心亮点](#核心亮点) · [系统架构](#系统架构) · [十大核心工作台](#十大核心工作台) · [更新日志](CHANGELOG.md) · [Windows 桌面端](desktop/README.md) · [生产部署指南](docs/DEPLOYMENT.md) · [插件开发](plugins/README.md)

<br />

<img src="docs/assets/preview-showcase.gif" alt="AlphaPulse v2.0 Fey Atelier 核心工作台实景演示" width="100%" />
<sub>Fey Atelier 暗夜画廊终端 · 市场总览与自选画廊 · 个股 K 线与 AI 副驾驶 · 短线情绪天梯 · 宽基 ETF 与国家队 · 全球宏观五层终端 · AI 自进化中心 · 晨曦暖瓷浅色主题</sub>

</div>

---

**AlphaPulse v2.0** 面向个人进阶交易者与本地量化投研爱好者，采用全新 **Fey Atelier（暗夜画廊）** 现代机构终端界面，将 **全球宏观与跨市场六层融合 → 盘前计划与集合竞价 → 多股盯盘墙、短线板块联动与盘中七大策略 → 期权/期指/ETF/可转债 → 资金情绪、龙虎榜五态席位动力学与个股深度体检 → 多因子选股与严格 T+1 组合回测 → 盲测训练与知行合一交割复盘 → 7+N 多空辩论、全球宏观 AI 投委会与跨模块双环自进化 → 双向 MCP/Open REST 开放网关与多渠道高频风控推送** 完整收束于 **10 个高内聚工作台** 之中。

> [!NOTE]
> 所有 A 股行情、估值、ETF 份额、衍生品与全球宏观数据均来自免密公开渠道或免费开发者通道；个人账本、API Key、海外宏观代理与推送凭据全部在本地加密存储（`AES-256-GCM`），**无需购买商业行情接口，也不依赖任何云端账号**。

---

## 核心亮点

- **Fey Atelier 暗夜画廊设计语言与高频交易微交互**：顶部 **54px 居中悬浮磨砂导航岛**、底部 **28px 实时指数脉冲带**（`[` 一键显隐）、**统一悬浮玻璃右侧停靠坞**（盯盘窄栏 `]` / AI 副驾驶 `Ctrl+J` 互斥切换），内置 **6 套金融级深浅主题**（默认「暗夜画廊」+「晨曦暖瓷」等）与 4 种涨跌语义色；支持**全局标的右键快捷菜单**、**`G` 序列底部悬浮 HUD**、**`Ctrl+K` 自然语言直问 AI**、**`Alt+1~5` 子视图快切与会话记忆**、自选**列表/画廊双视图与行内秒筛**，以及个股页**上下切票（`Alt+[` / `Alt+]`）、多周期共振点击切图、五档盘口与买卖参考一键回填「以损定仓」**。
- **高稳定零付费多源直连与低延迟 BFF 架构**：内置沪深北交易所公开接口、巨潮资讯官方法定证券目录直连（单请求覆盖 6,200+ 标的）、通达信二进制 TCP 直连、腾讯、新浪、东方财富、AkShare、BaoStock 及可选免费的同花顺「扶摇」v2 REST / 六域 MCP 增强，叠加全球宏观免代理国内底座 + FRED / NY Fed / US Treasury / BIS / CFTC / OECD / IMF 海外官方通道；配备自适应半开探针熔断器、`push2` 冷却守卫、首页市场/个人双聚合 BFF 与 DuckDB 4 线程并行只读游标池。
- **金融级数据真实性与防幻觉规范**：严格执行中国 A 股交易日历双锚点、个股 `241` 分钟槽位分时对齐、科创板 `688` 股/手校准、指数无伪 VWAP 视图、日线重叠连续性校验与条数自补、严重异动 3/10/30 日分板块官方红线沙箱，以及盘中策略信号与次日观察池严格单交易日隔离。
- **全工具感知 AI 副驾驶、多空投委会与双向 MCP / Open REST 中心**：支持 DeepSeek / OpenAI / Claude / Gemini / 智谱 / 通义 / Ollama 或本地 Magpie 网关；**66 项统一量化工具**（61 内置 + 5 插件）经动态工具路由驱动右侧 AI 副驾驶、7+N 节点个股多空辩论、7 节点「华尔街全球宏观 AI 投委会」、标准 MCP Server（HTTP & Stdio）与交互式 Open REST Tool Gateway 调试台。
- **跨模块协同双环 AI 自进化与动态龙虎榜席位动力学**：统一抽象 **9 大强类型可演化策略域（`PolicyRegistry`）** 与四大顺指数大周期（带防抖迟滞带），贯通交割单合规、因子 RankIC、龙虎榜漂移与 AI 双向胜率诊断，内嵌 L0 物理红线、Shadow 双轨影子赛马、Canary 观察期自动回滚与 Git-like 版本回退；全量龙虎榜跨日轨迹结合经验贝叶斯收缩计算 **五态次日行为概率**，自动侦测席位风格漂移、新晋黑马与协同马甲/毒药同车图谱。
- **本地分层数据湖、六大热插拔插件与高频风控推送**：采用 `MemoryTTLCache 2.0 + DuckDB/Parquet（30 表）+ SQLite WAL（31 表，可选 PostgreSQL）` 三层存储，支持 `.apbak` 端到端加密备份；六大 Python 插件扩展点内置 **14 个官方插件**并支持界面热重载；内置/扩展 **7 大推送渠道**（飞书 Card 2.0、钉钉、企微/微信、SMTP、Telegram、Discord、Bark），覆盖 `10s` 高频微观防炸止损至盘后全流程自动化。

---

## 界面预览

> 点击任意截图可查看 `1280×800` 高清界面细节（所有界面均基于真实公开市场数据在本地实时渲染）。

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview.png"><img src="docs/assets/preview-overview.png" alt="市场总览驾驶舱" width="100%" /></a><br />
      <strong>市场总览驾驶舱（Fey 暗夜画廊）</strong><br />
      <sub>悬浮灵动导航岛 · 圆弧仓位仪表 · 10 大宽基微光矩阵 · 流光涨跌光谱</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-copilot.png"><img src="docs/assets/preview-copilot.png" alt="个股分析与右侧 AI 副驾驶同屏" width="100%" /></a><br />
      <strong>个股深度分析与悬浮 AI 副驾驶同屏</strong><br />
      <sub>多周期专业 K 线 · 筹码火焰与相似走势 · 66 项真实数据工具实时调用</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-sentiment.png"><img src="docs/assets/preview-sentiment.png" alt="短线情绪与连板天梯" width="100%" /></a><br />
      <strong>短线情绪与连板天梯</strong><br />
      <sub>0–100 情绪周期双轴演进 · 剔除 ST 真实分层晋级率 · 涨跌停四池</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-etf.png"><img src="docs/assets/preview-etf.png" alt="宽基 ETF 与国家队监测" width="100%" /></a><br />
      <strong>宽基 ETF 与国家队监测</strong><br />
      <sub>18 大宽基 ETF 交易所真实份额 · 净申赎趋势 · 国家队持仓穿透</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-macro.png"><img src="docs/assets/preview-macro.png" alt="全球宏观五层终端" width="100%" /></a><br />
      <strong>全球宏观五层终端</strong><br />
      <sub>美元净流动性 · 全球央行利率矩阵 · 桥水四象限 · 9 项黑天鹅红线</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-review.png"><img src="docs/assets/preview-review.png" alt="复盘与 AI 自进化中心" width="100%" /></a><br />
      <strong>复盘与 AI 自进化中心</strong><br />
      <sub>策略健康度圆弧仪表 · 9 域策略版本治理 · Shadow 赛马与五态席位图谱</sub>
    </td>
  </tr>
</table>

<details>
<summary><strong>展开查看更多：全宽专业 K 线与 CYQ 筹码分布 · 晨曦暖瓷（Daylight Ivory）浅色主题</strong></summary>

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-technical.png"><img src="docs/assets/preview-technical.png" alt="全宽个股专业 K 线与 CYQ 筹码分布" width="100%" /></a><br />
      <strong>全宽专业 K 线 · CYQ 筹码 · 买卖价位安全垫</strong>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview-light.png"><img src="docs/assets/preview-overview-light.png" alt="晨曦暖瓷浅色主题" width="100%" /></a><br />
      <strong>晨曦暖瓷（Daylight Ivory）温润浅色皮肤</strong>
    </td>
  </tr>
</table>

</details>

---

## 快速开始

### 选择适合你的运行方式

| 运行方式 | 适用平台 | 推荐场景 | 入口 / 文档 |
| :--- | :--- | :--- | :--- |
| **AI Agent 自动安装与配置** | Windows / macOS / Linux | 交由 Claude Code / Codex / Cursor / Antigravity 自动完成环境预检、部署与初始化配置 | [复制下方提示词](#ai-agent-一键安装与配置) |
| **Windows 桌面客户端** | Windows 10/11 (x64) | 个人日常盯盘、免 Python 环境开箱即用、系统托盘盘中常驻守护 | [下载 v2.0.0 安装包](https://github.com/lee-lipeng/AlphaPulse/releases) · [desktop/README.md](desktop/README.md) |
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
   - Windows x64 原生桌面端：按 desktop/README.md 下载全量一体安装包（内置 Python 3.12 与全部后端依赖，免环境开箱即用），或本机执行 .\scripts\build-desktop.ps1 构建。
3. 配置与安全基线：保护已有 .env、./data 数据湖与 ~/.alphapulse 密钥目录不被覆盖；默认仅绑定本机环回；远程访问须通过受信网络或配置带认证的 HTTPS 反向代理，再按实际访问源配置 ALPHAPULSE_CORS_ORIGINS、ALPHAPULSE_WEB_BASE_URL 及可选的 ALPHAPULSE_EXTERNAL_API_KEY。
4. 就绪验收与交付：轮询健康探针（http://127.0.0.1:15173/api/v1/system/health 或 http://127.0.0.1:18000/api/v1/system/health）确认服务正常后，输出 Web 访问地址、「系统与集成中心 → AI 模型设置」与「预警与推送」初始化指引，并生成填入当前仓库真实绝对路径的本地 MCP 配置片段（uv --directory <仓库绝对路径>/backend run alphapulse mcp-stdio）。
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

### 方式三：Windows 原生桌面客户端（Windows x64 正式验证）

1. 前往 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) 下载 Windows x64 全量一体安装包（推荐 NSIS `AlphaPulse_2.0.0_x64-setup.exe`，也提供 WiX `AlphaPulse_2.0.0_x64_zh-CN.msi`）。安装包已内置独立 Python 3.12 后端运行时与 14 个官方插件，无需另装 Python。
2. 如需自行编译，按 [桌面端文档](desktop/README.md) 准备工具链并运行 `.\scripts\build-desktop.ps1`。

> [!NOTE]
> macOS / Linux 原生桌面端尚未完成实机适配与预编译测试，推荐直接使用上方的 **本地浏览器模式** 或 **Docker Compose** 部署；实验性源码构建请参见 [desktop/README.md](desktop/README.md)。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Sources["零付费公开数据源"]
        S1["国内行情与目录: 沪深北交易所 / 巨潮目录 / TDX TCP / 腾讯 / 新浪 / 东财 / AkShare / BaoStock / 扶摇(可选)"]
        S2["衍生品与 ETF: 沪深交易所份额 / 9大ETF期权链 / 中金所机构多空持仓"]
        S3["全球宏观双通道: 东财/商务部/华尔街见闻 + FRED / NY Fed / US Treasury / BIS / CFTC / OECD / IMF"]
    end

    subgraph Core["本地后端微内核 (Python 3.12 · FastAPI · 15 API 路由 + BFF + WS)"]
        R["DataRouter 自适应路由 / 半开探针熔断 / push2 冷却守卫"]
        L["分层存储: MemoryTTLCache 2.0 / DuckDB 30 表并行读池 / SQLite 31 业务表"]
        E["量化引擎: 盘中七策略 / 竞价 / 短线联动 / 全球宏观 & 6 层融合 / 技术筹码 / 期权 ETF / T+1 回测"]
        EV["双环自进化与席位动力学: PolicyRegistry (9 域) / 跨模块协同中枢 / Shadow 赛马 / LHB 五态图谱"]
        P["PluginManager 六大热插拔扩展 (14 个官方插件)"]
        AI["AgentRuntime 动态工具路由 / 7+N 个股辩论 / 7 节点宏观投委会 / 66 项工具 MCP & REST Gateway"]
    end

    subgraph Clients["终端与生态输出"]
        W["React 19 Fey Atelier 终端 (10 大工作台 · 6 套主题 · 全局右键与快捷键体系)"]
        D["Windows Tauri 2 桌面端 (独立内置后端 · 系统托盘常驻与优雅刷盘)"]
        N["7 大渠道风控推送 (飞书 / 钉钉 / 企微 / SMTP / TG / Discord / Bark)"]
        M["外部 AI 客户端 (Claude Desktop / Cursor / Magpie / Dify / n8n)"]
    end

    Sources --> R --> E
    E <--> L
    EV <--> L
    EV --> E
    EV --> AI
    P --> E
    P --> AI
    E --> AI
    Core --> W
    Core --> D
    Core --> N
    AI <--> M
```

> 完整工程分层、数据真实性防线、分层存储模型与安全边界请参阅 [系统概要架构设计 (docs/HLD.md)](docs/HLD.md) 及 [软件开发需求说明书 (docs/SRS.md)](docs/SRS.md)。

---

## 十大核心工作台

AlphaPulse v2.0 将原有分散的 19 个业务页面按真实交易动线整合为 **10 个高内聚工作台**（顶部居中悬浮导航岛一行直达 9 大投研工作台 + 右侧齿轮进入系统中心），复合工作台支持 `Alt+1~5` 子视图快切与会话记忆，并完整保留所有历史旧路由书签自动重定向。

| 导航分组 | 工作台名称与路由 | 聚合子视图与核心能力 | 快捷键 |
| :--- | :--- | :--- | :---: |
| **实时看盘** | **市场总览** `/` | 交易时钟智能驾驶舱（圆弧建议仓位仪表）、10 大宽基微光矩阵、全市场 5,300+ 流光涨跌光谱与黄白线剪刀差、六层跨市场共振、自选观察（**列表/画廊双视图 + 行内秒筛 + 代码复制**）与模拟持仓量化风控（Beta / VaR / 相关性） | `G` `O` |
| **实时看盘** | **盘中实战** `/battle` | **① 盘中机会与总闸门**：红绿灯总闸门（含四层海外/事件风控）+ 七大 A 股 T+1 策略与单日隔离<br>**② 集合竞价与盘前**：08:30–09:30 四宫格作战图、10s 竞价微结构曲线与三时点切片<br>**③ 多股分时盯盘墙**：`2×2 / 3×2 / 3×3` 共享 WS 分时同屏墙 | `G` `B` |
| **实时看盘** | **短线情绪** `/short-term` | **① 涨停连板与情绪周期**：涨跌停四池、连板天梯、剔除 ST 真实晋级率、0–100 情绪周期与压异动红线沙箱<br>**② 短线板块分时联动**：板块强弱分时赛跑、进攻退潮双翼、同主线五类角色同屏对比与防诱多红灯<br>**③ 资金异动与主力流**：盘中脉冲流、全天量能动态预测、题材五阶段生命周期与主力资金流 | `G` `S` |
| **深度投研** | **个股分析** `/stock/:symbol` | 241 槽位分时、多周期 K 线 + 外置插件指标（KAMA / RSRS / 缠论）、CYQ/VPVR 筹码火焰、双周期联屏、Bar Replay 盲测训练、DuckDB 历史相似走势、巨潮公告排雷、**上下切票器 + 多周期共振点击切图 + 五档盘口/买卖参考点击一键回填「以损定仓」**与买前 6 项反冲动体检 | `G` `T` |
| **深度投研** | **趋势ETF** `/markets` | **① 趋势周期与行业 RRG**：多指数趋势与市场宽度、五维顶底共振、申万行业 RRG 四象限与个股左右侧评测<br>**② 宽基 ETF 与国家队**：18 大宽基 ETF 交易所真实份额与 IOPV 折溢价、国家队季报穿透与多资产轮动/可转债雷达<br>**③ 期权波动与中金所期指**：9 大 ETF 期权 T 型报价 / Greeks / Max Pain / Net GEX / QVIX 与中金所 7 大期指持仓 | `G` `M` |
| **深度投研** | **宏观资讯** `/macro` | **① 全球宏观五层终端**：美元净流动性、全球央行利率与 FedWatch、桥水增长-通胀四象限、CFTC COT / OECD / IMF、美元微笑、9 项黑天鹅红线与 7 节点全球宏观 AI 投委会<br>**② 资讯电报与巨潮公告**：财联社 / 金十 / 东财巨潮 / 扶摇四源去重与 S/A/B/C 金融反转语义分级 | `G` `W` |
| **深度投研** | **选股回测** `/screener` | 内置与插件策略库、AI 自然语言转透明 DSL、多因子复合打分选股、严格 T+1 组合级事件回测、二维参数热力图、Walk-Forward 样本外盲测与 RankIC 实验室 | `G` `F` |
| **复盘与 AI** | **复盘进化** `/review` | **① 每日复盘与交割归因**：任意交易日回放、作战计划表与知行合一合规度、盘后四时段联动复盘、盈亏日历、券商交割单导入与 R-Multiple / MAE-MFE 归因<br>**② AI 自进化中心**：顺指数大周期诊断、9 域策略治理与 Git-like 回滚、Shadow 影子赛马、Canary 自动回滚与龙虎榜五态席位动力学/协同马甲图谱 | `G` `V` |
| **复盘与 AI** | **AI研报** `/research-ai` | 7+N 节点个股多空对抗深度辩论（支持反思记忆、财报排雷审计官与全球宏观策略师插件）、研报归档与 `T+3/5/10` 复权真实收益回溯 | `G` `I` |
| **系统中心** | **系统与集成中心** `/settings` | **① 系统配置**：6 套主题外观、AI 模型网关（LiteLLM / Magpie）、多源熔断健康、DuckDB 数据湖与 `.apbak` 加密备份、14 个官方插件热重载<br>**② 预警与推送**：7 大推送渠道与 10s–盘后全时段风控规则<br>**③ 运行时治理**：L1 热配置中心与 27 项定时任务调度<br>**④ 开放接口与 MCP**：66 项工具目录、在线交互式参数调试台、OpenAI Schema 与 MCP 一键接入片段 | `G` `C` |

<details>
<summary><strong>展开查看：全局键盘快捷键与高效率微交互一览</strong></summary>

- `Ctrl + K`：打开统一命令与证券检索中心（搜代码/名称/拼音、执行终端命令，**输入自然语言按 Enter 直接唤醒 AI 副驾驶作答**；证券项支持 `Enter` K线 / `Alt+Enter` 左右侧 / `Shift+Enter` 多空辩论）
- `Ctrl + J`：展开 / 收起右侧悬浮玻璃 AI 助手停靠栏（支持自动采集当前页状态与 66 项工具调用）
- `]`：展开 / 收起右侧快捷自选与持仓盯盘窄栏 · `[`：显示 / 隐藏底部 28px 实时行情脉冲带
- `右键标的`：在全站任意表格行、自选卡片、指数卡或个股头部唤起 **Fey 全局右键快捷菜单**（速览 / 开K线 / AI诊股 / 复制代码 / 加删自选 / 板块联动 / 左右侧 / 多空辩论）
- `G` 组合秒跳（按 `G` 底部浮现交互式悬浮 HUD，再按模块键直达）：`G O` 市场总览 · `G B` 盘中实战 · `G S` 短线情绪 · `G T` 个股分析 · `G M` 趋势ETF · `G W` 宏观资讯 · `G F` 选股回测 · `G V` 复盘进化 · `G I` AI研报 · `G C` 系统中心
- `Alt + 1 ~ 5`：在复合工作台内快速切换子标签页 · `Alt + [` / `Alt + ]`：在个股分析页按自选/最近顺序上下切票
- `Space`：聚焦行情行或自选卡片时弹出分时+日K速览浮窗（支持 `↑/↓` 连续切票与一键 AI 诊股）
- `R`：立即刷新当前工作台 · `Ctrl + S`：保存复盘手记或配置 · `?`：快捷键一览 · `Esc`：关闭最上层浮层或清空并失焦筛选框
- Bar Replay 盲测训练：`Space` / `→` 推进下一根 K 线 · `B` 半仓买入 · `S` 全部清仓

</details>

---

## AI 网关、双向 MCP 开放生态与风控推送

### 1. AI 模型网关（BYOK / 本地模型 / Magpie）

进入 **「系统与集成中心 → AI 模型设置」** 即可配置模型，密钥仅在本地加密保存：
- **直连模式（LiteLLM Direct）**：支持 DeepSeek、OpenAI、Anthropic Claude、Google Gemini、智谱 GLM、通义千问、硅基流动、OpenRouter 以及本地 Ollama，可按场景分设主力 / 快速 / 推理三档模型。
- **Magpie 本地统一网关**：一键探测本地 [Magpie](https://github.com/yetone/magpie)（默认 `http://127.0.0.1:3425`），或安装仓库内置的 [integrations/magpie-plugin-alphapulse](integrations/magpie-plugin-alphapulse/README.md) 实现托盘切换模型毫秒级热重载。

### 2. 双向 MCP 与 Open REST Tool Gateway

AlphaPulse 通过单一工具注册表将全部 **66 项量化工具**（61 项内置工具 + 5 项 `plugins/tools/` 官方插件工具，含只读查询、沙箱模拟与本地受控变更提案三级权限）统一对外暴露，并在 **「系统与集成中心 → 开放接口与 MCP」** 提供可视化在线调试台（可在 `.env` 中配置 `ALPHAPULSE_EXTERNAL_API_KEY` 开启 Bearer / `X-API-Key` 鉴权，外部 MCP 调用自动拦截 `propose_mutation` 变更提案工具）：
- **HTTP MCP**：`http://127.0.0.1:18000/api/v1/mcp/rpc`（完整实现 Tools / 12 项静态 Resources + 2 类动态 Resource Templates / 4 项投研 Prompts，兼容 MCP `2024-11-05` / `2025-03-26`）
- **Open REST Tool Gateway**：`GET /api/v1/tools`、`GET /api/v1/tools/openai-schema`、`GET /api/v1/tools/pages`、`POST /api/v1/tools/{tool_name}/invoke`、`POST /api/v1/tools/batch`
- **数据源能力自省**：读取 `alphapulse://system/data-sources` 或调用 `get_system_overview` 可查看各源 `scan_markets` 整板扫描范围与实时健康/熔断状态；读取 `alphapulse://market/overview` 或调用 `get_market_overview` 可获取当次全市场样本的市场与来源分布。
- **远端 MCP 消费**：内置同花顺扶摇 **六域 HTTP MCP 客户端**（`a-share` / `a-share-index` / `fund` / `meta` / `futures` / `options`），配置免费 Key 后自动与本地工具融合。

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

> 默认轻量代理模式复用运行中的本地 AlphaPulse 后端（零冷启动、共享数据湖）；如需无后端独立启动，可在 `args` 末尾追加 `"--standalone"`。

</details>

### 3. 社交软件推送与全时段自动化风控

内置 **飞书（Card 2.0）、钉钉、企业微信/微信、SMTP 邮箱**，并通过官方插件开箱支持 **Telegram、Discord、Bark (iOS)**，全部配备防刷屏冷却去重与出站 SSRF 校验。

<details>
<summary><strong>展开查看：7 大推送渠道配置项与全时段自动化调度清单</strong></summary>

| 渠道 | 必填配置项 | 获取说明 |
| :--- | :--- | :--- |
| **飞书机器人** | `Webhook URL`、可选 `Secret` | 飞书群 → 设置 → 群机器人 → 自定义机器人（推荐开启签名校验） |
| **钉钉机器人** | `Webhook URL`、`加签 Secret` | 钉钉群 → 智能群助手 → 自定义机器人 → 安全设置勾选「加签」 |
| **企业微信 / 微信** | 企微 `Webhook URL`，或 PushPlus / Server酱 `Token` | 企业微信群机器人，或绑定微信的 PushPlus / Server酱令牌 |
| **电子邮箱 (SMTP)** | SMTP 主机、端口、发件箱、授权码、收件箱 | QQ / 163 / Gmail 开启 SMTP 后生成应用授权码 |
| **Telegram（插件）** | `Bot Token`、`Chat ID`、可选 `API Base` | 通过 `@BotFather` 获取 Token，支持自定义反代地址 |
| **Discord（插件）** | `Webhook URL` | 频道设置 → 整合 → 创建 Webhook，自动发送富卡片 Embed |
| **Bark iOS（插件）** | `Device Key`、可选自建 `Server URL` | 从 iOS Bark App 获取 Key，P0 紧急信号自动启用时效提醒 |

**核心自动化任务（严格按 A 股交易日历与跨市场时段调度，可在「运行时治理」页热配置）**：
- `07:20` / `16:20` 全球宏观数据湖双时点增量同步，叠加每 `2h` 全球宏观 9 项黑天鹅预警巡检
- `08:35` 巨潮官方证券目录刷新 & `08:45` 盘前个人战术简报推送
- `09:15–09:25` 每 `10s` 采集竞价微结构曲线；`09:19:50` / `09:20:08` / `09:25:05` 三时点竞价定格落湖；`09:26` 集合竞价雷达简报推送
- 盘中高频守护：每 `10s` 微观防炸/回封/封单骤降/止损预警、每 `15s` 自选股价格触达、每 `30s` 四源快讯 S 级催化、每 `60s` 综合结构风控与板块情绪分时采样
- `14:45` 尾盘 T+1 信号归档；`15:08` 核心梯队 1m 分时与股性基因归档；`15:20` AI 研报 `T+3/5/10` 复权胜率回填；`15:25` 概念映射同步
- `15:35` 全市场数据湖追赶落湖与每日收盘复盘推送；`15:42` 快环在线自进化（T+1 回填 → 周期同步 → MWU 倍率 → Shadow 计分 → Canary 巡检）；`16:05` 期权与中金所机构持仓落湖
- `18:30` 龙虎榜全量落湖、五态席位动力学重算与完整复盘刷新；`19:00` 慢环深度进化（Trust-Region 寻优 + 跨模块协同诊断 + Text-Policy 演化）
- 非盘中后台静默水合：每 `2m` 补齐历史日线、每 `20m` 水合近 90 日龙虎榜明细、每 `30m` 数据湖追赶巡检

</details>

### 4. 六大热插拔插件体系（内置 14 个官方插件）

无需修改核心源码，在 `plugins/` 对应目录放置 `.py` 模块导出 `register(manager)`，即可在 **「系统与集成中心 → 插件与运行状态」** 热重载并动态启停：

`plugins/providers/`（数据源） · `plugins/indicators/`（技术指标：`kama`、`rsrs`、`chan`） · `plugins/strategies/`（选股与回测：`shrink_pullback_low_risk`） · `plugins/notifiers/`（推送：`telegram`、`discord`、`bark`） · `plugins/agents/`（专家辩手：`fundamental_auditor`、`global_macro_strategist`） · `plugins/tools/`（数据工具：另类因子 / 反思记忆 / ETF 轮动 / 可转债雷达 / 因子 IC 实验室）。

> 完整开发模板与基类契约请参见 [第三方插件开发指南 (plugins/README.md)](plugins/README.md)。

---

## 文档导航与仓库结构

| 文档 | 内容说明 |
| :--- | :--- |
| [版本更新日志 (CHANGELOG.md)](CHANGELOG.md) | `v2.0.0` 全新升级与历史版本（`v1.1.0` ~ `v2.0.0`）演进明细 |
| [Windows 桌面客户端指南](desktop/README.md) | Windows x64 全量一体安装包使用、托盘守护、源码打包与后端探测排障 |
| [生产环境部署与运维指南](docs/DEPLOYMENT.md) | Docker Compose 双容器、低配服务器离线导入、环境变量、加密备份、反向代理与排障 |
| [系统概要架构设计 (HLD)](docs/HLD.md) | 工程分层、零付费多源架构、BFF 与 DuckDB 并行读池、双环自进化、Fey Atelier 终端与安全基线 |
| [软件开发需求说明书 (SRS)](docs/SRS.md) | 全维度功能规格（FR-01 ~ FR-21）、数据模型、交易日生命周期调度与架构决策记录 |
| [第三方插件开发手册](plugins/README.md) | 六大插件扩展点契约、14 个内置官方插件清单、代码示例与热重载调试 |
| [Magpie LLM 网关插件](integrations/magpie-plugin-alphapulse/README.md) | 接入 Magpie 本地多模型池与热切换配置说明 |
| [前端离线回归测试说明](frontend/tests/README.md) | 基于 Playwright 离线校验生产构建产物的 12 项回归测试用法 |

<details>
<summary><strong>展开查看：项目仓库目录结构与技术栈</strong></summary>

```text
AlphaPulse/
├── backend/              # Python 3.12 · FastAPI · SQLAlchemy Async · DuckDB/Parquet · Polars · LiteLLM · APScheduler
├── frontend/             # React 19 · TypeScript · Vite 6 · Tailwind v4 · React Query 5 · Lightweight Charts · ECharts 5 · Zustand
├── desktop/              # Tauri 2.x (Rust) 原生桌面端与系统托盘（正式支持 Windows x64 全量一体包）
├── plugins/              # 六大热插拔插件目录与 14 个开箱官方插件
├── integrations/         # 外部生态集成（含 Magpie LLM 网关插件）
├── scripts/              # 本地一键开发与桌面端全量一体打包脚本
├── docs/                 # 需求说明书 (SRS)、架构设计 (HLD)、部署指南 (DEPLOYMENT) 与高清媒体资产
├── CHANGELOG.md          # 版本更新日志
├── docker-compose.yml    # 生产级双容器编排配置（非 root 自适应降权 + Nginx 动态 DNS / 流式 / WS 反代）
└── .env.example          # 环境变量配置模板
```

</details>

---

## 免责声明与开源协议

> [!WARNING]
> AlphaPulse 仅用于金融数据可视化、量化研究与个人交易复盘，**不提供任何形式的自动下单接口，亦不构成任何投资建议**。股市有风险，入市需谨慎。

本项目基于 [MIT License](LICENSE) 开源。
