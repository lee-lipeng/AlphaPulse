<p align="center">
  <img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="104" height="104" />
</p>

<h1 align="center">AlphaPulse</h1>

<p align="center">
  <img src="https://img.shields.io/badge/version-v1.1.0-2563eb?style=flat-square" alt="Version v1.1.0" />
  <img src="https://img.shields.io/badge/license-MIT-16a34a?style=flat-square" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/React-19-087ea4?style=flat-square" alt="React 19" />
  <img src="https://img.shields.io/badge/Tauri-2.x-f59e0b?style=flat-square" alt="Tauri 2.x" />
</p>

<p align="center">
  开源、本地优先（Local-First）、零付费数据源的 <strong>A 股全周期智能投研与交易决策工作台</strong><br />
  支持 Web 端与 Windows / macOS / Linux 原生桌面客户端
</p>

AlphaPulse 面向进阶个人交易者与本地投研爱好者，将 **盘前计划 → 集合竞价 → 盘中策略与风控 → 期权与机构多空 → 资金情绪与周期共振 → 趋势轮动与个股体检 → 策略回测与 MAE/MFE 复盘 → 全工具感知 AI 副驾驶 → 社交软件推送** 整合在一个纯本地运行的专业终端中。所有行情与交易所公开数据均来自免费渠道，所有 API Key 与推送密钥均经本地加密保存，不依赖任何付费行情接口或云端账号。

---

## v1.1.0 核心升级亮点

- **期权与机构多空工作台 (`/options`) & 个股衍生品融合**：直连上交所/深交所全部 9 大场内 ETF 股票期权（PCR / Max Pain / Call 阻力墙 / Put 支撑墙 / IV Skew / Net GEX / QVIX 恐慌指数分位）与中金所 7 大股指期货/期权（IF/IH/IC/IM/IO/MO/HO）前 20 机构每日多空增减；个股分析同步融合每日融资融券多空明细、近 60 日龙虎榜机构买卖与锚定期权共振评分。
- **五维市场周期顶底共振灯 & 买前 6 项反冲动风控体检**：聚合市场宽度、ETF 期权 PCR/QVIX、中金所机构净多空、国家队宽基资金与宏观 ERP/基差输出 0–100 周期温度与顶底预警；开仓前自动执行大盘闸门、公告排雷、盈亏比与上方套牢盘/SuperTrend、同赛道隐性集中度、两融/机构画像与连亏 Tilt 熔断 6 项反冲动检查。
- **组合级事件驱动策略回测实验室**：基于本地 DuckDB 数据湖逐日模拟真实 A 股 T+1 交易（一字涨跌停过滤、双边佣金/印花税/滑点、硬止损、移动追踪止盈、最长持有期与沪深 300 MA20 大盘闸门），输出净值曲线 vs 沪深 300、年化收益、最大回撤、夏普/卡玛比率与逐笔成交明细。
- **模拟买卖流水、账户净值与 MAE/MFE 行为诊断**：支持分批买卖/加减仓/做 T 流水记账并自动同步持仓与 A 股税费，重演账户净值曲线对比沪深 300，并对已完结交易计算持有期 MAE（最大浮亏）/ MFE（最大浮盈），自动识别止损过紧被洗盘、盈利坐过山车等高频短板。
- **全数据工具感知 AI Copilot + 开放工具网关 + 标准 MCP Stdio**：统一注册 36 项真实投研数据工具，支持大模型多轮并行 Function Calling、流式透明展示工具调用与双层韧性降级；对外同时暴露 Open REST Tool Gateway (`/api/v1/tools/*`)、HTTP MCP (`/api/v1/mcp/rpc`) 与 `alphapulse mcp-stdio` 桥接器（支持 `--standalone` 与可选密钥鉴权），并新增第六大插件扩展点 `plugins/tools/`。
- **专业技术指标与自动化推送增强**：K 线引擎新增 SuperTrend、MFI、CMF、TTM Squeeze 挤压、VCP 波动收缩形态、威科夫量价标签与 RS 相对强弱；推送中心新增自定义多因子告警规则与个人自选/持仓专属简报推送。

