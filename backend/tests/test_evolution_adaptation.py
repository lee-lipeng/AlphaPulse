"""盘中临时修正与收盘后学习两条路径的边界和可复现性。"""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.ai.agents import MultiAgentResearchService
from app.ai.copilot import CopilotAgentService
from app.core.calendar import CN_TZ, trading_calendar
from app.core.evolution_config import EvolutionAdaptationConfig
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.policy_models import (
    AiDebateTextPolicy,
    IntradayStrategyMatrixPolicy,
    MarketCycleRegimePolicy,
)
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution.domain_replay import exposure
from app.engines.evolution.feedback import (
    benchmark_return,
    calibrate_reports,
    changed_strategy_ids,
    next_multiplier,
    strategy_card,
)
from app.engines.evolution.market_pulse import CORE_REGIME_INDICES, MarketPulseService
from app.engines.evolution.regime_detector import classify_market_cycle_regime
from app.engines.evolution.replay_evaluator import _filter_candidates_under_policy
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.engines.intraday_strategy_common import IntradayRegimeGate, gate_cache_lifetime
from app.engines.intraday_strategy_overview import _apply_signal_policy, _forecast_symbols
from app.providers.base import BaseDataProvider, DataCapability, QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.models import AiResearchReport, IntradaySignalLog
from app.strategies.strat_01_leader_arb import Strat01LeaderArb

NOW = datetime(2026, 12, 29, 10, tzinfo=CN_TZ)


def _quotes(changes, at=NOW):
    return [
        QuoteSnapshot(
            symbol=symbol,
            name=name,
            price=100 + change,
            prev_close=100,
            pct_chg=99,
            exchange_timestamp=at,
        )
        for (symbol, name, _), change in zip(CORE_REGIME_INDICES, changes, strict=False)
    ]


def _service(rows, *, policy=None, cache=None):
    provider = AsyncMock(return_value=(rows, "核验行情"))
    return MarketPulseService(
        SimpleNamespace(fetch_verified_spot_quotes=provider),
        cache or MemoryTTLCache(),
        policy or PolicyRegistry(None),
    ), provider


@pytest.mark.parametrize(
    ("changes", "status", "gate", "risk"),
    [
        ([-3] * 4, "active", -3, 2),
        ([2] * 4, "active", 3, -2),
        ([1.125] * 4, "active", 1.5, -1),
        ([2] * 3, "active", 2.2, -1.5),
        ([2] * 2, "insufficient", 0, 0),
        ([2, 2, -0.5, -0.5], "divergent", 0, 0),
        ([0.25] * 4, "neutral", 0, 0),
    ],
)
async def test_pulse_uses_price_and_previous_close_without_compounding(changes, status, gate, risk):
    policy = PolicyRegistry(None)
    before = policy.get_policy("ai.debate_policy").model_dump()
    service, provider = _service(_quotes(changes), policy=policy)
    pulse, same = await asyncio.gather(service.snapshot(NOW), service.snapshot(NOW))
    assert pulse == same
    assert (pulse.status, pulse.gate_adjustment, pulse.risk_shift_pct) == (status, gate, risk)
    assert policy.get_policy("ai.debate_policy").model_dump() == before
    assert policy.current_regime == "ALL"
    provider.assert_awaited_once()


async def test_pulse_rechecks_cached_quotes_and_policy_without_polling_during_breaks():
    policy = PolicyRegistry(None)
    rows = _quotes([2] * 4)
    service, provider = _service(rows, policy=policy)
    for clock in [(9, 25), (11, 30), (12, 30), (15, 0)]:
        assert (
            await service.snapshot(NOW.replace(hour=clock[0], minute=clock[1]))
        ).status == "closed"
    provider.assert_not_awaited()
    policy.set_current_regime("BEAR_DEFENSIVE")
    assert (await service.snapshot(NOW)).status == "guarded"
    policy.set_current_regime("ROTATION_FAN")
    assert (await service.snapshot(NOW)).gate_adjustment == 3
    await policy.set_governance_settings(
        adaptation={"max_gate_adjustment": 1.5, "max_quote_age_seconds": 15}
    )
    assert (await service.snapshot(NOW)).gate_adjustment == 1.5
    assert (await service.snapshot(NOW + timedelta(seconds=16))).status == "insufficient"
    await policy.set_governance_settings(adaptation={"live_enabled": False})
    assert (await service.snapshot(NOW)).status == "disabled"
    provider.assert_awaited_once()


