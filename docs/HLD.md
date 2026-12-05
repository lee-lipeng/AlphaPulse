# AlphaPulse 系统概要架构设计 (HLD v2.0)

> **对应需求基线**：[SRS.md](SRS.md)  
> **目标范围**：全周期智能投研与交易决策工作台的全局架构、分层存储、零付费多源路由、数据真实性防线、AI/MCP 开放生态与原生桌面集成

---

## 1. 工程仓库结构 (Monorepo)

采用职责清晰的四层 Monorepo 结构，统一支撑 Web 终端、Tauri 2.x 原生桌面端（当前正式验证 Windows x64）、六大热插拔插件扩展点与双向 MCP / Open Tool Gateway 开放生态：

```text
AlphaPulse/
├── docs/                                  # 需求规范、架构蓝图与部署运维文档 (SRS.md, HLD.md, DEPLOYMENT.md)
├── backend/                               # Python 3.12 后端微内核与量化引擎 (uv 管理)
│   ├── pyproject.toml                     # 依赖与构建定义 (FastAPI, DuckDB, Polars, LiteLLM, Cryptography...)
│   ├── app/
│   │   ├── main.py                        # FastAPI 入口、生命周期、安全头与静态 SPA 防穿越托管
│   │   ├── container.py                   # 实例级依赖注入容器 (AppContainer，单测与运行态完全隔离)
│   │   ├── core/                          # 微内核基础设施与安全基线
│   │   │   ├── config.py                  # 环境变量与目录配置 (~/.alphapulse/ & ./data/)
│   │   │   ├── crypto.py                  # PBKDF2 / AES-256-GCM 凭据加密与 .master.key 损坏保护
│   │   │   ├── backup.py                  # 本地隐私数据端到端加密导出与幂等合并还原 (.apbak)
│   │   │   ├── net_guard.py               # 出站 URL SSRF 防护校验（拦截回环/私网/云元数据地址）
│   │   │   ├── event_bus.py               # 异步领域事件总线 (Pub/Sub)
│   │   │   ├── plugin_manager.py          # 六大插件扩展点发现、启停、热重载与异常采集中心
│   │   │   ├── symbol.py                  # A 股/指数/ETF 代码标准化、分板块涨跌停与双量纲安全转换
│   │   │   └── calendar.py                # 中国 A 股交易日历、有效数据交易日与连续竞价分钟数状态机
│   │   ├── storage/                       # 本地优先分层存储 (Local-First)
│   │   │   ├── cache.py                   # 实例级内存 TTL + SWR 软过期异步缓存 (MemoryTTLCache)
│   │   │   ├── lake.py                    # DuckDB + Parquet 分析型数据湖 (日线/指数/估值/宽度/ETF份额/期权)
│   │   │   ├── db.py                      # SQLAlchemy Async 业务库 (默认 SQLite WAL，可平滑切 PostgreSQL)
│   │   │   └── models.py                  # 自选、模拟持仓、流水、复盘、盘中信号、资讯与通知 ORM 模型
│   │   ├── providers/                     # 零付费多源数据接入与自适应熔断路由
│   │   │   ├── base.py                    # BaseDataProvider 抽象契约与 DataCapability 能力矩阵
│   │   │   ├── circuit_breaker.py         # 自适应半开探针熔断器 + 异步令牌桶限流
│   │   │   ├── router.py                  # DataRouter 优先级调度、故障无感降级与实时健康统计
│   │   │   └── builtin/                   # 七大内置零付费适配器
│   │   │       ├── tdx.py                 # 通达信 2026 新版二进制 TCP 7709 直连与桌面级仿射复权
│   │   │       ├── tencent.py             # 腾讯直连高并发五档快照、241 槽位分时与逐笔成交
│   │   │       ├── sina.py                # 新浪极速五档快照、多周期分钟线与场内/外基金估值
│   │   │       ├── eastmoney.py           # 东方财富横截面、官方四池、分时与财务 F10 通道
│   │   │       ├── fuyao.py               # 同花顺「扶摇」官方免费 REST/MCP 优先增强源 (可选 Key)
│   │   │       ├── akshare_provider.py    # AKShare 综合数据备源
│   │   │       └── baostock_provider.py   # Baostock 历史复权日线稳健备源
│   │   ├── engines/                       # 核心量化与投研业务引擎
│   │   │   ├── universe.py                # 全市场 5,300+ 横截面快照、24 帧内存微结构与涨跌分布引擎
│   │   │   ├── market_sync.py             # 历史复权日线增量落湖、多周期重采样与实时快照无缝融合
│   │   │   ├── auto_sync.py               # 启动自检与盘后静默全市场数据湖自动追赶服务
│   │   │   ├── sentiment_reconciler.py    # 权威涨跌停四池与历史情绪序列对账回填引擎
│   │   │   ├── technical.py               # 向量化技术指标、CYQ 筹码近似、VCP/威科夫/背离/九转识别
│   │   │   ├── intraday_strategy.py       # 大盘红绿灯总闸门 + 七大 T+1 盘中策略 + 单交易日信号隔离
│   │   │   ├── short_term.py              # 集合竞价三阶段雷达、盘前作战图、资金异动、连板情绪与复盘
│   │   │   ├── trend_sides.py             # 市场宽度、风格轮动、行业 RRG 四象限与个股左右侧双视角评测
│   │   │   ├── market_insight.py          # 多日市场深度洞察（指数-宽度-情绪背离诊断与多空剧本）
│   │   │   ├── etf_national.py            # 18 大宽基 ETF 官方份额净申赎、实时 IOPV 与国家队季报穿透
│   │   │   ├── options_derivatives.py     # 沪深 9 大 ETF 期权 Greeks/GEX/QVIX 与中金所机构多空持仓
│   │   │   ├── news_catalyst.py           # 四源去重资讯与上市公司正式公告聚合及金融语义分级引擎
│   │   │   ├── risk_radar.py              # 巨潮公告与结构性排雷、以损定仓及组合 VaR/相关性风控
│   │   │   ├── trade_advisor.py           # 个股一站式量化买卖价位作战卡与买前反冲动风控清单
│   │   │   ├── workbench_hub.py           # 智能驾驶舱、历史相似 K 线检索、同题材身位比价与复盘日历 BFF
│   │   │   ├── screener.py                # 自然语言转透明 DSL、多因子复合打分与策略插件选股引擎
│   │   │   ├── backtest.py                # 严格 T+1 组合级回测、二维参数热力图与 Walk-Forward 盲测
│   │   │   └── automation.py              # 交易日历感知定时任务与盘中 60 秒动态风控预警调度器
│   │   ├── tools/                         # 统一数据工具层 (AI Function Calling + MCP + REST Gateway)
│   │   │   ├── base.py                    # BaseDataTool 契约
│   │   │   ├── registry.py                # 内置与插件工具动态注册表及 OpenAI/MCP Schema 导出
│   │   │   ├── facade.py                  # 高复用领域查询门面（K线/共振/基本面/逐笔）
│   │   │   └── builtin.py                 # 36+ 内置量化与市场工具实现
│   │   ├── ai/                            # 多模型 AI 网关与多角色对抗投研框架
│   │   │   ├── llm_config.py              # ~/.alphapulse/llm.json 加密存储与 watchfiles 热重载
│   │   │   ├── gateway.py                 # LiteLLM 直连 / 本地 Magpie 网关路由与多轮工具调用副驾驶
│   │   │   └── agents/                    # 7+N 节点多空对抗辩论 DAG、反思记忆与复权胜率回填
│   │   ├── notifiers/                     # 多渠道社交推送与防刷屏调度中心
│   │   │   ├── base.py                    # BaseNotifier、声明式 config_schema 与 NotificationPayload
│   │   │   ├── dispatcher.py              # 主题订阅、冷却去重、重试退避与审计日志
│   │   │   └── builtin/                   # 飞书 Card 2.0、企业微信/PushPlus、钉钉加签、SMTP HTML
│   │   └── api/                           # FastAPI 路由层 + WebSocket 实时推送网关
│   └── tests/                             # 100+ 项自动化单元与端到端回归测试套件
├── frontend/                              # React 19 + TypeScript + Vite 6 + Tailwind v4 专业交易终端
│   └── src/
│       ├── lib/                           # API/SSE/WS 客户端、格式化、Lightweight Charts & ECharts 主题
│       ├── stores/                        # Zustand 状态管理 (实时行情流/设置/最近访问/副驾驶上下文)
│       ├── components/                    # 终端布局、K 线工作区、盲测回放器、驾驶舱与业务组件
│       └── pages/                         # 14 个核心投研与运维工作台页面
├── desktop/                               # Tauri 2.x (Rust) 原生桌面客户端（当前正式支持 Windows x64，托盘常驻与子进程守护）
├── plugins/                               # 六大热插拔插件目录（内置 13 个开箱即用官方插件）
│   ├── providers/ · indicators/ · strategies/ · notifiers/ · agents/ · tools/
├── integrations/magpie-plugin-alphapulse/ # Magpie 网关生态协同插件
├── scripts/                               # 本地一键开发与桌面打包脚本
└── docker-compose.yml                     # 生产级双容器编排配置
```

