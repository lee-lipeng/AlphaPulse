"""盘后成交分项的源端单位、完整性、湖内精度和统一只读契约。"""

import json
from datetime import date, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException

from app.core.calendar import CN_TZ
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol
from app.operations import discover
from app.providers.base import QuoteSnapshot, Turnover, TurnoverRecord, fixed_price_turnover
from app.providers.builtin.close_disclosure import (
    bse_blocks,
    sse_blocks,
    szse_daily,
    szse_disclosure,
)
from app.providers.builtin.sina import SinaQuoteProvider
from app.providers.builtin.tencent import TencentQuoteProvider
from app.providers.turnover import merge_turnovers
from app.storage.lake import MarketDataLake

DAY = date(2026, 12, 31)
CLOSE = datetime(2026, 12, 31, 16, 15, tzinfo=CN_TZ)


def test_chinext_allocation_not_just_300_and_301():
    from app.engines.evolution.postmortem_common import _benchmark_index_for_symbol

    assert normalize_symbol("302132.SZ").is_a_share
    assert normalize_symbol("302132").board == MarketBoard.CHINEXT
    assert calc_limit_prices(10, "302132.SZ", "样本", trade_date=DAY) == (12, 8)
    assert _benchmark_index_for_symbol("302132.SZ") == "399006.SZ"
    for symbol in ["000001.SH", "899050.BJ", "399006.SZ", "159919.SZ", "900901.SH", "200002.SZ"]:
        assert not normalize_symbol(symbol).is_a_share


@pytest.mark.parametrize(("code", "price", "extra", "quantity", "amount", "step"), [
    ("688981.SH", "111.91", ("160.6804", "14358"), 14_358, 1_606_804, 1),
    ("600519.SH", "1568.00", ("203.8400", "13"), 1_300, 2_038_400, 100),
    ("000034.SZ", "22.36", ("160.7371", "719"), 71_900, 1_607_371, 100),
    ("003018.SZ", "24.42", ("0.0488", "0"), 0, 488, 100),
    ("000001.SZ", "12.14", ("0.0000", "0"), 0, 0, 100),
])
def test_tencent_fixed_price_is_a_separate_disclosure(code, price, extra, quantity, amount, step):
    feed = TencentQuoteProvider.__new__(TencentQuoteProvider)
    sym = normalize_symbol(code)
    x = ["0"] * 60
    x[1], x[3], x[4], x[6], x[30], x[35] = "样本", price, "13", "120", "20261231161500", "12/120/144000"
    x[58:60] = extra

    def parse():
        return feed._parse_quote_chunk(f'v_{sym.tencent_code}="{"~".join(x)}";', {sym.tencent_code: sym})[0]

    quote = parse()
    assert quote.volume == 120 * step and quote.amount == 144000
    assert quote.turnover_scope == "auction_only" and quote.is_final_for(DAY)
    assert quote.after_hours == Turnover(
        volume=quantity, amount=amount, volume_step=step, amount_step=1, source="tencent",
    )
    x[58] = ""
    assert parse().after_hours is None


def test_sina_distinguishes_odd_lots_blank_and_bse_fields():
    feed = SinaQuoteProvider.__new__(SinaQuoteProvider)
    x = ["样本", "21.35", "21.26", "22.36", "22.44", "21.35", *(["0"] * 24),
         "2026-12-31", "15:36:00", "00"]

    def parse(code, extra):
        sym = normalize_symbol(code)
        text = f'var hq_str_{sym.tencent_code}="{",".join(x)},{extra}";'
        return feed._parse_hq_lines(text, {sym.tencent_code: sym})[0]

    q = parse("000034.SZ", "D|71886|1607370.96")
    assert q.after_hours.volume == 71886 and q.after_hours.amount == 1607370.96
    for extra in ("", "0.0000", "D|3", "D|0|1", "D|71886|160.74", "D|nan|nan", "X|0|0"):
        assert parse("000034.SZ", extra).after_hours is None
    assert parse("920208.BJ", "D|71886|1607370.96").after_hours is None


