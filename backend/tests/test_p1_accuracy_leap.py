"""P1 交易正确性跃迁全链路自动化测试套件。

覆盖范围：
1. P1-1 组合真·风控 2.0：DuckDB 60 日相关性矩阵、高相关对识别、Realized Beta、95% 历史 VaR、Portfolio Heat 红线与渐进式仓位暴露；
2. P1-2 真·排雷与另类预期差：限售股解禁/股权质押/商誉/财报窗红黄灯判定、DuckDB 历史估值分位、另类预期差插件解析与综合打分；
3. P1-3 多因子加权复合打分选股：Rank 百分位 / 去极值 Z-Score 标准化、亏损股低 PE 过滤与行业中性化；
4. P1-4 本地反思记忆：SQLite 流水/错题本/AI 历史 T+5 误判召回、风险偏误阻断与 `recall_trading_lessons` 插件工具执行。
"""

from __future__ import annotations

import importlib.util
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.ai.memory import ReflectiveMemoryService
from app.core.plugin_manager import PluginCategory, PluginManager
from app.engines.risk_radar import evaluate_structural_risk_flags
from app.engines.screener import ScreenerEngine
from app.engines.trade_advisor import TradeAdvisorEngine
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport, TradeExecution, TradeJournalEntry

REPO_PLUGINS_DIR = Path(__file__).resolve().parents[2] / "plugins"


def _make_corr_bars(
    start: date, count: int, base_rets: list[float], *, start_px: float = 20.0
) -> pl.DataFrame:
    rows: list[dict[str, Any]] = []
    px = start_px
    cur = start
    for i in range(count):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        if i > 0:
            px = max(1.0, px * (1.0 + base_rets[i - 1]))
        rows.append(
            {
                "trade_date": cur.isoformat(),
                "open": round(px * 0.998, 4),
                "high": round(px * 1.01, 4),
                "low": round(px * 0.99, 4),
                "close": round(px, 4),
                "volume": 1_000_000.0,
                "amount": round(px * 1_000_000.0, 2),
                "turnover_rate": 2.0,
            }
        )
        cur += timedelta(days=1)
    return pl.DataFrame(rows)


