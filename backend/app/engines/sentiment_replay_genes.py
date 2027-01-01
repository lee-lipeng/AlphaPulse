from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    MarketBoard,
    get_limit_pct,
    normalize_symbol,
    normalize_theme_name,
)
from app.engines.sector_linkage_common import _bar_field, _extract_hhmm, minute_reference_price
from app.operations.scope import observing
from app.storage.models import (
    LimitUpDailyRecord,
)


class SentimentReplayEngineGenesMixin:
    # =========================================================================
    # 3. 全市场历史涨停股性基因计算（纯 DuckDB 向量化）
    # =========================================================================
    async def compute_and_persist_stock_genes(self, limit_symbols: int | None = None) -> dict[str, Any]:
        """从 DuckDB daily_bars 计算全市场近 180 个交易日的涨停次数、连板极限、反包率与股性基因分。"""

        def _compute_sync() -> tuple[list[dict[str, Any]], str]:
            with self._lake.read_cursor() as conn:
                max_d_row = conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
                if not max_d_row or max_d_row[0] is None:
                    return [], ""
                as_of_str = str(max_d_row[0])
                sym_limit_sql = f"LIMIT {int(limit_symbols)}" if limit_symbols else ""
                rows = conn.execute(
                    f"""
                    WITH recent_days AS (
                        SELECT DISTINCT trade_date
                        FROM daily_bars
                        ORDER BY trade_date DESC
                        LIMIT 185
                    ),
                    cutoff AS (SELECT MIN(trade_date) AS min_d FROM recent_days),
                    target_syms AS (
                        SELECT DISTINCT symbol FROM daily_bars
                        WHERE trade_date >= (SELECT min_d FROM cutoff)
                        {sym_limit_sql}
                    )
                    SELECT b.symbol, b.trade_date, b.close, b.pct_chg,
                           COALESCE(NULLIF(b.adj_factor, 0), 1.0) AS adj_f
                    FROM daily_bars b
                    INNER JOIN target_syms t ON b.symbol = t.symbol
                    WHERE b.trade_date >= (SELECT min_d FROM cutoff)
                    ORDER BY b.symbol ASC, b.trade_date ASC
                    """
                ).fetchall()

            by_sym: dict[str, list[tuple[str, float, float, float]]] = defaultdict(list)
            for sym, td, close_v, pct_v, adj_f in rows:
                by_sym[str(sym)].append((str(td), float(close_v or 0.0), float(pct_v or 0.0), float(adj_f or 1.0)))

            out_rows: list[dict[str, Any]] = []
            for sym, series in by_sym.items():
                if len(series) < 10:
                    continue
                try:
                    lim_pct = get_limit_pct(sym, "") * 100.0
                except ValueError:
                    lim_pct = 10.0
                lu_thresh = lim_pct - 0.35

                lu_indices: list[int] = []
                cur_streak = 0
                max_streak = 0
                lu_60 = 0
                t1_prems: list[float] = []
                rebound_hits = 0
                rebound_total = 0
                n = len(series)
                start_60 = max(0, n - 60)

                for i, (_, c_px, pct, adj_i) in enumerate(series):
                    if pct == 0.0 and i > 0 and series[i - 1][1] > 0:
                        prev_adj = series[i - 1][3]
                        ratio = (adj_i / prev_adj) if (prev_adj > 0 and adj_i > 0) else 1.0
                        pct = (c_px * ratio - series[i - 1][1]) / series[i - 1][1] * 100.0
                    is_lu = pct >= lu_thresh
                    if is_lu:
                        lu_indices.append(i)
                        cur_streak += 1
                        if cur_streak > max_streak:
                            max_streak = cur_streak
                        if i >= start_60:
                            lu_60 += 1
                        if i + 1 < n:
                            nxt_pct = series[i + 1][2]
                            if nxt_pct == 0.0 and c_px > 0:
                                nxt_pct = (series[i + 1][1] - c_px) / c_px * 100.0
                            t1_prems.append(nxt_pct)
                            if nxt_pct < lu_thresh and i + 3 < n:
                                rebound_total += 1
                                max_after = max(series[i + 2][1], series[i + 3][1])
                                if max_after >= c_px * 1.03:
                                    rebound_hits += 1
                    else:
                        cur_streak = 0

                lu_180 = len(lu_indices)
                if lu_180 == 0:
                    continue
                avg_t1 = round(sum(t1_prems) / len(t1_prems), 2) if t1_prems else 0.0
                reb_rate = round(rebound_hits / rebound_total * 100.0, 1) if rebound_total > 0 else 0.0
                gene_score = round(
                    min(
                        100.0,
                        min(35.0, lu_60 * 7.5)
                        + min(25.0, lu_180 * 2.5)
                        + min(25.0, max_streak * 5.0)
                        + max(0.0, min(15.0, avg_t1 * 2.5 + reb_rate * 0.1)),
                    ),
                    1,
                )
                if max_streak >= 4 or lu_60 >= 5:
                    tag = f"老妖股强基因({max_streak}板/60日{lu_60}停)"
                elif max_streak >= 2 or lu_60 >= 3:
                    tag = f"连板活跃基因(60日{lu_60}停)"
                elif avg_t1 >= 2.5 and lu_180 >= 2:
                    tag = f"高溢价股性(次日均{avg_t1:+.1f}%)"
                else:
                    tag = f"偶发涨停(180日{lu_180}停)"

                out_rows.append(
                    {
                        "symbol": sym,
                        "as_of": as_of_str,
                        "lu_count_60d": lu_60,
                        "lu_count_180d": lu_180,
                        "max_streak_180d": max_streak,
                        "rebound_win_rate": reb_rate,
                        "avg_t1_premium": avg_t1,
                        "gene_score": gene_score,
                        "gene_tag": tag,
                    }
                )
            return out_rows, as_of_str

        gene_rows, as_of = await self._lake.run_async(_compute_sync)
        written = 0
        if gene_rows and not observing.get():
            written = await self._lake.run_async(self._lake.upsert_stock_gene_snapshot, gene_rows)
        return {"as_of": as_of, "computed": len(gene_rows), "written": written}

    # =========================================================================
    # 4. 交易所 3日/10日/30日精准偏离异动 + 主动压异动控盘雷达
    # =========================================================================
    async def compute_abnormal_and_suppress_radar(
        self,
        candidates: list[dict[str, Any]],
        concept_map: dict[str, list[str]],
        *,
        effective_td: str | None = None,
    ) -> list[dict[str, Any]]:
        """精准对齐盘中未落湖 vs 盘后已落湖交易日，核算 3/10/30 日相对基准指数偏离值与压异动控盘。"""
        if not candidates:
            return []

        td_ref = (effective_td or trading_calendar.effective_data_trading_day().isoformat())[:10]
        syms = list(dict.fromkeys(c["symbol"] for c in candidates if c.get("symbol")))[:80]
        if not syms:
            return []

        def _load_bars_sync() -> tuple[dict[str, list[tuple[str, float, float]]], dict[str, dict[str, float]]]:
            bars_batch = self._lake.get_daily_bars_batch(syms, limit_per_symbol=36)
            stk_map: dict[str, list[tuple[str, float, float]]] = {}
            for s, df_b in bars_batch.items():
                if df_b is not None and not df_b.is_empty():
                    stk_map[s] = [
                        (str(r["trade_date"])[:10], float(r["close"]), float(r.get("turnover_rate") or 0.0))
                        for r in df_b.to_dicts()
                        if float(r["close"] or 0.0) > 0
                    ]
            idx_map: dict[str, dict[str, float]] = {}
            with self._lake.read_cursor() as conn:
                for b_sym in ("000001.SH", "399001.SZ", "399006.SZ", "000688.SH"):
                    rows = conn.execute(
                        """
                        SELECT trade_date, close FROM index_daily_bars
                        WHERE symbol = ? ORDER BY trade_date DESC LIMIT 50
                        """,
                        [b_sym],
                    ).fetchall()
                    idx_map[b_sym] = {str(r[0])[:10]: float(r[1]) for r in rows if float(r[1] or 0.0) > 0}
            return stk_map, idx_map

        stk_bars, idx_closes = await self._lake.run_async(_load_bars_sync)
        quote_map = self._universe.get_latest_quotes_map()

        radar_rows: list[dict[str, Any]] = []
        for c in candidates:
            sym = c["symbol"]
            hist = stk_bars.get(sym) or []
            if len(hist) < 3:
                continue
            norm = normalize_symbol(sym)
            is_20 = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            bench_sym = (
                "399006.SZ"
                if norm.board == MarketBoard.CHINEXT
                else ("000688.SH" if norm.board == MarketBoard.STAR else ("000001.SH" if norm.exchange.value == "SH" else "399001.SZ"))
            )
            b_map = idx_closes.get(bench_sym) or idx_closes.get("000001.SH") or {}
            q = quote_map.get(sym)
            cur_px = float(q.price) if (q and q.price > 0) else float(c.get("price") or hist[-1][1])
            cur_pct = float(q.pct_chg) if q else float(c.get("pct_chg") or 0.0)
            cur_turn = float(q.turnover_rate) if (q and q.turnover_rate) else float(c.get("turnover_rate") or hist[-1][2])
            lim_step = 20.0 if is_20 else 10.0

            # 精确对齐盘中未落库（今日为第 0 天，基准取 -lookback）vs 今日已落库（基准取 -1 - lookback）
            today_in_hist = hist[-1][0] >= td_ref
            b_q = quote_map.get(bench_sym)

            def _calc_dev(
                lookback: int,
                _hist: list[tuple[str, float, float]] = hist,
                _cur_px: float = cur_px,
                _b_map: dict[str, float] = b_map,
                _today_in: bool = today_in_hist,
                _bq: Any = b_q,
            ) -> tuple[float | None, bool]:
                offset = lookback + 1 if _today_in else lookback
                if len(_hist) < offset:
                    return None, False
                base_dt, base_px, _ = _hist[-offset]
                if base_px <= 0:
                    return None, False
                stk_ret = (_cur_px / base_px - 1.0) * 100.0
                b_cur = (
                    float(_bq.price)
                    if (_bq is not None and float(getattr(_bq, "price", 0.0) or 0.0) > 0 and not _today_in)
                    else _b_map.get(_hist[-1][0])
                )
                b_base = _b_map.get(base_dt)
                if b_cur and b_base and b_base > 0:
                    idx_ret = (b_cur / b_base - 1.0) * 100.0
                    return round(stk_ret - idx_ret, 2), True
                return round(stk_ret, 2), False

            dev_3d, aligned_3 = _calc_dev(3)
            dev_10d, aligned_10 = _calc_dev(10)
            dev_30d, _ = _calc_dev(30)
            bench_aligned = aligned_3 or aligned_10

            lim_3d = 30.0 if is_20 else 20.0
            gap_3d = round(lim_3d - dev_3d, 2) if dev_3d is not None else None
            gap_10d = round(100.0 - dev_10d, 2) if dev_10d is not None else None
            gap_30d = round(200.0 - dev_30d, 2) if dev_30d is not None else None

            is_lu_now = cur_pct >= (lim_step - 0.4)
            is_suppressing = False
            status_tag = "安全"
            risk_level = "ok"

            if (dev_10d is not None and dev_10d >= 100.0) or (dev_30d is not None and dev_30d >= 200.0):
                status_tag = "已触发严重异动红线·防停牌核查"
                risk_level = "danger"
            elif (gap_10d is not None and gap_10d <= lim_step * 1.15) or (gap_30d is not None and gap_30d <= lim_step * 1.15):
                if not is_lu_now and cur_pct >= -2.0 and cur_turn >= 8.0:
                    is_suppressing = True
                    status_tag = "主动压严重异动控盘(避监管续命)"
                    risk_level = "warn"
                else:
                    status_tag = "距严重异动不足1板·高危"
                    risk_level = "danger"
            elif dev_3d is not None and dev_3d >= lim_3d:
                status_tag = f"触发3日常规异动({dev_3d:+.1f}%)"
                risk_level = "warn"
            elif gap_3d is not None and 0.5 <= gap_3d <= 5.5 and not is_lu_now and 0.0 <= cur_pct <= (lim_step - 2.0) and cur_turn >= 6.0:
                is_suppressing = True
                status_tag = f"疑似刻意压3日异动(余量{gap_3d:.1f}%)"
                risk_level = "info"

            if risk_level == "ok" and (dev_10d is None or dev_10d < 50.0) and (dev_3d is None or dev_3d < 15.0):
                continue

            radar_rows.append(
                {
                    "symbol": sym,
                    "name": str(c.get("name") or (q.name if q else sym)),
                    "theme": normalize_theme_name(str(c.get("theme") or (concept_map.get(sym) or ["A股"])[0])),
                    "continuous_boards": int(c.get("continuous_boards") or 0),
                    "pct_chg": round(cur_pct, 2),
                    "turnover_rate": round(cur_turn, 2),
                    "dev_3d_pct": dev_3d,
                    "dev_10d_pct": dev_10d,
                    "dev_30d_pct": dev_30d,
                    "bench_aligned": bench_aligned,
                    "gap_to_severe_pct": min(
                        [g for g in (gap_10d, gap_30d) if g is not None], default=None
                    ),
                    "is_suppressing": is_suppressing,
                    "risk_level": risk_level,
                    "status_tag": status_tag,
                }
            )

        prio = {"danger": 0, "warn": 1, "info": 2, "ok": 3}
        radar_rows.sort(
            key=lambda x: (
                prio.get(x["risk_level"], 9),
                0 if x["is_suppressing"] else 1,
                -(x["dev_10d_pct"] or 0.0),
            )
        )
        return radar_rows[:24]

    # =========================================================================
    # 5. 盘后核心梯队 1m 分时自动归档
    # =========================================================================
    async def archive_eod_focus_1m_bars(
        self, trade_date_str: str | None = None, max_symbols: int = 160
    ) -> dict[str, Any]:
        dt_now = datetime.now(CN_TZ)
        effective = trading_calendar.effective_data_trading_day(dt_now)
        target = date.fromisoformat(trade_date_str) if trade_date_str else effective
        if target > effective or not trading_calendar.is_trading_day(target):
            raise ValueError("请选择已开市的交易日")
        td_str = target.isoformat()
        historical = target != effective
        focus_syms: list[str] = ["000001.SH", "399001.SZ", "399006.SZ"]
        finalized = historical or target < dt_now.date() or trading_calendar.is_post_close_of_day(dt_now)
        if finalized:
            focus_syms.extend(await self._lake.run_async(
                self._lake.list_unfinished_focus_symbols, td_str, max_symbols,
            ))
        q_map = {}
        if historical:
            # 历史回补只使用当日池及当日成交额，避免以今日热股倒推昨日观察池。
            async with self._db.read_session() as session:
                symbols = await session.scalars(
                    select(LimitUpDailyRecord.symbol)
                    .where(LimitUpDailyRecord.trade_date == td_str)
                    .order_by(LimitUpDailyRecord.amount.desc(), LimitUpDailyRecord.symbol)
                    .limit(105)
                )
                focus_syms.extend(symbols)

            def historical_leaders():
                with self._lake.read_cursor() as conn:
                    rows = conn.execute(
                        "SELECT symbol FROM daily_bars WHERE trade_date = ? AND amount > 0 "
                        "ORDER BY amount DESC, symbol LIMIT 40",
                        [target],
                    ).fetchall()
                return [row[0] for row in rows]

            focus_syms.extend(await self._lake.run_async(historical_leaders))
        elif self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                pools = sl.get("pools") or {}
                for key in ("limit_up", "broken", "limit_down", "prev_limit_up"):
                    for it in (pools.get(key) or [])[:35]:
                        if it.get("symbol"):
                            focus_syms.append(it["symbol"])
                for it in (sl.get("dragon_tiger") or [])[:25]:
                    if it.get("symbol"):
                        focus_syms.append(it["symbol"])
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘后分时归档读取四池跳过: {exc}")

        if not historical:
            q_map = await self._linkage._ensure_quote_map()
        if q_map:
            top_amt = sorted(q_map.values(), key=lambda q: q.amount, reverse=True)[:40]
            focus_syms.extend(q.symbol for q in top_amt)

        unique_syms = list(dict.fromkeys(focus_syms))[:max_symbols]
        sem = asyncio.Semaphore(8)
        all_rows: list[dict[str, Any]] = []

        async def _pull_1m(sym: str) -> list[dict[str, Any]]:
            is_idx = sym in ("000001.SH", "399001.SZ", "399006.SZ", "000688.SH")
            async with sem:
                try:
                    request = (
                        self._router.fetch_historical_minutes(sym, target, is_index=is_idx)
                        if historical
                        else self._router.fetch_period_bars(sym, period="1m", count=260, is_index=is_idx)
                    )
                    bars, _ = await asyncio.wait_for(request, timeout=7.0)
                except Exception:  # noqa: BLE001
                    return []
            if not bars:
                return []
            filtered = [
                b
                for b in bars
                if str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10] == td_str
                and float(_bar_field(b, "close", 0.0) or 0.0) > 0
            ]
            if not filtered:
                return []
            q = q_map.get(sym)
            prev_close = minute_reference_price(filtered[0], q.prev_close if q else 0.0)
            if prev_close <= 0:
                return []

            cum_vol = 0.0
            cum_amt = 0.0
            by_hhmm: dict[str, dict[str, Any]] = {}
            for b in filtered:
                hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
                if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                    continue
                if hhmm == "13:00":
                    hhmm = "13:01"
                c_px = float(_bar_field(b, "close", 0.0) or 0.0)
                o_px = float(_bar_field(b, "open", c_px) or c_px)
                h_px = float(_bar_field(b, "high", c_px) or c_px)
                l_px = float(_bar_field(b, "low", c_px) or c_px)
                vol = max(0.0, float(_bar_field(b, "volume", 0.0) or 0.0))
                raw_amt = _bar_field(b, "amount")
                amt = float(raw_amt) if (raw_amt is not None and float(raw_amt) > 0) else vol * c_px
                raw_vw = _bar_field(b, "vwap")
                if raw_vw is not None and float(raw_vw) > 0:
                    vwap_px = float(raw_vw)
                else:
                    cum_vol += vol
                    cum_amt += amt
                    vwap_px = (cum_amt / cum_vol) if cum_vol > 0 else c_px
                if vwap_px < c_px * 0.7 or vwap_px > c_px * 1.3:
                    vwap_px = c_px
                pct = round((c_px - prev_close) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
                by_hhmm[hhmm] = {
                    "trade_date": td_str,
                    "symbol": sym,
                    "hhmm": hhmm,
                    "open": round(o_px, 4),
                    "high": round(h_px, 4),
                    "low": round(l_px, 4),
                    "close": round(c_px, 4),
                    "volume": round(vol, 2),
                    "amount": round(amt, 2),
                    "vwap": round(vwap_px, 4),
                    "prev_close": prev_close,
                    "pct_chg": pct,
                }
            if finalized and "15:00" not in by_hhmm:
                return []
            return [by_hhmm[k] for k in sorted(by_hhmm)]

        batches = await asyncio.gather(*[_pull_1m(s) for s in unique_syms])
        for b in batches:
            all_rows.extend(b)

        written = 0
        if all_rows:
            written = await self._lake.run_async(self._lake.upsert_intraday_focus_bars, all_rows)
        await self._cache.invalidate_prefix("replay:post_market:")
        logger.info(
            f"[盘后分时归档] trade_date={td_str} 扫描 {len(unique_syms)} 标的，归档 {written} 条 1m 分时"
        )
        archived = sum(bool(batch) for batch in batches)
        return {
            "trade_date": td_str,
            "symbols": len(unique_syms),
            "archived_symbols": archived,
            "missing_symbols": [sym for sym, rows in zip(unique_syms, batches, strict=True) if not rows],
            "bars_written": written,
        }

    # =========================================================================
    # 6. 盘后分时联动复盘总成 + 六维核心观察池（并发加速 + 30s 缓存）
    # =========================================================================
    async def get_post_market_replay(
        self,
        trade_date: str | None = None,
        concept: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_historical = target_td != effective_td
        clean_req_concept = normalize_theme_name(concept.strip()) if concept else ""

        replay_cache_key = f"replay:post_market:{target_td}:{observing.get()}:{clean_req_concept}"
        if now is None:
            ttl = (
                600.0
                if is_historical
                else (15.0 if trading_calendar.is_market_live(dt_now) else 300.0)
            )
            return await self._cache.get_or_swr(
                replay_cache_key,
                lambda: self._compute_post_market_replay_core(
                    dt_now=dt_now,
                    target_td=target_td,
                    is_historical=is_historical,
                    clean_req_concept=clean_req_concept,
                ),
                ttl_seconds=ttl,
                stale_ttl_seconds=3600.0,
            )
        return await self._compute_post_market_replay_core(
            dt_now=dt_now,
            target_td=target_td,
            is_historical=is_historical,
            clean_req_concept=clean_req_concept,
        )

    async def _compute_post_market_replay_core(
        self,
        *,
        dt_now: datetime,
        target_td: str,
        is_historical: bool,
        clean_req_concept: str,
    ) -> dict[str, Any]:
        async def _load_live_sl() -> dict[str, Any] | None:
            if is_historical or self._short_term is None:
                return None
            try:
                return await self._short_term.get_sentiment_and_ladder(exclude_st=True)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"复盘引擎读取实时四池跳过: {exc}")
                return None

        (sym_concepts, concept_syms, name_map, ind_map), sl_live = await asyncio.gather(
            self._linkage._load_concept_members_and_map(),
            _load_live_sl(),
        )

        limit_up_pool: list[dict[str, Any]] = []
        broken_pool: list[dict[str, Any]] = []
        limit_down_pool: list[dict[str, Any]] = []
        prev_lu_pool: list[dict[str, Any]] = []
        dragon_tiger: list[dict[str, Any]] = []
        lhb_date = target_td
        sentiment_summary: dict[str, Any] = {"score": 50.0, "stage": "混沌震荡"}

        if not is_historical and sl_live is not None:
            pools = sl_live.get("pools") or {}
            limit_up_pool = list(pools.get("limit_up") or [])
            broken_pool = list(pools.get("broken") or [])
            limit_down_pool = list(pools.get("limit_down") or [])
            prev_lu_pool = list(pools.get("prev_limit_up") or [])
            dragon_tiger = list(sl_live.get("dragon_tiger") or [])
            lhb_date = str(sl_live.get("lhb_trade_date") or sl_live.get("lhb_as_of") or target_td)[:10]
            sentiment_summary = dict(sl_live.get("sentiment") or sentiment_summary)
        elif is_historical:
            try:
                async with self._db.read_session() as sess:
                    recs = (
                        await sess.execute(
                            select(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date == target_td)
                        )
                    ).scalars().all()
                for r in recs:
                    row_d = {
                        "symbol": r.symbol,
                        "name": r.name or name_map.get(r.symbol, r.symbol),
                        "theme": normalize_theme_name(r.theme or ind_map.get(r.symbol, "A股")),
                        "continuous_boards": r.continuous_boards,
                        "first_seal_time": r.first_seal_time,
                        "seal_amount": r.seal_amount,
                        "price": r.price,
                        "pct_chg": r.pct_chg,
                        "turnover_rate": r.turnover_rate,
                        "amount": r.amount,
                        "broken_count": 0,
                    }
                    if r.pool_type == "limit_up":
                        limit_up_pool.append(row_d)
                    elif r.pool_type == "broken":
                        broken_pool.append(row_d)
                    elif r.pool_type == "limit_down":
                        limit_down_pool.append(row_d)
                sent_row = await self._lake.run_async(self._lake.get_sentiment_by_date, target_td)
                if sent_row:
                    sentiment_summary = sent_row
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"读取历史 {target_td} 涨跌停记录失败: {exc}")

        async def _seats_for_day():
            candidates = dragon_tiger
            if lhb_date != target_td or not candidates:
                if not self._short_term:
                    return {}
                candidates, disclosed = await self._short_term.get_lhb_seat_candidates(date.fromisoformat(target_td))
                if disclosed != target_td:
                    return {}
            return await self.sync_and_profile_lhb_seats(candidates, target_td, max_stocks=12)

        (
            sec_timeline_raw,
            sent_timeline,
            hot_rows,
            lhb_profiles,
            dual_flows_bundle,
            available_replay_dates,
            quote_map,
        ) = await asyncio.gather(
            self._lake.run_async(self._lake.get_intraday_sector_timeline, target_td, None),
            self._lake.run_async(self._lake.get_intraday_sentiment_timeline, target_td),
            self._linkage.sync_hot_rank(now=dt_now, force=False)
            if not is_historical
            else self._lake.run_async(self._lake.get_hot_rank_daily, target_td, 100),
            _seats_for_day(),
            self._linkage._fetch_dual_sector_flows(ind_map),
            self._lake.run_async(self._lake.list_focus_bar_dates, 30),
            self._linkage._ensure_quote_map(),
        )
        dual_sectors, stock_flow_map, _ = dual_flows_bundle

        sector_evolution = self._analyze_sector_intraday_evolution(
            sec_timeline_raw,
            dual_sectors,
            limit_up_pool,
            broken_pool,
            limit_down_pool,
            sym_concepts,
            concept_syms,
            quote_map,
        )

        replay_theme = clean_req_concept
        if not replay_theme and sector_evolution:
            # 优先挑选具备真实成分股映射的最强主线，避免默认分时复盘画布为空
            for ev in sector_evolution:
                _, p_syms = self._linkage._resolve_peer_symbols(ev["theme"], concept_syms)
                if len(p_syms) >= 2:
                    replay_theme = ev["theme"]
                    break
            if not replay_theme:
                replay_theme = sector_evolution[0]["theme"]
        takeover_events = self._detect_takeover_events(
            limit_up_pool, broken_pool, prev_lu_pool, sym_concepts
        )
        panic_reversals = self._detect_panic_reversals(limit_up_pool, sym_concepts, ind_map, quote_map)
        abnormal_cands = limit_up_pool[:35] + broken_pool[:15]

        # 并发执行共振复盘、压异动雷达、联动分时舱与大盘基准曲线，显著降低端到端延迟
        resonance_events, abnormal_radar, cockpit, index_curve = await asyncio.gather(
            self._analyze_resonance_and_propagation(
                target_td, limit_up_pool, sec_timeline_raw, sym_concepts
            ),
            self.compute_abnormal_and_suppress_radar(
                abnormal_cands, sym_concepts, effective_td=target_td
            ),
            self._linkage.get_sector_compare_cockpit(
                concept=replay_theme,
                trade_date=target_td,
                include_bars=True,
                now=dt_now,
            ),
            self._load_index_1m_curve(target_td, is_historical=is_historical),
        )

        watch_pool = await self._build_six_dim_watch_pool(
            target_td=target_td,
            sentiment_summary=sentiment_summary,
            limit_up_pool=limit_up_pool,
            broken_pool=broken_pool,
            dual_sectors=dual_sectors,
            stock_flow_map=stock_flow_map,
            lhb_profiles=lhb_profiles,
            hot_rows=hot_rows,
            takeover_events=takeover_events,
            resonance_events=resonance_events,
            abnormal_radar=abnormal_radar,
            sym_concepts=sym_concepts,
            ind_map=ind_map,
            quote_map=quote_map,
        )

        return {
            "as_of": dt_now.isoformat(timespec="seconds"),
            "trade_date": target_td,
            "lhb_trade_date": target_td if lhb_profiles else "",
            "is_historical": is_historical,
            "available_replay_dates": sorted({target_td, *available_replay_dates}, reverse=True)[:30],
            "sentiment": sentiment_summary,
            "sentiment_intraday_curve": sent_timeline,
            "replay_theme": replay_theme,
            "sector_evolution": sector_evolution[:12],
            "takeover_events": takeover_events[:8],
            "resonance_events": resonance_events[:10],
            "panic_reversals": panic_reversals[:8],
            "abnormal_suppress_radar": abnormal_radar[:15],
            "lhb_seat_profiles": list(lhb_profiles.values()),
            "replay_cockpit": cockpit,
            "index_benchmark_curve": index_curve,
            "high_recognition_watch_pool": watch_pool,
        }
