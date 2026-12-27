from __future__ import annotations

import asyncio
import statistics
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.http import Push2CooldownGuard, push2_cooldown_guard, shared_http_pool
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol
from app.providers.base import QuoteSnapshot
from app.storage.models import SecurityConcept

from .short_term_pools import limit_state
from .universe_common import (
    CURATED_CONCEPT_SEEDS,
    HISTOGRAM_BUCKETS,
    is_noise_concept,
)


class MarketUniverseEngineBreadthMixin:
    async def get_market_breadth_distribution(
        self,
        exclude_st: bool = True,
        exclude_bse: bool = False,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """计算全市场 11 档涨跌分布、涨跌幅中位数、真实涨跌停家数、黄白线剪刀差与成交集中度（OPT-09 / OPT-10 / DATA-FIX-05）。"""
        session = trading_calendar.get_session()
        day = trading_calendar.effective_data_trading_day()
        cache_key = f"universe:distribution:{exclude_st}:{exclude_bse}:{day}:{session.value}"
        is_live = trading_calendar.is_market_live()

        async def _load_pools() -> dict[str, Any] | None:
            if exclude_bse:
                return None
            cached_ak = await self._cache.get_stale("short_term:ak_four_pools")
            if cached_ak is None:
                get_prov = getattr(self._router, "get_provider", None)
                em_prov = get_prov("eastmoney") if callable(get_prov) else None
                if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
                    try:
                        td_fmt = trading_calendar.effective_data_trading_day().strftime("%Y%m%d")
                        fast_ak = await asyncio.wait_for(
                            em_prov.fetch_four_pools_fast(td_fmt, {}), timeout=2.2
                        )
                        if fast_ak.get("limit_up") or fast_ak.get("prev_limit_up"):
                            ak_ttl = 30.0 if is_live else 300.0
                            await self._cache.set(
                                "short_term:ak_four_pools",
                                fast_ak,
                                ttl_seconds=ak_ttl,
                                stale_ttl_seconds=900.0,
                            )
                            cached_ak = fast_ak
                    except Exception:  # noqa: BLE001
                        cached_ak = None
            return cached_ak

        async def _compute() -> dict[str, Any]:
            (quotes, source), (indices, _), cached_ak = await asyncio.gather(
                self.get_market_snapshot(force_refresh=force_refresh),
                self._router.fetch_spot_quotes(["000001.SH"]),
                _load_pools(),
            )
            sh_pct = next((q.pct_chg for q in indices if q.symbol == "000001.SH"), 0.0)
            return await asyncio.to_thread(
                self._summarize_distribution, quotes, source, sh_pct, cached_ak, exclude_st, exclude_bse,
            )

        return await self._cache.get_or_swr(
            cache_key, _compute, ttl_seconds=5.0 if is_live else 180.0,
            stale_ttl_seconds=5.0 if is_live else 180.0,
            force_refresh=force_refresh, validator=lambda data: bool(data.get("sample_count")),
        )

    @staticmethod
    def _summarize_distribution(
        quotes: list[QuoteSnapshot], source: str, sh_pct: float, cached_ak: dict[str, Any] | None,
        exclude_st: bool, exclude_bse: bool,
    ) -> dict[str, Any]:
        """纯计算移至工作线程，缓存与网络仍在事件循环操作。"""
        if not quotes:
            return {
                "data_status": "unavailable",
                "source": "unavailable",
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "sample_count": 0,
                "suspended_count": 0,
                "up_count": 0,
                "flat_count": 0,
                "down_count": 0,
                "up_ratio": 0.0,
                "total_amount_yi": 0.0,
                "median_pct": 0.0,
                "median_pct_chg": 0.0,
                "equal_weight_pct": 0.0,
                "white_line_pct": sh_pct,
                "yellow_line_pct": 0.0,
                "scissors_diff": 0.0,
                "structure_label": "全市场快照暂不可用",
                "yellow_white_scissors": {
                    "white_line_pct": round(sh_pct, 2),
                    "yellow_line_pct": 0.0,
                    "scissors_diff": 0.0,
                    "structure_label": "全市场快照暂不可用",
                },
                "limit_up_count": 0,
                "broken_board_count": 0,
                "limit_down_count": 0,
                "big_drawdown_count": 0,
                "top5_pct_turnover_share": 0.0,
                "crowding_warning": "",
                "crowding": {
                    "top5_pct_turnover_share": 0.0,
                    "crowding_warning": "",
                },
                "buckets": [{"label": b, "count": 0} for b in HISTOGRAM_BUCKETS],
            }

        active, is_live, st_lu_cnt, suspended_count = _filter_active_quotes(
            quotes, exclude_st, exclude_bse
        )

        bucket_counts = {b: 0 for b in HISTOGRAM_BUCKETS}
        up_cnt = 0
        flat_cnt = 0
        down_cnt = 0
        lu_cnt = 0
        zb_cnt = 0
        ld_cnt = 0
        big_drawdown_cnt = 0  # OPT-11 日内最高回撤 >= 10% 大面家数
        nuclear_drop_cnt = 0  # 超短核按钮数（跌幅 <= -7% 或跌停，覆盖一字跌停/低开闷杀）
        sky_to_floor_cnt = 0  # 天地板家数（触及涨停最终收/现处跌停）
        pcts: list[float] = []
        amounts: list[float] = []

        for q in active:
            pct = float(q.pct_chg)
            pcts.append(pct)
            amounts.append(max(0.0, float(q.amount)))

            if pct > 0.001:
                up_cnt += 1
            elif pct < -0.001:
                down_cnt += 1
            else:
                flat_cnt += 1

            intraday_dd = (q.high - q.price) / q.high * 100.0 if (q.high > 0 and q.price > 0) else 0.0
            if intraday_dd >= 10.0:
                big_drawdown_cnt += 1

            is_lu, is_ld, is_zb = limit_state(q)
            if is_ld or pct <= -7.0:
                nuclear_drop_cnt += 1
            if is_zb and is_ld:
                sky_to_floor_cnt += 1

            if is_zb:
                zb_cnt += 1
            if is_lu:
                lu_cnt += 1
                bucket_counts["涨停"] += 1
            elif is_ld:
                ld_cnt += 1
                bucket_counts["跌停"] += 1
            elif pct > 7.0:
                bucket_counts[">7%"] += 1
            elif pct > 5.0:
                bucket_counts["5~7%"] += 1
            elif pct > 3.0:
                bucket_counts["3~5%"] += 1
            elif pct > 0.001:
                bucket_counts["0~3%"] += 1
            elif pct >= -0.001:
                bucket_counts["平盘"] += 1
            elif pct >= -3.0:
                bucket_counts["0~-3%"] += 1
            elif pct >= -5.0:
                bucket_counts["-3~-5%"] += 1
            elif pct >= -7.0:
                bucket_counts["-5~-7%"] += 1
            else:
                bucket_counts["<-7%"] += 1

        n_total = len(active)
        up_ratio = round(up_cnt / n_total * 100.0, 1) if n_total else 0.0
        median_pct = round(statistics.median(pcts), 2) if pcts else 0.0
        eq_pct = round(sum(pcts) / n_total, 2) if n_total else 0.0

        # 黄白线剪刀差：黄线（全市场等权平均涨幅） - 白线（上证总市值加权涨幅）
        scissors = round(eq_pct - sh_pct, 2)
        if scissors >= 0.85:
            structure_label = "题材中小盘显著占优（黄线大幅跑赢白线）"
        elif scissors <= -0.85:
            structure_label = "权重护盘拉指数、个股分化承压（赚指数不赚钱）"
        elif sh_pct >= 0.4 and eq_pct >= 0.4:
            structure_label = "权重与题材大小盘共振上行"
        elif sh_pct <= -0.4 and eq_pct <= -0.4:
            structure_label = "全市场普跌退潮，严控仓位防守"
        else:
            structure_label = "大小盘结构均衡震荡"

        # OPT-10 成交额前 5% 头部吸金拥挤度计算
        total_amt = sum(amounts)
        top5_share = 0.0
        crowding_warning = ""
        if total_amt > 0 and n_total >= 20:
            sorted_amts = sorted(amounts, reverse=True)
            top_k = max(1, int(n_total * 0.05))
            top5_share = round(sum(sorted_amts[:top_k]) / total_amt * 100.0, 1)
            if top5_share >= 45.0:
                crowding_warning = f"前5%大成交股吸金占比达 {top5_share}%（极度虹吸拥挤，警惕高位抱团松动与流动性失血）"
            elif top5_share >= 39.0:
                crowding_warning = f"前5%大成交股成交占比 {top5_share}%（资金向核心容量票集中）"

        # 对齐连板情绪官方四池（冷启动未缓存时并发 ~80ms 预热一次），确保首页(/)任何时刻冷/热加载均与情绪页(/sentiment)零偏差
        lu_cnt, ld_cnt, zb_cnt = _reconcile_official_pools(
            active, cached_ak, exclude_st, exclude_bse, bucket_counts, lu_cnt, ld_cnt, zb_cnt
        )

        today = trading_calendar.effective_data_trading_day()
        observed_times = [
            ts.astimezone(CN_TZ) for q in active
            if (ts := q.exchange_timestamp) is not None and ts.tzinfo is not None
        ]
        oldest_observed = min(observed_times, default=None)
        last_observed = max(observed_times, default=None)
        fresh = (
            is_live and oldest_observed is not None and len(observed_times) == len(active)
            and oldest_observed.date() == today
            and 0 <= (datetime.now(CN_TZ) - oldest_observed).total_seconds() <= 90
        )
        payload = {
            "data_status": "live" if fresh else "cached",
            "source": source,
            "as_of": last_observed.strftime("%Y-%m-%d %H:%M:%S") if last_observed else "行情时间未核实",
            "sample_count": n_total,
            "market_counts": dict(Counter(q.symbol.rsplit(".", 1)[-1] for q in active)),
            "source_counts": dict(Counter(q.source or source for q in active)),
            "suspended_count": suspended_count,
            "up_count": up_cnt,
            "flat_count": flat_cnt,
            "down_count": down_cnt,
            "up_ratio": up_ratio,
            "total_amount_yi": round(total_amt / 1e8, 2),
            "median_pct": median_pct,
            "median_pct_chg": median_pct,
            "equal_weight_pct": eq_pct,
            "white_line_pct": round(sh_pct, 2),
            "yellow_line_pct": eq_pct,
            "scissors_diff": scissors,
            "structure_label": structure_label,
            "yellow_white_scissors": {
                "white_line_pct": round(sh_pct, 2),
                "yellow_line_pct": eq_pct,
                "scissors_diff": scissors,
                "structure_label": structure_label,
            },
            "exclude_st": exclude_st,
            "st_limit_up_count": st_lu_cnt,
            "limit_up_count": lu_cnt,
            "broken_board_count": zb_cnt,
            "limit_down_count": ld_cnt,
            "big_drawdown_count": big_drawdown_cnt,
            "nuclear_drop_count": nuclear_drop_cnt,
            "sky_to_floor_count": sky_to_floor_cnt,
            "top5_pct_turnover_share": top5_share,
            "crowding_warning": crowding_warning,
            "crowding": {
                "top5_pct_turnover_share": top5_share,
                "crowding_warning": crowding_warning,
            },
            "buckets": [{"label": b, "count": bucket_counts[b]} for b in HISTOGRAM_BUCKETS],
        }
        return payload

    async def persist_eod_snapshot_to_lake(self, *, allow_intraday: bool = True) -> dict[str, Any]:
        """每日收盘后将全市场 5300+ 股票当日真实快照一次性增量写入 DuckDB 数据湖（OPT-01）。"""
        # 保留 allow_intraday 入参兼容旧客户端，但绝不把半日 K 线写入收盘表。
        if not trading_calendar.is_post_close_of_day():
            session = trading_calendar.get_session()
            return {
                "trade_date": str(trading_calendar.previous_trading_day(trading_calendar.today_cn())),
                "synced_bars": 0,
                "synced_valuations": 0,
                "persisted_bars": 0,
                "persisted_valuations": 0,
                "source": "skipped_pre_market" if session in {
                    MarketSession.CLOSED, MarketSession.PRE_MARKET, MarketSession.AUCTION_CANCEL,
                    MarketSession.AUCTION_LOCKED, MarketSession.AUCTION_MATCH,
                } else "skipped_intraday",
            }
        trade_dt = trading_calendar.effective_data_trading_day()
        quotes, source = await self.get_market_snapshot(force_refresh=True, require_settled=True)
        quotes = list({q.symbol: q for q in quotes if q.is_final_for(trade_dt)}.values())
        if not quotes:
            return {
                "trade_date": str(trade_dt),
                "synced_bars": 0,
                "synced_valuations": 0,
                "persisted_bars": 0,
                "persisted_valuations": 0,
                "source": "unavailable",
            }
        bar_rows: list[dict[str, Any]] = []
        val_rows: list[dict[str, Any]] = []

        for q in quotes:
            is_susp = q.volume <= 0 and q.amount <= 0
            val_rows.append(
                {
                    "symbol": q.symbol,
                    "trade_date": trade_dt,
                    "name": q.name,
                    "close": q.price,
                    "pct_chg": q.pct_chg,
                    "amount": q.amount,
                    "turnover_rate": q.turnover_rate,
                    "volume_ratio": q.volume_ratio,
                    "pe_ttm": q.pe_ttm,
                    "pb": q.pb,
                    "total_mv": q.total_mv,
                    "circ_mv": q.circ_mv,
                    "is_st": "ST" in q.name.upper(),
                    "is_suspended": is_susp,
                }
            )
            if not is_susp and q.open > 0 and q.high > 0 and q.low > 0 and q.price > 0:
                bar_rows.append(
                    {
                        "symbol": q.symbol,
                        "trade_date": trade_dt,
                        "open": q.open,
                        "high": q.high,
                        "low": q.low,
                        "close": q.price,
                        "volume": q.volume,
                        "amount": q.amount,
                        "pct_chg": q.pct_chg,
                        "turnover_rate": q.turnover_rate,
                        "adj_factor": 1.0,
                    }
                )

        prev_td = trading_calendar.previous_trading_day(trade_dt)
        quoted_prev = {q.symbol: q.prev_close for q in quotes}

        def _persist() -> tuple[int, int]:
            prior = self._lake.get_session_close_map(prev_td)
            compatible = [
                row for row in bar_rows
                if (sym := row["symbol"]) not in prior
                or (
                    quoted_prev[sym] > 0
                    and abs(prior[sym] - quoted_prev[sym]) / quoted_prev[sym] < 0.0015
                )
            ]
            return (
                self._lake.upsert_daily_bars(compatible, keep_existing=True),
                self._lake.upsert_valuation_snapshots(val_rows),
            )

        n_bars, n_vals = await self._lake.run_async(_persist)
        logger.info(
            f"[OPT-01 收盘全量落湖] {trade_dt}: 写入日K {n_bars} 只, 估值截面 {n_vals} 只 [source={source}]"
        )
        return {
            "trade_date": str(trade_dt),
            "synced_bars": n_bars,
            "synced_valuations": n_vals,
            "persisted_bars": n_bars,
            "persisted_valuations": n_vals,
            "source": source,
        }

    async def sync_security_concepts(
        self, max_concepts: int = 30, allow_network: bool = True
    ) -> dict[str, Any]:
        """盘后低频增量同步个股与核心细分题材/概念映射表并剔除噪音概念标签（OPT-23）。"""
        pairs: list[tuple[str, str, str]] = []  # (symbol, concept_code, concept_name)
        source = "curated_seed"

        if allow_network and not push2_cooldown_guard.is_cooling():
            try:
                client = shared_http_pool.get_client()
                resp = await client.get(
                    "https://push2.eastmoney.com/api/qt/clist/get",
                    params={
                        "pn": "1",
                        "pz": str(max(60, max_concepts * 2)),
                        "po": "1",
                        "np": "1",
                        "fltt": "2",
                        "invt": "2",
                        "fid": "f62",
                        "fs": "m:90+t:3+f:!50",
                        "fields": "f12,f14,f3,f62",
                    },
                    headers={"Referer": "https://quote.eastmoney.com/"},
                    timeout=httpx.Timeout(3.5, connect=1.8),
                )
                if resp.status_code == 200:
                    raw_concepts = ((resp.json().get("data") or {}).get("diff")) or []
                    picked: list[tuple[str, str]] = []
                    for item in raw_concepts:
                        c_code = str(item.get("f12") or "").strip()
                        c_name = str(item.get("f14") or "").strip()
                        if not c_code or is_noise_concept(c_name):
                            continue
                        picked.append((c_code, c_name))
                        if len(picked) >= max_concepts:
                            break

                    sem = asyncio.Semaphore(4)

                    async def _pull_members(b_code: str, b_name: str) -> list[tuple[str, str, str]]:
                        async with sem:
                            try:
                                r2 = await client.get(
                                    "https://push2.eastmoney.com/api/qt/clist/get",
                                    params={
                                        "pn": "1",
                                        "pz": "80",
                                        "po": "1",
                                        "np": "1",
                                        "fltt": "2",
                                        "invt": "2",
                                        "fid": "f6",
                                        "fs": f"b:{b_code}+f:!50",
                                        "fields": "f12,f13",
                                    },
                                    headers={"Referer": "https://quote.eastmoney.com/"},
                                    timeout=httpx.Timeout(3.0, connect=1.5),
                                )
                                if r2.status_code != 200:
                                    return []
                                diff = ((r2.json().get("data") or {}).get("diff")) or []
                                out_m: list[tuple[str, str, str]] = []
                                for m_row in diff:
                                    code_s = str(m_row.get("f12") or "").strip().zfill(6)
                                    mkt = int(m_row.get("f13") or 0)
                                    ex = "SH" if mkt == 1 else ("SZ" if mkt == 0 else "BJ")
                                    if len(code_s) == 6:
                                        out_m.append((f"{code_s}.{ex}", b_code, b_name))
                                return out_m
                            except Exception:  # noqa: BLE001
                                return []

                    if picked:
                        batches = await asyncio.gather(*[_pull_members(c, n) for c, n in picked])
                        for b in batches:
                            pairs.extend(b)
                        if pairs:
                            source = "eastmoney_concepts"
            except Exception as exc:  # noqa: BLE001
                if Push2CooldownGuard.is_disconnect_error(exc):
                    push2_cooldown_guard.mark_disconnected(f"universe_concepts:{exc}")
                logger.debug(f"同步东财细分概念板块跳过，使用核心主线种子: {exc}")

        if not pairs:
            for c_code, c_name, syms in CURATED_CONCEPT_SEEDS:
                if is_noise_concept(c_name):
                    continue
                for s in syms:
                    pairs.append((s, c_code, c_name))

        # 去重并再次过噪音黑名单后入库
        dedup: dict[tuple[str, str], str] = {}
        for sym, c_code, c_name in pairs:
            if is_noise_concept(c_name):
                continue
            dedup[(sym, c_code)] = c_name

        now_utc = datetime.now(UTC)
        async with self._db.session() as sess:
            if source == "eastmoney_concepts" and dedup:
                await sess.execute(delete(SecurityConcept))
                sess.add_all(
                    [
                        SecurityConcept(
                            symbol=sym,
                            concept_code=c_code,
                            concept_name=c_name,
                            updated_at=now_utc,
                        )
                        for (sym, c_code), c_name in dedup.items()
                    ]
                )
            else:
                existing_rows = (await sess.execute(select(SecurityConcept))).scalars().all()
                existing_map = {(r.symbol, r.concept_code): r for r in existing_rows}
                new_rows: list[SecurityConcept] = []
                for (sym, c_code), c_name in dedup.items():
                    existing = existing_map.get((sym, c_code))
                    if existing is None:
                        new_rows.append(
                            SecurityConcept(
                                symbol=sym,
                                concept_code=c_code,
                                concept_name=c_name,
                                updated_at=now_utc,
                            )
                        )
                    else:
                        existing.concept_name = c_name
                        existing.updated_at = now_utc
                if new_rows:
                    sess.add_all(new_rows)

        await self._cache.delete("intraday:symbol_concepts_map")
        logger.info(f"[OPT-23 细分概念映射同步] 写入 {len(dedup)} 条映射 [source={source}]")
        return {
            "source": source,
            "concept_count": len({v for v in dedup.values()}),
            "mapping_count": len(dedup),
        }


def _filter_active_quotes(quotes: list[QuoteSnapshot], exclude_st: bool, exclude_bse: bool):
    is_live = trading_calendar.is_market_live()
    active: list[QuoteSnapshot] = []
    suspended_count = 0
    st_lu_cnt = 0

    for q in quotes:
        q_board = normalize_symbol(q.symbol).board
        if q_board in (MarketBoard.ETF, MarketBoard.INDEX):
            continue
        is_st_q = "ST" in q.name.upper()
        if is_st_q and q.prev_close > 0 and q.price > 0:
            st_up, _ = calc_limit_prices(q.prev_close, q.symbol, q.name)
            if st_up > 0 and q.price >= st_up - 0.004 and float(q.pct_chg) > 0:
                st_lu_cnt += 1
        if exclude_st and is_st_q:
            continue
        if exclude_bse and q_board == MarketBoard.BSE:
            continue
        # 交易时段内成交量为 0 且今开为 0 视为停牌
        if (is_live or q.open == 0) and q.volume <= 0 and q.amount <= 0:
            suspended_count += 1
            continue
        active.append(q)
    return active, is_live, st_lu_cnt, suspended_count


def _reconcile_official_pools(
    active: list[QuoteSnapshot],
    cached_ak: dict[str, Any] | None,
    exclude_st: bool,
    exclude_bse: bool,
    bucket_counts,
    lu_cnt,
    ld_cnt,
    zb_cnt,
):
    if not exclude_bse:
        if isinstance(cached_ak, dict) and cached_ak.get("limit_up"):

            def _non_st(rows_p: list[dict[str, Any]]) -> list[dict[str, Any]]:
                if not exclude_st:
                    return rows_p
                return [x for x in rows_p if "ST" not in str(x.get("name") or "").upper()]

            ak_lu = {x["symbol"] for x in _non_st(cached_ak.get("limit_up") or [])}
            ak_zb = {x["symbol"] for x in _non_st(cached_ak.get("broken") or [])}
            ak_dt = {x["symbol"] for x in _non_st(cached_ak.get("limit_down") or [])}
            for q in active:
                if normalize_symbol(q.symbol).board != MarketBoard.BSE:
                    continue
                is_lu, is_ld, is_zb = limit_state(q)
                if is_lu:
                    ak_lu.add(q.symbol)
                if is_zb:
                    ak_zb.add(q.symbol)
                if is_ld:
                    ak_dt.add(q.symbol)
            lu_delta = len(ak_lu) - lu_cnt
            ld_delta = len(ak_dt) - ld_cnt
            lu_cnt = len(ak_lu)
            zb_cnt = len(ak_zb - ak_lu)
            ld_cnt = len(ak_dt)
            bucket_counts["涨停"] = lu_cnt
            bucket_counts[">7%"] = max(0, bucket_counts[">7%"] - lu_delta)
            bucket_counts["跌停"] = ld_cnt
            bucket_counts["<-7%"] = max(0, bucket_counts["<-7%"] - ld_delta)
    return lu_cnt, ld_cnt, zb_cnt
