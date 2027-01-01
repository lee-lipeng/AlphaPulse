"""P1/P2/P3 跨模块全维数据融合专项单元测试。

覆盖：
- P1: 六层资金共振/背离雷达、72h 事件风险护栏、四层级联总闸门 2.0 修正与跨层复合预警；
- P2: 个股八维全息评分与买前组合边际体检、组合宏观因子敞口与 4 大极端情景压力测试；
- P3: 多维跨市场历史状态相似窗口检索（20D 后验大类统计）、宏观自适应选股与 MCP 工具注册。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from app.core.calendar import CN_TZ
from app.core.symbol import MarketBoard
from app.engines.cross_market_fusion import CrossMarketFusionEngine
from app.engines.trade_advisor import TradeAdvisorEngine


def test_p1_event_risk_guard_and_four_layer_gate_overlay() -> None:
    """验证高危宏观事件 + 持仓红灯公告触发事件护栏，并联动下修四层总闸门仓位上限。"""
    now = datetime(2026, 6, 17, 9, 15, tzinfo=CN_TZ)
    ev_guard = CrossMarketFusionEngine.evaluate_event_risk_guard_deterministic(
        calendar_events=[
            {
                "event_id": "fomc-1",
                "event_time": (now + timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S"),
                "country": "美国",
                "event_name": "美联储 FOMC 利率决议",
                "importance": "A",
            },
            {
                "event_id": "cpi-2",
                "event_time": (now + timedelta(hours=18)).strftime("%Y-%m-%d %H:%M:%S"),
                "country": "美国",
                "event_name": "美国核心 CPI 年率",
                "importance": "A",
            },
        ],
        holding_announcements=[
            {
                "symbol": "600000.SH",
                "name": "浦发测试",
                "title": "关于股东减持股份预披露公告",
                "category": "减持",
                "risk_level": "red",
                "publish_date": "2026-06-16",
            }
        ],
        today=now.date(),
        now=now,
    )
    assert ev_guard["level"] == "high_alert"
    assert ev_guard["imminent_24h_macro_count"] == 2
    assert ev_guard["position_penalty_pct"] >= 25

    base_gate = {
        "mode": "OFFENSIVE",
        "gate_score": 76.0,
        "position_cap_pct": 80,
        "action_headline": "主升进攻局",
        "factors": {"sentiment_score": 80.0},
    }
    upgraded = CrossMarketFusionEngine.compute_four_layer_gate_overlay(
        base_gate=base_gate,
        global_macro={
            "banner": {"cycle_quadrant_label": "滞胀防风险", "open_rai_score": -1.6, "yen_carry_score": 80.0},
            "rates": {"us10y_decomposition": {"real_10y_tips": 2.65}},
            "cycle_risk": {"recession_credit_radar": {"vix": 31.2, "hy_oas_pct": 5.3}},
            "black_swan_alerts": [{"rule_type": "macro_vix_stress"}],
        },
        event_guard=ev_guard,
    )
    assert upgraded["base_position_cap_pct"] == 80
    assert upgraded["position_cap_pct"] < 80
    assert upgraded["position_cap_pct"] == upgraded["effective_position_cap_pct"]
    assert upgraded["factors"]["global_macro_adj"] < 0
    assert "四层风控联动" in upgraded["action_headline"]

    # 无外部风险时零损耗保持原闸门不变
    neutral_gate = CrossMarketFusionEngine.compute_four_layer_gate_overlay(
        base_gate=base_gate,
        global_macro={},
        event_guard={"level": "normal", "position_penalty_pct": 0, "reasons": []},
    )
    assert neutral_gate["position_cap_pct"] == 80


def test_p1_cross_layer_resonance_divergences_and_alerts() -> None:
    """验证六层资金共振引擎精准识别左侧底部托底共振与高位派发背离，并产出复合告警。"""
    # 场景 1：短线冰点 + 国家队大幅净申购 + 机构衍生品净多 -> 底部背离共振
    bottom_res = CrossMarketFusionEngine.compute_cross_layer_resonance_deterministic(
        global_macro={
            "banner": {"open_rai_score": 0.1, "yen_carry_score": 45.0},
            "rates": {"us10y_decomposition": {"real_10y_tips": 1.9}},
            "cycle_risk": {"recession_credit_radar": {"vix": 18.0}},
            "flows_positioning": {"global_etf_flows": [{"code": "FXI", "ret_20d_pct": 2.0}]},
        },
        five_dim={
            "composite_temperature": 22.0,
            "zone_label": "极度冰点",
            "dimensions": [
                {"key": "national_etf", "raw_value": 120.0, "temperature": 16.0, "signal": "疑似托底护盘", "detail": "净申购+120亿"},
            ],
        },
        options_pulse={"oi_pcr": 102.0, "net_gex_yi": 1.2, "cffex_im_net_chg": 4200.0},
        sentiment_pack={"sentiment": {"score": 28.0, "stage": "冰点", "broken_board_rate": 38.0, "limit_down_count": 12}},
    )
    codes = {d["code"] for d in bottom_res["divergences"]}
    assert "BOTTOM_INSTITUTIONAL_ACCUMULATION" in codes
    assert bottom_res["regime_code"] == "BOTTOM_RESONANCE"
    alerts = CrossMarketFusionEngine.evaluate_cross_layer_alerts(bottom_res)
    assert any(a["rule_type"] == "cross_bottom_institutional_resonance" for a in alerts)

    # 场景 2：短线亢奋 + 机构加空负Gamma + 全球宏观承压 -> 高位派发背离
    top_res = CrossMarketFusionEngine.compute_cross_layer_resonance_deterministic(
        global_macro={
            "banner": {"open_rai_score": -1.4, "yen_carry_score": 78.0},
            "rates": {"us10y_decomposition": {"real_10y_tips": 2.6}},
            "cycle_risk": {"recession_credit_radar": {"vix": 29.0}},
            "flows_positioning": {"global_etf_flows": [{"code": "FXI", "ret_20d_pct": -6.5}]},
            "black_swan_alerts": [{"severity": "high"}],
        },
        five_dim={
            "composite_temperature": 78.0,
            "zone_label": "过热",
            "dimensions": [
                {"key": "national_etf", "raw_value": 95.0, "temperature": 22.0, "signal": "护盘"},
            ],
        },
        options_pulse={"oi_pcr": 50.0, "net_gex_yi": -1.8, "cffex_im_net_chg": -5500.0},
        sentiment_pack={"sentiment": {"score": 82.0, "stage": "高潮", "broken_board_rate": 15.0, "limit_down_count": 0}},
        event_guard={"level": "high_alert", "position_penalty_pct": 25, "reasons": ["FOMC 撞期"]},
    )
    top_codes = {d["code"] for d in top_res["divergences"]}
    assert "TOP_DISTRIBUTION_DIVERGENCE" in top_codes
    assert "DOMESTIC_VS_FOREIGN_SPLIT" in top_codes
    top_alerts = CrossMarketFusionEngine.evaluate_cross_layer_alerts(top_res)
    assert any(a["rule_type"] == "cross_top_distribution_divergence" for a in top_alerts)
    assert any(a["rule_type"] == "cross_event_risk_guard" for a in top_alerts)


def test_p2_stock_hologram_and_red_flag_veto() -> None:
    """验证个股八维全息雷达对宏观顺逆风、高持仓相关性及排雷红灯一票否决的精准评估。"""
    dates = [(date(2026, 1, 2) + timedelta(days=i)).isoformat() for i in range(30)]
    stock_ret = {d: (0.015 if i % 2 == 0 else -0.01) for i, d in enumerate(dates)}
    # 现有持仓高度同向相关
    pos_ret = {d: (0.014 if i % 2 == 0 else -0.009) for i, d in enumerate(dates)}

    holo_tech = CrossMarketFusionEngine.compute_stock_hologram_deterministic(
        symbol="688981.SH",
        name="中芯国际",
        industry="半导体",
        board=MarketBoard.STAR,
        concepts=["芯片", "AI算力"],
        global_macro={
            "banner": {"cycle_quadrant": "stagflation", "cycle_quadrant_label": "滞胀防风险", "open_rai_score": -0.8},
            "rates": {"us10y_decomposition": {"real_10y_tips": 2.75}},
            "cycle_risk": {"recession_credit_radar": {"vix": 25.0}},
        },
        rrg_items=[{"industry": "半导体", "quadrant": "leading", "ret_20d": 12.5, "crowding_alert": False}],
        news_items=[{"title": "半导体国产替代加速", "sentiment": "positive"}],
        risk_radar={"overall_level": "green", "structural_flags": []},
        portfolio_positions=[{"symbol": "688012.SH", "name": "中微公司", "industry": "半导体", "market_value": 180_000.0}],
        total_capital=500_000.0,
        stock_returns=stock_ret,
        position_returns_map={"688012.SH": pos_ret},
        planned_amount_yuan=50_000.0,
    )
    assert len(holo_tech["dimensions"]) == 8
    d_map = {d["key"]: d for d in holo_tech["dimensions"]}
    # 高 TIPS + 滞胀下高久期科技股应处于宏观逆风
    assert d_map["global_macro"]["score"] <= 42.0
    # RRG 领先象限应高分
    assert d_map["sector_rrg"]["score"] >= 75.0
    # 高相关性 + 同行业集中度提升应扣减组合适配度
    assert holo_tech["portfolio_impact"]["max_corr_position"]["corr"] >= 0.95
    assert holo_tech["portfolio_impact"]["post_same_industry_pct"] >= 45.0
    assert d_map["portfolio_fit"]["score"] <= 45.0

    # 排雷红灯触发一票否决
    holo_red = CrossMarketFusionEngine.compute_stock_hologram_deterministic(
        symbol="300001.SZ",
        name="测试雷股",
        industry="电力",
        board=MarketBoard.CHINEXT,
        concepts=[],
        risk_radar={"overall_level": "red", "summary": "立案调查红灯"},
    )
    assert holo_red["verdict"] == "排雷红灯一票否决"
    assert holo_red["composite_score"] <= 32.0


def test_p2_portfolio_macro_stress_test() -> None:
    """验证组合全球宏观因子滚动 Beta 与 4 大极端情景压力测试（含跨年 T-1 隔夜因果对齐）。"""
    n = 45
    start = date(2025, 12, 15)  # 跨越 2025-12-31 -> 2026-01-01，校验真实日历日差
    dates = [(start + timedelta(days=i)).isoformat() for i in range(n)]
    us_dates = [(start + timedelta(days=i - 1)).isoformat() for i in range(n)]
    # 构造受美股隔夜(T-1) VIX 下跌/FXI 上涨驱动的 A 股日线收益序列
    closes = [100.0]
    vix_vals = [18.0]
    fxi_vals = [30.0]
    tips_vals = [2.0]
    for i in range(1, n):
        shock = 0.02 if i % 3 == 0 else (-0.012 if i % 3 == 1 else 0.005)
        closes.append(closes[-1] * (1.0 + shock))
        fxi_vals.append(fxi_vals[-1] * (1.0 + shock * 0.9))
        vix_vals.append(max(10.0, vix_vals[-1] * (1.0 - shock * 2.5)))
        tips_vals.append(tips_vals[-1] - shock * 2.0)

    df_stock = pl.DataFrame({"trade_date": dates, "close": closes})
    macro_map = {
        "GLOBAL_VIX": [{"obs_date": d, "value": v} for d, v in zip(us_dates, vix_vals, strict=False)],
        "ETF_FXI": [{"obs_date": d, "value": v} for d, v in zip(us_dates, fxi_vals, strict=False)],
        "US_10Y_REAL_TIPS": [{"obs_date": d, "value": v} for d, v in zip(us_dates, tips_vals, strict=False)],
        "ETF_QQQ": [{"obs_date": d, "value": v * 10.0} for d, v in zip(us_dates, fxi_vals, strict=False)],
    }

    stress = TradeAdvisorEngine.compute_portfolio_macro_stress_deterministic(
        positions=[{"symbol": "600519.SH", "name": "贵州茅台", "market_value": 300_000.0}],
        total_capital=500_000.0,
        bars_map={"600519.SH": df_stock},
        macro_series_map=macro_map,
    )
    assert stress["available"] is True
    assert len(stress["factor_exposures"]) >= 3
    assert len(stress["stress_scenarios"]) == 4
    vix_sc = next(s for s in stress["stress_scenarios"] if s["scenario_id"] == "vix_spike_35pct")
    assert vix_sc["est_pnl_pct"] < 0
    assert stress["dominant_bet"] != ""


def test_p3_macro_market_analogues_deterministic() -> None:
    """验证多维跨市场历史相似状态检索（非重叠窗口去重 + 20D 后验收益与胜率统计）。"""
    n = 140
    start = date(2025, 6, 1)
    f_rows = []
    hs300: dict[str, float] = {}
    gld: dict[str, float] = {}
    px_hs = 3800.0
    px_gld = 220.0
    for i in range(n):
        d_str = (start + timedelta(days=i)).isoformat()
        # 在第 20 日和第 60 日构造与最后一日高度相似的宏观状态，并在后 20 日让沪深300稳步上涨
        is_twin = i in (20, 60, n - 1)
        f_rows.append(
            {
                "date": d_str,
                "vix": 22.0 if is_twin else 15.0 + (i % 7),
                "tips_10y": 2.30 if is_twin else 1.70 + (i % 5) * 0.1,
                "erp_pct": 5.80 if is_twin else 4.50 + (i % 4) * 0.2,
                "breadth_ma20": 32.0 if is_twin else 55.0 + (i % 10),
            }
        )
        px_hs *= 1.002 if (20 <= i <= 42 or 60 <= i <= 82) else 0.9995
        px_gld *= 1.001
        hs300[d_str] = round(px_hs, 2)
        gld[d_str] = round(px_gld, 2)

    res = CrossMarketFusionEngine.find_macro_market_analogues_deterministic(
        feature_rows=f_rows,
        asset_series={"hs300": hs300, "gold_gld": gld},
        top_k=3,
        forward_days=20,
        min_gap_days=20,
        exclude_recent_days=25,
    )
    assert res["available"] is True
    assert len(res["matches"]) == 3
    top_dates = {m["match_date"] for m in res["matches"][:2]}
    assert (start + timedelta(days=20)).isoformat() in top_dates
    assert (start + timedelta(days=60)).isoformat() in top_dates
    assert res["matches"][0]["similarity_pct"] >= 95.0
    assert res["forward_summary"]["hs300"]["samples"] == 3

    from app.operations import project
    from app.schemas.market import GetMacroMarketAnaloguesResponse

    for horizon in (5, 20, 60):
        raw = CrossMarketFusionEngine.find_macro_market_analogues_deterministic(
            feature_rows=f_rows, asset_series={"hs300": hs300, "chinext": gld, "new_index": gld},
            top_k=3, forward_days=horizon, min_gap_days=20, exclude_recent_days=25,
        )
        result = GetMacroMarketAnaloguesResponse.model_validate(raw)
        public = project(result.model_dump(exclude_unset=True), result.model_json_schema())
        assert public["forward_days"] == horizon
        assert set(public["forward_summary"]) == {"hs300", "chinext", "new_index"}
        assert public["forward_summary"] == raw["forward_summary"]
        for match in public["matches"]:
            day = date.fromisoformat(match["match_date"])
            target = (day + timedelta(days=horizon)).isoformat()
            expected = round((gld[target] / gld[day.isoformat()] - 1) * 100, 2)
            assert match["forward_returns_pct"]["new_index"] == expected
        assert public["matches"] == raw["matches"]
        days = sorted(date.fromisoformat(m["match_date"]) for m in public["matches"])
        assert days and all((b - a).days >= max(20, horizon) for a, b in zip(days, days[1:], strict=False))

    # 晚开市的资产不复用首个窗口。跨市场休市令原本相距 40 日的两段实际重叠。
    late = dict(list(gld.items())[60:])
    sparse = {d: gld[d] for i, d in enumerate(gld) if i % 3 == 0}
    aligned = CrossMarketFusionEngine.find_macro_market_analogues_deterministic(
        feature_rows=f_rows, asset_series={"hs300": hs300, "late": late, "sparse": sparse},
        top_k=5, forward_days=20,
    )
    assert aligned["matches"][0]["forward_returns_pct"]["late"] is None
    assert aligned["matches"][0]["forward_returns_pct"]["sparse"] is not None
    assert (start + timedelta(days=60)).isoformat() not in {m["match_date"] for m in aligned["matches"]}

    for i, feature in enumerate(f_rows[-60:]):
        feature["sentiment_score"] = i
    matured = CrossMarketFusionEngine.find_macro_market_analogues_deterministic(
        feature_rows=f_rows, asset_series={"hs300": hs300}, forward_days=60,
    )
    assert matured["available"] and matured["matches"]
    assert "A股短线情绪" not in matured["active_features"]


@pytest.mark.asyncio
async def test_p1_p2_p3_container_and_tools_wired(tmp_path: Path) -> None:
    """验证 AppContainer 正确装配 fusion_engine 及三大新增跨模块统一工具。"""
    from app.container import AppContainer
    from app.core.config import Settings

    c = AppContainer(
        Settings(
            env="test",
            auto_sync_enabled=False,
            home_dir=tmp_path / "home",
            data_dir=tmp_path / "data",
            plugins_dir=tmp_path / "plugins",
            bundled_plugins_dir=None,
        )
    )
    assert c.fusion_engine is not None
    assert c.intraday_strategy_engine._fusion is c.fusion_engine
    assert c.short_term_engine._fusion_provider() is c.fusion_engine
    assert c.automation_engine._fusion is c.fusion_engine
    assert c.screener_engine._fusion is c.fusion_engine

    tool_names = {t.name for t in c.tool_registry.list_definitions()}
    assert "market_cross_layer_resonance" in tool_names
    assert "market_macro_market_analogues" in tool_names
    assert "get_stock_hologram" not in tool_names  # 组合压力测试包含个人账户信息


@pytest.mark.asyncio
async def test_audit_regressions_fusion_duckdb_and_ic_consensus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回归验证：真实 DuckDB 日历/日线、SQLite 投委会研报与上游真实键名均能正常联动。"""
    from app.container import AppContainer
    from app.core.config import Settings
    from app.storage.models import GlobalMacroICReport

    c = AppContainer(
        Settings(
            env="test",
            auto_sync_enabled=False,
            home_dir=tmp_path / "home",
            data_dir=tmp_path / "data",
            plugins_dir=tmp_path / "plugins",
            bundled_plugins_dir=None,
        )
    )
    await c.startup()
    try:
        # 1. 真实 DuckDB 财经日历 'S' 级高危事件 -> get_event_risk_guard 关键字调用与识别
        now = datetime(2026, 6, 17, 9, 15, tzinfo=CN_TZ)
        c.lake.upsert_global_economic_calendar(
            [
                {
                    "event_id": "evt_s_fomc",
                    "event_time": (now + timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S"),
                    "country": "美国",
                    "event_name": "美联储 FOMC 利率决议",
                    "importance": "S",
                    "source": "wallstreetcn",
                }
            ]
        )
        ev_guard = await c.fusion_engine.get_event_risk_guard(now=now)
        assert ev_guard["level"] in ("elevated", "high_alert")
        assert ev_guard["imminent_24h_macro_count"] == 1
        assert any("FOMC" in e.get("event_name", "") for e in ev_guard["upcoming_macro_events"])

        # 2. 真实 DuckDB 个股与指数日线 -> build_stock_hologram D5 技术结构真实评分（不再卡在 50.0）
        stock_bars = []
        index_bars = []
        px = 100.0
        idx_px = 3500.0
        for i in range(80):
            td = date(2026, 1, 5) + timedelta(days=i)
            px = round(px * 1.006, 2)
            idx_px = round(idx_px * 1.004, 2)
            stock_bars.append(
                {
                    "symbol": "600519.SH",
                    "trade_date": td,
                    "open": round(px * 0.996, 2),
                    "high": round(px * 1.008, 2),
                    "low": round(px * 0.992, 2),
                    "close": px,
                    "volume": 250000.0 + i * 500.0,
                    "amount": px * (250000.0 + i * 500.0),
                    "pct_chg": 0.6,
                    "turnover": 0.45,
                }
            )
            index_bars.append(
                {
                    "symbol": "000300.SH",
                    "trade_date": td,
                    "open": round(idx_px * 0.997, 2),
                    "high": round(idx_px * 1.005, 2),
                    "low": round(idx_px * 0.994, 2),
                    "close": idx_px,
                    "volume": 12000000.0,
                    "amount": 250000000000.0,
                    "pct_chg": 0.4,
                }
            )
        assert c.lake.upsert_daily_bars(stock_bars, is_index=False) == 80
        assert c.lake.upsert_daily_bars(index_bars, is_index=True) == 80

        async def _stub_gm(**_kw: object) -> dict[str, object]:
            return {}

        async def _stub_rrg(**_kw: object) -> list[dict[str, object]]:
            return []

        async def _stub_risk(*_a: object, **_kw: object) -> dict[str, object]:
            return {"overall_level": "green", "structural_flags": []}

        async def _stub_opt(*_a: object, **_kw: object) -> dict[str, object]:
            return {"oi_pcr": 98.5, "net_gex_yi": 1.1, "cffex_im_net_chg": 2400.0}

        monkeypatch.setattr(c.global_macro_engine, "get_overview", _stub_gm)
        monkeypatch.setattr(c.trend_sides_engine, "compute_industry_rrg_and_breadth", _stub_rrg)
        monkeypatch.setattr(c.risk_engine, "scan_stock_risk", _stub_risk)
        monkeypatch.setattr(c.options_engine, "get_intraday_derivatives_pulse", _stub_opt)

        holo_stock = await c.fusion_engine.build_stock_hologram("600519.SH")
        d5_stock = next(d for d in holo_stock["dimensions"] if d["key"] == "technical_chip")
        assert d5_stock["score"] > 55.0
        d7_stock = next(d for d in holo_stock["dimensions"] if d["key"] == "derivatives_flow")
        assert d7_stock["score"] != 50.0

        holo_idx = await c.fusion_engine.build_stock_hologram("000300.SH")
        d5_idx = next(d for d in holo_idx["dimensions"] if d["key"] == "technical_chip")
        assert d5_idx["score"] > 55.0

        # 3. 真实 SQLite GlobalMacroICReport -> get_latest_macro_ic_consensus 正确提取 ORM 字段
        async with c.db.session() as sess:
            sess.add(
                GlobalMacroICReport(
                    as_of="2026-06-17",
                    focus_question="美联储降息节奏与A股科技主线",
                    verdict="震荡偏多 · 逢低配置核心资产",
                    stance="bullish",
                    confidence=78,
                    engine_mode="quant",
                    data_mode="full_global",
                    quadrant_label="复苏金发姑娘",
                    report_md="# 全球宏观 AI 投委会策略书\n\n美元流动性温和回升，建议围绕高景气核心主线逢低布局。",
                    nodes_json="[]",
                )
            )
        ic_latest = await c.fusion_engine.get_latest_macro_ic_consensus()
        assert ic_latest is not None
        assert ic_latest["regime_label"] == "复苏金发姑娘"
        assert ic_latest["focus_topic"] == "美联储降息节奏与A股科技主线"
        assert ic_latest["confidence"] == 78
        assert "美元流动性温和回升" in ic_latest["summary"]

        # 4. 上游真实键名 (symbol / ret_20d / severity="P0") 正确参与 L1 评分与背离检测
        res_real_keys = CrossMarketFusionEngine.compute_cross_layer_resonance_deterministic(
            global_macro={
                "banner": {"open_rai_score": -1.3, "yen_carry_score": 76.0},
                "rates": {"us10y_decomposition": {"real_10y_tips": 2.55}},
                "cycle_risk": {"recession_credit_radar": {"vix": 28.5}},
                "flows_positioning": {"global_etf_flows": [{"symbol": "FXI", "ret_20d": -6.5}]},
                "black_swan_alerts": [{"severity": "P0", "title": "高危流动性冲击"}],
            },
            five_dim={
                "composite_temperature": 55.0,
                "dimensions": [{"key": "national_etf", "raw_value": 100.0, "temperature": 20.0}],
            },
            options_pulse={"oi_pcr": 60.0, "net_gex_yi": -1.0, "cffex_im_net_chg": -3000.0},
            sentiment_pack={"sentiment": {"score": 75.0, "stage": "高潮"}},
        )
        l1 = next(layer for layer in res_real_keys["layers"] if layer["layer_id"] == "global_cross_border")
        assert l1["score"] < -20.0
        assert any(d["code"] == "DOMESTIC_VS_FOREIGN_SPLIT" for d in res_real_keys["divergences"])

        # 5. Title Case RRG 象限 ("Leading"/"Improving"/"Lagging") 与去重国家前缀校验
        res_rrg_case = CrossMarketFusionEngine.compute_cross_layer_resonance_deterministic(
            rrg_items=[
                {"industry": "半导体", "quadrant": "Leading", "ret_20d": 12.0},
                {"industry": "软件开发", "quadrant": "Improving", "ret_20d": 6.0},
                {"industry": "白酒", "quadrant": "Lagging", "ret_20d": -5.0},
            ]
        )
        l5 = next(layer for layer in res_rrg_case["layers"] if layer["layer_id"] == "sector_rrg")
        assert l5["route"] == "/trend"
        assert l5["raw"]["leading_count"] == 1
        assert l5["raw"]["improving_count"] == 1
        assert l5["raw"]["lagging_count"] == 1
        assert l5["key_value"] == "强行业 2/3"

        holo_rrg_case = CrossMarketFusionEngine.compute_stock_hologram_deterministic(
            symbol="688981.SH",
            name="中芯国际",
            industry="半导体",
            board=MarketBoard.STAR,
            concepts=[],
            rrg_items=[{"industry": "半导体", "quadrant": "Leading", "ret_20d": 12.0}],
        )
        d2_case = next(d for d in holo_rrg_case["dimensions"] if d["key"] == "sector_rrg")
        assert d2_case["score"] >= 80.0

        dup_ev = CrossMarketFusionEngine.evaluate_event_risk_guard_deterministic(
            calendar_events=[
                {
                    "event_id": "jp-boj",
                    "event_time": (now + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
                    "country": "日本",
                    "event_name": "日本央行公布货币政策会议纪要",
                    "importance": "A",
                }
            ],
            holding_announcements=[],
            today=now.date(),
            now=now,
        )
        assert dup_ev["reasons"] and "日本 日本" not in dup_ev["reasons"][0]
        assert "日本日本" not in dup_ev["reasons"][0]
    finally:
        await c.shutdown()
