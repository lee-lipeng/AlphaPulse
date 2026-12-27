"""AlphaPulse v4.0 双环自进化智能体与龙虎榜席位动力学自动化测试套件。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.calendar import trading_calendar
from app.core.config import Settings
from app.core.event_bus import EventBus
from app.core.plugin_manager import PluginManager
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution import (
    DecisionPostMortemEngine,
    EvolutionEngine,
    IntradayReplayEvaluator,
    MarketCycleRegimeDetector,
    classify_decision_outcome_and_cause,
    compute_lag_risk_assessment,
    evaluate_timing_gate_deterministic,
)
from app.engines.evolution.regime_detector import classify_market_cycle_regime
from app.engines.lhb_dynamics import LhbDynamicsEngine, classify_trajectory_action
from app.main import create_app
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    AiResearchReport,
    IntradaySignalLog,
    PolicyVersion,
    TradeJournalEntry,
)


@pytest.fixture
async def evo_env(tmp_path: Path):
    """构建完全隔离的本地 SQLite + DuckDB 进化引擎测试沙箱。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'evo.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "evo.duckdb", tmp_path / "parquet")
    lake.initialize()
    cache = MemoryTTLCache()
    bus = EventBus()
    router = DataRouter(PluginManager())
    policy_reg = PolicyRegistry(db, event_bus=bus)
    await policy_reg.hydrate_from_db()
    lhb_eng = LhbDynamicsEngine(
        router=router,
        lake=lake,
        db=db,
        cache=cache,
        policy_registry=policy_reg,
        event_bus=bus,
    )
    regime_det = MarketCycleRegimeDetector(lake, policy_reg)
    replay_eval = IntradayReplayEvaluator(lake=lake, db=db, policy_registry=policy_reg)
    evo = EvolutionEngine(
        db=db,
        lake=lake,
        policy_registry=policy_reg,
        regime_detector=regime_det,
        replay_evaluator=replay_eval,
        lhb_dynamics=lhb_eng,
        event_bus=bus,
    )
    try:
        yield {
            "db": db,
            "lake": lake,
            "bus": bus,
            "policy": policy_reg,
            "lhb": lhb_eng,
            "regime": regime_det,
            "replay": replay_eval,
            "evo": evo,
        }
    finally:
        lake.close()
        await db.close()


@pytest.mark.asyncio
async def test_policy_registry_l0_guardrails_and_version_rollback(evo_env: dict[str, Any]) -> None:
    policy: PolicyRegistry = evo_env["policy"]
    bus: EventBus = evo_env["bus"]
    events: list[str] = []

    async def _on_ev(ev: Any) -> None:
        events.append(ev.topic)

    bus.subscribe("evolution.*", _on_ev)

    # 1. 验证 8 大策略域与分周期差异化默认值
    catalog = policy.list_domains_catalog("ROTATION_FAN")
    assert len(catalog) == 12
    rot_strat = policy.get_policy("intraday.strategy_matrix", "ROTATION_FAN")
    hot_strat = policy.get_policy("intraday.strategy_matrix", "HOT_SPECULATION")
    assert rot_strat.max_dist_vwap_pct < hot_strat.max_dist_vwap_pct  # type: ignore[attr-defined]

    # 2. L0 红线拦截：防守局仓位上限不得超 20%，空头权重不得低于 0.20，砸盘映射不得为正
    bad_gate = policy.validate_patch("intraday.regime_gate", "ALL", {"defensive_position_cap_pct": 45})
    assert bad_gate["ok"] is False
    bad_debate = policy.validate_patch("ai.debate_policy", "ALL", {"w_bear_risk_audit": 0.10, "w_technical": 0.36})
    assert bad_debate["ok"] is False
    bad_lhb = policy.validate_patch("lhb.seat_dynamics", "ALL", {"score_w_dump_open": 10.0})
    assert bad_lhb["ok"] is False

    # 3. Trust-Region 步长拦截（单次权重变动 > 0.08 必须拦截）
    bad_step = policy.validate_patch(
        "intraday.regime_gate", "ALL", {"w_sentiment": 0.42, "w_broken": 0.13}
    )
    assert bad_step["ok"] is False
    assert any("Trust-Region" in v for v in bad_step["violations"])

    # 4. 合法小步长发布版本 + 秒级回滚
    v1 = await policy.activate_patch(
        domain="intraday.strategy_matrix",
        regime="ROTATION_FAN",
        patch={"max_dist_vwap_pct": 2.6},
        actor="test",
        reason="收紧轮动市追高偏离度",
        canary_days=5,
    )
    assert v1["status"] == "canary"
    assert policy.get_policy("intraday.strategy_matrix", "ROTATION_FAN").max_dist_vwap_pct == 2.6  # type: ignore[attr-defined]
    assert "evolution.policy_activated" in events

    rb = await policy.rollback_to_version(
        domain="intraday.strategy_matrix",
        regime="ROTATION_FAN",
        actor="test",
        reason="验证回滚",
    )
    assert rb["to_version"].startswith("default:")
    assert policy.get_policy("intraday.strategy_matrix", "ROTATION_FAN").max_dist_vwap_pct == 2.9  # type: ignore[attr-defined]
    assert "evolution.policy_rolled_back" in events


