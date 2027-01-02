"""行情、标的检索与技术分析 K 线接口（/api/v1/market）。"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import HTTPException, Query
from loguru import logger

from app.container import get_container
from app.core.calendar import latest_closed_trading_day, trading_calendar
from app.core.symbol import normalize_symbol
from app.domains.fields import MARKET_COLUMNS, QUOTE_COLUMNS, READ_COLUMNS
from app.engines.market_insight import build_deep_market_insight
from app.engines.sentiment_reconciler import reconcile_sentiment_history
from app.engines.workbench_hub import (
    build_command_deck,
    build_stock_workspace,
    get_theme_leaders,
    match_history_rhymes,
)
from app.operations import QueryRouter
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

router = QueryRouter(prefix="/market", tags=["行情与技术分析"])


@router.query(
    "/indices",
    columns=QUOTE_COLUMNS,
    external=True,
    response_model=responses.GetCoreIndicesResponse,
    response_model_exclude_unset=True,
)
async def get_core_indices() -> dict[str, Any]:
    """查询上证指数、深证成指、创业板指等核心指数的实时点位和涨跌幅。"""
    c = get_container()
    try:
        return await query_core_indices(c)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.query(
    "/breadth-distribution",
    publish_tool=True,
    columns=MARKET_COLUMNS,
    response_model=responses.GetMarketBreadthDistributionResponse,
    response_model_exclude_unset=True,
)
async def get_market_breadth_distribution(
    refresh: bool = Query(False, description="是否强制刷新全市场 5300+ 横截面快照"),
    exclude_st: bool = Query(True, description="涨跌统计口径，true 剔除 ST 和 *ST，false 含 ST 和 *ST"),
) -> dict[str, Any]:
    """获取全市场 5300+ A 股 11 档涨跌分布直方图、涨跌幅中位数、黄白线剪刀差与主线拥挤度（OPT-01 & OPT-09 & OPT-10）。"""
    c = get_container()
    return await c.universe_engine.get_market_breadth_distribution(
        exclude_st=exclude_st, force_refresh=refresh
    )


async def sync_close_snapshot(container) -> dict[str, Any]:
    """两个手工入口共享终盘校验，跳过和无可核验行情都不能作为成功回执。"""
    result = await container.universe_engine.persist_eod_snapshot_to_lake()
    if result["source"].startswith("skipped_"):
        raise HTTPException(409, "当前尚未收盘，请在交易日盘后结算完成后重试")
    has_valid_bars = result.get("synced_bars") or result.get("existing_bars")
    if result["source"] == "unavailable" or not result["synced_valuations"] or not has_valid_bars:
        raise HTTPException(409, "未取得覆盖完整且交易时间可核验的终盘行情与有效日线，请在盘后结算完成后重试")
    return result


@router.job(
    "/sync-eod",
    columns=READ_COLUMNS,
    invalidates=[
        "breadth-distribution",
        "deep-market-insight",
        "core-indices",
        "system-lake-health",
        "equity-turnovers",
    ],
    response_model=responses.TriggerEodLakeSyncResponse,
    response_model_exclude_unset=True,
)
async def trigger_eod_lake_sync() -> dict[str, Any]:
    """行情模块同步盘后全市场 A 股日线和估值，并重新计算市场宽度。"""
    c = get_container()
    res = await sync_close_snapshot(c)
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


@router.query(
    "/auto-sync-status",
    columns=READ_COLUMNS,
    response_model=responses.GetAutoSyncStatusResponse,
    response_model_exclude_unset=True,
)
async def get_auto_sync_status() -> dict[str, Any]:
    """查询全链路行情自动入库运行状态及各核心表的最新覆盖日期。"""
    return await get_container().auto_sync.get_status()


@router.job(
    "/auto-sync-now",
    columns=READ_COLUMNS,
    invalidates=["auto-sync-status", "system-lake-health", "equity-turnovers"],
    response_model=responses.GetAutoSyncStatusResponse,
    response_model_exclude_unset=True,
)
async def trigger_auto_sync_now(
    force: bool = Query(False, description="是否强制重新核验全部环节"),
) -> dict[str, Any]:
    """立即同步行情并补齐本地数据。系统也会在启动、盘后与每 30 分钟自动执行。"""
    return await get_container().auto_sync.run_catchup_cycle(force=force, reason="manual")


@router.query(
    "/risk-radar/{symbol}",
    publish_tool=True,
    columns=READ_COLUMNS,
    response_model=responses.GetStockRiskRadarResponse,
    response_model_exclude_unset=True,
)
async def get_stock_risk_radar(symbol: str) -> dict[str, Any]:
    """获取单只标的巨潮资讯（CNINFO）正式公告与红/黄/绿三级排雷诊断（OPT-15）。"""
    c = get_container()
    try:
        return await c.risk_engine.scan_stock_risk(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _batch_symbols(symbols: str, *, equities_only: bool = False) -> list[str]:
    raw = [s.strip() for s in symbols.split(",") if s.strip()]
    if len(raw) > 120:
        raise HTTPException(status_code=400, detail="单次批量查询上限为 120 只标的")
    try:
        normalized = [normalize_symbol(s) for s in raw]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if equities_only and (not normalized or any(not s.is_a_share for s in normalized)):
        raise HTTPException(status_code=400, detail="成交分项仅支持沪深北 A 股，请提供有效股票代码")
    return [s.standard for s in normalized]


@router.query(
    "/equity-turnovers",
    external=True,
    response_model=responses.EquityTurnoversResponse,
    response_model_exclude_unset=True,
)
async def get_equity_turnovers(
    symbols: str = Query(..., max_length=1600, examples=["600519.SH"], description="逗号分隔的沪深北 A 股代码，最多 120 只"),
    trade_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="交易日 YYYY-MM-DD，默认最近已收盘日"),
) -> dict[str, Any]:
    """查询 A 股盘后归档的竞价、盘后定价、大宗交易、全天成交量额及来源精度。仅有汇总，未提供成交笔数。缺项不代表零，禁止把分项与全天合计相加。"""
    codes = list(dict.fromkeys(_batch_symbols(symbols, equities_only=True)))
    latest = latest_closed_trading_day()
    try:
        day = date.fromisoformat(trade_date) if trade_date is not None else latest
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="交易日格式应为 YYYY-MM-DD") from exc
    if day > latest or not trading_calendar.is_trading_day(day):
        raise HTTPException(status_code=400, detail="请选择已收盘的交易日")
    lake = get_container().lake
    rows = await lake.run_read_async(lake.get_equity_turnovers, day, codes)
    seen = {r["symbol"] for r in rows}
    return {
        "trade_date": day.isoformat(),
        "items": rows,
        "missing_symbols": [s for s in codes if s not in seen],
        "note": (
            "量为股，额为元。仅有分项汇总，无法得知成交笔数。量价相符只验证合计金额，不能确认单笔成交。"
            "auction 为竞价，after_hours 为盘后定价，block 为大宗，"
            "daily_total 已含分项，切勿重复相加。沪深大宗及深市日报按百股、百元披露，"
            "北交所大宗金额按逐笔实际成交价和股数汇总。有额但量取整为零表示不足一个披露单位。"
            "缺项表示未取得披露或尚未归档。"
        ),
    }


@router.query(
    "/quotes",
    columns=QUOTE_COLUMNS,
    external=True,
    response_model=responses.GetBatchQuotesResponse,
    response_model_exclude_unset=True,
)
async def get_batch_quotes(
    symbols: str = Query(
        ..., max_length=1600, examples=["600519.SH"], description="逗号分隔，最多120只证券，例如 600519.SH,300750.SZ"
    ),
) -> dict[str, Any]:
    """批量获取实时盘口、最新价、昨收、涨跌幅、成交量额和盘后定价。成交口径见 turnover_scope，行情源时间见 exchange_timestamp。updated_at 仅为展示时刻。"""
    c = get_container()
    std_list = _batch_symbols(symbols)
    if not std_list:
        return {"source": "none", "items": []}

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


@router.query(
    "/search",
    columns=QUOTE_COLUMNS,
    external=True,
    response_model=responses.SearchSecuritiesResponse,
    response_model_exclude_unset=True,
)
async def search_securities(
    q: str = Query("", description="支持代码、中文名称或拼音首字母或全拼，如 gzmt / guizhoumaotai / 600519 / 茅台"),
    limit: int = Query(20, ge=1, le=50),
    as_of: Annotated[date | None, Query(description="按指定日期的上市区间搜索；简称取本地目录")] = None,
    include_inactive: bool = Query(False, description="包括已终止上市等历史代码"),
) -> dict[str, Any]:
    """按股票名称、拼音或证券代码搜索股票和指数。"""
    c = get_container()
    # 只合并同时在途的相同检索，资料同步完成后不复用旧结果。
    res = await c.cache.singleflight(
        f"market:search:{as_of}:{include_inactive}:{limit}:{q.strip()}",
        lambda: query_search_securities(c, q=q, limit=limit, as_of=as_of, include_inactive=include_inactive),
    )
    return {"items": res["items"]}


@router.query(
    "/kline/{symbol}",
    publish_tool=True,
    columns=MARKET_COLUMNS,
    response_model=responses.GetKlineWithIndicatorsResponse,
    response_model_exclude_unset=True,
)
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
    """查询股票的日 K 线和均线，提供周线、月线及分钟线，包含均线等技术指标、分时 VWAP、五档盘口和公告事件，K 线与指标按时间升序，末项为最新。"""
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


@router.query(
    "/ticks/{symbol}",
    publish_tool=True,
    columns=QUOTE_COLUMNS,
    response_model=responses.GetIntradayTicksResponse,
    response_model_exclude_unset=True,
)
async def get_intraday_ticks(
    symbol: str,
    limit: int = Query(50, ge=10, le=100, description="返回最新分笔成交条数"),
) -> dict[str, Any]:
    """查询最新分笔成交、封单轨迹和样本内大单净额。未披露日期或金额时保留空值，手数可能取整。"""
    c = get_container()
    try:
        res = await query_intraday_ticks(c, symbol=symbol, limit=limit)
        # 跨日切换时引擎可能尚未采到新一帧，不能混入上一交易日的封单。
        day = res["trade_date"] or trading_calendar.effective_quote_datetime().date().isoformat()
        res["seal_history"] = c.universe_engine.get_seal_history(res["symbol"], trade_date=day)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.query(
    "/trade-plan/{symbol}",
    columns=READ_COLUMNS,
    response_model=responses.GetStockTradePlanResponse,
    response_model_exclude_unset=True,
)
async def get_stock_trade_plan(symbol: str) -> dict[str, Any]:
    """获取个股一站式结构化交易作战卡（ADVICE-01：融合大盘闸门+主线身位+三档量化价位带+T+1风险）。"""
    c = get_container()
    try:
        return await c.trade_advisor.build_stock_trade_plan(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.query(
    "/pre-trade-check/{symbol}",
    columns=READ_COLUMNS,
    response_model=responses.RunPreTradeChecklistResponse,
    response_model_exclude_unset=True,
)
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


@router.query(
    "/resonance/{symbol}",
    publish_tool=True,
    columns=QUOTE_COLUMNS,
    response_model=responses.GetMultiPeriodResonanceResponse,
    response_model_exclude_unset=True,
)
async def get_multi_period_resonance(symbol: str) -> dict[str, Any]:
    """并发轻量汇总标的五重多周期共振状态条（周线 / 日线 / 60m MACD / 15m 动能 / 分时相对 VWAP，FIX-08）。"""
    c = get_container()
    try:
        return await query_multi_period_resonance(c, symbol=symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.query(
    "/fundamentals/{symbol}",
    publish_tool=True,
    columns=QUOTE_COLUMNS,
    response_model=responses.GetStockFundamentalsResponse,
    response_model_exclude_unset=True,
)
async def get_stock_fundamentals(symbol: str) -> dict[str, Any]:
    """获取个股实时估值（PE/PB/PS/PCF）与最新财报核心指标（优先同花顺扶摇官方估值与财报接口）。"""
    c = get_container()
    try:
        return await query_stock_fundamentals(c, symbol=symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.query(
    "/command-deck",
    columns=READ_COLUMNS,
    response_model=responses.GetCommandDeckResponse,
    response_model_exclude_unset=True,
)
async def get_command_deck() -> dict[str, Any]:
    """首页驾驶舱，汇总时钟、仓位、信号和剔除 ST 的短线情绪。涨跌样本由涨跌分布查询提供。"""
    return await build_command_deck(get_container())


@router.query(
    "/stock-workspace/{symbol}",
    columns=MARKET_COLUMNS,
    response_model=responses.GetStockWorkspaceResponse,
    response_model_exclude_unset=True,
)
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


@router.query(
    "/history-rhymes/{symbol}",
    columns=MARKET_COLUMNS,
    response_model=responses.GetHistoryRhymesResponse,
    response_model_exclude_unset=True,
)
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


@router.query(
    "/theme-leaders",
    publish_tool=True,
    columns=QUOTE_COLUMNS,
    response_model=responses.GetSameThemeLeadersResponse,
    response_model_exclude_unset=True,
)
async def get_same_theme_leaders(
    concept: str = Query("", description="题材/行业名称（留空时根据 symbol 自动推断主题材）"),
    symbol: str = Query("", description="参考焦点个股代码（用于标注当前标的身位与龙头差距）"),
    limit: int = Query(16, ge=5, le=40),
) -> dict[str, Any]:
    """查询同题材龙头、中军和跟随股，未指定题材和证券时选择有成分股可比较的资金净流入领先板块。"""
    try:
        return await get_theme_leaders(
            get_container(),
            concept=concept,
            symbol=symbol,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.query(
    "/deep-insight",
    columns=MARKET_COLUMNS,
    response_model=responses.GetDeepMarketInsightResponse,
    response_model_exclude_unset=True,
)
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


@router.job(
    "/reconcile-sentiment",
    columns=READ_COLUMNS,
    invalidates=["sentiment-ladder"],
    response_model=responses.TriggerReconcileSentimentResponse,
    response_model_exclude_unset=True,
)
async def trigger_reconcile_sentiment(
    force: bool = Query(True, description="是否强制重新核验最近官方四池与全市场日线情绪数据"),
    lookback_days: int = Query(45, ge=15, le=90, description="校准回看交易日数"),
) -> dict[str, Any]:
    """校准历史市场情绪数据。清理异常记录，核对官方四池与本地日线。"""
    c = get_container()
    await c.cache.delete("sentiment_reconciler:checked")
    return await reconcile_sentiment_history(c, lookback_days=lookback_days, force=force)


@router.query(
    "/cross-layer-resonance",
    columns=MARKET_COLUMNS,
    response_model=responses.GetCrossLayerResonanceResponse,
    response_model_exclude_unset=True,
)
async def get_cross_layer_resonance(
    force_refresh: bool = Query(False, description="是否跳过 30s 缓存强制实时重算 6 层共振矩阵"),
) -> dict[str, Any]:
    """全市场六层资金流向与风偏共振/背离雷达 + 72h 事件窗口风险护栏（P1 决策总控中枢）。"""
    return await get_container().fusion_engine.get_cross_layer_resonance(force_refresh=force_refresh)


@router.query(
    "/stock-hologram/{symbol}",
    columns=MARKET_COLUMNS,
    response_model=responses.GetStockHologramResponse,
    response_model_exclude_unset=True,
)
async def get_stock_hologram(
    symbol: str,
    planned_amount_yuan: float = Query(50_000.0, ge=0.0, le=100_000_000.0, description="拟买入金额（元），用于买前组合边际相关性与仓位冲击测算"),
) -> dict[str, Any]:
    """个股八维全息评分雷达（全球宏观/行业RRG/72h催化/情绪/技术/排雷/衍生品/组合适配）与买前组合压力测试（P2）。"""
    return await get_container().fusion_engine.build_stock_hologram(
        symbol, planned_amount_yuan=planned_amount_yuan
    )


@router.query(
    "/macro-analogues",
    columns=MARKET_COLUMNS,
    response_model=responses.GetMacroMarketAnaloguesResponse,
    response_model_exclude_unset=True,
)
async def get_macro_market_analogues(
    top_k: int = Query(5, ge=3, le=10, description="返回最相似历史窗口个数"),
    forward_days: int = Query(20, ge=5, le=60, description="后验大类资产收益统计交易日数"),
) -> dict[str, Any]:
    """多维跨市场历史状态相似窗口检索（全球VIX/10Y TIPS/铜金比 + 国内ERP/宽度/情绪联合匹配，P3）。"""
    return await get_container().fusion_engine.find_macro_market_analogues(
        top_k=top_k, forward_days=forward_days
    )
