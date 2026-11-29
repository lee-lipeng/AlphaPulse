# AlphaPulse 实盘审查纠偏与盘中实战策略工程规范 (v2.2 实施基准)

> **文档定位**：面向后续 AI 研发智能体与开发者的可直接执行工程实施规范（v2.2）  
> **前置基线**：[SRS.md](SRS.md) · [HLD.md](HLD.md) · [OPTIMIZATION_ROADMAP.md](OPTIMIZATION_ROADMAP.md) · [ROADMAP_V2.md](ROADMAP_V2.md) · [UI_OPTIMIZATION_PLAN_V2.md](UI_OPTIMIZATION_PLAN_V2.md)  
> **审查基准日期**：2026-11-27（基于 v2.1 已落地代码库 + 周五早盘连续竞价实盘运行库 `data/alphapulse.db` 穿透核查）  
> **最新演进提示（2026-11-27 晚）**：本 v2.2 盘中策略功能已完成首轮实现；后续基于前端浏览器实操巡检的 **多主题 UI 视觉升级、数据精度热修、专业指标库与卖点决策系统（v3.0）** 请以 **[ROADMAP_V3_UI_AND_TRADING_SPEC.md](ROADMAP_V3_UI_AND_TRADING_SPEC.md)** 为最新执行基准。  
> **核心目标**：
> 1. 彻底修复 v2.1 实盘运行中暴露的 **8 项数据口径错位、伪造回退与样本偏差缺陷（`FIX-01 ~ FIX-08`）**；
> 2. 在**零新增外部轮询压力、100% 零付费数据源**前提下，基于内存环形缓冲区与实时 `VWAP` 构建面向 A 股 `T+1` 制度的 **盘中大盘环境总闸门 + 7 大高胜率盘中实时策略矩阵（`RING-01`、`GATE-01`、`STRAT-01 ~ STRAT-07`）**；
> 3. 补齐 **细分概念共振五维图谱、行业宽度热力与 RRG 轮动四象限、08:45 盘前作战图与动态风控闭环（`OPT-23 ~ OPT-26`）**。

---

## 0. 面向执行 AI 的全局约束与架构红线（必读）

在编写任何后端或前端代码前，必须严格遵守以下五项工程约束：

1. **Zero-Fake 零伪造数据红线**：
   - 严禁用盘中累计成交额或量比乘固定系数来估算 `09:25` 集合竞价成交额/竞价量比；
   - 严禁用 `pct_chg - open_pct` 冒充 1m/3m/5m 盘中涨速并反复刷新为当前时间戳；
   - 严禁将 T-1 交易所官方 ETF 份额与盘中估算份额混写入同一历史序列；
   - 当上游接口冷却、非目标交易时段或缺少定格切片时，必须明确返回 `data_status: "live" | "cached" | "partial" | "delayed" | "unavailable"`、`as_of` 与 `status_note`，前端如实渲染状态徽记或空态。
2. **零付费数据源与防封禁红线**：
   - 所有盘中策略与异动计算**禁止对 5300+ 只股票逐只循环发起外部 HTTP 分钟线请求**；
   - 全市场级别盘中指标必须优先复用 `MarketUniverseEngine` 每 20~30s 刷新的单次全市场快照及其**内存环形队列（Ring Buffer）**，仅对策略初筛入围的少量候选标的（通常 `≤ 30` 只）按需调用 `DataRouter.fetch_period_bars()`（优先 `TdxNativeProvider` `7709` 异步直连，备源腾讯/新浪/东财）做精细分时确认。
3. **合规与 Local-First 边界**：
   - 所有买点信号、做 T 提示、止损预警与持仓体检均为**本地辅助决策工具**，绝不接入任何券商自动下单接口。
4. **代码架构与模块拆分约束**：
   - 严禁继续向 `backend/app/engines/short_term.py`（已超 2200 行）堆砌新策略代码；
   - 盘中环境总闸门与 7 大盘中实时策略统一新建独立引擎 `backend/app/engines/intraday_strategy.py`（注册至 `backend/app/container.py`），路由挂载于新建 `backend/app/api/v1/intraday.py`（前缀 `/api/v1/intraday`）。
5. **前端视觉与交互一致性约束**：
   - 严格沿用 `frontend/src/components/ui/primitives.tsx` 原语（`PageHeader`、`Panel`、`Segmented`、`Select`、`Button`、`DataState`、`SortableTh`、`QuickSymActions`、`MicroBar`）与 `frontend/src/lib/chartTheme.ts`（`useEChart`）；
   - 严禁硬编码十六进制颜色，严格遵循 A 股语义色变量（红涨 `--color-up`、绿跌 `--color-down`、强调 `--color-accent`、警告 `--color-warn`、危险 `--color-danger`）；所有异步请求支持 `AbortSignal` 与 `useRefreshPolicy` 交易时段感知刷新。

---

## 1. 迭代任务总览与推荐开发顺序

建议后续 AI 按 **Phase 1 → Phase 2 → Phase 3 → Phase 4** 顺序分步实施并逐阶段通过自动化校验：

| 阶段 | 任务编号 | 模块归属 | 核心交付内容 |
| :--- | :---: | :--- | :--- |
| **Phase 1：实盘口径与脏数据热修** | `FIX-01 ~ FIX-08` | 后端核心引擎 + `TechnicalPage` / `ScreenerPage` | 修复竞价开盘后失真、异动无时间窗、涨跌停字段错位与 ST 混入、`last_trading_day` 盘前串位、巨潮旧公告 Bug、新闻“同花顺”误匹配、期指交割日与 ETF 份额混算、盘中筹码隐藏及回测字母序截断 |
| **Phase 2：全市场微结构底座与总闸门** | `RING-01` + `GATE-01` | `universe.py`, `intraday_strategy.py` | 落地 20 帧全市场快照内存环形缓冲区、全市场毫秒级实时 `VWAP` 偏离度计算、盘中大盘环境「红绿灯总闸门」状态机 |
| **Phase 3：七大 A 股盘中实战策略矩阵** | `STRAT-01 ~ STRAT-07` | `intraday_strategy.py`, `api/v1/intraday.py`, `IntradayStrategyPage.tsx` | 落地主线一字联动 20cm/中军套利、真竞价弱转强开盘确认、分时 `VWAP` 首次缩量回踩、首阴反包点火、14:30 尾盘先手、打板封单质量与防炸雷达、持仓做 T 降本辅助 |
| **Phase 4：全局题材共振与盘前风控闭环** | `OPT-23 ~ OPT-26` | `short_term.py`, `trend_sides.py`, `automation.py`, 前端对应工作台 | 细分概念五维共振作战图、30+ 行业宽度热力与 RRG 四象限图、08:45–09:25 盘前作战图（含昨观察池实时兑现追踪）、盘中动态预警与连亏冷静熔断 |

---

## 2. Phase 1：实盘运行暴露的 8 项缺陷精确修复规范（`FIX-01 ~ FIX-08`）

### FIX-01 集合竞价引擎竞价期漏标、开盘后伪造竞价额与“假弱转强”修复