---

## 核心功能全景

| 动线分组 | 工作台 | 核心能力 |
| :--- | :--- | :--- |
| **盘中盯盘** | 盘中实战策略 (`/intraday`) | **大盘红绿灯总闸门**（进攻 / 结构分歧 / 退潮防守，动态给出仓位上限并锁定高风险策略）+ **七大 A 股 T+1 实战策略**（主线一字联动、早盘真·弱转强、VWAP 首踩低吸、人气股首阴反包、14:30 尾盘先手、封单防炸雷达、持仓正/倒 T 降本）+ 历史 T+1 胜率验证 |
| **盘中盯盘** | 市场全景 (`/`) | 核心指数实时跳价、全市场 5,300+ 涨跌分布与中位数、**五维市场周期顶底共振灯**、隔夜外盘映射、自选分组管理与本地模拟持仓风控账本 |
| **盘中盯盘** | 集合竞价 (`/auction`) | `08:30–09:30` 自动展开盘前作战图四宫格（隔夜全球映射、持仓/自选巨潮公告红黄灯扫描、昨日观察池实时竞价核验、今日开盘定调）；支持 `09:19:50` / `09:20:08` / `09:25:05` 真实切片对比 |
| **盘中盯盘** | 异动与资金 (`/anomaly`) | 盘中异动脉冲流、细分主线五维共振作战矩阵、题材生命周期五阶段时钟（启动/发酵/高潮/分歧/退潮）、真实板块/个股主力资金流与量价背离 |
| **盘中盯盘** | 连板与情绪 (`/sentiment`) | 涨跌停四池、连板天梯、剔除 ST 真实分层晋级率、0–100 情绪周期状态机、严重异常波动（10日+100% / 30日+200%）监管红线测算与龙虎榜 |
| **深度投研** | 趋势与左右侧 (`/trend`) | 市场宽度演进、风格轮动矩阵、**行业 RRG 相对轮动四象限图**与拥挤度警示；个股左侧安全边际（防接飞刀熔断）与右侧趋势动量（ATR 止损与盈亏比）同屏对比 |
| **深度投研** | 国家队与宽基 (`/national-etf`) | 18 大宽基 ETF 交易所真实份额长周期回溯、实时 IOPV 折溢价、三因子疑似护盘监测与多季度国家队前十大持有人穿透 |
| **深度投研** | 期权与机构多空 (`/options`) | 上交所/深交所 9 大 ETF 股票期权日度统计与 T 型报价 Greeks/IV、Max Pain / Call-Put 墙 / Net GEX / QVIX 波动率分位、中金所 7 大股指衍生品机构多空排名与 ETF 期权经营机构龙虎榜 |
| **深度投研** | 消息与公告 (`/news`) | 财联社 / 金十 / 扶摇三源实时快讯、巨潮公告与研报催化剂追踪、盘前盘中异动关联解析 |
| **深度投研** | 个股分析 (`/technical`) | 多周期专业 K 线（SuperTrend / MFI / CMF / TTM Squeeze / VCP / 威科夫 / 筹码分布 / 支撑阻力）、5 周期共振、五档盘口、巨潮排雷、**个股两融/机构/期权联合分析**、结构化交易作战卡、**买前 6 项反冲动风控体检**与以损定仓测算 |
| **策略与复盘** | 策略选股工厂 (`/screener`) | 内置经典策略库 + **AI 自然语言转透明 DSL 条件编排** + **组合级事件驱动历史回测实验室**（严格 A 股 T+1、税费滑点与沪深 300 基准对比） |
| **策略与复盘** | 多角色投研 (`/agents`) | 7 节点多空对抗深度辩论、研报归档与胜率追踪、双向 MCP 生态与开放工具注册表管理 |
| **策略与复盘** | 每日复盘 (`/review`) | 每日复盘快照归档与任意交易日时空回放、昨日观察池兑现追踪、**模拟买卖流水账本 / 净值曲线 vs 沪深 300 / MAE-MFE 行为诊断**、交易错题本与流式 AI 复盘 |
| **终端运维** | 推送通道 (`/notifications`) · 系统配置 (`/settings`) | 飞书/钉钉/企微/微信/SMTP 通道管理、自定义多因子告警规则、个人专属简报与定时调度；AI 模型网关、数据源路由、插件中心、多主题与终端密度配置 |

