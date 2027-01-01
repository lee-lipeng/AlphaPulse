"""行情组合查询，保留筛选语义和量纲，按领域结果模型约束可见内容。"""

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.core.symbol import normalize_symbol
from app.domains.fields import QUOTE_COLUMNS
from app.operations import Domain, Input
from app.schemas.research import GetNewsFeedResponse
from app.schemas.short_term import GetAnomalyAndCapitalResponse, PoolStock, SentimentMetrics
from app.tools.facade import resolve_symbol_or_name
from app.tools.tool_payloads import _compact_pool_item

domain = Domain("analysis", columns=QUOTE_COLUMNS)


class SentimentFilter(Input):
    exclude_st: bool = True
    include_pools: bool = True
    pool_limit: int = Field(30, ge=5, le=100)
    theme: str = ""
    min_boards: int = Field(0, ge=0, le=100)


class Group(BaseModel):
    board_level: int
    boards: int
    count: int
    stocks: list[PoolStock]


class Pools(BaseModel):
    limit_up: list[PoolStock]
    broken: list[PoolStock]
    limit_down: list[PoolStock]
    prev_limit_up: list[PoolStock]


class Sentiment(BaseModel):
    sentiment: SentimentMetrics | None = None
    ladder: list[Group]
    pools: Pools | None = None
    dragon_tiger: list[dict]
    limit_up_count: int
    broken_count: int
    limit_down_count: int
    source: str | None = None
    data_status: str | None = None


@domain.query("sentiment", "连板高度与连板梯队、涨停板、炸板、龙虎榜和短线情绪，支持按题材筛选")
async def sentiment(ctx, args: SentimentFilter) -> Sentiment:
    return Sentiment.model_validate(await _ladder(ctx, args.model_dump()))


class FlowFilter(Input):
    theme: str = ""
    limit: int = Field(20, ge=5, le=40)


class Flows(GetAnomalyAndCapitalResponse):
    main_net_inflow_unit: Literal["元"]


@domain.query("flows", "查看板块资金流向、主题和盘中异动，主力净流入 main_net_inflow 单位元")
async def flows(ctx, args: FlowFilter) -> Flows:
    return Flows.model_validate(await _flows(ctx, args.model_dump()))


class NewsFilter(Input):
    keyword: str = ""
    symbol: str = ""
    importance: Literal["ALL", "S", "A", "B", "C"] = "ALL"
    sentiment: Literal["ALL", "bullish", "neutral", "bearish"] = "ALL"
    source: Literal["ALL", "财联社电报", "金十数据", "上市公司公告", "同花顺扶摇"] = "ALL"
    category: Literal[
        "ALL", "宏观政策", "公司公告", "产业题材", "外盘映射", "市场快讯", "盘面热度"
    ] = "ALL"
    hide_noise: bool = True
    limit: int = Field(30, ge=1, le=100)


@domain.query("news", "个股消息、新闻、公司公告和题材催化")
async def news(ctx, args: NewsFilter) -> GetNewsFeedResponse:
    return GetNewsFeedResponse.model_validate(await _news(ctx, args.model_dump()))


class Symbol(Input):
    symbol: str = Field(min_length=1, max_length=24)


class Notice(BaseModel):
    seq: str | int | None = None
    title: str | None = None
    date: str | None = None


class NoticePoint(BaseModel):
    title: str | None = None
    content: str | None = None


class NoticeSummary(BaseModel):
    notice_type: str | None = None
    items: list[NoticePoint] | None = None


class NoticeDetail(Notice):
    report_period: str | None = None
    summary: NoticeSummary | str | None = None


class TimelineNews(BaseModel):
    title: str | None = None
    source: str | None = None
    summary: str | None = None


class Monitor(BaseModel):
    thscode: str | None = None
    name: str | None = None
    start_date_ms: int | None = None
    end_date_ms: int | None = None
    monitor_type: int | None = None
    monitor_label: str | None = None