- **缺陷定位**：`backend/app/engines/short_term.py` 第 `178–264` 行 `get_auction_signals()`、`backend/app/engines/automation.py`、`backend/app/storage/lake.py`。
- **实盘问题根因**：
  1. `09:15–09:24` 未撮合阶段快照中 `q.amount == 0`，代码按 `q.amount` 降序截取前 260 只导致随机漏掉真实竞价异动股；
  2. `09:30` 连续竞价开盘后，`q.amount` 变为盘中累计成交额，无扶摇 Key 或单票回退分支执行 `auction_ratio_prev = min(25.0, max(0.2, vol_ratio * 1.6))` 与 `auction_amount = q.amount * min(0.18, ...)`，用盘中成交伪造竞价指标；
  3. `"弱转强爆量"` 仅判断 `open_pct >= 1.5 and auction_ratio_prev >= 4.0`，未核验昨日是否真分歧/弱势，将一字涨停加速板误判为弱转强；
  4. `_trial_auction_cache` 仅驻留内存且依赖用户恰好在 `09:15–09:19` 打开页面轮询，否则 `phase2_delta` 全天为 `0.0`。
- **精确修复方案**：
  1. **DuckDB 新增竞价定格表 `auction_ticks`**（在 `lake.py` `initialize()` 中创建）：
     ```sql
     CREATE TABLE IF NOT EXISTS auction_ticks (
         symbol         VARCHAR NOT NULL,
         trade_date     DATE    NOT NULL,
         phase          VARCHAR NOT NULL, -- '0919_trial' | '0920_locked' | '0925_final'
         tick_time      VARCHAR NOT NULL,
         price          DOUBLE  NOT NULL,
         prev_close     DOUBLE  NOT NULL,
         open_pct       DOUBLE  NOT NULL,
         matched_vol    DOUBLE  DEFAULT 0.0,
         matched_amount DOUBLE  DEFAULT 0.0,
         bid1_vol       DOUBLE  DEFAULT 0.0,
         ask1_vol       DOUBLE  DEFAULT 0.0,
         PRIMARY KEY (symbol, trade_date, phase)
     );
     ```
  2. **后台三时点自动定格（`automation.py`）**：
     - 交易日 `09:19:50`（定格可撤单末帧 `0919_trial`）、`09:20:08`（定格不可撤单首帧 `0920_locked`，识别撤单诱多差额）、`09:25:05`（定格集合竞价真实撮合成交 `0925_final`——注意：**在 `09:25:05–09:29:55` 窗口内，全市场快照中的 `q.amount` 与 `q.volume` 即为 100% 精确的早盘集合竞价最终成交额与成交量**，一次性落库 5300+ 只股票零额外请求）。
  3. **分时段查询口径隔离**：
     - `09:15–09:24:59`：候选池取「昨日涨停/炸板/跌停池 + 自选/持仓股 + 近 5 日成交活跃前 300 股」，按 `abs(ref_price - prev_close) / prev_close` 与 `max(bid1_vol, ask1_vol) * ref_price` 排序；
     - `09:25:00` 之后：优先读取 DuckDB 当日 `0925_final`（及 `0919_trial` 计算真实 `phase2_delta = open_pct_0925 - open_pct_0919`）与扶摇竞价工具；若当日未捕获 `0925_final`（如用户在 `10:30` 首次启动程序）且无扶摇数据，仅展示精确开盘幅度 `open_pct = (q.open - q.prev_close) / q.prev_close * 100`，将 `auction_amount` 与 `auction_ratio_prev` 置为 `None` 并标记 `data_status="partial"`，**彻底删除乘 `0.18` / `1.6` 的估算公式**。
  4. **校准竞价信号分类**：
     - `真·弱转强抢筹`：昨日属于「炸板池 / 涨停开板 `>= 2` 次烂板 / 上影线 `(high - close) / prev_close >= 4%` / 前期连板昨日断板首阴（未跌停）」，且今日 `1.0% <= open_pct <= 7.0%`、真实 `09:25` 竞价成交额占昨日全天成交额 `>= 5.5%`、`phase2_delta >= -0.5%`；
     - `一字/巨量加速`：昨日硬板涨停（封死无烂板），今日 `open_pct >= 7.5%` 或买一封单锁死；
     - `09:20诱多撤单警示`：`0919_trial` 涨幅 `>= 5%`，而 `0920_locked` 瞬间回落超过 `-3.0%`；
     - `核按钮抢跑`：昨日涨停或高标，今日 `open_pct <= -5.0%` 且卖一压单巨大。

---

### FIX-02 盘中异动雷达引入滑动窗口涨速与首触去重

- **缺陷定位**：`backend/app/engines/short_term.py` 第 `390–462` 行 `get_anomaly_and_capital_flow()`。
- **精确修复方案**：
  1. 接入 Phase 2 `MarketUniverseEngine` 的 **20 帧内存环形队列（Ring Buffer）**，直接读取每只股票真实的 `ret_1m`、`ret_3m`、`ret_5m`（相对 1/3/5 分钟前快照帧的价格涨跌幅）与 `amt_3m`（近 3 分钟新增成交额）；
  2. **重构异动判定条件**：
     - `火箭发射`：`ret_3m >= 3.0%`（主板）或 `>= 4.5%`（双创/北交），且近 3 分钟成交额相对该股日内 3 分钟均量放大 `>= 2.5` 倍（水下 `-4%` 直线拉升至 `+0.5%` 同样可精准捕获）；
     - `快速反弹`：日内低点回升幅度 `>= 3.5%` 且 `ret_3m >= 2.2%`、最新价站回分时 `VWAP`；
     - `高台跳水`：`ret_3m <= -3.0%` 或自日内高点 5 分钟内回撤 `>= 4.5%`；
     - `封板先兆 / 大笔封单`：距涨停价 `<= 1.2%` 且 `ret_1m >= 1.5%`；
     - `封单骤减预警`：已涨停标的 1 分钟内 `bid1_vol` 衰减 `>= 45%`；
  3. **真实首触时间戳与冷却去重**：维护内存字典 `_anomaly_events[(trade_date, symbol, event_type)] -> first_triggered_at`，同一标的同一异动类型 10 分钟冷却期内**保留首次触发时间戳**，严禁每次轮询覆盖为 `now_str`；
  4. **分时段动态成交额门槛**：`09:30–09:45` 门槛设为 `2500 万`、`09:45–10:30` 设为 `5000 万`、`10:30` 后设为 `9000 万`（或按当日全市场成交额前 35% 分位数动态取值），消除早盘黄金 15 分钟盲区。

---

### FIX-03 涨跌停四池与连板梯队字段错位、换手/偏离缺失、ST 混入及晋级率口径修复

- **缺陷定位**：`backend/app/engines/short_term.py` 第 `640–830` 行、`backend/app/providers/builtin/eastmoney.py` `fetch_four_pools_fast()`。
- **实盘库脏数据证据**：
  - `limit_up_daily_records` 中今日涨停股 `turnover_rate` 全为 `0.0`，多数连板股 `dev_10d_pct` 为 `null`；
  - 炸板池与跌停池 `theme` 字段被误写入 `"开板1次"` 与 `"首封 09:39"`；
  - 连板梯队未隔离 ST 股（首板/连板混入大量 `*ST`），且因分子分母口径不一致出现 `3连板 26家 / 昨基数 25家 → 晋级率 100%`；若中间某交易日未启动程序，次日昨涨停溢价与晋级率断档。