@pytest.mark.parametrize(("count", "status"), [(4, "active"), (2, "insufficient")])
async def test_market_pulse_prefers_one_source_with_enough_verified_indices(count, status):
    class Feed(BaseDataProvider):
        capabilities = {DataCapability.SPOT_QUOTE}
        has_exchange_time = True

        def __init__(self, pid, priority, rows):
            self.provider_id, self.priority = pid, priority
            self.fetch_spot_quotes = AsyncMock(return_value=rows)

    # 三只新报价重复返回了更早的反向报价，去重时优先保留交易所时间较新的记录。
    primary = Feed("partial", 10, _quotes([-2] * 3) + _quotes([2] * 3, NOW - timedelta(seconds=10)))
    backup = Feed("backup", 20, _quotes([2] * count))
    pm = PluginManager()
    for feed in (primary, backup):
        pm.register(PluginDescriptor(
            plugin_id=feed.provider_id, name=feed.provider_id,
            category=PluginCategory.PROVIDER, instance=feed,
        ))
    router = DataRouter(pm)
    policy = PolicyRegistry(None)
    service = MarketPulseService(router, MemoryTTLCache(), policy)
    first = await service.snapshot(NOW)
    assert first.status == "active" and first.gate_adjustment < 0 and len(first.indices) == 3
    backup.fetch_spot_quotes.assert_not_awaited()
    # 配置从三只调到四只，原始缓存必须重查，不能让一只指数的重复行凑数。
    await policy.set_governance_settings(adaptation={"min_live_indices": 4})
    primary.fetch_spot_quotes.return_value = _quotes([-2]) * 4
    pulse = await service.snapshot(NOW)
    assert primary.fetch_spot_quotes.await_count == 2
    backup.fetch_spot_quotes.assert_awaited_once()
    assert (pulse.source, pulse.status, len(pulse.indices)) == ("backup", status, count)
    assert pulse.gate_adjustment == (3 if count == 4 else 0)


async def test_bad_ticks_and_duplicate_symbols_cannot_create_agreement():
    rows = _quotes([2] * 4)
    rows[1].prev_close = 0
    rows[2].price = float("nan")
    rows[3].price = 123
    rows += [
        _quotes([2] * 4, at)[1]
        for at in (
            None,
            NOW.replace(tzinfo=None),
            NOW + timedelta(seconds=1),
            NOW - timedelta(seconds=91),
        )
    ]
    rows += _quotes([-2], NOW - timedelta(seconds=1)) * 3
    service, _ = _service(rows)
    result = await service.snapshot(NOW)
    assert result.status == "insufficient" and result.gate_adjustment == 0
    assert [m.pct_chg for m in result.indices] == [2.0]


async def test_valid_cached_core_indices_and_provider_failure():
    cache = MemoryTTLCache()
    service, provider = _service([], cache=cache)
    key = "market:core_indices:2026-12-29:morning"
    rows = [q.model_dump(mode="json") for q in _quotes([-2] * 4)]
    await cache.set(key, {"items": [None, {"symbol": "000300.SH"}, *rows]})
    assert (await service.snapshot(NOW)).gate_adjustment == -3
    provider.assert_not_awaited()
    await cache.delete(key)
    provider.side_effect = TimeoutError()
    assert (await service.snapshot(NOW)).status == "insufficient"


@pytest.mark.parametrize(("hour", "minute"), [(11, 29), (14, 59)])
async def test_quote_expiration_bounds_fallback_cache_even_with_ttl_override(hour, minute):
    dt = NOW.replace(hour=hour, minute=minute, second=58)
    service, _ = _service(_quotes([-2] * 4, dt))
    pulse = await service.snapshot(dt)
    gate = {"index_expires_at": pulse.expires_at}
    assert gate_cache_lifetime(gate, dt) == 2
    expired = gate_cache_lifetime(gate, dt + timedelta(seconds=2))
    cache = MemoryTTLCache(ttl_provider=lambda: {"intraday:": 600})
    await cache.set("intraday:gate:last", gate, ttl_seconds=600)
    await cache.set("intraday:gate:last", gate, ttl_seconds=600, max_ttl_seconds=expired)
    assert await cache.get("intraday:gate:last") is None