class StockAnomaly(BaseModel):
    thscode: str | None = None
    stock_name: str | None = None
    tag_name: str | None = None
    analysis_content: str | None = None
    keyword_list: list[str] | None = None
    last_anomaly_time: int | None = None


class InstitutionTrade(BaseModel):
    trade_date: str | None = None
    buy_value: float | None = None
    sell_value: float | None = None
    net_value: float | None = None
    org_net_value: float | None = None
    org_buy_num: int | None = None
    org_sell_num: int | None = None


class InstitutionSummary(InstitutionTrade):
    thscode: str | None = None
    item: list[InstitutionTrade] | None = None


class Intel(BaseModel):
    """仅投影已声明的公告、交易与监管字段，不转发服务商链接和原始响应。"""

    configured: bool
    symbol: str | None = None
    name: str | None = None
    message: str | None = None
    notices: list[Notice] = []
    latest_notice_interpretation: NoticeDetail | None = None
    timeline_news: list[TimelineNews] = []
    abnormal_monitor: Monitor | None = None
    anomaly_analysis: list[StockAnomaly] = []
    dragon_tiger_institution: InstitutionSummary | None = None


@domain.query("intel", "查询指定股票的扶摇公告解读和分时新闻")
async def intel(ctx, args: Symbol) -> Intel:
    return Intel.model_validate(await _intel(ctx, args.model_dump()))


class EtfRequest(Input):
    focus_symbol: str = "510300.SH"
    window_days: int = Field(120, ge=20, le=600)
    holder_category: str = "ALL"
    report_period: str = "LATEST"


class EtfFlow(BaseModel):
    data_status: str | None = None
    shares_as_of: str | None = None
    as_of: str | None = None
    focus_series_recent: list[dict] = Field(json_schema_extra={"chronological": True})
    focus_symbol: str
    active_report_period: str | None
    window_days: int
    total_net_flow_5d_yi: float | None
    etf_matrix: list[dict]


@domain.query("national_etf", "国家队 ETF 资金动向及持仓报告期，净流量单位亿元")
async def etf(ctx, args: EtfRequest) -> EtfFlow:
    data = await _etf(ctx, args.model_dump())
    flow = (data.get("summary") or {}).get("total_net_flow_5d")
    # 汇总覆盖全部基金，单只基金历史缺失不影响已有汇总。无份额证据时不能采信占位零。
    if flow == 0 and not data["focus_series_recent"] and not data["shares_as_of"]:
        flow = None
    return EtfFlow(**data, total_net_flow_5d_yi=flow / 1e8 if flow is not None else None)