- **精确修复方案**：
  1. **字段归位与快照补齐**：
     - 修正 `eastmoney.py` 炸板池（`getTopicZBPool`）与跌停池（`getTopicDTPool`）字段映射：开板次数写入 `broken_count`，首封时间写入 `first_seal_time`，`theme` 字段取东财 `hybk`（行业板块）或回查 SQLite `Security.industry`，绝不填入状态描述文本；
     - 四池组装及写入 `limit_up_daily_records` 前，统一与 `universe_engine.get_snapshot()` 按 `symbol` 对齐，回填缺失的 `turnover_rate`、`amount`、`circ_mv`、`price`。
  2. **连板股监管偏离值 100% 覆盖**：
     - 对所有 `continuous_boards >= 2` 的标的，先调用 `lake.get_daily_bars_batch(symbols, limit_per_symbol=40)`；若某标的本地日 K 不足 12 根，并发调用 `market_sync.ensure_daily_bars()` 补齐后再计算 `dev_10d_pct` / `dev_30d_pct`，消除 `null` 空洞。
  3. **默认隔离 ST 股与严格集合交集晋级率**：
     - `get_sentiment_and_ladder()` 增加参数 `exclude_st: bool = True`（默认剔除 `ST/*ST` 股进入主板/双创连板天梯与 `max_continuous_board`，单独统计 `st_limit_up_count` 备查）；
     - $k \to k+1$ 晋级率严格按同口径集合计算：分母 `prev_k_set` 为上一交易日非 ST 且 `continuous_boards == k` 的代码集合，分子为 `today_k1_set & prev_k_set`（或同口径 `len(today_k1_set) / len(prev_k_set)` 且核验连板递增连续性），从数学上杜绝分子大于分母；
     - **缺日自动回补**：启动或首次调用情绪引擎时，检查 SQLite `limit_up_daily_records` 是否存在 `latest_completed_trading_day` 记录；若缺失（例如周四未开软件、周五启动），自动调用 `eastmoney.fetch_four_pools_fast(prev_trade_str)` 或基于 DuckDB 日线回补昨日涨停池记录。

---

### FIX-04 交易日历盘前口径串位（`last_trading_day`）导致复盘归档误覆盖修复

- **缺陷定位**：`backend/app/core/calendar.py` 第 `81–88` 行 `last_trading_day()`、`backend/app/engines/short_term.py` `get_daily_review()`。
- **实盘库证据**：`daily_review_snapshots` 中 `2026-11-25` 的快照实为早盘 `09:08:34`（`pre_market`）生成，将 `11-24` 的收盘行情错存为 `11-25` 归档。
- **精确修复方案**：
  1. 在 `TradingCalendar` 中明确拆分三个语义方法：
     - `last_trading_day(d)`：保留纯日期级“不晚于 `d` 的交易日”；
     - `effective_data_trading_day(now=None) -> date`：若当前为交易日且北京时间 `< 09:25:00`，返回**上一交易日**；`>= 09:25:00` 返回今日（供实时涨跌停四池、盘前默认看板使用）；
     - `latest_completed_trading_day(now=None) -> date`：若当前为交易日且北京时间 `< 15:00:00`，返回**上一交易日**；`>= 15:00:00` 返回今日（供盘后复盘默认日期、T-1 官方份额对齐使用）。
  2. **复盘快照写保护**：`get_daily_review()` 在未传 `trade_date` 时：
     - 若处于 `09:30–15:00` 盘中，允许返回今日实时预览（标记 `is_intraday_preview: true`），但**禁止写入/覆盖 `daily_review_snapshots` 正式表**；
     - 仅当 `now >= 15:05`（针对今日）或回填已收盘历史交易日时，才持久化写入 `daily_review_snapshots`。

---

### FIX-05 巨潮资讯 CNINFO 公告排雷 `searchkey` 全文检索旧公告 Bug 修复

- **缺陷定位**：`backend/app/engines/risk_radar.py` 第 `154–169` 行 `fetch_recent_announcements()`。
- **实盘库证据**：传 `"stock": "", "searchkey": code` 触发了巨潮全文相关度检索而非按证券代码时间倒序查询，导致 `688981.SH` 与 `002148.SZ` 返回 8~9 月旧公告而漏掉最新公告。
- **精确修复方案**：
  1. 新增巨潮官方代码映射缓存 `_ensure_cninfo_org_map()`：首次请求拉取 `http://www.cninfo.com.cn/new/data/szse_stock.json`（含沪深京全量 A 股 `code -> orgId`），缓存至本地 `data/cninfo_org_map.json`（TTL 7 天）；
  2. 命中 `org_id` 时，请求表单严格设置为：
     - `"stock": f"{code},{org_id}"`
     - `"searchkey": ""`
     - `"column": "sse"`（沪市）/ `"szse"`（深市）/ `"third"`（北交所）
     - `"sortName": "time"`, `"sortType": "desc"`；
  3. **新增东财个股最新公告免密备源**：当巨潮超时或未命中 `org_id` 时，请求 `https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=20&page_index=1&ann_type=A&stock_list={code}`，解析 `data.list`（天然按 `notice_date` 最新倒序），再统一经过 `classify_announcement_title()` 分类入库，并清理 SQLite 中因旧逻辑混入的乱序缓存。

---

### FIX-06 新闻催化引擎误将数据源名称（“同花顺/东方财富”）关联为个股催化修复

- **缺陷定位**：`backend/app/engines/news_catalyst.py` 第 `220–265` 行实体链接逻辑。
- **实盘库证据**：所有【同花顺扶摇飙升异动】快讯因包含“同花顺”前缀，全部被关联至 `300033.SZ`（同花顺），且 `themes_json` 为空数组 `[]`。
- **精确修复方案**：
  1. **剥离渠道归属前缀**：在进行证券简称匹配前，先用正则剔除标题与正文开头的来源头（如 `^【[^】]*(同花顺|扶摇|财联社|东方财富|金十|新浪|证券时报)[^】]*】` 及 `^(同花顺|东方财富|财联社|新浪财经)(扶摇)?(实时人气监测|飙升监测|电报|快讯)[：:\s]*`）；
  2. **平台同名证券消歧守卫**：对简称与财经媒体/终端重名的标的（`300033.SZ 同花顺`、`300059.SZ 东方财富`、`601519.SH 大智慧`、`300803.SZ 指南针`、`688318.SH 财富趋势`），仅当文本中紧邻出现其证券代码（如 `300033`）或明确公司主体语境（如 `同花顺公告`、`同花顺涨停`、`同花顺发布`）时才建立关联；
  3. **题材反向补全**：当快讯已提取出 `symbols` 而关键词未直接命中 `themes` 时，自动查询命中标的所属行业与核心概念标签填入 `themes_json`。

---

### FIX-07 期指精确交割日年化基差、沪深 300 真实历史 PE、ETF 份额口径隔离与股东字段修复

- **缺陷定位**：`backend/app/engines/macro_timing.py`（第 `121`、`307` 行）、`backend/app/engines/etf_national.py`（第 `480–486`、`681–705` 行）。
- **精确修复方案**：
  1. **中金所期指精确交割日计算（`macro_timing.py`）**：
     - 实现 `_days_to_cffex_settlement(today: date) -> tuple[date, int]`：计算当月第三个周五（若遇法定休市顺延至下一交易日）；若 `today > settle_date`，自动取下月第三个周五；
     - 年化基差率按 `basis_pct * (365.0 / max(2, remaining_days))` 计算，且当 `remaining_days <= 2` 时标注 `"交割周移仓窗口"`，消除固定除以 `18.0` 导致的交割周严重失真。
  2. **全球跨市场锚点补全与真实历史 ERP 分位（`macro_timing.py`）**：
     - 补齐新浪/腾讯免密外盘代码：富时中国 A50 期货（`hf_CHA50CFD`）、纳斯达克中国金龙指数（`gb_hxc` / 东财 `100.HXC`）、费城半导体（`gb_sox` / `100.SOX`）、COMEX 黄金（`hf_GC`）、WTI 原油（`hf_CL`）、LME 铜（`hf_CAD`）；
     - 废除 `est_hs300_eps = 312.0` 硬编码，改为通过 `ak.stock_index_pe_lg(symbol="沪深300")`（或中证指数公开估值序列）同步近 5 年真实滚动 `PE_TTM` 缓存至 DuckDB `macro_market_daily`，精确计算 5 年 ERP 分位。
  3. **ETF 官方份额与盘中估算严格隔离（`etf_national.py`）**：
     - `etf_share_daily` **仅允许写入上交所/深交所披露的 T-1 官方真实份额**（`shares` 单位统一为万份/份，严禁用盘中东财 `f38` 或 `total_mv / price` 写入 `today_dt` 覆盖或追加进历史序列），前端明确展示份额截止日 `shares_as_of`（如上一交易日）。
  4. **国家队十大流通股东列名修正与范围扩展（`etf_national.py`）**：
     - 修正 `stock_gdfx_free_top_10_em` 变动字段解析：依次读取 `r.get("增减(股)") or r.get("变动股数") or r.get("增减")` 与 `r.get("变动比例")`，消除 `"减持"` 却显示 `"变动股数: 不变"` 的矛盾；
     - 扫描池从硬编码 12 只扩展为「核心权重池 + 用户当前自选股 `watchlist_items` + 本地持仓股 `portfolio_positions`」后台增量扫描。

