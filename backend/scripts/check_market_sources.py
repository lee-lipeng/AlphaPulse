"""实测在市名单、成交分项、最新分笔、股票与指数日线和龙虎榜备源。只读网络，不连接项目数据库或调用大模型。"""

import argparse
import asyncio
import math
import sys
import unicodedata
from contextlib import AsyncExitStack
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.calendar import CN_TZ, latest_closed_trading_day, trading_calendar  # noqa: E402
from app.core.symbol import CORE_INDICES, Exchange, calc_limit_prices, normalize_symbol  # noqa: E402
from app.providers.base import IntradayTape, QuoteSnapshot  # noqa: E402
from app.providers.builtin.eastmoney import EastmoneyDirectProvider  # noqa: E402
from app.providers.builtin.exchange_quotes import (  # noqa: E402
    BseQuoteProvider,
    SseQuoteProvider,
    SzseQuoteProvider,
)
from app.providers.builtin.index_history import CniIndexProvider, CsIndexProvider, SohuIndexProvider  # noqa: E402
from app.providers.builtin.sina import SinaQuoteProvider  # noqa: E402
from app.providers.builtin.sina_lhb import SinaLhbProvider  # noqa: E402
from app.providers.builtin.tdx import TdxNativeProvider  # noqa: E402
from app.providers.builtin.tencent import TencentQuoteProvider  # noqa: E402
from app.providers.lhb import checked_lhb_detail  # noqa: E402
from app.providers.market_scan import valid_listing_group  # noqa: E402
from app.providers.router import DataRouter  # noqa: E402


def _check_window(days: list[date], end: date) -> None:
    """对照交易日历，避免两个来源恰好漏掉同一天却互相印证。"""
    if not days or days[-1] != end or any(not trading_calendar.is_trading_day(d) for d in days):
        raise ValueError("包含非交易日、缺少目标日或超出核对日期")
    for previous, current in zip(days, days[1:], strict=False):
        expected = trading_calendar.previous_trading_day(current)
        if previous != expected:
            raise ValueError(f"日期不连续，缺少交易日 {expected}")


def _check_bar(symbol, bar, *, require_amount: bool = True) -> None:
    if bar.symbol != symbol:
        raise ValueError(f"{bar.trade_date} 代码不符")
    values = [bar.open, bar.high, bar.low, bar.close, bar.volume]
    if require_amount or bar.amount is not None:
        values.append(bar.amount or 0)
    if not all(math.isfinite(x) and x > 0 for x in values):
        raise ValueError(f"{bar.trade_date} 量价或成交额缺失、非正或非有限")
    if not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high:
        raise ValueError(f"{bar.trade_date} 开盘或收盘超出当日最高最低价")


