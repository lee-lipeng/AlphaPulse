# AlphaPulse 系统概要架构设计 (HLD v2.0)

> **对应需求基线**：[SRS.md](SRS.md) · **发布记录**：[GitHub Releases](https://github.com/lee-lipeng/AlphaPulse/releases)  
> **目标范围**：全周期智能投研与交易决策工作台的全局架构、L1 统一运行时配置与调度治理、分层存储与并行读池、零付费多源路由（A 股多源 + 全球宏观双通道）、数据真实性防线、跨市场六层融合、全站跨模块协同双环自进化、统一 Agent 运行时、龙虎榜五态席位动力学、双向 MCP/Open REST 生态与 **Fey Atelier 10 工作台前端终端**

---

## 核心工程契约与实现边界

- **依赖注入与解耦**：应用容器在构造时显式注入策略注册表、龙虎榜动力学、决策复盘及跨市场引擎；短线引擎以延迟访问函数取得跨市场引擎，避免循环构造。DuckDB 独立只读查询通过 `read_cursor()` 并行执行，需共用主连接的读改写通过 `write_connection()` 串行执行。
- **L1 运行时配置隔离与通信协议**：运行时配置按应用容器隔离，补丁串行校验并在 SQLite 成功提交后才发布内存快照；重置同步刷新缓存容量并重排调度任务。普通 JSON 客户端可发送 `X-Api-Envelope: v2`，未协商客户端保持原响应；MCP、流式 SSE 与文件下载保留各自协议；行情 WebSocket 通过子协议传递鉴权令牌，远程部署须启用 HTTPS/WSS。
- **首页解耦双聚合 BFF**：首页将市场数据与私有数据分别聚合为 `GET /api/v1/overview/market`、`GET /api/v1/overview/personal`，单项超时或异常在 `errors` 中独立标记，客户端可局部重试；健康检查、核心指数与全市场涨跌分布保持独立查询。
- **策略调度与反事实重放**：短线、数据湖、期权和盘中入口按业务职责拆分为高内聚子模块；七个内置盘中策略由 `IntradayRegistry` 顺序调度，观测样本与触发信号分开保存并按交易日回填收益，回放使用当期费用配置与次日开盘撮合时间轴。
- **统一 Agent 运行时与全站自进化**：`AgentRuntime` 按容器实例化，流式调用按相邻事件计时，遥测环形缓存保留最近 256 条记录；`DecisionLedger` 向 DuckDB `policy_observations` 追加决策特征（按交易日/域/标的/事件键去重），慢环对九个策略域分别生成候选并经统计显著性与 Shadow/Canary 门控流转。
- **全文检索与前端交互基线**：交易执行、交易日志与研报在 SQLite 内通过 FTS5 trigram 建立索引（缺失 FTS5 时自动回退转义 `LIKE`）；前端 10 大工作台采用 Fey Atelier 悬浮导航岛、28px 底部脉冲带、统一悬浮玻璃右侧停靠坞、全局标的右键快捷菜单（`StockContextMenu`）、`G` 序列悬浮 HUD、`Ctrl+K` 自然语言直问 AI、复合工作台子视图会话记忆及个股页五档/买卖参考一键回填。

## 1. 工程仓库结构 (Monorepo)

采用职责清晰的四层 Monorepo 结构，统一支撑 Web 终端（10 个高内聚核心工作台，完整保留历史 19 路由平滑重定向）、Tauri 2.x 原生桌面端（当前正式验证 Windows x64）、六大热插拔插件扩展点（14 个官方插件）与双向 MCP / Open Tool Gateway 开放生态：

```text
AlphaPulse/
├── docs/                                  # 权威需求规范、架构设计、部署运维与高清预览资产 (SRS.md, HLD.md, DEPLOYMENT.md, assets/)
├── backend/                               # Python 3.12 后端微内核与量化引擎 (uv 管理)
│   ├── pyproject.toml                     # 依赖与构建定义 (FastAPI, DuckDB, Polars, LiteLLM, Cryptography, Watchfiles...)
│   ├── app/
│   │   ├── main.py                        # FastAPI 入口、生命周期、安全头、API Key 鉴权边界与静态 SPA 防穿越托管
│   │   ├── cli.py                         # CLI 入口（运行服务、mcp-stdio 代理/独立桥接）
│   │   ├── container.py                   # 实例级依赖注入容器 (AppContainer，单测与运行态隔离) 及 APScheduler 全量调度
│   │   ├── core/                          # 微内核基础设施、L1 配置治理、策略治理与安全基线
│   │   │   ├── config.py                  # L0 环境变量与目录配置 (~/.alphapulse/ & ./data/，含可选海外宏观代理与 FRED Key)
│   │   │   ├── config_center.py           # L1 统一运行时配置中心（18 只单源宽基 ETF、交易摩擦成本、黑天鹅阈值与 27 项定时任务热配置）
│   │   │   ├── cache_keys.py              # 全局单源 CacheKeys 契约（彻底消除跨模块缓存键漂移）
│   │   │   ├── events.py                  # DomainTopics 强类型领域事件契约（解耦盘后落湖、策略发布与缓存联动）
│   │   │   ├── protocols.py               # 跨模块最小结构化协议接口 (PolicyProvider / LhbDynamicsProvider / FusionSignalProvider)
│   │   │   ├── request_context.py         # Request-ID / Trace 上下文传播
│   │   │   ├── scheduler.py               # SchedulerRegistry 声明式调度注册表（消费 L1 配置并支持热重载）
│   │   │   ├── crypto.py                  # PBKDF2 / AES-256-GCM 凭据加密与 .master.key 损坏保护
│   │   │   ├── backup.py                  # 本地隐私数据端到端加密导出与幂等合并/覆盖还原 (.apbak)
│   │   │   ├── net_guard.py               # 出站 URL SSRF 防护校验（拦截回环/私网/云元数据地址）与常量时间密钥校验
│   │   │   ├── http.py                    # 国内直连池 (trust_env=False)、全球宏观双通道池、push2 冷却守卫与线程安全补丁
│   │   │   ├── lazy_import.py             # 重型科学计算依赖按需懒加载
│   │   │   ├── event_bus.py               # 异步领域事件总线 (Pub/Sub，驱动策略发布/回滚缓存失效、盘后落湖刷新等联动)
│   │   │   ├── plugin_manager.py          # 六大插件扩展点发现、启停持久化、热重载与异常采集中心
│   │   │   ├── policy_registry.py         # L2 统一策略参数注册与治理平面（9 大强类型策略域、4 周期矩阵、L0 红线与秒级回滚）
│   │   │   ├── symbol.py                  # A 股/指数/ETF 代码标准化（LRU 缓存）、分板块涨跌停、题材名归一与双量纲安全转换
│   │   │   └── calendar.py                # 中国 A 股交易日历（含交易日推进 add_trading_days）、有效数据交易日与连续竞价状态机
│   │   ├── schemas/                       # 标准化 API 响应契约 (ApiResponse[T] / ResponseMeta / PageMeta / 可选 X-Api-Envelope: v2)
│   │   ├── bff/                           # 独立 BFF 聚合编排层（将跨引擎高并发编排从 API 路由剥离）
│   │   ├── storage/                       # 本地优先分层存储 (Local-First)
│   │   │   ├── cache.py                   # MemoryTTLCache 2.0（OrderedDict 真 LRU、256MB 字节上限、防脏写代数校验、SWR 与单飞锁）
│   │   │   ├── lake.py                    # DuckDB + Parquet 分析型数据湖（30 张核心分析表 + 4 线程并行只读游标池 run_read_async）
│   │   │   ├── db.py                      # SQLAlchemy Async 业务库（默认 SQLite WAL，可平滑切 PostgreSQL）
│   │   │   └── models.py                  # 31 张业务 ORM 模型（自选/持仓/交割/复盘/作战计划/盘中信号/龙虎榜/自进化等）
│   │   ├── providers/                     # 零付费多源数据接入与自适应熔断路由
│   │   │   ├── base.py                    # BaseDataProvider 抽象契约与 DataCapability 能力矩阵
│   │   │   ├── circuit_breaker.py         # 自适应半开探针熔断器 + 异步令牌桶限流
│   │   │   ├── router.py                  # DataRouter 优先级调度、故障无感降级与实时健康统计
│   │   │   ├── builtin/                   # 八大内置国内零付费适配器
│   │   │   │   ├── fuyao.py               # 同花顺「扶摇」v2 官方免费 REST 优先增强源（A股/指数/ETF/批量K线/当日短融）
│   │   │   │   ├── cninfo.py              # 巨潮资讯官方法定证券目录直连（单请求覆盖沪深京全市场 6,200+ A 股，零限流）
│   │   │   │   ├── tdx.py                 # 通达信二进制 TCP 7709 直连与桌面级仿射复权
│   │   │   │   ├── tencent.py             # 腾讯直连高并发五档快照、241 槽位分时与逐笔成交
│   │   │   │   ├── market_batches.py      # 沪深北批量分片、长请求回退与并发控制
│   │   │   │   ├── exchange_quotes.py     # 沪深小批量快照、沪北交易所整板恢复
│   │   │   │   ├── sina.py                # 新浪极速五档快照、多周期分钟线与场内/外基金估值
│   │   │   │   ├── eastmoney.py           # 东方财富横截面、官方四池、分时与财务 F10 通道
│   │   │   │   ├── akshare_provider.py    # AKShare 综合数据备源
│   │   │   │   └── baostock_provider.py   # Baostock 历史复权日线稳健备源
│   │   │   └── macro/                     # 全球与国内宏观经济双通道零付费适配器
│   │   │       ├── base.py                # 宏观指标标准目录 (MACRO_SERIES_CATALOG) 与行构造器
│   │   │       ├── domestic_em_provider.py# 国内无代理直连底座（东财/商务部社融/华尔街见闻日历/跨资产锚点）
│   │   │       ├── overseas_official_provider.py # 海外官方源（FRED / NY Fed / US Treasury / BIS 11 央行利率）
│   │   │       └── phase2_official_provider.py   # Phase2 资金流与前瞻（CFTC COT 11 品种 / OECD CLI / IMF WEO / 自研 FedWatch）
│   │   ├── strategies/                    # 选股与回测策略抽象基类 (BaseStrategy)
│   │   ├── engines/                       # 核心量化与投研业务引擎
│   │   │   ├── universe.py                # 全市场 5,300+ 横截面快照、内存环形微结构队列与涨跌分布引擎
│   │   │   ├── market_sync.py             # 历史复权日线增量落湖、重叠自检、渐进水合与实时快照无缝融合
│   │   │   ├── auto_sync.py               # 启动自检与盘后静默全市场数据湖自动追赶服务
│   │   │   ├── sentiment_reconciler.py    # 权威涨跌停四池与历史情绪序列对账回填引擎
│   │   │   ├── technical.py               # 向量化技术指标、CYQ 筹码分布、VCP/威科夫/背离/九转识别
│   │   │   ├── intraday_strategy.py       # 大盘红绿灯总闸门 + 七大 T+1 盘中策略 + 单交易日隔离与 MWU/LHB 联动
│   │   │   ├── short_term.py              # 集合竞价三阶段雷达、盘前作战图、资金异动、连板情绪与每日复盘
│   │   │   ├── sector_linkage.py          # 盘中板块强度分时赛跑、进攻退潮双翼、五类角色同步分时对比与防诱多诊断
│   │   │   ├── sentiment_replay.py        # 盘后梯队 1m 分时归档、股性基因、压异动雷达、三层席位画像与六维观察池
│   │   │   ├── lhb_dynamics.py            # 龙虎榜全量轨迹、Censoring 双轨处理、五态贝叶斯概率、JS 漂移与 PMI 协同图谱
│   │   │   ├── trend_sides.py             # 市场宽度、风格轮动、行业 RRG 四象限与个股左右侧双视角评测
│   │   │   ├── market_insight.py          # 多日市场深度洞察（指数-宽度-情绪背离诊断与多空剧本）
│   │   │   ├── macro_timing.py            # 国内五维择时（隔夜外盘映射、沪深300 ERP、期指基差与股债跷跷板）
│   │   │   ├── global_macro.py            # 华尔街五层全球宏观分析、桥水四象限、美元微笑、10 大资产剧本与 9 项黑天鹅监测
│   │   │   ├── cross_market_fusion.py     # 六层跨市场资金共振雷达、72h 事件风险护栏与四层级联总闸门 2.0 修正器
│   │   │   ├── etf_national.py            # 18 大宽基 ETF 官方份额净申赎、实时 IOPV 与国家队季报穿透
│   │   │   ├── options_derivatives.py     # 沪深 9 大 ETF 期权 Greeks/GEX/QVIX 与中金所 7 大期指/期权机构多空持仓
│   │   │   ├── news_catalyst.py           # 四源去重资讯与上市公司正式公告聚合及金融反转语义分级引擎
│   │   │   ├── risk_radar.py              # 巨潮公告与结构性排雷、以损定仓及组合 VaR/相关性风控
│   │   │   ├── portfolio_analytics.py     # 模拟账本与交割单净值曲线、R-Multiple / MAE-MFE 交易行为归因
│   │   │   ├── trade_advisor.py           # 个股一站式量化买卖价位作战卡与买前 6 项反冲动风控体检
│   │   │   ├── workbench_hub.py           # 智能驾驶舱、历史相似 K 线检索、同题材身位比价与复盘日历 BFF
│   │   │   ├── screener.py                # 自然语言转透明 DSL、多因子复合打分与策略插件选股引擎
│   │   │   ├── backtest.py                # 严格 T+1 组合级事件回测、二维参数热力图与 Walk-Forward 样本外盲测
│   │   │   ├── automation.py              # 全时段定时任务调度、10s/15s/30s/60s 分级风控预警与复合 AND 规则引擎
│   │   │   └── evolution/                 # 全站跨模块协同双环自进化子系统 (AEE)
│   │   │       ├── engine.py              # EvolutionEngine：快慢双环自适应、Trust-Region 寻优、Shadow 赛马、Canary 交易日回滚与跨模块轨道
│   │   │       ├── synergy_hub.py         # CrossModuleEvolutionHub：串联交割单/因子RankIC/龙虎榜/AI双向胜率/资讯告警降噪的联合诊断中枢
│   │   │       ├── regime_detector.py     # MarketCycleRegimeDetector：顺指数四大周期状态机感知（带 ±3.5 防抖迟滞带）
│   │   │       ├── replay_evaluator.py    # IntradayReplayEvaluator：扣减真实摩擦成本的反事实候选重放与嵌套倍率高原验证沙箱
│   │   │       └── postmortem.py          # DecisionPostMortemEngine：全引擎买卖点偏差归因与进化时机反滞后门控
│   │   ├── tools/                         # 统一数据工具层 (AI Function Calling + MCP + REST Gateway)
│   │   │   ├── base.py                    # BaseDataTool 契约与三级权限声明 (read_only / sandbox_simulate / propose_mutation)
│   │   │   ├── registry.py                # 内置与插件工具动态注册表、页面工具映射、运行遥测及 OpenAI/MCP Schema 导出
│   │   │   ├── facade.py                  # 高复用领域查询门面（K线/共振/基本面/逐笔/证券解析/并行持仓增强）
│   │   │   └── builtin.py                 # 61 项内置量化、宏观、联动、席位与自进化工具实现（含 Confirm-Before-Write 安全卡片）
│   │   ├── ai/                            # 统一多智能体运行时、多模型网关与对抗投研框架
│   │   │   ├── runtime.py                 # SharedBlackboard / PromptRegistry / DynamicToolRouter (动态裁剪≤24工具) / DeterministicFactCritic / TraceSpan
│   │   │   ├── llm_config.py              # ~/.alphapulse/llm.json 加密存储与 watchfiles 热重载
│   │   │   ├── gateway.py                 # LiteLLM 直连 / 本地 Magpie 网关路由、三档超时与 429/5xx 指数退避重试
│   │   │   ├── copilot.py                 # 动态工具路由 AI 副驾驶（结合进化准则、并行 Function Calling 与双层韧性降级）
│   │   │   ├── base_agent.py              # 外置专家辩手插件基类 (BaseAnalystAgent)
│   │   │   ├── agents.py                  # 7+N 节点个股多空对抗辩论 DAG（含 Round 2 交叉质询、龙虎榜推演注入与硬事实验证 Critic）
│   │   │   ├── macro_ic.py                # 独立 7 节点「华尔街全球宏观 AI 投委会 (Macro IC)」流式辩论服务
│   │   │   └── memory.py                  # Memory 2.0：个人反思记忆、同义词扩展与 45 天时间指数衰减语义召回服务
│   │   ├── mcp/                           # 双向 MCP 协议内核
│   │   │   ├── server.py                  # 标准 MCP Server（JSON-RPC 2.0，2024-11-05 / 2025-03-26，Tools/Resources/Prompts）
│   │   │   ├── stdio.py                   # Stdio MCP 传输桥接（默认复用本地后端，支持 --standalone 独立模式）
│   │   │   └── fuyao_client.py            # 同花顺扶摇六域 HTTP MCP 异步客户端（含日限额短融与探测缓存）
│   │   ├── notifiers/                     # 多渠道社交推送与防刷屏调度中心
│   │   │   ├── base.py                    # BaseNotifier、声明式 config_schema 与 NotificationPayload
│   │   │   ├── dispatcher.py              # 主题订阅、冷却去重、指数退避重试与审计日志
│   │   │   └── builtin/                   # 飞书 Card 2.0、企业微信/PushPlus、钉钉加签、SMTP HTML
│   │   └── api/                           # FastAPI 路由层（14 个 v1 业务路由模块 + WebSocket + SSE 工具）
│   │       ├── ws.py                      # 全局共享行情 WebSocket 网关
│   │       ├── sse_utils.py               # 流式 SSE 封装与异常兜底
│   │       └── v1/                        # market / intraday / short_term / research / global_macro / options / agents / evolution / mcp / tools / watchlist / ai / notify / system
│   └── tests/                             # 220+ 项自动化单元与端到端回归测试套件（32 个测试模块）
├── frontend/                              # React 19 + TypeScript + Vite 6 + Tailwind v4 + React Query 5 专业交易终端
│   ├── src/
│   │   ├── lib/                           # API/SSE/WS 客户端、格式化、作战计划实时评估、Lightweight Charts & ECharts 主题
│   │   ├── hooks/                         # 交易时段感知刷新、批量分时曲线、共享 WS、统一搜索与 ECharts 生命周期 Hook
│   │   ├── stores/                        # 8 个 Zustand 状态管理（实时行情/6套主题与自定义色/副驾驶/联动抽屉/速览/浮层栈/最近访问/Toast）
│   │   ├── types/                         # 强类型契约 (market / globalMacro / evolution)
│   │   ├── components/                    # 终端外壳、快捷盯盘窄栏、K 线工作区、盲测回放器、作战计划表、红线沙箱与业务组件
│   │   └── pages/                         # 10 个高内聚核心工作台（含 6 个复合 WorkspaceHub + 兼容历史 19 路由）
│   └── tests/                             # 基于 Playwright 的前端生产产物离线回归测试套件
├── desktop/                               # Tauri 2.x (Rust) 原生桌面客户端（当前正式支持 Windows x64，全量自包含、托盘常驻与子进程守护）
├── plugins/                               # 六大热插拔插件目录（内置 14 个开箱即用官方插件）
│   └── providers/ · indicators/ · strategies/ · notifiers/ · agents/ · tools/
├── integrations/magpie-plugin-alphapulse/ # Magpie 本地多模型网关生态协同插件
├── scripts/                               # 本地一键开发与桌面打包脚本 (dev / build-desktop / bundle-backend)
└── docker-compose.yml                     # 生产级双容器编排配置
```

---

## 2. 核心架构机制与工程约束

### 2.1 零付费多源数据路由、全球宏观双通道与自适应熔断 (`DataRouter`)
- **能力矩阵调度**：每个 `BaseDataProvider` 声明支持的 `DataCapability` 集合与静态优先级；`DataRouter` 按能力筛选可用源，结合实时成功率与平均延迟动态排序。
- **半开探针安全恢复**：`CircuitBreaker` 在连续失败达到阈值后进入 `OPEN` 冷却；冷却期满进入 `HALF_OPEN` 时仅放行单路探针，若探针因不支持该标的或协程取消而中断，自动调用 `release_half_open_probe()` 归还探针槽位，杜绝熔断器永久卡死。
- **国内多源异构互备 + `push2` 冷却守卫**：默认免密集成巨潮资讯官方证券目录直连（单请求覆盖沪深京全市场 6,200+ A 股，彻底替代高危翻页爬虫）、通达信二进制 TCP 协议（含 `0x000F` 除权除息桌面级仿射复权）、腾讯、新浪、东方财富、AkShare、BaoStock 以及沪深北交易所与中金所公开接口；配置同花顺「扶摇」免费 Key 后自动启用 v2 批量 K 线/全资产行情与六域 MCP 增强（触发日限额 `4001` 自动当日短融无感回退）。
- **全球宏观免代理直连优先 + 可选独立海外代理**：国内通道（东财数据中心/商务部社融/华尔街见闻日历/跨资产实时锚点）始终经 `shared_http_pool`（`trust_env=False`）直连；海外官方源（FRED / NY Fed / US Treasury / BIS / CFTC / OECD / IMF）经独立 `global_macro_http_pool` 严格优先无代理直连，仅在直连失败且用户显式配置了独立海外代理时才走代理回退（OECD 强制直连），绝不干扰国内行情通道。

### 2.2 全链路金融数据真实性与交易日历对齐
- **交易日历双锚点状态机（`TradingCalendar`）**：
  - `effective_data_trading_day()`：交易日 `09:25` 集合竞价定盘前返回上一交易日，`>=09:25` 返回当日，周末/法定节假日返回最近交易日；
  - `latest_completed_trading_day()`：交易日 `15:00` 收盘前返回上一交易日，防止盘中半日量价污染日线落湖或 T-1 份额对齐；
  - `effective_quote_datetime()`：盘中返回实时交易所时间戳，休市/盘后统一归口有效交易日 `15:00:00`，彻底消除周末拉取挂钟时间冒充行情时间的歧义。
- **分时 241 槽位、多板块量纲与日线连续性校准**：
  - 个股 `1m` 分时严格映射至 `09:30–11:30`（121 点）+ `13:01–15:00`（120 点）共 241 个标准槽位，剔除 `>15:00` 盘后结算脏行；
  - 科创板（`688`）分时、日 K 与逐笔自动完成股↔手校准，`>=15:05` 盘后固定价格交易显式标注 `后`；指数分时独立剥离股数 VWAP 均价线；
  - 日线同步内置「重叠窗口连续性自检（Overlap Continuity Guard）」与条数充足度校验，除权偏移 `> 0.15%` 自动全量幂等重拉，交易时段/盘后自动以实时快照融合当日最后一根 K 线。
- **单交易日信号隔离与防伪兑现**：
  - 盘中机会（`/intraday`）严格限定读取当前有效交易日信号，绝不跨日拉取旧归档伪算触发后涨幅；休市无当日实时归档时显式进入日终截面复盘模式；
  - 盘前作战图与板块联动历史回放均严格使用对应历史交易日真实收盘截面，杜绝拿今日实时价串位历史复盘。

### 2.3 本地分层存储与静默追赶同步
- **L1 内存热缓存 (`MemoryTTLCache`)**：支持 `stale-while-revalidate` 软过期读取与单飞锁，盘中高频接口亚秒级响应。
- **L2 分析型数据湖 (`MarketDataLake` · DuckDB + Parquet · 30 表)**：涵盖全市场复权日线与校验表、核心指数、日度估值横截面、市场宽度演进、资金流、宏观择时、18 大宽基 ETF 官方份额、竞价切片与 10s 微结构曲线、期权与中金所衍生品、全球宏观序列/CFTC COT/FedWatch 利率路径/全球财经日历、盘中板块与情绪分时轨、核心梯队 1m 归档、人气榜、涨停股性基因、全量龙虎榜历史/轨迹/动态画像/协同图谱、反事实候选特征与顺指数周期历史。`AutoLakeSyncService` 与后台水合器在启动、盘后与非交易时段静默断点续传补齐。
- **L3 异步业务库 (`DatabaseManager` · SQLite WAL / PostgreSQL · 31 表)**：持久化证券目录与细分概念映射、自选、模拟持仓、交割流水、每日作战计划清单与执行度、标的黑名单、复盘手记与快照、盘中信号及操作追踪、决策信号归因记录、资讯公告、AI 个股与宏观投委会研报、龙虎榜可编辑标签与活跃营业部统计、策略版本/进化提案/影子评估/审计日志及加密通知凭据。

### 2.4 统一工具网关、全工具感知 AI 与双向 MCP
- **单一事实源工具注册表 (`AlphaPulseToolRegistry`)**：内置 **61 项** 与 `plugins/tools/` **5 项**外置工具共 **66 项量化工具**一次定义，支持 `read_only`、`sandbox_simulate`、`propose_mutation` 三级权限声明与运行态耗时/单飞遥测，同时自动导出为：
  1. 右侧 AI 副驾驶（`Ctrl+J`）的 OpenAI Function Calling Schema（支持最多 6 轮 / 16 次并行工具调用、页面状态感知与不支持 `tools` 模型的预取注入双层降级）；
  2. 标准 HTTP MCP（`POST /api/v1/mcp/rpc`，兼容 `2024-11-05` / `2025-03-26`）与 Stdio MCP（`uv run alphapulse mcp-stdio`）三大原语（Tools / 12 项静态 Resources + 2 类动态 Resource Templates / 4 项投研 Prompts），外部 MCP 强制拦截 `propose_mutation` 变更提案类工具；
  3. Open REST Tool Gateway（`/api/v1/tools`、`/openai-schema`、`/pages`、`/{name}/invoke`、`/batch`）。
- **多智能体与双模 LLM 路由**：支持 LiteLLM 直连主流国内外模型与本地 Ollama，以及一键接入本地 Magpie 网关并实时热监听 `~/.alphapulse/llm.json`；提供个股 **7+N 节点多空对抗辩论**（动态并发挂载外置专家插件如财报审计官、全球宏观策略师）与独立的 **7 节点华尔街全球宏观 AI 投委会（Macro IC）**，全链路均具备无 LLM Key 时的确定性量化规则降级能力。

### 2.5 全球宏观、跨市场六层融合与短线微观联动架构
- **六层跨市场融合（`CrossMarketFusionEngine`）**：自上而下贯通 L1 全球宏观与跨境资金 → L2 国家队宽基 ETF → L3 期权与中金所机构衍生品 → L4 国内五维顶底周期与宽度 → L5 行业 RRG 轮动与风格剪刀差 → L6 短线游资情绪与微结构，结合 72h 全球高危日历、中金所交割日倒计时与持仓红黄灯公告形成 **事件风险护栏**，透明修正盘中总闸门 `GATE-01` 仓位上限。
- **盘中板块联动与盘后复盘（`SectorLinkageEngine` & `SentimentReplayEngine`）**：零新增全市场轮询压力下每 60s 采样板块强度与情绪分时轨，自动拆分同主线五类角色（情绪龙/容量中军/20cm 弹性/低位补涨/负反馈锚）执行分时共振与 5 大防诱多红灯诊断；盘后 `15:08` 自动固化核心梯队 1m 分时与涨停股性基因，支撑盘后卡位/共振复盘与一票一策三情景观察池。

### 2.6 全站跨模块协同双环自进化与龙虎榜五态席位动力学
- **L0/L1/L2 三层配置与策略注册中心（`RuntimeConfigCenter` & `PolicyRegistry`）**：将原先硬编码的 18 大宽基 ETF 目录、交易摩擦成本、黑天鹅预警阈值与 27 项调度任务收敛至 L1 运行时配置中心（`/api/v1/system/runtime-config` 支持热更新）；将量化与 AI 引擎可进化参数收敛为 **9 大强类型 Pydantic 策略域**（新增第 9 域 `screener.factor_weights` 多因子权重），支持按 **四大顺指数周期（带 ±3.5 迟滞防抖带）** 差异化配置，内嵌 L0 不可变物理红线与 Trust-Region 步长护栏、Git-like 不可变版本树与基于 `EventBus` 的发布/回滚热缓存失效。
- **跨模块联合进化中枢（`CrossModuleEvolutionHub`）与快慢双环（`EvolutionEngine`）**：
  - **快环（每日 `15:42`）**：T+1 回填 → 顺指数周期同步 → MWU 策略可靠度倍率更新与逆风保护性冷却 → Shadow 双轨影子赛马计分（深合并补丁）→ Canary 交易日观察期劣化自动回滚与热缓存同步；
  - **慢环（每日 `19:00`）**：Track A（扣减真实佣金/印花税/滑点成本的反事实重放与嵌套倍率高原检验）+ Track B（席位漂移与 AI 研报/错题 Text-Policy 演化，受 `daily_token_budget` 硬限额与历史驳回记忆约束）+ **Track C（跨模块联合假设）**：串联真实交割单/作战计划合规 → 反哺 `advisor.trade_plan`；串联 DuckDB 横截面因子 RankIC → 反哺 `screener.factor_weights`；串联龙虎榜席位漂移 → 反哺 `lhb.seat_dynamics`；串联 AI 多空双向 T+5 胜率 → 反哺 `ai.debate_policy` 5 角色权重；串联资讯 S/A 级催化与告警去重噪声比输出全域观测遥测。
  - 结合 `DecisionPostMortemEngine` 提供全引擎买卖点偏差归因与进化时机反滞后门控，并通过 `GET /api/v1/evolution/synergy-report` 向前端展示 8 大业务子系统闭环供血状态。
- **动态龙虎榜席位动力学（`LhbDynamicsEngine`）**：全量落湖买卖前五并构建跨日操作轨迹，对未上榜样本执行 **Censoring Bias 双轨隔离**；基于时间指数衰减与 **Dirichlet-Multinomial 经验贝叶斯收缩** 计算五态次日行为概率（`DUMP_OPEN` / `SELL_ON_STRENGTH` / `LOCK_HOLD` / `ADD_POSITION` / `INTRADAY_T0`），通过 **JS 散度** 监测风格漂移、通过 **PMI** 挖掘协同马甲军团与毒药同车组合，直接反哺盘中策略置信度、复盘观察池与买前风控体检。

### 2.7 安全防线与桌面端生命周期守护
- **SSRF 出站校验 (`net_guard.py`)**：对所有自定义通知 Webhook、第三方反代地址与网关探测执行协议、DNS 解析与私网/回环/云元数据网段拦截。
- **凭据加密与鉴权边界**：敏感凭据（API Key、Webhook Secret、海外宏观代理与 FRED Key）经 `SecretCipher`（AES-256-GCM）落库，接口回传恒定掩码且编辑保留原密文、日志自动脱敏；配置 `ALPHAPULSE_EXTERNAL_API_KEY` 后，系统自动对工具网关、MCP、插件、备份、数据源、AI 配置、通知自动化、持仓/作战计划/自选/复盘、全球宏观写接口及自进化全路由启用常量时间比对鉴权；静态 SPA 托管严格校验 `Path.resolve().is_relative_to()` 阻断路径穿越。
- **桌面端优雅停机与自包含运行**：Tauri 2.x 客户端支持全量内置独立 Python 3.12 运行时（安装期预解压、零外部 Python 依赖）与系统托盘常驻，彻底退出前先调用 `POST /api/v1/system/shutdown-prepare` 完成数据库 `CHECKPOINT` 刷盘再回收托管子进程。
