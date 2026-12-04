"""P2 阶段（品种生态补齐与无摩擦易用性）回归验证测试。

覆盖核心能力：
1. 券商 CSV/TSV（含 GB18030 Base64 与前置摘要行）解析导入、幂等去重、初始止损 R-Multiple 与 Playbook 归因；
2. 通达信 .ebk / 同花顺 / 自由文本自选股批量导入与三格式导出往返一致性（含可转债代码识别）；
3. 全天候 ETF 动量轮动（斜率×R² + RSRS + 跨境溢价）与可转债四维雷达（双低/强赎/下修/T+0）官方插件；
4. 缠论结构官方指标插件（K线包含处理→顶底分型→笔→中枢上下轨）与 TechnicalEngine 主图叠加集成。
"""

from __future__ import annotations

import base64
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.api.v1.watchlist import format_watchlist_export, parse_watchlist_import_text
from app.core.http import shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginManager
from app.engines.portfolio_analytics import (
    PortfolioAnalyticsEngine,
    decode_uploaded_text,
    parse_broker_executions_csv,
)
from app.engines.technical import TechnicalEngine
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import WatchlistItem

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGINS_DIR = REPO_ROOT / "plugins"


class _StubRisk:
    async def get_total_capital(self) -> float:
        return 500_000.0


