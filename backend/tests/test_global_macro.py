"""全球宏观经济分析模块（Phase 1 MVP）综合单元与接口集成测试。

覆盖验证：
1. DuckDB 全球宏观窄表（含 Point-in-Time release_date）与财经日历读写；
2. 美元净流动性精准口径 (WALCL - WDTGAL - RRP)、联储管道压力与无前视填充；
3. 美中收益率曲线、20 日曲线四象限形态、美债三因子拆解与全球央行降息扩散度；
4. 桥水增长-通胀四象限与 12M 轨迹、美元微笑曲线、两级全球股市传导剧本；
5. 6 项全球宏观黑天鹅预警检测与 AutomationAlertEngine 冷却推送；
6. 独立海外代理/FRED Key 加密脱敏配置（默认无代理直连优先）与非法地址校验；
7. 独立 7 节点「全球宏观 AI 投委会」SSE 多空辩论流；
8. 4 个统一全球宏观工具在 ToolRegistry / MCP 中的注册与调用。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

import app.container as container_mod
from app.container import AppContainer
from app.core.config import Settings
from app.main import create_app
from app.providers.macro.base import make_series_row
from app.providers.macro.overseas_official_provider import compute_monthly_yoy
from app.providers.macro.phase2_official_provider import (
    build_fed_rate_path_snapshots,
    strip_fed_funds_futures_meeting_probs,
)


def _build_seed_rows() -> list[dict[str, Any]]:
    """构造多周期真实量纲模拟序列（不含任何外网依赖，精确覆盖 L1-L5 全模块）。"""
    rows: list[dict[str, Any]] = []
    today = date(2026, 12, 18)

    # 1. 20 周美联储流动性管道（单位已统一换算为 USD Billions）
    for i in range(20):
        d = (today - timedelta(weeks=19 - i)).isoformat()
        fed = 7100.0 + i * 15.0          # 扩张 +285B
        tga = 750.0 - i * 5.0            # 释放 TGA -> 增加净流动性
        rrp = 120.0 - i * 4.0            # RRP 回落 -> 释放流动性
        reserves = 3250.0 + i * 8.0
        rows.append(make_series_row("US_FED_ASSETS", d, fed, release_date=d, source="fred"))
        rows.append(make_series_row("US_TGA_BALANCE", d, tga, release_date=d, source="us_treasury"))
        rows.append(make_series_row("US_ON_RRP", d, rrp, release_date=d, source="nyfed"))
        rows.append(make_series_row("US_BANK_RESERVES", d, reserves, release_date=d, source="fred"))
        rows.append(make_series_row("EU_ECB_ASSETS", d, 6400.0 + i * 8.0, release_date=d, source="fred"))

    rows.append(make_series_row("US_SRF_USAGE", today.isoformat(), 0.5, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_DISCOUNT_WINDOW", today.isoformat(), 1.2, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_DEBT_TOTAL", today.isoformat(), 36.8, release_date=today.isoformat(), source="us_treasury"))
    rows.append(make_series_row("US_DEBT_AVG_RATE", today.isoformat(), 3.35, release_date=today.isoformat(), source="us_treasury"))

    # 2. 30 个交易日美中收益率曲线 & 美债三因子 & 信用利差（构造“牛陡”形态：2Y 下降 22bp, 10Y 下降 8bp）
    for i in range(30):
        d = (today - timedelta(days=29 - i)).isoformat()
        us2y = 4.20 - i * (0.22 / 29.0)
        us10y = 4.15 - i * (0.08 / 29.0)
        real10 = 1.85 - i * (0.06 / 29.0)
        be10 = us10y - real10
        rows.append(make_series_row("US_3M", d, 4.35, release_date=d, source="fred"))
        rows.append(make_series_row("US_2Y", d, round(us2y, 4), release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("US_5Y", d, round(us2y + 0.05, 4), release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("US_10Y", d, round(us10y, 4), release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("US_30Y", d, round(us10y + 0.35, 4), release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("US_10Y_REAL_TIPS", d, round(real10, 4), release_date=d, source="fred"))
        rows.append(make_series_row("US_10Y_BREAKEVEN", d, round(be10, 4), release_date=d, source="fred"))
        rows.append(make_series_row("US_5Y5Y_INFLATION", d, 2.25, release_date=d, source="fred"))
        rows.append(make_series_row("US_10Y_TERM_PREMIUM", d, 0.32, release_date=d, source="fred"))
        rows.append(make_series_row("CN_2Y", d, 1.42, release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_5Y", d, 1.68, release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_10Y", d, 2.05, release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_30Y", d, 2.28, release_date=d, source="eastmoney_direct"))
        rows.append(make_series_row("US_HY_OAS", d, 3.15, release_date=d, source="fred"))
        rows.append(make_series_row("US_IG_OAS", d, 0.92, release_date=d, source="fred"))
        rows.append(make_series_row("US_CCC_OAS", d, 7.20, release_date=d, source="fred"))
        rows.append(make_series_row("GLOBAL_VIX", d, 14.5, release_date=d, source="fred"))
        rows.append(make_series_row("USD_BROAD_INDEX", d, 122.0 - i * 0.08, release_date=d, source="fred"))

    rows.append(make_series_row("US_NFCI", today.isoformat(), -0.45, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_STLFSI", today.isoformat(), -0.30, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_SAHM_RULE", today.isoformat(), 0.12, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_SLOOS_CI", today.isoformat(), 4.0, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_INITIAL_CLAIMS_4W", today.isoformat(), 218.0, release_date=today.isoformat(), source="fred"))
    rows.append(make_series_row("US_UNRATE", today.isoformat(), 4.0, release_date=today.isoformat(), source="fred"))

    # 3. 14 个月中国宏观 + 全球央行政策利率（构造全球同步降息周期 + 复苏金发姑娘象限）
    for m_idx in range(14):
        obs_d = date(2025, 10, 1) + timedelta(days=31 * m_idx)
        ym_d = f"{obs_d.year:04d}-{obs_d.month:02d}-01"
        rows.append(make_series_row("CN_PMI_MFG", ym_d, 50.8 + (m_idx % 3) * 0.3, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_PMI_NONMFG", ym_d, 51.6, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_M2_YOY", ym_d, 8.2, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_M1_YOY", ym_d, 4.9, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_SOCIAL_FIN_FLOW", ym_d, 26500.0, release_date=ym_d, source="mofcom_direct"))
        rows.append(make_series_row("CN_CPI_YOY", ym_d, 0.8, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_PPI_YOY", ym_d, -0.4, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_GDP_YOY", ym_d, 5.0, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_LPR_1Y", ym_d, 3.10, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_LPR_5Y", ym_d, 3.60, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CN_RRR_LARGE", ym_d, 9.50, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("US_CPI_YOY", ym_d, 2.3, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("US_CORE_PCE_YOY", ym_d, 2.2, release_date=ym_d, source="fred"))
        rows.append(make_series_row("DE_IFO", ym_d, 93.5, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("DE_CPI_YOY", ym_d, 2.1, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("JP_CPI_YOY", ym_d, 2.4, release_date=ym_d, source="eastmoney_direct"))

        # 央行利率轨迹：US/EU/GB/CN 近 6M 下调，JP 温和上调
        step = max(0, m_idx - 7)
        rows.append(make_series_row("CB_RATE_US", ym_d, 4.75 - step * 0.125, release_date=ym_d, source="bis_sdmx"))
        rows.append(make_series_row("CB_RATE_EU", ym_d, 3.25 - step * 0.125, release_date=ym_d, source="bis_sdmx"))
        rows.append(make_series_row("CB_RATE_CN", ym_d, 3.35 - step * 0.05, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CB_RATE_GB", ym_d, 4.75 - step * 0.10, release_date=ym_d, source="eastmoney_direct"))
        rows.append(make_series_row("CB_RATE_JP", ym_d, 0.25 + (0.25 if m_idx >= 10 else 0.0), release_date=ym_d, source="eastmoney_direct"))

    return rows


@pytest.fixture
async def macro_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppContainer:
    settings = Settings(
        env="test",
        auto_sync_enabled=False,
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
        bundled_plugins_dir=None,
    )
    c = AppContainer(settings=settings)
    await c.startup()

    # 离线禁用实时外盘抓取，保持单测 100% 离线确定性
    async def _stub_anchors() -> list[dict[str, Any]]:
        return [
            {"code": "DINIW", "name": "美元指数 DXY", "category": "美元核心", "region": "US", "price": 98.60, "pct_chg": -0.55, "source": "stub"},
            {"code": "whUSDCNH", "name": "离岸人民币 USD/CNH", "category": "汇率锚", "region": "CN", "price": 7.1200, "pct_chg": -0.18, "source": "stub"},
            {"code": "usIXIC", "name": "纳斯达克", "category": "美股科技", "region": "US", "price": 20500.0, "pct_chg": 1.15, "source": "stub"},
        ]

    monkeypatch.setattr(c.global_macro_engine._domestic, "fetch_live_cross_asset_anchors", _stub_anchors)
    monkeypatch.setattr(container_mod, "_container", c)
    try:
        yield c
    finally:
        await c.shutdown()
        monkeypatch.setattr(container_mod, "_container", None)


def test_compute_monthly_yoy_exact() -> None:
    pts = [(f"2025-{m:02d}-01", 300.0) for m in range(1, 13)] + [
        ("2026-01-01", 309.0),
        ("2026-02-01", 306.0),
    ]
    res = compute_monthly_yoy(pts)
    assert res == [("2026-01-01", 3.0), ("2026-02-01", 2.0)]


async def test_readonly_fed_path_matches_synced_path_without_persisting(macro_container: AppContainer):
    from app.operations.scope import observing

    c = macro_container
    # 仅有 3M 序列不足以自举。为三期快照提供完整的短端曲线。
    rows = _build_seed_rows()
    for offset in (0, 7, 30):
        day = (date(2026, 12, 18) - timedelta(days=offset)).isoformat()
        for code, value in (("US_1M", 4.2), ("US_2M", 4.1), ("US_6M", 4.0), ("US_EFFR", 4.3)):
            rows.append(make_series_row(code, day, value, release_date=day, source="test"))
    c.lake.upsert_global_macro_series(rows)
    assert not c.lake.get_global_rate_path_snapshots()["latest"]
    token = observing.set(True)
    try:
        view = await c.global_macro_engine.get_overview(include_live_anchors=False)
        assert view["rates"]["fedwatch"]["available"]
        assert not c.lake.get_global_rate_path_snapshots()["latest"]
    finally:
        observing.reset(token)
    persisted = await c.global_macro_engine.get_overview(include_live_anchors=False)
    assert c.lake.get_global_rate_path_snapshots()["latest"]
    assert persisted["rates"]["fedwatch"] == view["rates"]["fedwatch"]


async def test_lake_global_macro_crud_and_overview_models(macro_container: AppContainer) -> None:
    c = macro_container
    written = c.lake.upsert_global_macro_series(_build_seed_rows())
    assert written > 400

    cal_written = c.lake.upsert_global_economic_calendar([
        {
            "event_id": "evt_fomc_1",
            "event_time": "2026-12-22 03:00",
            "country": "美国",
            "event_name": "美联储利率决议",
            "importance": "S",
            "previous": 4.25,
            "consensus": 4.00,
            "actual": None,
            "surprise_z": None,
            "source": "wallstreetcn",
        }
    ])
    assert cal_written == 1

    ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=False)
    assert ov["data_mode"] == "full_global"
    assert ov["lake_stats"]["series_count"] >= 30

    # 1. 验证美元净流动性精准计算：最新周 fed=7385, tga=655, rrp=44 -> net = 6686.0B
    usd_liq = ov["liquidity"]["usd_net_liquidity"]
    assert usd_liq["available"] is True
    assert usd_liq["net_liquidity_b"] == pytest.approx(6686.0, abs=0.1)
    assert usd_liq["delta_13w_b"] > 250.0
    assert ov["liquidity"]["regime"] == "expanding"

    # 2. 验证曲线形态（2Y 快降 -> 牛陡）与央行同步降息扩散度
    assert ov["rates"]["curve_regime"]["code"] == "bull_steepening"
    assert ov["rates"]["cb_diffusion"]["cut_count"] >= 3
    assert ov["rates"]["cb_diffusion"]["net_cutting"] >= 2

    # 3. 验证桥水四象限（增长韧性 + 温和通胀 -> goldilocks）与弱美元微笑底部
    assert ov["cycle_risk"]["quadrant"]["code"] == "goldilocks"
    assert len(ov["cycle_risk"]["quadrant"]["trajectory"]) >= 10
    assert ov["cycle_risk"]["dollar_smile"]["zone"] == "bottom_recovery"

    # 4. 验证两级全球股市传导矩阵（10 大资产 + 4 项 A 股风格映射）
    assert len(ov["playbook"]["tier1_global_matrix"]) == 10
    assert len(ov["playbook"]["tier2_a_share_styles"]) == 4
    assert len(ov["playbook"]["opportunities"]) == 3
    assert len(ov["playbook"]["risks"]) == 3
    # 顺风环境下未触发黑天鹅
    assert ov["black_swan_alerts"] == []


async def test_black_swan_alerts_and_automation_dispatch(
    macro_container: AppContainer, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = macro_container
    rows = _build_seed_rows()
    today = "2026-12-18"
    # 注入极端压力场景：HY OAS 飙升至 5.6%、萨姆规则 0.55pp、10Y TIPS 2.55%、VIX 34.5、贴现窗口 25B
    rows.extend([
        make_series_row("US_HY_OAS", today, 5.65, release_date=today, source="fred"),
        make_series_row("US_SAHM_RULE", today, 0.55, release_date=today, source="fred"),
        make_series_row("US_10Y_REAL_TIPS", today, 2.55, release_date=today, source="fred"),
        make_series_row("US_DISCOUNT_WINDOW", today, 25.0, release_date=today, source="fred"),
        make_series_row("GLOBAL_VIX", today, 34.5, release_date=today, source="fred"),
    ])
    c.lake.upsert_global_macro_series(rows)

    async def _stress_anchors() -> list[dict[str, Any]]:
        return [
            {"code": "DINIW", "name": "美元指数 DXY", "category": "美元核心", "region": "US", "price": 106.2, "pct_chg": 0.9, "source": "stub"},
            {"code": "whUSDCNH", "name": "离岸人民币 USD/CNH", "category": "汇率锚", "region": "CN", "price": 7.3600, "pct_chg": 0.95, "source": "stub"},
        ]

    monkeypatch.setattr(c.global_macro_engine._domestic, "fetch_live_cross_asset_anchors", _stress_anchors)
    await c.cache.delete("global_macro:overview_v1")

    dispatched_topics: list[str] = []

    async def _fake_dispatch(payload: Any) -> list[dict[str, Any]]:
        dispatched_topics.append(payload.topic)
        return [{"channel": "mock_feishu", "ok": True}]

    monkeypatch.setattr(c.notifier_dispatcher, "dispatch", _fake_dispatch)

    # 固定两次巡检的跨市场输入，避免第二轮新增实时事件干扰冷却断言。
    async def _fixed_resonance() -> dict[str, Any]:
        return {}

    monkeypatch.setattr(c.fusion_engine, "get_cross_layer_resonance", _fixed_resonance)
    monkeypatch.setattr(c.fusion_engine, "evaluate_cross_layer_alerts", lambda _: [])
    res = await c.automation_engine.run_global_macro_black_swan_alerts(push=True, force=False)
    rule_types = {a["rule_type"] for a in res["alerts"]}
    assert {
        "macro_hy_oas_surge",
        "macro_sahm_recession",
        "macro_real_yield_shock",
        "macro_liquidity_drain",
        "macro_vix_stress",
        "macro_cnh_stress",
        "macro_open_rai_extreme",
    }.issubset(rule_types)
    assert res["pushed_count"] == len(res["alerts"])
    assert res["pushed_count"] >= 7
    assert all(t == "macro.black_swan" for t in dispatched_topics)

    # 二次同窗口触发应被冷却去重拦截（pushed_count == 0）
    res2 = await c.automation_engine.run_global_macro_black_swan_alerts(push=True, force=False)
    assert res2["pushed_count"] == 0


async def test_api_network_config_ic_debate_and_mcp_tools(macro_container: AppContainer) -> None:
    c = macro_container
    c.lake.upsert_global_macro_series(_build_seed_rows())

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
        # 1. GET /overview & /series & /catalog
        r_ov = await client.get("/api/v1/global-macro/overview")
        assert r_ov.status_code == 200
        assert r_ov.json()["banner"]["cycle_quadrant"] == "goldilocks"

        r_ser = await client.post("/api/v1/operations/macro_history", json={"series_id": "US_10Y", "limit": 10})
        assert r_ser.status_code == 200
        assert len(r_ser.json()["points"]) == 10

        r_cat = await client.post("/api/v1/operations/macro_catalog", json={})
        assert r_cat.status_code == 200
        assert r_cat.json()["count"] >= 40

        # 2. 独立海外代理与 FRED Key 加密保存、脱敏回显、SSRF/非法拦截、局部保存保护与清除
        r_bad = await client.put("/api/v1/global-macro/network-config", json={"proxy_url": "ftp://bad-proxy:80"})
        assert r_bad.status_code == 400

        r_ssrf = await client.put("/api/v1/global-macro/network-config", json={"proxy_url": "http://169.254.169.254:80"})
        assert r_ssrf.status_code == 400

        r_save = await client.put(
            "/api/v1/global-macro/network-config",
            json={"proxy_url": "http://127.0.0.1:7890", "fred_api_key": "abcdef1234567890"},
        )
        assert r_save.status_code == 200
        cfg = r_save.json()
        assert cfg["has_proxy"] is True
        assert cfg["proxy_url_masked"] == "http://127.0.0.1:7890"
        assert cfg["has_fred_api_key"] is True
        assert "abcdef1234567890" not in cfg["fred_api_key_masked"]

        # 含账密代理必须完整脱敏 userinfo
        r_auth_proxy = await client.put(
            "/api/v1/global-macro/network-config",
            json={"proxy_url": "http://alice:supersecret@127.0.0.1:7890"},
        )
        assert r_auth_proxy.status_code == 200
        cfg_auth = r_auth_proxy.json()
        assert "***:***" in cfg_auth["proxy_url_masked"]
        assert "supersecret" not in cfg_auth["proxy_url_masked"]
        assert "alice" not in cfg_auth["proxy_url_masked"]
        assert cfg_auth["has_fred_api_key"] is True

        # 局部只更新 FRED Key 不得误清代理
        r_partial = await client.put(
            "/api/v1/global-macro/network-config",
            json={"fred_api_key": "newfredkey987654"},
        )
        assert r_partial.status_code == 200
        assert r_partial.json()["has_proxy"] is True
        assert r_partial.json()["has_fred_api_key"] is True

        # 显式清空代理不得误清 FRED Key
        r_clear = await client.put("/api/v1/global-macro/network-config", json={"proxy_url": ""})
        assert r_clear.status_code == 200
        assert r_clear.json()["has_proxy"] is False
        assert r_clear.json()["has_fred_api_key"] is True

        # 3. 独立 7 节点全球宏观 AI 投委会 SSE 流（纯确定性量化模式）
        r_sse = await client.post(
            "/api/v1/global-macro/ic-debate/stream",
            json={"focus_question": "美元流动性对美股与港A股的影响", "use_llm": False},
        )
        assert r_sse.status_code == 200
        events = [
            json.loads(line[5:].strip())
            for line in r_sse.text.splitlines()
            if line.startswith("data:") and line[5:].strip()
        ]
        agent_roles = {e["role_id"] for e in events if e.get("type") == "agent_report"}
        assert agent_roles == {
            "liquidity_strategist",
            "rates_strategist",
            "cycle_credit_strategist",
            "flows_equity_strategist",
            "macro_bull",
            "macro_bear",
            "global_cio",
        }
        assert any(e.get("type") == "done" and e.get("verdict") for e in events)

    for tool_name in ("macro_catalog", "global_macro_calendar", "global_macro_cot"):
        res = await c.tool_registry.execute(tool_name, {})
        assert res.ok and res.data
    assert "macro_history" in {t["name"] for t in c.mcp_server.list_tools()}
    assert (await c.mcp_server.call_tool("macro_history", {"series_id": "US_10Y", "limit": 10}))["sample_count"] == 10


def test_fedwatch_zq_calendar_stripping_exact() -> None:
    """校验 CBOT 30D 联邦基金期货日历天数拆解公式与历史已知 FOMC 会议定价一致。"""
    # 示例：31 天月份，第 18 天 FOMC 议息（前 18 天按 4.50%，后 13 天若 100% 降息 25bp 至 4.25%），
    # 理论月均利率 = (18*4.50 + 13*4.25)/31 = 4.395161% -> 期货价格 = 95.604839
    expected_avg = (18 * 4.50 + 13 * 4.25) / 31.0
    res = strip_fed_funds_futures_meeting_probs(
        pre_meeting_rate=4.50,
        meeting_date=date(2026, 3, 18),
        futures_price=100.0 - expected_avg,
    )
    assert res["implied_rate"] == pytest.approx(4.25, abs=0.002)
    assert res["delta_bp"] == pytest.approx(-25.0, abs=0.2)
    assert res["prob_cut_25bp"] == pytest.approx(100.0, abs=0.5)
    assert res["prob_hold"] == pytest.approx(0.0, abs=0.5)

    # 50% 概率降息 25bp（后 13 天隐含 4.375%）
    half_avg = (18 * 4.50 + 13 * 4.375) / 31.0
    res_half = strip_fed_funds_futures_meeting_probs(
        pre_meeting_rate=4.50,
        meeting_date=date(2026, 3, 18),
        futures_price=100.0 - half_avg,
    )
    assert res_half["prob_cut_25bp"] == pytest.approx(50.0, abs=0.5)
    assert res_half["prob_hold"] == pytest.approx(50.0, abs=0.5)


async def test_phase2_cot_fedwatch_open_rai_oecd_imf_and_alerts(
    macro_container: AppContainer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全面验证 Phase 2：FedWatch 再定价、Open-RAI、OECD CLI、IMF WEO、BIS 债务、COT、日元套息及新增 3 项预警。"""
    c = macro_container
    rows = _build_seed_rows()
    today = date(2026, 12, 18)

    # 1. 构造 45 天短端美债曲线（T-30D/T-7D 利率平缓，最新一天急升 45bp 触发鹰派再定价预警） + 13 只 ETF & VIX 日线
    etf_bases = {
        "SPY": 650.0, "QQQ": 600.0, "IWM": 250.0, "VGK": 80.0, "EWJ": 85.0,
        "EEM": 55.0, "FXI": 30.0, "KWEB": 22.0, "TLT": 85.0, "HYG": 78.0,
        "LQD": 105.0, "GLD": 310.0, "UUP": 29.5,
    }
    for i in range(45):
        d = (today - timedelta(days=44 - i)).isoformat()
        # 末日短端美债急升，制造 >25bp 的 7D 鹰派再定价
        jump = 0.55 if i >= 42 else 0.0
        rows.append(make_series_row("US_1M", d, 4.25 + jump * 0.1, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_2M", d, 4.22 + jump * 0.3, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_3M", d, 4.18 + jump * 0.5, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_4M", d, 4.14 + jump * 0.7, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_6M", d, 4.08 + jump * 0.9, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_1Y", d, 3.95 + jump * 1.1, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_2Y", d, 3.90 + jump * 1.2, release_date=d, source="us_treasury_yc"))
        rows.append(make_series_row("US_EFFR", d, 4.30, release_date=d, source="nyfed"))

        # 构造风险资产末段急跌 + 避险 TLT/GLD 急涨 + VIX 飙升 -> 触发 Open-RAI <= -1.5 极度恐慌
        risk_shock = -0.14 if i >= 41 else (i * 0.002)
        safe_shock = 0.10 if i >= 41 else (-i * 0.0005)
        for sym, base_px in etf_bases.items():
            if sym in ("TLT", "GLD", "LQD", "UUP"):
                px = base_px * (1.0 + safe_shock)
            elif sym in ("EEM", "IWM", "HYG", "KWEB", "FXI"):
                px = base_px * (1.0 + risk_shock * 1.35)
            else:
                px = base_px * (1.0 + risk_shock)
            rows.append(make_series_row(f"ETF_{sym}", d, round(px, 3), release_date=d, source="sina_us_etf"))
        rows.append(make_series_row("GLOBAL_VIX", d, 32.0 if i >= 41 else 15.0 + (i % 3) * 0.4, release_date=d, source="cboe_vix"))

    # 2. OECD CLI + IMF WEO + BIS GLI/CGAP/DSR + G5 CBTA
    for m_idx in range(6):
        ym = f"2026-{m_idx + 6:02d}-01"
        rows.append(make_series_row("OECD_CLI_US", ym, 100.5 + m_idx * 0.1, release_date=ym, source="oecd_sdmx"))
        rows.append(make_series_row("OECD_CLI_CN", ym, 98.8 + m_idx * 0.2, release_date=ym, source="oecd_sdmx"))
    for yr, gdp_us, gdp_cn in ((2026, 2.2, 4.6), (2027, 2.1, 4.4), (2028, 2.0, 4.2)):
        dt_y = f"{yr}-12-31"
        rows.append(make_series_row("IMF_GDP_US", dt_y, gdp_us, release_date=dt_y, source="imf_weo"))
        rows.append(make_series_row("IMF_GDP_CN", dt_y, gdp_cn, release_date=dt_y, source="imf_weo"))
        rows.append(make_series_row("IMF_CPI_US", dt_y, 2.4, release_date=dt_y, source="imf_weo"))
        rows.append(make_series_row("IMF_DEBT_US", dt_y, 126.5, release_date=dt_y, source="imf_weo"))
    rows.append(make_series_row("BIS_GLI_USD_NONUS", "2026-06-30", 13450.0, release_date="2026-06-30", source="bis_gli"))
    rows.append(make_series_row("BIS_CGAP_US", "2026-06-30", -2.4, release_date="2026-06-30", source="bis_cgap"))
    rows.append(make_series_row("BIS_DSR_US", "2026-06-30", 15.2, release_date="2026-06-30", source="bis_dsr"))
    rows.append(make_series_row("JP_BOJ_ASSETS", "2026-10-01", 626.2, release_date="2026-10-01", source="bis_cbta"))
    rows.append(make_series_row("CN_PBOC_ASSETS", "2026-09-01", 7532.3, release_date="2026-09-01", source="bis_cbta"))

    c.lake.upsert_global_macro_series(rows)

    # 3. 写入 CFTC COT 周度持仓（构造日元空头极端拥挤 52W=5% + 黄金多头极端拥挤 52W=95%）
    cot_written = c.lake.upsert_cftc_cot_weekly([
        {
            "report_type": "tff",
            "market_code": "097741",
            "report_date": "2026-12-16",
            "market_name": "日元 JPY",
            "asset_class": "fx",
            "open_interest": 320000.0,
            "asset_mgr_net": 25000.0,
            "lev_funds_net": -115000.0,
            "dealer_net": 80000.0,
            "managed_money_net": None,
            "net_chg_1w": -12000.0,
            "cot_pctile_52w": 5.0,
            "cot_zscore_156w": -2.15,
            "source": "cftc_zip",
        },
        {
            "report_type": "disagg",
            "market_code": "088691",
            "report_date": "2026-12-16",
            "market_name": "COMEX 黄金",
            "asset_class": "commodity",
            "open_interest": 510000.0,
            "asset_mgr_net": -240000.0,
            "lev_funds_net": None,
            "dealer_net": -35000.0,
            "managed_money_net": 215000.0,
            "net_chg_1w": 18500.0,
            "cot_pctile_52w": 95.0,
            "cot_zscore_156w": 1.95,
            "source": "cftc_zip",
        },
    ])
    assert cot_written == 2

    # 自举 FedWatch 三期快照并验证落库
    short_map = c.lake.get_global_macro_series_batch(
        ["US_1M", "US_2M", "US_3M", "US_4M", "US_6M", "US_1Y", "US_2Y", "US_EFFR", "CB_RATE_US"], 90
    )
    rp_rows = build_fed_rate_path_snapshots(short_map)
    assert len(rp_rows) >= 16
    assert c.lake.upsert_global_rate_path_snapshots(rp_rows) >= 16

    # 注入高危日元急升锚点，配合 COT 极端日元空头与高 VIX 触发日元套息平仓警报
    async def _carry_stress_anchors() -> list[dict[str, Any]]:
        return [
            {"code": "DINIW", "name": "美元指数 DXY", "category": "美元核心", "region": "US", "price": 105.0, "pct_chg": -0.2, "source": "stub"},
            {"code": "fx_susdjpy", "name": "美元/日元 USD/JPY", "category": "套息锚", "region": "JP", "price": 159.50, "pct_chg": -1.35, "source": "stub"},
        ]

    monkeypatch.setattr(c.global_macro_engine._domestic, "fetch_live_cross_asset_anchors", _carry_stress_anchors)
    await c.cache.delete("global_macro:overview_v1")

    ov = await c.global_macro_engine.get_overview(include_live_anchors=True, auto_bootstrap=False)
    # 校验 FedWatch
    fw = ov["rates"]["fedwatch"]
    assert fw["available"] is True
    assert len(fw["meetings"]) >= 6
    assert fw["repricing_7d_bp"] is not None and fw["repricing_7d_bp"] >= 25.0

    # 校验 Open-RAI
    rai = ov["cycle_risk"]["open_rai"]
    assert rai["available"] is True
    assert rai["score"] <= -1.5
    assert len(rai["components"]) >= 6

    # 校验 OECD CLI / IMF WEO / BIS 债务 / BIS 离岸美元
    assert ov["cycle_risk"]["oecd_cli"]["available"] is True
    assert ov["cycle_risk"]["imf_weo"]["available"] is True
    assert len(ov["cycle_risk"]["bis_debt_radar"]) >= 1
    assert ov["liquidity"]["bis_cross_border_usd"]["available"] is True

    # 校验 COT 与日元套息脆弱度
    fp = ov["flows_positioning"]
    assert fp["cot_available"] is True
    assert len(fp["cot_positioning"]) == 2
    jpy_row = next(x for x in fp["cot_positioning"] if x["market_code"] == "097741")
    assert jpy_row["crowding_tag"] == "极端拥挤空头"
    assert jpy_row["divergence_flag"] is True
    assert fp["yen_carry_fragility"]["score"] >= 75.0
    assert len(fp["global_etf_flows"]) == 13
    assert len(fp["cross_asset_ratios"]) == 5

    # 校验 3 项新增 Phase 2 黑天鹅警报全部触发
    alert_types = {a["rule_type"] for a in ov["black_swan_alerts"]}
    assert {
        "macro_yen_carry_unwind",
        "macro_fedwatch_repricing",
        "macro_open_rai_extreme",
    }.issubset(alert_types)

    # 校验新增 REST 钻取接口 /cot、/cot/{market_code} 与 /fedwatch
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
        r_cot = await client.get("/api/v1/global-macro/cot")
        assert r_cot.status_code == 200
        assert len(r_cot.json()["items"]) == 2

        r_cot_hist = await client.get("/api/v1/global-macro/cot/097741")
        assert r_cot_hist.status_code == 200
        assert r_cot_hist.json()["count"] == 1

        r_fw = await client.get("/api/v1/global-macro/fedwatch")
        assert r_fw.status_code == 200
        assert r_fw.json()["fedwatch"]["available"] is True


