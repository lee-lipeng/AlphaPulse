"""行情、标的检索与技术分析 K 线接口（/api/v1/market）。"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from loguru import logger

from app.container import get_container
from app.core.calendar import trading_calendar
from app.core.symbol import normalize_symbol
from app.engines.market_insight import build_deep_market_insight
from app.engines.sentiment_reconciler import reconcile_sentiment_history
from app.engines.workbench_hub import (
    build_command_deck,
    build_stock_workspace,
    get_theme_leaders,
    match_history_rhymes,
)
from app.providers.router import AllProvidersFailedError
from app.schemas import market as responses
from app.tools.facade import (
    query_core_indices,
    query_intraday_ticks,
    query_kline_with_indicators,
    query_multi_period_resonance,
    query_search_securities,
    query_stock_fundamentals,
)

router = APIRouter(prefix="/market", tags=["行情与技术分析"])


@router.get("/indices", response_model=responses.GetCoreIndicesResponse, response_model_exclude_unset=True)
async def get_core_indices() -> dict[str, Any]:
    """获取 A 股核心大盘与宽基指数实时快照（带 5 秒热缓存保护）。"""
    c = get_container()
    try:
        return await query_core_indices(c)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/breadth-distribution", response_model=responses.GetMarketBreadthDistributionResponse, response_model_exclude_unset=True)
async def get_market_breadth_distribution(
    refresh: bool = Query(False, description="是否强制刷新全市场 5300+ 横截面快照"),
    exclude_st: bool = Query(True, description="是否默认剔除 ST/*ST（与连板情绪及复盘保持口径一致）"),
) -> dict[str, Any]:
    """获取全市场 5300+ A 股 11 档涨跌分布直方图、涨跌幅中位数、黄白线剪刀差与主线拥挤度（OPT-01 & OPT-09 & OPT-10）。"""
    c = get_container()
    return await c.universe_engine.get_market_breadth_distribution(
        exclude_st=exclude_st, force_refresh=refresh
    )


@router.post("/sync-eod", response_model=responses.TriggerEodLakeSyncResponse, response_model_exclude_unset=True)
async def trigger_eod_lake_sync() -> dict[str, Any]:
    """手动触发全市场 5300+ A 股当日 OHLCV 与估值市值批量落湖，并联动刷新宽度与情绪周期（OPT-01）。"""
    c = get_container()
    res = await c.universe_engine.persist_eod_snapshot_to_lake(allow_intraday=True)
    # 联动刷新市场宽度与历史情绪缓存，避免同步后宽度仍滞后
    try:
        from app.engines.auto_sync import compute_market_breadth_from_lake

        await c.lake.run_async(lambda: compute_market_breadth_from_lake(c, lookback_days=35))
        await c.cache.invalidate_prefix("market:deep_insight:")
        await c.cache.invalidate_prefix("phase3:trend_overview")
        await c.cache.invalidate_prefix("trend_sides:")
        await c.cache.invalidate_prefix("phase3:left_right:")
    except Exception:  # noqa: BLE001
        pass
    return res


@router.get("/auto-sync-status", response_model=responses.GetAutoSyncStatusResponse, response_model_exclude_unset=True)
async def get_auto_sync_status() -> dict[str, Any]:
    """查询全链路行情自动入库运行状态及各核心表的最新覆盖日期。"""
    return await get_container().auto_sync.get_status()


@router.post("/auto-sync-now", response_model=responses.TriggerAutoSyncNowResponse, response_model_exclude_unset=True)
async def trigger_auto_sync_now(
    force: bool = Query(False, description="是否强制重新核验全部环节"),
) -> dict[str, Any]:
    """可选手动触发一次后台全链路自动入库追平（默认系统已于启动、盘后与每30分钟自动执行）。"""
    return await get_container().auto_sync.run_catchup_cycle(force=force, reason="manual")


@router.get("/risk-radar/{symbol}", response_model=responses.GetStockRiskRadarResponse, response_model_exclude_unset=True)
async def get_stock_risk_radar(symbol: str) -> dict[str, Any]:
    """获取单只标的巨潮资讯（CNINFO）正式公告与红/黄/绿三级排雷诊断（OPT-15）。"""
    c = get_container()
    try:
        return await c.risk_engine.scan_stock_risk(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/quotes", response_model=responses.GetBatchQuotesResponse, response_model_exclude_unset=True)
async def get_batch_quotes(
    symbols: str = Query(..., description="逗号分隔的证券代码列表，例如 600519.SH,300750.SZ"),
) -> dict[str, Any]:
    """批量获取指定证券实时盘口快照。"""
    c = get_container()
    raw_list = [s.strip() for s in symbols.split(",") if s.strip()]
    if not raw_list:
        return {"source": "none", "items": []}
    if len(raw_list) > 120:
        raise HTTPException(status_code=400, detail="单次批量查询上限为 120 只标的")

    try:
        std_list = [normalize_symbol(s).standard for s in raw_list]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        quotes, source = await c.data_router.fetch_spot_quotes(
            std_list, require_orderbook=len(std_list) <= 30
        )
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "source": source,
        "session": trading_calendar.get_session().value,
        "items": [q.model_dump(mode="json") for q in quotes],
    }


@router.get("/search", response_model=responses.SearchSecuritiesResponse, response_model_exclude_unset=True)
async def search_securities(
    q: str = Query("", description="支持代码、中文名称或拼音首字母或全拼，如 gzmt / guizhoumaotai / 600519 / 茅台"),
    limit: int = Query(20, ge=1, le=50),
    as_of: Annotated[date | None, Query(description="按指定日期的上市区间搜索；简称取本地目录")] = None,
    include_inactive: bool = Query(False, description="包括已终止上市等历史代码"),
) -> dict[str, Any]:
    """全局极速证券搜索接口（服务于 Ctrl+K 命令面板与自选添加）。"""
    c = get_container()
    # 只合并同时在途的相同检索，资料同步完成后不复用旧结果。
    res = await c.cache.singleflight(
        f"market:search:{as_of}:{include_inactive}:{limit}:{q.strip()}",
        lambda: query_search_securities(c, q=q, limit=limit, as_of=as_of, include_inactive=include_inactive),
    )
    return {"items": res["items"]}


@router.get("/kline/{symbol}", response_model=responses.GetKlineWithIndicatorsResponse, response_model_exclude_unset=True)
async def get_kline_with_indicators(
    symbol: str,
    period: str = Query(
        "day",
        pattern="^(1m|5m|15m|30m|60m|day|week|month)$",
        description="K线周期: 1m(分时含VWAP)/5m/15m/30m/60m/day/week/month",
    ),
    limit: int = Query(240, ge=30, le=1000, description="返回 K 线根数"),
    adjust: str = Query("qfq", pattern="^(qfq|hfq|none)$", description="复权方式: qfq/hfq/none"),
    force_refresh: bool = Query(False, description="是否强制向免费数据源刷新历史K线"),
) -> dict[str, Any]:
    """获取指定标的多周期 K 线（含分时 VWAP）、全套技术指标、五档盘口、公告排雷与事件打点（OPT-13/14/15）。"""
    c = get_container()
    try:
        return await query_kline_with_indicators(
            c,
            symbol=symbol,
            period=period,
            limit=limit,
            adjust=adjust,
            force_refresh=force_refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AllProvidersFailedError:
        raise
    except Exception as exc:
        logger.exception(f"K 线计算或获取异常 [{symbol} {period}]: {exc}")
        raise HTTPException(status_code=503, detail=f"K 线数据获取失败 ({period}): {exc}") from exc


@router.get("/ticks/{symbol}", response_model=responses.GetIntradayTicksResponse, response_model_exclude_unset=True)
async def get_intraday_ticks(
    symbol: str,
    limit: int = Query(50, ge=10, le=100, description="返回最新分笔成交条数"),
) -> dict[str, Any]:
    """获取个股当日最新逐笔成交与主力大单流（DATA-COMP-02，免 Key 公开源，无数据返回空列表绝不伪造）。"""
    c = get_container()
    try:
        raw_res = await query_intraday_ticks(c, symbol=symbol, limit=limit)
        # 浅拷贝避免原地篡改 MemoryTTLCache 中的共享缓存字典
        res = dict(raw_res)
        std_sym = normalize_symbol(symbol).standard
        res["seal_history"] = c.universe_engine.get_seal_history(std_sym)
        # 累计主动大单净流入曲线（用于个股分时微结构副图；读取 items 且兼容大单标记 is_large）
        cum_net_wan = 0.0
        flow_curve: list[dict[str, Any]] = []
        raw_items = res.get("items") or res.get("ticks") or []
        for tk in reversed(raw_items):
            amt_wan = float(tk.get("amount") or 0.0) / 1e4
            side = str(tk.get("side") or "")
            if side == "B":
                cum_net_wan += amt_wan
            elif side == "S":
                cum_net_wan -= amt_wan
            flow_curve.append(
                {
                    "time": str(tk.get("time") or ""),
                    "cum_net_wan": round(cum_net_wan, 1),
                    "is_big": bool(tk.get("is_large") or tk.get("is_big")),
                }
            )
        res["large_flow_curve"] = flow_curve
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/trade-plan/{symbol}", response_model=responses.GetStockTradePlanResponse, response_model_exclude_unset=True)
async def get_stock_trade_plan(symbol: str) -> dict[str, Any]:
    """获取个股一站式结构化交易作战卡（ADVICE-01：融合大盘闸门+主线身位+三档量化价位带+T+1风险）。"""
    c = get_container()
    try:
        return await c.trade_advisor.build_stock_trade_plan(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/pre-trade-check/{symbol}", response_model=responses.RunPreTradeChecklistResponse, response_model_exclude_unset=True)
async def run_pre_trade_checklist(
    symbol: str,
    entry_price: float | None = Query(default=None, gt=0, description="计划买入价（可选，默认现价）"),
    stop_loss: float | None = Query(default=None, gt=0, description="计划止损价（可选）"),
    target_price: float | None = Query(default=None, gt=0, description="计划目标价（可选）"),
    planned_amount: float | None = Query(default=None, gt=0, description="计划投入金额（元，可选）"),
) -> dict[str, Any]:
    """执行买前 6 项反冲动风控体检（闸门/排雷/盈亏比与套牢盘/集中度/衍生品资金画像/上头守护）。"""
    c = get_container()
    try:
        return await c.trade_advisor.run_pre_trade_checklist(
            raw_symbol=symbol,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_price=target_price,
            planned_amount=planned_amount,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/resonance/{symbol}", response_model=responses.GetMultiPeriodResonanceResponse, response_model_exclude_unset=True)
async def get_multi_period_resonance(symbol: str) -> dict[str, Any]:
    """并发轻量汇总标的五重多周期共振状态条（周线 / 日线 / 60m MACD / 15m 动能 / 分时相对 VWAP，FIX-08）。"""
    c = get_container()
    try:
        return await query_multi_period_resonance(c, symbol=symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/fundamentals/{symbol}", response_model=responses.GetStockFundamentalsResponse, response_model_exclude_unset=True)
async def get_stock_fundamentals(symbol: str) -> dict[str, Any]:
    """获取个股实时估值（PE/PB/PS/PCF）与最新财报核心指标（优先同花顺扶摇官方估值与财报接口）。"""
    c = get_container()
    try:
        return await query_stock_fundamentals(c, symbol=symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/command-deck", response_model=responses.GetCommandDeckResponse, response_model_exclude_unset=True)
async def get_command_deck() -> dict[str, Any]:
    """首页交易时钟智能驾驶舱聚合接口（按盘前/竞价/盘中/尾盘/盘后动态切换作战焦点）。"""
    return await build_command_deck(get_container())


@router.get("/stock-workspace/{symbol}", response_model=responses.GetStockWorkspaceResponse, response_model_exclude_unset=True)
async def get_stock_workspace(
    symbol: str,
    period: str = Query("day", pattern="^(1m|5m|15m|30m|60m|day|week|month)$"),
    limit: int = Query(240, ge=30, le=1000),
    adjust: str = Query("qfq", pattern="^(qfq|hfq|none)$"),
    force_refresh: bool = Query(False),
) -> dict[str, Any]:
    """个股一站式决策舱聚合接口（单次返回 K线+基本面+五周期共振+作战卡+账户本金）。"""
    try:
        return await build_stock_workspace(
            get_container(),
            symbol=symbol,
            period=period,
            limit=limit,
            adjust=adjust,
            force_refresh=force_refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/history-rhymes/{symbol}", response_model=responses.GetHistoryRhymesResponse, response_model_exclude_unset=True)
async def get_history_rhymes(
    symbol: str,
    window: int = Query(20, ge=10, le=40, description="用于相似形态匹配的回看 K 线窗口（交易日）"),
    forward_days: int = Query(10, ge=5, le=20, description="匹配样本后续走势观察窗口（交易日）"),
    top_k: int = Query(5, ge=3, le=8, description="返回最相似历史样本条数"),
) -> dict[str, Any]:
    """本地 DuckDB 历史相似 K 线与量价形态匹配器（纯 NumPy 毫秒级 T+3/5/10 真实收益扇形）。"""
    try:
        return await match_history_rhymes(
            get_container(),
            raw_symbol=symbol,
            window=window,
            forward_days=forward_days,
            top_k=top_k,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/theme-leaders", response_model=responses.GetSameThemeLeadersResponse, response_model_exclude_unset=True)
async def get_same_theme_leaders(
    concept: str = Query("", description="题材/行业名称（留空时根据 symbol 自动推断主题材）"),
    symbol: str = Query("", description="参考焦点个股代码（用于标注当前标的身位与龙头差距）"),
    limit: int = Query(16, ge=5, le=40),
) -> dict[str, Any]:
    """同题材四维身位比价雷达（涨停前排 / 20cm 弹性先锋 / 容量中军 / 后排跟随）。"""
    try:
        return await get_theme_leaders(
            get_container(),
            concept=concept,
            symbol=symbol,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/deep-insight", response_model=responses.GetDeepMarketInsightResponse, response_model_exclude_unset=True)
async def get_deep_market_insight(
    trade_date: str | None = Query(default=None, description="可选指定历史交易日 YYYY-MM-DD，留空默认最新"),
    lookback_days: int = Query(25, ge=10, le=60, description="历史走势回看交易日数"),
) -> dict[str, Any]:
    """跨日行情深度研判（融合近5/10/20/60日指数趋势量价、情绪周期演化、指数与情绪背离、5日题材延续性与大资金动向）。"""
    return await build_deep_market_insight(
        get_container(),
        trade_date=trade_date,
        lookback_days=lookback_days,
    )


@router.post("/reconcile-sentiment", response_model=responses.TriggerReconcileSentimentResponse, response_model_exclude_unset=True)
async def trigger_reconcile_sentiment(
    force: bool = Query(True, description="是否强制重新核验最近官方四池与全市场日线情绪数据"),
    lookback_days: int = Query(45, ge=15, le=90, description="校准回看交易日数"),
) -> dict[str, Any]:
    """手动触发历史情绪周期零虚构校准（清洗脏行 + 官方四池核验 + 本地 5300 股日线精算）。"""
    c = get_container()
    await c.cache.delete("sentiment_reconciler:checked")
    return await reconcile_sentiment_history(c, lookback_days=lookback_days, force=force)


@router.get("/cross-layer-resonance", response_model=responses.GetCrossLayerResonanceResponse, response_model_exclude_unset=True)
async def get_cross_layer_resonance(
    force_refresh: bool = Query(False, description="是否跳过 30s 缓存强制实时重算 6 层共振矩阵"),
) -> dict[str, Any]:
    """全市场六层资金流向与风偏共振/背离雷达 + 72h 事件窗口风险护栏（P1 决策总控中枢）。"""
    return await get_container().fusion_engine.get_cross_layer_resonance(force_refresh=force_refresh)


@router.get("/stock-hologram/{symbol}", response_model=responses.GetStockHologramResponse, response_model_exclude_unset=True)
async def get_stock_hologram(
    symbol: str,
    planned_amount_yuan: float = Query(50_000.0, ge=0.0, le=100_000_000.0, description="拟买入金额（元），用于买前组合边际相关性与仓位冲击测算"),
) -> dict[str, Any]:
    """个股八维全息评分雷达（全球宏观/行业RRG/72h催化/情绪/技术/排雷/衍生品/组合适配）与买前组合压力测试（P2）。"""
    return await get_container().fusion_engine.build_stock_hologram(
        symbol, planned_amount_yuan=planned_amount_yuan
    )


@router.get("/macro-analogues", response_model=responses.GetMacroMarketAnaloguesResponse, response_model_exclude_unset=True)
async def get_macro_market_analogues(
    top_k: int = Query(5, ge=3, le=10, description="返回最相似历史窗口个数"),
    forward_days: int = Query(20, ge=5, le=60, description="后验大类资产收益统计交易日数"),
) -> dict[str, Any]:
    """多维跨市场历史状态相似窗口检索（全球VIX/10Y TIPS/铜金比 + 国内ERP/宽度/情绪联合匹配，P3）。"""
    return await get_container().fusion_engine.find_macro_market_analogues(
        top_k=top_k, forward_days=forward_days
    )
