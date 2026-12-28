"""宽基 ETF 当日成交量与过去 20 日均量实时对比及爆量排行单元测试。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.core.calendar import MarketSession, trading_calendar
from app.engines.etf_national import BROAD_ETF_CATALOG, NationalEtfEngine
from app.providers.base import DailyBar, QuoteSnapshot
from app.schemas.research import GetNationalEtfOverviewResponse
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake


class _VolumeStubRouter:
    """为 18 只宽基 ETF 注入差异化当日成交量与 25 日历史 K 线，用于验证 20 日均量基线与爆量排序。"""

    def __init__(
        self,
        *,
        today: date,
        today_vol_by_symbol: dict[str, float],
        hist_vol_by_symbol: dict[str, float],
        pct_by_symbol: dict[str, float] | None = None,
        include_today_in_bars: bool = True,
        omit_bar_amount: bool = False,
    ) -> None:
        self._today = today
        self._today_vol = today_vol_by_symbol
        self._hist_vol = hist_vol_by_symbol
        self._pct = pct_by_symbol or {}
        self._include_today = include_today_in_bars
        self._omit_bar_amount = omit_bar_amount

    async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        out: list[QuoteSnapshot] = []
        for sym in symbols:
            vol = self._today_vol.get(sym, 10_000_000.0)
            pct = self._pct.get(sym, 0.5)
            price = 4.0
            out.append(
                QuoteSnapshot(
                    symbol=sym,
                    name=sym,
                    price=price,
                    prev_close=round(price / (1.0 + pct / 100.0), 4),
                    open=price,
                    high=price * 1.01,
                    low=price * 0.99,
                    pct_chg=pct,
                    volume=vol,
                    amount=round(vol * price, 2),
                )
            )
        return out, "stub"

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[list[DailyBar], str]:
        # 生成严格早于 today 的 25 个历史日 K 线：前 5 日故意设置高量噪声，验证只取最近 20 日
        hist_base = self._hist_vol.get(symbol, 10_000_000.0)
        bars: list[DailyBar] = []
        cursor = self._today - timedelta(days=1)
        hist_dates: list[date] = []
        while len(hist_dates) < 25:
            if cursor.weekday() < 5:
                hist_dates.append(cursor)
            cursor -= timedelta(days=1)
        hist_dates.reverse()

        for idx, dt in enumerate(hist_dates):
            # 前 5 日放 9 倍噪声，最后 20 日恒为 hist_base -> 过去 20 日均量应严格等于 hist_base
            vol = hist_base * 9.0 if idx < 5 else hist_base
            bars.append(
                DailyBar(
                    symbol=symbol,
                    trade_date=dt,
                    open=4.0,
                    high=4.05,
                    low=3.95,
                    close=4.0,
                    volume=vol,
                    amount=None if self._omit_bar_amount else round(vol * 4.0, 2),
                    pct_chg=0.2,
                )
            )

        if self._include_today:
            # 故意在日 K 线末尾塞入一条“今日脏大成交量”，验证严格按 trade_date < eff_td_iso 排除今日
            today_bar_vol = hist_base * 50.0
            bars.append(
                DailyBar(
                    symbol=symbol,
                    trade_date=self._today,
                    open=4.0,
                    high=4.05,
                    low=3.95,
                    close=4.0,
                    volume=today_bar_vol,
                    amount=round(today_bar_vol * 4.0, 2),
                    pct_chg=0.5,
                )
            )
        return bars, "stub"


class _VolumeStubMarketSync:
    def __init__(self, router: _VolumeStubRouter) -> None:
        self._router = router

    async def ensure_daily_bars(
        self,
        symbol: str,
        lookback_days: int = 420,
        limit: int = 360,
        adjust: str = "qfq",
        force_refresh: bool = False,
    ) -> tuple[pl.DataFrame, str]:
        bars, src = await self._router.fetch_daily_bars(
            symbol, date(2025, 1, 1), date(2026, 12, 31), False, adjust
        )
        return pl.DataFrame([b.model_dump() for b in bars]).tail(limit), src


def _patch_engine_offline(monkeypatch: pytest.MonkeyPatch, engine: NationalEtfEngine) -> None:
    async def _no_shares(_syms: list[str]) -> dict[str, Any]:
        return {}

    async def _no_iopv(_syms: list[str]) -> dict[str, Any]:
        return {}

    async def _no_holders(_cat: str) -> tuple[list[dict[str, Any]], str]:
        return [], "unavailable"

    async def _no_tail(syms: list[str]) -> dict[str, float]:
        return {s: 1.0 for s in syms}

    monkeypatch.setattr(engine, "_fetch_official_exchange_shares", _no_shares)
    monkeypatch.setattr(engine, "_fetch_live_etf_iopv_map", _no_iopv)
    monkeypatch.setattr(engine, "_load_real_national_holdings", _no_holders)
    monkeypatch.setattr(engine, "_compute_late_session_surge", _no_tail)


@pytest.mark.asyncio
async def test_etf_volume_surge_intraday_projection_and_ranking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证盘中午休（120/240 分钟 = 2x 折算）严格剔除今日后的 20 日均量基线、爆量排序、等级判定与指数级汇总。"""
    today = date(2026, 12, 28)
    monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda now=None: today)
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda now=None: date(2026, 12, 25))
    monkeypatch.setattr(trading_calendar, "elapsed_trading_minutes", lambda now=None: 120)
    monkeypatch.setattr(trading_calendar, "get_session", lambda now=None: MarketSession.LUNCH_BREAK)

    # 设定差异化爆量：折算倍数 = (当日量 * 2) / 20日均量
    # - 510330.SH: 当日 1.6亿 / 均量 1.0亿 -> 实值 1.60x，折算 3.20x（极端爆量，放量上涨）
    # - 588000.SH: 当日 1.1亿 / 均量 1.0亿 -> 实值 1.10x，折算 2.20x（显著爆量，放量下跌）
    # - 510500.SH: 当日 0.75亿 / 均量 1.0亿 -> 实值 0.75x，折算 1.50x（温和放量，放量平盘）
    # - 510050.SH: 当日 0.30亿 / 均量 1.0亿 -> 实值 0.30x，折算 0.60x（明显缩量，缩量回调）
    # - 其余宽基默认: 当日 0.50亿 / 均量 1.0亿 -> 实值 0.50x，折算 1.00x（常态量能）
    hist_vols = {m["symbol"]: 100_000_000.0 for m in BROAD_ETF_CATALOG}
    today_vols = {m["symbol"]: 50_000_000.0 for m in BROAD_ETF_CATALOG}
    today_vols["510330.SH"] = 160_000_000.0
    today_vols["588000.SH"] = 110_000_000.0
    today_vols["510500.SH"] = 75_000_000.0
    today_vols["510050.SH"] = 30_000_000.0

    pcts = {m["symbol"]: 0.0 for m in BROAD_ETF_CATALOG}
    pcts["510330.SH"] = 1.25
    pcts["588000.SH"] = -0.85
    pcts["510500.SH"] = 0.05
    pcts["510050.SH"] = -0.60

    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        router = _VolumeStubRouter(
            today=today,
            today_vol_by_symbol=today_vols,
            hist_vol_by_symbol=hist_vols,
            pct_by_symbol=pcts,
            include_today_in_bars=True,
        )
        engine = NationalEtfEngine(router, lake, _VolumeStubMarketSync(router), MemoryTTLCache())
        _patch_engine_offline(monkeypatch, engine)

        res = await engine.get_overview(focus_symbol="510300.SH")
        # Pydantic 响应模型必须完整保留 volume_analysis，不得静默丢弃
        validated = GetNationalEtfOverviewResponse.model_validate(res)
        va = validated.volume_analysis
        assert va is not None
        assert va["as_of"] == "2026-12-28"
        assert va["elapsed_minutes"] == 120
        assert va["intraday_progress_pct"] == 50.0
        assert va["is_intraday_projected"] is True
        assert va["projection_factor"] == pytest.approx(2.0)

        items = va["items"]
        assert len(items) == len(BROAD_ETF_CATALOG)
        # 严格按 volume_surge_ratio_20d 降序排列且 surge_rank 连续
        ratios = [x["volume_surge_ratio_20d"] for x in items]
        assert ratios == sorted(ratios, reverse=True)
        assert [x["surge_rank"] for x in items] == list(range(1, len(items) + 1))

        # 验证前 3 名与末位（且 20 日均量严格等于 1.0 亿，未被前 5 日 9x 噪声和今日 50x 脏条污染）
        top1 = items[0]
        assert top1["symbol"] == "510330.SH"
        assert top1["avg_volume_20d"] == pytest.approx(100_000_000.0)
        assert top1["volume_baseline_days"] == 20
        assert top1["volume_ratio_actual_20d"] == pytest.approx(1.60)
        assert top1["volume_surge_ratio_20d"] == pytest.approx(3.20)
        assert top1["volume_surge_pct_20d"] == pytest.approx(220.0)
        assert top1["surge_level"] == "极端爆量"
        assert top1["volume_price_signal"] == "放量上涨"

        top2 = items[1]
        assert top2["symbol"] == "588000.SH"
        assert top2["volume_surge_ratio_20d"] == pytest.approx(2.20)
        assert top2["surge_level"] == "显著爆量"
        assert top2["volume_price_signal"] == "放量下跌"

        top3 = items[2]
        assert top3["symbol"] == "510500.SH"
        assert top3["volume_surge_ratio_20d"] == pytest.approx(1.50)
        assert top3["surge_level"] == "温和放量"
        assert top3["volume_price_signal"] == "放量平盘"

        last = items[-1]
        assert last["symbol"] == "510050.SH"
        assert last["volume_surge_ratio_20d"] == pytest.approx(0.60)
        assert last["surge_level"] == "明显缩量"
        assert last["volume_price_signal"] == "缩量回调"

        # 统计摘要计数核对
        vsum = va["summary"]
        assert vsum["extreme_surge_count"] == 1
        assert vsum["significant_surge_count"] == 2
        assert vsum["expand_count"] == 3
        assert vsum["shrink_count"] == 1
        assert vsum["top_surge_symbol"] == "510330.SH"
        assert vsum["top_surge_ratio"] == pytest.approx(3.20)

        # 按跟踪指数合并亦按爆量倍数降序排列（科创50: (2.2+1.0)/2 = 1.60x；沪深300: (3.2+1+1+1)/4 = 1.55x）
        by_idx = va["by_index"]
        idx_ratios = [x["volume_surge_ratio_20d"] for x in by_idx]
        assert idx_ratios == sorted(idx_ratios, reverse=True)
        assert by_idx[0]["index_name"] == "科创50"
        assert by_idx[0]["volume_surge_ratio_20d"] == pytest.approx(1.60)
        assert by_idx[1]["index_name"] == "沪深300"
        assert by_idx[1]["volume_surge_ratio_20d"] == pytest.approx(1.55)
        assert by_idx[-1]["index_name"] == "上证50"
        assert by_idx[-1]["volume_surge_ratio_20d"] == pytest.approx(0.80)
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_etf_volume_surge_post_close_no_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证收盘后（elapsed_minutes=240）不做盘中折算，爆量倍数严格等于当日实际成交量 ÷ 过去 20 日均量。"""
    today = date(2026, 12, 28)
    monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda now=None: today)
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda now=None: today)
    monkeypatch.setattr(trading_calendar, "elapsed_trading_minutes", lambda now=None: 240)
    monkeypatch.setattr(trading_calendar, "get_session", lambda now=None: MarketSession.POST_MARKET)

    hist_vols = {m["symbol"]: 100_000_000.0 for m in BROAD_ETF_CATALOG}
    today_vols = {m["symbol"]: 100_000_000.0 for m in BROAD_ETF_CATALOG}
    today_vols["512100.SH"] = 280_000_000.0

    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        router = _VolumeStubRouter(
            today=today,
            today_vol_by_symbol=today_vols,
            hist_vol_by_symbol=hist_vols,
            include_today_in_bars=False,
        )
        engine = NationalEtfEngine(router, lake, _VolumeStubMarketSync(router), MemoryTTLCache())
        _patch_engine_offline(monkeypatch, engine)

        res = await engine.get_overview(focus_symbol="510300.SH")
        va = res["volume_analysis"]
        assert va["is_intraday_projected"] is False
        assert va["projection_factor"] == pytest.approx(1.0)
        assert va["intraday_progress_pct"] == pytest.approx(100.0)

        top = va["items"][0]
        assert top["symbol"] == "512100.SH"
        assert top["volume"] == pytest.approx(280_000_000.0)
        assert top["projected_volume"] == pytest.approx(280_000_000.0)
        assert top["volume_ratio_actual_20d"] == pytest.approx(2.80)
        assert top["volume_surge_ratio_20d"] == pytest.approx(2.80)
        assert top["surge_level"] == "极端爆量"
    finally:
        lake.close()


@pytest.mark.asyncio
async def test_etf_volume_surge_omitted_hist_amount_returns_null_not_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """当上游日线（如腾讯 fqkline）不含历史成交额时，avg_amount_20d 与额比返回 None 而非误导性 0.00x。"""
    today = date(2026, 12, 28)
    monkeypatch.setattr(trading_calendar, "effective_data_trading_day", lambda now=None: today)
    monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda now=None: date(2026, 12, 25))
    monkeypatch.setattr(trading_calendar, "elapsed_trading_minutes", lambda now=None: 180)
    monkeypatch.setattr(trading_calendar, "get_session", lambda now=None: MarketSession.AFTERNOON)

    hist_vols = {m["symbol"]: 100_000_000.0 for m in BROAD_ETF_CATALOG}
    today_vols = {m["symbol"]: 90_000_000.0 for m in BROAD_ETF_CATALOG}
    today_vols["510310.SH"] = 150_000_000.0

    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    try:
        router = _VolumeStubRouter(
            today=today,
            today_vol_by_symbol=today_vols,
            hist_vol_by_symbol=hist_vols,
            include_today_in_bars=False,
            omit_bar_amount=True,
        )
        engine = NationalEtfEngine(router, lake, _VolumeStubMarketSync(router), MemoryTTLCache())
        _patch_engine_offline(monkeypatch, engine)

        res = await engine.get_overview(focus_symbol="510300.SH")
        va = res["volume_analysis"]
        top = va["items"][0]
        assert top["symbol"] == "510310.SH"
        assert top["volume_surge_ratio_20d"] == pytest.approx(2.00)
        assert top["avg_amount_20d"] is None
        assert top["amount_ratio_actual_20d"] is None
        assert top["amount_surge_ratio_20d"] is None
        assert va["summary"]["total_avg_amount_20d"] is None
        assert va["summary"]["overall_amount_surge_ratio_20d"] is None
        assert va["by_index"][0]["avg_amount_20d"] is None
        assert va["by_index"][0]["amount_surge_ratio_20d"] is None
    finally:
        lake.close()
