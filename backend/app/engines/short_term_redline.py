from __future__ import annotations

import asyncio
from bisect import bisect_right
from datetime import date, timedelta
from typing import Any

from app.core.calendar import trading_calendar
from app.core.symbol import (
    MarketBoard,
    get_limit_pct,
    get_regulatory_benchmark,
    get_regulatory_benchmark_fallback,
    normalize_symbol,
)


class ShortTermEngineRedlineMixin:
    async def _compute_regulatory_redlines(
        self, limit_up_pool: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """按沪深交易所严重异常波动官方公式为全部 >=2 连板股 100% 覆盖测算 10日/30日偏离红线（FIX-03）。"""
        high_boards = [x for x in limit_up_pool if int(x.get("continuous_boards") or 1) >= 2]
        if not high_boards:
            return []

        eff_td = trading_calendar.effective_data_trading_day()
        inputs = [(x["symbol"], x.get("name"), x.get("price"), x["continuous_boards"]) for x in high_boards]
        cache_key = f"short_term:reg_redline:{eff_td}:{inputs!r}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 1. 预拉取所涉及的基准指数近 45 交易日收盘序列（按 trade_date 映射，并融合盘中实时指数价）
        eff_td_str = eff_td.isoformat()
        prev_td_str = trading_calendar.previous_trading_day(eff_td).isoformat()

        bench_syms = sorted({get_regulatory_benchmark(x["symbol"]) for x in high_boards})
        live_bench_px: dict[str, float] = {}
        if bench_syms:
            try:
                candidates = set(bench_syms) | {get_regulatory_benchmark_fallback(s) for s in bench_syms}
                b_quotes, _ = await self._router.fetch_spot_quotes(sorted(candidates))
                for bq in b_quotes:
                    if bq.price and bq.price > 0:
                        live_bench_px[bq.symbol] = float(bq.price)
            except Exception:  # noqa: BLE001
                pass

        actual_benchmarks: dict[str, str] = {}
        bench_maps: dict[str, dict[str, float]] = {}
        bench_dates_sorted: dict[str, list[str]] = {}
        for b_sym in bench_syms:
            b_df = await self._lake.run_async(
                lambda bs=b_sym: self._lake.get_daily_bars(bs, limit=45, is_index=True, adjust="none")
            )
            actual_b_sym = b_sym
            if (b_df.is_empty() or len(b_df) < 12) and self._market_sync is not None:
                try:
                    b_df, _ = await self._market_sync.ensure_daily_bars(b_sym, lookback_days=75, limit=45)
                except Exception:  # noqa: BLE001
                    pass
            if b_df.is_empty() or len(b_df) < 12:
                fb_sym = get_regulatory_benchmark_fallback(b_sym)
                if fb_sym != b_sym:
                    b_df = await self._lake.run_async(
                        lambda fs=fb_sym: self._lake.get_daily_bars(fs, limit=45, is_index=True, adjust="none")
                    )
                    actual_b_sym = fb_sym
            if not b_df.is_empty():
                b_map = {
                    str(r["trade_date"])[:10]: float(r["close"])
                    for r in b_df.select(["trade_date", "close"]).to_dicts()
                    if r.get("close") is not None and float(r["close"]) > 0
                }
                if b_map:
                    b_latest_dt = max(b_map.keys())
                    actual_benchmarks[b_sym] = actual_b_sym
                    live_px_b = live_bench_px.get(actual_b_sym)
                    if live_px_b and b_latest_dt >= prev_td_str:
                        b_map[eff_td_str] = live_px_b
                    bench_maps[b_sym] = b_map
                    bench_dates_sorted[b_sym] = sorted(b_map.keys())

        # 2. 单次 DuckDB 批量查询全部连板股日线（卸载至 DuckDB 线程池）
        hb_syms = [x["symbol"] for x in high_boards if normalize_symbol(x["symbol"]).board != MarketBoard.BSE]
        batch_dfs = (
            await self._lake.run_async(
                lambda: self._lake.get_daily_bars_batch(hb_syms, limit_per_symbol=45)
            )
            if hb_syms
            else {}
        )
        missing_syms = [s for s in hb_syms if s not in batch_dfs or len(batch_dfs[s]) < 12]
        if missing_syms and self._market_sync is not None:
            sem = asyncio.Semaphore(8)

            async def _fill_bar(sym_fill: str) -> tuple[str, Any]:
                async with sem:
                    try:
                        df_new, _ = await asyncio.wait_for(
                            self._market_sync.ensure_daily_bars(sym_fill, lookback_days=75, limit=45),
                            timeout=5.0,
                        )
                        return sym_fill, df_new
                    except Exception:  # noqa: BLE001
                        return sym_fill, batch_dfs.get(sym_fill)

            filled_pairs = await asyncio.gather(*[_fill_bar(s) for s in missing_syms])
            for s_k, df_v in filled_pairs:
                if df_v is not None and not df_v.is_empty():
                    batch_dfs[s_k] = df_v

        def _lookup_bench_close(b_sym_k: str, target_dt: str) -> float | None:
            b_map_k = bench_maps.get(b_sym_k)
            b_dts_k = bench_dates_sorted.get(b_sym_k)
            if not b_map_k or not b_dts_k:
                return None
            if target_dt in b_map_k:
                return b_map_k[target_dt]
            pos = bisect_right(b_dts_k, target_dt) - 1
            if pos >= 0:
                return b_map_k[b_dts_k[pos]]
            return b_map_k[b_dts_k[0]]

        watch_items: list[dict[str, Any]] = []
        _evaluate_redlines(
            high_boards,
            batch_dfs,
            actual_benchmarks,
            bench_dates_sorted,
            eff_td_str,
            prev_td_str,
            _lookup_bench_close,
            watch_items,
        )

        watch_items.sort(key=lambda x: x["dev_10d_pct"], reverse=True)
        await self._cache.set(cache_key, watch_items, ttl_seconds=60.0)
        return watch_items

    async def compute_abnormal_fluctuation_sandbox(
        self, raw_symbol: str, *, hypothetical_bench_pct: float = 0.0
    ) -> dict[str, Any]:
        """精准「压异动」未来 5 日滚动沙盘推演器：严格按沪深北官方基准计算 3日/10日/30日偏离、10日4次异动计数与 T+0..T+4 滚动红线触发价。"""
        norm = normalize_symbol(raw_symbol)
        sym = norm.standard
        b_sym = get_regulatory_benchmark(sym)
        actual_bench = b_sym

        s_df, b_df = await self._lake.run_async(
            lambda: (
                self._lake.get_daily_bars(sym, limit=45, adjust="qfq"),
                self._lake.get_daily_bars(b_sym, limit=45, is_index=True, adjust="none"),
            )
        )
        if (s_df.is_empty() or len(s_df) < 12) and self._market_sync is not None:
            try:
                s_df, _ = await self._market_sync.ensure_daily_bars(sym, lookback_days=75, limit=45)
            except Exception:  # noqa: BLE001
                pass
        if (b_df.is_empty() or len(b_df) < 12) and self._market_sync is not None:
            try:
                b_df, _ = await self._market_sync.ensure_daily_bars(b_sym, lookback_days=75, limit=45)
            except Exception:  # noqa: BLE001
                pass
        if b_df.is_empty() or len(b_df) < 12:
            fb = get_regulatory_benchmark_fallback(b_sym)
            if fb != b_sym:
                b_df = await self._lake.run_async(
                    lambda: self._lake.get_daily_bars(fb, limit=45, is_index=True, adjust="none")
                )
                actual_bench = fb

        spot_q = None
        bench_q = None
        try:
            qs, _ = await self._router.fetch_spot_quotes([sym, actual_bench])
            for q in qs:
                if q.symbol == sym:
                    spot_q = q
                elif q.symbol == actual_bench:
                    bench_q = q
        except Exception:  # noqa: BLE001
            pass

        name_map, _ = await self._get_name_industry_maps()
        stock_name = (spot_q.name if spot_q else "") or name_map.get(sym, sym)
        is_st = "ST" in stock_name.upper()
        lim_pct = get_limit_pct(sym, stock_name)
        three_day_th = 40.0 if norm.board == MarketBoard.BSE else (30.0 if norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR) else (12.0 if is_st else 20.0))

        if s_df.is_empty() or b_df.is_empty():
            return {
                "symbol": sym,
                "name": stock_name,
                "benchmark": b_sym,
                "actual_benchmark": actual_bench,
                "data_status": "unavailable",
                "message": "日线历史数据不足，请先同步数据湖后再进行压异动沙盘推演。",
                "projections": [],
            }

        stk_map = {
            str(r["trade_date"])[:10]: float(r["close"])
            for r in s_df.select(["trade_date", "close"]).to_dicts()
            if r.get("close") and float(r["close"]) > 0
        }
        b_map = {
            str(r["trade_date"])[:10]: float(r["close"])
            for r in b_df.select(["trade_date", "close"]).to_dicts()
            if r.get("close") and float(r["close"]) > 0
        }
        eff_td_str = trading_calendar.effective_data_trading_day().isoformat()
        if spot_q and spot_q.price > 0:
            stk_map[eff_td_str] = float(spot_q.price)
        if bench_q and bench_q.price > 0:
            b_map[eff_td_str] = float(bench_q.price)

        stk_dates = sorted(stk_map.keys())
        b_dates = sorted(b_map.keys())
        cur_dt = stk_dates[-1]
        cur_p = stk_map[cur_dt]

        def _b_close(dt_s: str) -> float | None:
            if dt_s in b_map:
                return b_map[dt_s]
            pos = bisect_right(b_dates, dt_s) - 1
            return b_map[b_dates[pos]] if pos >= 0 else (b_map[b_dates[0]] if b_dates else None)

        i_cur = _b_close(cur_dt) or 1.0
        # 1) 统计近 10 日内连续 3 日每日偏离代数和达标的异动次数（10日4次触发严重异动）
        daily_devs: list[tuple[str, float]] = []
        for idx in range(1, len(stk_dates)):
            d0, d1 = stk_dates[idx - 1], stk_dates[idx]
            p0, p1 = stk_map[d0], stk_map[d1]
            b0, b1 = _b_close(d0), _b_close(d1)
            if p0 > 0 and b0 and b1 and b0 > 0:
                daily_devs.append((d1, ((p1 / p0 - 1.0) - (b1 / b0 - 1.0)) * 100.0))
        recent_10_devs = daily_devs[-10:]
        abn_3d_count = 0
        i_scan = 0
        while i_scan + 2 < len(recent_10_devs):
            s3 = recent_10_devs[i_scan][1] + recent_10_devs[i_scan + 1][1] + recent_10_devs[i_scan + 2][1]
            if s3 >= three_day_th:
                abn_3d_count += 1
                i_scan += 3  # 交易所异动不重叠重复计数
            else:
                i_scan += 1
        cur_3d_dev = round(sum(x[1] for x in daily_devs[-3:]), 2) if len(daily_devs) >= 3 else 0.0

        # 2) 当前最大 10日/30日偏离
        cur_dev10 = max(
            (
                ((cur_p / stk_map[stk_dates[-1 - k]] - 1.0) - (i_cur / (_b_close(stk_dates[-1 - k]) or i_cur) - 1.0)) * 100.0
                for k in range(1, min(11, len(stk_dates)))
                if stk_map[stk_dates[-1 - k]] > 0
            ),
            default=0.0,
        )
        cur_dev30 = max(
            (
                ((cur_p / stk_map[stk_dates[-1 - k]] - 1.0) - (i_cur / (_b_close(stk_dates[-1 - k]) or i_cur) - 1.0)) * 100.0
                for k in range(1, min(31, len(stk_dates)))
                if stk_map[stk_dates[-1 - k]] > 0
            ),
            default=0.0,
        )

        # 3) 未来 T+0 ~ T+4 滚动基数沙盘推演（假设未来每日基准指数变动 hypothetical_bench_pct%）
        bench_step = 1.0 + float(hypothetical_bench_pct) / 100.0
        projections: list[dict[str, Any]] = []
        future_td = date.fromisoformat(cur_dt)
        for offset in range(0, 5):
            if offset > 0:
                future_td = future_td + timedelta(days=1)
                while not trading_calendar.is_trading_day(future_td):
                    future_td += timedelta(days=1)
            est_bench = i_cur * (bench_step ** offset)
            # 在 T+offset 时，过去 10 日窗口覆盖历史序列末尾 (10 - offset) 个收盘日作为候选基数
            look10 = max(1, 10 - offset)
            look30 = max(1, 30 - offset)
            trig10_list: list[tuple[float, str, float]] = []
            for k in range(0, min(look10, len(stk_dates))):
                dt_k = stk_dates[-1 - k]
                p_k = stk_map[dt_k]
                b_k = _b_close(dt_k)
                if p_k > 0 and b_k and b_k > 0:
                    idx_r = est_bench / b_k - 1.0
                    trig10_list.append((round(p_k * (2.0 + idx_r), 2), dt_k, p_k))
            trig30_list: list[tuple[float, str]] = []
            for k in range(0, min(look30, len(stk_dates))):
                dt_k = stk_dates[-1 - k]
                p_k = stk_map[dt_k]
                b_k = _b_close(dt_k)
                if p_k > 0 and b_k and b_k > 0:
                    idx_r = est_bench / b_k - 1.0
                    trig30_list.append((round(p_k * (3.0 + idx_r), 2), dt_k))

            bind10_px, bind10_dt, bind10_base = min(trig10_list, key=lambda t: t[0]) if trig10_list else (0.0, "", 0.0)
            bind30_px, bind30_dt = min(trig30_list, key=lambda t: t[0]) if trig30_list else (0.0, "")
            binding_px = min([x for x in (bind10_px, bind30_px) if x > 0], default=0.0)
            safe_close_px = round(max(0.01, binding_px - 0.01), 2) if binding_px > 0 else 0.0
            max_safe_pct = round((safe_close_px / cur_p - 1.0) * 100.0, 2) if (cur_p > 0 and safe_close_px > 0) else 0.0
            lu_est_px = round(cur_p * ((1.0 + lim_pct) ** max(1, offset)), 2) if offset > 0 else round(cur_p * (1.0 + lim_pct), 2)
            projections.append(
                {
                    "offset_label": "今日(T+0)" if offset == 0 else f"T+{offset}",
                    "trade_date": future_td.isoformat(),
                    "binding_base_date_10d": bind10_dt,
                    "binding_base_close_10d": round(bind10_base, 2),
                    "trigger_price_10d": bind10_px,
                    "trigger_price_30d": bind30_px,
                    "binding_trigger_price": binding_px,
                    "safe_max_close": safe_close_px,
                    "safe_gain_from_now_pct": max_safe_pct,
                    "would_trigger_on_limit_up": bool(binding_px > 0 and lu_est_px >= binding_px),
                }
            )

        return {
            "symbol": sym,
            "name": stock_name,
            "benchmark": b_sym,
            "actual_benchmark": actual_bench,
            "limit_pct": round(lim_pct * 100.0, 0),
            "current_price": round(cur_p, 2),
            "current_dev_3d_pct": cur_3d_dev,
            "three_day_threshold_pct": three_day_th,
            "abnormal_3d_count_in_10d": abn_3d_count,
            "current_dev_10d_pct": round(cur_dev10, 2),
            "current_dev_30d_pct": round(cur_dev30, 2),
            "hypothetical_bench_pct": round(float(hypothetical_bench_pct), 2),
            "data_status": "live",
            "projections": projections,
        }