async def test_phase3_ic_archive_plugin_and_etf_macro_resonance(
    macro_container: AppContainer,
) -> None:
    """验证 Phase 3：AI 投委会研报归档 CRUD、全球宏观策略师个股插件与全天候 ETF 宏观象限共振。"""
    import importlib.util

    from app.core.plugin_manager import PluginCategory, PluginManager

    c = macro_container
    c.lake.upsert_global_macro_series(_build_seed_rows())

    # 1. 验证 AI 投委会流式辩论自动归档及列表/详情/删除接口闭环
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
        r_sse = await client.post(
            "/api/v1/global-macro/ic-debate/stream",
            json={"focus_question": "Phase 3 归档校验议题", "use_llm": False},
        )
        assert r_sse.status_code == 200
        events = [
            json.loads(line[5:].strip())
            for line in r_sse.text.splitlines()
            if line.startswith("data:") and line[5:].strip()
        ]
        done_evt = next(e for e in events if e.get("type") == "done")
        report_id = done_evt["report_id"]
        assert isinstance(report_id, int) and report_id > 0

        r_list = await client.get("/api/v1/global-macro/ic-debate/reports")
        assert r_list.status_code == 200
        assert r_list.json()["count"] >= 1
        assert any(item["id"] == report_id and item["focus_question"] == "Phase 3 归档校验议题" for item in r_list.json()["items"])

        r_detail = await client.get(f"/api/v1/global-macro/ic-debate/reports/{report_id}")
        assert r_detail.status_code == 200
        detail = r_detail.json()
        assert len(detail["nodes"]) == 7
        assert "综合定性" in detail["report_md"]

        r_del = await client.delete(f"/api/v1/global-macro/ic-debate/reports/{report_id}")
        assert r_del.status_code == 200
        assert r_del.json()["deleted_id"] == report_id

        r_404 = await client.get(f"/api/v1/global-macro/ic-debate/reports/{report_id}")
        assert r_404.status_code == 404

    # 2. 验证官方内置插件 plugins/agents/global_macro_strategist.py 自动加载与确定性行业传导逻辑
    repo_root = Path(__file__).resolve().parents[2]
    pm = PluginManager()
    loaded = pm.discover_external_plugins(repo_root / "plugins")
    assert loaded >= 14
    agent_ids = {d.plugin_id for d in pm.list_by_category(PluginCategory.AGENT)}
    assert "ext_global_macro_strategist" in agent_ids

    gm_agent = next(
        d.instance for d in pm.list_by_category(PluginCategory.AGENT) if d.plugin_id == "ext_global_macro_strategist"
    )
    sample_dossier = {
        "symbol": "688981.SH",
        "name": "中芯国际",
        "theme": "半导体芯片",
        "price": 92.5,
        "global_macro": {
            "available": True,
            "cycle_quadrant": "stagflation",
            "cycle_quadrant_label": "滞胀警戒（增长放缓 · 通胀顽固）",
            "liquidity_regime": "neutral",
            "liquidity_signal": "全球流动性存量震荡",
            "dollar_smile_zone": "right_exceptionalism",
            "dollar_smile_label": "微笑右侧 · 美国例外论强美元",
            "real_10y_tips": 2.84,
            "open_rai_score": -0.10,
            "yen_carry_score": 54.0,
            "black_swan_alerts": [{"severity": "P1", "title": "折现率高位预警", "metric": "TIPS 2.84%"}],
        },
    }
    tech_md = gm_agent.deterministic_report(sample_dossier)
    assert "折现率逆风承压" in tech_md
    assert "2.84%" in tech_md

    gold_dossier = {**sample_dossier, "symbol": "518880.SH", "name": "黄金ETF", "theme": "贵金属"}
    gold_md = gm_agent.deterministic_report(gold_dossier)
    assert "宏观顺风占优" in gold_md

    # 3. 验证全天候 ETF 轮动插件宏观象限 Top-Down 映射逻辑
    etf_mod_path = repo_root / "plugins" / "tools" / "etf_rotation_plugin.py"
    spec = importlib.util.spec_from_file_location("etf_rotation_plugin_test", etf_mod_path)
    assert spec and spec.loader
    etf_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(etf_mod)

    fit_gold, badge_gold, _ = etf_mod.classify_etf_macro_alignment(
        symbol="518880.SH", asset_class="避险商品", quadrant_code="stagflation", real_10y_tips=2.84, dollar_smile_zone="right_exceptionalism"
    )
    assert fit_gold == "tailwind" and "首选" in badge_gold

    fit_ndx, badge_ndx, _ = etf_mod.classify_etf_macro_alignment(
        symbol="513100.SH", asset_class="跨境全球", quadrant_code="stagflation", real_10y_tips=2.84, dollar_smile_zone="right_exceptionalism"
    )
    assert fit_ndx == "headwind" and "TIPS" in badge_ndx

    fit_semi_goldi, _, _ = etf_mod.classify_etf_macro_alignment(
        symbol="512480.SH", asset_class="成长主线", quadrant_code="goldilocks", real_10y_tips=1.40, dollar_smile_zone="bottom_recovery"
    )
    assert fit_semi_goldi == "tailwind"