async def check_sz_history(client, tdx, sina, cnindex, symbol: str, start: date, end: date, official, supplement):
    """国证核对指数点位，通达信交叉验证扩展区间的量额。统计范围不一致时不拼接国证量额。"""
    response = await client.get(
        "https://www.cnindex.com.cn/market/market/getIndexDailyData",
        params={"indexCode": symbol[:6], "startDate": start.isoformat(), "endDate": end.isoformat()},
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") or {}
    if str(payload.get("code")) != "200" or data.get("indexCode") != symbol[:6]:
        raise ValueError("国证日线代码或状态异常")
    if len(data["item"]) != len(set(data["item"])):
        raise ValueError("国证日线列名重复")
    rows = {}
    for record in data["data"]:
        row = dict(zip(data["item"], record, strict=True))
        day = datetime.fromtimestamp(row["timestamp"] / 1000, CN_TZ).date()
        if day in rows or not start <= day <= end:
            raise ValueError(f"国证返回重复或区间外交易日 {day}")
        rows[day] = row
    if end not in rows or not {bar.trade_date for bar in official} <= rows.keys():
        raise ValueError("国证缺少目标日或深交所窗口内的交易日")
    _check_window(sorted(rows), end)
    independent = await sina.fetch_daily_bars(symbol, start, end, is_index=True, adjust="none")
    if {b.trade_date for b in independent} != rows.keys():
        raise ValueError("国证与新浪的交易日集合不同")
    differences = sum(
        abs(rows[b.trade_date]["volume"] - b.volume) > 100 or abs(rows[b.trade_date]["amount"] - b.amount) > 1
        for b in official
    )
    witnesses = await tdx.fetch_daily_bars(symbol, start, end, is_index=True, adjust="none")
    by_day = {b.trade_date: b for b in witnesses}
    if len(by_day) != len(witnesses) or not rows.keys() <= by_day.keys():
        raise ValueError("通达信缺少交易日或返回重复交易日")
    candidates = [(independent, sina), (official, SzseQuoteProvider), (witnesses, tdx), (supplement, SohuIndexProvider)]
    if symbol in cnindex.published_indices:
        candidates.append((await cnindex.fetch_daily_bars(symbol, start, end, is_index=True), cnindex))
        if differences:
            raise ValueError("已启用的国证指数与深交所量额口径不一致")
    if not all(bars for bars, _ in candidates):
        raise ValueError("数据源未返回日线")
    merged, sources = DataRouter._select_index_bars(candidates)
    if len(merged) != len(rows) or {b.trade_date for b in merged} != rows.keys():
        raise ValueError("路由结果与国证的交易日集合不同")
    for b in merged:
        _check_bar(symbol, b)
        for k in ("open", "high", "low", "close"):
            if not math.isclose(rows[b.trade_date][k], getattr(b, k), rel_tol=0, abs_tol=0.010001):
                raise ValueError(f"{b.trade_date} 国证与路由日线 {k} 不一致")
        reference = by_day[b.trade_date]
        _check_bar(symbol, reference)
        if (
            abs(reference.volume - b.volume) > 10_000 + b.volume * 2**-23
            or abs(reference.amount - b.amount) > 10_000 + b.amount * 2**-23
        ):
            raise ValueError(f"{b.trade_date} 补采源量额与通达信不一致")
    print(f"{symbol} {sources} 国证点位和通达信量额各核对 {len(rows)} 日，"
          f"国证与深交所量额口径不同 {differences}/{len(official)} 日，搜狐未采用或缺日 {len(rows.keys() - {b.trade_date for b in supplement})} 日")
    return merged


def check_bars(symbol, day, official, reference):
    first = {bar.trade_date: bar for bar in official}
    second = {bar.trade_date: bar for bar in reference}
    if day not in first or day not in second:
        raise ValueError(f"至少一源缺少目标日 {day}")
    if len(first) != len(official) or len(second) != len(reference):
        raise ValueError("存在重复交易日")
    common = sorted(first.keys() & second.keys())
    # 各源历史窗口不同。起止日间存在缺点时不能仅在交集上宣称通过。
    gaps = [d for d in first.keys() ^ second.keys() if common[0] <= d <= day]
    if gaps:
        raise ValueError(f"日期不连续，单源独有 {len(gaps)} 个交易日，首个 {min(gaps)}")
    _check_window(common, day)
    for dt in common:
        a, b = first[dt], second[dt]
        _check_bar(symbol, a)
        _check_bar(symbol, b)
        for k in ("open", "high", "low", "close"):
            if not math.isclose(getattr(a, k), getattr(b, k), rel_tol=0, abs_tol=0.010001):
                raise ValueError(f"{dt} {k} 不一致，{getattr(a, k)} / {getattr(b, k)}")
        # 搜狐为约七位有效数字，沪市及北证按原始成交量的最小单位核对。
        sz = symbol.endswith(".SZ")
        rel = 1.01e-7 if sz else 0.0
        if not math.isclose(a.volume, b.volume, rel_tol=rel, abs_tol=100):
            raise ValueError(f"{dt} 成交量不一致，{a.volume} / {b.volume}")
        # 中证指数披露至 0.01 亿元，半个舍入单位为 50 万元。
        if not math.isclose(a.amount, b.amount, rel_tol=rel, abs_tol=1 if sz else 500001):
            raise ValueError(f"{dt} 成交额不一致，{a.amount} / {b.amount}")
    return len(common), len(common)


def check_stock_history(symbol, start, end, adjusted, tdx, raw, sina) -> int:
    """核对连续交易的沪深股票。分开对照前复权与原始四价，成交量额不应随价格复权。"""
    days = [bar.trade_date for bar in adjusted]
    _check_window(days, end)
    if days[0] < start or trading_calendar.previous_trading_day(days[0]) >= start:
        raise ValueError(f"首个交易日 {days[0]} 与请求起点 {start} 不符")
    for source, bars in (("通达信前复权", tdx), ("腾讯不复权", raw), ("新浪不复权", sina)):
        if [bar.trade_date for bar in bars] != days:
            raise ValueError(f"{source} 与腾讯前复权交易日不一致，请核查停牌、上市时间或源端截断")
    for i, (a, b, u, v) in enumerate(zip(adjusted, tdx, raw, sina, strict=True)):
        day = a.trade_date
        for bar in (a, b, u):
            _check_bar(symbol, bar)
        _check_bar(symbol, v, require_amount=False)
        for label, left, right in (("前复权", a, b), ("不复权", u, v)):
            for field in ("open", "high", "low", "close"):
                if not math.isclose(getattr(left, field), getattr(right, field), rel_tol=0, abs_tol=1e-6):
                    raise ValueError(f"{day} {label} {field} 不一致")
        if i and (a.pct_chg is None or a.pct_chg != b.pct_chg):
            raise ValueError(f"{day} 前复权涨跌幅不一致")
        if (a.volume, a.amount) != (u.volume, u.amount):
            raise ValueError(f"{day} 腾讯复权前后成交量额不同")
        # 腾讯日线按手和百元舍入，新浪按股披露，通达信按手截取，成交额用单精度浮点数。
        if abs(a.volume - v.volume) > 50 or abs(a.volume - b.volume) > 100:
            raise ValueError(f"{day} 成交量差值超出源端精度")
        if abs(a.amount - b.amount) > 51 + a.amount * 2**-24:
            raise ValueError(f"{day} 成交额差值超出源端精度")
    return len(days)


def check_seats(main, alternate):
    checked_lhb_detail(main)
    checked_lhb_detail(alternate)
    count = 0
    for side in ("buy", "sell"):
        if len(main.get(side, [])) != 5 or len(alternate.get(side, [])) != 5:
            raise ValueError(f"{side} 未取得双源前五，请确认该股票披露了完整前五")
        for rank, (a, b) in enumerate(zip(main[side], alternate[side], strict=True), start=1):
            if a["rank"] != rank or b["rank"] != rank or a["is_3day_list"] != b["is_3day_list"]:
                raise ValueError(f"{side} 名次或榜别不符")
            if unicodedata.normalize("NFKC", a["branch_name"]) != unicodedata.normalize("NFKC", b["branch_name"]):
                raise ValueError(f"{side} 第 {a['rank']} 席名称不一致")
            for k in ("buy_amount", "sell_amount"):
                # 新浪以万元披露，约六位有效数字，保留东财的原始精度。
                if not math.isclose(a[k], b[k], rel_tol=5e-6, abs_tol=0.51):
                    raise ValueError(f"{side} 第 {a['rank']} 席 {k} 不一致，{a[k]} / {b[k]}")
            count += 1
    return count


def _by_symbol(rows, expected, source):
    keyed = {r.symbol: r for r in rows}
    if len(keyed) != len(rows) or set(keyed) != expected:
        missing = sorted(expected.difference(keyed))
        raise ValueError(f"{source} 重复、缺失或越界，返回 {len(rows)}/{len(expected)}，缺少 {missing[:5]}")
    return keyed


def _check_equity_quote(quote: QuoteSnapshot, day: date) -> None:
    """先核验单源逻辑，防止两家共享错数时互相印证。停牌时允许开高低全为零。"""
    prices = (quote.open, quote.high, quote.low, quote.price)
    if not quote.has_closing_price_for(day):
        raise ValueError(f"{quote.symbol} 缺少同日收盘凭证")
    if not all(math.isfinite(n) and n >= 0 for n in (*prices, quote.prev_close, quote.volume, quote.amount)):
        raise ValueError(f"{quote.symbol} 行情含负数或非有限值")
    if not quote.price or not quote.prev_close or not quote.volume_step or not quote.amount_step:
        raise ValueError(f"{quote.symbol} 缺少价格或披露精度")
    if not quote.volume and not quote.amount and not any(prices[:3]):
        return
    if not (0 < quote.low <= min(quote.open, quote.price) <= max(quote.open, quote.price) <= quote.high):
        raise ValueError(f"{quote.symbol} 开盘或收盘超出当日最高最低价")
    if quote.volume and not quote.amount or (not quote.volume and quote.amount and quote.volume_step == 1):
        raise ValueError(f"{quote.symbol} 成交量与成交额不匹配")


def _equal_turnover(left, right, code):
    if not (
        math.isfinite(left.volume) and math.isfinite(left.amount) and min(left.volume, left.amount) >= 0
        and abs(left.volume - right.volume) <= max(left.volume_step, right.volume_step) / 2
        and abs(left.amount - right.amount) <= max(left.amount_step, right.amount_step) / 2 + 1e-6
    ):
        raise ValueError(f"{code} 成交量额超出原始披露精度")


async def check_equities(day, sh, sz, bj, tencent, sina):
    """不读项目缓存，按交易所最新在市名单逐股核对腾讯、新浪和交易所的同日披露。"""
    if not trading_calendar.is_trading_day(day) or day != latest_closed_trading_day():
        raise ValueError("当日快照只能核验最近收盘交易日")
    venues = (sh, sz, bj)
    parts = await asyncio.gather(*(v.fetch_security_list() for v in venues))
    codes = set()
    for venue, items in zip(venues, parts, strict=True):
        if not valid_listing_group(venue.listing_market, items):
            raise ValueError(f"{venue.provider_id} 证券目录不完整")
        codes.update(r.symbol for r in items)
        print(f"{venue.provider_id} 在市目录 {len(items)} 只")

    listings = sorted(codes)
    tx, sn, sh_board, bj_board, *public = await asyncio.gather(
        tencent.fetch_spot_quotes(listings), sina.fetch_spot_quotes(listings),
        sh.fetch_settled_turnovers([s for s in listings if s.endswith(".SH")], day),
        bj.fetch_settled_turnovers([s for s in listings if s.endswith(".BJ")], day),
        *(venue.fetch_close_disclosure(day) for venue in venues),
    )
    primary = _by_symbol(tx, codes, "腾讯")
    reference = _by_symbol(sn, codes, "新浪")
    official = _by_symbol(sh_board + bj_board, {s for s in codes if not s.endswith(".SZ")}, "沪北整板")
    totals = _by_symbol(
        [r for group in public for r in group if r.segment == "daily_total"],
        {s for s in codes if s.endswith(".SZ")}, "深交所日报",
    )
    for venue, group in zip(venues, public, strict=True):
        if any(row.source != venue.provider_id or row.trade_date != day for row in group):
            raise ValueError(f"{venue.provider_id} 盘后披露来源或交易日不符")
    block_rows = [r for group in public for r in group if r.segment == "block"]
    blocks = {r.symbol: r for r in block_rows}
    if len(blocks) != len(block_rows) or not blocks.keys() <= codes:
        raise ValueError("大宗交易汇总证券重复或越界")
    stopped = fixed = unlimited = 0
    for code in listings:
        quote, other = primary[code], reference[code]
        _check_equity_quote(quote, day)
        _check_equity_quote(other, day)
        if not quote.is_final_for(day):
            raise ValueError(f"{code} 缺少同日收盘凭证")
        board, fixed_price, block = official.get(code), other.after_hours, blocks.get(code)
        for ref in (other, board):
            if ref and any(
                getattr(quote, key) != getattr(ref, key) for key in ("price", "prev_close", "open", "high", "low")
            ):
                raise ValueError(f"{code} OHLC 或昨收口径不一致")
        if quote.volume == 0 and quote.amount == 0:
            stopped += 1
        else:
            expected = calc_limit_prices(quote.prev_close, code, quote.name, trade_date=day)
            observed = (quote.up_limit, quote.down_limit)
            if expected == (0, 0) and observed in ((-1, -1), (0, 0)):
                unlimited += 1
            elif expected != observed:
                raise ValueError(f"{code} 涨跌停价不符，计算 {expected}，腾讯 {observed}")
        if board:
            _equal_turnover(quote, board, code)
        if code.endswith(".BJ"):
            if (
                board.volume != other.volume + (block.volume if block else 0)
                or abs(board.amount - other.amount - (block.amount if block else 0)) > 0.005
            ):
                raise ValueError(f"{code} 北交所全天量额与竞价、大宗不符")
            continue
        _equal_turnover(quote, other, code)
        if fixed_price and fixed_price.volume > 0:
            if not quote.after_hours:
                raise ValueError(f"{code} 缺少盘后定价成交")
            _equal_turnover(quote.after_hours, fixed_price, code)
            fixed += 1
        elif quote.after_hours and (quote.after_hours.volume > 0 or quote.after_hours.amount > 0):
            raise ValueError(f"{code} 盘后定价披露不一致")
        if code in totals:
            total = totals[code]
            if total.close != quote.price:
                raise ValueError(f"{code} 深交所日报收盘价不符")
            for key in ("volume", "amount"):
                value = sum(getattr(r, key) for r in (other, fixed_price, block) if r)
                # 两种报表均以万股、万元为单位。分项与总额独立保留两位小数。
                allowance = getattr(total, key + "_step") + (getattr(block, key + "_step") if block else 0)
                if abs(value - getattr(total, key)) >= allowance:
                    raise ValueError(f"{code} 与深交所全天披露的 {key} 超差")
    print(f"涨跌停价与腾讯原始字段一致 {len(codes) - stopped - unlimited} 只，无涨跌幅限制 {unlimited} 只")
    print(f"逐股核验 {len(codes)} 只，零成交 {stopped} 只，盘后定价有成交 {fixed} 只，"
          f"大宗披露 {len(blocks)} 只，深市日报 {len(totals)} 只")


def check_ticks(symbol: str, day: date, primary: IntradayTape, alternate: IntradayTape) -> tuple[int, int, int]:
    """在两份最新窗口的共同范围按分钟和成交价核量。备源无日期与金额，不能为这两项背书。"""
    if primary.trade_date != day or alternate.trade_date not in (None, day):
        raise ValueError("分笔交易日不符")
    for tape in (primary, alternate):
        if tape.symbol != symbol or not tape.items:
            raise ValueError("分笔缺失或证券不符")
        if any(a.time < b.time for a, b in zip(tape.items, tape.items[1:], strict=False)):
            raise ValueError("分笔时序异常")
    if any(row.amount is None for row in primary.items):
        raise ValueError("主源未披露成交金额")

    # 只有取满窗口才允许截掉对方多返回的早期记录，不能忽略最近成交的缺口。
    start = max(t.items[-1].time for t in (primary, alternate))
    if primary.items[-1].time != alternate.items[-1].time and min(len(primary.items), len(alternate.items)) < 100:
        raise ValueError("分笔未满窗口且起始时间不同")

    def group(tape: IntradayTape):
        grouped: dict[tuple[str, float], list[float]] = {}
        for row in tape.items:
            if row.time >= start:
                grouped.setdefault((row.time[:5], row.price), []).append(row.volume_lots)
        return grouped

    left, right = group(primary), group(alternate)
    if left.keys() != right.keys():
        raise ValueError(f"分笔分钟或价格不一致 {sorted(left.keys() ^ right.keys())[:3]}")
    for k, lots in left.items():
        # 整手源逐条四舍五入。两源均为整手时不放宽手数。
        other = right[k]
        tolerance = 0.5 * len(lots) if any(not x.is_integer() for x in other) else 0.0
        if abs(math.fsum(lots) - math.fsum(other)) > tolerance + 1e-6:
            raise ValueError(f"分笔手数超出披露精度 {k}")
    return sum(map(len, left.values())), sum(map(len, right.values())), len(left)


async def run(
    day: date, days: int, seats: list[str], indices: list[str], deep: bool = False, equities: bool = False,
    ticks: list[str] | None = None, stock_history: list[str] | None = None,
) -> int:
    start = day - timedelta(days=days - 1)
    errors = []
    async with AsyncExitStack() as stack:
        def use(cls):
            provider = cls()
            stack.push_async_callback(provider.close)
            return provider

        csi, sh, sz = use(CsIndexProvider), use(SseQuoteProvider), use(SzseQuoteProvider)
        tencent, sina = use(TencentQuoteProvider), use(SinaQuoteProvider)
        sohu = use(SohuIndexProvider)
        if deep or stock_history:
            tdx = use(TdxNativeProvider)
        if deep:
            cnindex = use(CniIndexProvider)
            cni = await stack.enter_async_context(httpx.AsyncClient(trust_env=False, timeout=10))

        suspended = set()
        for i, symbol in enumerate(indices):
            try:
                if symbol.endswith(".SZ"):
                    provider, other = sz, sohu
                elif symbol == "000922.SH" or symbol.endswith(".BJ"):
                    provider, other = csi, tencent
                else:
                    provider, other = sh, csi
                other_name = other.provider_id
                if suspended.intersection((provider.provider_id, other_name)):
                    errors.append(f"{symbol} 同一来源已拒绝访问，本轮不再请求")
                    continue
                if i:
                    await asyncio.sleep(1)
                active_source = provider.provider_id
                primary = await provider.fetch_daily_bars(symbol, start, day, is_index=True)
                active_source = other_name
                secondary = await other.fetch_daily_bars(symbol, start, day, is_index=True)
                if deep and provider is sz:
                    active_source = "cni"
                    if active_source in suspended:
                        errors.append(f"{symbol} 国证已拒绝访问，本轮不再请求")
                        continue
                    merged = await check_sz_history(cni, tdx, sina, cnindex, symbol, start, day, primary, secondary)
                    n, amount = check_bars(symbol, day, primary, merged)
                    print(f"{symbol} 深交所与最终序列重叠 {n} 日、核对成交额 {amount} 日")
                else:
                    n, amount = check_bars(
                        symbol, day, primary, secondary,
                    )
                    print(f"{symbol} {provider.provider_id}/{other_name} 两源各 {len(primary)}/{len(secondary)} 日，"
                          f"核对量价 {n} 日、成交额 {amount} 日")
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (403, 429):
                    suspended.add(active_source)
                errors.append(f"{symbol} {active_source} HTTP {exc.response.status_code}")
            except Exception as exc:
                errors.append(f"{symbol} {type(exc).__name__} {exc}")

        for code in stock_history or []:
            try:
                norm = normalize_symbol(code)
                if not norm.is_a_share or norm.exchange == Exchange.BJ:
                    raise ValueError("通达信和新浪对照仅支持沪深 A 股")
                symbol = norm.standard
                adjusted = await tencent.fetch_daily_bars(symbol, start, day, adjust="qfq")
                matched = await tdx.fetch_daily_bars(symbol, start, day, adjust="qfq")
                raw = await tencent.fetch_daily_bars(symbol, start, day, adjust="none")
                original = await sina.fetch_daily_bars(symbol, start, day, adjust="none")
                n = check_stock_history(symbol, start, day, adjusted, matched, raw, original)
                print(f"{symbol} 腾讯、通达信、新浪核对 {n} 日，前复权和不复权四价、原始成交量额通过")
            except httpx.HTTPStatusError as exc:
                errors.append(f"{code} 股票日线 HTTP {exc.response.status_code}")
                if exc.response.status_code in (403, 429):
                    break
            except Exception as exc:
                errors.append(f"{code} 股票日线 {type(exc).__name__} {exc}")

        if equities:
            try:
                await check_equities(day, sh, sz, use(BseQuoteProvider), tencent, sina)
            except Exception as exc:
                errors.append(f"全市场核验 {type(exc).__name__} {exc}")

        if seats or ticks:
            em = use(EastmoneyDirectProvider)
        for code in ticks or []:
            try:
                symbol = normalize_symbol(code).standard
                primary, alternate = await asyncio.gather(
                    tencent.fetch_intraday_ticks(symbol, 100), em.fetch_intraday_ticks(symbol, 100),
                )
                main, other, groups = check_ticks(symbol, day, primary, alternate)
                print(f"{symbol} 腾讯/东财分笔 {len(primary.items)}/{len(alternate.items)} 条，"
                      f"共同窗口 {main}/{other} 条，核对 {groups} 组分钟价量，日期和金额仅主源披露")
            except Exception as exc:
                errors.append(f"{code} 分笔 {type(exc).__name__} {exc}")

        if seats:
            backup = use(SinaLhbProvider)
            for code in seats:
                try:
                    symbol = normalize_symbol(code).standard
                    reports = await asyncio.gather(*(
                        p.fetch_lhb_seat_details_fast(symbol, day.isoformat()) for p in (em, backup)
                    ))
                    print(f"{symbol} 东财/新浪 核对席位 {check_seats(*reports)} 条")
                except Exception as exc:
                    errors.append(f"{code} {type(exc).__name__} {exc}")
    for error in errors:
        print("未通过", error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True, help="已披露的交易日 YYYY-MM-DD")
    parser.add_argument("--days", type=int, default=30, help="向前查询的自然日数，含目标日")
    parser.add_argument("--indices", nargs="*", default=list(CORE_INDICES), choices=list(CORE_INDICES),
                        help="指定指数，默认检查全部，单独传入空列表可仅检查席位")
    parser.add_argument("--deep", action="store_true", help="深市另按国证验证点位、按通达信验证整个补采区间量额")
    parser.add_argument("--equities", action="store_true", help="最近收盘日核对在市名单、竞价、盘后定价和大宗披露")
    parser.add_argument("--ticks", nargs="+", help="收盘后对照活跃证券的最新分笔分钟价量")
    parser.add_argument("--stock-history", nargs="+", help="核对指定窗口连续交易的沪深股票前复权、原始价格和成交量额")
    parser.add_argument("--seats", nargs="*", default=[], help="该日有买卖前五完整披露的上榜股票")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days 必须大于零")
    if not any((args.indices, args.seats, args.equities, args.ticks, args.stock_history)):
        parser.error("需指定指数、上榜证券、--ticks、--stock-history 或 --equities")
    if args.stock_history and args.date > latest_closed_trading_day():
        parser.error("股票历史核验需选择已收盘交易日")
    sys.exit(asyncio.run(run(
        args.date, args.days, args.seats, args.indices, args.deep, args.equities, args.ticks, args.stock_history,
    )))
