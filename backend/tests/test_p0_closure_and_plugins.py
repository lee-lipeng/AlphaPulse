"""Route A (P0) 缺陷闭环与插件生态完整性自动化测试套件。

覆盖范围：
1. 组合回测引擎精准度升级：真实横截面 RPS、相对沪深300超额、无未来函数估值/资金流对齐、分板块涨跌停、Python 策略插件回测；
2. 插件生态闭环：官方内置插件发现（KAMA / RSRS / 财报审计官 / 低阻波段策略）、`plugin_indicators` 元信息产出、插件热重载与启停状态保留；
3. 免密个股基本面：动态报告期生成、东财 F10 财报解析器、无扶摇 Key 场景下自动走东财 F10 + DuckDB 估值兜底；
4. AI 研报闭环：结构化裁决提取、`PluginCategory.AGENT` 并发接入辩论、`T+3/T+5/T+10` 前复权自动回填与引擎胜率校准统计。
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from execution_fixtures import seed_synthetic_raw

from app.ai.agents import (
    MultiAgentResearchService,
    classify_verdict_stance,
    extract_structured_verdict,
)
from app.ai.gateway import LLMGatewayService
from app.ai.llm_config import LLMConfigManager
from app.core.crypto import SecretCipher
from app.core.http import shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.etf_national import NationalEtfEngine
from app.engines.market_sync import MarketSyncService
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.screener import ScreenerEngine
from app.engines.short_term import ShortTermEngine
from app.engines.technical import TechnicalEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import BaseDataProvider, DailyBar, DataCapability, QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport
from app.strategies.base import BaseStrategy
from app.tools.facade import (
    parse_eastmoney_zyzb_financials,
    query_stock_fundamentals,
    recent_quarterly_report_periods,
)

REPO_PLUGINS_DIR = Path(__file__).resolve().parents[2] / "plugins"


def _gen_trade_dates(start: date, count: int) -> list[date]:
    out: list[date] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _seed_bars(
    lake: MarketDataLake,
    symbol: str,
    dates: list[date],
    start_px: float,
    drift: float,
    *,
    is_index: bool = False,
    adj_split_idx: int | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    px = start_px
    for i, d in enumerate(dates):
        wave = math.sin(i * 0.22) * 0.008
        prev = px
        px = max(2.0, px * (1.0 + drift + wave))
        adj = 1.0
        raw_mult = 1.0
        if adj_split_idx is not None and i >= adj_split_idx:
            # 模拟第 adj_split_idx 日发生 10 送 10 除权：原始价减半、复权因子翻倍
            adj = 2.0
            raw_mult = 0.5
        rows.append(
            {
                "symbol": symbol,
                "trade_date": d,
                "open": round(px * 0.997 * raw_mult, 3),
                "high": round(px * 1.015 * raw_mult, 3),
                "low": round(px * 0.985 * raw_mult, 3),
                "close": round(px * raw_mult, 3),
                "volume": 1_200_000.0 + (i % 5) * 100_000.0,
                "amount": round(px * 1_200_000.0, 2),
                "pct_chg": round((px / prev - 1.0) * 100.0, 2) if i > 0 else 0.0,
                "turnover_rate": 3.5,
                "adj_factor": adj,
            }
        )
    if not is_index:
        seed_synthetic_raw(lake, rows)
    lake.upsert_daily_bars(rows, is_index=is_index)
    return rows


class _StaticTestProvider(BaseDataProvider):
    provider_id = "static_p0"
    display_name = "Static P0 Provider"
    priority = 1
    capabilities = {DataCapability.SPOT_QUOTE, DataCapability.DAILY_BAR}

    def __init__(self, quotes: dict[str, QuoteSnapshot]) -> None:
        self._quotes = quotes

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        out: list[QuoteSnapshot] = []
        for s in symbols:
            if s in self._quotes:
                out.append(self._quotes[s])
            else:
                out.append(
                    QuoteSnapshot(
                        symbol=s,
                        name=s,
                        price=100.0,
                        prev_close=99.0,
                        open=99.5,
                        high=101.0,
                        low=98.8,
                        pct_chg=1.01,
                        volume=500_000.0,
                        amount=50_000_000.0,
                        turnover_rate=2.0,
                        source="static_p0",
                    )
                )
        return out

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        _ = (symbol, start_date, end_date, is_index, adjust)
        return []


class _AlwaysBuyLeaderPlugin(BaseStrategy):
    strategy_id = "ext_test_leader_bt"
    name = "测试插件回测策略"
    category = "插件扩展"
    description = "当 RPS20 >= 60 且相对大盘 20 日超额 > 0 且估值 PE <= 25 且 5 日主力净流入 > 300 万时买入"

    def evaluate(self, snapshot: dict[str, Any]) -> tuple[bool, float, list[str]]:
        pe = snapshot.get("pe_ttm")
        ok = (
            float(snapshot.get("rps20") or 0.0) >= 60.0
            and float(snapshot.get("rs_excess_20d") or -99.0) > 0.0
            and pe is not None
            and 0.0 < float(pe) <= 25.0
            and float(snapshot.get("main_net_5d_wan") or 0.0) >= 300.0
        )
        return (True, 90.0, ["真RPS+真超额+估值+资金"]) if ok else (False, 0.0, [])


@pytest.mark.asyncio
async def test_backtest_cross_sectional_rps_valuation_flow_and_plugin_strategy(
    tmp_path: Path,
) -> None:
    """验证组合回测已真实对齐横截面 RPS、相对基准超额、估值/资金流历史、分板块涨跌停及 Python 策略插件。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    await db.initialize()
    cache = MemoryTTLCache()
    pm = PluginManager()

    try:
        dates = _gen_trade_dates(date(2026, 1, 5), 140)
        # 沪深 300 温和上涨（开大盘闸门）
        _seed_bars(lake, "000300.SH", dates, 3800.0, drift=0.0012, is_index=True)
        # 强领涨股（创业板 300750.SZ，验证双创 20% 涨跌停不误杀）+ 滞涨对照股
        _seed_bars(lake, "300750.SZ", dates, 150.0, drift=0.0045)
        _seed_bars(lake, "600519.SH", dates, 1600.0, drift=0.0005)
        _seed_bars(lake, "000001.SZ", dates, 12.0, drift=-0.001)

        # 写入真实历史估值快照与主力资金流（仅覆盖前两个标的，验证零未来函数按日查表）
        val_rows = []
        flow_rows = []
        for d in dates:
            val_rows.append(
                {
                    "symbol": "300750.SZ",
                    "trade_date": d,
                    "close": 160.0,
                    "pe_ttm": 18.5,
                    "pb": 2.1,
                    "total_mv": 8000e8,
                    "circ_mv": 7200e8,
                    "turnover_rate": 3.5,
                    "is_st": False,
                }
            )
            val_rows.append(
                {
                    "symbol": "600519.SH",
                    "trade_date": d,
                    "close": 1650.0,
                    "pe_ttm": 20.0,
                    "pb": 2.2,
                    "total_mv": 20000e8,
                    "circ_mv": 20000e8,
                    "turnover_rate": 0.6,
                    "is_st": False,
                }
            )
            flow_rows.append(
                {
                    "symbol": "300750.SZ",
                    "trade_date": d,
                    "name": "宁德时代",
                    "pct_chg": 1.2,
                    "main_net": 25_000_000.0,  # 单日 +2500 万 -> 5日累计 +12500 万
                    "main_net_ratio": 4.8,
                }
            )
        lake.upsert_valuation_snapshots(val_rows)
        lake.upsert_capital_flows(flow_rows)

        # 注册测试 Python 策略插件
        strat = _AlwaysBuyLeaderPlugin()
        pm.register(
            PluginDescriptor(
                plugin_id=strat.strategy_id,
                name=strat.name,
                category=PluginCategory.STRATEGY,
                version="1.0.0",
                builtin=False,
                description=strat.description,
                instance=strat,
            )
        )

        router = DataRouter(pm)
        sync = MarketSyncService(router, lake, db)
        tech = TechnicalEngine(pm)
        screener = ScreenerEngine(router, lake, db, sync, tech, pm, cache)
        bt = PortfolioBacktestEngine(lake, screener)

        # 1. 验证 Python 策略插件可直接回测，且同时依赖真 RPS + 真超额 + 历史 PE + 5日主力资金
        res_plugin = await bt.run_backtest(
            strategy_id="ext_test_leader_bt",
            custom_dsl=None,
            days=60,
            max_positions=3,
            max_hold_days=5,
            use_market_gate=True,
        )
        assert res_plugin["status"] == "ok"
        assert res_plugin["strategy_source"] == "plugin"
        assert res_plugin["params"]["cross_sectional_rps"] is True
        assert res_plugin["params"]["board_aware_limits"] is True
        assert res_plugin["params"]["valuation_covered_symbols"] >= 2
        assert res_plugin["params"]["capital_flow_covered_symbols"] >= 1
        assert res_plugin["summary"]["total_trades"] >= 1
        assert all(t["symbol"] == "300750.SZ" for t in res_plugin["trades"])

        # 2. 验证原本因 pe_ttm/pb 恒为空而失效的 builtin_value_low_pe 现已产生有效交易
        res_val = await bt.run_backtest(
            strategy_id="builtin_value_low_pe",
            custom_dsl=None,
            days=60,
            max_positions=3,
            max_hold_days=5,
            use_market_gate=True,
        )
        assert res_val["status"] == "ok"
        assert res_val["summary"]["total_trades"] >= 1
    finally:
        await shared_http_pool.close()
        await db.close()
        lake.close()