---

### FIX-08 个股页盘中筹码隐藏、ETF 自选名称缺失、左右侧漏算估值权重及选股回测样本偏差修复

- **缺陷定位**：`frontend/src/pages/TechnicalPage.tsx`（第 `594–670` 行）、`backend/app/engines/universe.py`、`backend/app/engines/trend_sides.py`（第 `225–365` 行）、`backend/app/engines/screener.py`（第 `510–535` 行）。
- **精确修复方案**：
  1. **`TechnicalPage.tsx` 盘口与筹码并存展示 + 涨停封单微观指标 + 多周期共振条**：
     - 取消“五档盘口存在时隐藏平均成本与 90% 筹码主峰”的互斥分支，五档盘口置于独立侧栏或折叠条，底部/侧边始终保留 `获利盘比例`、`平均成本`、`90%集中度与筹码主峰`；
     - 当个股处于涨停价（`price >= up_limit`）且 `bid1_vol > 0` 时，自动高亮展示 **封单金额、封成比（`seal_amount / amount`）、封流比（`seal_amount / circ_mv`）**；
     - 图表顶部新增 **「多周期共振状态条」**（单接口并发或轻量汇总展示：`周线趋势` / `日线结构` / `60m MACD` / `15m 动能` / `分时相对 VWAP 位置`）。
  2. **场内 ETF 目录入库与自选名称兜底（`universe.py` + `watchlist` API）**：
     - `sync_security_directory()` 除同步全量 A 股外，同步写入主流场内 ETF 目录（至少包含 `BROAD_ETF_CATALOG` 及沪深常见行业/宽基 ETF，`board="etf"`）；新增自选股若 `Security` 表未命中名称，实时调用 `router.fetch_spot_quotes([symbol])` 回填真实中文简称，防止出现 `name = "588080.SH"`。
  3. **`trend_sides.py` 指标修正**：
     - 将 `rsi14` 改为真实调用 `TechnicalEngine._calc_rsi(closes, 14)`（不再复用 `rsi12`）；
     - 将已计算的 `val_score`（估值安全垫）正式纳入 `raw_left` 加权公式：`0.24 * dd_score + 0.20 * rsi_left + 0.18 * boll_left + 0.20 * support_score + 0.18 * val_score`。
  4. **`screener.py` 批量提速与分层无偏回测**：
     - `ScreenerPage.tsx` 默认或记忆用户上次选择的股票池范围；后端 `"lake"` 模式改为单次调用 `lake.get_daily_bars_batch()` + 复用 `universe_engine.get_snapshot()` 内存快照，将全市场扫描耗时压至 `≤ 2.5s`；
     - **彻底移除 `valid_bar_bundles[:160]` 按代码升序截断**：按「沪主板 / 深主板 / 创业板 `300` / 科创板 `688`」真实占比分层抽样（≥ 600 只或直接基于 Polars/NumPy 对全量成熟标的向量化回测），消除只测深市 `000xxx` 老股票的样本选择偏差。

---

## 3. Phase 2：全市场微结构内存底座与盘中总闸门（`RING-01` & `GATE-01`）

### RING-01 `MarketUniverseEngine` 20 帧内存环形队列与毫秒级全市场 `VWAP`

- **设计目标**：在**不增加任何一次额外外部请求**的前提下，为全市场 5300+ 只股票提供实时分时均价线（`VWAP`）、1m/3m/5m 涨速、3m 爆量倍数、日内回撤与涨停封单变化率。
- **实现位置**：`backend/app/engines/universe.py`。
- **核心数据结构与算法**：
  1. 在 `MarketUniverseEngine` 初始化 `self._ring_buffer: deque[SnapshotFrame] = deque(maxlen=24)`（每 20~30s 刷新全市场快照时压入一帧，覆盖最近约 8~10 分钟滑动窗口，单帧紧凑字典/NumPy 数组内存占用 `< 600KB`，24 帧总内存 `< 15MB`）；同时维护当日日内统计字典 `self._intraday_stats[trade_date][symbol]`（记录 `above_vwap_ticks`、`total_ticks`、`first_seal_ts`、`broken_count`、`peak_seal_amount`）。
  2. **实时精确分时均价线（`VWAP`）公式**（需注意各数据源 `volume` 单位已在 `QuoteSnapshot` 统一为“股”，`amount` 统一为“元”）：
     $$\text{VWAP}_{i,t} = \begin{cases} \dfrac{\text{Amount}_{i,t}}{\text{Volume}_{i,t}}, & \text{Volume}_{i,t} > 0 \\[6pt] \text{Price}_{i,t}, & \text{Volume}_{i,t} = 0 \end{cases}$$
     > **单位强校验守卫**：若计算所得 `VWAP` 与 `[low * 0.98, high * 1.02]` 偏离超过 10 倍（如个别源 `volume` 为“手”未乘 100），自动检验 `(amount / (volume * 100))` 是否落在当日 `[low, high]` 区间内并自适应校准，确保 `VWAP` 100% 落在当日真实最高最低价区间内！
  3. **对外暴露向量化微结构查询接口 `universe_engine.get_microstructure_map() -> dict[str, StockMicroMetrics]`**，包含字段：
     - `vwap: float`（实时分时均价）
     - `dist_vwap_pct: float`（`(price - vwap) / vwap * 100`，当前偏离均价线百分比）
     - `above_vwap_ratio: float`（当日开盘以来采样点位于 `VWAP * 0.998` 上方的时长占比 `0.0 ~ 1.0`）
     - `ret_1m: float`、`ret_3m: float`、`ret_5m: float`（相对 60s / 180s / 300s 前最近一帧的价格涨跌幅）
     - `amt_3m: float`（近 3 分钟成交额增量）与 `vol_burst_3m: float`（近 3 分钟成交速率相对该股当日已开盘时段平均每 3 分钟成交额的倍数）
     - `drawdown_from_high_pct: float`（`(price - high) / high * 100`，日内冲高回落幅度）
     - `rebound_from_low_pct: float`（`(price - low) / low * 100`，日内探底回升幅度）
     - `is_at_limit_up: bool`、`seal_amount: float`、`seal_to_amount_pct: float`（封成比）、`seal_to_circ_pct: float`（封流比）、`seal_delta_1m_pct: float`（近 1 分钟买一封单变化率）。

---

### GATE-01 盘中大盘环境「红绿灯总闸门（Intraday Regime Gate）」

