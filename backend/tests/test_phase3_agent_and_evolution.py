"""Phase 3 统一 Agent Runtime、Memory 2.0 与 AEE v5.0 全域真自进化测试套件。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.ai.memory import ReflectiveMemoryService
from app.ai.runtime import DeterministicFactCritic, SharedBlackboard
from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution.regime_detector import classify_market_cycle_regime
from app.engines.evolution.replay_evaluator import _compute_signal_metrics
from app.engines.evolution.synergy_hub import CrossModuleEvolutionHub
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport, TradeExecution, TradeJournalEntry
from app.tools.builtin import register_builtin_tools
from app.tools.registry import AlphaPulseToolRegistry


def test_phase3_dynamic_tool_router_slashes_schema_size_with_intent() -> None:
    """中文检索命中已声明的能力，初始目录受预算约束。"""
    from app.operations.discovery import RunTools
    reg = AlphaPulseToolRegistry(container=None)
    register_builtin_tools(reg)
    selected = RunTools(reg, "连板情绪与龙虎榜", "sentiment").schemas()
    assert len(selected) <= 12
    names = {t["function"]["name"] for t in selected}
    assert {"analysis_sentiment", "search", "invoke", "batch"} <= names
    assert "watchlist_alerts" not in names


def test_phase3_fact_critic_blocks_red_flag_bullish_and_price_hallucination() -> None:
    """DeterministicFactCritic 强制拦截红灯看多并揪出偏离基准价超 18% 的价格幻觉。"""
    parsed = {"verdict": "强势主升", "stance": "bullish", "confidence": 85}
    audit = DeterministicFactCritic.audit_verdict(
        verdict_text="当前价 280.00，建议重点关注。",
        parsed_verdict=parsed,
        dossier={"price": 100.0, "risk_radar": {"risk_level": "red"}, "left_right": {"left_side": {"knife_risk_triggered": False}}},
    )
    assert audit["passed"] is False
    assert parsed["stance"] == "avoid"
    assert len(audit["warnings"]) >= 2

    bb = SharedBlackboard(topic="600519.SH", role_weights={"技术": 0.3})
    bb.post_claim("bull", "多头观点")
    bb.post_rebuttal("bear", "空头反驳")
    assert bb.to_summary_dict()["rebuttals_count"] == 1


@pytest.mark.asyncio
async def test_phase3_memory_v2_synonym_recall_and_time_decay(tmp_path: Path) -> None:
    """Memory 2.0 跨同义词召回（芯片 <-> 半导体）且近期记录权重大于陈旧记录。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'mem2.db').as_posix()}")
    await db.initialize()
    try:
        today = datetime.now(CN_TZ).date()
        old_day = (today - timedelta(days=120)).isoformat()
        recent_day = (today - timedelta(days=2)).isoformat()
        async with db.session() as sess:
            sess.add_all(
                [
                    TradeJournalEntry(
                        trade_date=old_day,
                        symbol="688981.SH",
                        name="中芯国际",
                        direction="buy",
                        mistake_tag="追高打板",
                        pnl_pct=-6.0,
                        reflection="半导体板块高潮次日追高接力吃面",
                    ),
                    TradeJournalEntry(
                        trade_date=recent_day,
                        symbol="002371.SZ",
                        name="北方华创",
                        direction="buy",
                        mistake_tag="未等回踩",
                        pnl_pct=-5.5,
                        reflection="国产替代光刻机分歧追高止损",
                    ),
                ]
            )
        svc = ReflectiveMemoryService(db)
        recalled = await svc.recall_context(symbol="688012.SH", theme="芯片", market_stage="轮动")
        assert len(recalled["lessons"]) >= 2
        # 近期记录应排在 120 天前陈旧记录之前
        assert recalled["lessons"][0]["trade_date"] == recent_day
    finally:
        await db.close()


def test_phase3_regime_hysteresis_and_net_friction_replay() -> None:
    """周期检测引入迟滞带防抖；反事实重放指标严格扣除交易摩擦成本。"""
    r_fresh = classify_market_cycle_regime(
        index_trend_score=40.0,
        breadth_ma20_pct=45.0,
        breadth_ma60_pct=45.0,
        sentiment_score=50.0,
        broken_board_rate=25.0,
        volume_ratio_ma5=1.0,
        prev_regime="ROTATION_FAN",
    )
    assert r_fresh["regime"] == "ROTATION_FAN"

    # 若前一日已在 BEAR_DEFENSIVE，40.0 分处于迟滞缓冲带（<=38+3.5）仍稳定保持 BEAR_DEFENSIVE
    r_sticky = classify_market_cycle_regime(
        index_trend_score=40.0,
        breadth_ma20_pct=45.0,
        breadth_ma60_pct=45.0,
        sentiment_score=50.0,
        broken_board_rate=25.0,
        volume_ratio_ma5=1.0,
        prev_regime="BEAR_DEFENSIVE",
    )
    assert r_sticky["regime"] == "BEAR_DEFENSIVE"

    m = _compute_signal_metrics(
        [{"trade_date": "2026-12-20", "t1_close_ret_pct": 1.0, "t1_open_ret_pct": 0.5, "t1_high_ret_pct": 2.0}]
    )
    assert m["friction_cost_pct"] > 0.0
    assert m["avg_t1_close_pct"] < m["gross_avg_t1_close_pct"]