@pytest.mark.asyncio
async def test_lhb_dynamics_five_state_trajectories_drift_and_alliance(evo_env: dict[str, Any]) -> None:
    lake: MarketDataLake = evo_env["lake"]
    lhb: LhbDynamicsEngine = evo_env["lhb"]

    # 构造 20 个交易日日线与两类典型席位（核砸席位 vs 格局锁仓席位）+ 协同马甲对 + 风格漂移席位
    base_day = datetime(2026, 10, 1).date()
    tdays = [(base_day + timedelta(days=i)).isoformat() for i in range(25)]

    bars_dump: list[dict[str, Any]] = []
    bars_lock: list[dict[str, Any]] = []
    lhb_rows: list[dict[str, Any]] = []

    for i, d in enumerate(tdays):
        # 股票 A：偶数日涨停，奇数日低开核砸 -6%
        px_a = 10.0 if i % 2 == 0 else 9.4
        bars_dump.append(
            {
                "symbol": "000001.SZ",
                "trade_date": d,
                "open": 10.0 if i % 2 == 0 else 9.6,
                "high": 10.0 if i % 2 == 0 else 9.7,
                "low": 9.8 if i % 2 == 0 else 9.3,
                "close": px_a,
                "volume": 1_000_000.0,
                "amount": 10_000_000.0,
                "pct_chg": 10.0 if i % 2 == 0 else -6.0,
                "turnover_rate": 8.0,
            }
        )
        # 股票 B：稳健连涨
        px_b = 20.0 * (1.03 ** i)
        bars_lock.append(
            {
                "symbol": "600519.SH",
                "trade_date": d,
                "open": px_b * 0.99,
                "high": px_b * 1.02,
                "low": px_b * 0.985,
                "close": px_b,
                "volume": 500_000.0,
                "amount": 100_000_000.0,
                "pct_chg": 3.0,
                "turnover_rate": 4.0,
            }
        )

    lake.upsert_daily_bars("000001.SZ", bars_dump)
    lake.upsert_daily_bars("600519.SH", bars_lock)

    for i in range(0, 18, 2):
        d_buy, d_next = tdays[i], tdays[i + 1]
        # 核砸游资 A 与马甲 A2 同买 000001.SZ，次日同步登卖五核砸
        for rk, bn in ((1, "测试核砸席位营业部"), (2, "测试协同马甲营业部")):
            lhb_rows.append(
                {
                    "trade_date": d_buy,
                    "symbol": "000001.SZ",
                    "name": "平安银行",
                    "side": "buy",
                    "rank": rk,
                    "branch_name": bn,
                    "buy_amount": 35_000_000.0,
                    "sell_amount": 0.0,
                    "net_amount": 35_000_000.0,
                }
            )
            lhb_rows.append(
                {
                    "trade_date": d_next,
                    "symbol": "000001.SZ",
                    "name": "平安银行",
                    "side": "sell",
                    "rank": rk,
                    "branch_name": bn,
                    "buy_amount": 0.0,
                    "sell_amount": 34_000_000.0,
                    "net_amount": -34_000_000.0,
                }
            )
        # 格局游资 B 买入 600519.SH，次日该股上榜但 B 继续加仓或锁仓未卖
        lhb_rows.append(
            {
                "trade_date": d_buy,
                "symbol": "600519.SH",
                "name": "贵州茅台",
                "side": "buy",
                "rank": 1,
                "branch_name": "测试格局锁仓大营业部",
                "buy_amount": 60_000_000.0,
                "sell_amount": 0.0,
                "net_amount": 60_000_000.0,
            }
        )
        lhb_rows.append(
            {
                "trade_date": d_next,
                "symbol": "600519.SH",
                "name": "贵州茅台",
                "side": "buy",
                "rank": 1,
                "branch_name": "测试格局锁仓大营业部",
                "buy_amount": 25_000_000.0,
                "sell_amount": 0.0,
                "net_amount": 25_000_000.0,
            }
        )

    assert lake.upsert_lhb_seat_history(lhb_rows) > 0
    summary = await lhb.rebuild_trajectories_and_profiles(as_of=tdays[-1])
    assert summary["trajectories"] >= 20
    assert summary["profiles"] >= 3

    # 校验核砸席位与格局席位的五态后验概率显著分化且各自概率和为 1
    dump_prof = await lhb.get_branch_deep_profile("测试核砸席位营业部")
    lock_prof = await lhb.get_branch_deep_profile("测试格局锁仓大营业部")
    dp = dump_prof["profile"]["action_probs"]
    lp = lock_prof["profile"]["action_probs"]
    assert abs(sum(dp.values()) - 1.0) < 0.02
    assert abs(sum(lp.values()) - 1.0) < 0.02
    assert dp["dump_open"] > lp["dump_open"] + 0.25
    assert (lp["lock_hold"] + lp["add_position"]) > (dp["lock_hold"] + dp["add_position"]) + 0.25

    # 校验单股多席位博弈推演与协同军团识别
    fc_a = await lhb.forecast_stock_next_day("000001.SZ", trade_date=tdays[16])
    assert fc_a["has_lhb_data"] is True
    assert fc_a["risk_level"] in ("danger", "warn")
    assert fc_a["dynamics_score_adj"] < 0
    assert len(fc_a["seat_breakdowns"]) == 2

    # 纯函数校验未上榜审查偏误处理
    act_censor, conf_censor = classify_trajectory_action(
        entry_buy=20_000_000,
        entry_sell=0,
        t1_listed=False,
        t1_buy=0,
        t1_sell=0,
        t1_open_ret=2.0,
        t1_high_ret=5.0,
        t1_close_ret=3.0,
        t1_fade=-2.0,
    )
    assert act_censor == "UNOBSERVED_CENSORED"
    assert conf_censor == 0.0


