<div align="center">

<img src="docs/assets/logo.png" alt="AlphaPulse Logo" width="88" height="88" />

# AlphaPulse

> 当前源码使用 V1 数据空间和 API。首次启动、权限、接入示例及验证命令见 [业务操作与 AI 接入](docs/AI_OPERATIONS_V1.md)。旧安装包使用的接口与数据库不能混用。

**开源、本地优先（Local-First）、零付费数据源的 A 股全周期智能投研与交易决策终端**

[![License: MIT](https://img.shields.io/badge/License-MIT-16a34a?style=flat-square)](LICENSE)
[![Release](https://img.shields.io/badge/Release-v1.0.0-6366f1?style=flat-square)](https://github.com/lee-lipeng/AlphaPulse/releases)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square)](backend/pyproject.toml)
[![React 19](https://img.shields.io/badge/React-19-087ea4?style=flat-square)](frontend/package.json)
[![Windows Desktop](https://img.shields.io/badge/Desktop-Windows%20x64-f59e0b?style=flat-square)](desktop/README.md)
[![Docker Ready](https://img.shields.io/badge/Docker-Compose-0db7ed?style=flat-square)](docs/DEPLOYMENT.md)

[界面预览](#界面预览) · [快速开始](#快速开始) · [核心能力](#核心能力) · [十大工作台](#十大工作台) · [AI 与 MCP](#ai-网关与-mcp-生态) · [文档导航](#文档导航) · [Releases](https://github.com/lee-lipeng/AlphaPulse/releases)

<br />

<img src="docs/assets/preview-showcase.gif" alt="AlphaPulse 早期界面演示" width="100%" />

</div>

---

AlphaPulse 面向个人进阶交易者与量化投研爱好者，将 **行情看盘、盘中实战、短线情绪、个股技术筹码、宽基 ETF / 期权、全球宏观、选股回测、每日复盘自进化与 AI 多智能体研判** 整合于一套纯本地运行的专业终端中。

> [!NOTE]
> AlphaPulse 默认在本地存储个人账本与行情。SQLite 和 DuckDB 数据文件未做整库加密，请保护数据目录。应用管理的敏感凭据使用加密存储，个人业务数据可用独立口令导出为 `.apbak` 加密备份。外部模型、网关及行情源按所选服务单独配置。

---

## 核心能力

- **零付费多源直连与本地数据湖**：聚合沪深北交易所、巨潮目录、通达信 TCP、腾讯、新浪、东财、AkShare、BaoStock、同花顺扶摇（可选）与全球宏观官方源，内置熔断容灾与 `DuckDB + SQLite` 本地分层沉淀。
- **Fey Atelier 暗夜画廊终端与高频交互**：10 大高内聚工作台、悬浮磨砂导航岛、6 套深浅金融主题（默认暗夜画廊 + 晨曦暖瓷），配备全局标的右键菜单、`G` 键悬浮导航 HUD、`Ctrl+K` 搜股/直问 AI、自选列表/画廊双视图及盘口价位一键回填「以损定仓」。
- **助手与业务操作**共享领域契约。助手按用途和公开字段搜索业务查询，写入需经页面核对差异、确认提交。扫描、采集和回测进入持久队列，可在顶栏任务与审批中心追踪。MCP 只发布获准对外使用的查询。
- **[双环自进化与大盘修正](docs/EVOLUTION_ADAPTATION.md)** 统一管理 12 个策略域。盘中按有效宽基报价限幅修正，收盘后结合策略信号、研报反馈与龙虎榜席位轨迹复盘，支持影子验证及灰度回滚。
- **开箱即用桌面端、插件扩展与多渠道推送**：提供免 Python 环境的 Windows x64 一体安装包（托盘常驻守护）、6 类 Python 插件热重载（内置 14 个官方插件），以及飞书 / 钉钉 / 企微 / SMTP / Telegram / Discord / Bark 7 大风控推送渠道。

---

## 界面预览

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview.png"><img src="docs/assets/preview-overview.png" alt="市场总览" width="100%" /></a><br />
      <strong>市场总览</strong> · <sub>宽基矩阵 / 涨跌光谱 / 自选与风控</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-copilot.png"><img src="docs/assets/preview-copilot.png" alt="个股分析与 AI 副驾驶" width="100%" /></a><br />
      <strong>个股分析与 AI 副驾驶</strong> · <sub>多周期 K 线 / 筹码火焰 / 工具调用</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-sentiment.png"><img src="docs/assets/preview-sentiment.png" alt="短线情绪与连板天梯" width="100%" /></a><br />
      <strong>短线情绪</strong> · <sub>连板天梯 / 情绪周期 / 涨跌停四池</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-macro.png"><img src="docs/assets/preview-macro.png" alt="全球宏观五层终端" width="100%" /></a><br />
      <strong>全球宏观</strong> · <sub>流动性管道 / 利率路径 / 黑天鹅雷达</sub>
    </td>
  </tr>
</table>

<details>
<summary><strong>查看更多截图：宽基 ETF 与国家队 · AI 自进化中心 · 全宽 K 线 · 晨曦暖瓷浅色主题</strong></summary>

<table>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-etf.png"><img src="docs/assets/preview-etf.png" alt="宽基 ETF 与国家队" width="100%" /></a><br />
      <strong>宽基 ETF 与国家队监测</strong>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-review.png"><img src="docs/assets/preview-review.png" alt="AI 自进化中心" width="100%" /></a><br />
      <strong>复盘与 AI 自进化中心</strong>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/assets/preview-technical.png"><img src="docs/assets/preview-technical.png" alt="全宽个股专业 K 线" width="100%" /></a><br />
      <strong>全宽 K 线与 CYQ 筹码分布</strong>
    </td>
    <td align="center" width="50%">
      <a href="docs/assets/preview-overview-light.png"><img src="docs/assets/preview-overview-light.png" alt="晨曦暖瓷浅色主题" width="100%" /></a><br />
      <strong>晨曦暖瓷（Daylight Ivory）浅色主题</strong>
    </td>
  </tr>
</table>

</details>

---

## 快速开始

### 1. Windows 原生桌面端（最简单 · 免环境）
前往 [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases/latest) 下载 `AlphaPulse_1.0.0_x64-setup.exe`（推荐）或 `.msi` 安装包。安装包已内置独立 Python 3.12 后端与 14 个官方插件，安装即直启。详情见 [desktop/README.md](desktop/README.md)。

正式版从 V1.0.0 起使用独立的 `~/.alphapulse-v1/` 用户目录。安装包不读取旧版数据库、插件目录或备份。业务接口、行情推送和数据目录约定见 [V1 接入说明](docs/AI_OPERATIONS_V1.md)。

### 2. Docker Compose（Linux / NAS / 跨平台推荐）
```bash
git clone https://github.com/lee-lipeng/AlphaPulse.git && cd AlphaPulse
cp .env.example .env.v1
docker compose --env-file .env.v1 up -d --build
```
启动后访问 `http://127.0.0.1:15173`（更多运维与离线导入方案见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)）。

### 3. 本地源码一键启动（Python 3.12 + `uv` + Node.js 24）
```powershell
.\scripts\dev.ps1   # Windows
```
```bash
bash ./scripts/dev.sh   # macOS / Linux
```

<details>
<summary><strong>AI Agent 一键自动安装提示词（复制给 Claude Code / Codex / Cursor / Antigravity）</strong></summary>

```text
请帮我完成 AlphaPulse（https://github.com/lee-lipeng/AlphaPulse.git）的本地部署与启动验收：
1. 若不在项目目录内先 git clone 并进入根目录；阅读 README.md 与 docs/DEPLOYMENT.md，遵循单进程约束（workers=1）。
2. 检测本机工具链（Docker Compose / uv + Python 3.12 / Node.js 24），优先推荐并执行最匹配的启动方式（Docker Compose、scripts/dev.ps1|sh 或 Windows 桌面端）。
3. 保护已有 .env.v1、./data-v1 与 ~/.alphapulse-v1 不被覆盖，默认仅绑定本机环回。
4. 确认 http://127.0.0.1:15173/api/v1/system/health 返回正常后，输出访问地址、AI/推送初始化入口及带真实绝对路径的本地 MCP Stdio 配置。
```

</details>

---

## 十大工作台

顶部悬浮导航岛一行直达 9 大投研工作台 + 右侧齿轮进入系统中心，复合工作台支持 `Alt+1~5` 快切与会话记忆，兼容旧路由书签自动跳转：

| 工作台 | 路由 | 核心能力 | 快捷键 |
| :--- | :--- | :--- | :---: |
| **市场总览** | `/` | 大盘建议仓位仪表、10 大宽基矩阵、5300+ 涨跌光谱、六层跨市场共振、自选（列表/画廊双视图）与持仓风控 | `G` `O` |
| **盘中实战** | `/battle` | 红绿灯总闸门与七大 T+1 盘中策略、09:15–09:25 集合竞价微结构与盘前作战图、多股分时盯盘墙 | `G` `B` |
| **短线情绪** | `/short-term` | 涨跌停四池与连板天梯、0–100 情绪周期与压异动沙箱、板块分时联动防诱多、盘中资金异动流 | `G` `S` |
| **个股分析** | `/stock/:symbol` | 241 槽分时、多周期 K 线与筹码火焰、相似走势检索、盲测训练、上下切票与五档/计划一键回填以损定仓 | `G` `T` |
| **趋势ETF** | `/markets` | 趋势宽度与申万 RRG 四象限、个股左右侧评测、18 大宽基 ETF 份额与国家队穿透、ETF 期权与中金所期指 | `G` `M` |
| **宏观资讯** | `/macro` | 华尔街五层全球宏观终端（流动性/利率/四象限/COT/黑天鹅/宏观 AI 投委会）、四源快讯与巨潮公告 | `G` `W` |
| **选股回测** | `/screener` | 内置与插件策略、自然语言转透明 DSL、多因子打分、严格 T+1 组合回测、Walk-Forward 与 RankIC 实验室、[选股因子与分市况回测](docs/STRATEGY_RESEARCH.md) | `G` `F` |
| **复盘进化** | `/review` | 交易日回放、作战计划与交割单归因、12 策略域 AI 自进化、盘中修正与龙虎榜五态图谱 | `G` `V` |
| **AI研报** | `/research-ai` | 7+N 节点多空对抗深度辩论、反思记忆注入、研报归档与 `T+3/5/10` 复权真实收益回溯 | `G` `I` |
| **系统与集成中心** | `/settings` | 主题外观、AI 模型网关、多源熔断与数据湖备份、7 渠道推送规则、L1 运行时配置、14 个插件与 MCP 调试台 | `G` `C` |

<details>
<summary><strong>常用全局快捷键与微交互</strong></summary>

- `Ctrl + K`：命令与证券检索（输入自然语言按 `Enter` 直问 AI；证券项支持 `Enter` K线 / `Alt+Enter` 左右侧 / `Shift+Enter` 辩论）
- `Ctrl + J`：展开/收起右侧 AI 副驾驶 · `]`：盯盘窄栏 · `[`：显隐底部行情脉冲带 · `G`：唤起悬浮工作台导航 HUD
- `右键标的`：唤起全局快捷菜单（速览 / 开K线 / AI诊股 / 复制代码 / 自选 / 联动 / 辩论）
- `Space`：聚焦行/卡片极速预览（`↑/↓` 切票） · `Alt + 1~5`：工作台子标签切换 · `Alt + [` / `Alt + ]`：个股页上下切票 · `?`：全部快捷键

</details>

---

### 组合回测的成交价与历史补数

均线、动量等信号沿用复权 K 线；模拟撮合、股数、现金、止损和持仓估值使用独立的不复权行情。旧库的 `adj_factor=1` **不能**证明是原价，不会自动换算或迁移。若提示“缺少不复权成交价”，先退出使用同一数据目录的 AlphaPulse，在 `backend/` 下按需补齐参与验证的标的和**已结束**的日期，再重启重跑：

```bash
uv run alphapulse backfill-execution 600519.SH 000858.SZ --start 2014-01-01 --end 2014-12-31
```

命令仅写独立成交行情表，不替换图表数据。要求 [BaoStock 不复权日线](https://www.baostock.com/mainContent?file=stockKData.md) 同时提供代码、交易日、原始 OHLC、交易状态和前收参考；源不可达或缺失时不拿复权价兜底，也不会在页面请求内发起全市场补拉。持仓跨越参考价不连续且没有真实分红/配股/送转权益账本时，本次收益、热图和滚动胜率均不可用，不把除权参考差额当现金。佣金、卖出印花税和滑点按回测配置固定计算，不是历史税表或真实委托成交记录。回测按证券、沪深 300 以及已加载的精确交易日历识别交易日；已证实的共同缺口会中断回测（包括指数已经更新但所有选中标的尚未更新的末尾交易日）。遇到已有持仓或次日待成交信号跨越无法确认为休市的日期缺口时，也会中断回测，不默认为下一交易日；未参与撮合的日期缺口仍受历史日历覆盖限制。

## AI 网关与 MCP 生态

- **模型接入（BYOK / 本地 / Magpie）**：在 **「系统与集成中心 → AI 模型设置」** 配置 DeepSeek / OpenAI / Claude / Gemini / 智谱 / 通义 / Ollama，或接入 [Magpie](integrations/magpie-plugin-alphapulse/README.md) 实现本地多模型池热切换。
- **集成入口**使用 [HTTP MCP](http://127.0.0.1:18000/api/v1/mcp/rpc) 或本机 stdio。外部只读调用经 `/api/v1/extensions/{tool_name}/read`，支持的操作以当前服务授权目录为准。

<details>
<summary><strong>Claude Desktop / Cursor 本地 MCP Stdio 配置</strong></summary>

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

> 请先启动同版本主后端。stdio 只负责转发，不另起数据湖、数据库或调度器。

</details>

---

## 文档导航

| 文档 | 说明 |
| :--- | :--- |
| [GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases) | 各版本更新说明与 Windows x64 安装包下载 |
| [Windows 桌面客户端指南](desktop/README.md) | 安装包使用、托盘守护、源码打包与排障 |
| [生产环境部署与运维指南](docs/DEPLOYMENT.md) | Docker Compose、低配离线导入、环境变量、加密备份与反代 |
| [系统概要架构设计 (HLD)](docs/HLD.md) | 分层架构、多源路由、存储模型、双环自进化与安全基线 |
| [软件开发需求说明书 (SRS)](docs/SRS.md) | 功能规格、数据口径、数据模型与架构决策记录 |
| [第三方插件开发指南](plugins/README.md) | 六大插件扩展点、14 个内置官方插件与热重载模板 |
| [Magpie 网关插件](integrations/magpie-plugin-alphapulse/README.md) | 接入 Magpie 本地多模型池与托盘热切 |

---

## 免责声明与协议

> [!WARNING]
> AlphaPulse 仅用于金融数据可视化、量化研究与个人交易复盘，**不提供自动下单功能，亦不构成任何投资建议**。股市有风险，入市需谨慎。

基于 [MIT License](LICENSE) 开源。