def test_official_plugins_discovery_indicator_meta_and_hot_reload(tmp_path: Path) -> None:
    """验证官方插件自动发现、KAMA/RSRS 元信息与序列产出、以及插件热重载保留启停状态。"""
    pm = PluginManager()
    loaded = pm.discover_external_plugins(REPO_PLUGINS_DIR)
    assert loaded >= 4

    ind_ids = {d.plugin_id for d in pm.list_by_category(PluginCategory.INDICATOR)}
    agent_ids = {d.plugin_id for d in pm.list_by_category(PluginCategory.AGENT)}
    strat_ids = {d.plugin_id for d in pm.list_by_category(PluginCategory.STRATEGY)}
    assert {"kama", "rsrs"}.issubset(ind_ids)
    assert "ext_fundamental_auditor" in agent_ids
    assert "ext_shrink_pullback_low_risk" in strat_ids

    # TechnicalEngine 应输出 plugin_indicators 元信息与对应 ext_* 序列
    dates = _gen_trade_dates(date(2026, 2, 1), 110)
    rows = [
        {
            "trade_date": d.isoformat(),
            "open": 20.0 + i * 0.08,
            "high": 20.6 + i * 0.08 + math.sin(i * 0.3) * 0.4,
            "low": 19.5 + i * 0.08 - math.cos(i * 0.3) * 0.3,
            "close": 20.2 + i * 0.08 + math.sin(i * 0.2) * 0.2,
            "volume": 900_000.0,
            "amount": 18_000_000.0,
            "turnover_rate": 2.5,
        }
        for i, d in enumerate(dates)
    ]
    tech = TechnicalEngine(pm)
    res = tech.analyze(pl.DataFrame(rows), symbol="600519.SH", name="测试股")

    meta_map = {m["plugin_id"]: m for m in res["plugin_indicators"]}
    assert "kama" in meta_map and meta_map["kama"]["overlay"] is True
    assert "rsrs" in meta_map and meta_map["rsrs"]["overlay"] is False
    assert any(v is not None for v in res["indicators"]["ext_kama_kama"])
    assert any(v is not None for v in res["indicators"]["ext_rsrs_rsrs_mod"])

    # 验证热重载保留用户禁用状态
    assert pm.set_enabled(PluginCategory.INDICATOR, "kama", False) is True
    reload_stats = pm.reload_external_plugins(REPO_PLUGINS_DIR)
    assert reload_stats["loaded"] >= 4
    kama_desc = pm.get(PluginCategory.INDICATOR, "kama")
    assert kama_desc is not None and kama_desc.enabled is False

    # 验证临时目录新增/删除插件热重载
    (tmp_path / "indicators").mkdir(parents=True)
    plugin_file = tmp_path / "indicators" / "dyn_test.py"
    plugin_file.write_text(
        "from app.core.plugin_manager import PluginCategory, PluginDescriptor\n"
        "from app.engines.technical import BaseIndicator\n"
        "class DynInd(BaseIndicator):\n"
        "    indicator_id = 'dyn_test'\n"
        "    name = '动态测试指标'\n"
        "    overlay = False\n"
        "    def compute(self, df): return {'val': [1.0] * len(df)}\n"
        "def register(m):\n"
        "    m.register(PluginDescriptor(plugin_id='dyn_test', name='动态测试指标', category=PluginCategory.INDICATOR, builtin=False, instance=DynInd()))\n",
        encoding="utf-8",
    )
    import hashlib
    assert PluginManager().discover_external_plugins(tmp_path) == 0
    pm2 = PluginManager((hashlib.sha256(plugin_file.read_text("utf8").encode()).hexdigest(),))
    assert pm2.reload_external_plugins(tmp_path)["loaded"] == 1
    assert pm2.get(PluginCategory.INDICATOR, "dyn_test") is not None
    plugin_file.unlink()
    assert pm2.reload_external_plugins(tmp_path)["loaded"] == 0
    assert pm2.get(PluginCategory.INDICATOR, "dyn_test") is None