async def test_audit_regressions_cot_dollar_smile_auth_and_global_alerts(
    macro_container: AppContainer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回归验证：COT 增量历史合并、无实时锚点美元微笑误报修复、GLOBAL 规则管理、IC 鉴权与 HTTP 池隔离。"""
    import io
    import zipfile
    from types import SimpleNamespace

    from app.core.http import GlobalMacroHttpPool, global_macro_http_pool
    from app.providers.macro.phase2_official_provider import Phase2OfficialMacroProvider

    c = macro_container
    c.lake.upsert_global_macro_series(_build_seed_rows())

    # 1. CFTC COT 增量同步传入历史后，52W 百分位与 156W Z-Score 保持完整滚动计算
    cur_year = date.today().year
    existing_history: list[dict[str, Any]] = []
    base_d = date(cur_year - 2, 1, 2)
    for w in range(60):
        rd = (base_d + timedelta(weeks=w)).isoformat()
        existing_history.append(
            {
                "report_type": "tff",
                "market_code": "097741",
                "report_date": rd,
                "market_name": "日元 JPY",
                "asset_class": "fx",
                "open_interest": 300000.0,
                "asset_mgr_net": 10000.0,
                "lev_funds_net": float(-50000 + w * 1000),
                "dealer_net": 40000.0,
                "managed_money_net": None,
                "source": "cftc_zip",
            }
        )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        csv_body = (
            "CFTC_Contract_Market_Code,Report_Date_as_YYYY-MM-DD,Open_Interest_All,"
            "Asset_Mgr_Positions_Long_All,Asset_Mgr_Positions_Short_All,"
            "Lev_Money_Positions_Long_All,Lev_Money_Positions_Short_All,"
            "Dealer_Positions_Long_All,Dealer_Positions_Short_All\n"
            f"097741,{cur_year}-12-15,310000,50000,30000,10000,140000,90000,20000\n"
        )
        zf.writestr("FinFutYY.txt", csv_body)
    zip_bytes = buf.getvalue()

    async def _fake_get(url: str, **_kw: Any) -> tuple[Any, str]:
        if "fut_fin_txt" in url:
            return SimpleNamespace(content=zip_bytes), "direct"
        raise RuntimeError("skip disagg in unit test")

    monkeypatch.setattr(global_macro_http_pool, "get", _fake_get)
    p2 = Phase2OfficialMacroProvider()
    cot_rows, _ = await p2.fetch_cftc_cot_weekly(incremental=True, existing_history=existing_history)
    latest_jpy = [r for r in cot_rows if r["market_code"] == "097741" and r["report_date"] == f"{cur_year}-12-15"]
    assert len(latest_jpy) == 1
    assert latest_jpy[0]["cot_pctile_52w"] is not None
    assert latest_jpy[0]["cot_pctile_52w"] <= 5.0
    assert latest_jpy[0]["cot_zscore_156w"] is not None
    assert latest_jpy[0]["cot_zscore_156w"] < -1.5

    # 2. include_live_anchors=False 时，USD_BROAD_INDEX(120 区间下行)不得按 DXY 103.5 阈值误判强美元
    await c.cache.delete("global_macro:overview_v1")
    ov_no_live = await c.global_macro_engine.get_overview(include_live_anchors=False, auto_bootstrap=False)
    assert ov_no_live["cycle_risk"]["dollar_smile"]["zone"] == "bottom_recovery"

    # 3. GLOBAL 预警规则支持 upsert、get_status 展示，且内置规则 delete 时仅禁用不硬删
    up_rule = await c.automation_engine.upsert_alert_rule(
        rule_type="macro_vix_stress",
        symbol="GLOBAL",
        threshold=28.0,
        enabled=True,
        cooldown_minutes=60,
    )
    assert up_rule["symbol"] == "GLOBAL"
    assert up_rule["threshold"] == pytest.approx(28.0)

    status = await c.automation_engine.get_status()
    assert any(
        r["symbol"] == "GLOBAL" and r["rule_type"] == "macro_vix_stress"
        for r in status["structural_alert_rules"]
    )

    deleted_ok = await c.automation_engine.delete_alert_rule(int(up_rule["id"]))
    assert deleted_ok is True
    status_after = await c.automation_engine.get_status()
    matched_after = [r for r in status_after["structural_alert_rules"] if r["id"] == up_rule["id"]]
    assert len(matched_after) == 1
    assert matched_after[0]["enabled"] is False

    # 4. /api/v1/global-macro/ic-debate 受 external_api_key 鉴权保护，且详情返回 created_at
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
        r_sse = await client.post(
            "/api/v1/global-macro/ic-debate/stream",
            json={"focus_question": "鉴权与时间字段校验", "use_llm": False},
        )
        assert r_sse.status_code == 200
        done_evt = next(
            json.loads(line[5:].strip())
            for line in r_sse.text.splitlines()
            if line.startswith("data:") and json.loads(line[5:].strip()).get("type") == "done"
        )
        rid = done_evt["report_id"]
        r_det = await client.get(f"/api/v1/global-macro/ic-debate/reports/{rid}")
        assert r_det.status_code == 200
        assert r_det.json().get("created_at")

        # 个人投委会报告要求独立的交互授权。
        import app.main as main_mod

        auth_settings = c.settings.model_copy(update={
            "external_api_key": "release-test-secret", "ui_key": "test-interactive",
        })
        monkeypatch.setattr("app.operations.actions.get_settings", lambda: auth_settings)
        monkeypatch.setattr(main_mod, "get_settings", lambda: auth_settings)
        auth_app = create_app()
        async with AsyncClient(transport=ASGITransport(app=auth_app), base_url="http://test") as auth_client:
            r_unauth = await auth_client.get("/api/v1/global-macro/ic-debate/reports")
            assert r_unauth.status_code == 401
            r_auth = await auth_client.get(
                "/api/v1/global-macro/ic-debate/reports",
                headers={"X-API-Key": "release-test-secret"},
            )
            assert r_auth.status_code == 403
            interactive = await auth_client.get(
                "/api/v1/global-macro/ic-debate/reports",
                headers={
                    "X-API-Key": "release-test-secret", "Origin": "http://test",
                    "X-AP-UI-Key": "test-interactive", "X-AP-Session": "a" * 48,
                },
            )
            assert interactive.status_code == 200

    # 5. GlobalMacroHttpPool 独立 loop_id 与 explicit 清空不再回退 .env
    import app.core.http as http_mod

    monkeypatch.setattr(http_mod, "get_settings", lambda: SimpleNamespace(global_macro_proxy="http://127.0.0.1:9999"))
    pool = GlobalMacroHttpPool()
    assert pool.proxy_url == "http://127.0.0.1:9999"
    pool.configure("", explicit=True)
    assert pool.proxy_url == ""
    assert pool._direct_loop_id is None and pool._proxy_loop_id is None