def test_portfolio_quant_risk_20_correlation_heat_var_and_progressive_exposure() -> None:
    """验证 60 日相关性矩阵、Portfolio Heat 红线、VaR(95%)、Beta 与渐进式仓位暴露。"""
    n_days = 65
    bench_rets = [math.sin(i * 0.35) * 0.015 + math.cos(i * 0.17) * 0.008 for i in range(n_days - 1)]
    # A 与 B 高度正相关（同向驱动），C 与之弱相关/负相关
    rets_a = [r * 1.5 + 0.001 for r in bench_rets]
    rets_b = [r * 1.45 - 0.0005 for r in bench_rets]
    rets_c = [-r * 0.6 + math.sin(i * 0.9) * 0.012 for i, r in enumerate(bench_rets)]

    start = date(2026, 6, 1)
    bench_df = _make_corr_bars(start, n_days, bench_rets, start_px=3800.0)
    bars_map = {
        "688981.SH": _make_corr_bars(start, n_days, rets_a, start_px=80.0),
        "300308.SZ": _make_corr_bars(start, n_days, rets_b, start_px=120.0),
        "600900.SH": _make_corr_bars(start, n_days, rets_c, start_px=28.0),
    }

    # 场景一：顺风浮盈且在险风险可控（Heat < 4.5%）
    positions_ok = [
        {
            "symbol": "688981.SH",
            "name": "中芯国际",
            "shares": 1000,
            "market_price": 100.0,
            "avg_cost": 92.0,
            "stop_loss": 94.0,
            "market_value": 100_000.0,
            "unrealized_pnl": 8_000.0,
        },
        {
            "symbol": "300308.SZ",
            "name": "中际旭创",
            "shares": 1000,
            "market_price": 100.0,
            "avg_cost": 94.0,
            "stop_loss": 95.0,
            "market_value": 100_000.0,
            "unrealized_pnl": 6_000.0,
        },
        {
            "symbol": "600900.SH",
            "name": "长江电力",
            "shares": 2000,
            "market_price": 30.0,
            "avg_cost": 29.0,
            "stop_loss": 28.5,
            "market_value": 60_000.0,
            "unrealized_pnl": 2_000.0,
        },
    ]
    res = TradeAdvisorEngine.compute_portfolio_quant_risk_deterministic(
        positions=positions_ok,
        total_capital=500_000.0,
        bars_map=bars_map,
        bench_df=bench_df,
        regime_cap_pct=80.0,
    )
    assert res["method"] == "duckdb_realized"
    assert res["heat_level"] == "green"
    # 风险额：(100-94)*1000 + (100-95)*1000 + (30-28.5)*2000 = 14000 -> 2.8%
    assert res["portfolio_heat_pct"] == 2.8
    assert res["stop_missing_count"] == 0
    assert res["var_95_pct"] is not None and res["var_95_pct"] > 0
    assert res["portfolio_beta"] is not None and res["portfolio_beta"] > 0.3
    assert len(res["high_corr_pairs"]) == 1
    assert {res["high_corr_pairs"][0]["sym_a"], res["high_corr_pairs"][0]["sym_b"]} == {
        "688981.SH",
        "300308.SZ",
    }
    assert res["high_corr_pairs"][0]["corr"] >= 0.95
    assert res["progressive_exposure"]["stage_label"] == "顺风浮盈扩仓期"
    assert res["progressive_exposure"]["recommended_max_exposure_pct"] == 80.0

    # 场景二：宽止损导致 Heat >= 6% 红线 → 冻结扩仓
    positions_hot = [
        {
            "symbol": "688981.SH",
            "name": "中芯国际",
            "shares": 3000,
            "market_price": 100.0,
            "avg_cost": 105.0,
            "stop_loss": 88.0,  # 风险 36000 -> 7.2%
            "market_value": 300_000.0,
            "unrealized_pnl": -15_000.0,
        }
    ]
    res_hot = TradeAdvisorEngine.compute_portfolio_quant_risk_deterministic(
        positions=positions_hot,
        total_capital=500_000.0,
        bars_map=bars_map,
        bench_df=bench_df,
        regime_cap_pct=80.0,
    )
    assert res_hot["heat_level"] == "red"
    assert res_hot["portfolio_heat_pct"] == 7.2
    assert "冻结" in res_hot["progressive_exposure"]["stage_label"]
    assert res_hot["progressive_exposure"]["incremental_budget_pct"] == 0.0