@pytest.mark.parametrize("stamp", [None, CLOSE.replace(tzinfo=None), CLOSE.replace(hour=15, minute=0)])
def test_no_time_or_before_after_hours_means_no_disclosure(stamp):
    assert fixed_price_turnover(
        normalize_symbol("600519.SH"), stamp, 10, volume=10, amount=100, source="feed",
        volume_step=1, amount_step=0.01,
    ) is None


async def test_sse_pagination_preserves_identical_real_trades_and_rejects_repeat_pages():
    def respond(request):
        assert request.url.params["startDate"] == request.url.params["endDate"] == str(DAY)
        page = int(request.url.params["pageHelp.pageNo"])
        item = dict(tradedate=str(DAY), NUM=1 if repeated else page, stockid="688169", tradeqty="3.76",
                    tradeamount="613.90")
        return httpx.Response(200, json={"pageHelp": dict(pageNo=page, pageCount=2, total=2, data=[item])})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        repeated = False
        row, = await sse_blocks(client, AsyncMock(), DAY)
        assert row.records == 2 and row.volume == 75200 and row.amount == 12_278_000
        repeated = True
        with pytest.raises(ValueError, match="序号"):
            await sse_blocks(client, AsyncMock(), DAY)


@pytest.mark.parametrize("defect", ["duplicate", "date", "type", "missing", "wrapper", None])
async def test_bse_disclosure_uses_executed_prices_and_checks_contract(defect):
    trade = dict(hqbcjhth="a", hqscjhth="b", hqjsrq="20261231", hqfcbj="2", xxzrlx="B",
                 hqzqdm="920208", hqcjjg=9.37, hqcjsl=700000)
    second = {**trade, "hqbcjhth": "c", "hqcjjg": 9.38, "hqcjsl": 10}
    if defect == "duplicate":
        second["hqbcjhth"] = "a"
    if defect == "date":
        second["hqjsrq"] = "20261230"
    if defect == "type":
        second["xxzrlx"] = "C"

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200)
        payload = [dict(number=0, totalPages=1, totalElements=3 if defect == "missing" else 2,
                        content=[trade, second])]
        text = "null([" + json.dumps(payload) + ", ''])"
        return httpx.Response(200, text=text + "doSomething()" if defect == "wrapper" else text)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        if defect:
            with pytest.raises(ValueError):
                await bse_blocks(client, AsyncMock(), DAY)
        else:
            row, = await bse_blocks(client, AsyncMock(), DAY)
            assert row.symbol == "920208.BJ" and row.amount == 6_559_093.8 and row.volume == 700010


def szse_workbook(volume_label="成交量(万股)", duplicate=False):
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["交易日期", "证券代码", "简称", "", "", "", "", "今收", "", volume_label, "成交金额(万元)"])
    for code in ("302132", "200001", "302132" if duplicate else "140001"):
        book.active.append([str(DAY), code, "样本", "", "", "", "", "55.27", "", "550.19", "30,221.44"])
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def test_szse_daily_validates_unit_day_identity_and_precision():
    report = szse_workbook()
    item, = szse_daily(report, DAY)
    assert item.symbol == "302132.SZ" and item.volume == 5_501_900 and item.amount == 302_214_400
    assert item.volume_step == 100 and item.amount_step == 100
    for data, day in [(szse_workbook("股"), DAY), (report, DAY - timedelta(days=1)), (szse_workbook(duplicate=True), DAY)]:
        with pytest.raises(ValueError):
            szse_daily(data, day)


async def test_szse_partial_report_failure_does_not_lose_other_feed():
    def respond(request):
        p = request.url.params
        if p["SHOWTYPE"] == "xlsx":
            assert p["CATALOGID"] == "1815_stock_snapshot"
            return httpx.Response(503)
        assert p["txtStart"] == p["txtEnd"] == str(DAY)
        return httpx.Response(200, json=[{
            "metadata": {"pageno": 1, "pagecount": 1, "recordcount": 1},
            "data": [dict(dqrq=str(DAY), zqdm="000838", cjsl="117.73", cjje="24.72")],
        }])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        block, = await szse_disclosure(client, AsyncMock(), DAY)
        assert block.volume == 1_177_300 and block.amount == 247_200