- **实现位置**：`backend/app/engines/intraday_strategy.py` `IntradayRegimeGate`。
- **核心作用**：A 股策略失效的头号原因是**逆大盘情绪周期强行开仓**。总闸门综合 5 项实时客观指标计算 `gate_score (0 ~ 100)`，自动切换全站盘中策略许可模式：
  1. **五维合成输入**：
     - 短线情绪得分 `sentiment_score`（权重 `30%`）；
     - 实时炸板率惩罚：`broken_rate = broken_cnt / max(1, zt_cnt + broken_cnt)`（`< 22%` 加分，`25%~35%` 中性，`> 38%` 重度扣分，权重 `25%`）；
     - 黄白线与赚钱效应广度：全市场上涨家数占比 `up_ratio` 与中位数涨幅 `median_pct`（权重 `20%`）；
     - 期指盘中基差风向：`IM`（中证1000）与 `IF`（沪深300）实时贴水是否较早盘急剧走阔（权重 `15%`）；
     - 动态量能预期比：预计全天成交额相对近 5 日均量增减 `vs_ma5_pct`（权重 `10%`）。
  2. **三档状态机与策略联动规则**：
     - 🟢 **`OFFENSIVE`（主升进攻局，`gate_score >= 62` 且 `broken_rate < 28%`）**：开放全部 7 套盘中策略，建议单笔仓位上限 `20%~25%`；
     - 🟡 **`STRUCTURAL_DIVERGENCE`（结构分歧局，`38 <= gate_score < 62` 或 `broken_rate >= 28%` 且主线涨停集中）**：**自动屏蔽普通后排追涨，标黄警示打板风险**，主推 `STRAT-01 主线套利（20cm/容量中军）`、`STRAT-03 分时 VWAP 首踩低吸`、`STRAT-05 14:30 尾盘先手` 与 `STRAT-07 持仓做T`，建议总仓位控制在 `≤ 50%`；
     - 🔴 **`DEFENSIVE_FREEZE`（退潮防守局，`gate_score < 38` 或 `limit_down_count >= 20` 或 `broken_rate >= 45%`）**：**自动折叠/禁用除 `STRAT-07 倒T减仓` 外的开新仓信号**，置顶持仓破位防守预警，提示空仓或极轻仓观望。

---

## 4. Phase 3：七大 A 股盘中实战策略矩阵详细规格（`STRAT-01 ~ STRAT-07`）

> **实现位置**：`backend/app/engines/intraday_strategy.py` `IntradayStrategyEngine`  
> **通用前置排雷过滤（适用于所有买入型策略 `STRAT-01 ~ STRAT-06`）**：
> - 自动剔除 `is_st == True`、停牌股、`RiskRadarEngine` 排雷红灯标的（立案/退市警示/面值 `< 1.5` 元/近期巨额减持）；
> - 自动剔除追高危险区：除打板策略 `STRAT-06` 外，普通低吸/半路策略一律要求当前偏离分时均价线 **`dist_vwap_pct <= +3.8%`**（严防在远离均价线脉冲尖顶处接盘）。

---

### STRAT-01 主线龙头锁死 → 换手卡位 / 20cm 弹性 / 容量中军联动套利

- **实战场景**：解决如 `2026-11-27` 早盘「华为昇腾/算力租赁」前排 `常山北明`、`证通电子` 竞价一字顶死买不到、追后排杂毛首板又易遭遇炸板大面的核心痛点。
- **适用时段**：`09:25 – 11:30` 及 `13:00 – 14:15`（许可模式：`OFFENSIVE`、`STRUCTURAL_DIVERGENCE`）。
- **量化筛选两步法**：
  1. **Step 1 自动锁定当日最强进攻主线题材（Top 1~3 Themes）**：
     - 同一细分题材/概念下，当前已涨停家数 `>= 3` 家（早盘 `09:40` 前 `>= 2` 家），且至少存在 1 只前排龙头满足：`first_seal_time <= "09:35:00"` 且 `seal_amount >= 1.5亿`（或连板数 `>= 2` 且封成比 `>= 35%`）。
  2. **Step 2 在该主线内自动分层筛选三类未涨停高胜率套利标的**：
     - **A 类【前排换手卡位晋级】**：同题材昨日涨停股，今日高开 `2.0% ~ 7.0%`，当前涨幅 `4.0% ~ 8.8%`，`price >= vwap`，换手充分且 `ret_3m >= 1.2%`；
     - **B 类【20cm 双创弹性套利】**：同题材创业板（`300`）/ 科创板（`688`）标的，总市值 `40亿 ~ 600亿`，近 20 日 `RPS20 >= 75`，当前涨幅 `3.0% ~ 11.5%`（主板龙头 10% 封死时 20cm 具备充足补涨空间），`price >= vwap`、`-0.5% <= dist_vwap_pct <= +3.5%` 且 `vol_burst_3m >= 1.6`；
     - **C 类【百亿容量趋势中军低吸】**：同题材流通市值 `>= 150亿` 且近 5 日日均成交额 `>= 15亿`（或当日预计成交 `>= 20亿`）的核心大票，日线站上 `MA20`，当前涨幅 `1.0% ~ 6.5%`，回踩分时均价线附近 `abs(dist_vwap_pct) <= 1.2%` 承接稳健（`above_vwap_ratio >= 0.70`）。
- **输出风控锚点**：展示关联锚定龙头名称及封单额（一旦锚定龙头炸板，该联动信号立即降级失效）；硬止损位设为 `min(当日分时低点, VWAP * 0.982)`。

---

### STRAT-02 早盘 `09:25–09:45`「真·竞价弱转强」开盘承接确认策略

- **实战场景**：过滤“竞价虚高诱多、开盘直线下杀核按钮”的假弱转强，只做昨日真分歧、今早竞价超预期且经开盘前 5~15 分钟真金白银承接确认的标的。
- **适用时段**：`09:25 – 09:50`（`09:25–09:30` 为「竞价待确认预备态」，`09:31–09:50` 为「开盘承接已确认触发态」）。
- **三段式严格量化条件**：
  1. **昨日分歧/弱势基因（必满足其一）**：
     - 昨日位于 `limit_up_daily_records` 的 `broken`（曾涨停炸板）池；
     - 昨日虽收盘涨停但属烂板（`broken_count >= 2` 或换手率较前日放量 `>= 1.8` 倍）；
     - 近 5 日内曾有涨停的人气股，昨日断板收首根阴线或长上影线（`(high - close) / prev_close >= 4.0%` 且昨日跌幅未超过 `-7.5%`，非一字跌停闷杀）。
  2. **竞价超预期（`0925_final` 切片）**：
     - 定盘开盘涨幅 `1.5% <= open_pct <= 6.8%`（剔除 `> 7.5%` 缩量顶一字无换手风险票）；
     - 真实 `09:25` 竞价成交额占昨日全天成交额比例 `>= 6.0%`（且竞价额 `>= 1500万`），`09:20` 后无恶性撤单跳水（`phase2_delta >= -0.8%`）；
     - `dev_10d_pct < 85.0%`（明日不触碰严重异动停牌线）。
  3. **开盘承接确认（`09:31–09:45` 实盘买点触发）**：
     - 开盘后最低价 `low >= max(prev_close * 0.995, open * 0.982)`（拒绝开盘直线瀑布杀）；
     - 当前 `price >= open` 且 `price >= vwap`，并对候选股拉取 `1m` 分时确认突破开盘前 3 分钟最高价。
- **输出风控锚点**：止损位严格锚定当日开盘最低价 `low`（T+1 次日开盘若低开破今日 `low` 无条件纪律止损）。

---

### STRAT-03 强势股盘中分时均价线（`VWAP`）首次缩量回踩承接低吸

