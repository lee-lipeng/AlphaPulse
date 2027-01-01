from __future__ import annotations

import asyncio
import math
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, select

from app.core.cache_keys import CacheKeys
from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.http import Push2CooldownGuard, push2_cooldown_guard, shared_http_pool
from app.core.symbol import MarketBoard, normalize_symbol
from app.providers.base import QuoteSnapshot
from app.storage.models import SecurityConcept

from .short_term_pools import PRICE_TOLERANCE, LimitState, limit_state
from .universe_common import (
    CURATED_CONCEPT_SEEDS,
    HISTOGRAM_BUCKETS,
    is_noise_concept,
)

_NO_TRADE_NOTE = "无成交表示行情中成交量和成交额均未报正值，仅凭行情无法确认停牌。"


@dataclass(slots=True)
class _BreadthSample:
    """快照中的股票按 ST、北交所、无成交、无效行情的顺序排除，每只股票只计入一个原因。"""

    is_live: bool
    active: list[QuoteSnapshot] = field(default_factory=list)
    snapshot_count: int = 0
    excluded_st_count: int = 0
    excluded_bse_count: int = 0
    no_trade_count: int = 0
    invalid_quote_count: int = 0
    st_limit_up_count: int = 0


class MarketUniverseEngineBreadthMixin:
    async def get_market_breadth_distribution(
        self,
        exclude_st: bool = True,
        exclude_bse: bool = False,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """计算行情快照的 11 档涨跌分布、涨跌幅中位数、涨跌停家数、黄白线剪刀差与成交集中度。"""
        session = trading_calendar.get_session()
        day = trading_calendar.effective_data_trading_day()
        cache_key = f"universe:distribution:{exclude_st}:{exclude_bse}:{day}:{session.value}"
        is_live = trading_calendar.is_market_live()

        async def _load_pools() -> dict[str, Any] | None:
            # 9:25 前有效交易日仍是昨天，不能把昨日专题池套在今日试盘上。
            if exclude_bse or session in (MarketSession.AUCTION_CANCEL, MarketSession.AUCTION_LOCKED):
                return None
            td_fmt = day.strftime("%Y%m%d")
            key = CacheKeys.four_pools(td_fmt, session.value)
            cached_ak = None if force_refresh else await self._cache.get(key)
            if cached_ak is None:
                get_prov = getattr(self._router, "get_provider", None)
                em_prov = get_prov("eastmoney") if callable(get_prov) else None
                if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
                    try:
                        fast_ak = await asyncio.wait_for(
                            em_prov.fetch_four_pools_fast(td_fmt, {}), timeout=2.2
                        )
                        if fast_ak.get("limit_up") or fast_ak.get("prev_limit_up"):
                            ak_ttl = 30.0 if is_live else 300.0
                            await self._cache.set(key, fast_ak, ttl_seconds=ak_ttl)
                            cached_ak = fast_ak
                    except Exception:  # noqa: BLE001
                        cached_ak = None
            return cached_ak

        async def _load_sh_pct() -> float | None:
            # 指数缺失只影响黄白线比较，不能让整批股票失效或把缺失填成平盘。
            try:
                indices, _ = await asyncio.wait_for(self._router.fetch_spot_quotes(["000001.SH"]), timeout=3.5)
            except Exception as exc:  # noqa: BLE001
                logger.debug("涨跌分布暂缺上证指数 {}", type(exc).__name__)
                return None
            now = datetime.now(CN_TZ)
            for q in indices:
                if q.symbol != "000001.SH" or not _valid_quote(q):
                    continue
                ts = q.exchange_timestamp
                if ts is None or ts.tzinfo is None or ts.astimezone(CN_TZ).date() != day or ts > now:
                    continue
                if is_live and (now - ts).total_seconds() > 90:
                    continue
                if trading_calendar.is_post_close_of_day() and not q.has_closing_price_for(day):
                    continue
                return round(q.pct_chg, 2)
            return None

        async def _compute() -> dict[str, Any]:
            (quotes, source), sh_pct, cached_ak = await asyncio.gather(
                self.get_market_snapshot(force_refresh=force_refresh), _load_sh_pct(), _load_pools(),
            )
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
        quotes: list[QuoteSnapshot], source: str, sh_pct: float | None, cached_ak: dict[str, Any] | None,
        exclude_st: bool, exclude_bse: bool,
    ) -> dict[str, Any]:
        """纯计算移至工作线程，缓存与网络仍在事件循环操作。"""
        sample = _filter_active_quotes(quotes, exclude_st, exclude_bse)
        active = sample.active
        scope = {
            "st_scope": "剔除 ST" if exclude_st else "含 ST",
            "snapshot_count": sample.snapshot_count,
            "exclude_st": exclude_st,
            "excluded_st_count": sample.excluded_st_count,
            "exclude_bse": exclude_bse,
            "excluded_bse_count": sample.excluded_bse_count,
            "no_trade_note": _NO_TRADE_NOTE,
            "no_trade_count": sample.no_trade_count,
            "invalid_quote_count": sample.invalid_quote_count,
            "sample_count": len(active),
        }
        if not active:
            reason = "筛选后无有效样本" if sample.snapshot_count else "全市场快照暂不可用"
            return {
                **scope,
                "data_status": "unavailable",
                "source": source if sample.snapshot_count else "unavailable",
                "limit_pool_matched_count": 0,
                "as_of": "行情时间未核实",
                "up_count": 0,
                "flat_count": 0,
                "down_count": 0,
                "up_ratio": None,
                "total_amount_yi": None,
                "median_pct": None,
                "median_pct_chg": None,
                "equal_weight_pct": None,
                "white_line_pct": sh_pct,
                "yellow_line_pct": None,
                "scissors_diff": None,
                "structure_label": reason,
                "yellow_white_scissors": {
                    "white_line_pct": sh_pct,
                    "yellow_line_pct": None,
                    "scissors_diff": None,
                    "structure_label": reason,
                },
                "limit_up_count": 0,
                "broken_board_count": 0,
                "limit_down_count": 0,
                "big_drawdown_count": 0,
                "top5_pct_turnover_share": None,
                "crowding_warning": "",
                "crowding": {
                    "top5_pct_turnover_share": None,
                    "crowding_warning": "",
                },
                "buckets": [{"label": b, "count": 0} for b in HISTOGRAM_BUCKETS],
            }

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

        today = trading_calendar.effective_data_trading_day()
        now = datetime.now(CN_TZ)
        pools = _pool_evidence(cached_ak)
        matched = 0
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

            # 每只股票只按本次报价进入一档。专题池逐证券核对，不能把不同时点的总数拼入分布。
            state = limit_state(q)
            if _matches_pool(q, pools.get(q.symbol), state, today, now, sample.is_live):
                matched += 1
            is_lu, is_ld, is_zb = state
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
        up_ratio = round(up_cnt / n_total * 100.0, 1)
        median_pct = round(statistics.median(pcts), 2)
        eq_pct = round(sum(pcts) / n_total, 2)

        # 黄白线剪刀差：黄线（全市场等权平均涨幅） - 白线（上证总市值加权涨幅）
        scissors = round(eq_pct - sh_pct, 2) if sh_pct is not None else None
        if scissors is None:
            structure_label = "上证指数行情未核实，无法比较黄白线"
        elif scissors >= 0.85:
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
        # 只有成交量的股票可计涨跌，但样本总成交额和集中度无法由不完整的金额求得。
        total_amt = sum(amounts) if all(amounts) else None
        top5_share = None
        crowding_warning = ""
        if total_amt and n_total >= 20:
            sorted_amts = sorted(amounts, reverse=True)
            top_k = max(1, int(n_total * 0.05))
            top5_share = round(sum(sorted_amts[:top_k]) / total_amt * 100.0, 1)
            if top5_share >= 45.0:
                crowding_warning = f"前5%大成交股吸金占比达 {top5_share}%（极度虹吸拥挤，警惕高位抱团松动与流动性失血）"
            elif top5_share >= 39.0:
                crowding_warning = f"前5%大成交股成交占比 {top5_share}%（资金向核心容量票集中）"

        observed_times = [
            ts.astimezone(CN_TZ) for q in active
            if (ts := q.exchange_timestamp) is not None and ts.tzinfo is not None
        ]
        oldest_observed = min(observed_times, default=None)
        last_observed = max(observed_times, default=None)
        fresh = (
            sample.is_live and oldest_observed is not None and len(observed_times) == len(active)
            and last_observed is not None and last_observed <= now
            and oldest_observed.date() == today
            and (now - oldest_observed).total_seconds() <= 90
        )
        payload = {
            **scope,
            "data_status": "live" if fresh else "cached",
            "source": source,
            "as_of": last_observed.strftime("%Y-%m-%d %H:%M:%S") if last_observed else "行情时间未核实",
            "market_counts": dict(Counter(q.symbol.rsplit(".", 1)[-1] for q in active)),
            "source_counts": dict(Counter(q.source or source for q in active)),
            "up_count": up_cnt,
            "flat_count": flat_cnt,
            "down_count": down_cnt,
            "up_ratio": up_ratio,
            "total_amount_yi": round(total_amt / 1e8, 2) if total_amt is not None else None,
            "median_pct": median_pct,
            "median_pct_chg": median_pct,
            "equal_weight_pct": eq_pct,
            "white_line_pct": sh_pct,
            "yellow_line_pct": eq_pct,
            "scissors_diff": scissors,
            "structure_label": structure_label,
            "yellow_white_scissors": {
                "white_line_pct": sh_pct,
                "yellow_line_pct": eq_pct,
                "scissors_diff": scissors,
                "structure_label": structure_label,
            },
            "st_limit_up_count": sample.st_limit_up_count,
            "limit_pool_matched_count": matched,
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
        if self._market_sync is not None and self._db is not None:
            try:
                await self._market_sync.ensure_directory_for_close(trade_dt)
            except Exception as exc:
                logger.warning("当日证券名单更新失败，尝试最近一次在市名单 {}", type(exc).__name__)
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
            if not _valid_quote(q):
                continue
            no_trade = not q.has_trade_data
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
                    "no_trade": no_trade,
                }
            )
            if not no_trade and q.open > 0 and q.high > 0 and q.low > 0 and q.price > 0:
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

        def _persist() -> tuple[int, int, int, list[str]]:
            prior = self._lake.get_session_close_map(prev_td)
            eligible = []
            mismatches = []
            for row in bar_rows:
                if not self._lake.valid_daily_bar(row) or row["volume"] <= 0 or row["amount"] <= 0:
                    continue
                sym = row["symbol"]
                base = quoted_prev[sym]
                # 昨收不连续时，只有覆盖原历史窗口的前复权数据可以更新日线。
                if sym in prior and not (base > 0 and abs(prior[sym] - base) / base < 0.0015):
                    mismatches.append(sym)
                else:
                    eligible.append(row)
            if not eligible:
                return 0, 0, 0, mismatches
            written, corrected = self._lake.upsert_settled_equities(eligible, trade_dt)
            return written, corrected, len(eligible), mismatches

        n_bars, corrected, eligible, mismatches = await self._lake.run_async(_persist)
        rebased: set[str] = set()
        if mismatches and self._market_sync is not None:
            waiting = set(mismatches)
            rebased = await self._market_sync.settle_dividend_closes(
                [row for row in bar_rows if row["symbol"] in waiting], prev_td, quoted_prev,
            )
            n_bars += len(rebased)
            eligible += len(rebased)
            mismatches = sorted(waiting - rebased)
        no_trade_count = sum(row["no_trade"] for row in val_rows)
        invalid = len(quotes) - eligible - no_trade_count - len(mismatches)
        # 无一根可写或可复用的有效日线时不能凭估值报成功，也不能覆盖上次已核验的快照。
        n_vals = await self._lake.run_async(self._lake.upsert_valuation_snapshots, val_rows) if eligible else 0
        # 盘后分项与历史 K 线分开归档。补充披露失败不能撤销已验证的收盘交易。
        turnover_rows = []
        turnover_changes = 0
        if eligible and any(q.turnover_scope is not None for q in quotes):
            turnover_rows = await self._router.fetch_turnovers([q for q in quotes if _valid_quote(q)], trade_dt)
            turnover_changes = await self._lake.run_async(
                self._lake.upsert_equity_turnovers, trade_dt, turnover_rows,
            )
        logger.info(
            f"[收盘快照] {trade_dt} 新增日线 {n_bars} 只，校准量额 {corrected} 只，估值 {n_vals} 只，无成交 {no_trade_count} 只，"
            f"行情无效 {invalid} 只，昨收基准不一致 {len(mismatches)} 只 [source={source}]"
        )
        return {
            "trade_date": str(trade_dt),
            "synced_bars": n_bars,
            "synced_valuations": n_vals,
            "persisted_bars": n_bars,
            "persisted_valuations": n_vals,
            "existing_bars": eligible - n_bars,
            "corrected_turnovers": corrected,
            "turnover_changes": turnover_changes,
            "turnover_counts": dict(Counter(r.segment for r in turnover_rows)),
            "rebased_count": len(rebased),
            "rebased_symbols": sorted(rebased)[:20],
            "no_trade_note": _NO_TRADE_NOTE,
            "no_trade_count": no_trade_count,
            "invalid_bar_count": invalid,
            "reference_mismatch_count": len(mismatches),
            "reference_mismatch_symbols": sorted(mismatches)[:20],
            "source": source if eligible else "unavailable",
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


def _valid_quote(q: QuoteSnapshot) -> bool:
    """拒绝无价、无昨收、非有限数和负量额，避免无效报价混入平盘或交易统计。"""
    return (
        q.price > 0 and q.prev_close > 0 and q.amount >= 0 and q.volume >= 0
        and all(math.isfinite(x) for x in (q.price, q.prev_close, q.pct_chg, q.volume, q.amount))
    )


def _filter_active_quotes(quotes: list[QuoteSnapshot], exclude_st: bool, exclude_bse: bool) -> _BreadthSample:
    sample = _BreadthSample(is_live=trading_calendar.is_market_live())
    for q in quotes:
        q_board = normalize_symbol(q.symbol).board
        if q_board in (MarketBoard.ETF, MarketBoard.INDEX):
            continue
        sample.snapshot_count += 1
        is_st_q = "ST" in q.name.upper()
        valid = _valid_quote(q)
        if is_st_q and valid and q.has_trade_data and limit_state(q).limit_up:
            sample.st_limit_up_count += 1
        if exclude_st and is_st_q:
            sample.excluded_st_count += 1
            continue
        if exclude_bse and q_board == MarketBoard.BSE:
            sample.excluded_bse_count += 1
            continue
        if not q.has_trade_data and q.volume == q.amount == 0:
            sample.no_trade_count += 1
        elif not valid:
            sample.invalid_quote_count += 1
        else:
            sample.active.append(q)
    return sample


def _pool_evidence(pools: dict[str, Any] | None) -> dict[str, dict[str, float]]:
    """只保留有代码和有效现价的东财专题池记录。"""
    by_symbol: dict[str, dict[str, float]] = {}
    if not pools:
        return by_symbol
    for category in ("limit_up", "limit_down", "broken"):
        for row in pools.get(category) or []:
            if not isinstance(row, dict) or not isinstance(symbol := row.get("symbol"), str):
                continue
            price = row.get("price")
            if type(price) in (int, float) and price > 0:
                by_symbol.setdefault(symbol, {})[category] = price
    return by_symbol


def _matches_pool(
    q: QuoteSnapshot, prices: dict[str, float] | None, state: LimitState, day: date, now: datetime, live: bool,
) -> bool:
    """代码、行情时间、现价与触板状态全部吻合才算核对成功。"""
    if not prices or not (ts := q.exchange_timestamp) or ts.tzinfo is None:
        return False
    if ts.astimezone(CN_TZ).date() != day or ts > now or (live and (now - ts).total_seconds() > 90):
        return False
    if any(abs(price - q.price) > PRICE_TOLERANCE for price in prices.values()):
        return False
    return state == LimitState("limit_up" in prices, "limit_down" in prices, "broken" in prices)
