from __future__ import annotations

import asyncio
import math
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from datetime import date
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger
from sqlalchemy import select

from app.core.calendar import trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl

else:
    pl = lazy_module("polars")
from app.core.symbol import (
    CHINEXT_PREFIX,
    STAR_PREFIXES,
    MarketBoard,
    calc_limit_prices,
    normalize_symbol,
)
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP
from app.storage.listings import (
    INACTIVE_STATES,
    current_episode,
    eligible_clause,
    listing_state,
    load_periods,
)
from app.storage.models import Security, SecurityListing, WatchlistItem
from app.strategies.base import BaseStrategy

from .screener_common import FIELD_LABELS, MULTIFACTOR_PRESETS, selection_order


class ScreenerEngineScoringMixin:
    async def _run_multifactor_score_impl(
        self,
        *,
        factors: list[dict[str, Any]],
        standardize: Literal["rank", "zscore"],
        industry_neutral: bool,
        universe_scope: str,
        exclude_st: bool,
        exclude_bse: bool,
        min_amount_yi: float,
        top_n: int,
        preset_name: str,
        exclude_red_risk: bool = False,
        only_rrg_strong: bool = False,
        macro_tailwind_boost: bool = False,
    ) -> dict[str, Any]:
        universe = await self._resolve_universe(
            universe_scope, exclude_st=exclude_st, exclude_bse=exclude_bse
        )
        syms = [s for s, _, _ in universe]
        if not syms:
            return {
                "as_of": trading_calendar.last_trading_day().isoformat(),
                "source": "none",
                "preset_name": preset_name,
                "standardize": standardize,
                "industry_neutral": industry_neutral,
                "scanned_count": 0,
                "matched_count": 0,
                "matches": [],
            }

        raw_snaps, _, _, source = await self._scan_current_rows(
            universe, exclude_st, {factor["field"] for factor in factors}
        )
        snaps = [snap for *_, snap in raw_snaps]
        # P3 跨模块复合过滤：排雷红灯剔除 + RRG 强行业过滤 + 全球宏观顺风加权
        red_excluded = 0
        rrg_filtered = 0
        rrg_quad_map: dict[str, str] = {}
        if exclude_red_risk:
            try:
                from datetime import timedelta

                from app.storage.models import CorporateAnnouncement

                cutoff_30 = (trading_calendar.last_trading_day() - timedelta(days=30)).isoformat()
                async with self._db.read_session() as sess:
                    red_syms = set(
                        (
                            await sess.execute(
                                select(CorporateAnnouncement.symbol).where(
                                    CorporateAnnouncement.risk_level == "red",
                                    CorporateAnnouncement.publish_date >= cutoff_30,
                                )
                            )
                        ).scalars().all()
                    )
                if red_syms:
                    before_n = len(snaps)
                    snaps = [s for s in snaps if s["symbol"] not in red_syms]
                    red_excluded = before_n - len(snaps)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"多因子选股红灯排雷过滤降级: {exc}")

        rrg_applied = False
        rrg_note = ""
        if only_rrg_strong or macro_tailwind_boost:
            cached_rrg = await self._cache.get("trend_sides:industry_rrg")
            if not isinstance(cached_rrg, list) and only_rrg_strong and self._fusion is not None:
                ts_eng = getattr(self._fusion, "_trend_sides", None)
                if ts_eng is not None:
                    try:
                        cached_rrg = await asyncio.wait_for(
                            ts_eng.compute_industry_rrg_and_breadth(), timeout=4.5
                        )
                    except Exception:  # noqa: BLE001
                        cached_rrg = None
            if isinstance(cached_rrg, list):
                rrg_quad_map = {
                    str(r.get("industry") or "").strip(): str(r.get("quadrant") or "").strip().lower()
                    for r in cached_rrg
                    if r.get("industry")
                }
            if only_rrg_strong:
                if rrg_quad_map:
                    before_n = len(snaps)
                    strong_set = {k for k, q in rrg_quad_map.items() if q in {"leading", "improving"}}
                    filtered = [s for s in snaps if str(s.get("theme") or "").strip() in strong_set]
                    snaps = filtered
                    rrg_filtered = before_n - len(snaps)
                    rrg_applied = True
                    if not snaps:
                        rrg_note = "当前样本池中暂无命中 RRG 领先/改善象限行业的标的"
                else:
                    rrg_note = "行业 RRG 数据尚未同步，本次未执行强行业收窄"

        max_out = max(1, min(int(top_n), 120))
        # 仅校准内置模板，保留用户自定义权重及原始请求。
        policy = getattr(self, "_policy", None)
        calibrated = factors
        builtin = any(preset["name"] == preset_name for preset in MULTIFACTOR_PRESETS)
        if policy and builtin:
            from .evolution.domain_replay import factor_scale
            from .evolution.ledger import observe

            cfg = policy.get_policy("screener.factor_weights").model_dump()
            original = {f["field"]: float(f["weight"]) for f in factors}
            calibrated = [dict(f, weight=original[f["field"]] * factor_scale(f["field"], cfg)) for f in factors]
        matches = await asyncio.to_thread(
            self.score_snapshots_multifactor,
            snaps,
            calibrated,
            standardize=standardize,
            industry_neutral=industry_neutral,
            min_amount_yi=min_amount_yi,
            top_n=max_out if not macro_tailwind_boost else min(120, max_out * 2),
        )

        if policy and builtin:
            await observe(policy, "screener.factor_weights", [
                (row["symbol"], preset_name, {"factors": [
                    (item["field"], original[item["field"]], item["std_score"])
                    for item in row["factor_contributions"]
                ]}) for row in matches
            ])

        # 为匹配标的叠加 RRG 象限标签与宏观顺逆风评分校准
        gm_quad_label = ""
        gm_quad_label = await self._apply_macro_tailwind(
            macro_tailwind_boost, matches, gm_quad_label
        )

        # 无论是否发生异常或 fusion 未装配，始终确保最终截断至用户请求的 top_n
        matches = matches[:max_out]

        for m in matches:
            ind_k = str(m.get("theme") or "").strip()
            if ind_k in rrg_quad_map:
                m["rrg_quadrant"] = rrg_quad_map[ind_k]

        return {
            "as_of": (raw_snaps[0][-1].get("signal_date") if raw_snaps else None)
            or trading_calendar.effective_data_trading_day().isoformat(),
            "source": source,
            "preset_name": preset_name,
            "standardize": standardize,
            "industry_neutral": industry_neutral,
            "universe_scope": universe_scope,
            "scanned_count": len(snaps),
            "matched_count": len(matches),
            "cross_module_filters": {
                "exclude_red_risk": exclude_red_risk,
                "red_risk_excluded_count": red_excluded,
                "only_rrg_strong": only_rrg_strong,
                "rrg_applied": rrg_applied,
                "rrg_filtered_count": rrg_filtered,
                "rrg_note": rrg_note,
                "macro_tailwind_boost": macro_tailwind_boost,
                "global_quadrant": gm_quad_label,
            },
            "matches": matches,
        }

    async def _apply_macro_tailwind(self, macro_tailwind_boost: bool, matches, gm_quad_label):
        if macro_tailwind_boost and self._fusion is not None and matches:
            try:
                gm_snap = await self._fusion.get_global_macro_snapshot_fast()
                gm_banner = (gm_snap or {}).get("banner") or {}
                gm_quad = str(gm_banner.get("cycle_quadrant") or "").lower()
                gm_quad_label = str(gm_banner.get("cycle_quadrant_label") or "")
                real_tips = (
                    ((gm_snap or {}).get("rates") or {}).get("us10y_decomposition") or {}
                ).get("real_10y_tips")
                for m in matches:
                    prof = self._fusion.classify_stock_macro_sensitivity(
                        symbol=m["symbol"],
                        name=m["name"],
                        industry=m.get("theme") or "",
                    )
                    bkt = prof["bucket"]
                    adj = 0.0
                    tag = "宏观中性"
                    if any(k in gm_quad for k in ("stagflation", "deflation", "recession")) or (
                        real_tips is not None and float(real_tips) >= 2.4
                    ):
                        if bkt in {"value_dividend", "gold_hedge", "rate_bond"}:
                            adj = 5.5
                            tag = "宏观防御顺风"
                        elif bkt == "high_beta_growth":
                            adj = -4.5
                            tag = "高利率估值逆风"
                    elif "goldilocks" in gm_quad or "recovery" in gm_quad:
                        if bkt in {"high_beta_growth", "cyclical_commodity"}:
                            adj = 5.0
                            tag = "宏观顺风主线"
                    elif "reflation" in gm_quad or "overheat" in gm_quad:
                        if bkt == "cyclical_commodity":
                            adj = 5.5
                            tag = "再通胀资源顺风"
                    m["score"] = round(max(0.0, min(100.0, float(m["score"]) + adj)), 1)
                    m["macro_alignment"] = tag
                    if adj > 0:
                        m["reasons"] = [f"{tag}(+{adj:.1f})", *(m.get("reasons") or [])][:4]
                matches.sort(key=selection_order)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"多因子宏观顺风加权降级: {exc}")
        return gm_quad_label

    @staticmethod
    def select_stratified_bundles(
        bundles: list[tuple[str, str, str, pl.DataFrame]], target_size: int = 640
    ) -> list[tuple[str, str, str, pl.DataFrame]]:
        """按沪主板(60)/深主板(00)/创业板(300)/科创板(688)真实占比执行确定性分层抽样，消除字母序偏差（FIX-08）。"""
        if len(bundles) <= target_size:
            return list(bundles)

        buckets: dict[str, list[tuple[str, str, str, pl.DataFrame]]] = {
            "sh_main": [],
            "sz_main": [],
            "chinext": [],
            "star": [],
            "other": [],
        }
        for item in bundles:
            sym = item[0].upper()
            if sym.startswith("60"):
                buckets["sh_main"].append(item)
            elif sym.startswith(("000", "001", "002", "003")):
                buckets["sz_main"].append(item)
            elif sym.startswith(CHINEXT_PREFIX):
                buckets["chinext"].append(item)
            elif sym.startswith(STAR_PREFIXES):
                buckets["star"].append(item)
            else:
                buckets["other"].append(item)

        total = len(bundles)
        quotas: dict[str, int] = {}
        core_keys = ("sh_main", "sz_main", "chinext", "star")
        min_core = max(1, target_size // 12)
        for k, items in buckets.items():
            if not items:
                quotas[k] = 0
                continue
            raw_q = round(target_size * (len(items) / total))
            if k in core_keys:
                raw_q = max(min(len(items), min_core), raw_q)
            quotas[k] = min(len(items), max(1, raw_q))

        # 精确回补或微调配额至 target_size
        diff = target_size - sum(quotas.values())
        if diff > 0:
            for k in sorted(buckets.keys(), key=lambda x: len(buckets[x]) - quotas[x], reverse=True):
                avail = len(buckets[k]) - quotas[k]
                if avail <= 0 or diff <= 0:
                    continue
                add = min(avail, diff)
                quotas[k] += add
                diff -= add
        elif diff < 0:
            excess = -diff
            for k in sorted(buckets.keys(), key=lambda x: quotas[x], reverse=True):
                floor = min(len(buckets[k]), min_core) if k in core_keys else 0
                reducible = max(0, quotas[k] - floor)
                if reducible <= 0 or excess <= 0:
                    continue
                sub = min(reducible, excess)
                quotas[k] -= sub
                excess -= sub

        selected: list[tuple[str, str, str, pl.DataFrame]] = []
        for k in ("sh_main", "sz_main", "chinext", "star", "other"):
            items = buckets[k]
            q = quotas.get(k, 0)
            if q <= 0 or not items:
                continue
            if q >= len(items):
                selected.extend(items)
            else:
                step = len(items) / q
                for idx in range(q):
                    selected.append(items[min(len(items) - 1, int(idx * step))])
        return selected

    @classmethod
    def select_stratified_symbols(cls, symbols: list[str], target_size: int) -> list[str]:
        """Stable allocation across covered exchanges, not the alphabetically first lot."""
        empty = pl.DataFrame()
        bundles = [(symbol, "", "", empty) for symbol in sorted(set(symbols))]
        return [symbol for symbol, *_ in cls.select_stratified_bundles(bundles, target_size=target_size)]

    @staticmethod
    def historical_quote(value: float, scale: float, *, is_etf: bool = False) -> float:
        """让原始精度与保留四位的前复权价格在同一报价单位上判板。"""
        return round(value / scale + 1e-8, 3 if is_etf else 2) * scale if scale != 1 else value

    @staticmethod
    def historical_limit_prices(
        prev_close: float, symbol: str, name: str, td: str, scale: float = 1.0
    ) -> tuple[float, float]:
        """Round to the market tick in raw price units, then put on the replay series scale."""
        digits = 3 if normalize_symbol(symbol).board == MarketBoard.ETF else 2
        base = round(prev_close / scale + 1e-8, digits)
        up, down = calc_limit_prices(base, symbol, name, trade_date=date.fromisoformat(td))
        return up * scale, down * scale

    @staticmethod
    def historical_price_scales(df: pl.DataFrame) -> list[float]:
        """Batch market lake bars use qfq on read and retain the applied source factors."""
        if "adj_factor" not in df.columns:
            return [1.0] * len(df)
        factors = [float(f) if f is not None and math.isfinite(f) and f > 0 else 1.0 for f in df["adj_factor"].to_list()]
        return [f / factors[-1] for f in factors] if factors else []

    @staticmethod
    def _average_rank_scores(
        items: list[tuple[Any, float]], *, lower_is_better: bool = False, rps: bool = False
    ) -> dict[Any, float]:
        """Shared, permutation-invariant ranking for current and historical snapshots."""
        if len(items) < 2:
            return {key: 50.0 for key, _ in items}
        ordered = sorted(items, key=lambda item: item[1], reverse=lower_is_better)
        scores: dict[Any, float] = {}
        i, n = 0, len(ordered)
        while i < n:
            j = i + 1
            while j < n and ordered[j][1] == ordered[i][1]:
                j += 1
            rank = (i + j - 1) / 2.0
            score = round((rank + 1) / n * 100.0, 1) if rps else round(rank / (n - 1) * 100.0, 2)
            for key, _ in ordered[i:j]:
                scores[key] = score
            i = j
        return scores

    @classmethod
    def _assign_cross_sectional_rps(cls, snaps: list[dict[str, Any]], as_of: str = "") -> str:
        """只给最新有效截面排名。停牌股的旧日期无法代表当日全池，不能单独成组。"""
        current = max(as_of, max((s.get("signal_date") or "" for s in snaps), default=""))
        for key_ret, key_rps in (("ret_20d", "rps20"), ("ret_60d", "rps60")):
            items = []
            for idx, snap in enumerate(snaps):
                value = snap.get(key_ret)
                snap[key_rps] = None
                if (snap.get("signal_date") or "") != current:
                    continue
                if value is not None and math.isfinite(value):
                    items.append((idx, round(value, 2)))
            for idx, rank in cls._average_rank_scores(items, rps=True).items():
                snaps[idx][key_rps] = rank
        return current

    @classmethod
    def _historical_ranks(
        cls,
        series: Iterable[tuple[str, Sequence[str], Sequence[float], Sequence[float]]],
        valuations: dict[str, Any],
        *,
        exclude_st: bool = True,
        timeline: set[str] | None = None,
    ) -> dict[str, tuple[dict[str, float], dict[str, float]]]:
        """两种回测共用按日股票池。过滤价用当日原价，区间涨幅用连续复权价。"""
        groups: dict[str, tuple[list[tuple[str, float]], list[tuple[str, float]]]] = {}
        for symbol, dates, closes, scales in series:
            is_etf = normalize_symbol(symbol).board == MarketBoard.ETF
            history = valuations.get(symbol, ()) if exclude_st else ()
            for idx in range(24, len(dates)):
                td = dates[idx]
                if timeline is not None and td not in timeline:
                    continue
                price = closes[idx]
                if not math.isfinite(price) or price <= 0 or closes[idx - 20] <= 0:
                    continue
                if not is_etf and round(price / scales[idx] + 1e-8, 2) < 1.5:
                    continue
                if history:
                    pos = bisect_right(history, td, key=itemgetter(0)) - 1
                    if pos >= 0 and history[pos][1].get("is_st"):
                        continue
                short, long = groups.setdefault(td, ([], []))
                short.append((symbol, round((price / closes[idx - 20] - 1.0) * 100.0, 2)))
                if idx >= 60 and closes[idx - 60] > 0:
                    long.append((symbol, round((price / closes[idx - 60] - 1.0) * 100.0, 2)))
        return {
            td: (cls._average_rank_scores(short, rps=True), cls._average_rank_scores(long, rps=True))
            for td, (short, long) in groups.items()
        }

    async def _scan_current_rows(
        self, universe: list[tuple[str, str, str]], exclude_st: bool, fields: set[str] | None,
    ):
        """规则选股与多因子评分共用加载路径，防止复牌、重新上市或行情缺失时范围不同。"""
        syms = [s for s, _, _ in universe]
        # 大池通过一次 DuckDB 列式查询加载日线，并复用全市场快照。
        if len(syms) > 80:
            async def _fetch_fast_quotes() -> tuple[list[Any], str]:
                if self._universe is not None:
                    snaps, src = await self._universe.get_market_snapshot()
                    if snaps:
                        return snaps, src
                return [], "local_duckdb"

            (quotes, source), batch_bars, bench_df = await asyncio.gather(
                _fetch_fast_quotes(),
                asyncio.to_thread(self._lake.get_daily_bars_batch, syms, 220),
                self._load_benchmark_bars(),
            )
            qmap = {q.symbol: q for q in quotes}
            empty = pl.DataFrame()
            dfs = [batch_bars.get(s, empty) for s in syms]
        else:
            sem = asyncio.Semaphore(16)

            async def _guarded_bars(sym: str) -> pl.DataFrame:
                async with sem:
                    return await self._load_bars(sym, sync_if_missing=True)

            quotes_tuple, dfs, bench_df = await asyncio.gather(
                self._router.fetch_spot_quotes(syms),
                asyncio.gather(*[_guarded_bars(s) for s in syms]),
                self._load_benchmark_bars(),
            )
            quotes, source = quotes_tuple
            qmap = {q.symbol: q for q in quotes}

        if getattr(self, "_db", None) is not None:
            async with self._db.read_session() as sess:
                periods = await load_periods(sess, syms)
            day = trading_calendar.today_cn()
            dfs = [
                current_episode(frame, periods.get(sym, ()), day)
                for sym, frame in zip(syms, dfs, strict=True)
            ]
        live_bench = await self._live_benchmark(bench_df, qmap, fields)
        rows = await asyncio.to_thread(
            self._scan_factor_rows, universe, dfs, qmap, exclude_st, fields, live_bench,
        )
        return rows, dfs, bench_df, source

    async def _resolve_universe(
        self, scope: str, exclude_st: bool = True, exclude_bse: bool = False
    ) -> list[tuple[str, str, str]]:
        """自选池保留用户选择，全市场池按已核实的 A 股在市范围取样。"""
        day = trading_calendar.today_cn()
        if scope == "watchlist":
            async with self._db.session() as sess:
                rows = (await sess.scalars(select(WatchlistItem).where(eligible_clause(WatchlistItem.symbol, day)))).all()
            seen: set[str] = set()
            out: list[tuple[str, str, str]] = []
            for r in rows:
                if r.symbol in seen:
                    continue
                seen.add(r.symbol)
                name = r.name or UNIVERSE_NAME_MAP.get(r.symbol, r.symbol)
                theme = UNIVERSE_THEME_MAP.get(r.symbol, r.group_name or "自选池")
                out.append((r.symbol, name, theme))
            return out

        if scope == "lake":
            lake_syms = await asyncio.to_thread(self._lake.list_mature_symbols, min_bars=25, equities_only=True)
            if not lake_syms:
                lake_syms = await asyncio.to_thread(self._lake.list_covered_symbols, equities_only=True)
            async with self._db.session() as sess:
                verified = set((await sess.scalars(select(SecurityListing.exchange).distinct())).all())
                sec_rows = (
                    (await sess.execute(select(Security).where(Security.current_filter(), Security.symbol.in_(lake_syms))))
                    .scalars()
                    .all()
                    if lake_syms
                    else []
                )
                periods = await load_periods(sess, lake_syms)
            sec_map = {s.symbol: s for s in sec_rows}
            out_lake: list[tuple[str, str, str]] = []
            for sym in lake_syms:
                if listing_state(periods.get(sym, ()), day) in INACTIVE_STATES:
                    continue
                if exclude_bse and sym.endswith(".BJ"):
                    continue
                sec = sec_map.get(sym)
                if (sec is None and sym[-2:] in verified) or (sec and sec.is_index):
                    continue
                name = (sec.name if sec and sec.name else "") or UNIVERSE_NAME_MAP.get(sym, sym)
                if exclude_st and "ST" in name.upper():
                    continue
                theme = (
                    (sec.industry if sec and sec.industry else "")
                    or UNIVERSE_THEME_MAP.get(sym, "全市场池")
                )
                out_lake.append((sym, name, theme))
            if lake_syms or verified:
                return out_lake  # 有湖数据但过滤后为空，不能换成另一个股票池。

        async with self._db.read_session() as sess:
            periods = await load_periods(sess, [row[0] for row in ACTIVE_UNIVERSE])
        return [row for row in ACTIVE_UNIVERSE
                if listing_state(periods.get(row[0], ()), day) not in INACTIVE_STATES]

    # =========================================================================
    # DSL 求值与 OPT-17 A 股真实 T+1 摩擦成本回测
    # =========================================================================
    @staticmethod
    def _validate_dsl(dsl: dict[str, Any]) -> None:
        if not isinstance(dsl, dict):
            raise ValueError("策略 DSL 必须为 JSON 对象")
        logic = str(dsl.get("logic") or "AND").upper()
        if logic not in ("AND", "OR"):
            raise ValueError("策略逻辑运算符仅支持 AND 或 OR")
        rules = dsl.get("rules")
        if not isinstance(rules, list) or len(rules) == 0:
            raise ValueError("策略至少需要包含 1 条筛选条件")
        valid_ops = {">", ">=", "<", "<=", "==", "!="}
        valid_fields = FIELD_LABELS
        for r in rules:
            if not isinstance(r, dict):
                raise ValueError("策略条件必须为 JSON 对象")
            if not isinstance(r.get("field"), str) or r["field"] not in valid_fields:
                raise ValueError(f"不支持的因子字段: {r.get('field')}")
            if not isinstance(r.get("op"), str) or r["op"] not in valid_ops:
                raise ValueError(f"不支持的比较运算符: {r.get('op')}")
            try:
                finite = math.isfinite(float(r.get("value")))
            except (TypeError, ValueError, OverflowError):
                finite = False
            if not finite:
                raise ValueError(f"因子 {r['field']} 的阈值必须是有限数值")

    @staticmethod
    def evaluate_dsl(snap: dict[str, Any], dsl: dict[str, Any]) -> tuple[bool, float, list[str]]:
        logic = str(dsl.get("logic") or "AND").upper()
        rules = dsl.get("rules") or []
        label_map = FIELD_LABELS

        results: list[bool] = []
        reasons: list[str] = []
        for rule in rules:
            field = str(rule["field"])
            op = str(rule["op"])
            target = float(rule["value"])
            raw_val = snap.get(field)
            if raw_val is None or not math.isfinite(target) or not math.isfinite(float(raw_val)):
                results.append(False)
                continue
            val = float(raw_val)

            passed = False
            if op == ">":
                passed = val > target
            elif op == ">=":
                passed = val >= target
            elif op == "<":
                passed = val < target
            elif op == "<=":
                passed = val <= target
            elif op == "==":
                passed = abs(val - target) < 1e-6
            elif op == "!=":
                passed = abs(val - target) >= 1e-6

            results.append(passed)
            if passed:
                reasons.append(f"{label_map.get(field, field)}={val:.2f} ({op} {target:g})")

        matched = all(results) if logic == "AND" else any(results)
        if not results or not matched:
            return False, 0.0, []

        hit_ratio = sum(1 for x in results if x) / max(1, len(results))
        score = min(
            99.0,
            max(
                40.0,
                hit_ratio * 60.0
                + (float(snap["rps20"]) if snap.get("rps20") is not None else 50.0) * 0.22
                + min(15.0, (float(snap["volume_ratio"]) if snap.get("volume_ratio") is not None else 1.0) * 4.5),
            ),
        )
        return True, score, reasons

    def _load_validation_histories(
        self, bundles: list[tuple[str, str, str, pl.DataFrame]],
        dsl: dict[str, Any] | None, plugin_strategy: BaseStrategy | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        symbols = [sym for sym, *_ in bundles]
        fields = {r.get("field") for r in (dsl or {}).get("rules", [])}
        valuations = getattr(self._lake, "get_valuations_history_batch", None)
        flows = getattr(self._lake, "get_capital_flows_history_batch", None)
        return (
            # 历史涨跌停和 ST 过滤依赖当时的标记，即使条件中没有估值因子也要加载。
            valuations(symbols) if valuations else {},
            flows(symbols) if flows and (plugin_strategy or fields & {"main_net_5d_wan", "main_net_ratio"}) else {},
        )