async def _ladder(c: Any, args: dict[str, Any]) -> dict[str, Any]:
    exclude_st = bool(args.get("exclude_st", True))
    include_pools = bool(args.get("include_pools", True))
    pool_limit = max(5, min(int(args.get("pool_limit") or 30), 100))
    theme_filter = str(args.get("theme") or "").strip().lower()
    min_boards = max(0, int(args.get("min_boards") or 0))

    data = await c.short_term_engine.get_sentiment_and_ladder(exclude_st=exclude_st)
    pools = data.get("pools") or {}
    lu_all = pools.get("limit_up") or []
    zb_all = pools.get("broken") or []
    dt_all = pools.get("limit_down") or []
    prev_all = pools.get("prev_limit_up") or []

    def _filter_rows(
        rows: list[dict[str, Any]], check_boards: bool = False
    ) -> list[dict[str, Any]]:
        out_rows: list[dict[str, Any]] = []
        for r in rows:
            if theme_filter:
                hay = f"{r.get('theme', '')} {r.get('industry', '')} {r.get('name', '')}".lower()
                if theme_filter not in hay:
                    continue
            if check_boards and min_boards > 0:
                if int(r.get("continuous_boards") or 1) < min_boards:
                    continue
            out_rows.append(_compact_pool_item(r))
        return out_rows

    lu_filtered = _filter_rows(lu_all, check_boards=True)
    zb_filtered = _filter_rows(zb_all)
    dt_filtered = _filter_rows(dt_all)
    prev_filtered = _filter_rows(prev_all)

    # 完整保留所有连板高度梯队（按连板高度降序），每个梯队保留完整/前 20 只真实连板个股
    raw_ladder = data.get("ladder") or []
    ladder_clean: list[dict[str, Any]] = []
    for grp in raw_ladder:
        lvl = int(grp.get("board_level") or grp.get("boards") or 0)
        stocks_in_grp = grp.get("stocks") or []
        if theme_filter:
            stocks_in_grp = [
                s
                for s in stocks_in_grp
                if theme_filter in f"{s.get('theme', '')} {s.get('name', '')}".lower()
            ]
        if min_boards > 0 and lvl < min_boards:
            continue
        if theme_filter and not stocks_in_grp:
            continue
        ladder_clean.append(
            {
                "board_level": lvl,
                "boards": lvl,
                "label": grp.get("label"),
                "count": grp.get("count", len(stocks_in_grp)),
                "promotion_rate": grp.get("promotion_rate"),
                "stocks": [_compact_pool_item(s) for s in stocks_in_grp[:20]],
            }
        )

    result: dict[str, Any] = {
        "data_status": data.get("data_status"),
        "session": data.get("session"),
        "source": data.get("source"),
        "exclude_st": data.get("exclude_st", exclude_st),
        "lhb_trade_date": data.get("lhb_trade_date"),
        "sentiment": data.get("sentiment"),
        "theme_lifecycles": data.get("theme_lifecycles") or [],
        "regulatory_watch": data.get("regulatory_watch") or [],
        "ladder": ladder_clean,
        "limit_up_count": len(lu_all),
        "broken_count": len(zb_all),
        "limit_down_count": len(dt_all),
        "prev_limit_up_count": len(prev_all),
        "dragon_tiger": (data.get("dragon_tiger") or [])[:20],
        "sentiment_history_recent": (data.get("history") or [])[-10:],
    }
    if include_pools:
        result["pools"] = {
            "limit_up": lu_filtered[:pool_limit],
            "broken": zb_filtered[: min(pool_limit, 25)],
            "limit_down": dt_filtered[: min(pool_limit, 25)],
            "prev_limit_up": prev_filtered[: min(pool_limit, 20)],
        }
    return result


async def _flows(c: Any, args: dict[str, Any]) -> dict[str, Any]:
    limit = max(5, min(int(args.get("limit") or 20), 40))
    theme_kw = str(args.get("theme") or "").strip().lower()
    data = await c.short_term_engine.get_anomaly_and_capital_flow()
    anomalies = data.get("anomalies") or []
    sector_flows = data.get("sector_flows") or []
    inflow_top = data.get("stock_inflow_top") or []
    outflow_top = data.get("stock_outflow_top") or []

    if theme_kw:
        anomalies = [
            a
            for a in anomalies
            if theme_kw
            in f"{a.get('theme', '')} {a.get('name', '')} {a.get('type') or a.get('event_type', '')}".lower()
        ]
        sector_flows = [
            s
            for s in sector_flows
            if theme_kw in f"{s.get('theme', '')} {s.get('leader_name', '')}".lower()
        ]
        inflow_top = [
            s for s in inflow_top if theme_kw in f"{s.get('theme', '')} {s.get('name', '')}".lower()
        ]
        outflow_top = [
            s
            for s in outflow_top
            if theme_kw in f"{s.get('theme', '')} {s.get('name', '')}".lower()
        ]

    shown_symbols = {event.get("symbol") for event in anomalies[:limit]}
    return {
        "data_status": data.get("data_status"),
        "source": data.get("source"),
        "flow_source": data.get("flow_source"),
        "main_net_inflow_unit": "元",
        "session": data.get("session"),
        "liquidity_overview": data.get("liquidity_overview"),
        "post_northbound_macro": data.get("post_northbound_macro"),
        "sector_resonances": data.get("sector_resonances") or [],
        "anomalies": anomalies[:limit],
        "official_anomaly_explanations": [
            row for row in data.get("official_anomaly_explanations") or []
            if not theme_kw or row.get("symbol") in shown_symbols
        ][:limit],
        "sector_flows": sector_flows[:limit],
        "stock_inflow_top": inflow_top[:limit],
        "stock_outflow_top": outflow_top[:limit],
        "capital_divergences": (data.get("capital_divergences") or [])[:12],
    }


