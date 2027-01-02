<div align="center">

<img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="92" height="92" />

# AlphaPulse

**开源、本地优先（Local-First）、零付费数据源的 A 股全周期智能投研与复盘终端**

[![Release](https://img.shields.io/github/v/release/lee-lipeng/AlphaPulse?style=flat-square&color=6366f1&label=Release)](https://github.com/lee-lipeng/AlphaPulse/releases/latest)
[![CI Verify](https://img.shields.io/github/actions/workflow/status/lee-lipeng/AlphaPulse/verify.yml?branch=main&style=flat-square&label=CI)](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/verify.yml)
[![Desktop Acceptance](https://img.shields.io/github/actions/workflow/status/lee-lipeng/AlphaPulse/desktop-acceptance.yml?style=flat-square&label=Desktop%20Acceptance)](https://github.com/lee-lipeng/AlphaPulse/actions/workflows/desktop-acceptance.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-16a34a?style=flat-square)](LICENSE)
<br />
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square&logo=python&logoColor=white)](backend/pyproject.toml)
[![React 19](https://img.shields.io/badge/React-19-087ea4?style=flat-square&logo=react&logoColor=white)](frontend/package.json)
[![Tauri 2](https://img.shields.io/badge/Desktop-Windows%20x64-f59e0b?style=flat-square&logo=tauri&logoColor=white)](desktop/README.md)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-0db7ed?style=flat-square&logo=docker&logoColor=white)](docs/DEPLOYMENT.md)

[下载桌面端](https://github.com/lee-lipeng/AlphaPulse/releases/latest) · [功能预览](#功能预览) · [核心特性](#核心特性) · [十大工作台](#十大工作台) · [快速开始](#快速开始) · [AI 与 MCP](#ai-生态与扩展能力) · [系统架构](#系统架构) · [文档导航](#文档导航)

<br />

<img src="docs/assets/preview-showcase.gif" alt="AlphaPulse 终端功能动态演示" width="100%" />

</div>

---

AlphaPulse 面向个人交易者与量化投研爱好者，提供**行情看盘、盘中实战、短线情绪、个股分析、宽基 ETF 与期权、全球宏观、选股回测、复盘与 AI 研判**。桌面版默认将自选、交易计划、持仓和复盘记录保存在本机。Web 版保存在运行主服务的设备上。行情、模型和推送按配置访问相应服务。

---

## 功能预览

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview.png"><img src="docs/assets/preview-overview.png" alt="市场总览（深色主题）" width="100%" /></a><br />
      <strong>市场总览 · 暗夜画廊主题</strong><br />
      <sub>十大宽基矩阵、涨跌分布光谱、六层跨市场共振与自选持仓风控</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview-light.png"><img src="docs/assets/preview-overview-light.png" alt="市场总览（浅色主题）" width="100%" /></a><br />
      <strong>市场总览 · 晨曦瓷玉浅色主题</strong><br />
      <sub>内置 6 套深浅金融主题一键切换，兼顾日间与夜间看盘体验</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-technical.png"><img src="docs/assets/preview-technical.png" alt="个股深度分析" width="100%" /></a><br />
      <strong>个股深度分析</strong><br />
      <sub>多周期 K 线画线联动、CYQ 筹码分布峰与历史相似走势 Top 5 匹配</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-copilot.png"><img src="docs/assets/preview-copilot.png" alt="上下文感知 AI 副驾驶" width="100%" /></a><br />
      <strong>上下文感知 AI 副驾驶</strong><br />
      <sub>联动当前标的与页面状态，通过 Function Calling 实时调取本地数据</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-sentiment.png"><img src="docs/assets/preview-sentiment.png" alt="短线情绪与连板周期" width="100%" /></a><br />
      <strong>短线情绪与连板周期</strong><br />
      <sub>情绪温度计、严重异动监管红线、跨日四象限研判与近 6 日主线追踪</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-etf.png"><img src="docs/assets/preview-etf.png" alt="宽基 ETF 与国家队动向" width="100%" /></a><br />
      <strong>宽基 ETF 与国家队动向</strong><br />
      <sub>18 大宽基交易所真实份额矩阵、净申赎组合走势与大额出手时间轴</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-macro.png"><img src="docs/assets/preview-macro.png" alt="全球宏观五层终端" width="100%" /></a><br />
      <strong>全球宏观五层终端</strong><br />
      <sub>全球流动性、增长通胀象限、22 项跨市场定价锚与港 A 共振诊断</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-review.png"><img src="docs/assets/preview-review.png" alt="复盘与 AI 自进化中心" width="100%" /></a><br />
      <strong>复盘与 AI 自进化中心</strong><br />
      <sub>指数周期识别、进化时机门控、反滞后性检验与多策略健康度治理</sub>
    </td>
  </tr>
</table>

---

## 核心特性

- **本地优先与数据主权**：使用 `DuckDB + Parquet` 沉淀本地行情数据湖，`SQLite`（或可选 `PostgreSQL`）管理自选、持仓、复盘与作业队列；敏感凭据加密保存，个人业务数据支持带独立口令的 `.apbak` 加密导出与回滚恢复。
- **零付费多源行情路由**：直连沪深北交易所、巨潮目录、通达信 TCP、腾讯、新浪、东财、AkShare、BaoStock、同花顺扶摇（可选）及全球宏观官方源，内置熔断降级、交易日校验与多源口径核对。
- **高密度终端交互**：顶部悬浮导航岛直达十大工作台，支持 6 套深浅金融主题、`Ctrl+K` 搜股/直问 AI、`G` 键工作台直达、`]` 自选盯盘窄栏、标的右键菜单及盘口价位一键回填「以损定仓」。
- **严谨的选股回测与策略治理**：支持自然语言转透明 DSL、可视化条件编排、多因子打分与严格 T+1 组合回测（复权价生成信号，不复权行情模拟成交）；复盘中心提供 12 策略域盘中修正、影子验证与一键灰度回滚。
- **可审批的 AI 副驾驶与双向 MCP**：支持接入 DeepSeek、OpenAI、Claude、Gemini、智谱、通义、Ollama 及 [Magpie 本地网关](integrations/magpie-plugin-alphapulse/README.md)；AI 发起的业务变更均须先经页面差异预览与人工确认，并对外开放受控的只读 MCP 接口。
- **开箱即用桌面端与插件生态**：Windows x64 安装包内置独立 Python 3.12 运行时与 14 个官方插件（托盘常驻、支持应用内检查更新）；支持 6 类 Python 插件热重载及飞书、钉钉、企微、SMTP、Telegram、Discord、Bark 7 大推送渠道。

---

## 十大工作台

顶部导航栏按实际投研与交易动线聚合 10 个核心工作台，复合工作台支持 `Alt + 1~5` 快速切换子标签：

| 分组 | 工作台 | 路径 | 核心能力 | 快捷键 |
| :--- | :--- | :--- | :--- | :---: |
| 实时看盘 | **市场总览** | `/` | 大盘指数矩阵、涨跌分布光谱、六层跨市场共振、自选（列表/画廊视图）与模拟持仓风控 | `G` `O` |
| 实时看盘 | **盘中实战室** | `/battle` | 红绿灯总闸门与七大盘中策略、集合竞价与盘前作战图、多股分时盯盘墙 | `G` `B` |
| 实时看盘 | **短线情绪与联动** | `/short-term` | 涨跌停连板天梯与情绪周期、严重异动监管沙箱、板块分时联动、资金异动流 | `G` `S` |
| 深度投研 | **个股分析** | `/stock/:symbol` | 实时分时与盘口、多周期 K 线画线联动、CYQ 筹码分布、历史相似走势与盲测训练 | `G` `T` |
| 深度投研 | **趋势 · ETF · 期权** | `/markets` | 趋势宽度与行业 RRG 四象限、18 大宽基 ETF 份额与国家队穿透、期权与中金所期指 | `G` `M` |
| 深度投研 | **全球宏观与资讯** | `/macro` | 五层全球宏观框架（流动性 / 利率 / 四象限 / COT / 黑天鹅 / 宏观 AI 投委会）、多源快讯与巨潮公告 | `G` `W` |
| 深度投研 | **选股与回测** | `/screener` | 内置与插件策略、自然语言转 DSL、多因子打分、严格 T+1 组合回测与滚动验证 | `G` `F` |
| 复盘与 AI | **复盘与进化** | `/review` | 交易日复盘、作战计划与交割归因、12 策略域 AI 自进化中心与龙虎榜席位画像 | `G` `V` |
| 复盘与 AI | **AI 深度研报** | `/research-ai` | 多智能体多空对抗辩论、反思记忆注入、研报归档与复权真实收益回溯 | `G` `I` |
| 系统设置 | **系统与集成中心** | `/settings` | 主题外观、AI 模型网关、数据源同步与备份、7 渠道推送规则、运行时配置、插件与 MCP 调试台 | `G` `C` |

<details>
<summary><strong>常用全局快捷键一览</strong></summary>

| 快捷键 | 功能说明 |
| :--- | :--- |
| `Ctrl + K` | 打开全局命令与证券搜索（输入自然语言按 `Enter` 直问 AI） |
| `Ctrl + J` | 展开 / 收起右侧 AI 副驾驶抽屉 |
| `G` + 字母 | 唤起悬浮工作台导航 HUD 并直达对应工作台（如 `G` `O`、`G` `T`） |
| `Alt + 1~5` | 切换当前复合工作台的子标签页 |
| `]` / `[` | 切换右侧自选盯盘窄栏 / 底部行情脉冲带 |
| `R` | 强制刷新当前页面的实时行情与查询 |
| `Space` | 聚焦列表行或卡片时打开个股极速预览（`↑` / `↓` 切票） |
| `Alt + [` / `Alt + ]` | 在个股分析页快速切换上一只 / 下一只证券 |
| `右键标的` | 唤起全局快捷菜单（速览 / K 线 / AI 诊股 / 自选 / 辩论等） |
| `?` | 查看全部终端键盘快捷键帮助 |

</details>

---

## 快速开始

### 方式一：Windows 原生桌面端（推荐 · 免配环境）

前往 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases/latest) 下载 `*_x64-setup.exe`（推荐，安装到当前用户目录）或 `*_x64_zh-CN.msi`。安装包已内置 Python 3.12 后端与 14 个官方插件，安装后即可启动。

升级时请在托盘中彻底退出旧版，使用同一种安装器覆盖安装。校验、备份、模型配置和分时图说明见 [Windows 桌面端指南](desktop/README.md)。

### 方式二：Docker Compose（Linux / NAS / 浏览器访问）

```bash
git clone https://github.com/lee-lipeng/AlphaPulse.git && cd AlphaPulse
cp -n .env.example .env.v1
```

在 `.env.v1` 中设置独立的 `ALPHAPULSE_UI_KEY`（用于保护交互会话），随后构建并启动容器：

```bash
docker compose --env-file .env.v1 up -d --build
curl -fsS http://127.0.0.1:15173/api/v1/system/health
```

在浏览器访问 `http://127.0.0.1:15173`。数据目录映射、单进程托管、离线镜像导出、PostgreSQL 及反向代理配置见 [Web 部署与数据管理](docs/DEPLOYMENT.md)。

### 方式三：本地源码运行（二次开发）

准备 **Python 3.12**、[uv](https://docs.astral.sh/uv/) 和 **[Node.js 24](.node-version)**，在仓库根目录一键启动前后端：

```powershell
# Windows (PowerShell)
.\scripts\dev.ps1
```

```bash
# macOS / Linux
bash scripts/dev.sh
```

默认前端地址为 `http://127.0.0.1:15173`，后端 API 地址为 `http://127.0.0.1:18000`。

> [!TIP]
> **首次使用建议**：进入 **「系统与集成中心」** 检查数据源在线状态与自动同步任务；按 `Ctrl + K` 检索证券或按 `G` 快速切换工作台；按需在模型设置中填入大模型密钥。组合回测如需补齐历史不复权成交价，参见 [历史成交价补数](docs/DEPLOYMENT.md#历史成交价补数)。

---

## AI 生态与扩展能力

- **模型设置**　在「系统与集成中心 → 终端外观、AI 与数据湖 → AI 模型设置」选择主力模型和可选的快速模型。快速模型留空时沿用主力模型。支持直连供应商、Ollama 和 [Magpie 本地网关](integrations/magpie-plugin-alphapulse/README.md)。
- **开放 API 与双向 MCP**　在系统与集成中心查看统一数据工具目录，按 REST 或 MCP 筛选并试调。可查询证券目录、行情与历史分时、龙虎榜、资金流向、公告、宏观和衍生品数据。自选、持仓、个人记录、审批和系统操作仅限终端使用。可用工具随插件启停和授权变化，见[外部行情查询与批量示例](docs/AI_OPERATIONS.md#外部行情查询)。
- **Python 插件与推送渠道**：支持 `providers`、`indicators`、`strategies`、`notifiers`、`agents`、`tools` 六类扩展及 SHA-256 信任清单热重载，内置 14 个官方插件与 7 大风控告警推送渠道，开发说明见 [Python 插件指南](plugins/README.md)。

<details>
<summary><strong>Claude Desktop / Cursor 接入 MCP</strong></summary>

先启动 AlphaPulse。安装版在「开放 API 与双向 MCP」右侧选择 `MCP HTTP` 或 `Stdio`，将生成的配置复制到客户端。Stdio 使用安装包内置的 Python，移动安装目录后请重新复制。外部客户端只需对外访问密钥，切勿提供工作台交互密钥。

从源码运行且已安装 uv 时，可使用下方示例。请将 `/path/to/AlphaPulse/backend` 替换为实际绝对路径。

```json
{
  "mcpServers": {
    "alphapulse": {
      "command": "uv",
      "args": ["--directory", "/path/to/AlphaPulse/backend", "run", "--locked", "alphapulse", "mcp-stdio"]
    }
  }
}
```

> 使用前请先启动同版本的 AlphaPulse 主服务。`mcp-stdio` 仅向主服务转发只读请求，不会另起数据库或调度器。

</details>

---

## 系统架构

AlphaPulse 采用**单机本地主服务 + 分层解耦引擎 + 本地数据底座**的整体设计，桌面端与浏览器共用同一套界面与业务能力：

```mermaid
flowchart TB
    subgraph Entry["访问与交互层"]
        Desktop["Windows 桌面端"] --> UI["十大工作台与 AI 副驾驶"]
        Browser["Web 浏览器"] --> UI
        MCP["外部 REST / MCP 客户端"]
    end

    subgraph Control["本地主服务 · 权限与任务治理"]
        Gateway["接口与权限网关"]
        Approval["变更审批与持久作业队列"]
        Ops["统一领域操作路由"]
        Gateway -->|"直接查询与计算"| Ops
        Gateway -->|"AI 写入草案 / 耗时任务"| Approval
        Approval -->|"确认后执行"| Ops
    end

    subgraph Engines["核心业务引擎层"]
        Market["行情与盘中分析"]
        Backtest["选股与组合回测"]
        Plugin["插件与告警推送"]
        Evolution["AI 研判与复盘进化"]
    end

    subgraph Storage["本地数据底座与外部接入"]
        Sources["多源行情与宏观源"]
        Lake["本地行情数据湖"]
        DB["本地业务库"]
        LLM["云端 / 本地大模型"]
    end

    UI -->|"HTTP / SSE / WebSocket"| Gateway
    MCP -->|"受控只读查询"| Gateway
    Ops --> Market
    Ops --> Backtest
    Ops --> Plugin
    Ops --> Evolution

    Market --> Sources
    Market --> Lake
    Backtest --> Lake
    Backtest --> DB
    Plugin --> DB
    Evolution --> DB
    Evolution --> LLM
```

### 架构设计要点

- **多端同源，单实例治理**：Windows 桌面端内置本地主服务并驻留系统托盘，Web 版支持容器或单进程托管；无论哪种方式都共享同一套工作台与业务接口，且同一数据目录仅运行一个主服务实例，避免并发写冲突。
- **统一数据工具目录**　REST、MCP 和终端试调共用数据工具注册表。外部客户端只能执行已发布的只读查询。助手提出业务修改后，用户可以核对差异、修改草案并在页面确认执行。
- **持久作业队列与断点可追溯**：全市场扫描、组合回测和批量数据同步等耗时任务统一进入本地持久作业队列，支持进度查询、取消和重启后继续处理；异常中断的任务会保留明确状态，避免重复提交。
- **多源容灾与本地冷热分层**：外部行情与宏观数据经多源路由自动降级与口径校验后沉淀至本地行情数据湖，与自选、持仓、复盘、策略版本等个人业务库分离存储；策略信号与模拟成交独立维护，兼顾本地查询效率与复盘可追溯性。

> 更多模块职责、数据边界与二次开发入口，详见 [系统架构设计 (HLD)](docs/HLD.md)。

---

## 文档导航

| 文档 | 内容说明 |
| :--- | :--- |
| [Windows 桌面端指南](desktop/README.md) | 安装包下载与校验、升级备份、分时图、启动排障、[统一版本配置与打包](desktop/README.md#版本迭代与打包) |
| [Web 部署与数据管理](docs/DEPLOYMENT.md) | Docker Compose、单进程托管、数据目录、加密备份、历史补数与反向代理 |
| [系统架构设计 (HLD)](docs/HLD.md) | 架构分层、请求执行链路、数据与运行边界、二次开发入口 |
| [业务操作与 AI 接入](docs/AI_OPERATIONS.md) | API / WebSocket / MCP 权限模型、新增领域操作、审批与作业队列 |
| [Python 插件开发指南](plugins/README.md) | 六大插件扩展点、信任清单校验与热重载机制 |
| [Magpie 网关集成](integrations/magpie-plugin-alphapulse/README.md) | 连接 Magpie 本地多模型网关与配置共享 |
| [测试与验收指南](frontend/tests/README.md) | 离线 UI 回归、前后端联测与 Windows 安装包自动化验收 |

---

## 数据隐私、免责声明与协议

**本地数据与隐私**：个人配置和本地数据的保存位置随运行方式而异，详见 [数据目录与备份](docs/DEPLOYMENT.md#数据目录)。默认 SQLite 与 DuckDB 文件未做整库加密，请妥善保护本机数据目录；应用管理的敏感凭据使用本地主密钥加密保存。启用行情、模型或推送功能时会按需访问对应的外部服务。

> [!WARNING]
> **免责声明**：AlphaPulse 仅用于金融数据可视化、量化策略研究与个人交易复盘，**不提供自动下单功能，任何输出均不构成投资建议**。市场有风险，投资需谨慎。

本项目基于 [MIT License](LICENSE) 开源。