def test_market_cycle_regime_classification_four_states() -> None:
    hot = classify_market_cycle_regime(
        index_trend_score=65.0,
        breadth_ma20_pct=60.0,
        breadth_ma60_pct=55.0,
        sentiment_score=74.0,
        broken_board_rate=20.0,
        volume_ratio_ma5=1.18,
        max_continuous_board=6,
    )
    assert hot["regime"] == "HOT_SPECULATION"

    bull = classify_market_cycle_regime(
        index_trend_score=76.0,
        breadth_ma20_pct=65.0,
        breadth_ma60_pct=64.0,
        sentiment_score=55.0,
        broken_board_rate=26.0,
        volume_ratio_ma5=1.08,
        max_continuous_board=3,
    )
    assert bull["regime"] == "TREND_BULL"

    fan = classify_market_cycle_regime(
        index_trend_score=52.0,
        breadth_ma20_pct=44.0,
        breadth_ma60_pct=42.0,
        sentiment_score=48.0,
        broken_board_rate=34.0,
        volume_ratio_ma5=0.86,
        max_continuous_board=2,
    )
    assert fan["regime"] == "ROTATION_FAN"

    bear = classify_market_cycle_regime(
        index_trend_score=28.0,
        breadth_ma20_pct=22.0,
        breadth_ma60_pct=25.0,
        sentiment_score=26.0,
        broken_board_rate=48.0,
        volume_ratio_ma5=0.78,
        max_continuous_board=2,
    )
    assert bear["regime"] == "BEAR_DEFENSIVE"