def test_structural_risk_radar_valuation_percentile_and_alt_alpha_plugin(
    tmp_path: Path,
) -> None:
    """验证解禁/质押/商誉/财报窗排雷、DuckDB 估值分位与另类预期差因子插件。"""
    # 1. 结构性排雷规则（红灯 + 黄灯）
    red, yellow = evaluate_structural_risk_flags(
        {
            "upcoming_unlocks": [
                {"unlock_date": "2026-05-10", "days_away": 15, "ratio_circ_pct": 14.5},
                {"unlock_date": "2026-06-20", "days_away": 56, "ratio_circ_pct": 6.2},
            ],
            "pledge_ratio_pct": 68.4,
            "goodwill_ratio_pct": 36.2,
            "next_earnings_date": "2026-04-28",
            "earnings_window_days": 3,
        },
        ref_date=date(2026, 4, 25),
    )
    assert any("巨额限售股解禁" in x for x in red)
    assert any("股权质押高危" in x for x in red)
    assert any("大额解禁窗口" in x for x in yellow)
    assert any("商誉减值隐患" in x for x in yellow)
    assert any("财报披露窗口临近" in x for x in yellow)

    # 2. DuckDB 估值历史分位
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        rows = []
        d = date(2026, 1, 5)
        for i in range(40):
            rows.append(
                {
                    "symbol": "600519.SH",
                    "trade_date": d + timedelta(days=i),
                    "close": 1600.0,
                    "pe_ttm": 20.0 + i * 0.5,  # 20.0 ~ 39.5
                    "pb": 5.0 + i * 0.1,
                    "total_mv": 20000e8,
                    "circ_mv": 20000e8,
                }
            )
        lake.upsert_valuation_snapshots(rows)
        pct_low = lake.get_valuation_percentile("600519.SH", current_pe=21.5, current_pb=5.3)
        assert pct_low["sample_days"] == 40
        assert pct_low["pe_percentile"] is not None and pct_low["pe_percentile"] <= 15.0
        assert pct_low["pb_percentile"] is not None and pct_low["pb_percentile"] <= 15.0
    finally:
        lake.close()

    # 3. 另类预期差工具插件发现与纯函数解析验证
    pm = PluginManager()
    pm.discover_external_plugins(REPO_PLUGINS_DIR)
    tool_ids = {d.plugin_id for d in pm.list_by_category(PluginCategory.TOOL)}
    assert "get_alt_alpha_factors" in tool_ids
    assert "recall_trading_lessons" in tool_ids

    spec = importlib.util.spec_from_file_location(
        "alt_alpha_test_mod", REPO_PLUGINS_DIR / "tools" / "alt_alpha_factors.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    holder = mod.parse_holder_count_trend(
        [
            {"END_DATE": "2026-11-20", "HOLDER_NUM": 42000, "HOLDER_NUM_RATIO": -6.7},
            {"END_DATE": "2026-11-10", "HOLDER_NUM": 45000, "HOLDER_NUM_RATIO": -6.3},
            {"END_DATE": "2026-10-31", "HOLDER_NUM": 48000, "HOLDER_NUM_RATIO": -4.0},
            {"END_DATE": "2026-10-20", "HOLDER_NUM": 50000, "HOLDER_NUM_RATIO": -2.0},
        ]
    )
    assert holder["consecutive_decline_periods"] == 3

    research = mod.parse_inst_research_trend(
        [
            {"RECEIVE_START_DATE": "2026-11-25", "SUM": 22},
            {"RECEIVE_START_DATE": "2026-11-18", "SUM": 15},
        ],
        ref_date=date(2026, 12, 1),
    )
    assert research["orgs_30d"] == 37

    pead = mod.parse_pead_forecast(
        [
            {
                "REPORT_DATE": "2026-12-31",
                "NOTICE_DATE": "2026-11-28",
                "PREDICT_TYPE": "预增",
                "ADD_AMP_LOWER": 70.0,
                "ADD_AMP_UPPER": 100.0,
            }
        ]
    )
    assert pead["bias"] == "bullish" and pead["profit_yoy_mid_pct"] == 85.0

    score, tags = mod.compute_alt_alpha_score(holder, research, pead)
    assert score >= 90.0
    assert len(tags) == 3


def test_multifactor_composite_scoring_rank_zscore_and_industry_neutral() -> None:
    """验证多因子加权打分（Rank/Z-Score、亏损股低PE过滤与行业中性化防单一板块霸榜）。"""
    def _mk(sym: str, theme: str, rps60: float, pe: float, overhead: float) -> dict[str, Any]:
        return {
            "symbol": sym,
            "name": sym,
            "theme": theme,
            "price": 20.0,
            "pct_chg": 1.2,
            "ret_5d": 3.0,
            "ret_20d": 8.0,
            "rps20": rps60,
            "rps60": rps60,
            "drawdown_60d": -5.0,
            "volume_ratio": 1.2,
            "turnover_rate": 3.0,
            "rsi14": 58.0,
            "bias20": 2.0,
            "amount_yi": 12.0,
            "pe_ttm": pe,
            "pb": 2.0,
            "overhead_supply_pct": overhead,
        }

    snaps = [
        # 科技板块普遍高 RPS
        _mk("TECH1", "半导体", rps60=95.0, pe=40.0, overhead=8.0),
        _mk("TECH2", "半导体", rps60=88.0, pe=45.0, overhead=10.0),
        # 红利板块整体 RPS 较低，但 DIV1 在本行业排第一、且低 PE
        _mk("DIV1", "电力公用", rps60=60.0, pe=12.0, overhead=5.0),
        _mk("DIV2", "电力公用", rps60=30.0, pe=22.0, overhead=25.0),
        # 亏损股（pe=-10）：按 pe_ttm asc 排序时不得骗取高分
        _mk("LOSS1", "电力公用", rps60=40.0, pe=-10.0, overhead=30.0),
    ]

    # 1. 全局 Rank 打分（RPS60 70% + 低套牢 30%）：TECH1 应稳居第一
    ranked_global = ScreenerEngine.score_snapshots_multifactor(
        snaps,
        [
            {"field": "rps60", "weight": 70, "direction": "desc"},
            {"field": "overhead_supply_pct", "weight": 30, "direction": "asc"},
        ],
        standardize="rank",
        industry_neutral=False,
    )
    assert ranked_global[0]["symbol"] == "TECH1"

    # 2. 行业中性化 + 含低 PE 权重：DIV1 在行业内全部第一，应超越 TECH2 排进前二，且 LOSS1 不能因负 PE 拿高分
    ranked_neutral = ScreenerEngine.score_snapshots_multifactor(
        snaps,
        [
            {"field": "rps60", "weight": 50, "direction": "desc"},
            {"field": "pe_ttm", "weight": 50, "direction": "asc"},
        ],
        standardize="zscore",
        industry_neutral=True,
    )
    top2 = {x["symbol"] for x in ranked_neutral[:2]}
    assert "DIV1" in top2
    assert ranked_neutral[-1]["symbol"] in ("DIV2", "LOSS1")


