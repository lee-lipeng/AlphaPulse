"""Phase 2 短线盘中与情绪复盘接口（/api/v1/short-term）。

覆盖：
- /auction          —— FR-01 集合竞价两阶段分析雷达
- /anomaly-capital  —— FR-02 盘中异动与板块共振 + FR-03 主力资金与后北向时代资金全景
- /sentiment-ladder —— FR-04 短线连板四池、连板天梯与龙虎榜 + FR-05 0-100 情绪周期状态机
- /review           —— FR-12 每日自动化复盘工作台、笔记保存、AI 流式复盘与飞书卡片推送
- /journal          —— FR-12 个人交易日志与错题本 CRUD
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.sse_utils import safe_json_dumps
from app.container import get_container
from app.engines.market_insight import build_deep_market_insight
from app.engines.short_term import ReviewUnavailableError
from app.providers.router import AllProvidersFailedError

router = APIRouter(prefix="/short-term", tags=["短线盘中与情绪复盘"])


class ReviewNoteSaveRequest(BaseModel):
    """保存个人复盘笔记请求体。"""

    trade_date: str
    user_note: str = ""
    ai_summary: str | None = None


class ReviewPushRequest(BaseModel):
    trade_date: str | None = None
    include_notes: bool = False


class ReviewAIStreamRequest(BaseModel):
    """基于当日复盘结构化数据流式生成 AI 复盘报告请求体。"""

    trade_date: str | None = None
    tier: Literal["default", "fast", "reasoning"] = "default"


class JournalCreateRequest(BaseModel):
    """新增个人交易日志 / 错题本请求体。"""

    trade_date: str | None = None
    symbol: str = Field(..., min_length=1, max_length=16)
    name: str = ""
    direction: Literal["buy", "sell", "observe"] = "observe"
    mistake_tag: str = "严守纪律"
    pnl_pct: float | None = None
    reflection: str = ""
    next_plan: str = ""


class LhbBranchLabelUpsertRequest(BaseModel):
    """用户在线新增/编辑龙虎榜营业部标签请求体。"""

    branch_keyword: str = Field(..., min_length=2, max_length=120)
    seat_category: Literal[
        "locked_hot_money",
        "pioneer_hot_money",
        "quant_hf",
        "lhasa_retail",
        "institution",
        "normal_branch",
    ] = "locked_hot_money"
    seat_label: str = Field(..., min_length=1, max_length=60)
    note: str = Field("", max_length=180)


@router.get("/auction")
async def get_auction_radar() -> dict[str, Any]:
    """获取 09:15-09:20 试盘 vs 09:20-09:25 定盘集合竞价全景雷达。"""
    c = get_container()
    try:
        return await c.short_term_engine.get_auction_analysis()
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/anomaly-capital")
async def get_anomaly_and_capital() -> dict[str, Any]:
    """获取盘中异动流、板块共振事件、主力资金流向与后北向时代宏观资金全景。"""
    c = get_container()
    try:
        return await c.short_term_engine.get_anomaly_and_capital_flow()
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/sentiment-ladder")
async def get_sentiment_and_ladder(
    exclude_st: bool = Query(True, description="是否默认剔除 ST/*ST 股不进入主板连板天梯"),
) -> dict[str, Any]:
    """获取涨跌停四池、连板天梯图、分层晋级率、0-100 情绪周期状态机与龙虎榜焦点。"""
    c = get_container()
    try:
        return await c.short_term_engine.get_sentiment_and_ladder(exclude_st=exclude_st)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/review")
async def get_daily_review(
    trade_date: str | None = Query(None, description="交易日 YYYY-MM-DD，默认最近交易日"),
) -> dict[str, Any]:
    """获取每日全景复盘工作台数据。"""
    c = get_container()
    try:
        return await c.short_term_engine.get_daily_review(trade_date)
    except ReviewUnavailableError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/pre-market-plan")
async def get_pre_market_plan(
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD，默认当前有效交易日"),
) -> dict[str, Any]:
    """获取 08:45–09:25 盘前作战图聚合数据（外盘映射 + 持仓自选隔夜公告 + 昨日观察池实时竞价兑现，OPT-25）。"""
    c = get_container()
    try:
        return await c.short_term_engine.get_pre_market_plan(trade_date)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/review/note")
async def save_daily_review_note(req: ReviewNoteSaveRequest) -> dict[str, Any]:
    """保存个人复盘笔记或 AI 复盘正文。"""
    c = get_container()
    return await c.short_term_engine.save_review_note(
        req.trade_date, req.user_note, req.ai_summary
    )


@router.post("/review/push")
async def push_daily_review(req: ReviewPushRequest | None = None) -> dict[str, Any]:
    """将指定交易日复盘摘要推送至已订阅的渠道，默认不包含个人笔记。"""
    c = get_container()
    request = req or ReviewPushRequest()
    try:
        results = await c.short_term_engine.push_review_notification(
            c.settings.web_base_url,
            trade_date=request.trade_date,
            include_notes=request.include_notes,
        )
    except ReviewUnavailableError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not results:
        raise HTTPException(
            status_code=400,
            detail="尚未配置或启用任何订阅了 review.daily / * 的推送渠道，请先前往「推送通道」配置。",
        )
    return {"results": results}


@router.post("/review/ai-stream")
async def stream_ai_daily_review(req: ReviewAIStreamRequest) -> StreamingResponse:
    """基于当日真实八大复盘模块结构化数据，流式生成 AI 每日深度复盘综述并自动持久化。"""
    c = get_container()
    try:
        review_data = await c.short_term_engine.get_daily_review(req.trade_date)
    except ReviewUnavailableError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        deep_insight = await build_deep_market_insight(
            c, trade_date=review_data["trade_date"], lookback_days=20
        )
    except Exception:  # noqa: BLE001
        deep_insight = None

    grounded_review: dict[str, Any] = {
        "trade_date": review_data["trade_date"],
        "indices": [
            {"name": i["name"], "price": i["price"], "pct_chg": i["pct_chg"], "amount": i["amount"]}
            for i in review_data["indices"]
        ],
        "liquidity": review_data["liquidity"],
        "sentiment": review_data["sentiment"],
        "top_sectors": review_data["top_sectors"],
        "ladder_top": [
            {"level": g["label"], "count": g["count"], "stocks": [s["name"] for s in g["stocks"][:4]]}
            for g in review_data["ladder_summary"][:4]
        ],
        "next_day_watch_pool": review_data["next_day_watch_pool"],
    }
    if isinstance(deep_insight, dict):
        grounded_review["multi_day_deep_insight"] = {
            "stance_tag": deep_insight.get("stance_tag"),
            "quant_headline": deep_insight.get("headline"),
            "divergence": deep_insight.get("divergence"),
            "index_trend": deep_insight.get("index_trend"),
            "sentiment_cycle": deep_insight.get("sentiment_cycle"),
            "theme_continuity_5d": deep_insight.get("theme_continuity"),
            "smart_money_5d": deep_insight.get("smart_money"),
            "recent_10d_series": (deep_insight.get("series") or [])[-10:],
            "quant_playbook": deep_insight.get("playbook"),
        }

    async def _event_stream():
        meta_evt = {
            "type": "meta",
            "model": c.llm_config_mgr.resolve_model(req.tier),
            "gateway_mode": c.llm_config_mgr.current.gateway_mode,
            "trade_date": review_data["trade_date"],
        }
        yield f"data: {safe_json_dumps(meta_evt)}\n\n"
        collected: list[str] = []
        question = (
            "请务必结合以上【当日结构化数据】与【multi_day_deep_insight 跨日多周期历史脉络】，"
            "撰写一份有锋芒、有独到见解的《A股跨日深度复盘报告》。\n"
            "核心要求（严禁写成千篇一律的当日涨跌数字流水账）：\n"
            "1. **大盘真实强弱与量价脉络**：不要只报今日点位，必须结合近 5/10/20 日涨跌、20日均线位置、成交额较 5日/20日均量变化"
            "以及中证1000 vs 沪深300风格切换，直指当下是真突破、放量滞涨、无量反抽还是洗盘蓄势；\n"
            "2. **连板梯队与情绪周期推演**：结合 recent_10d_series 情绪温度轨迹、30日分位、连板高度是扩张还是断层，"
            "重点剖析「指数 vs 情绪」是否存在顶/底背离，给出情绪所处真实阶段（冰点反转/主升/分歧钝化/退潮）；\n"
            "3. **真主线 vs 快速轮动鉴别**：基于 theme_continuity_5d（近5日持续霸榜 vs 新发酵 vs 退潮）和大资金/市场宽度暗线，"
            "直言哪些方向值得分歧低吸、哪些只是电风扇一日游陷阱；\n"
            "4. **明日条件推演剧本**：必须拆分为「转强确认剧本」与「走弱防守剧本」，明确写出明日早盘量能/关键均线/连板高标反馈的量化触发条件与仓位应对。"
        )
        try:
            async for delta in c.llm_gateway.stream_stock_diagnosis(
                grounded_context=grounded_review,
                user_question=question,
                tier=req.tier,
            ):
                collected.append(delta)
                yield f"data: {safe_json_dumps({'type': 'delta', 'content': delta})}\n\n"
            full_text = "".join(collected).strip()
            if full_text:
                # 仅回写 ai_summary，不传入 user_note，彻底避免覆盖用户流式等待期间编辑保存的笔记
                await c.short_term_engine.save_review_note(
                    review_data["trade_date"],
                    user_note=None,
                    ai_summary=full_text,
                )
            yield f"data: {safe_json_dumps({'type': 'done'})}\n\n"
        except Exception as exc:  # noqa: BLE001
            err_evt = {"type": "error", "message": f"AI 复盘生成失败: {exc}"}
            yield f"data: {safe_json_dumps(err_evt)}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/journal")
async def create_journal_entry(req: JournalCreateRequest) -> dict[str, Any]:
    """新增一条个人交易日志或错题本记录。"""
    c = get_container()
    return await c.short_term_engine.add_journal_entry(req.model_dump())


@router.delete("/journal/{entry_id}")
async def remove_journal_entry(entry_id: int) -> dict[str, Any]:
    """删除一条个人交易日志记录。"""
    c = get_container()
    ok = await c.short_term_engine.delete_journal_entry(entry_id)
    if not ok:
        raise HTTPException(status_code=404, detail="未找到该交易日志记录")
    return {"deleted": True, "id": entry_id}


@router.get("/post-replay")
async def get_post_market_replay(
    trade_date: str | None = Query(None, description="交易日 YYYY-MM-DD，默认当前有效交易日"),
    concept: str = Query("", description="可选：指定分时联动回放的主线概念名称"),
) -> dict[str, Any]:
    """盘后分时联动复盘（板块四时段强弱、卡位与共振带动、恐慌反核、压异动雷达、龙虎榜席位画像、六维高辨识度核心观察池与次日三情景剧本）。"""
    c = get_container()
    try:
        return await c.sentiment_replay_engine.get_post_market_replay(
            trade_date=trade_date, concept=concept
        )
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/post-replay/archive-1m")
async def trigger_eod_focus_1m_archive(
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD"),
) -> dict[str, Any]:
    """手动触发盘后核心梯队 1m 分时归档与全市场历史涨停股性基因刷新。"""
    c = get_container()
    bars_res = await c.sentiment_replay_engine.archive_eod_focus_1m_bars(trade_date_str=trade_date)
    gene_res = await c.sentiment_replay_engine.compute_and_persist_stock_genes()
    return {"archive": bars_res, "genes": gene_res}


@router.get("/hot-rank")
async def get_hot_rank_snapshot(
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD"),
    limit: int = Query(50, ge=10, le=100, description="返回人气榜数量"),
) -> dict[str, Any]:
    """获取东方财富全网个股人气榜与排名飙升快照。"""
    c = get_container()
    if trade_date:
        rows = await c.lake.run_async(c.lake.get_hot_rank_daily, trade_date, limit)
    else:
        rows = await c.sector_linkage_engine.sync_hot_rank(force=False)
        rows = rows[:limit]
    surges = sorted(
        [r for r in rows if int(r.get("rank_change") or 0) > 0],
        key=lambda r: (int(r.get("rank_change") or 0), -int(r.get("rank") or 999)),
        reverse=True,
    )[:20]
    return {"items": rows, "surges": surges, "count": len(rows)}


@router.get("/lhb-seats")
async def get_lhb_seat_profiles(
    trade_date: str | None = Query(None, description="可选交易日 YYYY-MM-DD"),
) -> dict[str, Any]:
    """获取龙虎榜前五买卖营业部动态穿透画像（融合近一月真实胜率统计 + 用户自定义标签 + 做T/量化行为指纹）。"""
    c = get_container()
    try:
        sl = await c.short_term_engine.get_sentiment_and_ladder(exclude_st=True)
        lhb_list = sl.get("dragon_tiger") or []
        lhb_dt = trade_date or str(sl.get("lhb_trade_date") or sl.get("lhb_as_of") or "")
        profiles = await c.sentiment_replay_engine.sync_and_profile_lhb_seats(
            lhb_list, lhb_dt, max_stocks=15
        )
        return {
            "trade_date": lhb_dt,
            "count": len(profiles),
            "profiles": list(profiles.values()),
        }
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/lhb-branches/stats")
async def get_lhb_branch_stats(
    limit: int = Query(80, ge=10, le=300, description="返回活跃营业部数量"),
) -> dict[str, Any]:
    """查询本地已同步的活跃营业部近一月真实上榜次数、买入体量与买后 1/3 日胜率库。"""
    c = get_container()
    items = await c.sentiment_replay_engine.list_branch_stats(limit=limit)
    return {"count": len(items), "items": items}


@router.post("/lhb-branches/sync")
async def sync_lhb_branch_stats(
    period: Literal["近一月", "近三月", "近六月", "近一年"] = Query("近一月"),
) -> dict[str, Any]:
    """手动同步东方财富最新活跃营业部胜率与交易统计库，实时更新动态席位画像。"""
    c = get_container()
    return await c.sentiment_replay_engine.sync_active_branch_stats(period=period)


@router.get("/lhb-branches/labels")
async def list_lhb_branch_labels() -> dict[str, Any]:
    """列出可在线编辑的龙虎榜席位标签映射库（替代静态硬编码）。"""
    c = get_container()
    items = await c.sentiment_replay_engine.list_branch_labels()
    return {"count": len(items), "items": items}


@router.post("/lhb-branches/labels")
async def upsert_lhb_branch_label(req: LhbBranchLabelUpsertRequest) -> dict[str, Any]:
    """在线新增或修改任意新晋游资/换马甲/量化席位标签，保存后实时生效。"""
    c = get_container()
    return await c.sentiment_replay_engine.upsert_branch_label(
        branch_keyword=req.branch_keyword,
        seat_category=req.seat_category,
        seat_label=req.seat_label,
        note=req.note,
    )


@router.delete("/lhb-branches/labels/{label_id}")
async def delete_lhb_branch_label(label_id: int) -> dict[str, Any]:
    """删除一条龙虎榜席位自定义标签。"""
    c = get_container()
    ok = await c.sentiment_replay_engine.delete_branch_label(label_id)
    if not ok:
        raise HTTPException(status_code=404, detail="未找到目标席位标签")
    return {"deleted": True, "id": label_id}
