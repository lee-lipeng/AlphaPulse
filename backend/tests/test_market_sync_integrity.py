"""行情采集的主备来源、单位、完整性与任务终态。"""

import asyncio
import io
import threading
import zipfile
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import polars as pl
import pytest

from app.engines import auto_sync
from app.engines.global_macro import GlobalMacroEngine
from app.providers.macro import bis, phase2_official_provider
from app.providers.macro.overseas_official_provider import OverseasOfficialMacroProvider
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake


def bulk(flow, text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"WS_{flow}_csv_col.csv", text)
    return buffer.getvalue()


async def test_bis_completes_only_missing_series_and_keeps_frequency(monkeypatch):
    data = bulk(
        "CBPOL",
        (
            "FREQ,REF_AREA,Series,2024-11,2025-01,2025-02,2025-02-01\n"
            "D,US,D:US,,,,999\n"
            "M,US,M:US,888,777,666,\n"
            "M,CN,M:CN,4.2,3.3,3.1,\n"
        ),
    )
    primary = b"FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\nM,US,2025-01,4.5\n"
    http = AsyncMock(
        side_effect=[
            (httpx.Response(200, content=primary), "direct"),
            (httpx.Response(200, content=data), "direct"),
        ]
    )
    monkeypatch.setattr(bis.global_macro_http_pool, "get", http)
    spec = bis.BisDataset("CBPOL", "FREQ REF_AREA", {"M:CN": "CB_RATE_CN", "M:US": "CB_RATE_US"}, 4)
    rows, health = await bis.fetch_bis(spec, "2025-01")
    assert health["ok"] and health["bulk"] and not health["missing_series"]
    assert [(r["series_id"], r["obs_date"], r["value"], r["source"]) for r in rows] == [
        ("CB_RATE_US", "2025-01-01", 4.5, "bis_sdmx"),
        ("CB_RATE_CN", "2025-01-01", 3.3, "bis_bulk"),
        ("CB_RATE_CN", "2025-02-01", 3.1, "bis_bulk"),
    ]


async def test_bis_fallback_checks_units_series_and_quarters(monkeypatch):
    text = (
        "FREQ,CURR_DENOM,BORROWERS_CTY,BORROWERS_SECTOR,LENDERS_SECTOR,L_POS_TYPE,L_INSTR,"
        "UNIT_MEASURE,UNIT_MULT,Series,2025-Q4,2026-Q1\n"
        "Q,USD,3P,N,A,I,B,771,0,Q:USD:3P:N:A:I:B:771,6,7\n"
        "Q,USD,3P,N,A,I,B,USD,6,Q:USD:3P:N:A:I:B:USD,12000000,14778395.787\n"
    )
    http = AsyncMock(
        side_effect=[
            httpx.ReadTimeout("BIS"),
            (httpx.Response(200, content=bulk("GLI", text)), "direct"),
        ]
    )
    monkeypatch.setattr(bis.global_macro_http_pool, "get", http)
    rows, health = await bis.fetch_bis(bis.CREDIT, "2025-01")
    assert health["ok"] and health["bulk"] and health["rows"] == 2
    assert rows[0]["obs_date"] == "2025-12-31"
    assert rows[1]["series_id"] == "BIS_GLI_USD_NONUS" and rows[1]["value"] == 14778.4
    with pytest.raises(ValueError, match="数量级"):
        bis.parse_bis(
            bis.CREDIT, bulk("GLI", text.replace("USD,6,Q", "USD,9,Q")), "2025-01", bulk=True
        )
    with pytest.raises(ValueError, match="维度"):
        bis.parse_bis(
            bis.CREDIT, bulk("GLI", text.replace("Q,USD,3P,N", "Q,USD,3P,P")), "2025-01", bulk=True
        )


