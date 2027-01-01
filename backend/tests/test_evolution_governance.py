"""交叉核验版本治理、样本归属、交易日对齐和首次触发证据。"""

import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from evolution_fixtures import evo_env as evo_env
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.ai.agents import MultiAgentResearchService
from app.core import calendar
from app.core.calendar import CN_TZ, trading_calendar
from app.core.config_center import default_scheduler_jobs
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution.ledger import DecisionLedger
from app.engines.intraday_strategy import IntradayStrategyEngine
from app.storage.cache import MemoryTTLCache
from app.storage.evolution_state import EvolutionConflict, load_fast_progress
from app.storage.models import (
    AiResearchReport,
    DecisionSignalRecord,
    IntradaySignalLog,
    PolicyVersion,
    TradeJournalEntry,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("advisory", [False, True])
async def test_fast_cycle_checkpoint_survives_interrupted_shadow_and_restart(evo_env, monkeypatch, advisory):
    """降权或建议已提交后巡检失败，重试不能再次消耗相同触发日的证据。"""
    db, policy, evo = evo_env["db"], evo_env["policy"], evo_env["evo"]
    sid, domain = "strat_02_weak_to_strong", "intraday.strategy_matrix"
    if advisory:
        await policy.set_governance_settings(autonomy_level="lv1_advisory")
    latest = trading_calendar.latest_completed_trading_day()

    async def seed(offset):
        day = trading_calendar.add_trading_days(latest, offset).isoformat()
        async with db.session() as sess:
            for i in range(7):
                sess.add(IntradaySignalLog(
                    signal_id=f"{day}:{sid}:{i}", symbol=f"60000{i}.SH", strategy_id=sid,
                    trade_date=day, trigger_price=10, t1_close_ret_pct=-4, t1_calculation_version=1,
                ))

    await seed(-2)
    with monkeypatch.context() as m:
        m.setattr(evo, "evaluate_running_shadows", AsyncMock(side_effect=RuntimeError("影子计分中断")))
        with pytest.raises(RuntimeError, match="影子计分中断"):
            await evo.run_fast_adaptation_cycle()

    await policy.hydrate_from_db()
    expected = 1.0 if advisory else 0.88
    assert policy.get_policy(domain, "ALL").multipliers[sid] == pytest.approx(expected)
    retry = await evo.run_fast_adaptation_cycle()
    assert not retry["applied_defensive_version"] and not retry["created_proposals"]
    assert policy.get_policy(domain, "ALL").multipliers[sid] == pytest.approx(expected)
    assert len(await evo.list_proposals()) == int(advisory)

    await seed(-1)
    new_day = await evo.run_fast_adaptation_cycle()
    assert new_day["created_proposals"] if advisory else new_day["applied_defensive_version"]


@pytest.mark.asyncio
@pytest.mark.parametrize("delta", [-4, 4])
async def test_concurrent_matrix_change_does_not_cancel_watchdog(evo_env, monkeypatch, delta):
    db, policy, engine = evo_env["db"], evo_env["policy"], evo_env["evo"]
    sid = "strat_02_weak_to_strong"
    day = trading_calendar.previous_trading_day(trading_calendar.latest_completed_trading_day()).isoformat()
    await policy.set_governance_settings(autonomy_level="lv1_advisory")
    async with db.session() as sess:
        for i in range(7):
            sess.add(IntradaySignalLog(
                signal_id=f"{day}:{i}", trade_date=day, symbol=f"60000{i}.SH", strategy_id=sid,
                trigger_price=10, t1_close_ret_pct=delta, t1_calculation_version=1,
            ))

    create = engine.create_proposal

    async def change_before_submit(**kwargs):
        await policy.activate_patch(domain="intraday.strategy_matrix", regime="ALL",
                                    patch={"min_emit_confidence": 60}, actor="user", reason="人工调整")
        return await create(**kwargs)

    monkeypatch.setattr(engine, "create_proposal", change_before_submit)
    for name in ("run_canary_watchdog", "evaluate_running_shadows"):
        monkeypatch.setattr(engine, name, AsyncMock(wraps=getattr(engine, name)))
    result = await engine.run_fast_adaptation_cycle()
    engine.run_canary_watchdog.assert_awaited_once()
    engine.evaluate_running_shadows.assert_awaited_once()
    assert not result["created_proposals"] and len(await policy.list_versions()) == 1
    async with db.read_session() as sess:
        assert sid not in await load_fast_progress(sess, "ALL")


async def test_explicit_rollback_only_accepts_same_domain_and_regime(evo_env):
    policy, db = evo_env["policy"], evo_env["db"]
    domain, regime = "intraday.strategy_matrix", "TREND_BULL"
    other = await policy.activate_patch(
        domain=domain, regime="ROTATION_FAN", patch={"max_dist_vwap_pct": 2.5}, actor="user", reason="轮动",
    )
    current = await policy.activate_patch(
        domain=domain, regime=regime, patch={"max_dist_vwap_pct": 3.1}, actor="user", reason="趋势",
    )
    for wrong in (other["version_id"], "pv_missing", f"default:{domain}:ALL", "default:ai.debate_policy:TREND_BULL"):
        with pytest.raises(ValueError):
            await policy.rollback_to_version(domain=domain, regime=regime, target_version_id=wrong)
    with pytest.raises(ValueError):
        await policy.rollback_to_version(domain="ai.debate_policy", regime=regime, target_version_id=current["version_id"])
    for slot, activation in ((regime, current), ("ROTATION_FAN", other)):
        assert policy.get_policy_meta(domain, slot)["version_id"] == activation["version_id"]
        async with db.read_session() as sess:
            assert (await sess.get(PolicyVersion, activation["version_id"])).status == "canary"
    await policy.rollback_to_version(domain=domain, regime=regime, target_version_id=current["parent_version_id"])
    await policy.hydrate_from_db()
    assert policy.get_policy_meta(domain, regime)["version_id"] == current["parent_version_id"]


@pytest.mark.asyncio
async def test_approved_proposal_cannot_be_rejected_or_restarted(evo_env):
    engine, policy, db = evo_env["evo"], evo_env["policy"], evo_env["db"]
    domain = "ai.debate_policy"
    proposal = await engine.create_proposal(
        domain=domain, regime="ALL", patch={"regime_playbook_hint": "关注回撤"},
        title="策略审批", diagnosis_md="重复请求不得破坏已发布状态",
    )
    pid = proposal["proposal_id"]
    approved = await engine.decide_proposal(proposal_id=pid, decision="approve")
    for decision in ("reject", "approve", "start_shadow"):
        with pytest.raises(ValueError):
            await engine.decide_proposal(proposal_id=pid, decision=decision, feedback="旧页面误操作")
    assert (await engine.list_proposals())[0]["status"] == "canary_active"
    assert policy.get_policy_meta(domain, "ALL")["version_id"] == approved["activated_version"]["version_id"]
    async with db.read_session() as sess:
        assert await sess.scalar(select(TradeJournalEntry)) is None


@pytest.mark.asyncio
async def test_small_integer_cycle_threshold_moves_by_one_board(evo_env):
    policy = evo_env["policy"]
    domain = "market.cycle_regime"
    for level in (3, 2, 3, 4):
        await policy.activate_patch(
            domain=domain, regime="ALL", patch={"hot_min_boards": level},
            actor="user", reason="逐板验证", canary_days=0,
        )
    assert not policy.validate_patch(domain, "ALL", {"hot_min_boards": 6})["ok"]
    assert not policy.validate_patch(domain, "ALL", {"hot_min_boards": 1})["ok"]
    domain = "intraday.regime_gate"
    await policy.activate_patch(
        domain=domain, regime="ALL", patch={"defensive_position_cap_pct": 0}, actor="user",
        reason="模拟人工清仓保护", canary_days=0, allow_large_step=True,
    )
    assert not policy.validate_patch(domain, "ALL", {"defensive_position_cap_pct": 2})["ok"]
    for level in (1, 2, 3, 4):
        await policy.activate_patch(
            domain=domain, regime="ALL", patch={"defensive_position_cap_pct": level},
            actor="user", reason="逐点验证", canary_days=0,
        )


async def test_checkpoint_rolls_back_if_version_insert_fails(evo_env):
    policy, db = evo_env["policy"], evo_env["db"]
    domain, sid = "intraday.strategy_matrix", "strat_02_weak_to_strong"
    kwargs = dict(
        domain=domain, regime="ALL", patch={"multipliers": {sid: 0.9}}, actor="fast_loop",
        processed_samples={sid: "2026-12-25"}, reason="原子发布",
    )
    async with db.session() as sess:
        await sess.execute(text(
            "CREATE TRIGGER fail_publish BEFORE INSERT ON policy_versions "
            "BEGIN SELECT RAISE(ABORT, 'failed insert'); END"
        ))
    with pytest.raises(IntegrityError):
        await policy.activate_patch(**kwargs)
    assert policy.get_policy(domain).multipliers[sid] == 1
    async with db.session() as sess:
        await sess.execute(text("DROP TRIGGER fail_publish"))
    await policy.activate_patch(**kwargs)
    with pytest.raises(ValueError, match="样本已经处理"):
        await policy.activate_patch(**(kwargs | {"patch": {"multipliers": {sid: 0.8}}}))
    assert len(await policy.list_versions()) == 1
    assert policy.get_policy(domain).multipliers[sid] == pytest.approx(0.9)


async def test_unfinished_canary_does_not_become_stable_on_rollback(evo_env):
    policy, db, engine = evo_env["policy"], evo_env["db"], evo_env["evo"]
    domain = "intraday.strategy_matrix"

    async def publish(score, days=5):
        return (await policy.activate_patch(
            domain=domain, regime="ALL", patch={"min_emit_confidence": score},
            actor="user", reason="生命周期验证", canary_days=days,
        ))["version_id"]

    stable = await publish(60, 0)
    proposal = await engine.create_proposal(
        domain=domain, regime="ALL", patch={"min_emit_confidence": 61}, title="灰度", diagnosis_md="验证重开",
    )
    result = await engine.decide_proposal(proposal_id=proposal["proposal_id"], decision="approve")
    unfinished = result["activated_version"]["version_id"]
    async with db.session() as sess:
        version = await sess.get(PolicyVersion, unfinished)
        version.canary_until_date = trading_calendar.latest_completed_trading_day().isoformat()
    await engine.run_canary_watchdog()
    async with db.read_session() as sess:
        stale = await sess.get(PolicyVersion, unfinished)
        assert json.loads(stale.metrics_json)["watchdog_outcome"] == "needs_review"
    await publish(62)
    assert (await engine.list_proposals())[0]["status"] == "archived"
    result = await policy.rollback_to_version(domain=domain, regime="ALL")
    assert result["to_version"] == stable
    await policy.rollback_to_version(domain=domain, regime="ALL", target_version_id=unfinished)
    await policy.hydrate_from_db()
    assert policy.get_policy_meta(domain)["status"] == "canary"
    restored, = await engine.list_proposals()
    assert restored["status"] == "canary_active" and restored["watchdog_outcome"] is None
    async with db.read_session() as sess:
        fresh = await sess.get(PolicyVersion, unfinished)
        assert fresh.activated_at > stale.activated_at and fresh.canary_until_date > stale.canary_until_date
    assert not await policy.settle_canary(stale, outcome="no_degradation", reason="旧一轮巡检")
    with pytest.raises(EvolutionConflict):
        await policy.rollback_to_version(
            domain=domain, regime="ALL", expected_version_id=unfinished, expected_activated_at=stale.activated_at,
        )


async def test_concurrent_approval_rejection_and_stale_watchdog(evo_env):
    policy, engine, db = evo_env["policy"], evo_env["evo"], evo_env["db"]
    domain = "ai.debate_policy"
    prop = await engine.create_proposal(
        domain=domain, regime="ALL", patch={"regime_playbook_hint": "人工准则"},
        title="申请", diagnosis_md="检查并发审批",
    )
    pid = prop["proposal_id"]
    results = await asyncio.gather(
        *(engine.decide_proposal(proposal_id=pid, decision=decision, feedback="核验")
          for decision in ("approve", "reject")), return_exceptions=True,
    )
    assert sum(isinstance(r, ValueError) for r in results) == 1
    winner, = [r for r in results if isinstance(r, dict)]
    saved, = await engine.list_proposals()
    assert saved["status"] == winner["status"]
    assert len(await policy.list_versions()) == int(saved["status"] == "canary_active")

    # 模拟读取灰度后另一请求已发布新版本，旧裁决不能恢复旧版本或覆盖新版本。
    first = await policy.activate_patch(
        domain=domain, regime="ALL", patch={"regime_playbook_hint": "第一版"}, actor="user", reason="人工发布",
    )
    async with db.read_session() as sess:
        stale = await sess.get(PolicyVersion, first["version_id"])
    live = await policy.activate_patch(
        domain=domain, regime="ALL", patch={"regime_playbook_hint": "第二版"}, actor="user", reason="替换旧版",
    )
    assert not await policy.settle_canary(stale, outcome="supported", reason="过期结论")
    with pytest.raises(ValueError, match="灰度版本已变化"):
        await policy.rollback_to_version(domain=domain, regime="ALL", expected_version_id=stale.version_id)
    await policy.hydrate_from_db()
    assert policy.get_policy_meta(domain)["version_id"] == live["version_id"]
    assert [v["status"] for v in await policy.list_versions() if v["status"] != "archived"] == ["canary"]


async def test_canary_separates_manual_observation_and_silent_cooling(evo_env):
    policy, engine, db = evo_env["policy"], evo_env["evo"], evo_env["db"]
    policy.ledger = DecisionLedger(evo_env["lake"])
    manual = await engine.create_proposal(
        domain="market.cycle_regime", regime="TREND_BULL", patch={"preferred_style": "顺势"},
        title="不可回放字段", diagnosis_md="只结束人工观察",
    )
    approval = await engine.decide_proposal(proposal_id=manual["proposal_id"], decision="approve")
    first = approval["activated_version"]["version_id"]
    second = (await policy.activate_patch(
        domain="intraday.strategy_matrix", regime="BEAR_DEFENSIVE",
        patch={"cooled_strategies": ["strat_02_weak_to_strong"]}, actor="fast_loop", reason="防守静默",
    ))["version_id"]
    async with db.session() as sess:
        for row in (await sess.scalars(select(PolicyVersion))).all():
            row.canary_until_date = trading_calendar.latest_completed_trading_day().isoformat()
    result = await engine.run_canary_watchdog()
    assert result["graduated"] == [first]
    versions = {v["version_id"]: v for v in await policy.list_versions()}
    assert versions[first]["metrics"]["watchdog_outcome"] == "manual_only"
    assert versions[second]["metrics"]["watchdog_outcome"] == "needs_review"
    assert versions[second]["status"] == "canary"
    await engine.run_canary_watchdog()
    assert sum(r["action_type"] == "canary_review_required" for r in await engine.list_audit_events()) == 1


async def test_holding_and_cancel_only_are_manual_even_with_unrelated_buy_samples(evo_env, monkeypatch):
    replay, engine, db = evo_env["replay"], evo_env["evo"], evo_env["db"]
    domain, t0 = "intraday.strategy_matrix", "strat_07_holding_t0"
    buy = "strat_05_tail_t1"
    wrong = [dict(strategy_id=buy, trade_date="2026-12-22", t1_close_ret_pct=5)] * 30
    monkeypatch.setattr(replay, "load_replay_dataset", AsyncMock(return_value=wrong))
    for patch in ({"multipliers": {t0: 0.9}}, {"cooled_strategies": [t0]}, {"seal_decay_alert_pct": -42}):
        sim = await replay.simulate_policy_patch(domain=domain, regime="ALL", patch=patch)
        assert sim["evidence_mode"] == "manual_only" and sim["sample_count"] == 0
        assert sim["requires_manual_approval"] and not sim["evidence_passed"]
    replay.load_replay_dataset.assert_not_awaited()
    mixed = {"multipliers": {t0: 0.9, "strat_02_weak_to_strong": 0.9}}
    sim = await replay.simulate_policy_patch(domain=domain, regime="ALL", patch=mixed)
    assert sim["sample_count"] == 0 and sim["unsupported_fields"] == [f"multipliers.{t0}"]
    created = await engine.create_proposal(
        domain=domain, regime="ALL", patch={"t0_min_net_spread_pct": 1.3}, title="做 T", diagnosis_md="人工验证",
    )
    await engine.decide_proposal(proposal_id=created["proposal_id"], decision="approve")
    async with db.session() as sess:
        version = await sess.scalar(select(PolicyVersion))
        version.canary_until_date = trading_calendar.latest_completed_trading_day().isoformat()
    await engine.run_canary_watchdog()
    item, = await engine.list_proposals()
    assert (item["status"], item["watchdog_outcome"]) == ("stable_active", "manual_only")


async def test_shadow_cannot_overwrite_manual_rejection_or_change_baseline(evo_env, monkeypatch):
    policy, engine, replay = evo_env["policy"], evo_env["evo"], evo_env["replay"]
    domain = "market.cycle_regime"
    prop = await engine.create_proposal(
        domain=domain, regime="ALL", patch={"hysteresis_points": 3.0}, title="配对", diagnosis_md="竞态",
    )
    pid = prop["proposal_id"]
    await engine.decide_proposal(proposal_id=pid, decision="start_shadow")
    original = replay.simulate_policy_patch

    async def reject_during_replay(**kwargs):
        await engine.decide_proposal(proposal_id=pid, decision="reject", feedback="撤销")
        return await original(**kwargs)

    with monkeypatch.context() as m:
        m.setattr(replay, "simulate_policy_patch", reject_during_replay)
        result = await engine.evaluate_running_shadows()
    assert not result["auto_activated"] and not result["promoted_to_approval"]
    assert (await engine.list_proposals())[0]["status"] == "rejected"
    other = await engine.create_proposal(
        domain=domain, regime="ALL", patch={"hysteresis_points": 3.0}, title="切版本", diagnosis_md="失效基线",
    )
    await engine.decide_proposal(proposal_id=other["proposal_id"], decision="start_shadow")
    await policy.activate_patch(
        domain=domain, regime="ALL", patch={"hot_min_boards": 5}, actor="user", reason="人工调整",
    )
    assert (await engine.evaluate_running_shadows())["rejected"] == [other["proposal_id"]]


def _bar(symbol, day, price, factor=1.0):
    return dict(
        symbol=symbol, trade_date=day, open=price, high=price, low=price, close=price, volume=1000,
        amount=1000 * price, adj_factor=factor,
    )


async def test_candidate_backfill_cannot_substitute_missing_sessions(evo_env):
    lake, replay = evo_env["lake"], evo_env["replay"]
    end = trading_calendar.latest_completed_trading_day()
    days = [trading_calendar.add_trading_days(end, n) for n in range(-4, 1)]
    symbols = ["600000.SH", "600001.SH", "600002.SH"]
    lake.upsert_intraday_candidate_features([
        {"trade_date": days[0].isoformat(), "symbol": s, "strategy_id": "strat_04_first_yin_rebound",
         "price": 10, "base_confidence": 80} for s in symbols
    ])
    # 三只分别缺触发日、T+1、T+3。最后一只 T+1 跨除权日。
    lake.upsert_daily_bars([
        _bar(s, day, 5.1 if n else 10, 2 if n else 1)
        for s, gap in zip(symbols, [0, 1, 3], strict=True)
        for n, day in enumerate(days) if n != gap
    ])
    hit, = await replay.load_replay_dataset()
    assert hit["symbol"] == symbols[2]
    assert hit["t1_close_ret_pct"] == 2 and hit["t3_close_ret_pct"] is None
    lake.upsert_daily_bars([_bar(symbols[2], days[3], 5.2, 2)])
    final, = await replay.load_replay_dataset()
    assert final["t3_close_ret_pct"] == 4


async def test_bad_prices_never_mature_or_contaminate_other_rows(evo_env):
    lake, db, engine = evo_env["lake"], evo_env["db"], evo_env["evo"]
    intraday = IntradayStrategyEngine(None, lake, db, MemoryTTLCache(), None, None, None, None)
    end = trading_calendar.latest_completed_trading_day()
    day = trading_calendar.previous_trading_day(end)
    symbols = [f"60000{i}.SH" for i in range(5)]
    sid = "strat_02_weak_to_strong"
    async with db.session() as sess:
        for sym in symbols:
            sess.add(IntradaySignalLog(
                signal_id=sym, trade_date=day.isoformat(), symbol=sym, strategy_id=sid, trigger_price=10,
            ))
    lake.upsert_daily_bars([_bar(sym, d, 10 if d == day else 10.5) for d in (day, end) for sym in symbols])
    with lake._lock:
        for sym, expr in zip(symbols[:4], ("close=0", "adj_factor='NaN'", "adj_factor=0", "open=0, high='Inf'"), strict=True):
            lake.conn.execute(f"UPDATE daily_bars SET {expr} WHERE symbol=? AND trade_date=?", [sym, end])
    assert await intraday.backfill_signal_realizations() == 2
    await engine._postmortem.sync_and_backfill_decisions(force=True)
    async with db.read_session() as sess:
        rows = (await sess.scalars(select(IntradaySignalLog).order_by(IntradaySignalLog.symbol))).all()
        assert [r.t1_close_ret_pct for r in rows] == [None, None, None, 5, 5]
        assert rows[3].t1_open_ret_pct is None and rows[3].t1_high_ret_pct is None
        decisions = (await sess.scalars(select(DecisionSignalRecord).order_by(DecisionSignalRecord.symbol))).all()
        assert [r.ret_t1_close for r in decisions] == [None, None, None, 5, 5]
    stats = (await intraday.get_signal_history())["stats"]
    assert stats["avg_t1_high_ret_pct"] == 5 and stats["t1_high_1_5_win_rate"] == 100
    lake.upsert_daily_bars([_bar(sym, end, 10.5) for sym in symbols[:3]])
    assert await intraday.backfill_signal_realizations() == 3


async def test_switch_day_keeps_tail_policy_and_only_suggests_for_previous_regime(evo_env, monkeypatch):
    policy, db, engine = evo_env["policy"], evo_env["db"], evo_env["evo"]
    domain, sid = "intraday.strategy_matrix", "strat_05_tail_t1"
    day = trading_calendar.previous_trading_day(trading_calendar.latest_completed_trading_day())
    await policy.set_governance_settings(current_regime="TREND_BULL")
    intraday = IntradayStrategyEngine(
        None, evo_env["lake"], db, MemoryTTLCache(), None, None, None, None, policy_registry=policy,
    )
    version = policy.get_policy_meta(domain, "TREND_BULL")["version_id"]
    signals = [
        dict(
            signal_id=f"tail-{i}", strategy_id=sid, symbol=f"60000{i}.SH", name="样本",
            strategy_name="尾盘", sub_tag="尾盘", triggered_at="14:45:00", theme="样本", price=10,
            vwap=10, dist_vwap_pct=0, confidence_score=81, entry_zone="", stop_rule="", reasons=[],
            lhb_next_day_forecast={"sell_pressure_prob": 0.65, "hold_support_prob": 0.1},
        ) for i in range(6)
    ]
    compute = AsyncMock(return_value={
        "trade_date": day.isoformat(), "signals_by_strategy": {sid: signals},
        "_signal_context": {"regime": "TREND_BULL", "version_id": version, "gate_score": 65},
    })
    monkeypatch.setattr(intraday, "_compute_overview_unlocked", compute)
    saved = await intraday.record_tail_t1_signals(datetime(day.year, day.month, day.day, 14, 45, tzinfo=CN_TZ))
    assert saved["recorded"] == 5 and compute.await_args.kwargs["capture_features"]
    await policy.set_governance_settings(current_regime="BEAR_DEFENSIVE")
    assert await intraday._persist_signal_logs(day.isoformat(), signals[:5], context={"regime": "BEAR_DEFENSIVE"}) == 0
    async with db.session() as sess:
        for log in (await sess.scalars(select(IntradaySignalLog))).all():
            log.t1_close_ret_pct = -4
            log.t1_calculation_version = 1
        records = (await sess.scalars(select(DecisionSignalRecord))).all()
        assert len(records) == 5
        for row in records:
            assert row.regime_at_trigger == "TREND_BULL" and row.policy_version_id == version
            context = json.loads(row.context_snapshot_json)
            assert context["gate_score"] == 65 and context["lhb_p_dump"] == 0.65
    result = await engine.run_fast_adaptation_cycle()
    assert result["health_score"] is None and not result["applied_defensive_version"]
    proposal, = await engine.list_proposals()
    assert proposal["regime"] == "TREND_BULL" and proposal["status"] == "awaiting_approval"
    assert not (await engine.run_fast_adaptation_cycle())["created_proposals"]
    assert not await policy.list_versions()


async def test_low_rate_learns_and_holding_sales_do_not_count_as_opening_losses(evo_env):
    policy, db, engine = evo_env["policy"], evo_env["db"], evo_env["evo"]
    await policy.set_governance_settings(adaptation={"learning_rate": 0.02, "mean_reversion": 0})
    day = trading_calendar.previous_trading_day(trading_calendar.latest_completed_trading_day())
    buying, holding = "strat_02_weak_to_strong", "strat_07_holding_t0"
    async with db.session() as sess:
        for sid, ret in ((buying, 3.0), (holding, -4.0)):
            for i in range(7):
                sess.add(IntradaySignalLog(
                    signal_id=f"{sid}:{i}", trade_date=day.isoformat(), symbol=f"60000{i}.SH",
                    strategy_id=sid, sub_tag="倒T高抛降本" if sid == holding else "买入",
                    trigger_price=10, t1_close_ret_pct=ret, t1_calculation_version=1,
                ))
    result = await engine.run_fast_adaptation_cycle()
    assert result["health_score"] == 100 and not result["applied_defensive_version"]
    proposal, = await engine.list_proposals()
    assert proposal["candidate_patch"]["multipliers"] == {buying: 1.02}
    assert not await policy.list_versions()
    async with db.read_session() as sess:
        t0 = await sess.scalar(select(DecisionSignalRecord).where(DecisionSignalRecord.direction == "t0"))
        assert t0.outcome_status == "t0_observation"


async def test_manual_intraday_run_cannot_publish_yesterday_regime(evo_env, monkeypatch, freeze_market_clock):
    policy, detector = evo_env["policy"], evo_env["regime"]
    await policy.set_governance_settings(current_regime="BEAR_DEFENSIVE")
    freeze_market_clock(datetime(2026, 12, 29, 10, 30, tzinfo=CN_TZ))
    monkeypatch.setattr("app.engines.evolution.regime_detector.datetime", calendar.datetime)
    monkeypatch.setattr(detector, "_load_metrics", lambda _: dict(
        index_details=[{}] * 4, index_trend_score=85, breadth_ma20_pct=80, breadth_ma60_pct=75,
        sentiment_score=60, broken_board_rate=15, volume_ratio_ma5=1, max_continuous_board=2,
    ))
    assert (await detector.detect_and_sync(persist=False))["regime"] == "TREND_BULL"
    assert policy.current_regime == "BEAR_DEFENSIVE"
    result = await detector.detect_and_sync(persist=True)
    assert result["regime"] == policy.current_regime == "BEAR_DEFENSIVE"
    assert not evo_env["lake"].get_recent_regime_history(1)
    cold = PolicyRegistry(evo_env["db"])
    await cold.hydrate_from_db()
    assert cold.current_regime == policy.current_regime


async def test_report_backfill_prefers_due_t5_and_keeps_gaps_in_legacy_reports(evo_env):
    lake, db = evo_env["lake"], evo_env["db"]
    agents = MultiAgentResearchService(None, None, None, None, None, None, db=db, lake=lake)
    end = trading_calendar.latest_completed_trading_day()
    start = trading_calendar.add_trading_days(end, -6)
    target = trading_calendar.previous_trading_day(end)
    sym = "600000.SH"
    async with db.session() as sess:
        sess.add(AiResearchReport(trade_date=start.isoformat(), symbol=sym, base_price=10))
        sess.add(AiResearchReport(trade_date=end.isoformat(), symbol=sym, base_price=10))
    # 第五个交易日缺线，第六日价格不可补位。未到期研报不得占用唯一回填名额。
    lake.upsert_daily_bars([
        _bar(sym, trading_calendar.add_trading_days(start, n), 10 + n / 10) for n in (0, 1, 2, 3, 4, 6)
    ])
    await agents.backfill_research_report_returns(limit=1)
    async with db.read_session() as sess:
        old = await sess.scalar(select(AiResearchReport).where(AiResearchReport.trade_date == start.isoformat()))
        assert old.ret_t5 is None and old.ret_t3 == 3
    lake.upsert_daily_bars([_bar(sym, target, 5.25, 2)])
    assert (await agents.backfill_research_report_returns(limit=1))["updated"] == 1
    async with db.read_session() as sess:
        assert (await sess.get(AiResearchReport, old.id)).ret_t5 == 5


async def test_slow_cycle_retries_t5_after_late_close_ingestion(evo_env):
    db, lake, evo = evo_env["db"], evo_env["lake"], evo_env["evo"]
    jobs = default_scheduler_jobs()
    assert jobs["daily_eod_full_market_lake_sync"].cron_expr < jobs["daily_ai_report_tn_backfill"].cron_expr
    assert jobs["daily_ai_report_tn_backfill"].cron_expr < jobs["daily_evolution_fast_adaptation"].cron_expr
    agents = MultiAgentResearchService(None, None, None, None, None, None, db=db, lake=lake)
    evo._agents = agents
    end = trading_calendar.latest_completed_trading_day()
    anchor = trading_calendar.add_trading_days(end, -5)
    symbols = [f"60000{i}.SH" for i in range(5)]
    async with db.session() as sess:
        for symbol in symbols:
            sess.add(AiResearchReport(
                trade_date=anchor.isoformat(), symbol=symbol, base_price=10, verdict="看多", engine_mode="llm",
                dossier_json=json.dumps({"stance": "bullish", "price_basis": "raw_quote"}),
            ))
    lake.upsert_daily_bars([_bar(s, anchor, 10) for s in symbols])
    assert not (await agents.backfill_research_report_returns())["updated"]
    lake.upsert_daily_bars([_bar(s, end, 9.5) for s in symbols])
    lake.upsert_daily_bars([_bar("000001.SH", d, 3000) for d in (anchor, end)], is_index=True)
    await evo.run_slow_evolution_cycle(use_llm=False, force=True)
    calibration = (await evo.get_strategy_health_attribution())["ai_research_calibration"]
    assert calibration["benchmark_samples"] == 5 and calibration["bullish_avg_ret_t5"] == -5
