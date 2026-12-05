"""AI 模型网关（LiteLLM + Magpie 生态插件）与流式诊股接口（/api/v1/ai）。"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.ai.gateway import SUPPORTED_PROVIDER_PRESETS
from app.ai.llm_config import DirectProviderCredential, LLMConfig
from app.container import get_container
from app.core.net_guard import validate_outbound_url
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.router import AllProvidersFailedError

router = APIRouter(prefix="/ai", tags=["AI 网关与深度分析"])


class DirectProviderUpdate(BaseModel):
    """前端更新单个直连供应商凭据（api_key 留空则沿用既有加密值）。"""

    api_key: str | None = None
    api_base: str | None = None


class LLMConfigUpdateRequest(BaseModel):
    """更新 `~/.alphapulse/llm.json` 的请求模型。"""

    gateway_mode: Literal["magpie", "litellm_direct"] = "litellm_direct"
    api_base: str = "http://127.0.0.1:3425/v1"
    api_key: str | None = None
    magpie_gateway_url: str = "http://127.0.0.1:3425"
    default_model: str = "deepseek/deepseek-chat"
    fast_model: str = ""
    reasoning_model: str = ""
    direct_providers: dict[str, DirectProviderUpdate] = Field(default_factory=dict)
    daily_token_budget: int | None = Field(default=None, ge=10_000)


class MagpieProbeRequest(BaseModel):
    """探测本地 Magpie 网关请求体。"""

    gateway_url: str = "http://127.0.0.1:3425"
    auto_activate: bool = False


class StockDiagnosisRequest(BaseModel):
    """基于本地真实数据的流式个股技术面快速诊股请求。"""

    symbol: str
    question: str = ""
    tier: Literal["default", "fast", "reasoning"] = "default"


@router.get("/config")
async def get_llm_config() -> dict[str, Any]:
    """获取当前生效的脱敏 LLM 网关配置及支持的供应商预设列表。"""
    c = get_container()
    return {
        "config": c.llm_config_mgr.to_public_dict(),
        "presets": SUPPORTED_PROVIDER_PRESETS,
    }


@router.put("/config")
async def update_llm_config(req: LLMConfigUpdateRequest) -> dict[str, Any]:
    """保存 LLM 网关配置至 `~/.alphapulse/llm.json`（保留未修改的既有加密密钥）。"""
    c = get_container()
    old = c.llm_config_mgr.current

    merged_providers: dict[str, DirectProviderCredential] = {}
    for prov_id, cred in old.direct_providers.items():
        merged_providers[prov_id] = DirectProviderCredential(
            api_key=cred.api_key, api_base=cred.api_base
        )
    for prov_id, upd in req.direct_providers.items():
        prev = merged_providers.get(prov_id)
        raw_key = (upd.api_key or "").strip() if upd.api_key is not None else None
        if raw_key and "*" not in raw_key:
            next_key = raw_key
        elif raw_key == "":
            next_key = ""
        else:
            next_key = prev.api_key if prev else ""

        if upd.api_base is not None:
            cleaned_base = upd.api_base.strip()
            next_base = (
                validate_outbound_url(
                    cleaned_base, allow_http=True, allow_local=True, field_name=f"direct_providers.{prov_id}.api_base"
                )
                if cleaned_base
                else None
            )
        else:
            next_base = prev.api_base if prev else None

        merged_providers[prov_id] = DirectProviderCredential(
            api_key=next_key,
            api_base=next_base,
        )

    clean_api_base = req.api_base.strip()
    if clean_api_base:
        clean_api_base = validate_outbound_url(
            clean_api_base, allow_http=True, allow_local=True, field_name="api_base"
        )
    clean_magpie_url = req.magpie_gateway_url.strip()
    if clean_magpie_url:
        clean_magpie_url = validate_outbound_url(
            clean_magpie_url, allow_http=True, allow_local=True, field_name="magpie_gateway_url"
        )

    top_key = (req.api_key or "").strip() if req.api_key is not None else None
    if top_key and "*" not in top_key:
        resolved_top_key = top_key
    elif top_key == "":
        resolved_top_key = ""
    else:
        resolved_top_key = old.api_key

    new_cfg = LLMConfig(
        gateway_mode=req.gateway_mode,
        api_base=clean_api_base,
        api_key=resolved_top_key,
        magpie_gateway_url=clean_magpie_url,
        default_model=req.default_model.strip(),
        fast_model=req.fast_model.strip(),
        reasoning_model=req.reasoning_model.strip(),
        direct_providers=merged_providers,
        available_models_snapshot=old.available_models_snapshot,
        daily_token_budget=req.daily_token_budget if req.daily_token_budget is not None else old.daily_token_budget,
    )
    c.llm_config_mgr.save(new_cfg)
    return {"saved": True, "config": c.llm_config_mgr.to_public_dict()}


@router.post("/magpie/probe")
async def probe_magpie_gateway(req: MagpieProbeRequest) -> dict[str, Any]:
    """一键探测本地 Magpie (`yetone/magpie`) 网关并可选自动切入 Magpie 模式。"""
    c = get_container()
    result = await c.llm_gateway.probe_magpie(req.gateway_url)
    if req.auto_activate and result["online"]:
        old = c.llm_config_mgr.current
        models = result["models"]
        chosen_model = old.default_model
        if models and not any(chosen_model.endswith(m) for m in models):
            chosen_model = f"openai/{models[0]}"
        updated = old.model_copy(
            update={
                "gateway_mode": "magpie",
                "magpie_gateway_url": result["gateway_url"],
                "api_base": result["v1_url"],
                "default_model": chosen_model,
                "available_models_snapshot": models[:200],
            }
        )
        c.llm_config_mgr.save(updated)
        result["activated"] = True
        result["config"] = c.llm_config_mgr.to_public_dict()
    return result


@router.post("/test")
async def test_llm_connection() -> dict[str, Any]:
    """发起一次极简 Ping 调用，验证当前 LiteLLM / Magpie 网关连通性。"""
    c = get_container()
    try:
        res = await c.llm_gateway.complete_text(
            messages=[{"role": "user", "content": "请仅回复：AlphaPulse AI 网关连接成功。"}],
            tier="fast",
            temperature=0.0,
        )
        return {"ok": True, **res}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"LLM 网关调用失败: {exc}") from exc


@router.post("/diagnose/stream")
async def stream_stock_diagnosis(req: StockDiagnosisRequest) -> StreamingResponse:
    """流式 SSE 个股深度技术面快速诊股（先从本地数据湖拉取确定性指标再注入模型，严防幻觉）。"""
    c = get_container()
    upper_sym = req.symbol.strip().upper()
    is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
    try:
        norm = normalize_symbol(req.symbol, is_index=is_index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        df, bar_source = await c.market_sync.ensure_daily_bars(norm.standard, limit=180)
    except AllProvidersFailedError as exc:
        raise HTTPException(status_code=503, detail=f"无法获取行情上下文: {exc}") from exc

    analysis = c.technical_engine.analyze(df)
    bars = analysis["bars"]
    ind = analysis["indicators"]
    if not bars:
        raise HTTPException(status_code=404, detail=f"未找到 {norm.standard} 的有效日 K 线数据")

    quote_info: dict[str, Any] | None = None
    try:
        quotes, q_src = await c.data_router.fetch_spot_quotes([norm.standard])
        if quotes:
            quote_info = quotes[0].model_dump(mode="json")
            quote_info["source"] = q_src
    except AllProvidersFailedError:
        pass

    # 并发轻量补全基本面、公告排雷、左右侧评分与个股关联消息（不阻塞主链，超时自动优雅跳过）
    async def _safe(coro: Any, timeout: float = 2.5) -> Any:
        try:
            return await asyncio.wait_for(coro, timeout=timeout)
        except Exception:  # noqa: BLE001
            return None

    from app.tools.facade import query_stock_fundamentals

    fund_data, risk_data, lr_data, news_data, cached_sent, opt_fusion = await asyncio.gather(
        _safe(query_stock_fundamentals(c, norm.standard), 2.5),
        _safe(c.risk_engine.scan_stock_risk(norm.standard), 2.2) if not norm.is_index else asyncio.sleep(0, result=None),
        _safe(c.trend_sides_engine.analyze_left_right(norm.standard), 3.0),
        _safe(c.news_engine.get_news_feed(symbol=norm.standard, limit=5, local_only=True), 1.5),
        _safe(c.cache.get("short_term:sentiment_ladder"), 1.0),
        _safe(c.options_engine.get_stock_derivatives_fusion(norm.standard), 2.8),
    )

    # 装配严格防幻觉的全维度确定性事实数据包
    grounded_context = {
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

    async def _event_stream():
        # 首帧推送数据锚定溯源信息，前端可直接渲染为可信数据来源卡片
        meta_event = {
            "type": "meta",
            "model": c.llm_config_mgr.resolve_model(req.tier),
            "gateway_mode": c.llm_config_mgr.current.gateway_mode,
            "provenance": grounded_context["data_provenance"],
        }
        yield f"data: {json.dumps(meta_event, ensure_ascii=False)}\n\n"
        try:
            async for delta in c.llm_gateway.stream_stock_diagnosis(
                grounded_context=grounded_context,
                user_question=req.question,
                tier=req.tier,
            ):
                yield f"data: {json.dumps({'type': 'delta', 'content': delta}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001
            err_evt = {"type": "error", "message": f"AI 分析流异常: {exc}"}
            yield f"data: {json.dumps(err_evt, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
