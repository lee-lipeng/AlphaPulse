from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import trading_calendar
from app.engines.sentiment_reconciler import (
    classify_sentiment_stage,
    compute_sentiment_score_and_stage,
)
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    LimitUpDailyRecord,
)

from .short_term_ladder import (
    build_drawdown_pool,
    build_ladder,
    build_theme_height_matrix,
    classify_board,
    theme_lifecycle_summary,
)
from .short_term_pools import Pool, hydrate_pool, is_st_item, previous_limit_pool, supplement_pools


class ShortTermEngineSentimentMixin:
    # =========================================================================
    # FR-04 & FR-05 & FIX-03: 真实涨跌停四池、ST 隔离、真集合交集晋级率与监管红线
    # =========================================================================
    async def get_sentiment_and_ladder(self, exclude_st: bool = True) -> dict[str, Any]:
        """获取真实全市场涨跌停四池、默认隔离 ST 股的连板天梯、集合交集晋级率与监管红线（FIX-03）。"""
        cache_key = (
            "short_term:sentiment_ladder" if exclude_st else "short_term:sentiment_ladder:with_st"
        )
        ttl = 15.0 if trading_calendar.is_market_live() else 60.0
        return await self._cache.get_or_swr(
            cache_key,
            lambda: self._compute_sentiment_and_ladder(exclude_st=exclude_st),
            ttl_seconds=ttl,
            stale_ttl_seconds=max(ttl * 8.0, 300.0),
        )

    async def _compute_sentiment_and_ladder(self, exclude_st: bool = True) -> dict[str, Any]:
        """底层执行真实涨跌停四池与连板情绪周期核算（由外层 SWR 缓存保护并向全站共享）。"""
        idx_quotes, stock_quotes, _, source = await self._fetch_active_pool_quotes()
        name_map, ind_map = await self._get_name_industry_maps()
        quote_map = {q.symbol: q for q in stock_quotes}

        fuyao_bundle, prev_day_lu_map = await asyncio.gather(
            self._try_fetch_fuyao_short_term_pools(name_map, ind_map),
            self._load_prev_trading_day_limit_ups(ind_map),
        )
        # 当扶摇已完整提供涨停/炸板/跌停官方池且本地已有昨日涨停档案时，跳过慢速 AKShare 抓取（提速 2-4 秒）
        need_ak_fallback = (
            fuyao_bundle is None or not fuyao_bundle.get("limit_up") or not prev_day_lu_map
        )
        ak_pools = (
            await self._try_fetch_akshare_four_pools(ind_map)
            if need_ak_fallback
            else {
                "limit_up": [],
                "broken": [],
                "limit_down": [],
                "prev_limit_up": [],
                "prev_board_counts": {},
            }
        )

        limit_up_pool: list[dict[str, Any]] = []
        broken_pool: list[dict[str, Any]] = []
        limit_down_pool: list[dict[str, Any]] = []
        dragon_tiger: list[dict[str, Any]] = []
        lhb_as_of = ""
        zt_total_market: int | None = None
        zb_total_market: int | None = None
        dt_total_market: int | None = None
        official_limit_up_stats: dict[str, Any] | None = None
        official_abnormal_monitors: list[dict[str, Any]] = []

        if fuyao_bundle is not None:
            source = "fuyao_official"
            limit_up_pool = [dict(row) for row in fuyao_bundle["limit_up"]]
            broken_pool = [dict(row) for row in fuyao_bundle["broken"]]
            limit_down_pool = [dict(row) for row in fuyao_bundle["limit_down"]]
            dragon_tiger = list(fuyao_bundle["dragon_tiger"])
            lhb_as_of = fuyao_bundle.get("lhb_date") or ""
            zt_total_market = fuyao_bundle["zt_total"]
            zb_total_market = fuyao_bundle["zb_total"]
            dt_total_market = fuyao_bundle["dt_total"]
            official_limit_up_stats = fuyao_bundle.get("limit_up_stats")
            official_abnormal_monitors = list(fuyao_bundle.get("abnormal_monitors") or [])

        if not limit_up_pool and ak_pools["limit_up"]:
            source = "akshare_eastmoney"
            limit_up_pool = [dict(row) for row in ak_pools["limit_up"]]
        if not broken_pool and ak_pools["broken"]:
            broken_pool = [dict(row) for row in ak_pools["broken"]]
        if not limit_down_pool and ak_pools["limit_down"]:
            limit_down_pool = [dict(row) for row in ak_pools["limit_down"]]

        full_scan = not limit_up_pool and bool(stock_quotes)
        if full_scan:
            source = f"{source}_full_scan"
        supplement_pools(
            prev_day_lu_map,
            stock_quotes,
            ind_map,
            limit_up_pool,
            broken_pool,
            limit_down_pool,
            bse_only=not full_scan,
        )
        hydrate_pool(limit_up_pool, "A股涨停", quote_map, ind_map, is_limit_up=True)
        hydrate_pool(broken_pool, "A股标的", quote_map, ind_map)
        hydrate_pool(limit_down_pool, "A股标的", quote_map, ind_map)

        for item in limit_up_pool:
            item["board_type"] = classify_board(item, quote_map.get(item["symbol"]))

        # FIX-03：单独统计 ST 涨停家数，默认隔离 ST/*ST 不进入主板/双创连板天梯与 max_continuous_board
        st_limit_up_count = sum(1 for x in limit_up_pool if is_st_item(x))
        if exclude_st:
            limit_up_pool = [x for x in limit_up_pool if not is_st_item(x)]
            broken_pool = [x for x in broken_pool if not is_st_item(x)]
            limit_down_pool = [x for x in limit_down_pool if not is_st_item(x)]
            if zt_total_market is not None:
                zt_total_market = max(len(limit_up_pool), zt_total_market - st_limit_up_count)

        prev_zt_pool, prev_k_sets = previous_limit_pool(
            ak_pools["prev_limit_up"], prev_day_lu_map, quote_map, ind_map, exclude_st
        )

        # OPT-11 & FIX-03：连板股（>=2连板）100% 监管偏离覆盖（批量读 DuckDB + 并发补拉缺口）
        regulatory_watch = await self._compute_regulatory_redlines(limit_up_pool)
        reg_by_sym = {r["symbol"]: r for r in regulatory_watch}
        abn_by_sym = {
            str(m.get("symbol") or ""): m for m in official_abnormal_monitors if m.get("symbol")
        }
        for item in limit_up_pool:
            reg = reg_by_sym.get(item["symbol"])
            if reg:
                item["dev_10d_pct"] = reg["dev_10d_pct"]
                item["dev_30d_pct"] = reg["dev_30d_pct"]
                item["reg_trigger_price"] = reg["trigger_price_10d"]
                item["reg_status"] = reg["alert_label"]
            abn = abn_by_sym.get(item["symbol"])
            if abn:
                item["official_monitor_label"] = abn["monitor_label"]
                item["official_monitor_range"] = f"{abn['start_date']}~{abn['end_date']}"
                if not item.get("reg_status"):
                    item["reg_status"] = f"官方{abn['monitor_label']}"

        # 固化今日真实涨跌停池至 SQLite，供次日零前视偏差计算晋级率与溢价
        await self._persist_today_limit_records(limit_up_pool, broken_pool, limit_down_pool)

        ladder, max_board, missing_levels = build_ladder(
            limit_up_pool, official_limit_up_stats, prev_k_sets
        )

        # 全市场真实上涨占比与大面家数（来自 OPT-09 全市场分布；W1-12 透传 exclude_st 并拷贝防篡改共享缓存）
        raw_dist = (
            await self._universe.get_market_breadth_distribution(exclude_st=exclude_st)
            if self._universe is not None
            else None
        )
        dist = (
            {
                **raw_dist,
                "buckets": [dict(b) for b in raw_dist.get("buckets") or []],
            }
            if isinstance(raw_dist, dict)
            else None
        )
        up_ratio = (
            float(dist["up_ratio"])
            if dist and dist["sample_count"] > 0
            else (
                round(
                    sum(1 for q in stock_quotes if q.pct_chg > 0)
                    / max(1, len(stock_quotes))
                    * 100.0,
                    1,
                )
            )
        )
        big_drawdown_cnt = int(dist["big_drawdown_count"]) if dist else 0

        zt_cnt = (
            len(limit_up_pool)
            if exclude_st
            else (zt_total_market if zt_total_market is not None else len(limit_up_pool))
        )
        dt_cnt = (
            len(limit_down_pool)
            if exclude_st
            else (dt_total_market if dt_total_market is not None else len(limit_down_pool))
        )
        zb_cnt = (
            len(broken_pool)
            if exclude_st
            else (zb_total_market if zb_total_market is not None else len(broken_pool))
        )
        if dist is not None and isinstance(dist, dict):
            lu_diff = zt_cnt - int(dist.get("limit_up_count") or 0)
            ld_diff = dt_cnt - int(dist.get("limit_down_count") or 0)
            dist["limit_up_count"] = zt_cnt
            dist["broken_board_count"] = zb_cnt
            dist["limit_down_count"] = dt_cnt
            for b_item in dist.get("buckets") or []:
                if b_item.get("label") == "涨停":
                    b_item["count"] = zt_cnt
                elif b_item.get("label") == ">7%":
                    b_item["count"] = max(0, int(b_item.get("count") or 0) - lu_diff)
                elif b_item.get("label") == "跌停":
                    b_item["count"] = dt_cnt
                elif b_item.get("label") == "<-7%":
                    b_item["count"] = max(0, int(b_item.get("count") or 0) - ld_diff)
        broken_rate = round(zb_cnt / max(1, zt_cnt + zb_cnt) * 100.0, 1)
        prev_zt_premium = (
            round(sum(x["current_pct"] for x in prev_zt_pool) / len(prev_zt_pool), 2)
            if prev_zt_pool
            else 0.0
        )
        # DATA-COMP-03：拆分昨日连板溢价 vs 昨日首板溢价，并核算跌停封单恐慌总额（亿元）
        prev_multi = [x for x in prev_zt_pool if int(x.get("prev_boards") or 1) >= 2]
        prev_first = [x for x in prev_zt_pool if int(x.get("prev_boards") or 1) == 1]
        prev_multi_board_premium = (
            round(sum(x["current_pct"] for x in prev_multi) / len(prev_multi), 2)
            if prev_multi
            else None
        )
        prev_first_board_premium = (
            round(sum(x["current_pct"] for x in prev_first) / len(prev_first), 2)
            if prev_first
            else None
        )
        ld_seal_total_yuan = 0.0
        for ld_item in limit_down_pool:
            s_amt = float(ld_item.get("seal_amount") or 0.0)
            if s_amt <= 0:
                lq = quote_map.get(ld_item["symbol"])
                if lq and lq.asks and lq.asks[0].price > 0 and lq.asks[0].volume_lots > 0:
                    s_amt = lq.asks[0].price * lq.asks[0].volume_lots * 100.0
            ld_seal_total_yuan += max(0.0, s_amt)
        limit_down_seal_amount_yi = round(ld_seal_total_yuan / 1e8, 2)
        all_prev_zt_set: set[str] = set().union(*prev_k_sets.values()) if prev_k_sets else set()
        today_promoted_set = {
            x["symbol"] for x in limit_up_pool if int(x["continuous_boards"]) >= 2
        }
        if all_prev_zt_set:
            promo_overall = round(
                len(today_promoted_set & all_prev_zt_set) / len(all_prev_zt_set) * 100.0, 1
            )
        else:
            promo_overall = 0.0

        # 统一委托 sentiment_reconciler 单一事实源核算情绪得分与阶段（纳入连板晋级率与核按钮亏钱效应）
        nuclear_drop_cnt = int(dist.get("nuclear_drop_count") or 0) if dist else dt_cnt
        sky_to_floor_cnt = int(dist.get("sky_to_floor_count") or 0) if dist else 0
        prev_zt_red_ratio = (
            round(
                sum(1 for x in prev_zt_pool if float(x.get("current_pct") or 0.0) > 0)
                / len(prev_zt_pool)
                * 100.0,
                1,
            )
            if prev_zt_pool
            else 0.0
        )
        score, stage = compute_sentiment_score_and_stage(
            zt_cnt=zt_cnt,
            dt_cnt=dt_cnt,
            broken_rate=broken_rate,
            max_board=max_board,
            prev_zt_premium=prev_zt_premium,
            up_ratio=up_ratio,
            big_drawdown_cnt=big_drawdown_cnt,
            promotion_rate=promo_overall if all_prev_zt_set else None,
            nuclear_drop_cnt=nuclear_drop_cnt,
        )
        _, position_advice, strategy_hint = classify_sentiment_stage(
            score, broken_rate, prev_zt_premium, max_board
        )

        # 真实龙虎榜：若扶摇未返回，则拉取东财最近已披露交易日真实龙虎榜（绝不生成假席位！）
        if not dragon_tiger:
            dragon_tiger, lhb_as_of = await self._try_fetch_akshare_lhb(ind_map)

        sh_idx = next((q for q in idx_quotes if q.symbol == "000001.SH"), None)
        total_amt_yi = round(
            sum(q.amount for q in idx_quotes if q.symbol in ("000001.SH", "399001.SZ", "899050.BJ"))
            / 1e8,
            2,
        )
        history = await self._lake.run_async(
            lambda: self._persist_and_load_real_sentiment_history(
                today_score=score,
                today_stage=stage,
                zt_cnt=zt_cnt,
                dt_cnt=dt_cnt,
                broken_rate=broken_rate,
                max_board=max_board,
                prev_zt_premium=prev_zt_premium,
                promo_rate=promo_overall,
                up_ratio=up_ratio,
                total_amt_yi=total_amt_yi,
                sh_pct=sh_idx.pct_chg if sh_idx else 0.0,
            )
        )

        theme_lifecycles, theme_groups = theme_lifecycle_summary(
            limit_up_pool, broken_pool, limit_down_pool
        )

        # 为涨停池补充封成比 / 封流比 / 流通市值（亿元）及 N 天 M 板辨识度反包追踪池 + 二维题材×高度矩阵 + 大面核按钮池
        for item in limit_up_pool:
            amt_v = float(item.get("amount") or 0.0)
            seal_v = float(item.get("seal_amount") or 0.0)
            q_live = quote_map.get(item["symbol"])
            cmv_yi = float(item.get("circ_mv") or (q_live.circ_mv if q_live else 0.0) or 0.0)
            if cmv_yi > 1e6:
                cmv_yi = round(cmv_yi / 1e8, 2)
            item["circ_mv_yi"] = round(cmv_yi, 2) if cmv_yi > 0 else None
            item["seal_to_amount_pct"] = (
                round(seal_v / amt_v * 100.0, 1) if (amt_v > 0 and seal_v > 0) else 0.0
            )
            item["seal_to_circ_pct"] = (
                round(seal_v / (cmv_yi * 1e8) * 100.0, 2) if (cmv_yi > 0 and seal_v > 0) else 0.0
            )
            item.setdefault("last_seal_time", item.get("first_seal_time") or "")
            item.setdefault("broken_count", 0)

        rebound_dragons = await self._rebound_dragons(limit_up_pool, quote_map, ind_map, exclude_st)
        theme_height_matrix = build_theme_height_matrix(theme_groups, max_board, rebound_dragons)
        big_noodle_pool = build_drawdown_pool(stock_quotes, limit_down_pool, ind_map, exclude_st)

        eff_td_str = trading_calendar.effective_data_trading_day().isoformat()
        return {
            "data_status": "live" if (limit_up_pool or stock_quotes) else "unavailable",
            "trade_date": eff_td_str,
            "session": trading_calendar.get_session().value,
            "source": source,
            "exclude_st": exclude_st,
            "lhb_trade_date": lhb_as_of,
            "prev_zt_status": "ready" if prev_zt_pool else "awaiting_prev_day_archive",
            "theme_lifecycles": theme_lifecycles,
            "theme_height_matrix": theme_height_matrix,
            "rebound_dragons": rebound_dragons,
            "sentiment": {
                "score": score,
                "stage": stage,
                "up_ratio": up_ratio,
                "limit_up_count": zt_cnt,
                "st_limit_up_count": st_limit_up_count,
                "limit_down_count": dt_cnt,
                "broken_board_rate": broken_rate,
                "big_drawdown_count": big_drawdown_cnt,
                "nuclear_drop_count": nuclear_drop_cnt,
                "sky_to_floor_count": sky_to_floor_cnt,
                "prev_zt_red_ratio": prev_zt_red_ratio,
                "max_continuous_board": max_board,
                "prev_zt_premium": prev_zt_premium,
                "prev_multi_board_premium": prev_multi_board_premium,
                "prev_first_board_premium": prev_first_board_premium,
                "limit_down_seal_amount_yi": limit_down_seal_amount_yi,
                "promotion_rate": promo_overall,
                "has_ladder_gap": len(missing_levels) > 0,
                "gap_levels": missing_levels,
                "position_advice": position_advice,
                "strategy_hint": strategy_hint,
            },
            "regulatory_watch": regulatory_watch,
            "official_limit_up_stats": official_limit_up_stats,
            "official_abnormal_monitors": official_abnormal_monitors,
            "ladder": ladder,
            "pools": {
                "limit_up": limit_up_pool,
                "broken": broken_pool,
                "limit_down": limit_down_pool,
                "prev_limit_up": prev_zt_pool,
                "big_noodle": big_noodle_pool,
            },
            "dragon_tiger": dragon_tiger,
            "history": history,
        }

    async def _rebound_dragons(
        self,
        limit_up_pool: Pool,
        quote_map: dict[str, QuoteSnapshot],
        ind_map: dict[str, str],
        exclude_st: bool,
    ) -> Pool:
        # N 天 M 板与断板反包高辨识度追踪池（近 10 日历史涨停频次 >= 2）
        rebound_dragons: list[dict[str, Any]] = []
        try:
            eff_td_obj = trading_calendar.effective_data_trading_day()
            cutoff_10d = (eff_td_obj - timedelta(days=18)).isoformat()
            async with self._db.read_session() as sess:
                hist_lu_rows = (
                    await sess.execute(
                        select(
                            LimitUpDailyRecord.trade_date,
                            LimitUpDailyRecord.symbol,
                            LimitUpDailyRecord.name,
                            LimitUpDailyRecord.theme,
                        ).where(
                            LimitUpDailyRecord.pool_type == "limit_up",
                            LimitUpDailyRecord.trade_date >= cutoff_10d,
                            LimitUpDailyRecord.trade_date <= eff_td_obj.isoformat(),
                        )
                    )
                ).all()
            sym_lu_dates: dict[str, set[str]] = {}
            sym_meta: dict[str, tuple[str, str]] = {}
            for r_td, r_sym, r_nm, r_th in hist_lu_rows:
                if exclude_st and "ST" in str(r_nm or "").upper():
                    continue
                sym_lu_dates.setdefault(str(r_sym), set()).add(str(r_td))
                sym_meta[str(r_sym)] = (str(r_nm or r_sym), str(r_th or ""))
            lu_today_map = {x["symbol"]: x for x in limit_up_pool}
            for x in limit_up_pool:
                sym_lu_dates.setdefault(x["symbol"], set()).add(eff_td_obj.isoformat())
                sym_meta.setdefault(x["symbol"], (x["name"], str(x.get("theme") or "")))
            all_recent_dts = sorted({dt_s for dts in sym_lu_dates.values() for dt_s in dts})
            dt_idx_map = {d: i for i, d in enumerate(all_recent_dts)}
            for sym_k, dts_set in sym_lu_dates.items():
                if len(dts_set) < 2:
                    continue
                sorted_d = sorted(dts_set)
                span_days = (
                    (
                        dt_idx_map.get(eff_td_obj.isoformat(), len(all_recent_dts) - 1)
                        - dt_idx_map.get(sorted_d[0], 0)
                        + 1
                    )
                    if sorted_d
                    else len(dts_set)
                )
                span_days = max(len(dts_set), min(12, span_days))
                today_lu_item = lu_today_map.get(sym_k)
                cur_boards = int(today_lu_item["continuous_boards"]) if today_lu_item else 0
                # 仅聚焦断板反包（今日首板但近期多板）或 断板首阴高辨识度人气股（非连续顺板）
                if cur_boards >= len(dts_set) and cur_boards >= 2:
                    if today_lu_item:
                        today_lu_item["n_day_m_board"] = f"{cur_boards}连板"
                    continue
                n_m_label = f"{span_days}天{len(dts_set)}板"
                if today_lu_item:
                    today_lu_item["n_day_m_board"] = f"{n_m_label}·反包"
                q_k = quote_map.get(sym_k)
                nm_k, th_k = sym_meta.get(sym_k, (sym_k, ""))
                live_nm = (q_k.name if q_k else nm_k) or sym_k
                if exclude_st and "ST" in str(live_nm).upper():
                    continue
                rebound_dragons.append(
                    {
                        "symbol": sym_k,
                        "name": live_nm,
                        "theme": th_k or ind_map.get(sym_k, "人气主线"),
                        "n_day_m_board": n_m_label,
                        "board_hits": len(dts_set),
                        "span_days": span_days,
                        "status": "反包涨停"
                        if today_lu_item
                        else ("断板首阴" if (q_k and q_k.pct_chg < 0) else "断板震荡"),
                        "price": round(float(q_k.price), 2) if q_k else 0.0,
                        "pct_chg": round(float(q_k.pct_chg), 2) if q_k else 0.0,
                        "amount_yi": round(float(q_k.amount) / 1e8, 2) if q_k else 0.0,
                    }
                )
            rebound_dragons.sort(
                key=lambda r: (r["status"] == "反包涨停", r["board_hits"], r["pct_chg"]),
                reverse=True,
            )
            return rebound_dragons[:16]
        except Exception as exc:
            logger.warning(f"反包追踪池计算失败: {exc}")
            return []