---

## 技术栈与架构概览

| 层级 | 目录 | 核心技术 |
| :--- | :--- | :--- |
| **本地后端引擎** | `backend/` | Python 3.12 · FastAPI · SQLAlchemy Async (SQLite WAL) · DuckDB + Parquet 数据湖 · Polars / NumPy · LiteLLM · APScheduler |
| **Web 终端界面** | `frontend/` | React 19 · TypeScript · Vite 6 · Tailwind CSS v4 · TradingView Lightweight Charts · ECharts 5 · TanStack Query · Zustand |
| **原生桌面客户端** | `desktop/` | Tauri 2.x (Rust) · 系统托盘常驻 · 本地后端进程自动拉起与退出回收 |
| **扩展与集成生态** | `plugins/` · `integrations/` | 六大热插拔 Python 插件扩展点 · Magpie LLM 网关插件 · MCP (HTTP & Stdio) · Open Tool Gateway |

---

## 快速上手

### 环境要求

- **后端**：Python `3.12` + [`uv`](https://docs.astral.sh/uv/)（推荐）
- **前端**：Node.js `24 LTS`（根目录 `.node-version` 支持 `fnm use` 自动切换）
- **桌面端打包（可选）**：Rust 稳定版工具链（参考 [desktop/README.md](desktop/README.md)）

### 方式一：原生桌面客户端（推荐日常盯盘使用）

桌面客户端内置 **系统托盘常驻** 与 **本地服务自动拉起/回收**。点击窗口关闭按钮会默认最小化到托盘，继续执行盘中定时预警与社交软件推送，双击托盘图标随时唤起。

```bash
# 1. 初始化本地后端依赖（首次运行执行一次）
cd backend && uv sync

# 2. 启动桌面端调试
cd ../desktop && npm install && npm run dev
```

打包独立安装包（Windows `.msi`/`.exe`、macOS `.dmg`/`.app`、Linux `.AppImage`/`.deb`）：

- **Windows**：`.\scripts\build-desktop.ps1`
- **macOS / Linux**：`bash ./scripts/build-desktop.sh`

详细桌面端说明与自定义后端路径配置请参见 [desktop/README.md](desktop/README.md)。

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

启动后访问 `http://127.0.0.1:15173`。生产运维、反向代理、HTTPS 与备份方案请参见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

---

## 功能使用与配置指南

### 1. 配置 AI 助手与全工具感知副驾驶

AlphaPulse 的 AI 能力（右侧 `Ctrl+J` 全局副驾驶、个股流式诊股、每日 AI 复盘、自然语言选股、7 节点多空对抗辩论）完全由你自行选择模型。副驾驶内置 **36 项真实数据工具**，支持多轮并行 Function Calling 与双层韧性降级（模型不支持 `tools` 时自动降级为意图与页面预取注入；离线或未配置 Key 时依然拉取本地真实数据生成结构化摘要）。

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

AlphaPulse 统一将 36+ 项内置与插件数据工具通过三种标准接口对外开放（支持在 `.env` 中设置 `ALPHAPULSE_EXTERNAL_API_KEY` 开启 Bearer / `X-API-Key` 鉴权）：

- **HTTP MCP 端点**：`http://127.0.0.1:18000/api/v1/mcp/rpc`（兼容 MCP `2024-11-05` / `2025-03-26`，完整实现 Tools / Resources / Prompts 三大原语，可在 **「系统配置 → 双向 MCP」** 一键复制配置）。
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

| 渠道 | 必填配置项 | 推荐获取方式 |
| :--- | :--- | :--- |
| **飞书机器人（推荐·交互卡片 2.0）** | `Webhook URL`、可选 `签名密钥 Secret` | 飞书群 → 设置 → 群机器人 → 添加自定义机器人；建议开启「签名校验」 |
| **钉钉机器人** | `Webhook URL`、`加签密钥 Secret` | 钉钉群 → 群设置 → 智能群助手 → 自定义机器人 → 安全设置勾选「加签」 |
| **企业微信 / 微信推送** | 企微群 `Webhook URL`，或 PushPlus / Server酱 `Token` | 企业微信群机器人，或绑定微信的 PushPlus / Server酱推送令牌 |
| **电子邮箱（SMTP）** | SMTP 主机、端口、发件邮箱、授权码、收件邮箱 | QQ 邮箱 / 163 邮箱 / Gmail 开启 SMTP 后生成的应用授权码 |

点击 **「发送测试卡片」** 验证连通性后，可在同页启停自动化任务与规则：

- **09:26 早盘竞价简报**：自动推送竞价定调、爆量先锋与弱转强名单；
- **盘中 60 秒动态结构预警**（同事件冷却去重）：
  1. 自选股上下界价格触达预警；
  2. 本地模拟持仓股连续 ≥10 分钟跌破分时 `VWAP` 超 `-1.5%`；
  3. 持仓股跌破预设硬止损价或 `2 × ATR14` 追踪止损位；
  4. 持仓/自选涨停股买一封单 1 分钟内骤降 `≥ 50%` 防炸提醒；
  5. 全市场炸板率 `≥ 40%` 或 `IM` 期指贴水急扩系统性风险预警，以及国家队三因子疑似护盘触发；
  6. **自定义多因子条件告警规则**与**个人自选/持仓专属简报**一键生成或定时推送；
- **15:35 每日复盘简报**：收盘后自动推送当日情绪周期、连板高度、主力方向与次日锚定观察池。

---

### 4. 数据源与本地数据湖说明

- 系统默认内置多路免费公开行情与交易所数据源（东方财富、新浪、腾讯、上交所/深交所/中金所公开接口、AkShare、BaoStock 等），自动健康打分与故障降级，**开箱即用，无需购买任何商业行情权限**。
- 可选增强：进入 **「系统配置 → 数据源管理」** 填入免费的同花顺「扶摇」API Key（`fuyao.aicubes.cn`），即可额外解锁扶摇竞价/龙虎榜/飙升异动与远端 MCP 能力；未填写时系统无缝走免密公共通道。
- 收盘后可在 **「市场全景」** 点击 **「全市场落湖」**（或等待每日 `15:12` 自动同步），将全市场 5,300+ 标的日线与估值写入本地 DuckDB/Parquet 数据湖，支撑组合级策略回测、行业 RRG 与宽基/期权历史分析。

---

### 5. 常用全局键盘快捷键

- `Ctrl + K`：全局命令面板（搜证券代码/名称/拼音首字母、快速跳转页面、一键诊股/辩论）
- `Ctrl + J`：展开 / 收起右侧全工具感知 AI 副驾驶
- `Ctrl + S`：保存当前复盘手记或配置表单
- `[`：折叠 / 展开左侧导航栏
- `R`：刷新当前工作台数据
- `G` 后紧跟单键快速直达各工作台：
  - 盘中盯盘：`G X` 盘中实战策略 · `G O` 市场全景 · `G A` 集合竞价 · `G M` 异动与资金 · `G S` 连板与情绪
  - 深度投研：`G D` 趋势与左右侧 · `G E` 国家队与宽基 · `G Q` 期权与机构多空 · `G N` 消息与公告 · `G T` 个股分析
  - 策略与运维：`G F` 策略选股工厂 · `G I` 多角色投研 · `G V` 每日复盘 · `G P` 推送通道 · `G C` 系统配置
- `?`：查看完整键盘快捷键一览

---

## 如何实现第三方插件

AlphaPulse 采用热插拔插件机制。**无需修改核心源码**，只需在 `plugins/` 对应子目录下新建 `.py` 文件并导出 `register(manager)` 函数，重启后即自动发现加载，且可在 **「系统配置 → 插件中心」** 动态启停。

支持**六大插件扩展点**：

- `plugins/providers/`：自定义行情或公告数据源（继承 `BaseDataProvider`）
- `plugins/indicators/`：自定义技术指标（继承 `BaseIndicator`）
- `plugins/strategies/`：自定义量化选股策略（继承 `BaseStrategy`）
- `plugins/notifiers/`：自定义推送渠道（继承 `BaseNotifier`）
- `plugins/agents/`：自定义 AI 投研分析师角色
- `plugins/tools/`：自定义统一数据工具（继承 `BaseDataTool`，注册后自动同步暴露至 AI 副驾驶、MCP Server 与 Open Tool Gateway）

**最小自定义选股策略示例**（保存为 `plugins/strategies/my_strategy.py`）：

```python
from typing import Any
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.strategies.base import BaseStrategy


class MyTrendStrategy(BaseStrategy):
    strategy_id = "ext_my_trend"
    name = "自定义多头放量策略"
    category = "插件扩展"
    description = "站上 20/60 日均线且量比 >= 1.2"

    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        ok = (
            snapshot.get("above_ma20") == 1.0
            and snapshot.get("above_ma60") == 1.0
            and float(snapshot.get("volume_ratio", 0.0)) >= 1.2
        )
        return (True, 85.0, ["站上MA20/MA60", "量比>=1.2"]) if ok else (False, 0.0, [])


def register(manager: PluginManager) -> None:
    strat = MyTrendStrategy()
    manager.register(
        PluginDescriptor(
            plugin_id=strat.strategy_id,
            name=strat.name,
            category=PluginCategory.STRATEGY,
            version="1.0.0",
            builtin=False,
            description=strat.description,
            instance=strat,
        )
    )
```

> 完整六类插件基类签名、字段清单与开箱模板请参见 [plugins/README.md](plugins/README.md)。

---

## 项目目录结构

```text
AlphaPulse/
├── backend/              # FastAPI 本地投研引擎、量化计算、DuckDB 数据湖、AI 副驾驶与 MCP Server
├── frontend/             # React 19 + TypeScript + ECharts / Lightweight Charts 专业交易终端
├── desktop/              # Tauri 2 原生跨平台桌面端外壳与系统托盘集成
├── plugins/              # 六大热插拔第三方扩展目录（providers/indicators/strategies/notifiers/agents/tools）
├── integrations/         # 外部生态集成（含 Magpie LLM 网关插件）
├── scripts/              # Windows / macOS / Linux 本地开发与桌面端打包脚本
├── docs/                 # 架构设计、部署运维与各阶段演进规范文档
├── docker-compose.yml    # 生产级双容器编排配置
└── .env.example          # 环境变量配置模板
```

---

## 相关文档

- 桌面客户端使用与打包指南：[desktop/README.md](desktop/README.md)
- 生产环境部署与运维指南：[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- 第三方插件开发手册（六大扩展点）：[plugins/README.md](plugins/README.md)
- Magpie LLM 网关插件说明：[integrations/magpie-plugin-alphapulse/README.md](integrations/magpie-plugin-alphapulse/README.md)
- 多主题 UI、交互与交易决策升级规范：[docs/ROADMAP_V3_UI_AND_TRADING_SPEC.md](docs/ROADMAP_V3_UI_AND_TRADING_SPEC.md)
- 盘中实战策略工程规范：[docs/ROADMAP_V2_2_INTRADAY.md](docs/ROADMAP_V2_2_INTRADAY.md)
- 参与开源贡献：[CONTRIBUTING.md](CONTRIBUTING.md)

---

## 开源协议与免责声明

- 本项目基于 [MIT License](LICENSE) 开源。
- **合规免责声明**：本系统所有行情数据、期权/期指统计、指标计算、策略回测、盘中信号、封单预警与 AI 研报均基于公开免费渠道自动生成，**仅供本地学习研究与风控辅助参考，不构成任何投资建议**。本系统**不包含也不支持任何实盘自动下单或券商委托交易接口**；股市有风险，决策请独立审慎判断。