def _evaluate_redlines(
    high_boards,
    batch_dfs,
    actual_benchmarks: dict[str, str],
    bench_dates_sorted: dict[str, list[str]],
    eff_td_str,
    prev_td_str,
    _lookup_bench_close,
    watch_items: list[dict[str, Any]],
) -> None:
    for item in high_boards:
        sym = item["symbol"]
        norm = normalize_symbol(sym)
        if norm.board == MarketBoard.BSE:
            continue
        b_sym = get_regulatory_benchmark(sym)
        b_dts = bench_dates_sorted.get(b_sym) or []
        s_df = batch_dfs.get(sym)
        if s_df is None or s_df.is_empty() or len(s_df) < 2 or len(b_dts) < 2:
            continue

        stk_map = {
            str(r["trade_date"])[:10]: float(r["close"])
            for r in s_df.select(["trade_date", "close"]).to_dicts()
            if r.get("close") is not None and float(r["close"]) > 0
        }
        if len(stk_map) < 2:
            continue

        s_latest_dt = max(stk_map.keys())
        b_latest_dt = b_dts[-1]
        cur_p_input = float(item.get("price") or 0.0)
        # 当本地 K 线已覆盖至昨收且处于当日交易/盘后时段，将当日实时价融合为末点
        if max(s_latest_dt, b_latest_dt) >= prev_td_str and cur_p_input > 0:
            cur_dt = eff_td_str
            stk_map[cur_dt] = cur_p_input
        else:
            cur_dt = s_latest_dt
            if cur_p_input > 0:
                stk_map[cur_dt] = cur_p_input

        stk_dates = sorted(stk_map.keys())
        cur_p = stk_map[cur_dt]
        i_cur = _lookup_bench_close(b_sym, cur_dt)
        if i_cur is None or i_cur <= 0:
            continue

        # 交易所官方规则：连续 10 / 30 个交易日内任意子区间累计涨幅偏离值触及 100% / 200% 即触发严重异动
        dev_10d = -999.0
        trigger_10d = 0.0
        for k in range(1, min(11, len(stk_dates))):
            dt_k = stk_dates[-1 - k]
            p_k = stk_map[dt_k]
            i_k = _lookup_bench_close(b_sym, dt_k)
            if p_k > 0 and i_k and i_k > 0:
                idx_r = i_cur / i_k - 1.0
                dv = (cur_p / p_k - 1.0 - idx_r) * 100.0
                trig = round(p_k * (2.0 + idx_r), 2)
                if dv > dev_10d:
                    dev_10d = round(dv, 2)
                    trigger_10d = trig
        if dev_10d <= -900:
            continue

        dev_30d = 0.0
        for k in range(1, min(31, len(stk_dates))):
            dt_k = stk_dates[-1 - k]
            p_k = stk_map[dt_k]
            i_k = _lookup_bench_close(b_sym, dt_k)
            if p_k > 0 and i_k and i_k > 0:
                dv30 = (cur_p / p_k - 1.0 - (i_cur / i_k - 1.0)) * 100.0
                if dv30 > dev_30d:
                    dev_30d = round(dv30, 2)

        # 明日（T+1）10日滚动窗口自动剔除过期基数日，取未来 1..9 日最小触发价作为明日精确压异动红线
        tmr_trigger_10d = trigger_10d
        cand_tmr: list[float] = []
        for k in range(0, min(10, len(stk_dates))):
            dt_k = stk_dates[-1 - k]
            p_k = stk_map[dt_k]
            i_k = _lookup_bench_close(b_sym, dt_k)
            if p_k > 0 and i_k and i_k > 0:
                cand_tmr.append(round(p_k * (2.0 + (i_cur / i_k - 1.0)), 2))
        if cand_tmr:
            tmr_trigger_10d = min(cand_tmr)

        lim_pct = get_limit_pct(sym, item["name"])
        next_lu_price = round(cur_p * (1.0 + lim_pct), 2)
        room_10d = max(0.0, round(100.0 - dev_10d, 2))

        if dev_10d >= 98.0 or dev_30d >= 198.0:
            alert_label = "已触严重异动红线"
            severity = "red"
        elif next_lu_price >= tmr_trigger_10d or dev_30d >= 175.0:
            alert_label = "明日涨停触红线"
            severity = "yellow"
        else:
            alert_label = f"余{room_10d:.0f}%偏离空间"
            severity = "green"

        watch_items.append(
            {
                "symbol": sym,
                "name": item["name"],
                "continuous_boards": item["continuous_boards"],
                "price": cur_p,
                "benchmark": b_sym,
                "actual_benchmark": actual_benchmarks[b_sym],
                "dev_10d_pct": dev_10d,
                "dev_30d_pct": dev_30d,
                "room_to_100_pct": room_10d,
                "trigger_price_10d": tmr_trigger_10d,
                "alert_label": alert_label,
                "severity": severity,
            }
        )