@pytest.mark.asyncio
async def test_counterfactual_replay_dual_loop_and_canary_watchdog(evo_env: dict[str, Any]) -> None:
    db: DatabaseManager = evo_env["db"]
    lake: MarketDataLake = evo_env["lake"]
    policy: PolicyRegistry = evo_env["policy"]
    replay: IntradayReplayEvaluator = evo_env["replay"]
    evo: EvolutionEngine = evo_env["evo"]

    # 1. 构造 24 条 Near-Miss 反事实特征样本：高追高偏离(>3.1%)全亏，低偏离(<=3.0%)全赚
    cand_rows: list[dict[str, Any]] = []
    base_d = trading_calendar.latest_completed_trading_day() - timedelta(days=35)
    for i in range(24):
        d = (base_d + timedelta(days=i)).isoformat()
        high_chase = i % 2 == 0
        cand_rows.append(
            {
                "trade_date": d,
                "strategy_id": "strat_03_vwap_pullback",
                "symbol": f"000{100 + i:03d}.SZ",
                "name": f"样本股{i}",
                "regime": "ALL",
                "gate_score": 58.0,
                "price": 10.0,
                "pct_chg": 4.2 if high_chase else 1.8,
                "vwap": 9.65 if high_chase else 9.85,
                "dist_vwap_pct": 3.6 if high_chase else 1.5,
                "above_vwap_ratio": 0.84,
                "ret_5m": 1.0,
                "vol_burst_3m": 1.8,
                "base_confidence": 75.0,
                "was_emitted": True,
                "t1_open_ret_pct": -1.8 if high_chase else 1.6,
                "t1_high_ret_pct": 0.2 if high_chase else 4.2,
                "t1_close_ret_pct": -3.2 if high_chase else 2.8,
            }
        )
    lake.upsert_intraday_candidate_features(cand_rows)

    sim = await replay.simulate_policy_patch(
        domain="intraday.strategy_matrix",
        regime="ALL",
        patch={"max_dist_vwap_pct": 3.1},
        days=60,
    )
    assert sim["gate1_passed"] is True
    assert sim["gate2_passed"] is True
    assert sim["candidate"]["avg_t1_close_pct"] > sim["champion"]["avg_t1_close_pct"]

    # 2. 注入连续亏损信号触发快环自动防御降权 & 研报误判触发慢环 Text-Policy 演化
    today_str = datetime.now().date().isoformat()
    async with db.session() as sess:
        for i in range(8):
            sess.add(
                IntradaySignalLog(
                    signal_id=f"{today_str}:strat_02_weak_to_strong:300{100 + i:03d}.SZ",
                    trade_date=today_str,
                    strategy_id="strat_02_weak_to_strong",
                    strategy_name="真·竞价弱转强",
                    symbol=f"300{100 + i:03d}.SZ",
                    name=f"亏钱样本{i}",
                    trigger_price=15.0,
                    confidence_score=75.0,
                    t1_open_ret_pct=-2.2,
                    t1_high_ret_pct=-0.5,
                    t1_close_ret_pct=-3.8,
                    t1_calculation_version=1,
                )
            )
        sess.add(
            AiResearchReport(
                symbol="300750.SZ",
                name="宁德时代",
                trade_date=today_str,
                base_price=200.0,
                verdict="右侧强势看多",
                engine_mode="quant",
                dossier_json='{"stance": "bullish"}',
                report_md="test",
                ret_t5=-5.6,
            )
        )

    fast_res = await evo.run_fast_adaptation_cycle(actor="pytest_fast")
    assert fast_res["applied_defensive_version"] is not None
    cur_reg = fast_res["regime"]["regime"]
    cur_pol = policy.get_policy("intraday.strategy_matrix", cur_reg)
    assert "strat_02_weak_to_strong" in cur_pol.cooled_strategies  # type: ignore[attr-defined]
    assert cur_pol.multipliers["strat_02_weak_to_strong"] < 1.0  # type: ignore[attr-defined]

    # 3. 慢环深度进化在刚完成快环改参的冷却期内默认克制暂缓；显式 force=True 应生成提案并验证驳回反写
    slow_deferred = await evo.run_slow_evolution_cycle(use_llm=False, actor="pytest_slow", force=False)
    assert slow_deferred["evolved"] is False
    assert slow_deferred["created_proposals"] == []

    slow_res = await evo.run_slow_evolution_cycle(use_llm=False, actor="pytest_slow", force=True)
    assert len(slow_res["created_proposals"]) >= 1
    prop_id = slow_res["created_proposals"][0]["proposal_id"]

    dec_rej = await evo.decide_proposal(
        proposal_id=prop_id,
        decision="reject",
        feedback="测试人工治理约束：当前暂不修改辩论规则",
        actor="user",
    )
    assert dec_rej["status"] == "rejected"
    async with db.read_session() as sess:
        j_rows = (
            await sess.execute(
                select(TradeJournalEntry).where(TradeJournalEntry.mistake_tag == "AI提案驳回反馈")
            )
        ).scalars().all()
    assert len(j_rows) >= 1

    # 4. 验证 CanaryRollbackWatchdog 仅对“激活后新产生”的劣化信号触发秒级自动回滚
    prop2 = await evo.create_proposal(
        domain="intraday.strategy_matrix",
        regime="ALL",
        patch={"max_dist_vwap_pct": 3.1},
        title="测试 Canary 自动回滚提案",
        diagnosis_md="验证观察期劣化自动回滚保护",
        trigger_source="manual",
    )
    await evo.decide_proposal(proposal_id=prop2["proposal_id"], decision="approve", actor="user")
    # 模拟 Canary 激活之后新产生 6 笔严重劣化信号
    future_ts = datetime.now(UTC) + timedelta(seconds=5)
    async with db.session() as sess:
        for i in range(6):
            sess.add(
                IntradaySignalLog(
                    signal_id=f"{today_str}:strat_03_vwap_pullback:600{200 + i:03d}.SH",
                    trade_date=today_str,
                    strategy_id="strat_03_vwap_pullback",
                    strategy_name="分时 VWAP 首踩低吸",
                    symbol=f"600{200 + i:03d}.SH",
                    name=f"观察期劣化股{i}",
                    trigger_price=20.0,
                    confidence_score=76.0,
                    t1_open_ret_pct=-2.8,
                    t1_high_ret_pct=-1.0,
                    t1_close_ret_pct=-4.5,
                    t1_calculation_version=1,
                    created_at=future_ts,
                )
            )
    wd = await evo.run_canary_watchdog()
    assert len(wd["rolled_back"]) >= 1
    async with db.read_session() as sess:
        pv = (
            await sess.execute(
                select(PolicyVersion).where(PolicyVersion.proposal_id == prop2["proposal_id"])
            )
        ).scalars().first()
    assert pv is not None and pv.status == "rolled_back"