async def _news(c: Any, args: dict[str, Any]) -> dict[str, Any]:
    importance = str(args.get("importance") or "ALL").strip()
    sentiment = str(args.get("sentiment") or "ALL").strip()
    source = str(args.get("source") or "ALL").strip()
    category = str(args.get("category") or "ALL").strip()
    raw_hide_noise = args.get("hide_noise")
    hide_noise = True if raw_hide_noise is None else bool(raw_hide_noise)
    keyword = str(args.get("keyword") or "").strip()
    raw_sym = str(args.get("symbol") or "").strip()
    std_sym = ""
    if raw_sym:
        try:
            std_sym, resolved_name = await resolve_symbol_or_name(c, raw_sym)
            # 若用户传入中文名且无 keyword，按标的代码查不到时可回退用名称做关键词
            if not keyword and resolved_name and resolved_name != std_sym:
                pass
        except Exception:  # noqa: BLE001
            std_sym = raw_sym
    limit = args["limit"]
    refresh = bool(args.get("refresh", False))

    res = await c.news_engine.get_news_feed(
        importance=importance,
        sentiment=sentiment,
        source_filter=source,
        category=category,
        hide_noise=hide_noise,
        keyword=keyword,
        symbol=std_sym,
        limit=limit,
        force_refresh=refresh,
    )
    # 若指定了个股代码但精确代码关联为空，尝试按股票中文名再补查一次关键词电报
    if std_sym and not res.get("items") and not keyword:
        try:
            _, stock_name = await resolve_symbol_or_name(c, std_sym)
            if stock_name and stock_name != std_sym:
                fallback_res = await c.news_engine.get_news_feed(
                    importance=importance,
                    sentiment=sentiment,
                    source_filter=source,
                    category=category,
                    hide_noise=hide_noise,
                    keyword=stock_name,
                    limit=limit,
                    force_refresh=False,
                )
                if fallback_res.get("items"):
                    fallback_res["matched_by"] = f"keyword:{stock_name}"
                    return fallback_res
        except Exception:  # noqa: BLE001
            pass
    return res