- **实战场景**：专治散户“一拉红就追在日内分时尖顶、下午回落吃套”的顽疾，在日线上升趋势股的日内第一次缩量回踩黄线（`VWAP`）企稳时提供高盈亏比右侧低吸点。
- **适用时段**：`09:50 – 14:00`（许可模式：`OFFENSIVE`、`STRUCTURAL_DIVERGENCE`）。
- **量化筛选条件**：
  1. **日线多头底座**（从本地 DuckDB 日线宽表读取）：`close_prev > ma10 > ma20`，近 20 日相对强弱 `RPS20 >= 78`，近 60 日回撤 `> -18%`；
  2. **早盘已确立日内多头主导权**：当日最高涨幅 `(high - prev_close) / prev_close * 100` 处于 `[+3.2%, +8.0%]`，且 `above_vwap_ratio >= 0.75`（开盘以来绝大部分时间站稳均价线上方）；
  3. **首次回踩分时黄线企稳拐头**（初筛入围后调用 `fetch_period_bars(symbol, "1m")` 精确核验）：
     - 当前价格处于分时均价线黄金承接带：`-0.35% <= dist_vwap_pct <= +0.85%`，且当前涨幅 `>= +1.2%`；
     - 回调过程明显缩量：回踩至 `VWAP` 附近最近 5 根 1 分钟 K 线平均成交量 `< 早盘冲高段峰值 5 分钟均量的 50%`；
     - 企稳信号：最新 1~2 根 1 分钟 K 线收阳且 `close >= vwap`、`ret_1m > 0`。
- **输出风控锚点**：参考入场区间 `[vwap * 0.998, vwap * 1.006]`；失效/止损条件为「盘中连续 10 分钟有效跌破 `VWAP` 超 `-1.2%`」或跌破日线 `MA10`。

---

### STRAT-04 辨识度人气股「涨停首阴反包 / 断板次日分时点火」

- **实战场景**：在主线分歧次日或冰点修复局（如本周 `11-25` 大分歧断板后 `11-27` 资金回流），捕捉高辨识度人气股水下洗盘后的分时直线点火反包。
- **适用时段**：`09:35 – 14:20`。
- **量化筛选条件**：
  1. **辨识度基因**：过去 6 个交易日内至少出现过 `>= 2` 连板（主板）或单日 `20cm` 涨停（双创），市场人气高（当日预计成交额 `>= 5亿`）；
  2. **健康首阴洗盘**：上一交易日未涨停（断板首阴），昨日收盘涨跌幅位于 `[-7.5%, +3.5%]`（非一字跌停、未跌破 `MA10`），昨日换手率 `12% ~ 42%` 完成充分筹码交换；
  3. **今日盘中放量点火穿越**：
     - `ret_3m >= +2.2%` 且 `vol_burst_3m >= 2.2`（3 分钟放量点火拉升）；
     - 最新价同步向上站稳 **当日分时 `VWAP`** 与 **昨日阴线实体半分位** $P_{\text{mid}} = \frac{\text{Open}_{t-1} + \text{Close}_{t-1}}{2}$，且未封死涨停（留有买入窗口）。
- **输出风控锚点**：止损锚定 `min(当日分时均价线 VWAP, MA10)`；目标博弈当日反包涨停及次日连板溢价。

---

### STRAT-05 尾盘 `14:30–14:50`「T+1 先手博弈」策略

- **实战场景**：针对周五避险日或震荡分化市，将 A 股 `T+1` 当日不可卖出的风险敞口压缩至收盘前最后 15~20 分钟，专吃次日早盘情绪修复或趋势惯性冲高溢价。
- **适用时段**：仅在交易日 **`14:25 – 14:55`** 激活实时信号（其余时段展示策略说明与上一交易日尾盘选股次日真实表现回测）。
- **量化筛选条件**：
  1. **全天真承接防偷袭**：`above_vwap_ratio >= 0.80`（全天 80% 以上时间稳居分时 `VWAP` 上方，**严防全天水下织布、14:45 突然直线拉升诱多的庄股**，因此附加约束：`ret_5m <= +2.5%`）；
  2. **温和蓄势不透支**：当前涨跌幅 `+2.0% <= pct_chg <= +5.8%`（主板）或 `+2.5% ~ +8.0%`（双创），换手率 `3.8% ~ 16.0%`，量比 `1.15 ~ 2.80`，流通市值 `35亿 ~ 800亿`；
  3. **日线多头突破临界点**：最新价站稳 `MA5` 与 `MA20` 之上，且距近 15 日最高收盘价在 `[-2.0%, +3.0%]` 蓄势突破区间；
  4. **大盘尾盘无跳水背书**：`IM` / `IF` 期指近 15 分钟无急跌跳水。
- **闭环验证要求**：每日 `14:45` 自动将当日命中前 5 只标的记入 `intraday_signal_logs`，次日自动核算「次日最高冲高溢价率」与「次日收盘胜率」，直接展示在策略卡片右上角。

---

### STRAT-06 打板/排板「封单质量评估与炸板撤单雷达」

- **实战场景**：为短线打板/排板交易者提供客观封板硬度量化评分，并在封单异常衰减时第一时间发出撤单/止盈警报。
- **适用时段**：`09:30 – 14:55`。
- **双子模块规格**：
  1. **冲板/回封优选池（打板/排板参考）**：
     - 监控距涨停价 `<= 1.8%` 正在放量攻板、或「首次开板后缩量回封」的标的；
     - 综合评分 `seal_quality_score (0 ~ 100)`：由 **首封时间早晚（`25%`）+ 封成比 `seal_to_amount_pct`（`>= 25%` 优，权重 `25%`）+ 封流比 `seal_to_circ_pct`（`>= 2.0%` 优，权重 `20%`）+ 所属题材当日涨停梯队共振数（`20%`）+ 监管异动安全余量（`10%`）** 合成；
     - **硬性一票否决**：若当日涨停或明日涨停即触发 `10日 +100% / 30日 +200%` 严重异常波动红线（如 `dev_10d_pct >= 82%`），强制标红提示 `"高危监管压制·慎接力"` 并扣减评分。
  2. **已封板标的「防炸撤单雷达」**：
     - 对所有当前封死涨停的标的（特别是自选/持仓股及市场连板高标），利用 `RING-01` 监控买一封单额变化；
     - 当 `seal_amount < 1800万`（或封流比 `< 0.4%`）**或** 1 分钟内买一封单骤降 `seal_delta_1m_pct <= -45%` 时，立即置顶红色告警 `"封单急剧衰减·防炸板撤单"`，若命中用户持仓/自选则立即推送飞书高优卡片。

---

### STRAT-07 本地持仓股盘中「正 T / 倒 T 降本辅助信号」