async def test_bis_both_sources_down_never_manufacture_values(monkeypatch):
    http = AsyncMock(
        side_effect=[httpx.ReadTimeout("BIS"), (httpx.Response(200, content=b"invalid"), "direct")]
    )
    monkeypatch.setattr(bis.global_macro_http_pool, "get", http)
    rows, health = await bis.fetch_bis(bis.GAP, "2024-01")
    assert not rows and not health["ok"]
    assert set(health["missing_series"]) == set(bis.GAP.series.values())


async def test_fred_validates_series_and_converts_only_requested_data(monkeypatch):
    csv = "observation_date,WALCL\n2020-01-01,1\n2024-02-14,7420000\n2024-02-21,.\n"
    http = AsyncMock(
        side_effect=[
            (httpx.Response(200, text=csv), "direct"),
            (httpx.Response(200, text=csv), "direct"),
        ]
    )
    monkeypatch.setattr(bis.global_macro_http_pool, "get", http)
    provider = OverseasOfficialMacroProvider()
    rows, _ = await provider._fetch_fred_one("WALCL", "US_FED_ASSETS", 0.001, False, "2024-01-01")
    assert len(rows) == 1 and rows[0]["value"] == 7420.0
    assert http.await_args.kwargs["headers"]["User-Agent"].startswith("AlphaPulse/")
    with pytest.raises(ValueError, match="匹配"):
        await provider._fetch_fred_one("WDTGAL", "US_TGA", 0.001, False, "2024-01-01")


async def test_macro_partial_source_health_and_all_failed_retains_previous_data(
    tmp_path, monkeypatch
):
    from app.providers.macro.base import make_series_row

    lake = MarketDataLake(tmp_path / "test.duckdb", tmp_path / "pq")
    lake.initialize()
    try:
        engine = GlobalMacroEngine(lake, None, MemoryTTLCache(), None)
        engine._last_sync_health["overseas"] = {"fred": {"ok": False}}
        rows = [make_series_row("CB_RATE_CN", "2025-01-01", 3.1, source="bis_bulk")]
        monkeypatch.setattr(engine._domestic, "fetch_economic_calendar", AsyncMock(return_value=[]))
        monkeypatch.setattr(
            engine._domestic,
            "sync_all_series",
            AsyncMock(
                side_effect=[
                    (rows, {"source_a": {"ok": True}, "source_b": {"ok": False}}),
                    httpx.ReadTimeout("offline"),
                ]
            ),
        )
        report = await engine.sync_data(scope="domestic")
        assert not report["ok"] and report["unavailable_sources"] == [
            "calendar",
            "domestic.source_b",
        ]
        assert report["written_series_rows"] == 1
        with pytest.raises(RuntimeError, match="保留原有"):
            await engine.sync_data(scope="domestic")
        assert lake.get_global_macro_series("CB_RATE_CN")[0]["value"] == 3.1
    finally:
        lake.close()


async def test_core_index_sync_rejects_partial_and_cached_fallback():
    today = date(2026, 12, 30)
    frame = pl.DataFrame({"trade_date": [today]})
    source = SimpleNamespace(
        sync_settled_indices=AsyncMock(return_value=set()),
        ensure_daily_bars_batch=AsyncMock(return_value=({"000001.SH"}, "batch")),
        ensure_daily_bars=AsyncMock(side_effect=[
            (frame, "local_duckdb_fallback"), (frame, "provider(incomplete)"),
            (pl.DataFrame({"trade_date": [date(2026, 12, 29)]}), "provider"), (frame, "provider"),
        ]),
    )
    engine = auto_sync.AutoLakeSyncService(SimpleNamespace(market_sync=source))
    refreshed = await engine._sync_indices(
        ["000001.SH", "399001.SZ", "000300.SH", "000688.SH", "399006.SZ"], today, 420
    )
    assert refreshed == {"000001.SH", "399006.SZ"}
    assert source.ensure_daily_bars.await_count == 4


