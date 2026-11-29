# AlphaPulse 系统概要架构设计与 Phase 1 实施蓝图 (HLD v1.0)

> **对应需求基线**：[SRS.md v1.1.0](file:///d:/GitHub/AlphaPulse/docs/SRS.md)（ADR-001 ~ ADR-005 已锁定）  
> **目标范围**：全局系统架构蓝图 + 核心扩展契约 + Phase 1 MVP 详细实施方案与验证计划

---

## 1. 工程仓库结构设计 (Monorepo)

采用清晰的职责分层目录结构，天然支持微内核插件热加载、Magpie 官方生态插件分发以及 Phase 4 的 Tauri 2.x 桌面端平滑封装：

```text
AlphaPulse/
├── docs/                                  # 需求与设计文档 (SRS.md, HLD.md)
├── backend/                               # Python 3.12+ 后端与量化计算引擎 (uv 管理)
│   ├── pyproject.toml                     # Python 3.12 依赖定义 (FastAPI, DuckDB, Polars, LiteLLM...)
│   ├── app/
│   │   ├── main.py                        # FastAPI 入口、生命周期、热加载器与调度器启动
│   │   ├── core/                          # 微内核基础设施
│   │   │   ├── config.py                  # 应用配置与路径 (~/.alphapulse/)
│   │   │   ├── crypto.py                  # AES-256-GCM 敏感凭据加密存储
│   │   │   ├── event_bus.py               # 异步领域事件总线 (Pub/Sub)
│   │   │   ├── plugin_manager.py          # 五大插件自动发现、校验与注册中心
│   │   │   ├── symbol.py                  # A股代码标准化 (000001.SZ / sz000001 / 000001)
│   │   │   └── calendar.py                # 中国 A 股交易日历与时段状态机
│   │   ├── storage/                       # 分层存储 (Local-First)
│   │   │   ├── cache.py                   # L1 抽象缓存 (默认内存 TTL，可切 Redis)
│   │   │   ├── lake.py                    # L2 DuckDB + Parquet 量化分析型数据湖
│   │   │   ├── db.py                      # L3 SQLAlchemy 异步库 (默认 SQLite，可切 PostgreSQL)
│   │   │   └── models.py                  # 核心业务 ORM 表定义
│   │   ├── providers/                     # 零付费多源数据接入与熔断路由
│   │   │   ├── base.py                    # BaseDataProvider 抽象契约与 Capability 枚举
│   │   │   ├── circuit_breaker.py         # 熔断器 (CLOSED / OPEN / HALF_OPEN) + 令牌桶限流
│   │   │   ├── router.py                  # DataRouter 优先级调度、降级与健康统计
│   │   │   └── builtin/                   # 内置零付费适配器
│   │   │       ├── fuyao.py               # 同花顺扶摇 REST API 优先适配器 (免费 Key)
│   │   │       ├── tencent.py             # 腾讯直连实时行情快照 (免密高并发底座)
│   │   │       ├── mootdx_provider.py     # 通达信免费行情服务器直连 (行情/K线)
│   │   │       ├── akshare_provider.py    # AKShare 综合源 (涨停/异动/ETF份额/股东/财联社)
│   │   │       └── baostock_provider.py   # Baostock 稳定历史复权 K 线备源
│   │   ├── engines/                       # 量化分析领域引擎 (按 Phase 渐进扩展)
│   │   │   ├── technical.py               # Phase 1: 向量化指标 (MA/EMA/MACD/KDJ/RSI/BOLL/VOL/RPS)
│   │   │   ├── market_sync.py             # Phase 1: 全市场标的与历史日K增量落湖管道
│   │   │   ├── auction.py                 # Phase 2: 两阶段集合竞价雷达
│   │   │   ├── anomaly.py                 # Phase 2: 盘中异动与板块共振引擎
│   │   │   ├── sentiment.py               # Phase 2: 情绪周期 0-100 状态机与连板天梯
│   │   │   ├── trend_sides.py             # Phase 3: 趋势周期/市场宽度 + 左侧右侧双视角引擎
│   │   │   ├── etf_national.py            # Phase 3: 宽基ETF净申购与国家队双维追踪
│   │   │   └── screener.py                # Phase 3: 多策略选股管道与轻量化胜率验证
│   │   ├── ai/                            # AI 模型网关与多智能体框架
│   │   │   ├── llm_config.py              # ~/.alphapulse/llm.json 契约定义与文件监听热重载
│   │   │   ├── gateway.py                 # LiteLLM 统一路由 + Magpie 本地网关探测器
│   │   │   ├── prompts/                   # 结构化防幻觉 Prompt 模板
│   │   │   └── agents/                    # Phase 4: 多智能体协作与多空辩论 DAG 引擎
│   │   ├── notifiers/                     # 社交推送中心 (飞书优先)
│   │   │   ├── base.py                    # BaseNotifier & NotificationPayload 标准模型
│   │   │   ├── dispatcher.py              # 主题路由、冷却去重、重试退避与静默时段控制
│   │   │   └── builtin/
│   │   │       ├── feishu.py              # 首选：飞书 Card JSON 2.0 富交互卡片与加签
│   │   │       ├── wechat.py              # 企业微信机器人 + PushPlus/Server酱 个人微信
│   │   │       ├── dingtalk.py            # 钉钉 HMAC-SHA256 加签 Markdown/ActionCard
│   │   │       └── email_smtp.py          # SMTP 响应式 HTML 研报推送
│   │   └── api/                           # RESTful API + WebSocket
│   │       ├── v1/                        # 分域路由 (market, quotes, watchlist, ai, notify, system)
│   │       └── ws.py                      # WebSocket 实时主题订阅与推送网关
│   └── tests/                             # Pytest 自动化测试集
├── frontend/                              # React 19 + TypeScript + Vite 现代化金融 Web 看板
│   ├── package.json
│   ├── src/
│   │   ├── lib/
│   │   │   ├── env.ts                     # Tauri-Ready API/WS 端点隔离层
│   │   │   └── api.ts                     # 强类型 HTTP/WS 客户端
│   │   ├── stores/                        # Zustand 全局状态 (主题/自选/连接状态/工作区)
│   │   ├── components/
│   │   │   ├── layout/                    # 暗黑金融终端外壳、侧边导航、Ctrl+K 全局搜索
│   │   │   ├── charts/                    # TradingView K线组件 + ECharts 通用封装
│   │   │   └── widgets/                   # 标准化可插拔 Widget 组件注册表
│   │   └── pages/                         # 九大工作区页面 (Phase 1 首批上线核心页面)
├── integrations/
│   └── magpie-plugin-alphapulse/          # 官方 Magpie 生态 Agent 插件 (符合 yetone/magpie 规范)
│       ├── package.json                   # 声明 "magpie": { "agent": "./agent.js" }
│       ├── agent.js                       # 导出 agent 元数据与 connect() 钩子
│       └── README.md                      # 安装与使用说明
├── plugins/                               # 用户外部自定义热插拔目录 (不污染主代码)
│   ├── providers/
│   ├── strategies/
│   ├── indicators/
│   ├── notifiers/
│   └── agents/
├── scripts/                               # 一键本地开发启动脚本 (dev.ps1 / dev.sh)
└── docker-compose.yml                     # Docker 一键部署编排
```

---

## 2. 核心架构与扩展契约设计

### 2.1 零付费多源数据路由与熔断器 (`DataRouter`)
- **能力矩阵（Capability Matrix）**：每个 `BaseDataProvider` 声明自身支持的能力集合（`SPOT_QUOTE`、`DAILY_BAR`、`MINUTE_BAR`、`AUCTION`、`ANOMALY`、`LIMIT_UP_POOL`、`CAPITAL_FLOW`、`DRAGON_TIGER`、`ETF_SHARE`、`TOP10_HOLDERS`、`NEWS`）与优先级权重。
- **扶摇（`fuyao.aicubes.cn`）优先 + 免密开源兜底**：
  - 若用户在设置中配置了免费申请的 `FUYAO_API_KEY`，`FuyaoProvider` 自动激活为对应能力的高优先级候选源；
  - 若未配置 Key、免费额度耗尽或请求连续失败 3 次，熔断器将 `FuyaoProvider` 该端点置为 `OPEN`（冷却 5 分钟），路由层在毫秒级无感切至 `mootdx` / 腾讯 / `AKShare` / `Baostock` 等免密开源备源；
  - 所有路由调用均记录延迟、成功率与当前活跃源，在前端「系统健康中心」实时可视化。

### 2.2 全模型接入 (`LiteLLM`) 与 Magpie 网关生态插件设计

#### A. 声明式配置文件 (`~/.alphapulse/llm.json`)
AlphaPulse 统一从 `~/.alphapulse/llm.json`（可通过环境变量 `ALPHAPULSE_HOME` 覆写）读取 LLM 路由配置，后端通过文件监听实现**毫秒级热重载**：

```json
{
  "gateway_mode": "magpie",
  "api_base": "http://127.0.0.1:3425/v1",
  "api_key": "magpie-local-token",
  "default_model": "openai/deepseek-chat",
  "fast_model": "openai/qwen-turbo",
  "reasoning_model": "openai/deepseek-reasoner",
  "direct_providers": {
    "deepseek": { "api_key_encrypted": "..." },
    "ollama": { "api_base": "http://127.0.0.1:11434" }
  },
  "daily_token_budget": 2000000
}
```

#### B. 官方 Magpie 生态插件 (`integrations/magpie-plugin-alphapulse/`)
严格遵循 `yetone/magpie` 与 `magpie-community/plugins` 规范：
- `package.json`：声明 `"magpie": { "agent": "./agent.js" }`；
- `agent.js`：
  - `id: "alphapulse"`、`name: "AlphaPulse"`、`config: "~/.alphapulse/llm.json"`、`model: "default_model"`、`prefix: "openai/"`、`ua: ["alphapulse", "litellm"]`；
  - `connect({ gateway, model, models })`：将 Magpie 本地代理地址 `gateway.v1` 与 `gateway.key` 原子写入 `~/.alphapulse/llm.json`，同时自动将 `gateway_mode` 切为 `"magpie"`。
- **双模式无缝切换**：
  - **Magpie 网关模式**：用户在 Magpie 客户端/菜单栏切换模型或路由组时，`~/.alphapulse/llm.json` 自动更新 → AlphaPulse 立即热加载生效；前端设置页亦提供「一键探测本地 Magpie (`127.0.0.1:3425`)」并拉取模型列表；
  - **LiteLLM 直连模式**：不启动 Magpie 时，用户同样可通过前端配置任意 LiteLLM 支持的 100+ 供应商模型（DeepSeek / Claude / Gemini / OpenAI / Qwen / GLM / Kimi / Ollama 等）。

### 2.3 飞书优先的多渠道推送架构 (`NotifierDispatcher`)
- **统一载荷模型 (`NotificationPayload`)**：包含 `topic`（主题）、`priority`（`P0/P1/P2/P3`）、`title`、`summary`、`metrics`（结构化键值对，自动标记红涨绿跌色彩语义）、`markdown_body`、`image_bytes`（可选图表长图）、`action_url`（跳转 Web 看板链接）、`dedup_key`（去重键）。
- **飞书优先深度适配 (`FeishuNotifier`)**：
  - 自动将 `NotificationPayload` 渲染为 **飞书交互卡片（Card JSON 2.0）**：按告警级别/涨跌情绪自动切换卡片头色带（红/绿/蓝/橙）、双列核心指标矩阵、折叠区展示详细明细、底部内嵌免责声明与「前往 AlphaPulse 查看详情」交互按钮；
  - 支持 Webhook 加签校验（HMAC-SHA256）及可选飞书自建应用凭证上传图片 `img_key`。
- **首批同步支持渠道**：`WeChatNotifier`（企业微信机器人 + PushPlus / Server酱个人微信）、`DingTalkNotifier`（加签 ActionCard/Markdown）、`EmailNotifier`（响应式暗/亮色兼容 HTML 投研简报）。

### 2.4 Tauri 2.x 平滑演进约束
- 前端所有请求与 WebSocket 统一经 `src/lib/env.ts` 读取运行时配置，避免依赖相对路径 `/` 代理假设；
- 所有图表组件自适应容器尺寸变化（ResizeObserver），兼容桌面多窗口分屏；
- 后端提供清晰的 `GET /api/v1/system/health` 探针与可配置绑定端口，便于 Phase 4 直接作为 Tauri Sidecar 或独立本地服务拉起。

---

## 3. Phase 1 MVP 详细交付范围与数据库设计

### 3.1 Phase 1 核心存储 Schema

- **DuckDB 量化湖 (`data/lake/alphapulse.duckdb`)**：
  - `daily_bars(symbol, trade_date, open, high, low, close, volume, amount, pct_chg, turnover_rate, adj_factor)` —— 联合主键 `(symbol, trade_date)`，自动导出年度 Parquet 归档；
  - `index_daily_bars(symbol, trade_date, open, high, low, close, volume, amount, pct_chg)` —— 核心大盘与宽基指数日线。
- **SQLite 业务库 (`data/alphapulse.db`)**：
  - `securities`：全市场 A 股与核心 ETF 基础元数据（代码、名称、拼音首字母、交易所、板块、是否 ST、上市日期）；
  - `watchlist_items`：自选股与分组、备注、目标提醒价；
  - `notify_channels` / `notify_rules` / `notify_logs`：推送渠道配置（加密凭据）、主题订阅规则与发送审计日志；
  - `provider_configs` / `system_settings`：数据源 Key（含扶摇免费 Key 加密存储）与系统参数。

### 3.2 Phase 1 具体工程交付清单

1. **后端基座（Python 3.12 + uv + FastAPI）**
   - 初始化 `backend/` 项目、核心微内核（配置、AES 凭据加密、EventBus、PluginManager、交易日历、Symbol 标准化器）；
   - 实现 DuckDB 数据湖与 SQLite 业务库初始化及自动建表；
   - 实现 `DataRouter` + 熔断降级机制 + 4 大内置零付费数据适配器：`FuyaoProvider`（扶摇免费 API）、`TencentQuoteProvider`（实时盘口免密底座）、`AkShareProvider`（标的目录/日K/指数/资金基础）、`BaostockProvider`（稳定历史复权备源）；
   - 实现向量化技术指标引擎（MA/EMA/BOLL/MACD/KDJ/RSI/VOL/ATR/筹码近似基础版）；
   - 实现 `LiteLLM` 统一网关客户端 + `~/.alphapulse/llm.json` 文件热监听 + 本地 Magpie 自动探测与对话连通测试接口；
   - 实现通知调度中心 + **飞书 Card 2.0 优先适配器** + 企业微信/PushPlus + 钉钉 + 邮箱 SMTP 适配器；
   - 提供完整 REST v1 API 与 WebSocket 实时行情推送通道。
2. **官方 Magpie 生态插件**
   - 创建 `integrations/magpie-plugin-alphapulse/`（`package.json`、`agent.js`、`README.md`），开箱即可被 `yetone/magpie` 加载识别。
3. **前端现代化金融 Web 看板（React 19 + TypeScript + Vite）**
   - 搭建暗黑金融终端主框架（红涨绿跌、侧边九大工作区导航、全局 `Ctrl+K` 证券与命令快搜、顶部数据源健康与 WebSocket 实时状态条）；
   - **「市场全景 & 自选盯盘」工作台**：核心大盘指数实时卡片 + 自选股实时行情列表（WebSocket 增量刷新、涨跌闪烁、分组管理）+ 快捷跳转到 K 线诊断；
   - **「专业技术分析 K 线」工作台**：集成 **TradingView Lightweight Charts**（主图 K 线/均线/BOLL + 成交量 + MACD/KDJ/RSI 副图切换 + 前/后/不复权切换）与 **ECharts** 辅助分析视图；
   - **「AI 网关与快速诊股」面板**：支持配置 LiteLLM 多模型或一键连接本地 Magpie 网关，直接对当前标的发起基于真实本地数据的流式 AI 技术面速评（验证防幻觉数据注入链路）；
   - **「推送中心 & 系统设置」工作台**：扶摇 API Key 配置与数据源健康/熔断实时看板、飞书/微信/钉钉/邮箱渠道可视化配置与一键测试发送。
4. **工程化与一键启动**
   - 提供 `scripts/dev.ps1`（Windows 一键拉起前后端）与 `docker-compose.yml`。

---

## 4. Phase 1 自动化测试与验收计划

1. **后端单元测试 (`pytest`)**：
   - 证券代码标准化器、中国 A 股交易日历边界测试；
   - `DataRouter` 优先级路由与熔断降级测试（模拟扶摇 Key 未配置或超时，验证自动切换备源且熔断状态正确流转）；
   - 向量化技术指标计算精度校验（MA/MACD/RSI/BOLL）；
   - `LLMGatewayManager` 对 `~/.alphapulse/llm.json` 热重载及 Magpie 探测 Mock 测试；
   - `FeishuNotifier` Card JSON 2.0 载荷构建、加签算法及 `NotifierDispatcher` 冷却去重测试。
2. **前端工程验证**：
   - `tsc --noEmit` 零类型错误、`vite build` 生产构建零错误。
3. **端到端联调验收**：
   - 启动本地 FastAPI + Vite，拉取真实免费 A 股指数/个股行情与日 K 线入库 DuckDB，验证前端 K 线图表渲染、自选股实时刷新、数据源健康监控展示，以及 `magpie-plugin-alphapulse` 插件格式校验。