def test_bundled_plugins_fallback_and_user_override(tmp_path: Path) -> None:
    """验证独立 wheel 安装态：用户空插件目录自动回退加载随包 13 个官方插件，且用户同名文件可无冲突覆写。"""
    user_plugins_dir = tmp_path / "user_plugins"
    user_plugins_dir.mkdir(parents=True)

    pm = PluginManager()
    loaded = pm.discover_external_plugins(user_plugins_dir, fallback_roots=(REPO_PLUGINS_DIR,))
    assert loaded == 14
    assert pm.get(PluginCategory.NOTIFIER, "telegram") is not None
    assert pm.get(PluginCategory.TOOL, "evaluate_factor_ic") is not None
    assert pm.get(PluginCategory.INDICATOR, "kama") is not None
    assert pm.get(PluginCategory.AGENT, "ext_global_macro_strategist") is not None

    # 用户在自己的 plugins 目录放入同名文件覆盖内置官方插件，并新增自定义插件
    (user_plugins_dir / "indicators").mkdir(parents=True)
    (user_plugins_dir / "indicators" / "kama_indicator.py").write_text(
        "from app.core.plugin_manager import PluginCategory, PluginDescriptor\n"
        "from app.engines.technical import BaseIndicator\n"
        "class CustomKama(BaseIndicator):\n"
        "    indicator_id = 'kama'\n"
        "    name = '自定义覆写KAMA'\n"
        "    overlay = True\n"
        "    def compute(self, df): return {'kama': [1.0] * len(df)}\n"
        "def register(m):\n"
        "    m.register(PluginDescriptor(plugin_id='kama', name='自定义覆写KAMA', version='9.9.9', category=PluginCategory.INDICATOR, builtin=False, instance=CustomKama()))\n",
        encoding="utf-8",
    )
    (user_plugins_dir / "indicators" / "extra_custom.py").write_text(
        "from app.core.plugin_manager import PluginCategory, PluginDescriptor\n"
        "from app.engines.technical import BaseIndicator\n"
        "class ExtraInd(BaseIndicator):\n"
        "    indicator_id = 'extra_custom'\n"
        "    name = '额外用户指标'\n"
        "    overlay = False\n"
        "    def compute(self, df): return {'v': [0.0] * len(df)}\n"
        "def register(m):\n"
        "    m.register(PluginDescriptor(plugin_id='extra_custom', name='额外用户指标', category=PluginCategory.INDICATOR, builtin=False, instance=ExtraInd()))\n",
        encoding="utf-8",
    )

    assert pm.set_enabled(PluginCategory.NOTIFIER, "telegram", False) is True
    import hashlib
    pm.trusted_hashes = frozenset(hashlib.sha256(f.read_text("utf8").encode()).hexdigest()
                                 for f in user_plugins_dir.glob("*/*.py"))
    stats = pm.reload_external_plugins(user_plugins_dir, fallback_roots=(REPO_PLUGINS_DIR,))
    assert stats["loaded"] == 15
    assert stats["load_errors"] == []
    kama_desc = pm.get(PluginCategory.INDICATOR, "kama")
    assert kama_desc is not None and kama_desc.version == "9.9.9"
    assert pm.get(PluginCategory.INDICATOR, "extra_custom") is not None
    tg_desc = pm.get(PluginCategory.NOTIFIER, "telegram")
    assert tg_desc is not None and tg_desc.enabled is False


