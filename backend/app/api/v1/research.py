"""Phase 3 深度投研、趋势左右侧、国家队宽基 ETF、消息面与多策略选股 API 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.container import get_container
from app.engines.workbench_hub import adopt_trade_plan, get_review_calendar
from app.tools.facade import enrich_portfolio_payload, query_enriched_portfolio

router = APIRouter(prefix="/research", tags=["Phase3 深度投研与选股"])


# =========================================================================
# FR-06 & FR-09: 趋势周期、市场宽度、风格轮动与左侧/右侧双视角交易分析
# =========================================================================
@router.get("/trend")
async def get_trend_overview() -> dict[str, Any]:
    """获取多指数趋势周期、市场宽度曲线、宏观择时与风格轮动矩阵（FR-06 / OPT-07~10）。"""
    return await get_container().trend_sides_engine.get_trend_overview()


@router.get("/macro")
async def get_macro_timing_overview() -> dict[str, Any]:
    """获取隔夜全球跨市场映射、沪深300股债性价比(ERP)、IF/IH/IC/IM期指基差与股债跷跷板全景（OPT-07 & OPT-08）。"""
    return await get_container().macro_engine.get_macro_overview()


@router.get("/cycle-resonance")
async def get_market_cycle_resonance() -> dict[str, Any]:
    """获取跨市场五维周期顶底共振温度计（情绪宽度/ETF期权PCR/中金所机构净单/国家队ETF/宏观ERP）。"""
    c = get_container()
    return await c.macro_engine.get_five_dim_cycle_resonance(options_engine=c.options_engine)


@router.get("/left-right/{symbol}")
async def get_left_right_analysis(symbol: str) -> dict[str, Any]:
    """获取单只 A 股或场内 ETF 的左侧安全边际 vs 右侧趋势动量双视角深度分析（FR-09）。"""
    try:
        return await get_container().trend_sides_engine.analyze_left_right(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# =========================================================================
# FR-10 & FR-11: 国家队持仓穿透、三因子疑似护盘监测与各大宽基 ETF 资金流
# =========================================================================
@router.get("/national-etf")
async def get_national_etf_overview(
    focus_symbol: str = Query("510300.SH", description="查看份额-指数双轴曲线的焦点宽基 ETF 代码"),
    holder_category: str = Query("ALL", description="国家队机构类别筛选"),
    window_days: int = Query(250, ge=20, le=600, description="历史份额时间线回溯交易日窗口（如 60/120/250/500）"),
    report_period: str = Query("LATEST", description="国家队持仓报告期筛选（LATEST/ALL 或具体报告期）"),
    refresh: bool = Query(False, description="是否强制重新向交易所与数据中心校准最新数据"),
) -> dict[str, Any]:
    """获取 18 大宽基 ETF 严格份额资金流矩阵、长周期历史曲线、三因子疑似护盘模型与多季度国家队持仓穿透。"""
    return await get_container().national_etf_engine.get_overview(
        focus_symbol=focus_symbol,
        holder_category=holder_category,
        window_days=window_days,
        report_period=report_period,
        force_refresh=refresh,
    )


# =========================================================================
# FR-08: 消息面与舆情催化剂聚合引擎
# =========================================================================
@router.get("/news")
async def get_news_feed(
    importance: str = Query("ALL", description="重要度过滤: ALL/S/A/B/C"),
    sentiment: str = Query("ALL", description="情绪倾向过滤: ALL/bullish/neutral/bearish"),
    source: str = Query("ALL", description="来源过滤: ALL/财联社电报/金十数据/上市公司公告/同花顺扶摇"),
    category: str = Query("ALL", description="分类过滤: ALL/宏观政策/公司公告/产业题材/外盘映射/市场快讯/盘面热度"),
    hide_noise: bool = Query(True, description="是否默认屏蔽纯盘面人气榜单播报"),
    keyword: str = Query("", description="全文或题材关键词"),
    symbol: str = Query("", description="关联个股代码过滤"),
    limit: int = Query(50, ge=5, le=120),
    refresh: bool = Query(False, description="是否强制拉取最新四源快讯与正式公告"),
) -> dict[str, Any]:
    """获取财联社 + 金十数据 + 上市公司正式公告 + 扶摇热度四源去重消息面流（计数一致、精准评级与情绪）。"""
    return await get_container().news_engine.get_news_feed(
        importance=importance,
        sentiment=sentiment,
        source_filter=source,
        category=category,
        hide_noise=hide_noise,
        keyword=keyword,
        symbol=symbol,
        limit=limit,
        force_refresh=refresh,
    )


# =========================================================================
# FR-13: 多策略选股工厂、可视化 DSL 编排与 T+1/3/5/10 轻量化历史验证
# =========================================================================
class ScreenRunRequest(BaseModel):
    """选股扫描请求体（支持内置策略 ID、自定义策略 ID 或临时可视化 DSL，支持多股票池与 ST/北交所过滤）。"""

    strategy_id: str | None = Field(default=None, description="内置/自定义/插件策略 ID")
    dsl: dict[str, Any] | None = Field(default=None, description="临时可视化 JSON DSL 条件树")
    run_backtest: bool = Field(default=False, description="是否额外运行 T+1/3/5/10 真实摩擦成本历史验证")
    universe_scope: str = Field(default="core", pattern="^(core|watchlist|lake)$", description="股票池范围")
    exclude_st: bool = Field(default=True, description="是否自动剔除 ST/*ST/退市风险标的")
    exclude_bse: bool = Field(default=False, description="是否剔除北交所 30% 涨跌幅标的")


class CustomStrategyRequest(BaseModel):
    """创建或更新自定义 DSL 策略请求体。"""

    strategy_id: str | None = Field(default=None)
    name: str = Field(..., min_length=1, max_length=80)
    category: str = Field(default="自定义策略", max_length=32)
    description: str = Field(default="", max_length=400)
    dsl: dict[str, Any]


class MultiFactorWeightItem(BaseModel):
    """单因子权重与方向配置。"""

    field: str = Field(..., description="因子字段名（见 DSL_FIELD_CATALOG）")
    weight: float = Field(..., gt=0, le=100, description="相对权重")
    direction: str = Field(default="desc", pattern="^(asc|desc)$", description="desc=越大越好, asc=越小越好")


class MultiFactorScoreRequest(BaseModel):
    """横截面多因子加权复合打分选股请求体（P1-3）。"""

    preset_name: str = Field(default="自定义多因子打分", max_length=64)
    factors: list[MultiFactorWeightItem] = Field(..., min_length=1, max_length=12)
    standardize: str = Field(default="rank", pattern="^(rank|zscore)$")
    industry_neutral: bool = Field(default=False, description="是否按行业/题材内标准化消除板块扎堆")
    universe_scope: str = Field(default="core", pattern="^(core|watchlist|lake)$")
    exclude_st: bool = Field(default=True)
    exclude_bse: bool = Field(default=False)
    min_amount_yi: float = Field(default=1.0, ge=0.0, le=500.0)
    top_n: int = Field(default=30, ge=5, le=120)
    exclude_red_risk: bool = Field(default=False, description="剔除近30日触发红灯排雷公告标的")
    only_rrg_strong: bool = Field(default=False, description="仅保留行业 RRG 处于领先/改善象限标的")
    macro_tailwind_boost: bool = Field(default=False, description="叠加当前全球宏观顺逆风风格评分校准")


class PositionSizerRequest(BaseModel):
    """「以损定仓」动态头寸测算请求体（OPT-19）。"""

    capital: float = Field(default=500_000.0, gt=0, description="账户总资金（元）")
    risk_pct: float = Field(default=1.5, ge=0.1, le=10.0, description="单笔最大可承受亏损占总本金比例(%)")
    symbol: str = Field(..., min_length=4, max_length=16, description="计划交易证券代码")
    entry_price: float = Field(..., gt=0, description="计划买入价")
    stop_loss_price: float = Field(..., gt=0, description="计划止损价")
    target_price: float | None = Field(default=None, description="预期目标价（可选，用于测算净盈亏比）")
    max_single_weight_pct: float = Field(default=35.0, ge=5.0, le=100.0, description="单票最大仓位上限(%)")


class PortfolioPositionRequest(BaseModel):
    """本地模拟持仓新增或更新请求体（OPT-18）。"""

    symbol: str = Field(..., min_length=4, max_length=16)
    shares: int = Field(..., gt=0)
    avg_cost: float = Field(..., gt=0)
    stop_loss: float | None = Field(default=None)
    target_price: float | None = Field(default=None)
    theme: str = Field(default="", max_length=64)
    thesis: str = Field(default="", max_length=255)


class PortfolioCapitalRequest(BaseModel):
    """更新本地模拟账户总本金请求体。"""

    total_capital: float = Field(..., gt=0)


class TradePlanAdoptRequest(BaseModel):
    """个股买卖前 3 秒闭环「一键采纳交易计划」请求体。"""

    symbol: str = Field(..., min_length=4, max_length=16)
    entry_price: float = Field(..., gt=0)
    stop_loss: float = Field(..., gt=0)
    target_price: float | None = Field(default=None, gt=0)
    shares: int = Field(default=0, ge=0)
    thesis: str = Field(default="", max_length=255)
    strategy_tag: str = Field(default="交易计划", max_length=64)
    add_to_watchlist: bool = Field(default=True)
    add_to_portfolio: bool = Field(default=False)
    record_journal: bool = Field(default=True)


@router.get("/screener/strategies")
async def list_screener_strategies() -> dict[str, Any]:
    """获取内置经典策略库、外部 Python 策略插件、用户自定义策略与可用因子字段字典。"""
    return await get_container().screener_engine.list_strategies()


@router.post("/screener/run")
async def run_screener(req: ScreenRunRequest) -> dict[str, Any]:
    """执行多策略扫描与 A 股 T+1 次日开盘真实摩擦历史胜率验证（OPT-16 & OPT-17）。"""
    try:
        return await get_container().screener_engine.run_screen(
            strategy_id=req.strategy_id,
            custom_dsl=req.dsl,
            run_backtest=req.run_backtest,
            universe_scope=req.universe_scope,
            exclude_st=req.exclude_st,
            exclude_bse=req.exclude_bse,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/screener/macro-adaptive-profile")
async def get_macro_adaptive_screener_profile() -> dict[str, Any]:
    """获取基于当前全球宏观四象限、10Y TIPS、国内 5 维周期与行业 RRG 的自适应多因子推荐方案（P3）。"""
    return await get_container().fusion_engine.build_macro_adaptive_screener_profile()


@router.post("/screener/multifactor")
async def run_multifactor_screener(req: MultiFactorScoreRequest) -> dict[str, Any]:
    """执行横截面多因子复合打分选股（支持 Rank/Z-Score、行业中性化与 P3 排雷/RRG/宏观顺风跨模块过滤）。"""
    try:
        return await get_container().screener_engine.run_multifactor_score(
            factors=[f.model_dump() for f in req.factors],
            standardize="zscore" if req.standardize == "zscore" else "rank",
            industry_neutral=req.industry_neutral,
            universe_scope=req.universe_scope,
            exclude_st=req.exclude_st,
            exclude_bse=req.exclude_bse,
            min_amount_yi=req.min_amount_yi,
            top_n=req.top_n,
            preset_name=req.preset_name,
            exclude_red_risk=req.exclude_red_risk,
            only_rrg_strong=req.only_rrg_strong,
            macro_tailwind_boost=req.macro_tailwind_boost,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/screener/strategies")
async def save_custom_strategy(req: CustomStrategyRequest) -> dict[str, Any]:
    """保存用户自定义可视化 DSL 选股策略。"""
    try:
        return await get_container().screener_engine.save_custom_strategy(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/screener/strategies/{strategy_id}")
async def delete_custom_strategy(strategy_id: str) -> dict[str, Any]:
    """删除指定用户自定义策略。"""
    deleted = await get_container().screener_engine.delete_custom_strategy(strategy_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到该自定义策略")
    return {"deleted": True, "strategy_id": strategy_id}


# =========================================================================
# OPT-18 & OPT-19: 「以损定仓」测算器与本地隐私优先模拟组合风控账本
# =========================================================================
@router.post("/position-sizer")
async def calculate_position_size(req: PositionSizerRequest) -> dict[str, Any]:
    """执行「以损定仓」头寸规模与扣费后净盈亏比测算（适配科创板 200 股起购与主板百股整手）。"""
    try:
        return get_container().risk_engine.calculate_position_size(
            capital=req.capital,
            risk_pct=req.risk_pct,
            raw_symbol=req.symbol,
            entry_price=req.entry_price,
            stop_loss_price=req.stop_loss_price,
            target_price=req.target_price,
            max_single_weight_pct=req.max_single_weight_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _enrich_portfolio_payload(c: Any, pf: dict[str, Any]) -> dict[str, Any]:
    """统一为模拟持仓响应挂载 ADVICE-02 移动止盈教练与 ADVICE-04 隐性赛道集中度评估。"""
    return await enrich_portfolio_payload(c, pf)


@router.get("/portfolio")
async def get_simulated_portfolio() -> dict[str, Any]:
    """获取本地模拟持仓账本、实时浮动盈亏、方向集中度与情绪周期仓位纪律体检（OPT-18）。"""
    return await query_enriched_portfolio(get_container())


@router.get("/portfolio/exit-coach")
async def get_portfolio_exit_coach() -> dict[str, Any]:
    """获取模拟持仓四维卖点与移动保本/ATR追踪止盈教练诊断（ADVICE-02）。"""
    c = get_container()
    pf = await c.risk_engine.get_portfolio_overview()
    positions = pf.get("positions") or []
    q_map: dict[str, Any] = {}
    if positions:
        try:
            qs, _ = await c.data_router.fetch_spot_quotes([p["symbol"] for p in positions])
            q_map = {q.symbol: q for q in qs}
        except Exception:  # noqa: BLE001
            q_map = {}
    items = await c.trade_advisor.evaluate_portfolio_exits(positions, q_map)
    return {"items": items, "count": len(items)}


@router.post("/portfolio")
async def upsert_simulated_position(req: PortfolioPositionRequest) -> dict[str, Any]:
    """新增或更新一笔本地模拟持仓（同步返回最新止盈教练与集中度诊断）。"""
    c = get_container()
    try:
        pf = await c.risk_engine.upsert_position(
            raw_symbol=req.symbol,
            shares=req.shares,
            avg_cost=req.avg_cost,
            stop_loss=req.stop_loss,
            target_price=req.target_price,
            theme=req.theme,
            thesis=req.thesis,
        )
        return await _enrich_portfolio_payload(c, pf)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/portfolio/{symbol}")
async def delete_simulated_position(symbol: str) -> dict[str, Any]:
    """删除指定本地模拟持仓记录。"""
    c = get_container()
    try:
        pf = await c.risk_engine.delete_position(symbol)
        return await _enrich_portfolio_payload(c, pf)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/portfolio/capital")
async def update_portfolio_capital(req: PortfolioCapitalRequest) -> dict[str, Any]:
    """修改本地模拟账户总本金规模。"""
    c = get_container()
    try:
        await c.risk_engine.set_total_capital(req.total_capital)
        pf = await c.risk_engine.get_portfolio_overview()
        return await _enrich_portfolio_payload(c, pf)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/trade-plan/adopt")
async def adopt_stock_trade_plan(req: TradePlanAdoptRequest) -> dict[str, Any]:
    """个股 3 秒交易闭环：一键写入自选预警价、登记模拟持仓并沉淀买前计划日志。"""
    try:
        return await adopt_trade_plan(
            get_container(),
            symbol=req.symbol,
            entry_price=req.entry_price,
            stop_loss=req.stop_loss,
            target_price=req.target_price,
            shares=req.shares,
            thesis=req.thesis,
            strategy_tag=req.strategy_tag,
            add_to_watchlist=req.add_to_watchlist,
            add_to_portfolio=req.add_to_portfolio,
            record_journal=req.record_journal,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/review/calendar")
async def get_monthly_review_calendar(
    year: int | None = Query(default=None, ge=2020, le=2035),
    month: int | None = Query(default=None, ge=1, le=12),
) -> dict[str, Any]:
    """获取月度交易盈亏日历热力图与个人纪律体检 3 条量化洞察。"""
    return await get_review_calendar(get_container(), year=year, month=month)


# =========================================================================
# V4: 模拟买卖流水账本、账户净值曲线 vs 沪深300、MAE/MFE 行为诊断与组合级事件回测
# =========================================================================
class TradeExecutionCreateRequest(BaseModel):
    """新增模拟交易买卖/做T流水请求体。"""

    symbol: str = Field(..., min_length=4, max_length=16)
    side: str = Field(..., pattern="^(buy|sell|t_buy|t_sell)$", description="buy/sell/t_buy/t_sell")
    price: float = Field(..., gt=0)
    shares: int = Field(..., gt=0)
    trade_date: str | None = Field(default=None, description="YYYY-MM-DD，留空默认最近交易日")
    name: str = Field(default="", max_length=64)
    theme: str = Field(default="", max_length=64)
    strategy_tag: str = Field(default="常规交易", max_length=64)
    market_stage: str = Field(default="", max_length=32)
    thesis: str = Field(default="", max_length=255)
    stop_loss: float | None = Field(default=None, gt=0)
    target_price: float | None = Field(default=None, gt=0)
    sync_position: bool = Field(default=True, description="是否自动同步本地模拟持仓表")


class TradeExecutionImportRequest(BaseModel):
    """券商成交明细 CSV/TSV 批量导入请求体（支持纯文本或 Base64 防 GBK 乱码）。"""

    raw_text: str | None = Field(default=None, description="CSV/TSV 原始文本")
    content_base64: str | None = Field(default=None, description="原始文件 Base64 内容（自动识别 UTF-8/GB18030）")
    default_strategy_tag: str = Field(default="券商导入", max_length=64)
    sync_position: bool = Field(default=False, description="导入历史流水时默认不覆盖当前模拟持仓")
    deduplicate: bool = Field(default=True, description="是否按日期/代码/方向/价格/股数自动去重")


class StrategyBacktestRequest(BaseModel):
    """组合级事件驱动回测实验室请求体（严格遵循 A 股 T+1/涨跌停/滑点佣金）。"""

    strategy_id: str | None = Field(default="builtin_vcp_squeeze_breakout")
    custom_dsl: dict[str, Any] | None = Field(default=None)
    days: int = Field(default=180, ge=40, le=500)
    max_positions: int = Field(default=5, ge=1, le=12)
    stop_loss_pct: float = Field(default=-6.0, ge=-20.0, le=-1.0)
    trailing_trigger_pct: float = Field(default=8.0, ge=2.0, le=50.0)
    trailing_drawdown_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    max_hold_days: int = Field(default=10, ge=2, le=60)
    use_market_gate: bool = Field(default=True, description="沪深300跌破MA20时是否禁止开新仓")
    use_macro_vix_gate: bool = Field(default=False, description="跨市场宏观闸门：全球VIX≥26或国内情绪<25时禁止开新仓（P3）")
    exit_indicator_rule: str = Field(
        default="none",
        pattern="^(none|close_below_ma20|close_below_ma10|rsi_overbought_80)$",
        description="可选技术指标离场触发器",
    )
    initial_capital: float = Field(default=500_000.0, ge=10_000.0)
    universe_limit: int = Field(default=160, ge=30, le=300)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


class BacktestHeatmapRequest(BaseModel):
    """二维参数敏感性热力图请求体（止损阈值 × 持有周期）。"""

    strategy_id: str | None = Field(default="builtin_vcp_squeeze_breakout")
    custom_dsl: dict[str, Any] | None = Field(default=None)
    days: int = Field(default=180, ge=40, le=500)
    max_positions: int = Field(default=5, ge=1, le=12)
    trailing_trigger_pct: float = Field(default=8.0, ge=2.0, le=50.0)
    trailing_drawdown_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    use_market_gate: bool = Field(default=True)
    exit_indicator_rule: str = Field(
        default="none",
        pattern="^(none|close_below_ma20|close_below_ma10|rsi_overbought_80)$",
    )
    stop_loss_values: list[float] | None = Field(default=None)
    hold_days_values: list[int] | None = Field(default=None)
    initial_capital: float = Field(default=500_000.0, ge=10_000.0)
    universe_limit: int = Field(default=140, ge=30, le=260)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


class BacktestWalkForwardRequest(BaseModel):
    """Walk-Forward 样本外滚动防过拟合检验请求体。"""

    strategy_id: str | None = Field(default="builtin_vcp_squeeze_breakout")
    custom_dsl: dict[str, Any] | None = Field(default=None)
    days: int = Field(default=240, ge=60, le=500)
    folds: int = Field(default=3, ge=2, le=5)
    max_positions: int = Field(default=5, ge=1, le=12)
    trailing_trigger_pct: float = Field(default=8.0, ge=2.0, le=50.0)
    trailing_drawdown_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    use_market_gate: bool = Field(default=True)
    exit_indicator_rule: str = Field(
        default="none",
        pattern="^(none|close_below_ma20|close_below_ma10|rsi_overbought_80)$",
    )
    initial_capital: float = Field(default=500_000.0, ge=10_000.0)
    universe_limit: int = Field(default=140, ge=30, le=260)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


@router.get("/portfolio/executions")
async def list_trade_executions(
    limit: int = Query(120, ge=1, le=500),
    symbol: str | None = Query(default=None),
) -> dict[str, Any]:
    """查询本地模拟交易买卖/做T流水记录。"""
    items = await get_container().portfolio_analytics.list_executions(limit=limit, symbol=symbol)
    return {"items": items, "count": len(items)}


@router.post("/portfolio/executions")
async def record_trade_execution(req: TradeExecutionCreateRequest) -> dict[str, Any]:
    """录入一笔分批买入/卖出/做T流水，自动估算印花税与佣金并同步持仓表。"""
    c = get_container()
    try:
        res = await c.portfolio_analytics.record_execution(**req.model_dump())
        return {"recorded": True, "execution": res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/portfolio/executions/import")
async def import_trade_executions_csv(req: TradeExecutionImportRequest) -> dict[str, Any]:
    """批量解析券商（同花顺/东方财富/华泰/雪球/通用）成交明细 CSV/TSV 并幂等导入账本。"""
    if not (req.raw_text and req.raw_text.strip()) and not req.content_base64:
        raise HTTPException(status_code=400, detail="请提供 raw_text 或 content_base64 文件内容")
    return await get_container().portfolio_analytics.import_executions_from_csv(
        raw_text=req.raw_text,
        content_base64=req.content_base64,
        default_strategy_tag=req.default_strategy_tag,
        sync_position=req.sync_position,
        deduplicate=req.deduplicate,
    )


@router.get("/portfolio/executions/export")
async def export_trade_executions_csv() -> PlainTextResponse:
    """一键导出本地模拟成交流水为 UTF-8-BOM CSV 文件。"""
    csv_text = await get_container().portfolio_analytics.export_executions_csv()
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="alphapulse_executions.csv"'},
    )


@router.delete("/portfolio/executions/{exec_id}")
async def delete_trade_execution(exec_id: int) -> dict[str, Any]:
    """删除指定模拟交易流水记录。"""
    ok = await get_container().portfolio_analytics.delete_execution(exec_id)
    if not ok:
        raise HTTPException(status_code=404, detail="流水记录不存在")
    return {"deleted": True, "id": exec_id}


@router.get("/portfolio/analytics")
async def get_portfolio_performance_analytics(
    window_days: int = Query(180, ge=20, le=750, description="净值曲线回溯交易日窗口"),
) -> dict[str, Any]:
    """获取模拟账户净值曲线 vs 沪深300、逐笔 MAE/MFE 偏移、策略/情绪归因与个人行为毒瘤诊断。"""
    return await get_container().portfolio_analytics.get_performance_analytics(
        window_days=window_days
    )


@router.post("/backtest/run")
async def run_strategy_portfolio_backtest(req: StrategyBacktestRequest) -> dict[str, Any]:
    """运行组合级事件驱动 A 股历史回测（严格 T+1、一字涨跌停过滤、硬止损、移动止盈、指标离场与大盘 MA20 闸门）。"""
    try:
        return await get_container().backtest_engine.run_backtest(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/backtest/heatmap")
async def run_strategy_parameter_heatmap(req: BacktestHeatmapRequest) -> dict[str, Any]:
    """运行二维参数敏感性热力图（硬止损 × 最长持有天数），鉴别参数高原与过拟合孤岛。"""
    try:
        return await get_container().backtest_engine.run_parameter_heatmap(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/backtest/walk-forward")
async def run_strategy_walk_forward(req: BacktestWalkForwardRequest) -> dict[str, Any]:
    """运行多折滚动 Walk-Forward 样本内寻优与样本外盲测，量化评估策略过拟合衰减。"""
    try:
        return await get_container().backtest_engine.run_walk_forward_validation(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