@pytest.mark.asyncio
async def test_phase3_cross_module_synergy_hub_generates_multi_domain_hypotheses(tmp_path: Path) -> None:
    """AEE v5.0 CrossModuleEvolutionHub 联合交割单、AI研报与席位漂移产出多域 Gate-1 合法进化假设。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'syn.db').as_posix()}")
    lake = MarketDataLake(tmp_path / "syn.duckdb", tmp_path / "parquet")
    await db.initialize()
    lake.initialize()
    try:
        reg = PolicyRegistry(db)
        today = datetime.now(CN_TZ).date().isoformat()
        end = trading_calendar.latest_completed_trading_day()
        anchor = trading_calendar.add_trading_days(end, -5)
        lake.upsert_daily_bars(
            [
                {
                    "symbol": "000001.SH",
                    "trade_date": day,
                    "open": 3000,
                    "high": 3000,
                    "low": 3000,
                    "close": 3000,
                    "volume": 1e9,
                    "amount": 1e11,
                }
                for day in (anchor, end)
            ],
            is_index=True,
        )
        async with db.session() as sess:
            for i in range(6):
                sess.add(
                    TradeExecution(
                        trade_date=today,
                        symbol=f"60000{i}.SH",
                        name=f"样本股{i}",
                        side="sell",
                        price=10.0,
                        shares=100,
                        realized_pnl_pct=-6.8,
                        realized_pnl_yuan=-68.0,
                    )
                )
            for i in range(6):
                sess.add(
                    AiResearchReport(
                        trade_date=anchor.isoformat(),
                        symbol=f"00000{i}.SZ",
                        name=f"研报股{i}",
                        engine_mode="llm",
                        verdict="右侧强势主升",
                        base_price=12.0,
                        ret_t5=-3.5,
                        dossier_json='{"stance": "bullish"}',
                    )
                )
        hub = CrossModuleEvolutionHub(db=db, lake=lake, policy_registry=reg)
        report = await hub.build_full_synergy_report(lhb_drift_count=4, regime="ALL", days=30)
        assert report["version"] == "AEE-v5.0"
        assert len(report["connected_modules"]) >= 8
        domains = {h["domain"] for h in report["hypotheses"]}
        # 应同时产出交割止损校准、席位半衰期校准与 AI 空头权重校准三大跨模块假设
        assert {"advisor.trade_plan", "lhb.seat_dynamics", "ai.debate_policy"}.issubset(domains)

        # 使用同一批兑现样本验证配置真正控制提案，并且不会直接发布角色权重。
        async def debate_proposals(**settings):
            await reg.set_governance_settings(adaptation=settings)
            result = await hub.build_full_synergy_report(regime="ALL", days=30)
            return [h["patch"] for h in result["hypotheses"] if h["domain"] == "ai.debate_policy"]

        assert not await debate_proposals(ai_min_samples=7)
        assert not await debate_proposals(ai_min_samples=6, ai_mean_floor_pct=-4.0)
        assert not await debate_proposals(ai_mean_floor_pct=-3.5, ai_risk_step_pct=0.0)
        assert await debate_proposals(ai_risk_step_pct=1.5) == [
            {"w_bear_risk_audit": 0.255, "w_technical": 0.205}
        ]
        assert reg.get_policy("ai.debate_policy", "ALL").w_bear_risk_audit == 0.24
        # 同样亏损 3.5%，若同期宽基跌 5%，不得将市场普跌归咎于辩论角色。
        lake.upsert_daily_bars(
            [
                {
                    "symbol": "000001.SH",
                    "trade_date": end,
                    "open": 3000,
                    "high": 3000,
                    "low": 2850,
                    "close": 2850,
                    "volume": 1e9,
                    "amount": 1e11,
                }
            ],
            is_index=True,
        )
        assert not await debate_proposals(ai_risk_step_pct=3.0)
        # 校验第 9 策略域 screener.factor_weights 注册生效
        sc_pol = reg.get_policy("screener.factor_weights")
        assert abs(
            sc_pol.w_momentum_rps
            + sc_pol.w_capital_flow
            + sc_pol.w_trend_quality
            + sc_pol.w_valuation_quality
            + sc_pol.w_low_volatility
            - 1.0
        ) < 1e-6
        _ = date.today()
    finally:
        await db.close()
        lake.close()