@pytest.mark.asyncio
async def test_fundamentals_dynamic_periods_and_free_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证动态报告期算法、东财 F10 财报解析器以及零配置免密兜底查询。"""
    periods = recent_quarterly_report_periods(date(2027, 2, 10), count=5)
    assert periods == ["2027-1", "2026-4", "2026-3", "2026-2", "2026-1"]

    parsed = parse_eastmoney_zyzb_financials(
        {
            "REPORT_DATE_NAME": "2026三季报",
            "ROEJQ": 23.456,
            "XSMLL": 91.2,
            "XSJLL": 51.8,
            "TOTALOPERATEREVETZ": 14.2,
            "PARENTNETPROFITTZ": 13.8,
            "KCFJCXSYJLRTZ": 13.5,
            "ZCFZL": 17.6,
            "EPSJB": 52.31,
            "MGJYXJJE": 45.12,
        }
    )
    assert parsed["report_period"] == "2026三季报"
    assert parsed["roe"] == 23.46
    assert parsed["revenue_yoy"] == 14.2
    assert parsed["debt_to_asset"] == 17.6

    # 构造无扶摇 Key 容器，验证自动走东财 F10 + DuckDB 估值兜底
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    lake.upsert_valuation_snapshots(
        [
            {
                "symbol": "600519.SH",
                "trade_date": date(2026, 11, 27),
                "close": 1600.0,
                "pe_ttm": 22.8,
                "pb": 7.6,
                "total_mv": 19500e8,
                "circ_mv": 19500e8,
                "turnover_rate": 0.4,
                "is_st": False,
            }
        ]
    )
    cache = MemoryTTLCache()
    pm = PluginManager()
    router = DataRouter(pm)

    class _FakeContainer:
        def __init__(self) -> None:
            self.lake = lake
            self.cache = cache
            self.data_router = router
            self.fuyao_mcp = None
            self.db = None

    async def _fake_em_f10(_norm: Any) -> dict[str, Any]:
        return parsed

    monkeypatch.setattr("app.tools.facade._fetch_eastmoney_f10_financials", _fake_em_f10)
    try:
        res = await query_stock_fundamentals(_FakeContainer(), "600519.SH")  # type: ignore[arg-type]
        assert res["is_equity"] is True
        assert res["financials_source"] == "eastmoney_f10"
        assert res["financials"]["roe"] == 23.46
        assert res["valuation"]["pe_ttm"] == 22.8
        assert res["valuation"]["total_mv_yi"] == 19500.0
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_agent_plugin_structured_verdict_and_tn_backfill_calibration(
    tmp_path: Path,
) -> None:
    """验证结构化裁决提取、AGENT 插件并发接入、除权对齐 T+3/5/10 回填与胜率校准统计。"""
    # 1. 结构化裁决标签提取与文本清洗
    raw_md = (
        '<!-- VERDICT: {"verdict": "右侧强势低吸", "stance": "bullish", "confidence": 82} -->\n'
        "### 综合定性\n看好主升延续。\n"
    )
    clean_md, meta = extract_structured_verdict(raw_md, fallback_verdict="中性震荡")
    assert "VERDICT:" not in clean_md
    assert meta["verdict"] == "右侧强势低吸"
    assert meta["stance"] == "bullish"
    assert meta["confidence"] == 82
    assert classify_verdict_stance("高危破位回避") == "avoid"

    # 2. 端到端测试 AGENT 插件接入 + T+3/5/10 前复权除权对齐回填 + 校准面板
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'app.db'}")
    await db.initialize()
    cache = MemoryTTLCache()
    pm = PluginManager()
    pm.discover_external_plugins(REPO_PLUGINS_DIR)

    dates = _gen_trade_dates(date(2026, 3, 2), 90)
    # 第 75 天模拟 10 送 10 除权，检验前复权回填不因除权产生 -50% 假暴跌
    _seed_bars(lake, "600519.SH", dates, 1500.0, drift=0.012, adj_split_idx=75)
    _seed_bars(lake, "000300.SH", dates, 3800.0, drift=0.001, is_index=True)

    prov = _StaticTestProvider(
        {
            "600519.SH": QuoteSnapshot(
                symbol="600519.SH",
                name="贵州茅台",
                price=1800.0,
                prev_close=1780.0,
                open=1785.0,
                high=1810.0,
                low=1778.0,
                pct_chg=1.12,
                volume=300_000.0,
                amount=540_000_000.0,
                turnover_rate=0.4,
                pe_ttm=22.5,
                pb=7.2,
                total_mv=22000e8,
                source="static_p0",
            )
        }
    )
    pm.register(
        PluginDescriptor(
            plugin_id="static_p0",
            name="Static",
            category=PluginCategory.PROVIDER,
            builtin=True,
            instance=prov,
        )
    )

    try:
        cipher = SecretCipher(tmp_path / ".secret.key")
        notifier = NotifierDispatcher(pm, db, cipher)
        router = DataRouter(pm)
        sync = MarketSyncService(router, lake, db)
        tech = TechnicalEngine(pm)
        st = ShortTermEngine(router, lake, db, cache, notifier)
        trend = TrendAndSidesEngine(router, lake, sync, tech, cache)
        etf = NationalEtfEngine(router, lake, sync, cache, db=db)
        news = NewsCatalystEngine(router, db, cache)
        screener = ScreenerEngine(router, lake, db, sync, tech, pm, cache)
        llm_gw = LLMGatewayService(LLMConfigManager(tmp_path / "llm.json", cipher))

        async def _fake_fund(_sym: str) -> dict[str, Any]:
            return {
                "symbol": "600519.SH",
                "is_equity": True,
                "valuation": {"pe_ttm": 22.5, "pb_mrq": 7.2, "total_mv_yi": 22000.0},
                "financials": {"report_period": "2026三季报", "roe": 24.5, "revenue_yoy": 14.0, "net_profit_yoy": 13.5},
            }

        svc = MultiAgentResearchService(
            llm_gw,
            st,
            trend,
            etf,
            news,
            screener,
            db=db,
            router=router,
            plugin_manager=pm,
            lake=lake,
            fundamentals_fetcher=_fake_fund,
        )

        # 运行多智能体辩论（极速模式）：应包含 4 内置分析师 + 2 官方专家插件(财报审计官 + 全球宏观策略师) + Bull + Bear + Chief = 9 节点
        events = [e async for e in svc.stream_multi_agent_debate("600519.SH", use_llm=False)]
        dossier_evt = next(e for e in events if e.get("type") == "dossier")
        assert dossier_evt["total_nodes"] == 9
        report_evts = [e for e in events if e.get("type") == "agent_report"]
        assert len(report_evts) == 9
        plugin_evt = next(e for e in report_evts if e["role_id"] == "ext_fundamental_auditor")
        assert plugin_evt["plugin"] is True
        assert "ROE 24.5%" in plugin_evt["content"]

        # 写入两条历史交易日归档研报（一条跨越除权日第 72 天看多，一条回避），验证 T+3/5/10 精确回填与校准统计
        rep_date = dates[71].isoformat()
        async with db.session() as sess:
            sess.add(
                AiResearchReport(
                    symbol="600519.SH",
                    name="贵州茅台",
                    trade_date=rep_date,
                    base_price=2000.0,
                    verdict="右侧强势主升",
                    engine_mode="llm",
                    dossier_json='{"stance": "bullish", "confidence": 85}',
                    report_md="test bull",
                    created_at=datetime.now(UTC) - timedelta(days=20),
                )
            )
            sess.add(
                AiResearchReport(
                    symbol="600519.SH",
                    name="贵州茅台",
                    trade_date=rep_date,
                    base_price=2000.0,
                    verdict="高危破位回避",
                    engine_mode="quant",
                    dossier_json='{"stance": "avoid", "confidence": 70}',
                    report_md="test avoid",
                    created_at=datetime.now(UTC) - timedelta(days=19),
                )
            )

        bf = await svc.backfill_research_report_returns()
        assert bf["updated"] >= 2

        reports = await svc.list_research_reports(symbol="600519.SH", limit=10)
        hist_bull = next(r for r in reports if r["verdict"] == "右侧强势主升")
        # 跨越第 75 天 10 送 10 除权日，因为采用前复权对齐，T+5 应为正收益而非 -48% 假暴跌
        assert hist_bull["ret_t3"] is not None and hist_bull["ret_t3"] > -5.0
        assert hist_bull["ret_t5"] is not None and hist_bull["ret_t5"] > 0.0
        assert hist_bull["ret_t10"] is not None and hist_bull["ret_t10"] > 0.0
        assert hist_bull["confidence"] == 85

        calib = await svc.get_research_calibration_stats()
        assert calib["evaluated_t5"] >= 2
        assert calib["bullish_hit_rate_t5"] == 100.0
        assert any(b["engine"] == "llm" for b in calib["by_engine"])
    finally:
        await shared_http_pool.close()
        await db.close()
        lake.close()