async def test_gate_freeze_and_replay_never_need_present_market_data():
    service, _ = _service(_quotes([2] * 4))
    pulse = await service.snapshot(NOW)
    engine = IntradayStrategyEngine.__new__(IntradayStrategyEngine)
    engine.gate = IntradayRegimeGate()
    engine._policy = PolicyRegistry(None)
    base = {"score": 65, "broken_board_rate": 14, "limit_down_count": 1}
    observation = {}
    gate = engine._evaluate_gate_from_inputs(
        {"sentiment": base}, {"up_ratio": 65}, {}, {}, now=NOW, observation=observation, pulse=pulse
    )
    assert gate["index_adjustment"] == observation["index_adjustment"] == 3
    assert gate["index_quote_as_of"] == "2026-12-29 10:00:00"
    assert exposure("intraday.regime_gate", observation, {}) == gate["position_cap_pct"] / 100
    observation.pop("index_adjustment")
    unadjusted = engine._evaluate_gate_from_inputs(
        {"sentiment": base}, {"up_ratio": 65}, {}, {}, now=NOW
    )
    assert exposure("intraday.regime_gate", observation, {}) == unadjusted["position_cap_pct"] / 100
    assert unadjusted["gate_score"] == gate["unadjusted_gate_score"]
    advisor = pulse.model_copy(update={"status": "advisory"})
    advice = engine._evaluate_gate_from_inputs(
        {"sentiment": base}, {"up_ratio": 65}, {}, {}, now=NOW, pulse=advisor
    )
    assert advice["gate_score"] == unadjusted["gate_score"] and advice["index_adjustment"] == 0
    for sentiment in ({}, {**base, "limit_down_count": 40}, {**base, "broken_board_rate": 90}):
        defensive = engine._evaluate_gate_from_inputs(
            {"sentiment": sentiment},
            {"up_ratio": 65, "broken_board_count": 30},
            {},
            {},
            now=NOW,
            pulse=pulse,
        )
        assert defensive["mode"] == "DEFENSIVE_FREEZE" and defensive["index_adjustment"] == 0


def test_risk_budget_limits_both_roles_and_never_changes_total():
    policy = AiDebateTextPolicy(w_technical=0.26, w_bear_risk_audit=0.20)
    assert policy.bounded_risk_shift(-0.04) == 0
    policy = AiDebateTextPolicy(w_technical=0.11, w_bear_risk_audit=0.35)
    shift = policy.bounded_risk_shift(0.04)
    assert shift == pytest.approx(0.01)
    assert policy.w_technical - shift == pytest.approx(0.10)


def test_replay_vwap_applies_only_to_strategies_with_live_distance_filter():
    cfg = IntradayStrategyMatrixPolicy(max_dist_vwap_pct=2.5, min_emit_confidence=70)
    rows = [
        {"strategy_id": "strat_07_holding_t0", "dist_vwap_pct": 5.0, "base_confidence": 55},
        {"strategy_id": "strat_01_leader_arb", "dist_vwap_pct": 2.5, "base_confidence": 80},
        {"strategy_id": "strat_01_leader_arb", "dist_vwap_pct": 3.0, "base_confidence": 80},
        {"strategy_id": "strat_02_weak_to_strong", "dist_vwap_pct": 3.0, "base_confidence": 80},
        {"strategy_id": "strat_04_first_yin_rebound", "dist_vwap_pct": 3.0, "base_confidence": 80},
        {"strategy_id": "strat_05_tail_t1", "dist_vwap_pct": 3.0, "base_confidence": 80, "above_vwap_ratio": 0.9},
    ]
    hits = _filter_candidates_under_policy(rows, cfg.model_dump())
    assert [r["strategy_id"] for r in hits] == ["strat_07_holding_t0", "strat_01_leader_arb"]