async def test_auto_sync_retries_partial_disclosures_without_repeating_every_cycle(monkeypatch, freeze_market_clock):
    today = date(2026, 12, 31)
    coverage = dict.fromkeys(
        ("indices_date", "daily_bars_full_date", "breadth_date", "sentiment_date"), today.isoformat(),
    )
    coverage.update(
        missing_indices=[], daily_bars_target_count=5100, turnover_target_count=5107,
        szse_total_count=2500, szse_missing_total_count=1, block_market_count=3,
    )

    async def invoke(fn):
        return fn()

    sync = AsyncMock(return_value={"turnover_changes": 1})
    lake = SimpleNamespace(run_async=invoke, get_lake_freshness_summary=lambda target: coverage)
    monkeypatch.setattr(auto_sync, "compute_market_breadth_from_lake", lambda *a, **kw: {})
    engine = auto_sync.AutoLakeSyncService(SimpleNamespace(
        lake=lake, universe_engine=SimpleNamespace(persist_eod_snapshot_to_lake=sync), cache=MemoryTTLCache(),
    ))
    monkeypatch.setattr(engine, "_refresh_holiday_calendar", AsyncMock())
    for hour, minute, calls in [(15, 0, 0), (16, 0, 1), (16, 59, 1), (17, 0, 2), (18, 0, 2)]:
        freeze_market_clock(datetime(2026, 12, 31, hour, minute, tzinfo=auto_sync.CN_TZ))
        if hour == 18:
            coverage.update(szse_total_count=2501, szse_missing_total_count=0)
        await engine.run_catchup_cycle(include_aux=False)
        assert sync.await_count == calls
    sync.assert_awaited_with(allow_intraday=False)


async def test_auto_sync_job_returns_terminal_state_and_respects_lock(monkeypatch):
    today = date(2026, 12, 30)
    monkeypatch.setattr(auto_sync, "latest_closed_trading_day", lambda *_: today)
    coverage = dict.fromkeys(
        ("indices_date", "daily_bars_full_date", "breadth_date", "sentiment_date"),
        today.isoformat(),
    )
    coverage["daily_bars_target_count"] = 5100
    coverage["missing_indices"] = []

    async def invoke(fn):
        return fn()

    lake = SimpleNamespace(run_async=invoke, get_lake_freshness_summary=lambda target: coverage)
    engine = auto_sync.AutoLakeSyncService(SimpleNamespace(lake=lake))
    async with engine._lock:
        task = asyncio.create_task(engine.run_catchup_cycle(reason="manual", include_aux=False))
        await asyncio.sleep(0)
        assert not task.done()
    result = await asyncio.wait_for(task, timeout=2)
    assert result["state"] == "up_to_date" and result["all_fresh"]
    assert result["last_reason"] == "manual" and result["last_sync_at"]
    coverage["daily_bars_target_count"] = 0
    assert not (await engine.get_status())["all_fresh"]
    coverage["daily_bars_target_count"] = 5100
    coverage["daily_bars_full_date"] = ""
    assert (await engine.get_status())["state"] == "degraded"


@pytest.mark.parametrize("unrecoverable", [False, True])
async def test_pool_duplicate_count_reverse_sort_and_reject_partial(unrecoverable):
    from app.core.http import MultiHostRotator
    from app.providers.builtin.eastmoney_pools import EastmoneyDirectProviderPoolsMixin

    first = {"n": "原名", "c": "600001", "ltsz": 2e9}
    second = {"n": "其他", "c": "600002"}
    visits = []

    def handle(req):
        if req.url.path == "/getTopicZTPool":
            visits.append(req.url.params["sort"])
            rows = [first, first] if visits[-1] == "fbt:asc" else [second, first]
            return httpx.Response(200, json={"data": {"tc": 2, "pool": rows}})
        if unrecoverable and req.url.path == "/getTopicZBPool":
            return httpx.Response(200, json={"data": {"tc": 1, "pool": []}})
        return httpx.Response(200, json={"data": {"tc": 0, "pool": []}})

    provider = EastmoneyDirectProviderPoolsMixin()
    provider._ex_rotator = MultiHostRotator(["https://test"])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        provider._client = client
        if unrecoverable:
            with pytest.raises(ValueError, match="条数"):
                await provider.fetch_four_pools_fast("20261228", {})
        else:
            rows = (await provider.fetch_four_pools_fast("20261228", {}))["limit_up"]
            assert [item["symbol"] for item in rows] == ["600001.SH", "600002.SH"]
            assert rows[0]["circ_mv_yi"] == 20
        assert visits[0] == "fbt:asc" and visits[-1] == "fbt:desc"


