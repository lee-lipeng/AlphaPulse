"""每日股票期权、中金所机构多空持仓与个股衍生品联合分析引擎测试套件。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.container import AppContainer
from app.core.config import Settings
from app.core.symbol import MarketBoard
from app.engines.options_derivatives import (
    analyze_option_chain,
    compute_bs_iv_and_greeks,
    compute_max_pain,
    compute_rolling_beta_corr,
    evaluate_stock_derivatives_fusion,
    map_stock_to_derivatives,
    normalize_broker_name,
    parse_cffex_ccpm_csv,
    parse_em_option_lhb,
    parse_sina_option_quotes,
    parse_sse_daily_stats,
    parse_szse_daily_stats,
)
from app.main import create_app
from app.storage.lake import MarketDataLake


def test_parse_sse_and_szse_daily_stats() -> None:
    td = date(2026, 11, 30)
    sse_raw = [
        {
            "SECURITY_CODE": "510300",
            "SECURITY_ABBR": "沪深300ETF华泰柏瑞",
            "CONTRACT_VOLUME": "188",
            "CALL_VOLUME": "774,985",
            "PUT_VOLUME": "410,949",
            "TOTAL_VOLUME": "1,185,934",
            "CP_RATE": "53.03",
            "LEAVES_CALL_QTY": "606,254",
            "LEAVES_PUT_QTY": "519,901",
            "LEAVES_QTY": "1,126,155",
            "TOTAL_MONEY": "92,786",
        }
    ]
    sse_rows = parse_sse_daily_stats(sse_raw, td)
    assert len(sse_rows) == 1
    assert sse_rows[0]["underlying"] == "510300.SH"
    assert sse_rows[0]["volume_pcr"] == 53.03
    assert sse_rows[0]["oi_pcr"] == pytest.approx(519901 / 606254 * 100.0, rel=1e-3)
    assert sse_rows[0]["total_amount_wan"] == 92786.0

    szse_raw = [
        {
            "bddm": "159915",
            "bdmc": "创业板ETF",
            "cjl": "3,587,201",
            "rccjl": "2,320,569",
            "rpcjl": "1,266,632",
            "rcrpccb": "64.11",
            "wpchyzs": "1,818,538",
            "wpcrchys": "1,108,101",
            "wpcrphys": "710,437",
        }
    ]
    szse_rows = parse_szse_daily_stats(szse_raw, td)
    assert len(szse_rows) == 1
    assert szse_rows[0]["underlying"] == "159915.SZ"
    assert szse_rows[0]["exchange"] == "SZSE"
    assert szse_rows[0]["oi_pcr"] == 64.11
    assert szse_rows[0]["volume_pcr"] == pytest.approx(1266632 / 2320569 * 100.0, rel=1e-3)


def test_parse_cffex_ccpm_csv_merges_contracts() -> None:
    csv_text = "\n".join(
        [
            "交易日,合约,排名,成交量排名,,,持买单量排名,,,持卖单量排名,,",
            ",,,会员简称,成交量,比上一交易日增减,会员简称,持买单量,比上一交易日增减,会员简称,持卖单量,比上一交易日增减",
            "20261130,IF2612,1,中信期货(代客),45000,-1000,国泰君安(代客),27000,-500,中信期货(代客),30000,-2000",
            "20261130,IF2612,2,国泰君安(代客),35000,500,中信期货(代客),21000,1500,国泰君安(代客),18000,1000",
            "20261130,IF2703,1,中信期货(代客),5000,200,中信期货(代客),4000,300,中信期货(代客),6000,-500",
        ]
    )
    rows, contracts = parse_cffex_ccpm_csv(csv_text.encode("gbk"), "IF", date(2026, 11, 30))
    assert contracts == ["IF2612", "IF2703"]
    assert normalize_broker_name("中信期货(代客)") == "中信期货"

    by_broker = {r["broker"]: r for r in rows}
    citic = by_broker["中信期货"]
    assert citic["long_oi"] == 25000.0
    assert citic["long_chg"] == 1800.0
    assert citic["short_oi"] == 36000.0
    assert citic["short_chg"] == -2500.0
    # 净持仓 = 25000 - 36000 = -11000；净变动 = +1800 - (-2500) = +4300（加多+平空）
    assert citic["net_oi"] == -11000.0
    assert citic["net_chg"] == 4300.0

    gtja = by_broker["国泰君安"]
    assert gtja["net_oi"] == 9000.0
    assert gtja["net_chg"] == -1500.0


def test_parse_em_option_lhb() -> None:
    raw = [
        {
            "TRADE_TYPE": "认购持仓量",
            "TRADE_DATE": "2026-11-30 00:00:00",
            "SECURITY_CODE": "510300",
            "MEMBER_NAME_ABBR": "中信证券",
            "MEMBER_RANK": 1,
            "BUY_POSITION": 120000,
            "BUY_POSITION_CHANGE": 5400,
            "NET_BUY_POSITION": 8200,
            "BUY_POSITION_RATIO": 0.1523,
        },
        {
            "TRADE_TYPE": "认沽持仓量",
            "TRADE_DATE": "2026-11-30 00:00:00",
            "SECURITY_CODE": "159919",
            "MEMBER_NAME_ABBR": "国君期货",
            "MEMBER_RANK": 1,
            "SELL_POSITION": 22090,
            "SELL_POSITION_CHANGE": -131,
            "NET_SELL_POSITION": -14513,
            "SELL_POSITION_RATIO": 0.1429,
        },
    ]
    rows = parse_em_option_lhb(raw)
    assert len(rows) == 2
    assert rows[0]["underlying"] == "510300.SH"
    assert rows[0]["qty"] == 120000.0
    assert rows[1]["underlying"] == "159919.SZ"
    assert rows[1]["qty_change"] == -131.0


def test_sina_chain_max_pain_walls_and_gex() -> None:
    # 构造 3 个行权价的对称期权链（3.80 / 4.00 / 4.20），4.00 持仓最重 -> Max Pain 应为 4.00
    def _make_op(
        code: str,
        side_cn: str,
        strike: float,
        price: float,
        oi: float,
        vol: float,
        pct: float,
    ) -> str:
        fields = ["0"] * 50
        fields[1] = str(price)
        fields[2] = str(price)
        fields[3] = str(price)
        fields[5] = str(oi)
        fields[6] = str(pct)
        fields[7] = f"{strike:.4f}"
        fields[8] = str(price)
        fields[37] = f"300ETF{side_cn}12月{int(strike * 1000)}"
        fields[41] = str(vol)
        fields[42] = str(vol * price * 10000)
        fields[43] = "M"
        fields[46] = "2026-12-23"
        fields[47] = "22"
        return f'var hq_str_CON_OP_{code}="{",".join(fields)}";'

    def _make_so(code: str, delta: float, gamma: float, iv: float) -> str:
        fields = ["name", "", "", "", "1000", str(delta), str(gamma), "-0.1", "0.05", str(iv), "0", "0", "sym", "4.0", "0.1", "0.1"]
        return f'var hq_str_CON_SO_{code}="{",".join(fields)}";'

    lines = [
        _make_op("1001", "购", 3.80, 0.25, 20000, 1500, 5.0),
        _make_so("1001", 0.78, 0.45, 0.20),
        _make_op("1002", "沽", 3.80, 0.04, 80000, 2000, -10.0),
        _make_so("1002", -0.22, 0.45, 0.26),
        _make_op("1003", "购", 4.00, 0.11, 50000, 4000, 2.0),
        _make_so("1003", 0.52, 0.85, 0.21),
        _make_op("1004", "沽", 4.00, 0.10, 45000, 3500, -2.0),
        _make_so("1004", -0.48, 0.85, 0.22),
        _make_op("1005", "购", 4.20, 0.03, 95000, 18000, 18.0),
        _make_so("1005", 0.20, 0.40, 0.19),
        _make_op("1006", "沽", 4.20, 0.24, 10000, 800, -8.0),
        _make_so("1006", -0.80, 0.40, 0.24),
    ]
    contracts = parse_sina_option_quotes(
        "\n".join(lines),
        call_codes={"1001", "1003", "1005"},
        put_codes={"1002", "1004", "1006"},
    )
    assert len(contracts) == 6

    analytics = analyze_option_chain(contracts, spot_price=4.01, contract_unit=10_000)
    assert analytics["max_pain"]["max_pain_price"] == 4.0
    assert analytics["call_walls"][0]["strike"] == 4.2
    assert analytics["put_walls"][0]["strike"] == 3.8
    assert analytics["atm_iv_pct"] == pytest.approx(21.5, abs=0.1)
    # 虚值 Put IV(26%) - 虚值 Call IV(19%) = +7%
    assert analytics["iv_skew_pct"] == pytest.approx(7.0, abs=0.1)
    assert analytics["unusual_contracts"][0]["code"] == "1005"

    # 独立校验 compute_max_pain 空列表保护
    empty_mp = compute_max_pain([], spot_price=4.0)
    assert empty_mp["max_pain_price"] is None

    # 验证本地 Black-Scholes-Merton 反解 IV 与 Greeks 补算（模拟深交所缺失 CON_SO 场景）
    bsm = compute_bs_iv_and_greeks(
        spot=2.50, strike=2.50, option_price=0.075, days_left=22, side="call"
    )
    assert bsm["iv_pct"] is not None and 25.0 <= bsm["iv_pct"] <= 38.0
    assert bsm["delta"] is not None and 0.45 <= bsm["delta"] <= 0.60
    assert bsm["gamma"] is not None and bsm["gamma"] > 0.5


def test_mapping_beta_and_fusion_scoring() -> None:
    m_star = map_stock_to_derivatives("688981.SH", MarketBoard.STAR, circ_mv_yi=1200.0)
    assert m_star["anchor_etf"] == "588000.SH"
    assert m_star["match_mode"] == "style_beta_anchor"

    m_etf = map_stock_to_derivatives("510300.SH", MarketBoard.ETF)
    assert m_etf["match_mode"] == "direct_etf_option"
    assert m_etf["cffex_futures"] == "IF"

    # 构造完全同向放大 1.5 倍收益的序列 -> Beta 约 1.5, corr 约 1.0
    stock_s: list[tuple[str, float]] = []
    bench_s: list[tuple[str, float]] = []
    b_px, s_px = 100.0, 100.0
    for i in range(30):
        ret = 0.01 if i % 2 == 0 else -0.006
        b_px *= 1.0 + ret
        s_px *= 1.0 + ret * 1.5
        d_str = f"2026-10-{i + 1:02d}"
        bench_s.append((d_str, b_px))
        stock_s.append((d_str, s_px))
    beta_res = compute_rolling_beta_corr(stock_s, bench_s, window=25)
    assert beta_res["beta"] == pytest.approx(1.5, abs=0.05)
    assert beta_res["correlation"] == pytest.approx(1.0, abs=0.02)

    # 验证多空背离预警（股价大涨 + 中金所机构大幅加空）
    fusion = evaluate_stock_derivatives_fusion(
        margin_latest={
            "rz_net_buy_wan": -3500.0,
            "rz_net_buy_5d_wan": -5000.0,
            "rq_net_sell_shares": 120_000,
            "rz_balance_ratio_pct": 9.2,
        },
        org_lhb_summary={"appearances": 2, "total_net_buy_yi": -1.2},
        anchor_stat={"oi_pcr": 52.0, "volume_pcr": 112.0},
        anchor_chain={"max_pain": {"distance_pct": -5.0}, "net_gex_yi": -1.5},
        cffex_summary={"product": "IM", "top20_net_chg": -3200.0, "citic_net_chg": -1100.0},
        stock_pct_chg=4.2,
    )
    assert fusion["stance"] == "bearish"
    assert fusion["score"] < 35.0
    assert len(fusion["divergence_alerts"]) >= 2


def test_lake_options_tables_roundtrip(tmp_path: Path) -> None:
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        td = date(2026, 11, 30)
        n1 = lake.upsert_option_daily_stats(
            [
                {
                    "underlying": "510300.SH",
                    "trade_date": td,
                    "name": "沪深300ETF(华泰)",
                    "exchange": "SSE",
                    "contract_count": 180,
                    "total_volume": 1_200_000,
                    "call_volume": 750_000,
                    "put_volume": 450_000,
                    "volume_pcr": 60.0,
                    "total_oi": 1_100_000,
                    "call_oi": 600_000,
                    "put_oi": 500_000,
                    "oi_pcr": 83.33,
                    "total_amount_wan": 92000.0,
                    "qvix": 18.6,
                }
            ]
        )
        assert n1 == 1
        d_str, stats = lake.get_option_daily_stats_by_date()
        assert d_str == "2026-11-30"
        assert stats[0]["oi_pcr"] == pytest.approx(83.33)

        # 验证沪深两市更新存在日期差时（深交所已更新次日，上交所仍停留在前一日），仍完整返回全部标的
        lake.upsert_option_daily_stats(
            [
                {
                    "underlying": "159915.SZ",
                    "trade_date": date(2026, 12, 1),
                    "name": "创业板ETF",
                    "exchange": "SZSE",
                    "total_volume": 2_000_000,
                    "call_volume": 1_200_000,
                    "put_volume": 800_000,
                    "volume_pcr": 66.67,
                    "total_oi": 1_500_000,
                    "call_oi": 900_000,
                    "put_oi": 600_000,
                    "oi_pcr": 66.67,
                    "total_amount_wan": 0.0,
                    "qvix": 32.1,
                }
            ]
        )
        d_latest, all_latest = lake.get_option_daily_stats_by_date()
        assert d_latest == "2026-12-01"
        assert {x["underlying"] for x in all_latest} == {"510300.SH", "159915.SZ"}

        n2 = lake.upsert_cffex_inst_positions(
            [
                {
                    "product": "IF",
                    "trade_date": td,
                    "broker": "中信期货",
                    "volume": 50000,
                    "volume_chg": -2000,
                    "long_oi": 25000,
                    "long_chg": 1200,
                    "short_oi": 32000,
                    "short_chg": -1800,
                    "net_oi": -7000,
                    "net_chg": 3000,
                }
            ]
        )
        assert n2 == 1
        c_date, c_rows = lake.get_cffex_inst_positions_by_date("IF")
        assert c_date == "2026-11-30"
        assert c_rows[0]["broker"] == "中信期货"
        hist = lake.get_cffex_net_history("IF", broker="中信期货", limit=10)
        assert len(hist) == 1 and hist[0]["net_chg"] == 3000.0

        n3 = lake.upsert_option_lhb_daily(
            [
                {
                    "underlying": "510300.SH",
                    "trade_date": td,
                    "trade_type": "认购持仓量",
                    "broker": "中信证券",
                    "rank": 1,
                    "qty": 100000,
                    "qty_change": 2000,
                    "net_qty": 5000,
                    "ratio": 0.14,
                }
            ]
        )
        assert n3 == 1
        l_date, l_rows = lake.get_option_lhb_by_date("510300.SH")
        assert l_date == "2026-11-30"
        assert l_rows[0]["broker"] == "中信证券"
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_options_api_and_tools_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        llm_config_path=tmp_path / "llm.json",
    )
    container = AppContainer(settings=settings)
    await container.startup()

    # 注入离线桩数据至数据湖，避免测试访问外网
    td = date(2026, 11, 30)
    container.lake.upsert_option_daily_stats(
        [
            {
                "underlying": "510300.SH",
                "trade_date": td,
                "name": "沪深300ETF(华泰)",
                "exchange": "SSE",
                "total_volume": 1_000_000,
                "call_volume": 600_000,
                "put_volume": 400_000,
                "volume_pcr": 66.67,
                "total_oi": 900_000,
                "call_oi": 500_000,
                "put_oi": 400_000,
                "oi_pcr": 80.0,
                "total_amount_wan": 80000.0,
                "qvix": 19.2,
            }
        ]
    )
    container.lake.upsert_cffex_inst_positions(
        [
            {
                "product": "IF",
                "trade_date": td,
                "broker": "中信期货",
                "volume": 40000,
                "volume_chg": 1000,
                "long_oi": 22000,
                "long_chg": 900,
                "short_oi": 28000,
                "short_chg": -600,
                "net_oi": -6000,
                "net_chg": 1500,
            }
        ]
    )

    async def _noop_hydrate(_var: str) -> None:
        return None

    async def _stub_chain(underlying: str = "510300.SH", expiry_month: str | None = None) -> dict[str, Any]:
        return {
            "as_of": "2026-12-01 15:00:00",
            "data_status": "live",
            "underlying": underlying,
            "name": "沪深300ETF(华泰)",
            "exchange": "SSE",
            "style": "大盘核心资产",
            "spot_price": 4.02,
            "spot_pct_chg": 0.5,
            "expiry_months": ["2026-12", "2027-01"],
            "selected_expiry_month": expiry_month or "2026-12",
            "expiry_date": "2026-12-23",
            "days_left": 22,
            "contract_count": 2,
            "total_call_vol": 10000,
            "total_put_vol": 7000,
            "total_call_oi": 50000,
            "total_put_oi": 40000,
            "volume_pcr": 70.0,
            "oi_pcr": 80.0,
            "max_pain": {"max_pain_price": 4.0, "distance_pct": -0.5, "min_payout_yi": 0.2, "payout_curve": []},
            "call_walls": [{"strike": 4.2, "oi": 30000, "volume": 5000, "distance_pct": 4.48}],
            "put_walls": [{"strike": 3.8, "oi": 25000, "volume": 4000, "distance_pct": -5.47}],
            "atm_iv_pct": 20.5,
            "iv_skew_pct": 3.2,
            "net_gex_yi": 0.85,
            "gex_regime": "正 Gamma（做市商高抛低吸，抑制日内振幅）",
            "gex_note": "test",
            "t_chain": [],
            "unusual_contracts": [],
        }

    async def _stub_qvix() -> dict[str, list[dict[str, Any]]]:
        return {"510300.SH": [{"trade_date": "2026-11-30", "open": 19.0, "high": 19.5, "low": 18.8, "close": 19.2}]}

    async def _stub_quotes(_syms: list[str]) -> tuple[list[Any], str]:
        return [], "stub"

    async def _stub_margin(_sym: str, limit: int = 20) -> list[dict[str, Any]]:
        return [
            {
                "trade_date": "2026-11-30",
                "close": 1500.0,
                "pct_chg": 0.5,
                "rz_balance_yi": 143.8,
                "rz_buy_wan": 70674.0,
                "rz_repay_wan": 43996.0,
                "rz_net_buy_wan": 26677.0,
                "rz_net_buy_3d_wan": 7840.0,
                "rz_net_buy_5d_wan": 12000.0,
                "rz_net_buy_10d_wan": 18000.0,
                "rz_balance_ratio_pct": 0.79,
                "rq_balance_wan": 32717.0,
                "rq_remain_shares": 223250,
                "rq_sell_shares": 3800,
                "rq_repay_shares": 10900,
                "rq_net_sell_shares": -7100,
                "rq_net_sell_5d_shares": 3200,
                "rz_rq_diff_yi": 140.5,
            }
        ]

    async def _stub_org_lhb(_sym: str, limit: int = 12) -> list[dict[str, Any]]:
        return []

    async def _stub_cffex_fetch(_prod: str, _d: date) -> tuple[list[dict[str, Any]], list[str]]:
        return [], []

    async def _stub_ensure_daily_bars(_sym: str, limit: int = 80, **_kw: Any) -> tuple[Any, str]:
        import polars as pl

        return pl.DataFrame(schema={"trade_date": pl.Date, "close": pl.Float64}), "stub"

    monkeypatch.setattr(container.options_engine, "_ensure_minimal_lake_hydrated", _noop_hydrate)
    monkeypatch.setattr(container.options_engine, "get_option_chain", _stub_chain)
    monkeypatch.setattr(container.options_engine, "_fetch_qvix_map", _stub_qvix)
    monkeypatch.setattr(container.options_engine, "_fetch_cffex_ccpm_for_date", _stub_cffex_fetch)
    monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _stub_quotes)
    monkeypatch.setattr(container.market_sync, "ensure_daily_bars", _stub_ensure_daily_bars)
    monkeypatch.setattr(container.options_engine, "_fetch_stock_margin_history", _stub_margin)
    monkeypatch.setattr(container.options_engine, "_fetch_stock_org_lhb_recent", _stub_org_lhb)
    monkeypatch.setattr("app.api.v1.options.get_container", lambda: container)

    try:
        # 1. 验证 AI 工具与页面映射注册
        assert container.tool_registry.list_definitions(category="options")
        assert container.tool_registry.get_definition("options_overview") is not None
        assert container.tool_registry.get_definition("options_cffex_institutions") is not None
        assert container.tool_registry.get_definition("options_stock_derivatives_fusion") is not None

        # 2. 验证 REST API
        app = create_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
            r_ov = await client.get("/api/v1/options/overview?underlying=510300.SH&cffex_var=IF")
            assert r_ov.status_code == 200
            ov = r_ov.json()
            assert ov["market_summary"]["oi_pcr"] == 80.0
            assert ov["cffex_institutions"]["summary"]["citic_net_chg"] == 1500.0

            r_inst = await client.get("/api/v1/options/institutions?product=IF")
            assert r_inst.status_code == 200
            assert r_inst.json()["summary"]["top20_net_chg"] == 1500.0

            r_stock = await client.get("/api/v1/options/stock/600519.SH")
            assert r_stock.status_code == 200
            st = r_stock.json()
            assert st["symbol"] == "600519.SH"
            assert st["stock_margin"]["is_margin_eligible"] is True
            assert st["fusion"]["score"] > 55.0

        # 3. 验证通过工具注册表执行
        tool_res = await container.tool_registry.execute(
            "options_stock_derivatives_fusion", {"symbol": "600519.SH"}
        )
        assert tool_res.ok is True
        assert tool_res.data["symbol"] == "600519.SH"
    finally:
        await container.shutdown()