---

## 2. 核心架构机制与工程约束

### 2.1 零付费多源数据路由与自适应熔断 (`DataRouter`)
- **能力矩阵调度**：每个 `BaseDataProvider` 声明支持的 `DataCapability` 集合与静态优先级；`DataRouter` 按能力筛选可用源，结合实时成功率与平均延迟动态排序。
- **半开探针安全恢复**：`CircuitBreaker` 在连续失败达到阈值后进入 `OPEN` 冷却；冷却期满进入 `HALF_OPEN` 时仅放行单路探针，若探针因不支持该标的或协程取消而中断，自动调用 `release_half_open_probe()` 归还探针槽位，杜绝熔断器永久卡死。
- **通达信 TCP 直连 + 多路 HTTP CDN 互备**：默认免密集成通达信二进制协议（含 `0x000F` 除权除息桌面级仿射复权）、腾讯、新浪、东方财富、沪深交易所与中金所官方公开接口；配置同花顺「扶摇」免费 Key 后自动提权增强。

### 2.2 全链路金融数据真实性与交易日历对齐
- **交易日历双锚点状态机（`TradingCalendar`）**：
  - `effective_data_trading_day()`：交易日 `09:25` 集合竞价定盘前返回上一交易日，`>=09:25` 返回当日，周末/法定节假日返回最近交易日；
  - `latest_completed_trading_day()`：交易日 `15:00` 收盘前返回上一交易日，防止盘中半日量价污染日线落湖或 T-1 份额对齐；
  - `effective_quote_datetime()`：盘中返回实时交易所时间戳，休市/盘后统一归口有效交易日 `15:00:00`，彻底消除周末拉取挂钟时间冒充行情时间的歧义。