@pytest.mark.asyncio
async def test_reflective_memory_recall_and_plugin_tool(tmp_path: Path) -> None:
    """验证本地反思记忆跨表召回（流水 + 错题本 + AI T+5 误判）及插件工具执行。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'mem.db'}")
    await db.initialize()
    try:
        async with db.session() as sess:
            for i in range(4):
                sess.add(
                    TradeExecution(
                        trade_date=f"2026-11-0{i + 1}",
                        symbol="688981.SH",
                        name="中芯国际",
                        side="sell",
                        price=95.0,
                        shares=500,
                        fee_yuan=45.0,
                        strategy_tag="高位追涨",
                        market_stage="结构分歧",
                        thesis="半导体分歧强行追高",
                        realized_pnl_yuan=-2500.0,
                        realized_pnl_pct=-5.2,
                    )
                )
            sess.add(
                TradeJournalEntry(
                    trade_date="2026-11-05",
                    symbol="688981.SH",
                    name="中芯国际",
                    direction="buy",
                    mistake_tag="追高打板",
                    pnl_pct=-6.1,
                    reflection="分歧局高乖离追高半导体，次日直接闷杀",
                    next_plan="分歧局只等 VWAP 回踩",
                )
            )
            sess.add(
                AiResearchReport(
                    symbol="688981.SH",
                    name="中芯国际",
                    trade_date="2026-11-06",
                    base_price=100.0,
                    verdict="右侧强势主升",
                    engine_mode="llm",
                    dossier_json='{"stance": "bullish", "sentiment_stage": "结构分歧"}',
                    report_md="test",
                    ret_t5=-6.8,
                    created_at=datetime.now(UTC),
                )
            )

        mem = ReflectiveMemoryService(db)
        brief = await mem.recall_context(
            symbol="688981.SH",
            theme="半导体",
            market_stage="结构分歧",
            strategy_tag="高位追涨",
        )
        assert brief["has_memory"] is True
        assert brief["status"] == "block"
        assert brief["matched_trade_stats"]["sample_count"] == 4
        assert brief["matched_trade_stats"]["win_rate_pct"] == 0.0
        assert brief["top_mistake_tags"][0]["tag"] == "追高打板"
        assert "历史高危失血场景" in brief["risk_bias_warning"]
        assert any(ls["source"] == "ai_report" for ls in brief["lessons"])
        assert any(ls["source"] == "journal" for ls in brief["lessons"])

        # 验证插件工具 recall_trading_lessons 可端到端调用
        pm = PluginManager()
        pm.discover_external_plugins(REPO_PLUGINS_DIR)
        desc = pm.get(PluginCategory.TOOL, "recall_trading_lessons")
        assert desc is not None and desc.instance is not None

        class _StubC:
            def __init__(self) -> None:
                self.db = db
                self.memory_service = mem

        tool_res = await desc.instance.execute(
            _StubC(), {"symbol": "688981.SH", "theme": "半导体", "market_stage": "结构分歧"}
        )
        assert tool_res["status"] == "block"
        assert "历史高危失血场景" in desc.instance.summarize(tool_res)
    finally:
        await db.close()
