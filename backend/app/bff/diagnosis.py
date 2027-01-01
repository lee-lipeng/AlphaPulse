"""个股深度快速诊股 BFF 上下文装配服务（从 `api/v1/ai.py` 下沉解耦）。

使用请求级 `RequestContext` 避免单次诊股请求重复拉取日 K 与实时盘口，
并统一使用 `sse_stream_with_heartbeat` 提供周期保活与客户端断连止损。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from app.ai.gateway import stream_error_message
from app.api.sse_utils import safe_json_dumps
from app.core.cache_keys import CacheKeys
from app.core.request_context import RequestContext
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.router import AllProvidersFailedError

if TYPE_CHECKING:
    from app.container import AppContainer


async def build_stock_diagnosis_context(
    c: AppContainer,
    symbol: str,
    *,
    ctx: RequestContext | None = None,
) -> dict[str, Any]:
    """并行装配严格防幻觉的全维度确定性个股诊股事实包。"""
    req_ctx = ctx or RequestContext()
    upper_sym = symbol.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    try:
        norm = normalize_symbol(symbol, is_index=is_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def _safe(coro: Any, timeout: float = 2.5) -> Any:
        try:
            return await asyncio.wait_for(coro, timeout=timeout)
        except Exception:  # noqa: BLE001
            return None

    async def _load_quote() -> dict[str, Any] | None:
        try:
            quotes, q_src = await c.data_router.fetch_spot_quotes([norm.standard])
            if quotes:
                qi = quotes[0].model_dump(mode="json")
                qi["source"] = q_src
                return qi
        except AllProvidersFailedError:
            pass
        return None

    from app.tools.facade import query_stock_fundamentals

    bars_task = req_ctx.get_or_load(
        f"bars:{norm.standard}:180",
        lambda: c.market_sync.ensure_daily_bars(norm.standard, limit=180),
    )
    quote_task = req_ctx.get_or_load(f"quote:{norm.standard}", _load_quote)

    bars_res, quote_info, fund_data, risk_data, lr_data, news_data, cached_sent, opt_fusion = await asyncio.gather(
        bars_task,
        _safe(quote_task, 2.5),
        _safe(query_stock_fundamentals(c, norm.standard), 2.5),
        _safe(c.risk_engine.scan_stock_risk(norm.standard), 2.2) if not norm.is_index else asyncio.sleep(0, result=None),
        _safe(c.trend_sides_engine.analyze_left_right(norm.standard), 3.0),
        _safe(c.news_engine.get_news_feed(symbol=norm.standard, limit=5, local_only=True), 1.5),
        _safe(c.cache.get(CacheKeys.SENTIMENT_LADDER), 1.0),
        _safe(c.options_engine.get_stock_derivatives_fusion(norm.standard), 2.8),
        return_exceptions=True,
    )
    if isinstance(bars_res, BaseException):
        raise HTTPException(status_code=503, detail=f"无法获取行情上下文: {bars_res}") from bars_res

    df, bar_source = bars_res
    quote_info = None if isinstance(quote_info, BaseException) else quote_info
    fund_data = None if isinstance(fund_data, BaseException) else fund_data
    risk_data = None if isinstance(risk_data, BaseException) else risk_data
    lr_data = None if isinstance(lr_data, BaseException) else lr_data
    news_data = None if isinstance(news_data, BaseException) else news_data
    cached_sent = None if isinstance(cached_sent, BaseException) else cached_sent
    opt_fusion = None if isinstance(opt_fusion, BaseException) else opt_fusion

    analysis = await req_ctx.get_or_load(
        f"tech:{norm.standard}:180",
        lambda: asyncio.to_thread(c.technical_engine.analyze, df),
    )
    bars = analysis["bars"]
    ind = analysis["indicators"]
    if not bars:
        raise HTTPException(status_code=404, detail=f"未找到 {norm.standard} 的有效日 K 线数据")

    return {
        "symbol": norm.standard,
        "name": quote_info["name"] if quote_info else norm.standard,
        "data_provenance": {
            "bar_source": bar_source,
            "latest_bar_date": bars[-1]["time"],
            "quote_source": quote_info["source"] if quote_info else "unavailable",
        },
        "realtime_quote": quote_info,
        "recent_5_bars": bars[-5:],
        "latest_indicators": {k: (v[-1] if v else None) for k, v in ind.items()},
        "chip_summary": analysis["chip_summary"],
        "support_resistance": analysis["levels"],
        "detected_signals": analysis["signals"],
        "fundamentals": fund_data,
        "risk_radar": (
            {
                "risk_level": risk_data.get("risk_level"),
                "label": risk_data.get("label"),
                "summary": risk_data.get("summary"),
                "red_flags": risk_data.get("red_flags"),
                "yellow_flags": risk_data.get("yellow_flags"),
                "positive_catalysts": risk_data.get("positive_catalysts"),
            }
            if isinstance(risk_data, dict)
            else None
        ),
        "left_right_verdict": (
            {
                "verdict": lr_data.get("verdict"),
                "left_score": (lr_data.get("left_side") or {}).get("score"),
                "right_score": (lr_data.get("right_side") or {}).get("score"),
                "knife_risk": (lr_data.get("left_side") or {}).get("knife_risk_triggered"),
                "stop_loss": (lr_data.get("right_side") or {}).get("stop_loss_price"),
                "target": (lr_data.get("right_side") or {}).get("target_price"),
            }
            if isinstance(lr_data, dict)
            else None
        ),
        "options_and_institutional": (
            {
                "mapping": opt_fusion.get("mapping"),
                "beta_linkage": opt_fusion.get("beta_linkage"),
                "fusion": opt_fusion.get("fusion"),
                "stock_margin_latest": (opt_fusion.get("stock_margin") or {}).get("latest"),
                "stock_org_lhb": (opt_fusion.get("stock_org_lhb") or {}).get("summary"),
                "anchor_option": opt_fusion.get("anchor_option"),
                "anchor_cffex_futures": (opt_fusion.get("anchor_cffex_futures") or {}).get("summary"),
            }
            if isinstance(opt_fusion, dict)
            else None
        ),
        "recent_news": [
            {
                "title": n.get("title"),
                "importance": n.get("importance"),
                "sentiment": n.get("sentiment"),
                "published_at": n.get("published_at"),
            }
            for n in ((news_data or {}).get("items") or [])[:5]
        ],
        "market_sentiment": (
            (cached_sent or {}).get("sentiment") if isinstance(cached_sent, dict) else None
        ),
    }


async def generate_diagnosis_sse(
    c: AppContainer,
    grounded_context: dict[str, Any],
    *,
    question: str | None,
    tier: str,
) -> AsyncIterator[str]:
    """流式生成个股快速诊股 SSE 事件帧。"""
    meta_event = {
        "type": "meta",
        "model": c.llm_config_mgr.resolve_model(tier),  # type: ignore[arg-type]
        "gateway_mode": c.llm_config_mgr.current.gateway_mode,
        "provenance": grounded_context["data_provenance"],
    }
    yield f"data: {safe_json_dumps(meta_event)}\n\n"
    try:
        async for delta in c.agent_runtime.stream_stock_diagnosis(
            grounded_context=grounded_context,
            user_question=question,
            tier=tier,  # type: ignore[arg-type]
        ):
            yield f"data: {safe_json_dumps({'type': 'delta', 'content': delta})}\n\n"
        yield f"data: {safe_json_dumps({'type': 'done'})}\n\n"
    except Exception as exc:  # noqa: BLE001
        err_evt = {"type": "error", "message": f"AI 分析流异常，{stream_error_message(exc)}"}
        yield f"data: {safe_json_dumps(err_evt)}\n\n"