@pytest.mark.asyncio
async def test_evolution_api_and_mcp_mutation_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.container as container_mod

    settings = Settings(
        env="test",
        auto_sync_enabled=False,
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    c = container_mod.AppContainer(settings=settings)
    monkeypatch.setattr(container_mod, "_container", c)
    monkeypatch.setattr("app.api.v1.evolution.get_container", lambda: c)
    await c.startup()

    try:
        # 1. MCP 安全边界：外部 MCP 不暴露 propose_mutation 工具且调用被拦截
        mcp_names = {t["name"] for t in c.mcp_server.list_tools()}
        assert "get_market_cycle_regime_diagnosis" in mcp_names
        assert "get_decision_postmortem_and_timing_gate" in mcp_names
        assert "simulate_policy_evolution" in mcp_names
        assert "propose_policy_evolution" not in mcp_names
        with pytest.raises(PermissionError):
            await c.mcp_server.call_tool(
                "propose_policy_evolution",
                {"domain": "intraday.strategy_matrix", "patch": {}, "title": "bad", "diagnosis_md": "bad"},
            )

        # 2. FastAPI REST 端点全链路可用性检查
        app = create_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_ov = await client.get("/api/v1/evolution/overview")
            assert r_ov.status_code == 200
            body = r_ov.json()
            assert body["governance"]["autonomy_level"] == "lv2_guarded_semi"
            assert len(body["domains"]) == 12
            assert "timing_gate" in body
            assert "decision_summary" in body

            r_dec = await client.get("/api/v1/evolution/decisions")
            assert r_dec.status_code == 200
            assert "items" in r_dec.json()

            r_sync = await client.post("/api/v1/evolution/decisions/sync", json={"days": 30})
            assert r_sync.status_code == 200
            assert "timing_gate" in r_sync.json()

            r_tg = await client.get("/api/v1/evolution/timing-gate")
            assert r_tg.status_code == 200
            assert r_tg.json()["verdict"] in {
                "TRIGGER_EVOLVE",
                "HOLD_OBSERVE",
                "DEFER_LAG_RISK",
                "DEFER_EXTERNAL_BETA",
                "HOLD_COOLDOWN",
            }

            r_gov = await client.put(
                "/api/v1/evolution/governance",
                json={"autonomy_level": "lv1_advisory"},
            )
            assert r_gov.status_code == 200
            assert r_gov.json()["autonomy_level"] == "lv1_advisory"

            r_lhb = await client.get("/api/v1/evolution/lhb/profiles")
            assert r_lhb.status_code == 200

            r_fast = await client.post("/api/v1/evolution/cycles/fast")
            assert r_fast.status_code == 200
    finally:
        await c.shutdown()


def test_decision_causal_postmortem_and_anti_lag_timing_gate() -> None:
    # 1. 验证 7 类深度错因归因（严格区分外因/洗盘打损/冲高未兑现/追高/席位陷阱/卖点避险与卖飞）
    c_washout = classify_decision_outcome_and_cause(
        direction="buy",
        strategy_code="pullback_only",
        strategy_name="交易作战卡·多头低吸",
        regime="TREND_BULL",
        ref_price=20.0,
        stop_loss_price=19.0,
        target_price=23.0,
        reasons=["多头回踩 MA10"],
        context={"gate_score": 68.0},
        ret_t1_open=-1.2,
        ret_t1_high=0.8,
        ret_t1_low=-5.5,
        ret_t1_close=-3.0,
        ret_t3_close=4.8,
        ret_t5_close=6.2,
        mfe_pct=6.5,
        mae_pct=-5.5,
        hit_stop_loss=True,
        hit_target=False,
        index_ret_t1=0.2,
        index_ret_t3=0.5,
    )
    assert c_washout["outcome_status"] == "stopped_rebound"
    assert c_washout["root_cause_code"] == "STOP_LOSS_WHIPSAW"
    assert c_washout["is_structural_flaw"] is True

    c_fade = classify_decision_outcome_and_cause(
        direction="buy",
        strategy_code="strat_03_vwap_pullback",
        strategy_name="VWAP低吸",
        regime="HOT_SPECULATION",
        ref_price=10.0,
        stop_loss_price=9.4,
        target_price=11.0,
        reasons=["分时承接"],
        context={"dist_vwap_pct": 1.1},
        ret_t1_open=2.0,
        ret_t1_high=5.6,
        ret_t1_low=-1.8,
        ret_t1_close=-1.5,
        ret_t3_close=-1.2,
        ret_t5_close=None,
        mfe_pct=5.6,
        mae_pct=-1.8,
        hit_stop_loss=False,
        hit_target=False,
        index_ret_t1=0.1,
        index_ret_t3=0.0,
    )
    assert c_fade["outcome_status"] == "faded_win"
    assert c_fade["root_cause_code"] == "EXIT_OR_FADE_MISS"

    c_beta = classify_decision_outcome_and_cause(
        direction="buy",
        strategy_code="strat_03_vwap_pullback",
        strategy_name="VWAP低吸",
        regime="TREND_BULL",
        ref_price=10.0,
        stop_loss_price=9.4,
        target_price=None,
        reasons=["回踩均线"],
        context={"dist_vwap_pct": 0.9, "gate_score": 66.0},
        ret_t1_open=-1.0,
        ret_t1_high=0.2,
        ret_t1_low=-2.2,
        ret_t1_close=-1.8,
        ret_t3_close=-2.0,
        ret_t5_close=None,
        mfe_pct=0.2,
        mae_pct=-2.2,
        hit_stop_loss=False,
        hit_target=False,
        index_ret_t1=-2.4,
        index_ret_t3=-3.0,
    )
    assert c_beta["root_cause_code"] == "MARKET_BETA_SHOCK"
    assert c_beta["is_structural_flaw"] is False
    assert c_beta["excess_alpha_t1"] == 0.6

    c_lhb = classify_decision_outcome_and_cause(
        direction="buy",
        strategy_code="strat_01_leader_arb",
        strategy_name="龙头套利",
        regime="HOT_SPECULATION",
        ref_price=10.0,
        stop_loss_price=9.4,
        target_price=None,
        reasons=["前排联动"],
        context={"lhb_p_dump": 0.42, "lhb_p_t0": 0.22, "gate_score": 68.0},
        ret_t1_open=-3.5,
        ret_t1_high=-1.0,
        ret_t1_low=-5.0,
        ret_t1_close=-4.2,
        ret_t3_close=-3.8,
        ret_t5_close=None,
        mfe_pct=-1.0,
        mae_pct=-5.0,
        hit_stop_loss=False,
        hit_target=False,
        index_ret_t1=0.2,
        index_ret_t3=0.4,
    )
    assert c_lhb["root_cause_code"] == "LHB_SEAT_TRAP"

    c_sell_ok = classify_decision_outcome_and_cause(
        direction="sell",
        strategy_code="bias5_overheat",
        strategy_name="四维卖点·乖离止盈",
        regime="HOT_SPECULATION",
        ref_price=15.0,
        stop_loss_price=14.2,
        target_price=None,
        reasons=["BIAS5 过热"],
        context={},
        ret_t1_open=-1.2,
        ret_t1_high=0.3,
        ret_t1_low=-4.5,
        ret_t1_close=-3.8,
        ret_t3_close=-6.2,
        ret_t5_close=None,
        mfe_pct=0.3,
        mae_pct=-6.2,
        hit_stop_loss=False,
        hit_target=False,
        index_ret_t1=-0.2,
        index_ret_t3=-0.5,
    )
    assert c_sell_ok["outcome_status"] == "saved_drawdown"

    # 2. 验证反滞后检测（周期拐点 + 策略近5日自然自愈）
    reg_hist = [
        {"trade_date": f"2026-12-{d:02d}", "regime": "BEAR_DEFENSIVE", "index_trend_score": 30.0}
        for d in range(10, 15)
    ] + [
        {"trade_date": "2026-12-16", "regime": "BEAR_DEFENSIVE", "index_trend_score": 38.0},
        {"trade_date": "2026-12-17", "regime": "ROTATION_FAN", "index_trend_score": 49.0},
        {"trade_date": "2026-12-18", "regime": "TREND_BULL", "index_trend_score": 58.0},
    ]
    healing_decisions = [
        {
            "trade_date": f"2026-12-{10 + i:02d}",
            "symbol": f"000{i:03d}.SZ",
            "direction": "buy",
            "outcome_status": "loss",
            "ret_t1_close": -3.0,
            "root_cause_code": "ENTRY_TIMING_CHASE",
            "is_structural_flaw": True,
        }
        for i in range(5)
    ] + [
        {
            "trade_date": f"2026-12-{15 + i:02d}",
            "symbol": f"600{i:03d}.SH",
            "direction": "buy",
            "outcome_status": "win",
            "ret_t1_close": 2.6,
            "root_cause_code": None,
            "is_structural_flaw": False,
        }
        for i in range(5)
    ]
    lag = compute_lag_risk_assessment(
        regime_history=reg_hist,
        current_regime_info={"regime": "TREND_BULL", "confidence": 0.72, "index_trend_score": 58.0, "volume_ratio_ma5": 1.32},
        closed_decisions=healing_decisions,
        today_date="2026-12-19",
    )
    assert lag["is_inflection_point"] is True
    assert lag["is_self_healing"] is True
    assert lag["lag_risk_level"] == "high"

    # 3. 验证五维时机门控分别给出 DEFER_EXTERNAL_BETA / DEFER_LAG_RISK / HOLD_COOLDOWN / TRIGGER_EVOLVE
    beta_decisions = [
        {
            "trade_date": f"2026-12-{10 + i:02d}",
            "symbol": f"002{i:03d}.SZ",
            "direction": "buy",
            "outcome_status": "loss",
            "ret_t1_close": -2.5,
            "root_cause_code": "MARKET_BETA_SHOCK",
            "is_structural_flaw": False,
        }
        for i in range(9)
    ]
    low_lag = {
        "lag_risk_score": 10.0,
        "lag_risk_level": "low",
        "is_inflection_point": False,
        "is_self_healing": False,
        "lag_reasons": ["周期稳态"],
    }
    g_beta = evaluate_timing_gate_deterministic(
        closed_decisions=beta_decisions,
        lag_assessment=low_lag,
        recent_versions=[],
        current_regime="TREND_BULL",
        current_regime_label="指数趋势牛",
        today_date="2026-12-20",
    )
    assert g_beta["verdict"] == "DEFER_EXTERNAL_BETA"
    assert g_beta["should_evolve"] is False

    struct_decisions = [
        {
            "trade_date": f"2026-12-{10 + i:02d}",
            "symbol": f"002{i:03d}.SZ",
            "direction": "buy",
            "outcome_status": "stopped_rebound",
            "ret_t1_close": -2.8,
            "root_cause_code": "STOP_LOSS_WHIPSAW",
            "is_structural_flaw": True,
        }
        for i in range(9)
    ]
    g_lag = evaluate_timing_gate_deterministic(
        closed_decisions=struct_decisions,
        lag_assessment=lag,
        recent_versions=[],
        current_regime="TREND_BULL",
        current_regime_label="指数趋势牛",
        today_date="2026-12-20",
    )
    assert g_lag["verdict"] == "DEFER_LAG_RISK"
    assert g_lag["should_evolve"] is False

    g_cool = evaluate_timing_gate_deterministic(
        closed_decisions=struct_decisions,
        lag_assessment=low_lag,
        recent_versions=[{"version_id": "pv_recent", "regime": "TREND_BULL", "status": "canary", "activated_at": "2026-12-19 15:45:00"}],
        current_regime="TREND_BULL",
        current_regime_label="指数趋势牛",
        today_date="2026-12-20",
    )
    assert g_cool["verdict"] == "HOLD_COOLDOWN"

    g_go = evaluate_timing_gate_deterministic(
        closed_decisions=struct_decisions,
        lag_assessment=low_lag,
        recent_versions=[],
        current_regime="TREND_BULL",
        current_regime_label="指数趋势牛",
        today_date="2026-12-20",
    )
    assert g_go["verdict"] == "TRIGGER_EVOLVE"
    assert g_go["should_evolve"] is True
    assert "advisor.trade_plan" in g_go["targeted_domains"]


@pytest.mark.asyncio
async def test_decision_ledger_backfill_and_targeted_slow_evolution(evo_env: dict[str, Any]) -> None:
    lake: MarketDataLake = evo_env["lake"]
    policy: PolicyRegistry = evo_env["policy"]
    evo: EvolutionEngine = evo_env["evo"]
    pm: DecisionPostMortemEngine = evo._postmortem

    # 1. 在 DuckDB 注入真实结构日线：指数平稳，9 只标的 T+1 盘中下探打掉 -5% 止损后 T+3 强反弹 +5%（典型洗盘打损）
    bars_to_insert: list[dict[str, Any]] = []
    start_d = datetime.now().date() - timedelta(days=18)
    trade_days = [(start_d + timedelta(days=k)).isoformat() for k in range(15)]

    # 基准指数 000001.SH 平稳小涨
    for idx, td in enumerate(trade_days):
        px = 3400.0 + idx * 4.0
        bars_to_insert.append(
            {"symbol": "000001.SH", "trade_date": td, "open": px, "high": px + 6, "low": px - 4, "close": px + 2, "volume": 1e9, "amount": 1e11}
        )

    for i in range(9):
        sym = f"600{300 + i:03d}.SH"
        entry_idx = i % 6  # 跨越 6 个交易日，满足 >=3 交易日跨度
        for d_i, td in enumerate(trade_days):
            if d_i == entry_idx:
                op, hi, lo, cl = 10.0, 10.1, 9.9, 10.0
            elif d_i == entry_idx + 1:
                # T+1 下探 9.40 击穿 9.50 止损位，收盘 9.72 (-2.8%)
                op, hi, lo, cl = 9.95, 10.05, 9.40, 9.72
            elif d_i == entry_idx + 2:
                op, hi, lo, cl = 9.80, 10.20, 9.75, 10.15
            elif d_i == entry_idx + 3:
                # T+3 强势反包收 10.50 (+5.0%)
                op, hi, lo, cl = 10.20, 10.65, 10.15, 10.50
            else:
                op, hi, lo, cl = 10.0, 10.1, 9.9, 10.0
            bars_to_insert.append(
                {"symbol": sym, "trade_date": td, "open": op, "high": hi, "low": lo, "close": cl, "volume": 1e7, "amount": 1e8}
            )

        await pm.record_decision(
            trade_date=trade_days[entry_idx],
            triggered_at="10:15:00",
            source_engine="trade_advisor_plan",
            strategy_code="pullback_only",
            strategy_name="交易作战卡·多头低吸",
            symbol=sym,
            name=f"洗盘测试股{i}",
            direction="buy",
            verdict_label="多头回踩低吸",
            confidence_score=74.0,
            ref_price=10.0,
            stop_loss_price=9.50,
            target_price=11.20,
            reasons=["日线多头回踩 MA10 支撑"],
            context_snapshot={"gate_score": 65.0},
        )

    lake.upsert_daily_bars(bars_to_insert)

    # 2. 同步回填路径并验证洗盘打损归因
    sync_res = await pm.sync_and_backfill_decisions(days=30)
    assert sync_res["backfilled"] == 9

    replay = await pm.list_decisions_replay(days=30, auto_sync=False)
    assert replay["summary"]["closed_records"] == 9
    assert replay["summary"]["washout_stop_count"] == 9
    assert replay["items"][0]["root_cause_code"] == "STOP_LOSS_WHIPSAW"
    assert replay["items"][0]["stop_then_rebound"] is True

    # 3. 慢环不传 force：时机门控应放行并靶向提出 advisor.trade_plan 止损缓冲优化提案（且绝不越权直改生产参数）
    slow_res = await evo.run_slow_evolution_cycle(use_llm=False, actor="pytest_targeted", force=False)
    assert slow_res["evolved"] is True
    assert slow_res["timing_gate"]["verdict"] == "TRIGGER_EVOLVE"
    adv_props = [p for p in slow_res["created_proposals"] if p["domain"] == "advisor.trade_plan"]
    assert len(adv_props) >= 1
    active_reg = slow_res["regime"]["regime"]
    cur_sl = policy.get_policy("advisor.trade_plan", active_reg).default_stop_loss_pct  # type: ignore[attr-defined]
    proposed_sl = adv_props[0]["diff"]["default_stop_loss_pct"]["after"]
    assert proposed_sl < cur_sl  # 提案建议适度放宽止损缓冲，但生效前现行参数保持不变
    assert policy.get_policy("advisor.trade_plan", "ALL").default_stop_loss_pct == -6.0  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_replay_backfills_t3_after_t1_and_respects_window(evo_env: dict[str, Any]) -> None:
    lake, replay = evo_env["lake"], evo_env["replay"]
    end = trading_calendar.latest_completed_trading_day()
    days = [trading_calendar.add_trading_days(end, offset) for offset in (-3, -2, -1, 0)]
    symbol = "600519.SH"
    lake.upsert_intraday_candidate_features([{
        "trade_date": days[0].isoformat(), "strategy_id": "strat_03_vwap_pullback", "symbol": symbol,
        "price": 10, "base_confidence": 0, "above_vwap_ratio": 0, "gate_score": 0,
    }])
    bars = [
        {"trade_date": day, "symbol": symbol, "open": price, "high": price, "low": price,
         "close": price, "volume": 1000, "amount": 1000 * price}
        for day, price in zip(days, [10, 10.1, 10.2, 10.3], strict=True)
    ]
    lake.upsert_daily_bars(bars[:2])
    first, = await replay.load_replay_dataset(days=5)
    assert first["t1_close_ret_pct"] == 1 and first["t3_close_ret_pct"] is None
    assert first["base_confidence"] == first["above_vwap_ratio"] == first["gate_score"] == 0
    lake.upsert_daily_bars(bars[2:])
    final, = await replay.load_replay_dataset(days=5)
    assert final["t1_close_ret_pct"] == 1 and final["t3_close_ret_pct"] == 3
    assert await replay.load_replay_dataset(days=2) == []
    assert await replay.backfill_candidate_returns() == 0
    later = {**final, "price": 99, "was_emitted": True}
    assert lake.upsert_intraday_candidate_features([later]) == 0
    fresh = {**later, "symbol": "600000.SH", "was_emitted": False, "t1_close_ret_pct": None, "t3_close_ret_pct": None}
    assert lake.upsert_intraday_candidate_features([fresh]) == 1
    assert lake.upsert_intraday_candidate_features([{**fresh, "was_emitted": True}]) == 1
    assert lake.upsert_intraday_candidate_features([fresh]) == 0