async def test_cooling_caps_lhb_and_replay_identically_and_preserves_red_alerts():
    sid = "strat_01_leader_arb"
    cfg = IntradayStrategyMatrixPolicy(cooled_strategies=[sid], cooled_confidence_cap=60)
    forecast = AsyncMock(return_value={"has_lhb_data": True, "action_probs": {"lock_hold": 0.95}})
    signal = {"symbol": "600000.SH", "risk_level": "red", "confidence_score": 95}
    await _apply_signal_policy(
        {sid: [signal]}, cfg, cfg, "ALL", SimpleNamespace(forecast_stock_next_day=forecast), 58, {}
    )
    assert signal["confidence_score"] == 60 and signal["risk_level"] == "red"
    test_row = {"strategy_id": sid, "base_confidence": 95, "lhb_p_lock": 0.95}
    (replay,) = _filter_candidates_under_policy([test_row], cfg.model_dump())
    assert replay["replayed_confidence"] == 60
    with pytest.raises(ValidationError):
        IntradayStrategyMatrixPolicy(cooled_confidence_cap=63)
    diff = {
        f"multipliers.{sid}": {"before": 1, "after": 0.9},
        "cooled_strategies": {"before": ["a", "b"], "after": ["a", "c"]},
    }
    assert changed_strategy_ids(diff) == {sid, "b", "c"}
    assert changed_strategy_ids({**diff, "min_emit_confidence": {"before": 58, "after": 60}}) is None
    assert changed_strategy_ids({"cooled_confidence_cap": {}}, cooled=[sid]) == {sid}
    assert changed_strategy_ids({"t0_min_net_spread_pct": {}, "seal_decay_alert_pct": {}}) == set()
    assert sid not in changed_strategy_ids({"max_dist_vwap_pct": {"before": 4.1, "after": 3.8}})


def test_tail_capture_keeps_lhb_quota_within_allowed_strategies():
    first, tail = "strat_01_leader_arb", "strat_05_tail_t1"
    hits = {
        first: [dict(symbol=f"600{i:03d}.SH", confidence_score=50 + i) for i in range(35)],
        tail: [dict(symbol="000001.SZ", confidence_score=80)],
    }
    observed = {tail: [{"symbol": "000002.SZ"}]}
    assert _forecast_symbols(hits, observed, {tail}) == ["000001.SZ", "000002.SZ"]
    assert not _forecast_symbols(hits, observed, set())
    combined = _forecast_symbols(hits, observed, {first, tail})
    assert len(combined) == 30 and combined[:2] == ["600034.SH", "000001.SZ"]
    assert "000002.SZ" not in combined


async def test_leader_candidate_and_live_hit_share_lhb_but_hit_has_priority():
    sid, symbol = "strat_01_leader_arb", "600000.SH"
    cfg = IntradayStrategyMatrixPolicy()
    quote = QuoteSnapshot(symbol=symbol, name="联动", price=10.6, open=10.3, low=10, prev_close=10, pct_chg=6)
    micro = SimpleNamespace(dist_vwap_pct=3.5, ret_3m=1.5, is_at_limit_up=False, vwap=10.24)
    strategy = Strat01LeaderArb(lambda **kw: {"symbol": symbol, "confidence_score": kw["confidence_score"]})
    args = dict(
        dt=NOW, td_str=NOW.date().isoformat(),
        locked_themes=[dict(theme="主线", leader_label="龙头", leader_name="龙头", lu_count=3)],
        eligible_quotes={symbol: quote}, micro_map={symbol: micro}, ind_map={symbol: "主线"},
        concept_map={}, prev_lu_map={symbol: {}}, daily_ctx={},
    )
    samples = []
    assert not strategy._signals(samples=samples, max_dist_vwap_pct=3.4, **args)
    hit, = strategy._signals(samples=samples, max_dist_vwap_pct=3.8, **args)
    sample, = samples
    forecast = AsyncMock(return_value={"has_lhb_data": True, "action_probs": {"dump_open": 0.7}})
    extra = [{"symbol": f"600{i:03d}.SH"} for i in range(1, 31)]
    await _apply_signal_policy(
        {sid: [hit]}, cfg, cfg, "ALL", SimpleNamespace(forecast_stock_next_day=forecast), 58, {},
        {sid: [*extra, sample]},
    )
    assert forecast.await_count == 30
    assert forecast.await_args_list[0].args == (symbol,)
    assert "lhb_next_day_forecast" not in extra[-1]
    row = dict(strategy_id=sid, base_confidence=sample["confidence_score"], dist_vwap_pct=3.5,
               lhb_p_dump=sample["lhb_next_day_forecast"]["sell_pressure_prob"])
    replay, = _filter_candidates_under_policy([row], cfg.model_dump())
    assert replay["replayed_confidence"] == hit["confidence_score"] < sample["confidence_score"]
    micro.dist_vwap_pct = 3.9
    assert not strategy._signals(max_dist_vwap_pct=4.2, **args)