- **实战场景**：绑定 SQLite `portfolio_positions` 本地模拟持仓账本，利用持仓股日内分时过冲与均值回归特性，辅助交易员高抛低吸摊薄持仓成本。
- **适用时段**：`09:35 – 14:45`（仅针对 `portfolio_positions` 中已录入的持仓标的运行，精细拉取 `1m` 分时计算）。
- **量化触发规则（必须扣除交易摩擦成本后具备净差价空间才提示）**：
  - 设单次做 T 摩擦成本（股票卖出印花税 `0.05%` + 买卖双边佣金 `0.04%` + 滑点缓冲 `0.11%` = `0.20%`，场内 ETF 为 `0.08%`），要求预期回归空间至少 `>= 1.4%`（扣除摩擦净降本 `>= 1.2%`）：
  1. **【倒 T 先卖后买（脉冲高抛点）】**：
     - 持仓股早盘/盘中急拉偏离分时均价线 `dist_vwap_pct >= max(2.2%, 1.8 * intraday_std_pct)`，且触及日线近期压力位（`BOLL` 上轨或 20 日高点）、`1m RSI6 >= 82` 出现顶背离滞涨（且未封死涨停，避免卖飞硬板）；
     - 提示：`建议先高抛底仓 1/3 ~ 1/2，待回落至 VWAP (¥X.XX) 附近接回`。
  2. **【正 T 先买后卖（急杀低吸点）】**：
     - 持仓股排雷绿灯且大盘非系统性暴跌（`GATE != DEFENSIVE_FREEZE`），盘中受情绪拖累急杀偏离分时均价线 `dist_vwap_pct <= -max(2.2%, 1.8 * intraday_std_pct)`，触及日线 `MA10/MA20` 或 `ATR` 支撑带且 1 分钟出现放量止跌阳线；
     - 提示：`建议低吸不超过底仓 1/3 仓位做正 T，反弹至 VWAP (¥X.XX) 或收盘前务必卖出同等股数完成仓位还原（严禁把做 T 变成被动死扛加仓）`。

---

## 5. Phase 4：全局行情把控与盘前风控闭环升级（`OPT-23 ~ OPT-26`）

### OPT-23 细分「概念/题材」实时共振图谱与五维作战矩阵

- **背景与痛点**：当前盘中共振仅按东财粗粒度一级行业（如“软件开发”“计算机设备”）统计，无法直接呈现跨行业的真实炒作主线（如同时横跨软硬件与通信的「华为昇腾」「算力租赁」「商业航天」「人形机器人」）。
- **实施方案**：
  1. SQLite 新增 `security_concepts(symbol VARCHAR, concept_code VARCHAR, concept_name VARCHAR, PRIMARY KEY(symbol, concept_code))` 表，启动或盘后低频增量同步东财/同花顺核心概念成分映射（剔除“融资融券”“深股通”“富时罗素”等非业务宽泛标签，维护噪音概念黑名单 `NOISE_CONCEPTS`）；
  2. 在 `AnomalyCapitalPage` 与新建 `IntradayStrategyPage` 顶部输出 **「题材五维作战矩阵」**：
     - 每一主线行直观并列：**① 题材热度分与实时净流入** → **② 空间最高板（如 4 板）** → **③ 一字/秒板前排核心** → **④ 20cm 创业/科创弹性先锋** → **⑤ 百亿容量趋势中军**，点击任一胶囊直达分时盘口。

---

### OPT-24 补齐 30+ 核心行业宽度热力图与 ECharts RRG 相对轮动四象限图

- **背景与痛点**：补完 `OPTIMIZATION_ROADMAP.md` 中 `OPT-10` 尚未落地的行业宽度与 RRG 象限能力。
- **实施方案**：
  1. 在 `backend/app/engines/trend_sides.py` 新增 `compute_industry_rrg_and_breadth()`：
     - 基于 `Security.industry` 与 `lake.get_daily_bars_batch()` 按行业聚合计算：行业内站上 `MA20` 个股占比（行业宽度 `0~100%`）、行业成交额占全市场比重（拥挤度）、相对沪深 300 的标准化相对强弱 `RS-Ratio`（横轴，中心 100）与动量变化率 `RS-Momentum`（纵轴，中心 100），并保留近 5 个交易日拖尾轨迹；
  2. 在 `frontend/src/pages/TrendSidesPage.tsx` 新增双面板：
     - 左侧 **ECharts RRG 相对轮动四象限散点轨迹图**（右上「领涨 Leading」、右下「转弱 Weakening」、左下「落后 Lagging」、左上「改善 Improving」），高亮刚从左上切入右上的新主线；
     - 右侧 **行业宽度与拥挤度排序表**（当某行业宽度 `> 85%` 且成交占比处于近 60 日极值时标橙提示“高拥挤防兑现”）。

---

### OPT-25 「盘前作战图（08:45–09:25）」工作区与昨观察池盘中实时兑现追踪

- **实施方案**：
  1. **昨日观察池实时回填闭环**：
     - 在 `DailyReviewPage` 与盘前作战视图中，读取上一交易日 `daily_review_snapshots.watch_pool_json` 的锚定标的，盘中实时关联今日 `open_pct`、`09:25` 竞价是否满足 `anchor_rule`、日内最高涨幅 `high_pct` 与当前涨跌幅 `pct_chg`，自动统计观察池今日胜率与平均溢价；
  2. **盘前作战一屏聚合模式**（可在 `AuctionPage` 顶部或 `DailyReviewPage` 切换「盘前作战模式」）：
     - 交易日 `08:30–09:30` 自动置顶四宫格：① 隔夜全球映射（A50 / 金龙 `HXC` / `SOX` / 汇率 / 商品）及映射板块提示；② 持仓与自选股隔夜巨潮最新公告红黄灯扫描；③ 昨日复盘核心观察池竞价实时核验表；④ 今日大盘开盘策略基调。

---

### OPT-26 盘中动态结构预警规则引擎与交易员「日内连亏冷静熔断」

- **实施方案**：
  1. **动态结构预警扩展（`automation.py` + SQLite `alert_rules`）**：
     - 升级原静态价格阈值，内置四类零配置持仓/自选自动守护预警（带 30 分钟同事件冷却去重，经飞书交互卡片 2.0 推送）：
       - 持仓股有效跌破分时 `VWAP` 超过 `-1.5%` 且持续 10 分钟；
       - 持仓股跌破预设硬止损价 `stop_loss` 或 `2 * ATR14` 追踪止损位；
       - 持仓/自选涨停股买一封单 1 分钟内骤降 `>= 50%`；
       - 全市场实时炸板率突破 `40%` 或 `IM` 期指贴水率日内急扩触发系统性风险预警。
  2. **交易员情绪化操作保护（Tilt Circuit Breaker）**：
     - 联动 `portfolio_positions` 当日组合浮亏与 `trade_journal_entries` 最近交易记录：当账户当日组合回撤 `<= -2.0%`（或近 3 笔平仓连亏）且当前盘中总闸门处于 `STRUCTURAL_DIVERGENCE` / `DEFENSIVE_FREEZE` 时，在盘中策略页与选股页顶部显示可折叠的醒目黄色风控横幅：`「风控纪律提醒：当前盘面炸板率 X% 且组合处于回撤保护区，严禁盘中临时起意计划外追高补仓」`。

---

## 6. 新增后端 API 契约与前后端数据结构定义

### 6.1 新增 REST 接口（`backend/app/api/v1/intraday.py`）

| 方法与路径 | 说明 | 核心查询参数 |
| :--- | :--- | :--- |
| `GET /api/v1/intraday/overview` | 获取盘中大盘红绿灯总闸门（`GATE-01`）+ 7 大盘中策略实时命中汇总 + 题材五维共振矩阵 | `strategy_id`（可选过滤单项）、`exclude_st=true` |
| `GET /api/v1/intraday/holding-t-signals` | 获取本地模拟持仓股的盘中正 T / 倒 T 辅助信号与防守预警（`STRAT-07`） | 无（自动读取本地 `portfolio_positions`） |
| `GET /api/v1/intraday/seal-radar` | 获取冲板封单质量榜与已涨停封单衰减防炸雷达（`STRAT-06`） | `only_watch_and_held=false` |
| `GET /api/v1/intraday/signal-history` | 查询盘中策略历史触发记录及 T+1 真实开盘/最高/收盘兑现胜率统计 | `strategy_id`, `days=20` |
| `GET /api/v1/short-term/pre-market-plan` | 获取 `08:45–09:25` 盘前作战图聚合数据（外盘映射 + 持仓隔夜公告 + 昨观察池实时竞价兑现） | `trade_date`（可选） |

