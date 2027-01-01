"""Phase 3 深度投研、趋势左右侧、国家队宽基 ETF、消息面与多策略选股 API 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.container import get_container
from app.core.symbol import CHINEXT_PREFIX, STAR_PREFIXES
from app.domains import changes
from app.domains.fields import EXECUTIONS, QUOTE_COLUMNS, READ_COLUMNS, RESEARCH_COLUMNS, STRATEGIES
from app.engines.workbench_hub import adopt_trade_plan, get_review_calendar
from app.operations import QueryRouter
from app.operations.scope import observing
from app.schemas import research as responses
from app.tools.facade import enrich_portfolio_payload, query_enriched_portfolio

router = QueryRouter(prefix="/research", tags=["Phase3 深度投研与选股"])


# =========================================================================
# FR-06 & FR-09: 趋势周期、市场宽度、风格轮动与左侧/右侧双视角交易分析
# =========================================================================
@router.query(
    "/trend",
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetTrendOverviewResponse,
    response_model_exclude_unset=True,
)
async def get_trend_overview() -> dict[str, Any]:
    """获取多指数趋势周期、市场宽度曲线、宏观择时与风格轮动矩阵（FR-06 / OPT-07~10）。"""
    return await get_container().trend_sides_engine.get_trend_overview()


@router.query(
    "/macro",
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetMacroTimingOverviewResponse,
    response_model_exclude_unset=True,
)
async def get_macro_timing_overview() -> dict[str, Any]:
    """获取隔夜全球跨市场映射、沪深300股债性价比(ERP)、IF/IH/IC/IM期指基差与股债跷跷板全景（OPT-07 & OPT-08）。"""
    container = get_container()
    return await container.cache.singleflight("research:macro", container.macro_engine.get_macro_overview)


@router.query(
    "/cycle-resonance",
    columns=QUOTE_COLUMNS,
    response_model=responses.GetMarketCycleResonanceResponse,
    response_model_exclude_unset=True,
)
async def get_market_cycle_resonance() -> dict[str, Any]:
    """获取跨市场五维周期顶底共振温度计（情绪宽度/ETF期权PCR/中金所机构净单/国家队ETF/宏观ERP）。"""
    c = get_container()
    return await c.macro_engine.get_five_dim_cycle_resonance(options_engine=c.options_engine)


@router.query(
    "/left-right/{symbol}",
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetLeftRightAnalysisResponse,
    response_model_exclude_unset=True,
)
async def get_left_right_analysis(symbol: str) -> dict[str, Any]:
    """获取单只 A 股或场内 ETF 的左侧安全边际 vs 右侧趋势动量双视角深度分析（FR-09）。"""
    try:
        return await get_container().trend_sides_engine.analyze_left_right(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# =========================================================================
# FR-10 & FR-11: 国家队持仓穿透、三因子疑似护盘监测与各大宽基 ETF 资金流
# =========================================================================
@router.refreshable(
    "/national-etf",
    invalidates=["national-etf"],
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetNationalEtfOverviewResponse,
    response_model_exclude_unset=True,
)
async def get_national_etf_overview(
    focus_symbol: str = Query("510300.SH", description="查看份额-指数双轴曲线的焦点宽基 ETF 代码"),
    holder_category: str = Query("ALL", description="国家队机构类别筛选"),
    window_days: int = Query(250, ge=20, le=600, description="历史份额时间线回溯交易日窗口（如 60/120/250/500）"),
    report_period: str = Query("LATEST", description="国家队持仓报告期筛选（LATEST/ALL 或具体报告期）"),
) -> dict[str, Any]:
    """获取 18 大宽基 ETF 严格份额资金流矩阵、长周期历史曲线、三因子疑似护盘模型与多季度国家队持仓穿透。"""
    return await get_container().national_etf_engine.get_overview(
        focus_symbol=focus_symbol,
        holder_category=holder_category,
        window_days=window_days,
        report_period=report_period,
        force_refresh=not observing.get(),
    )


# =========================================================================
# FR-08: 消息面与舆情催化剂聚合引擎
# =========================================================================
@router.refreshable(
    "/news",
    invalidates=["news-feed"],
    columns=READ_COLUMNS,
    response_model=responses.GetNewsFeedResponse,
    response_model_exclude_unset=True,
)
async def get_news_feed(
    importance: str = Query("ALL", description="重要度过滤: ALL/S/A/B/C"),
    sentiment: str = Query("ALL", description="情绪倾向过滤: ALL/bullish/neutral/bearish"),
    source: str = Query("ALL", description="来源过滤: ALL/财联社电报/金十数据/上市公司公告/同花顺扶摇"),
    category: str = Query("ALL", description="分类过滤: ALL/宏观政策/公司公告/产业题材/外盘映射/市场快讯/盘面热度"),
    hide_noise: bool = Query(True, description="是否默认屏蔽纯盘面人气榜单播报"),
    keyword: str = Query("", description="全文或题材关键词"),
    symbol: str = Query("", description="关联个股代码过滤"),
    limit: int = Query(50, ge=5, le=120),
) -> dict[str, Any]:
    """获取财联社 + 金十数据 + 上市公司正式公告 + 扶摇热度四源去重消息面流（实时挂载关联股涨跌幅与热点题材异动前排映射）。"""
    c = get_container()
    feed = await c.news_engine.get_news_feed(
        importance=importance,
        sentiment=sentiment,
        source_filter=source,
        category=category,
        hide_noise=hide_noise,
        keyword=keyword,
        symbol=symbol,
        limit=limit,
        force_refresh=not observing.get(),
    )
    # 零额外外网请求：直接利用 MarketUniverseEngine 实时截面为每条资讯的关联股与题材挂载最新涨跌幅和异动前排股
    try:
        q_map = c.universe_engine.get_latest_quotes_map()
        micro_map = c.universe_engine.get_microstructure_map()
        _, ind_map = await c.universe_engine.get_name_and_industry_maps()
        if q_map:
            theme_hot_cache: dict[str, list[dict[str, Any]]] = {}
            for it in feed.get("items") or []:
                live_syms: list[dict[str, Any]] = []
                for sym_s in (it.get("symbols") or [])[:6]:
                    q = q_map.get(sym_s)
                    if q and q.price > 0:
                        m = micro_map.get(sym_s)
                        live_syms.append(
                            {
                                "symbol": sym_s,
                                "name": q.name,
                                "price": round(float(q.price), 2),
                                "pct_chg": round(float(q.pct_chg), 2),
                                "ret_3m": round(float(m.ret_3m), 2) if m else 0.0,
                                "is_limit_up": bool(m.is_at_limit_up) if m else False,
                            }
                        )
                it["live_symbols"] = live_syms
                # 针对 S/A 级催化，自动交叉映射该题材当前 3m 涨速最快/已涨停的 3 只前排股 + 1 只 20cm 弹性股
                hot_mapped: list[dict[str, Any]] = []
                if str(it.get("importance") or "") in ("S", "A"):
                    for th in (it.get("themes") or [])[:2]:
                        if th not in theme_hot_cache:
                            cands = []
                            for s_k, q_k in q_map.items():
                                if q_k.price <= 0 or "ST" in q_k.name.upper():
                                    continue
                                ind_k = ind_map.get(s_k, "")
                                if th in ind_k or (len(th) >= 2 and ind_k and ind_k in th):
                                    m_k = micro_map.get(s_k)
                                    cands.append(
                                        {
                                            "symbol": s_k,
                                            "name": q_k.name,
                                            "theme": th,
                                            "price": round(float(q_k.price), 2),
                                            "pct_chg": round(float(q_k.pct_chg), 2),
                                            "ret_3m": round(float(m_k.ret_3m), 2) if m_k else 0.0,
                                            "is_limit_up": bool(m_k.is_at_limit_up) if m_k else False,
                                            "is_20cm": s_k.startswith((CHINEXT_PREFIX, *STAR_PREFIXES)),
                                        }
                                    )
                            cands.sort(key=lambda x: (x["is_limit_up"], x["ret_3m"], x["pct_chg"]), reverse=True)
                            top3 = cands[:3]
                            p20 = next((x for x in cands if x["is_20cm"] and x not in top3), None)
                            theme_hot_cache[th] = [*top3, *([p20] if p20 else [])]
                        for hm in theme_hot_cache.get(th, []):
                            if all(x["symbol"] != hm["symbol"] for x in hot_mapped):
                                hot_mapped.append(hm)
                it["hot_mapped_stocks"] = hot_mapped[:4]
    except Exception:  # noqa: BLE001
        pass
    return feed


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
    origin: str | None = Field(
        default=None,
        pattern="^(manual|nl_screener|ai_assistant)$",
        description="策略创建来源: manual/nl_screener/ai_assistant",
    )
    nl_prompt: str | None = Field(default=None, max_length=1000, description="原始自然语言选股提示词")
    backtest_summary: dict[str, Any] | None = Field(
        default=None, description="仅页面保存已执行的回测摘要，助手不得代填成绩",
        json_schema_extra={"assistant_default_only": True},
    )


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


class PortfolioPositionPatchRequest(BaseModel):
    """局部修改本地模拟持仓（行内秒改止损/止盈/股数/备注，绝不误清其他字段）。"""

    shares: int | None = Field(default=None, gt=0)
    avg_cost: float | None = Field(default=None, gt=0)
    stop_loss: float | None = Field(default=None)
    clear_stop_loss: bool = False
    target_price: float | None = Field(default=None)
    clear_target_price: bool = False
    theme: str | None = Field(default=None, max_length=64)
    thesis: str | None = Field(default=None, max_length=255)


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


@router.query(
    "/screener/strategies",
    columns=STRATEGIES,
    response_model=responses.ListScreenerStrategiesResponse,
    response_model_exclude_unset=True,
)
async def list_screener_strategies() -> dict[str, Any]:
    """查询选股策略和因子可用范围，含内置策略、插件、自定义策略和字段字典。"""
    return await get_container().screener_engine.list_strategies()


@router.job(
    "/screener/run",
    preview=changes.strategy_job,
    columns=READ_COLUMNS,
    invalidates=["operation-jobs"],
    response_model=responses.RunScreenerResponse,
    response_model_exclude_unset=True,
)
async def run_screener(req: ScreenRunRequest) -> dict[str, Any]:
    """执行选股后台作业，按内置或自定义策略在股票池扫描选股，支持 A 股 T+1 次日开盘历史胜率验证（OPT-16 & OPT-17）。"""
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


@router.query(
    "/screener/macro-adaptive-profile",
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetMacroAdaptiveScreenerProfileResponse,
    response_model_exclude_unset=True,
)
async def get_macro_adaptive_screener_profile() -> dict[str, Any]:
    """获取基于当前全球宏观四象限、10Y TIPS、国内 5 维周期与行业 RRG 的自适应多因子推荐方案（P3）。"""
    return await get_container().fusion_engine.build_macro_adaptive_screener_profile()


@router.job(
    "/screener/multifactor",
    columns=READ_COLUMNS,
    invalidates=["operation-jobs"],
    response_model=responses.RunMultifactorScreenerResponse,
    response_model_exclude_unset=True,
)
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


@router.command(
    "/screener/strategies",
    method="POST",
    preview=changes.strategy,
    budget=lambda req: req.backtest_summary is None,
    invalidates=["screener-strategies", "dynamic-watchlist-groups", "dynamic-watchlist-items"],
    response_model=responses.SaveCustomStrategyResponse,
    response_model_exclude_unset=True,
)
async def save_custom_strategy(req: CustomStrategyRequest) -> dict[str, Any]:
    """保存用户自定义可视化 DSL 选股策略。"""
    try:
        return await get_container().screener_engine.save_custom_strategy(req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/screener/strategies/{strategy_id}", response_model=responses.DeleteCustomStrategyResponse, response_model_exclude_unset=True)
async def delete_custom_strategy(strategy_id: str) -> dict[str, Any]:
    """删除指定用户自定义策略。"""
    deleted = await get_container().screener_engine.delete_custom_strategy(strategy_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到该自定义策略")
    return {"deleted": True, "strategy_id": strategy_id}


# =========================================================================
# OPT-18 & OPT-19: 「以损定仓」测算器与本地隐私优先模拟组合风控账本
# =========================================================================
@router.compute(
    "/position-sizer",
    columns=QUOTE_COLUMNS,
    response_model=responses.CalculatePositionSizeResponse,
    response_model_exclude_unset=True,
)
async def calculate_position_size(req: PositionSizerRequest) -> dict[str, Any]:
    """根据资金、入场价和止损价测算仓位、股数及扣费后净盈亏比。"""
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


@router.query(
    "/portfolio",
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetSimulatedPortfolioResponse,
    response_model_exclude_unset=True,
)
async def get_simulated_portfolio() -> dict[str, Any]:
    """获取本地模拟持仓账本、实时浮动盈亏、方向集中度与情绪周期仓位纪律体检（OPT-18）。"""
    return await query_enriched_portfolio(get_container())


@router.query(
    "/portfolio/exit-coach",
    columns=READ_COLUMNS,
    response_model=responses.GetPortfolioExitCoachResponse,
    response_model_exclude_unset=True,
)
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


@router.post("/portfolio", response_model=responses.UpsertSimulatedPositionResponse, response_model_exclude_unset=True)
async def upsert_simulated_position(req: PortfolioPositionRequest) -> dict[str, Any]:
    """新增或更新一笔本地模拟持仓（同步返回含总闸门上限、止盈教练与集中度诊断的完整账本）。"""
    c = get_container()
    try:
        await c.risk_engine.upsert_position(
            raw_symbol=req.symbol,
            shares=req.shares,
            avg_cost=req.avg_cost,
            stop_loss=req.stop_loss,
            target_price=req.target_price,
            theme=req.theme,
            thesis=req.thesis,
        )
        return await query_enriched_portfolio(c)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/portfolio/{symbol}", response_model=responses.PatchSimulatedPositionResponse, response_model_exclude_unset=True)
async def patch_simulated_position(symbol: str, req: PortfolioPositionPatchRequest) -> dict[str, Any]:
    """盘中行内局部更新持仓止损价/止盈目标位/股数/备注（绝不静默清空未传入字段）。"""
    c = get_container()
    try:
        await c.risk_engine.patch_position(
            symbol,
            shares=req.shares,
            avg_cost=req.avg_cost,
            stop_loss=req.stop_loss,
            clear_stop_loss=req.clear_stop_loss,
            target_price=req.target_price,
            clear_target_price=req.clear_target_price,
            theme=req.theme,
            thesis=req.thesis,
        )
        return await query_enriched_portfolio(c)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/portfolio/{symbol}", response_model=responses.DeleteSimulatedPositionResponse, response_model_exclude_unset=True)
async def delete_simulated_position(symbol: str) -> dict[str, Any]:
    """删除指定本地模拟持仓记录。"""
    c = get_container()
    try:
        await c.risk_engine.delete_position(symbol)
        return await query_enriched_portfolio(c)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/portfolio/capital", response_model=responses.UpdatePortfolioCapitalResponse, response_model_exclude_unset=True)
async def update_portfolio_capital(req: PortfolioCapitalRequest) -> dict[str, Any]:
    """修改本地模拟账户总本金规模。"""
    c = get_container()
    try:
        await c.risk_engine.set_total_capital(req.total_capital)
        return await query_enriched_portfolio(c)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/trade-plan/adopt", response_model=responses.AdoptStockTradePlanResponse, response_model_exclude_unset=True)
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


@router.query(
    "/review/calendar",
    columns=RESEARCH_COLUMNS,
    response_model=responses.GetMonthlyReviewCalendarResponse,
    response_model_exclude_unset=True,
)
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


def within_backtest_budget(req):
    return (req.days <= 240 and req.universe_limit <= 160
            and all(len(getattr(req,k,None) or [])<=12 for k in ("stop_loss_values","hold_days_values")))


_EXIT_RULE_PATTERN = "^(none|close_below_ma20|close_below_ma10|rsi_overbought_80|boll_v2_sell)$"


class StrategyBacktestRequest(BaseModel):
    """组合级事件驱动回测实验室请求体（严格遵循 A 股 T+1/涨跌停/滑点佣金）。"""

    strategy_id: str | None = Field(default="builtin_vcp_squeeze_breakout")
    custom_dsl: dict[str, Any] | None = Field(default=None)
    custom_name: str | None = Field(default=None, max_length=80)
    days: int = Field(default=180, ge=40, le=500)
    max_positions: int = Field(default=5, ge=1, le=12)
    stop_loss_pct: float = Field(default=-6.0, ge=-20.0, le=-1.0)
    trailing_trigger_pct: float = Field(default=8.0, ge=2.0, le=50.0)
    trailing_drawdown_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    max_hold_days: int = Field(default=10, ge=2, le=60)
    fixed_horizon_only: bool = Field(default=False, description="仅按持有期收盘退出，关闭价格和指标退出")
    use_market_gate: bool = Field(default=True, description="沪深300跌破MA20时是否禁止开新仓")
    use_macro_vix_gate: bool = Field(default=False, description="跨市场宏观闸门：全球VIX≥26或国内情绪<25时禁止开新仓（P3）")
    exit_indicator_rule: str = Field(
        default="none",
        pattern=_EXIT_RULE_PATTERN,
        description="可选技术指标离场触发器",
    )
    initial_capital: float = Field(default=500_000.0, ge=10_000.0)
    universe_limit: int = Field(default=160, ge=30, le=300)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


class BacktestHeatmapRequest(BaseModel):
    """二维参数敏感性热力图请求体（止损阈值 × 持有周期）。"""

    strategy_id: str | None = Field(default="builtin_vcp_squeeze_breakout")
    custom_dsl: dict[str, Any] | None = Field(default=None)
    custom_name: str | None = Field(default=None, max_length=80)
    days: int = Field(default=180, ge=40, le=500)
    max_positions: int = Field(default=5, ge=1, le=12)
    trailing_trigger_pct: float = Field(default=8.0, ge=2.0, le=50.0)
    trailing_drawdown_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    use_market_gate: bool = Field(default=True)
    use_macro_vix_gate: bool = Field(default=False)
    exit_indicator_rule: str = Field(
        default="none",
        pattern=_EXIT_RULE_PATTERN,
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
    custom_name: str | None = Field(default=None, max_length=80)
    days: int = Field(default=240, ge=60, le=500)
    folds: int = Field(default=3, ge=2, le=5)
    max_positions: int = Field(default=5, ge=1, le=12)
    trailing_trigger_pct: float = Field(default=8.0, ge=2.0, le=50.0)
    trailing_drawdown_pct: float = Field(default=5.0, ge=1.0, le=25.0)
    use_market_gate: bool = Field(default=True)
    use_macro_vix_gate: bool = Field(default=False)
    exit_indicator_rule: str = Field(
        default="none",
        pattern=_EXIT_RULE_PATTERN,
    )
    initial_capital: float = Field(default=500_000.0, ge=10_000.0)
    universe_limit: int = Field(default=140, ge=30, le=260)
    slippage_bps: float = Field(default=10.0, ge=0.0, le=100.0)


@router.query(
    "/portfolio/executions",
    columns=EXECUTIONS,
    response_model=responses.ListTradeExecutionsResponse,
    response_model_exclude_unset=True,
)
async def list_trade_executions(
    limit: int = Query(120, ge=1, le=500),
    symbol: str | None = Query(default=None),
) -> dict[str, Any]:
    """查询本地模拟交易的成交记录，包括买入、卖出和做 T 流水。"""
    items = await get_container().portfolio_analytics.list_executions(limit=limit, symbol=symbol)
    return {"items": items, "count": len(items)}


@router.post("/portfolio/executions", response_model=responses.RecordTradeExecutionResponse, response_model_exclude_unset=True)
async def record_trade_execution(req: TradeExecutionCreateRequest) -> dict[str, Any]:
    """录入一笔分批买入/卖出/做T流水，自动估算印花税与佣金并同步持仓表。"""
    c = get_container()
    try:
        res = await c.portfolio_analytics.record_execution(**req.model_dump())
        return {"recorded": True, "execution": res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/portfolio/executions/import", response_model=responses.ImportTradeExecutionsCsvResponse, response_model_exclude_unset=True)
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


class TradeExecutionPatchRequest(BaseModel):
    """修订模拟交易成交流水请求体。"""

    price: float | None = Field(default=None, gt=0)
    shares: int | None = Field(default=None, gt=0)
    strategy_tag: str | None = Field(default=None, max_length=64)
    market_stage: str | None = Field(default=None, max_length=32)
    thesis: str | None = Field(default=None, max_length=255)


@router.patch("/portfolio/executions/{exec_id}", response_model=responses.PatchTradeExecutionResponse, response_model_exclude_unset=True)
async def patch_trade_execution(exec_id: int, req: TradeExecutionPatchRequest) -> dict[str, Any]:
    """修订指定模拟交割单流水（策略标签、情绪阶段、价格/股数与交易逻辑）。"""
    from app.storage.models import TradeExecution
    c = get_container()
    async with c.db.session() as sess:
        row = await sess.get(TradeExecution, exec_id)
        if row is None:
            raise HTTPException(status_code=404, detail="流水记录不存在")
        if req.price is not None:
            row.price = round(float(req.price), 4)
        if req.shares is not None:
            row.shares = int(req.shares)
        if req.strategy_tag is not None:
            row.strategy_tag = req.strategy_tag.strip()[:64] or "常规交易"
        if req.market_stage is not None:
            row.market_stage = req.market_stage.strip()[:32]
        if req.thesis is not None:
            row.thesis = req.thesis.strip()[:255]
        return {"updated": True, "id": row.id, "symbol": row.symbol}


@router.delete("/portfolio/executions/{exec_id}", response_model=responses.DeleteTradeExecutionResponse, response_model_exclude_unset=True)
async def delete_trade_execution(exec_id: int) -> dict[str, Any]:
    """删除指定模拟交易流水记录。"""
    ok = await get_container().portfolio_analytics.delete_execution(exec_id)
    if not ok:
        raise HTTPException(status_code=404, detail="流水记录不存在")
    return {"deleted": True, "id": exec_id}


@router.query(
    "/portfolio/analytics",
    columns=READ_COLUMNS,
    response_model=responses.GetPortfolioPerformanceAnalyticsResponse,
    response_model_exclude_unset=True,
)
async def get_portfolio_performance_analytics(
    window_days: int = Query(180, ge=20, le=750, description="净值曲线回溯交易日窗口"),
) -> dict[str, Any]:
    """获取模拟账户净值曲线 vs 沪深300、逐笔 MAE/MFE 偏移、策略/情绪归因与个人行为毒瘤诊断。"""
    return await get_container().portfolio_analytics.get_performance_analytics(
        window_days=window_days
    )


@router.job(
    "/backtest/run",
    preview=changes.strategy_job,
    columns=READ_COLUMNS,
    budget=within_backtest_budget,
    invalidates=["operation-jobs"],
    response_model=responses.RunStrategyPortfolioBacktestResponse,
    response_model_exclude_unset=True,
)
async def run_strategy_portfolio_backtest(req: StrategyBacktestRequest) -> dict[str, Any]:
    """运行组合级事件驱动 A 股历史回测（严格 T+1、一字涨跌停过滤、硬止损、移动止盈、指标离场与大盘 MA20 闸门）。"""
    try:
        return await get_container().backtest_engine.run_backtest(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.job(
    "/backtest/heatmap",
    preview=changes.strategy_job,
    columns=READ_COLUMNS,
    budget=within_backtest_budget,
    invalidates=["operation-jobs"],
    response_model=responses.RunStrategyParameterHeatmapResponse,
    response_model_exclude_unset=True,
)
async def run_strategy_parameter_heatmap(req: BacktestHeatmapRequest) -> dict[str, Any]:
    """运行二维参数敏感性热力图（硬止损 × 最长持有天数），鉴别参数高原与过拟合孤岛。"""
    try:
        return await get_container().backtest_engine.run_parameter_heatmap(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.job(
    "/backtest/walk-forward",
    preview=changes.strategy_job,
    columns=READ_COLUMNS,
    budget=within_backtest_budget,
    invalidates=["operation-jobs"],
    response_model=responses.RunStrategyWalkForwardResponse,
    response_model_exclude_unset=True,
)
async def run_strategy_walk_forward(req: BacktestWalkForwardRequest) -> dict[str, Any]:
    """运行多折滚动 Walk-Forward 样本内寻优与样本外盲测，量化评估策略过拟合衰减。"""
    try:
        return await get_container().backtest_engine.run_walk_forward_validation(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