@pytest.mark.parametrize(
    "patch",
    [
        {"max_gate_adjustment": 5.1},
        {"max_risk_shift_pct": 4.1},
        {"learning_rate": float("inf")},
        {"neutral_move_pct": 0.8, "full_move_pct": 1.1},
        {"min_live_indices": 2},
        {"live_enabled": "false"},
        {"min_samples": True},
        {"unregistered": 0},
    ],
)
async def test_invalid_config_is_atomic(patch):
    policy = PolicyRegistry(None)
    with pytest.raises(ValidationError):
        await policy.set_governance_settings(autonomy_level="lv3_bounded_auto", adaptation=patch)
    assert policy.adaptation == EvolutionAdaptationConfig()
    assert policy.autonomy_level == "lv2_guarded_semi"


def test_detection_thresholds_are_global_and_hysteresis_requires_previous_regime():
    registry = PolicyRegistry(None)
    update = {"hysteresis_points": 3}
    assert registry.validate_patch("market.cycle_regime", "ALL", update)["ok"]
    assert not registry.validate_patch("market.cycle_regime", "ALL", {"hysteresis_points": 2})["ok"]
    assert not registry.validate_patch("market.cycle_regime", "TREND_BULL", update)["ok"]
    cfg = MarketCycleRegimePolicy()
    inputs = dict(
        index_trend_score=cfg.bear_index_score_max + 3.2,
        breadth_ma20_pct=None,
        breadth_ma60_pct=None,
        sentiment_score=None,
        broken_board_rate=None,
        volume_ratio_ma5=None,
    )
    result = classify_market_cycle_regime(**inputs, prev_regime="BEAR_DEFENSIVE")
    assert result["regime"] == "BEAR_DEFENSIVE" and result["sentiment_score"] is None
    assert (
        classify_market_cycle_regime(
            **inputs, prev_regime="BEAR_DEFENSIVE", policy=MarketCycleRegimePolicy(**update)
        )["regime"]
        == "ROTATION_FAN"
    )
    inputs.update(index_trend_score=70, sentiment_score=0, broken_board_rate=90)
    assert classify_market_cycle_regime(**inputs)["regime"] == "BEAR_DEFENSIVE"


def test_strategy_preserves_zero_no_sample_and_exact_benchmark_pairs():
    cfg = EvolutionAdaptationConfig()
    td = NOW.date().isoformat()
    signal = IntradaySignalLog(trade_date=td, symbol="600000.SH", t1_close_ret_pct=-1.0)
    unmatched = IntradaySignalLog(trade_date=td, symbol="300001.SZ", t1_close_ret_pct=-1.0)
    bench = {("000001.SH", td): 100, ("000001.SH", "2026-12-30"): 96}
    assert benchmark_return(bench, "300001.SZ", td, 1) is None
    assert benchmark_return(bench, "600000.SH", td, 3) is None
    empty = strategy_card("sid", [], 1, False, bench, cfg)
    assert empty["win_rate_pct"] is None and empty["avg_excess_pct"] is None
    assert next_multiplier(empty, cfg) == 1
    card = strategy_card("sid", [signal] * 3 + [unmatched] * 3, 1, False, bench, cfg)
    assert card["win_rate_pct"] == 0 and card["consecutive_losses"] == 6
    assert card["learning_return_pct"] == -0.3 and card["avg_t1_close_pct"] == -1
    assert card["benchmark_samples"] == 3 and card["avg_excess_pct"] == 3
    assert next_multiplier(card, cfg) == 0.88
    assert next_multiplier(card, EvolutionAdaptationConfig(max_multiplier_step=0.04)) == 0.96
    mild = {**card, "health_status": "warning", "learning_return_pct": -0.1}
    assert next_multiplier(mild, cfg) < next_multiplier({**mild, "win_rate_pct": 50}, cfg)