async def _intel(c: Any, args: dict[str, Any]) -> dict[str, Any]:
    """聚合扶摇 REST 独占个股深度情报（分时新闻、公告与官方结构化解读、机构龙虎榜、异动解读与监管监控）。"""
    prov = c.data_router.get_provider("fuyao")
    if prov is None or not prov.is_available() or not hasattr(prov, "fetch_stock_notices"):
        return {
            "configured": False,
            "message": "尚未配置同花顺·扶摇 API Key 或今日额度已满，无法拉取扶摇个股深度情报。",
        }
    raw_query = str(args.get("symbol") or args.get("query") or "").strip()
    if not raw_query:
        raise ValueError("必须提供 symbol 或股票简称")
    resolved_sym, resolved_name = await resolve_symbol_or_name(c, raw_query)
    norm = normalize_symbol(resolved_sym)
    sym = norm.standard

    unavailable = set()

    async def read(label, method, *params, **kw):
        try:
            call = getattr(prov, method)
            return await asyncio.wait_for(call(*params, **kw), timeout=5.0)
        except Exception:  # 单个来源不可用时，其他来源的正常结果仍可查阅。
            unavailable.add(label)
            return None

    notices_raw, timeline_raw, inst_raw, anom_list, abn_raw = await asyncio.gather(
        read("公告", "fetch_stock_notices", sym, limit=8),
        read("分时新闻", "fetch_stock_timeline_news", sym, size=8),
        read("机构龙虎榜", "fetch_dragon_tiger_stock_institution", sym),
        read("异动解读", "fetch_anomaly_analysis_stock", [sym]),
        read("监管监控", "fetch_abnormal_monitor_list", state="current", page=1, size=30),
    )

    def parse(label, model, raw):
        if raw is None:
            return None
        try:
            item = model.model_validate(raw)
            if item.model_fields_set:
                return item
        except ValidationError:
            pass
        unavailable.add(label)
        return None

    def rows(label, model, raw, key=None):
        values = raw.get(key) if key and isinstance(raw, dict) else raw
        if not isinstance(values, list):
            if raw is not None:
                unavailable.add(label)
            return []
        return [item for value in values if (item := parse(label, model, value)) is not None]

    notices = rows("公告", Notice, notices_raw, "items")[:8]
    detail = None
    if notices and notices[0].seq is not None:
        seq = str(notices[0].seq)
        raw = await read("公告解读", "fetch_notice_detail", seq)
        detail = parse("公告解读", NoticeDetail, raw)
        if detail and detail.seq is not None and str(detail.seq) != seq:
            unavailable.add("公告解读")
            detail = None

    monitors = rows("监管监控", Monitor, abn_raw, "item")
    monitor = next((row for row in monitors if (row.thscode or "").upper() == sym), None)
    institution = parse("机构龙虎榜", InstitutionSummary, inst_raw)
    if institution and institution.thscode and institution.thscode.upper() != sym:
        unavailable.add("机构龙虎榜")
        institution = None
    analyses = [
        row for row in rows("异动解读", StockAnomaly, anom_list)
        if (row.thscode or sym).upper() == sym
    ]
    timeline = rows("分时新闻", TimelineNews, timeline_raw, "items")
    return {
        "configured": True,
        "symbol": sym,
        "name": resolved_name,
        "abnormal_monitor": monitor,
        "anomaly_analysis": analyses[:3],
        "dragon_tiger_institution": institution,
        "notices": notices,
        "latest_notice_interpretation": detail,
        "timeline_news": timeline[:8],
        **({"message": "部分数据暂不可用：" + "、".join(sorted(unavailable))} if unavailable else {}),
    }


async def _etf(c: Any, args: dict[str, Any]) -> dict[str, Any]:
    focus = str(args.get("focus_symbol") or "510300.SH").strip()
    try:
        focus, _ = await resolve_symbol_or_name(c, focus)
    except Exception:  # noqa: BLE001
        pass
    holder_category = str(args.get("holder_category") or "ALL").strip()
    window_days = max(20, min(int(args.get("window_days") or 120), 600))
    report_period = str(args.get("report_period") or "LATEST").strip()
    refresh = bool(args.get("refresh", False))

    data = await c.national_etf_engine.get_overview(
        focus_symbol=focus,
        holder_category=holder_category,
        window_days=window_days,
        report_period=report_period,
        force_refresh=refresh,
    )
    return {
        "data_status": data.get("data_status"),
        "holdings_status": data.get("holdings_status"),
        "as_of": data.get("as_of"),
        "shares_as_of": data.get("shares_as_of"),
        "focus_symbol": data.get("focus_symbol") or focus,
        "focus_index_name": data.get("focus_index_name"),
        "window_days": data.get("window_days") or window_days,
        "active_report_period": data.get("active_report_period"),
        "summary": data.get("summary"),
        "volume_analysis": data.get("volume_analysis"),
        "index_aggregates": data.get("index_aggregates") or [],
        "intervention_monitor": data.get("intervention_monitor"),
        "deep_analysis": data.get("deep_analysis"),
        "etf_matrix": data.get("etf_matrix") or [],
        "focus_series_recent": (data.get("focus_series") or [])[-10:],
        "national_holdings": (data.get("national_holdings") or [])[:25],
    }