### 6.2 盘中策略信号统一响应结构（TypeScript / Pydantic 对齐）

```typescript
export type IntradayRegimeMode = "OFFENSIVE" | "STRUCTURAL_DIVERGENCE" | "DEFENSIVE_FREEZE";

export interface IntradayGateStatus {
  as_of: string;
  session: string;
  mode: IntradayRegimeMode;
  gate_score: number;            // 0 ~ 100
  broken_board_rate: number;     // 实时炸板率 %
  up_ratio: number;              // 全市场上涨占比 %
  median_pct: number;            // 全市场涨跌幅中位数 %
  yellow_white_diff: number;     // 黄白线剪刀差 %
  im_basis_annualized_pct: number | null;
  volume_vs_ma5_pct: number;
  position_cap_pct: number;      // 当前环境建议总仓位上限 %
  allowed_strategies: string[];  // 当前环境允许激活的策略 ID 列表
  action_headline: string;       // 一句话盘中操作纪律提示
}

export interface IntradayStrategySignal {
  signal_id: string;
  strategy_id:
    | "strat_01_leader_arb"
    | "strat_02_weak_to_strong"
    | "strat_03_vwap_pullback"
    | "strat_04_first_yin_rebound"
    | "strat_05_tail_t1"
    | "strat_06_seal_quality"
    | "strat_07_holding_t0";
  strategy_name: string;
  sub_tag: string;               // 如 "20cm弹性套利" | "容量中军" | "VWAP首踩" | "倒T高抛"
  triggered_at: string;          // 首次触发时间 HH:MM:SS（冷却期内保持不变）
  symbol: string;
  name: string;
  theme: string;
  price: number;
  pct_chg: number;
  vwap: number;
  dist_vwap_pct: number;
  ret_3m: number;
  vol_burst_3m: number;
  turnover_rate: number;
  amount_yi: number;
  confidence_score: number;      // 0 ~ 100
  linked_leader?: string | null; // 关联锚定主线龙头（如 "常山北明 2板 · 封单7.8亿"）
  entry_zone: string;            // 参考介入区间描述
  stop_loss_price: number | null;
  stop_rule: string;             // 明确失效/止损纪律
  risk_level: "green" | "yellow";
  reasons: string[];             // 客观量化命中依据列表
}
```

### 6.3 新增存储表清单（SQLite + DuckDB）

| 存储引擎 | 表名 | 用途说明 |
| :--- | :--- | :--- |
| **DuckDB** | `auction_ticks` | 存储每日 `09:19:50`、`09:20:08`、`09:25:05` 全市场集合竞价定格切片（`FIX-01`） |
| **SQLite** | `security_concepts` | 个股与核心细分题材/概念多对多映射表（`OPT-23`） |
| **SQLite** | `intraday_signal_logs` | 持久化每日盘中策略触发信号快照及次日 `T+1` 最高冲高率/收盘净收益自动回填验证（防信号漂移） |
| **SQLite** | `alert_rules` | 用户自定义与内置持仓动态结构预警规则配置及冷却状态（`OPT-26`） |

### 6.4 前端工作台路由与导航布局

1. 在 `frontend/src/App.tsx` 与侧边导航栏「短线与盘口」分组置顶新增路由 **`/intraday`（盘中实战策略台 `IntradayStrategyPage.tsx`）**：
   - **顶部横幅**：`IntradayGateStatus` 大盘红绿灯总闸门（实时得分、允许/禁用策略徽章、建议仓位上限、连亏冷静提醒）；
   - **中段左主栏（8 列）**：7 大策略 `Segmented` / 标签切换器（被总闸门禁用的高风险策略自动置灰带锁图标但可点开查看原因）+ 实时信号数据表（含 `VWAP` 偏离微条、3m 涨速、关联龙头、止损价、一键跳转分时 K 线与一键打开「以损定仓」弹窗）；
   - **中段右辅栏（4 列）**：上半区为 **「主线题材五维共振矩阵」**（`OPT-23`），下半区为 **「打板封单衰减防炸雷达 & 本地持仓做 T 提醒」**（`STRAT-06 / 07`）。
2. 既有页面增强：
   - `AuctionPage.tsx`：顶部集成 `08:45–09:25`「盘前作战图」折叠面板（含昨日观察池实时兑现表，`OPT-25`）；
   - `TrendSidesPage.tsx`：嵌入行业 RRG 相对轮动四象限图与行业宽度热力榜（`OPT-24`）；
   - `TechnicalPage.tsx`：恢复盘中筹码卡片常驻显示，补齐涨停封成比/封流比与顶部多周期共振状态条（`FIX-08`）。

---

## 7. 交付验收标准与自动化测试清单（供执行 AI 自检）

后续 AI 完成每个阶段编码后，必须运行并通过以下全部验证命令，严禁未经测试声称完成：

### 7.1 必跑自动化校验命令
```powershell
# 1. 后端静态检查与单元测试（在 backend/ 目录）
cd backend
uv run ruff check app tests
uv run pytest -q

# 2. 前端 TypeScript 严格类型检查与生产构建（在 frontend/ 目录）
cd frontend
npx tsc --noEmit
npm run build
```

### 7.2 必补单元测试用例（新增 `backend/tests/test_v22_intraday_and_fixes.py`）
1. **`test_calendar_pre_market_isolation`**：验证交易日 `08:45` 与 `09:10` 时 `effective_data_trading_day()` 与 `latest_completed_trading_day()` 均返回上一交易日，且 `get_daily_review()` 在 `15:00` 前不会将未收盘行情写入 `daily_review_snapshots`；
2. **`test_auction_no_intraday_fabrication`**：验证 `09:30` 之后在缺失 `0925_final` 切片且无扶摇 Key 时，绝不用 `q.amount * 0.18` 伪造竞价成交额，且 `"真·弱转强"` 严格校验昨日炸板/烂板/首阴前置条件；
3. **`test_ring_buffer_vwap_and_velocity`**：向 `MarketUniverseEngine` 喂入连续 6 帧模拟全市场快照，断言 `vwap = amount / volume` 单位自适应准确、`ret_3m` / `vol_burst_3m` / `seal_delta_1m_pct` 计算无误且同事件 10 分钟内 `triggered_at` 不漂移；
4. **`test_news_entity_source_disambiguation`**：验证标题 `【同花顺扶摇飙升异动】拓维信息(002261.SZ) 人气快速攀升` 仅命中 `002261.SZ`，**不误关联 `300033.SZ`**；而 `同花顺(300033.SZ)发布三季报` 正常命中 `300033.SZ`；
5. **`test_cffex_exact_expiry_days`**：验证 `2026-11-27`（11 月第三个周五 `11-20` 之后）计算中金所当月合约交割日精确指向 `2026-12-18`（剩余 21 天），交割周前一日剩余天数保底保护正确；
6. **`test_intraday_regime_gate_and_strategies`**：构造「前排算力一字封死 + 全市场炸板率 36%」的分歧盘面测试夹具，验证 `IntradayRegimeGate` 输出 `STRUCTURAL_DIVERGENCE`，且 `STRAT-01`（20cm/中军套利）、`STRAT-03`（VWAP 首踩低吸）与 `STRAT-06`（封单骤减告警）按量化规则准确产出信号并附带明确止损位；
7. **`test_screener_stratified_sampling_no_alpha_bias`**：验证选股回测抽样同时覆盖 `60xxxx.SH`、`00xxxx.SZ`、`300xxx.SZ`、`688xxx.SH` 四大板块，不再按代码字母序截断前 160 只。