def test_report_calibration_prefers_structured_stance_and_separates_beta():
    day = NOW.date()
    target = trading_calendar.add_trading_days(day, 5).isoformat()
    bench = {("000001.SH", day.isoformat()): 100, ("000001.SH", target): 95}

    def report(symbol, ret, regime="TREND_BULL"):
        return AiResearchReport(
            trade_date=day.isoformat(),
            engine_mode="llm",
            symbol=symbol,
            ret_t5=ret,
            verdict="回避",
            dossier_json=json.dumps({"stance": "bullish", "debate_context": {"regime": regime}}),
        )

    result = calibrate_reports(
        [
            report("600000.SH", -4),
            report("600000.SH", -7),
            report("600001.SH", -8),
            report("300001.SZ", 2),
            report("600003.SH", -6, "BEAR_DEFENSIVE"),
        ],
        bench,
        "TREND_BULL",
        -3,
    )
    assert result["bullish_samples"] == 3 and result["bullish_t5_hit_rate_pct"] == 33.3
    assert result["benchmark_samples"] == 2 and result["avg_excess_pct"] == -1
    assert result["market_misses"] == 1 and result["bull_miss_count"] == 1
    assert result["recent_bull_misses"][0]["symbol"] == "600001.SH"
    assert result["paired_avg_ret_t5"] == -6
    fallback = report("600000.SH", -7)
    fallback.engine_mode = "quant_fallback"
    result = calibrate_reports([fallback], bench, "TREND_BULL", -3)
    assert result["bullish_samples"] == 1 and result["benchmark_samples"] == 0
    assert result["paired_avg_ret_t5"] is None


async def test_debate_uses_recent_guidelines_and_archives_exact_live_weights():
    prompts = []

    async def complete(messages, **kwargs):
        prompts.append(messages[0]["content"])
        return {"content": "中性观望"}

    policy = PolicyRegistry(None)
    base = policy.get_policy("ai.debate_policy")
    base.evolution_guidelines = [f"第{i}条测试经验" for i in range(1, 10)]
    pulse, _ = _service(_quotes([-1.125] * 4), policy=policy)
    svc = MultiAgentResearchService(
        SimpleNamespace(complete_text=complete),
        None,
        None,
        None,
        None,
        None,
        policy_registry=policy,
        market_pulse=SimpleNamespace(snapshot=lambda: pulse.snapshot(NOW)),
    )
    svc._build_grounded_dossier = AsyncMock(
        return_value={
            "symbol": "600000.SH",
            "name": "测试",
            "price": 10,
            "theme": "",
            "pct_chg": 0,
            "sentiment": {"score": 0, "stage": "退潮"},
            "left_right": {
                "verdict": "中性",
                "left_side": {"score": 0, "key_support": 9, "knife_risk_triggered": False},
                "right_side": {
                    "score": 0,
                    "stop_loss_price": 9,
                    "target_price": 12,
                    "risk_reward_ratio": 2,
                },
            },
        }
    )
    svc._slice_dossier_for_role = lambda *_: {}
    svc._deterministic_specialist_report = lambda *_: "测试"
    svc._deterministic_debate_report = lambda *_: "测试"
    svc._deterministic_chief_verdict = lambda *_: "测试"
    svc._archive_research_report = AsyncMock(return_value=1)
    events = [event async for event in svc.stream_multi_agent_debate("600000.SH")]
    chief = next(msg for msg in prompts if "首席策略风控官" in msg)
    assert "第9条测试经验" in chief and "第1条测试经验" not in chief
    assert "空头风控审计=25.00%" in chief and "技术结构=21.00%" in chief
    assert "4 只指数同向走弱" in chief and "盘中大盘修正" in events[-2]["content"]
    archived = svc._archive_research_report.await_args.args[0]["debate_context"]
    assert "主线龙头联动套利" in archived["cycle_guidance"] and archived["cycle_guidance"] in chief
    copilot = CopilotAgentService(SimpleNamespace(policy_registry=policy), None, None)
    prompt = copilot._build_system_prompt(
        page_context="复盘",
        page_id="review",
        focus_symbol="600000.SH",
        page_state={},
        enable_tools=False,
    )
    assert archived["cycle_guidance"] in prompt
    assert "第5条测试经验" in prompt and "第4条测试经验" not in prompt
    assert archived["market_pulse"]["as_of"] == "2026-12-29 10:00:00"
    assert archived["role_weights"]["空头风控审计"] == 0.25
    assert sum(archived["role_weights"].values()) == pytest.approx(1)
    assert policy.get_policy("ai.debate_policy").w_bear_risk_audit == 0.24
    await policy.set_governance_settings(autonomy_level="lv1_advisory")
    prompts.clear()
    events = [event async for event in svc.stream_multi_agent_debate("600000.SH")]
    chief = next(msg for msg in prompts if "首席策略风控官" in msg)
    assert "空头风控审计=24.00%" in chief and "仅展示建议" in events[-2]["content"]
