"""Phase 0 P0 紧急止血修复回归测试套件。"""

from __future__ import annotations

import json
import math
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ai.macro_ic import GlobalMacroICService
from app.ai.memory import ReflectiveMemoryService
from app.api.sse_utils import SanitizedJSONResponse
from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution.replay_evaluator import _filter_candidates_under_policy
from app.engines.trade_advisor import TradeAdvisorEngine
from app.storage.db import DatabaseManager
from app.storage.models import TradeJournalEntry
from app.tools.base import BaseDataTool


class _FakeLLM:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._daily_tokens_used = 0

    async def complete_text(
        self,
        messages: list[dict[str, str]],
        tier: str = "default",
        model_override: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "messages": messages,
                "tier": tier,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        return {"content": "美元流动性改善与美债实际利率回落支撑风险偏好。", "usage": {"total_tokens": 50}}


@pytest.mark.asyncio
async def test_p0_macro_ic_uses_complete_text_with_max_tokens() -> None:
    """B-01: GlobalMacroICService 不再调用不存在的 chat_completion。"""
    llm = _FakeLLM()
    svc = GlobalMacroICService(llm_gateway=llm, global_macro_engine=SimpleNamespace())  # type: ignore[arg-type]
    txt, mode = await svc._call_llm_safe(
        system_prompt="你是宏观策略师",
        user_content="分析流动性",
        fallback="离线回退",
        tier="fast",
    )
    assert mode == "llm"
    assert "美元流动性" in txt
    assert len(llm.calls) == 1
    assert llm.calls[0]["max_tokens"] == 900


def test_p0_policy_registry_trust_region_covers_unit_interval_and_trading_day_canary() -> None:
    """B-07: [0, 1) 概率/比率参数受 Trust-Region 约束，且 Canary 按交易日推进。"""
    reg = PolicyRegistry(db=None)
    # tail_min_above_vwap_ratio 默认 0.80，单次跳变 -0.18 到 0.62（在 L0 [0.60, 0.95] 内）应被 Trust-Region 拦截
    chk = reg.validate_patch(
        "intraday.strategy_matrix",
        "ALL",
        {"tail_min_above_vwap_ratio": 0.62},
        allow_large_step=False,
    )
    assert chk["ok"] is False
    assert any("概率/比率参数单次变动" in v for v in chk["violations"])

    # 小步幅 -0.05 应放行
    chk_ok = reg.validate_patch(
        "intraday.strategy_matrix",
        "ALL",
        {"tail_min_above_vwap_ratio": 0.75},
        allow_large_step=False,
    )
    assert chk_ok["ok"] is True

    # trading_calendar.add_trading_days 跳过周末
    fri = date(2026, 12, 25)
    next_td = trading_calendar.add_trading_days(fri, 1)
    assert next_td.weekday() < 5
    assert next_td > fri


@pytest.mark.asyncio
async def test_p0_policy_registry_canary_graduation_updates_cache() -> None:
    """B-07: Canary 转正后内存热缓存状态同步更新为 active。"""
    reg = PolicyRegistry(db=None)
    act = await reg.activate_patch(
        domain="intraday.strategy_matrix",
        regime="ALL",
        patch={"max_dist_vwap_pct": 3.5},
        actor="test",
        reason="canary test",
        canary_days=2,
    )
    assert act["status"] == "canary"
    assert reg._active_cache[("intraday.strategy_matrix", "ALL")][2] == "canary"

    reg.mark_canary_graduated("intraday.strategy_matrix", "ALL", act["version_id"])
    assert reg._active_cache[("intraday.strategy_matrix", "ALL")][2] == "active"


def test_p0_replay_cooled_strategy_aligns_with_live_cap() -> None:
    """B-03: 冷却策略在回放中封顶 62.0（与线上逻辑一致），而非直接全盘丢弃。"""
    rows = [
        {
            "trade_date": "2026-12-20",
            "strategy_id": "strat_01_leader_arb",
            "symbol": "600519.SH",
            "dist_vwap_pct": 1.0,
            "above_vwap_ratio": 0.85,
            "ret_5m": 0.5,
            "base_confidence": 82.0,
        }
    ]
    pol_keep = {
        "min_emit_confidence": 58.0,
        "cooled_strategies": ["strat_01_leader_arb"],
        "multipliers": {"strat_01_leader_arb": 1.0},
    }
    hits = _filter_candidates_under_policy(rows, pol_keep)
    assert len(hits) == 1
    assert hits[0]["replayed_confidence"] == 62.0

    pol_filter = {**pol_keep, "min_emit_confidence": 65.0}
    assert _filter_candidates_under_policy(rows, pol_filter) == []
    both = {**rows[0], "lhb_p_dump": 0.5, "lhb_p_lock": 0.5}
    assert _filter_candidates_under_policy([both], pol_keep)[0]["replayed_confidence"] == 58.4
    assert not _filter_candidates_under_policy([{**both, "base_confidence": 0}], pol_keep)
    holding = {**both, "strategy_id": "strat_07_holding_t0", "base_confidence": 30}
    assert _filter_candidates_under_policy([holding], pol_filter)[0]["replayed_confidence"] == 26.4


def test_p0_sanitized_json_response_cleans_nan_inf() -> None:
    """B-10: 全局 SanitizedJSONResponse 将 NaN/Inf 安全序列化为 null。"""
    resp = SanitizedJSONResponse({"a": math.nan, "b": math.inf, "c": -math.inf, "ok": 1.5})
    parsed = json.loads(resp.body.decode("utf-8"))
    assert parsed == {"a": None, "b": None, "c": None, "ok": 1.5}


@pytest.mark.asyncio
async def test_p0_memory_recalls_governance_rejections(tmp_path: Path) -> None:
    """B-12: AI提案驳回反馈（symbol='', pnl_pct=None）可被反思记忆正常召回。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'mem.db').as_posix()}")
    await db.initialize()
    try:
        async with db.session() as sess:
            sess.add(
                TradeJournalEntry(
                    trade_date="2026-12-25",
                    symbol="",
                    name="策略治理[intraday.strategy_matrix]",
                    direction="observe",
                    mistake_tag="AI提案驳回反馈",
                    pnl_pct=None,
                    reflection="驳回提案「放宽追高阈值」：轮动市严禁追高",
                    next_plan="遵守人工治理约束",
                )
            )
        svc = ReflectiveMemoryService(db)
        recalled = await svc.recall_context(symbol="600519.SH", theme="白酒", market_stage="轮动")
        assert any("AI提案驳回反馈" in item["summary"] for item in recalled["lessons"])
    finally:
        await db.close()


def test_p0_base_data_tool_preserves_access_level() -> None:
    """B-06: 外部工具插件 BaseDataTool 正确传递 access_level（写工具自动标记 propose_mutation）。"""

    class _WritePluginTool(BaseDataTool):
        tool_name = "ext_write_test"
        label = "测试写工具"
        read_only = False

        async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
            return {"ok": True}

    defn = _WritePluginTool().to_definition()
    assert defn.access_level == "propose_mutation"
    assert defn.read_only is False


def test_p0_trade_advisor_policy_stop_and_trailing_drawdown_wired() -> None:
    """B-04: TradeAdvisorPolicy 的 default_stop_loss_pct 与 trailing_drawdown_pct 实际生效。"""
    from app.core.symbol import MarketBoard

    plan_tight = TradeAdvisorEngine.compose_trade_plan_deterministic(
        symbol="600519.SH",
        name="贵州茅台",
        board=MarketBoard.MAIN,
        industry="白酒",
        concepts=[],
        quote=None,
        analysis={"bars": [{"close": 100.0}], "indicators": {"atr14": [8.0]}, "levels": {"support_20d": 85.0}},
        risk_radar=None,
        gate={"mode": "OFFENSIVE", "gate_score": 75.0},
        theme_matrix=[],
        reg_list=[],
        lu_pool=[],
        dt=datetime(2026, 12, 25, 10, 0, tzinfo=CN_TZ),
        default_stop_loss_pct=-4.0,
    )
    assert plan_tight["stop_loss_price"] == pytest.approx(96.0, abs=0.05)

    exit_eval = TradeAdvisorEngine.evaluate_single_position_exit(
        pos={"symbol": "600519.SH", "name": "贵州茅台", "shares": 100, "avg_cost": 100.0, "market_price": 115.0},
        quote=SimpleNamespace(
            price=115.0,
            high=120.0,
            low=114.0,
            open=116.0,
            prev_close=114.0,
            pct_chg=1.0,
            volume=100000.0,
            amount=11500000.0,
            turnover_rate=2.0,
        ),  # type: ignore[arg-type]
        df=None,
        was_prev_limit_up=False,
        red_announcement=None,
        session="morning",
        trailing_trigger_pct=8.0,
        atr_stop_multiplier=2.0,
        trailing_drawdown_pct=4.0,
    )
    # peak_px=120, drawdown 4% -> 115.20 > 120 - 2*3.45(113.10)
    assert exit_eval["recommended_stop"] == pytest.approx(115.2, abs=0.1)


def test_p0_external_api_key_blocks_writes_and_propose_mutation_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """B-06: 配置 external_api_key 后，写操作/AI/Intraday/Tools 写提案全部受保护，仅健康探针放行。"""
    from app.core.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    monkeypatch.setenv("ALPHAPULSE_EXTERNAL_API_KEY", "secret-phase0-key")
    monkeypatch.setenv("ALPHAPULSE_ENV", "test")
    try:
        app = create_app()
        client = TestClient(app)

        # 未带 Key 访问高危路由应返回 401
        assert client.get("/api/v1/research/news").status_code == 401
        assert client.post("/api/v1/ai/test", json={}).status_code == 401
        assert client.post("/api/v1/agents/nl-screen", json={"query": "涨停"}).status_code == 401
        assert client.put("/api/v1/intraday/override", json={"gate_mode_override": "auto"}).status_code == 401
        assert client.post("/api/v1/system/shutdown-prepare").status_code == 401

        # 带正确 Key 调用 REST 写提案工具应被 403 安全边界拦截
        res = client.post(
            "/api/v1/extensions/watchlist_alerts/read",
            headers={"X-API-Key": "secret-phase0-key"},
            json={"arguments": {"domain": "intraday.strategy_matrix"}},
        )
        assert res.status_code == 403
    finally:
        get_settings.cache_clear()