- **分时 241 槽位与多板块量纲校准**：
  - 个股 `1m` 分时严格映射至 `09:30–11:30`（121 点）+ `13:01–15:00`（120 点）共 241 个标准槽位，剔除 `>15:00` 盘后结算脏行且禁止 `.tail(240)` 截断早盘；
  - 科创板（`688`）分时与逐笔自动完成股→手（`/100`）校准，`>=15:05` 盘后固定价格交易显式标注 `后`；指数分时独立剥离股数 VWAP 均价线以免扭曲纵轴。
- **单交易日信号隔离与防伪兑现**：
  - 盘中机会（`/intraday`）严格限定读取当前有效交易日信号，绝不跨日拉取旧归档伪算触发后涨幅；休市无当日实时归档时显式进入日终截面复盘模式；
  - 盘前作战图对上一交易日复盘观察池仅在进入后续真实交易日 `>=09:25` 后才核算竞价与盘中胜率，周末明确标注「待下个交易日竞价确认」。

### 2.3 本地分层存储与静默追赶同步
- **L1 内存热缓存 (`MemoryTTLCache`)**：支持 `stale-while-revalidate` 软过期读取与单飞锁，盘中高频接口亚秒级响应。
- **L2 分析型数据湖 (`MarketDataLake` · DuckDB + Parquet)**：存储全市场复权日线、核心指数、日度估值横截面、市场宽度演进、18 大宽基 ETF 官方份额与沪深/中金所衍生品历史序列；`AutoLakeSyncService` 在启动与每日收盘后静默增量追赶补齐。
- **L3 异步业务库 (`DatabaseManager` · SQLite WAL / PostgreSQL)**：持久化用户自选、模拟持仓、交割流水、复盘手记、盘中信号归档、AI 研报与加密通知凭据。

### 2.4 统一工具网关、全工具感知 AI 与双向 MCP
- **单一事实源工具注册表 (`ToolRegistry`)**：内置 36+ 项与 `plugins/tools/` 外置工具一次定义，同时自动导出为：
  1. 右侧 AI 副驾驶（`Ctrl+J`）的 OpenAI Function Calling Schema（支持多轮并行工具调用与不支持 `tools` 模型的预取注入降级）；
  2. 标准 HTTP MCP（`POST /api/v1/mcp/rpc`）与 Stdio MCP（`uv run alphapulse mcp-stdio`）三大原语（Tools / Resources / Prompts）；
  3. Open REST Tool Gateway（`/api/v1/tools/*`）。
- **双模 LLM 路由**：支持 LiteLLM 直连主流国内外模型与本地 Ollama，以及一键接入本地 Magpie 网关并实时热监听 `~/.alphapulse/llm.json`。

### 2.5 安全防线与桌面端生命周期守护
- **SSRF 出站校验 (`net_guard.py`)**：对所有自定义通知 Webhook、第三方反代地址执行协议、DNS 解析与私网/回环/云元数据网段拦截。
- **凭据加密与鉴权边界**：敏感凭据经 `SecretCipher`（AES-256-GCM）落库，接口回传恒定掩码且编辑保留原密文；系统变更接口与外部工具网关具备回环校验及 `ALPHAPULSE_EXTERNAL_API_KEY` 常量时间比对保护；静态 SPA 托管严格校验 `Path.resolve().is_relative_to()` 阻断路径穿越。
- **桌面端优雅停机**：Tauri 2.x 客户端支持系统托盘常驻，退出前先调用 `POST /api/v1/system/shutdown-prepare` 完成数据库 `CHECKPOINT` 刷盘再回收托管子进程。