def sample(**updates):
    data = dict(
        symbol="000034.SZ", name="样本", price=22.36, prev_close=21.26, high=22.44, low=21.35, open=21.36,
        volume=59970100, amount=1327953784, volume_step=100, amount_step=1, source="tencent",
        exchange_timestamp=CLOSE, updated_at=CLOSE, turnover_scope="auction_only",
    )
    return QuoteSnapshot(**(data | updates))


def test_precision_refinement_does_not_replace_quote_or_create_automatic_total():
    q = sample()
    precise = sample(source="sina", volume=59970096, amount=1327953784.18, volume_step=1, amount_step=0.01)
    refined, = merge_turnovers([q], DAY, [precise], [])
    assert refined.source == "sina" and refined.volume == 59970096
    assert q.source == "tencent" and q.volume == 59970100
    for updates in (dict(price=22.37), dict(volume=59970151), dict(amount=1327953784.65),
                    dict(exchange_timestamp=CLOSE - timedelta(days=1))):
        row, = merge_turnovers([q], DAY, [precise.model_copy(update=updates)], [])
        assert row.source == "tencent" and row.segment == "auction"


def test_total_requires_same_close_and_includes_block_once():
    q = sample(symbol="920208.BJ", turnover_scope="daily_total", volume=2148500, amount=20277140)
    block = TurnoverRecord(symbol=q.symbol, trade_date=DAY, segment="block", volume=700000,
                           amount=6559000, source="bse", volume_step=1, amount_step=0.01)
    rows = merge_turnovers([q], DAY, [], [block])
    assert [(r.segment, r.amount) for r in rows] == [("daily_total", 20277140), ("block", 6559000)]
    q = sample()
    wrong = block.model_copy(update={"symbol": q.symbol, "segment": "daily_total", "close": 21.0})
    assert len(merge_turnovers([q], DAY, [], [wrong])) == 1
    assert len(merge_turnovers([q], DAY, [], [wrong.model_copy(update={"close": q.price})])) == 1


async def test_lake_idempotence_no_downgrade_and_auto_discovered_query(tmp_path, freeze_market_clock):
    freeze_market_clock(CLOSE)
    lake = MarketDataLake(tmp_path / "market.db", tmp_path / "parquet")
    lake.initialize()
    try:
        coarse = merge_turnovers([sample()], DAY, [], [])
        finer = merge_turnovers([sample(source="sina", volume=59970126, volume_step=1, amount_step=0.01)], DAY, [], [])
        for data, changed in ((coarse, 1), (finer, 1), (coarse, 0), (finer, 0)):
            assert lake.upsert_equity_turnovers(DAY, data) == changed
        with pytest.raises(ValueError):
            lake.upsert_equity_turnovers(DAY, finer + finer)
        assert lake.get_equity_turnovers(DAY - timedelta(days=1), ["000034.SZ"]) == []
        coverage = lake.get_lake_freshness_summary(DAY)
        assert coverage["turnover_target_count"] == 1 and coverage["szse_missing_total_count"] == 1
        op = discover()["market_equity_turnovers"]
        assert op.external and not op.preview
        ctx = SimpleNamespace(lake=lake)
        args = op.parse({"symbols": "000034.SZ,000034,600519.SH"})
        result = await op.observe(ctx, args)
        assert result["trade_date"] == str(DAY) and result["missing_symbols"] == ["600519.SH"]
        assert result["items"] == [finer[0].model_dump(mode="json", exclude={"records"})]
        assert "records" not in op.output.model_json_schema()["$defs"]["EquityTurnover"]["properties"]
        assert "无法得知成交笔数" in result["note"] and "不能确认单笔成交" in result["note"]
        assert lake.conn.execute("SELECT records FROM daily_equity_turnover").fetchone() == (1,)
        for extra in ({"symbols": "159919.SZ"}, {"symbols": "000001.SH"}, {"trade_date": "2026-12-32"},
                      {"symbols": " "}, {"trade_date": "2027-01-04"}, {"symbols": "000034," * 121}):
            with pytest.raises(HTTPException):
                await op.observe(ctx, op.parse({"symbols": "000034.SZ"} | extra))
    finally:
        lake.close()