def test_verified_summary_only_counts_final_valid_requested_dates():
    from app.engines.sentiment_reconciler import _verified_summary

    days = [date(2026, 12, d) for d in range(14, 19)]
    rows = [
        {"trade_date": days[0], "source": "official_eod", "limit_up_count": 1},
        {"trade_date": days[1], "source": "lake_ohlcv", "limit_down_count": 3},
        {"trade_date": days[2], "source": "official_eod"},
        {"trade_date": days[3], "source": "live_eod", "limit_up_count": 2},
        {"trade_date": days[4], "source": "live_intraday", "limit_up_count": 1},
    ]
    assert _verified_summary(rows + rows, days[1:]) == (2, "2026-12-17")
    assert _verified_summary(rows, days[-1:]) == (0, "")


async def test_confirmed_history_survives_refresh_and_official_outage(
    operation_database_url,
    tmp_path,
    monkeypatch,
):
    from sqlalchemy import select

    from app.core.calendar import trading_calendar
    from app.engines import sentiment_reconciler as reconciler
    from app.engines.short_term import ShortTermEngine
    from app.storage.db import DatabaseManager
    from app.storage.models import LimitUpDailyRecord

    day = date(2026, 12, 28)
    for method in ("effective_data_trading_day", "today_cn"):
        monkeypatch.setattr(trading_calendar, method, lambda: day)
    monkeypatch.setattr(trading_calendar, "is_post_close_of_day", lambda: True)
    lake = MarketDataLake(tmp_path / "official.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(operation_database_url)
    await db.initialize()
    try:
        bar = dict(
            symbol="000001.SH", trade_date=day, open=10, close=10, low=9, high=11, volume=1000
        )
        assert lake.upsert_daily_bars([bar], is_index=True) == 1
        good = {"symbol": "600001.SH", "name": "当日名称", "continuous_boards": 2}
        bad = {"symbol": "600002.SH", "name": "成分错位"}
        broken = [{"symbol": f"60{i:04}.SH", "name": "炸板"} for i in range(10, 91)]
        fetch = AsyncMock(return_value={"limit_up": [good], "broken": broken})
        router = SimpleNamespace(
            get_provider=lambda _: SimpleNamespace(fetch_four_pools_fast=fetch)
        )
        cache = MemoryTTLCache()
        engine = ShortTermEngine(router, lake, db, cache, None)
        c = SimpleNamespace(
            lake=lake, cache=cache, data_router=router, short_term_engine=engine, db=db
        )
        await engine._persist_today_limit_records([bad], [], [])
        result = await reconciler.reconcile_sentiment_history(c, force=True)
        assert result["reconciled_official"] == result["total_verified"] == 1
        await engine.persist_limit_records_for_date(day.isoformat(), [], [], [])
        restarted = ShortTermEngine(router, lake, db, MemoryTTLCache(), None)
        await restarted._persist_today_limit_records([bad], [], [])
        restarted._persist_and_load_real_sentiment_history(1, "盘面", 3, 0, 0, 3, 0, 0, 0, 10, 1)
        async with db.read_session() as session:
            rows = (await session.scalars(select(LimitUpDailyRecord))).all()
            assert len(rows) == 82
            assert [r.name for r in rows if r.pool_type == "limit_up"] == ["当日名称"]
        fetch.side_effect = ValueError("源失效")
        fallback = dict(lake.get_sentiment_by_date(day), source="lake_ohlcv", limit_up_count=3)
        monkeypatch.setattr(
            reconciler, "_reconstruct_from_lake_ohlcv", lambda *a, **kw: {day: fallback}
        )
        result = await reconciler.reconcile_sentiment_history(c, force=True)
        assert result["reconciled_lake"] == result["reconciled_official"] == 0
        final = lake.get_sentiment_by_date(day)
        assert final["source"] == "official_eod" and final["limit_up_count"] == 1
    finally:
        await db.close()
        lake.close()


@pytest.mark.parametrize("source", ["skipped_intraday", "skipped_pre_market", "unavailable", "tencent"])
async def test_manual_snapshot_only_confirms_settled_valuations(source):
    from fastapi import HTTPException

    from app.api.v1.market import sync_close_snapshot

    result = {"source": source, "synced_bars": 0, "synced_valuations": 0}
    sync = AsyncMock(return_value=result)
    container = SimpleNamespace(universe_engine=SimpleNamespace(persist_eod_snapshot_to_lake=sync))
    with pytest.raises(HTTPException) as raised:
        await sync_close_snapshot(container)
    assert raised.value.status_code == 409
    result.update(source="tencent", synced_valuations=5000)
    with pytest.raises(HTTPException) as missing:
        await sync_close_snapshot(container)
    assert missing.value.status_code == 409
    # 有效日线已入库时允许重复同步，不能只凭估值写入宣告成功。
    result.update(existing_bars=4993)
    assert await sync_close_snapshot(container) == result


def test_overseas_imports_are_queryable_in_the_same_catalog():
    from app.providers.macro.base import MACRO_SERIES_CATALOG
    from app.providers.macro.overseas_official_provider import _FRED_SPECS

    series = {entry[1] for entry in _FRED_SPECS}
    for dataset in (bis.POLICY, bis.ASSETS, bis.CREDIT, bis.GAP, bis.DEBT, bis.EXCHANGE):
        series.update(dataset.series.values())
    assert not series.difference(MACRO_SERIES_CATALOG)
    assert MACRO_SERIES_CATALOG["US_EER_BROAD"].unit == "INDEX"


async def test_cftc_archives_parse_off_event_loop_without_losing_other_years(monkeypatch):
    module = phase2_official_provider
    main_thread = threading.get_ident()
    worker_threads = []
    parse = module._parse_cftc_archive

    def record_thread(kind, payload):
        worker_threads.append(threading.get_ident())
        return parse(kind, payload)

    async def download(url, **kwargs):
        if "fut_fin_txt" in url:
            return SimpleNamespace(content=b"bad zip"), "direct"
        day = url[-8:-4] + "-01-05"
        payload = bulk(
            "COT",
            "\ufeffMarket,CFTC_Contract_Market_Code,Report_Date_as_YYYY-MM-DD,"
            "M_Money_Positions_Long_All,M_Money_Positions_Short_All,"
            "Swap_Positions_Long_All,Swap__Positions_Short_All\n"
            f'"WTI, NYMEX",067651,{day},34,21,6,13\n'
            f"OTHER,000000,{day},10,0,0,0\n",
        )
        return SimpleNamespace(content=payload), "direct"

    monkeypatch.setattr(module, "_parse_cftc_archive", record_thread)
    monkeypatch.setattr(module.global_macro_http_pool, "get", download)
    rows, stats = await module.Phase2OfficialMacroProvider().fetch_cftc_cot_weekly(lookback_years=2)
    assert len(worker_threads) == 4 and main_thread not in worker_threads
    assert stats["markets"] == 1 and stats["rows"] == 2
    assert [row["report_date"] for row in rows] == [
        f"{date.today().year - 1}-01-05", f"{date.today().year}-01-05"
    ]
    assert all(row["managed_money_net"] == 13 and row["dealer_net"] == -7 for row in rows)