@pytest.mark.asyncio
async def test_broker_csv_import_and_r_multiple_playbook(tmp_path: Path) -> None:
    """验证券商 GBK CSV 解析、幂等去重、R-Multiple 真实计算与 Playbook 归因。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'p2_portfolio.db'}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "p2_lake.duckdb", tmp_path / "parquet")

    # 写入一段真实日线以便 MAE/MFE 与净值重演运行
    d0 = date(2026, 1, 5)
    rows: list[dict[str, Any]] = []
    prices = [10.0, 10.2, 9.7, 10.6, 11.4, 12.2, 12.0, 12.6, 12.8, 13.0]
    for i, px in enumerate(prices):
        td = (d0 + timedelta(days=i)).isoformat()
        rows.append(
            {
                "symbol": "600519.SH",
                "trade_date": td,
                "open": px * 0.99,
                "high": px * 1.03,
                "low": px * 0.97,
                "close": px,
                "volume": 100000.0,
                "amount": px * 100000.0,
                "turnover_rate": 1.2,
                "pct_chg": 0.0,
                "adjust_type": "qfq",
            }
        )
    lake.upsert_daily_bars(rows)

    try:
        # 模拟国内券商 GB18030 导出的交割单（含前置说明行 + 银证转账噪音行 + 止损列）
        csv_text = (
            "客户名称：测试账户\t资金账号：888888\n"
            "成交日期\t证券代码\t证券名称\t买卖标志\t成交均价\t成交数量\t手续费\t印花税\t初始止损\t策略标签\n"
            "20260105\t600519\t贵州茅台\t证券买入\t10.00\t1000\t5.00\t0\t9.50\tVCP收缩\n"
            "20260106\t\t\t银证转账\t0\t0\t0\t0\t\t\n"
            "20260110\t600519\t贵州茅台\t证券卖出\t12.00\t1000\t5.00\t6.00\t\tVCP收缩\n"
        )
        gbk_b64 = base64.b64encode(csv_text.encode("gb18030")).decode("ascii")
        decoded = decode_uploaded_text(content_base64=gbk_b64)
        parsed = parse_broker_executions_csv(decoded)
        assert len(parsed["records"]) == 2
        assert parsed["skipped_non_trade"] == 1
        assert parsed["records"][0]["stop_loss"] == 9.5

        engine = PortfolioAnalyticsEngine(db=db, lake=lake, risk_engine=_StubRisk())
        res1 = await engine.import_executions_from_csv(content_base64=gbk_b64, sync_position=False)
        assert res1["imported"] == 2
        assert res1["skipped_duplicates"] == 0

        # 再次导入相同文件应被幂等去重拦截
        res2 = await engine.import_executions_from_csv(content_base64=gbk_b64, sync_position=False)
        assert res2["imported"] == 0
        assert res2["skipped_duplicates"] == 2

        # 再录入一笔亏损止损单检验 Profit Factor 与平均 R 倍数
        await engine.record_execution(
            symbol="600519.SH",
            side="buy",
            price=12.0,
            shares=1000,
            trade_date="2026-01-12",
            strategy_tag="右侧突破",
            stop_loss=11.0,
            sync_position=False,
        )
        await engine.record_execution(
            symbol="600519.SH",
            side="sell",
            price=11.5,
            shares=1000,
            trade_date="2026-01-14",
            strategy_tag="右侧突破",
            sync_position=False,
        )

        analytics = await engine.get_performance_analytics(window_days=180)
        summary = analytics["summary"]
        assert summary["closed_trades"] == 2
        assert summary["r_sample_count"] == 2
        assert summary["avg_r_multiple"] is not None and summary["avg_r_multiple"] > 1.0
        assert summary["profit_factor"] is not None and summary["profit_factor"] > 2.0

        playbooks = {r["label"]: r for r in analytics["strategy_attribution"]}
        assert "VCP收缩" in playbooks and playbooks["VCP收缩"]["avg_r_multiple"] > 3.0
        assert "右侧突破" in playbooks and playbooks["右侧突破"]["avg_r_multiple"] < 0.0

        exported_csv = await engine.export_executions_csv()
        assert "初始止损" in exported_csv and "600519.SH" in exported_csv
    finally:
        lake.close()
        await db.close()
        await shared_http_pool.close()


def test_watchlist_ebk_ths_import_and_export() -> None:
    """验证通达信 .ebk 7位编码、同花顺 6位代码、可转债与自由文本导入及三格式导出。"""
    raw = """
    1600519
    0300750
    2832566
    1113050
    推荐关注 000001 和 sz123118 以及 510300.SH，日期 20260315 不应误识别
    1600519
    """
    syms = parse_watchlist_import_text(raw)
    assert syms == [
        "600519.SH",
        "300750.SZ",
        "832566.BJ",
        "113050.SH",
        "000001.SZ",
        "123118.SZ",
        "510300.SH",
    ]

    mock_items = [
        WatchlistItem(symbol="600519.SH", name="贵州茅台", group_name="核心观察", note=""),
        WatchlistItem(symbol="300750.SZ", name="宁德时代", group_name="核心观察", note=""),
        WatchlistItem(symbol="832566.BJ", name="北证样本", group_name="核心观察", note=""),
    ]
    ebk_txt, _, ebk_name = format_watchlist_export(mock_items, "ebk")
    assert ebk_name.endswith(".ebk")
    assert "1600519" in ebk_txt and "0300750" in ebk_txt and "2832566" in ebk_txt
    assert parse_watchlist_import_text(ebk_txt) == ["600519.SH", "300750.SZ", "832566.BJ"]

    ths_txt, _, _ = format_watchlist_export(mock_items, "ths")
    assert "600519" in ths_txt and "300750" in ths_txt

    csv_txt, _, _ = format_watchlist_export(mock_items, "csv")
    assert "贵州茅台" in csv_txt and "600519.SH" in csv_txt


def test_etf_rotation_and_convertible_bond_plugins() -> None:
    """验证全天候 ETF 动量轮动与可转债雷达官方插件加载及纯量化计算逻辑。"""
    pm = PluginManager()
    loaded = pm.discover_external_plugins(PLUGINS_DIR)
    assert loaded >= 9

    etf_desc = pm.get(PluginCategory.TOOL, "get_etf_momentum_rotation")
    cb_desc = pm.get(PluginCategory.TOOL, "get_convertible_bond_radar")
    assert etf_desc is not None and etf_desc.category == PluginCategory.TOOL
    assert cb_desc is not None and cb_desc.category == PluginCategory.TOOL

    import sys

    etf_mod = sys.modules[etf_desc.instance.__class__.__module__]
    cb_mod = sys.modules[cb_desc.instance.__class__.__module__]

    # 1. 平滑上升 ETF 动量分应显著高于下跌 ETF，且 R² 接近 1.0
    smooth_up = [1.0 * (1.005 ** i) for i in range(40)]
    smooth_down = [2.0 * (0.994 ** i) for i in range(40)]
    m_up = etf_mod.compute_etf_momentum_metrics(smooth_up, lookback=25)
    m_dn = etf_mod.compute_etf_momentum_metrics(smooth_down, lookback=25)
    assert m_up["available"] is True and m_up["r2"] > 0.98
    assert m_up["momentum_score"] > 50.0 and m_up["timing_state"] == "强势可配"
    assert m_dn["momentum_score"] < 0.0 and m_dn["timing_state"] == "趋势走弱"
    assert etf_mod.classify_etf_premium_risk(6.2) == "高溢价警惕"
    assert etf_mod.classify_etf_premium_risk(None) == "净值待披露"

    # 2. 可转债双低、强赎红灯、下修博弈与高弹性 T+0 解析
    sample_rows = [
        {
            "SECURITY_CODE": "113050",
            "SECURITY_NAME_ABBR": "南银转债",
            "CURRENT_BOND_PRICE": 112.5,
            "CONVERT_VALUE": 103.0,
            "TRANSFER_PREMIUM_RATIO": 9.22,
            "CONVERT_STOCK_CODE": "601009",
            "SECURITY_SHORT_NAME": "南京银行",
            "CONVERT_STOCK_PRICE": 10.5,
            "TRANSFER_PRICE": 10.19,
            "ACTUAL_ISSUE_SCALE": 200.0,
            "RATING": "AAA",
            "EXPIRE_DATE": "2027-06-15",
        },
        {
            "SECURITY_CODE": "123118",
            "SECURITY_NAME_ABBR": "妖债强赎",
            "CURRENT_BOND_PRICE": 165.0,
            "CONVERT_VALUE": 136.0,
            "TRANSFER_PREMIUM_RATIO": 21.32,
            "CONVERT_STOCK_CODE": "300750",
            "SECURITY_SHORT_NAME": "宁德时代",
            "RATING": "AA",
            "EXPIRE_DATE": "2028-01-01",
        },
        {
            "SECURITY_CODE": "127080",
            "SECURITY_NAME_ABBR": "低价下修",
            "CURRENT_BOND_PRICE": 106.0,
            "CONVERT_VALUE": 65.0,
            "TRANSFER_PREMIUM_RATIO": 63.08,
            "CONVERT_STOCK_CODE": "000001",
            "SECURITY_SHORT_NAME": "平安银行",
            "RATING": "AA+",
            "EXPIRE_DATE": "2029-05-01",
        },
        {
            "SECURITY_CODE": "110001",
            "SECURITY_NAME_ABBR": "已退市债",
            "CURRENT_BOND_PRICE": 100.0,
            "CONVERT_VALUE": 100.0,
            "TRANSFER_PREMIUM_RATIO": 0.0,
            "DELIST_DATE": "2025-01-01",
        },
    ]
    parsed_cb = cb_mod.parse_convertible_bond_rows(sample_rows, max_double_low=135.0, limit=10)
    assert parsed_cb["available"] is True
    assert parsed_cb["total_bonds"] == 3  # 已退市债自动剔除
    assert parsed_cb["double_low_top"][0]["symbol"] == "113050.SH"
    assert parsed_cb["double_low_top"][0]["double_low"] == pytest.approx(121.72, abs=0.05)
    assert any(x["symbol"] == "123118.SZ" and x["redeem_risk_level"] == "red" for x in parsed_cb["redeem_alerts"])
    assert any(x["symbol"] == "127080.SZ" for x in parsed_cb["downward_revision_watch"])
    assert any(x["symbol"] == "113050.SH" for x in parsed_cb["high_beta_t0"])


def test_chan_structure_indicator_plugin() -> None:
    """验证缠论结构插件（包含处理→分型→笔→中枢 ZG/ZD）与 TechnicalEngine 自动叠加集成。"""
    pm = PluginManager()
    pm.discover_external_plugins(PLUGINS_DIR)

    chan_desc = pm.get(PluginCategory.INDICATOR, "chan")
    assert chan_desc is not None and chan_desc.category == PluginCategory.INDICATOR

    import sys

    chan_mod = sys.modules[chan_desc.instance.__class__.__module__]

    # 构造带包含 K 线与清晰多笔震荡中枢的 60 根 K 线序列
    wave_nodes = [
        (0, 10.0),
        (6, 13.0),   # 顶1
        (13, 10.8),  # 底1
        (20, 13.4),  # 顶2
        (27, 11.2),  # 底2 -> 与前两笔构成 [11.2, 13.0] 中枢
        (34, 13.2),  # 顶3 (中枢延伸)
        (41, 11.0),  # 底3
        (49, 15.0),  # 顶4 (向上突破)
        (56, 13.6),  # 底4 (回踩不破 ZG -> 三买候选)
        (59, 14.4),
    ]
    closes: list[float] = []
    for seg in range(len(wave_nodes) - 1):
        i0, p0 = wave_nodes[seg]
        i1, p1 = wave_nodes[seg + 1]
        for k in range(i0, i1):
            ratio = (k - i0) / max(1, i1 - i0)
            closes.append(round(p0 + (p1 - p0) * ratio, 3))
    closes.append(wave_nodes[-1][1])

    highs = [round(c + 0.25, 3) for c in closes]
    lows = [round(c - 0.25, 3) for c in closes]
    # 故意在索引 3 注入一根完全被索引 2 包含的 K 线检验包含处理
    highs[3] = min(highs[2] - 0.05, highs[3])
    lows[3] = max(lows[2] + 0.05, lows[3])

    chan_res = chan_mod.analyze_chan_structure(highs, lows)
    assert chan_res["merged_count"] < len(closes)
    assert len(chan_res["strokes"]) >= 5
    assert len(chan_res["hubs"]) >= 1
    first_hub = chan_res["hubs"][0]
    assert first_hub.zg > first_hub.zd

    # 通过 TechnicalEngine 端到端计算，校验 plugin_indicators 与序列键自动注入
    d0 = date(2026, 1, 2)
    df = pl.DataFrame(
        {
            "trade_date": [(d0 + timedelta(days=i)).isoformat() for i in range(len(closes))],
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [100_000.0] * len(closes),
            "amount": [c * 100_000.0 for c in closes],
            "turnover_rate": [1.5] * len(closes),
        }
    )
    tech_engine = TechnicalEngine(plugin_mgr=pm)
    out = tech_engine.analyze(df, symbol="600519.SH")
    assert any(p["plugin_id"] == "chan" and p["overlay"] is True for p in out["plugin_indicators"])
    assert "ext_chan_bi" in out["indicators"]
    assert "ext_chan_hub_zg" in out["indicators"]
    assert "ext_chan_hub_zd" in out["indicators"]
    assert any(v is not None for v in out["indicators"]["ext_chan_bi"])
    assert any(v is not None for v in out["indicators"]["ext_chan_hub_zg"])
    etf_tool = pm.get(PluginCategory.TOOL, "get_etf_momentum_rotation").instance
    assert isinstance(etf_tool.summarize({"regime": "测试", "allocation_hint": "OK"}), str)
