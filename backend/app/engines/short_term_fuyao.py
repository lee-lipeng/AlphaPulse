from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ
from app.core.symbol import (
    get_limit_pct,
)

from .short_term_common import UNIVERSE_THEME_MAP


class ShortTermEngineFuyaoMixin:
    # =========================================================================
    # 同花顺·扶摇官方全市场短线真数据拉取器（优先直连 REST 提速，无感兼容 MCP 备路）
    # =========================================================================
    async def _try_fetch_fuyao_auction_snapshots(
        self, symbols: list[str], *, stage: str = "final"
    ) -> dict[str, dict[str, Any]]:
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured or not symbols:
            return {}
        eff_stage = "live" if stage == "live" else "final"
        # 终端和公开雷达的候选集合可能不同，按实际提交的证券集合复用响应。
        requested = symbols[:100]
        cache_key = f"short_term:fuyao_auction_map:{eff_stage}:{','.join(sorted(requested))}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached
        ttl = 8.0 if eff_stage == "live" else 40.0
        try:
            rest = self._get_fuyao_rest()
            if rest is not None and hasattr(rest, "fetch_auction_snapshot"):
                out = await rest.fetch_auction_snapshot(requested, stage=eff_stage)
            else:
                res = await self._fuyao_mcp.call_tool(
                    "a-share",
                    "get_a_share_auction_snapshot",
                    {"thscodes": ",".join(requested), "stage": eff_stage},
                    timeout=6.0,
                )
                items = ((res.get("data") or {}).get("item")) or []
                out = {str(it.get("thscode")): it for it in items if it.get("thscode")}
            if out:
                await self._cache.set(cache_key, out, ttl_seconds=ttl)
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"扶摇集合竞价快照跳过: {exc}")
            return {}

    async def _try_fetch_fuyao_auction_insights(
        self, trade_date: str | None = None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """并发拉取扶摇短线风向标竞价基准与 18 类集合竞价个股机会筛选。"""
        rest = self._get_fuyao_rest()
        if rest is None:
            return [], []
        cache_key = f"short_term:fuyao_auction_insights:{trade_date or 'live'}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        async def _safe_bench() -> dict[str, Any]:
            try:
                return await asyncio.wait_for(
                    rest.fetch_auction_benchmark(trade_date=trade_date), timeout=3.5
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_opps() -> dict[str, Any]:
            try:
                return await asyncio.wait_for(
                    rest.fetch_auction_opportunities(
                        trade_date=trade_date, exclude_st=True, size=20
                    ),
                    timeout=3.5,
                )
            except Exception:  # noqa: BLE001
                return {}

        bench_raw, opp_raw = await asyncio.gather(_safe_bench(), _safe_opps())
        benchmarks: list[dict[str, Any]] = []
        for it in (bench_raw.get("item") or []) if isinstance(bench_raw, dict) else []:
            if not isinstance(it, dict) or not it.get("thscode"):
                continue
            benchmarks.append(
                {
                    "symbol": str(it["thscode"]),
                    "name": str(it.get("name") or it["thscode"]),
                    "auction_pct": round(float(it.get("auction_pct") or 0.0), 2),
                    "tags": [str(t) for t in (it.get("tags") or []) if t],
                }
            )

        opportunities: list[dict[str, Any]] = []
        for it in (opp_raw.get("item") or []) if isinstance(opp_raw, dict) else []:
            if not isinstance(it, dict) or not it.get("thscode"):
                continue
            w_ts = it.get("warn_timestamp")
            w_time = (
                datetime.fromtimestamp(float(w_ts) / 1000.0, tz=CN_TZ).strftime("%H:%M:%S")
                if w_ts
                else ""
            )
            bid_chg = it.get("bid_change_ratio")
            opportunities.append(
                {
                    "symbol": str(it["thscode"]),
                    "name": str(it.get("name") or it["thscode"]),
                    "warn_type": str(it.get("warn_type") or ""),
                    "warn_name": str(it.get("warn_name") or it.get("warn_type") or "竞价异动"),
                    "warn_time": w_time,
                    "bid_price": float(it.get("bid_price") or 0.0),
                    "bid_change_pct": round(float(bid_chg) * 100.0, 2) if bid_chg is not None else None,
                    "bid_amount": float(it.get("bid_amount") or 0.0),
                    "grade": it.get("grade"),
                }
            )
        res_pair = (benchmarks, opportunities)
        if benchmarks or opportunities:
            await self._cache.set(cache_key, res_pair, ttl_seconds=35.0)
        return res_pair

    async def _try_fetch_fuyao_anomaly_explanations(self) -> list[dict[str, Any]]:
        """拉取扶摇 REST 独占的当日个股异动原因列表（60s 缓存）。"""
        rest = self._get_fuyao_rest()
        if rest is None or not hasattr(rest, "fetch_anomaly_analysis_list"):
            return []
        cache_key = "short_term:fuyao_anomaly_explanations"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached
        try:
            raw_items = await asyncio.wait_for(
                rest.fetch_anomaly_analysis_list(), timeout=3.5
            )
            out: list[dict[str, Any]] = []
            for it in raw_items or []:
                if not isinstance(it, dict) or not it.get("thscode"):
                    continue
                out.append(
                    {
                        "symbol": str(it["thscode"]),
                        "name": str(it.get("stock_name") or ""),
                        "tag_name": str(it.get("tag_name") or ""),
                        "analysis_content": str(it.get("analysis_content") or "").strip(),
                        "keywords": [str(k) for k in (it.get("keyword_list") or []) if k],
                    }
                )
            if out:
                await self._cache.set(cache_key, out, ttl_seconds=60.0)
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"扶摇盘中异动原因列表跳过: {exc}")
            return []

    async def _try_fetch_fuyao_short_term_pools(
        self, name_map: dict[str, str], ind_map: dict[str, str]
    ) -> dict[str, Any] | None:
        """并发拉取扶摇涨停/炸板/跌停池（单页 200 条按连板降序）、涨停晋级统计、严重异动监控与龙虎榜。"""
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured:
            return None
        cached = await self._cache.get("short_term:fuyao_pools_bundle")
        if cached is not None:
            return cached

        rest = self._get_fuyao_rest()

        async def _safe_mcp(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            try:
                res = await self._fuyao_mcp.call_tool("a-share", tool, args, timeout=6.5)  # type: ignore[union-attr]
                return (res.get("data") or {}) if isinstance(res, dict) else {}
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"扶摇短线工具 {tool} 跳过: {exc}")
                return {}

        async def _safe_rest(coro: Any, label: str) -> dict[str, Any]:
            try:
                res = await asyncio.wait_for(coro, timeout=6.5)
                return res if isinstance(res, dict) else {}
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"扶摇短线 REST {label} 跳过: {exc}")
                return {}

        if rest is not None:
            zt_data, zb_data, dt_data, lhb_data, stats_data, abn_data = await asyncio.gather(
                _safe_rest(
                    rest.fetch_limit_up_pool(page=1, size=200, sort_field="continue_day_cnt", sort_dir="desc"),
                    "limit_up_pool",
                ),
                _safe_rest(rest.fetch_limit_break_pool(page=1, size=200), "limit_break_pool"),
                _safe_rest(rest.fetch_limit_down_pool(page=1, size=200), "limit_down_pool"),
                _safe_rest(rest.fetch_dragon_tiger_list(board_type="all"), "dragon_tiger_list"),
                _safe_rest(rest.fetch_limit_up_statistics(), "limit_up_statistics"),
                _safe_rest(rest.fetch_abnormal_monitor_list(state="current", page=1, size=30), "abnormal_monitor"),
            )
        else:
            zt_data, zb_data, dt_data, lhb_data, stats_data, abn_data = await asyncio.gather(
                _safe_mcp(
                    "get_a_share_special_data_limit_up_pool",
                    {"page": 1, "size": 200, "sort_field": "continue_day_cnt", "sort_dir": "desc"},
                ),
                _safe_mcp("get_a_share_special_data_limit_break_pool", {"page": 1, "size": 200}),
                _safe_mcp("get_a_share_special_data_limit_down_pool", {"page": 1, "size": 200}),
                _safe_mcp("get_a_share_special_data_dragon_tiger_list", {"board_type": "all"}),
                _safe_mcp("get_a_share_special_data_limit_up_statistics", {}),
                _safe_mcp("get_a_share_special_data_abnormal_monitor_list", {"state": "current", "page": 1, "size": 30}),
            )

        zt_items = list(zt_data.get("item") or [])
        if not zt_items:
            return None

        # 单页 200 条覆盖绝大多数交易日；涨停潮超 200 家时再并发补齐后续页（最多 3 页 / 600 只）
        zb_items = list(zb_data.get("item") or [])
        dt_items = list(dt_data.get("item") or [])

        zt_pages = min(3, int((zt_data.get("pagination") or {}).get("pages") or 1))
        zb_pages = min(2, int((zb_data.get("pagination") or {}).get("pages") or 1))
        dt_pages = min(2, int((dt_data.get("pagination") or {}).get("pages") or 1))
        extra_tasks: list[tuple[str, Any]] = []
        for p in range(2, zt_pages + 1):
            extra_tasks.append((
                "zt",
                _safe_rest(rest.fetch_limit_up_pool(page=p, size=200, sort_field="continue_day_cnt", sort_dir="desc"), f"zt_p{p}")
                if rest is not None
                else _safe_mcp("get_a_share_special_data_limit_up_pool", {"page": p, "size": 200, "sort_field": "continue_day_cnt", "sort_dir": "desc"}),
            ))
        for p in range(2, zb_pages + 1):
            extra_tasks.append((
                "zb",
                _safe_rest(rest.fetch_limit_break_pool(page=p, size=200), f"zb_p{p}")
                if rest is not None
                else _safe_mcp("get_a_share_special_data_limit_break_pool", {"page": p, "size": 200}),
            ))
        for p in range(2, dt_pages + 1):
            extra_tasks.append((
                "dt",
                _safe_rest(rest.fetch_limit_down_pool(page=p, size=200), f"dt_p{p}")
                if rest is not None
                else _safe_mcp("get_a_share_special_data_limit_down_pool", {"page": p, "size": 200}),
            ))

        if extra_tasks:
            extra_results = await asyncio.gather(*(coro for _, coro in extra_tasks))
            for (kind, _), res in zip(extra_tasks, extra_results, strict=False):
                more = res.get("item") or []
                if kind == "zt":
                    zt_items.extend(more)
                elif kind == "zb":
                    zb_items.extend(more)
                elif kind == "dt":
                    dt_items.extend(more)

        limit_up: list[dict[str, Any]] = []
        seen_zt: set[str] = set()
        for it in zt_items:
            sym = str(it.get("thscode") or "").strip()
            if not sym or sym in seen_zt:
                continue
            seen_zt.add(sym)
            reason = str(it.get("limit_up_reason") or ind_map.get(sym) or "涨停")
            short_theme = reason.split("+")[0][:14]
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            raw_time = str(it.get("limit_up_time") or it.get("first_seal_time") or "09:35").strip()
            seal_ts = raw_time if len(raw_time) >= 8 else f"{raw_time}:00"
            limit_up.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": short_theme,
                    "price": float(it.get("last_price") or 0.0),
                    "pct_chg": round(float(it.get("price_change_ratio_pct") or 10.0), 2),
                    "continuous_boards": int(it.get("continue_day_cnt") or 1),
                    "continue_day_text": str(it.get("continue_day_text") or ""),
                    "first_seal_time": seal_ts,
                    "last_seal_time": seal_ts,
                    "broken_count": int(it.get("open_times") or 0),
                    "seal_amount": float(it.get("seal_money") or it.get("max_seal_money") or 0.0),
                    "turnover_rate": round(float(it.get("turnover_ratio_pct") or 0.0), 2),
                    # 严禁用 max_seal_money 冒充成交额，缺省留 0 由 _hydrate_pool 回填真实全天成交额
                    "amount": float(it.get("turnover") or 0.0),
                }
            )
        limit_up.sort(key=lambda x: (x["continuous_boards"], x["seal_amount"]), reverse=True)

        broken: list[dict[str, Any]] = []
        seen_zb: set[str] = set()
        for it in zb_items:
            sym = str(it.get("thscode") or "").strip()
            if not sym or sym in seen_zb:
                continue
            seen_zb.add(sym)
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            pct = round(float(it.get("price_change_ratio_pct") or 0.0), 2)
            limit_pct = get_limit_pct(sym, cn_name) * 100.0
            high_pct = round(max(limit_pct, pct), 2)
            broken.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or "A股标的",
                    "price": float(it.get("last_price") or 0.0),
                    "pct_chg": pct,
                    "high_pct": high_pct,
                    "pullback_pct": round(max(0.0, high_pct - pct), 2),
                    "first_seal_time": str(it.get("first_seal_time") or it.get("first_limit_time") or ""),
                    "broken_count": int(it.get("open_times") or 1),
                    "turnover_rate": round(float(it.get("turnover_ratio_pct") or 0.0), 2),
                    "amount": float(it.get("turnover") or 0.0),
                }
            )

        limit_down: list[dict[str, Any]] = []
        seen_dt: set[str] = set()
        for it in dt_items:
            sym = str(it.get("thscode") or "").strip()
            if not sym or sym in seen_dt:
                continue
            seen_dt.add(sym)
            cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
            limit_down.append(
                {
                    "symbol": sym,
                    "name": cn_name,
                    "theme": ind_map.get(sym) or UNIVERSE_THEME_MAP.get(sym) or "A股标的",
                    "price": float(it.get("last_price") or 0.0),
                    "pct_chg": round(float(it.get("price_change_ratio_pct") or -10.0), 2),
                    "pullback_pct": 0.0,
                    "first_seal_time": str(it.get("first_seal_time") or it.get("first_limit_time") or ""),
                    "broken_count": int(it.get("open_times") or 0),
                    "turnover_rate": round(float(it.get("turnover_ratio_pct") or 0.0), 2),
                    "amount": float(it.get("turnover") or 0.0),
                }
            )

        lhb_date = str(lhb_data.get("trade_date") or "")
        dragon_tiger = _parse_dragon_tiger(lhb_data, lhb_date, name_map, ind_map)

        # 解析官方涨停强度与晋级统计
        limit_up_stats: dict[str, Any] | None = None
        if stats_data and (stats_data.get("limit_up_stock_count") is not None or stats_data.get("page_boards")):
            sr = stats_data.get("seal_rate")
            limit_up_stats = {
                "trade_date": str(stats_data.get("trade_date") or ""),
                "seal_rate_pct": round(float(sr) * 100.0, 1) if sr is not None else None,
                "open_stock_count": int(stats_data.get("open_stock_count") or 0),
                "limit_up_stock_count": int(stats_data.get("limit_up_stock_count") or 0),
                "touched_limit_up_stock_count": int(stats_data.get("touched_limit_up_stock_count") or 0),
                "page_boards": list(stats_data.get("page_boards") or []),
                "exact_boards": list(stats_data.get("exact_boards") or []),
            }

        # 解析交易所官方严重异动/重点监控名单（按 symbol 去重，优先保留严重异动与最新监控窗口）
        abn_dedup: dict[str, dict[str, Any]] = {}
        for it in (abn_data.get("item") or []) if isinstance(abn_data, dict) else []:
            if not isinstance(it, dict) or not it.get("thscode"):
                continue
            sym_m = str(it["thscode"]).strip().upper()
            s_ms = it.get("start_date_ms")
            e_ms = it.get("end_date_ms")
            s_str = (
                datetime.fromtimestamp(float(s_ms) / 1000.0, tz=CN_TZ).strftime("%Y-%m-%d")
                if s_ms
                else ""
            )
            e_str = (
                datetime.fromtimestamp(float(e_ms) / 1000.0, tz=CN_TZ).strftime("%Y-%m-%d")
                if e_ms
                else "持续中"
            )
            m_type = int(it.get("monitor_type") or 0)
            entry_m = {
                "symbol": sym_m,
                "name": str(it.get("name") or ""),
                "monitor_type": m_type,
                "monitor_label": str(it.get("monitor_label") or ("严重异动" if m_type in (1, 2) else "重点监控")),
                "is_severe": m_type in (1, 2),
                "start_date": s_str,
                "end_date": e_str,
            }
            prev_m = abn_dedup.get(sym_m)
            if prev_m is None or (entry_m["is_severe"] and not prev_m["is_severe"]) or (
                entry_m["is_severe"] == prev_m["is_severe"] and entry_m["end_date"] > prev_m["end_date"]
            ):
                abn_dedup[sym_m] = entry_m
        abnormal_monitors = sorted(
            abn_dedup.values(), key=lambda x: (x["is_severe"], x["end_date"]), reverse=True
        )

        bundle = {
            "limit_up": limit_up,
            "broken": broken,
            "limit_down": limit_down,
            "dragon_tiger": dragon_tiger,
            "lhb_date": lhb_date,
            "zt_total": int((zt_data.get("pagination") or {}).get("total") or len(limit_up)),
            "zb_total": int((zb_data.get("pagination") or {}).get("total") or len(broken)),
            "dt_total": int((dt_data.get("pagination") or {}).get("total") or len(limit_down)),
            "limit_up_stats": limit_up_stats,
            "abnormal_monitors": abnormal_monitors,
        }
        await self._cache.set("short_term:fuyao_pools_bundle", bundle, ttl_seconds=45.0)
        return bundle


def _parse_dragon_tiger(lhb_data, lhb_date, name_map: dict[str, str], ind_map: dict[str, str]):
    dragon_tiger: list[dict[str, Any]] = []
    by_sym_idx: dict[str, int] = {}
    for it in lhb_data.get("stock_items") or []:
        sym = str(it.get("thscode") or "").strip()
        rng_days = int(it.get("range_days") or 1)
        if not sym:
            continue
        reason_tag = f"{rng_days}日榜"
        # 同股同日因 1日/3日等多原因上榜时合并为单卡并汇总原因，消除重复卡片与重复席位
        if sym in by_sym_idx:
            exist = dragon_tiger[by_sym_idx[sym]]
            if reason_tag not in exist["reason"]:
                exist["reason"] = f"{exist['reason']} + {reason_tag}"
            continue
        if len(dragon_tiger) >= 18:
            break
        cn_name = str(it.get("name") or "").strip() or name_map.get(sym, sym)
        concepts = [
            str(c.get("name") or "") for c in (it.get("concept_list") or []) if c.get("name")
        ]
        buy_v = float(it.get("buy_value") or 0.0)
        sell_v = float(it.get("sell_value") or 0.0)
        net_v = float(it.get("net_value") or (buy_v - sell_v))
        hot_net = float(it.get("hot_money_net_value") or 0.0)
        org_net = float(it.get("org_net_value") or 0.0)
        org_buy_num = int(it.get("org_buy_num") or 0)
        org_sell_num = int(it.get("org_sell_num") or 0)
        seat_tag = (
            "游资主买"
            if hot_net > 20_000_000
            else "游资兑现"
            if hot_net < -20_000_000
            else "机构主买"
            if org_net > 20_000_000
            else "机构/合力"
            if net_v > 0
            else "多空分歧"
        )
        by_sym_idx[sym] = len(dragon_tiger)
        sum_parts = [f"净额 {net_v / 1e8:+.2f} 亿"]
        if hot_net != 0:
            sum_parts.append(f"游资 {hot_net / 1e8:+.2f} 亿")
        if org_net != 0 or org_buy_num > 0 or org_sell_num > 0:
            sum_parts.append(f"机构 {org_net / 1e8:+.2f} 亿({org_buy_num}买/{org_sell_num}卖)")
        dragon_tiger.append(
            {
                "symbol": sym,
                "name": cn_name,
                "theme": concepts[0] if concepts else ind_map.get(sym, "龙虎榜"),
                "price": 0.0,
                "pct_chg": round(float(it.get("change") or 0.0) * 100.0, 2),
                "reason": f"{reason_tag}（{lhb_date}）",
                "limit_reason": str(it.get("limit_reason") or ""),
                "buy_amount": buy_v,
                "sell_amount": sell_v,
                "net_amount": net_v,
                "org_net_amount": org_net,
                "org_buy_num": org_buy_num,
                "org_sell_num": org_sell_num,
                "hot_money_net_amount": hot_net,
                "hot_rank": it.get("hot_rank"),
                "top_seats": concepts[:3] if concepts else [f"同花顺龙虎榜 {lhb_date}"],
                "seat_tag": seat_tag,
                "summary": " · ".join(sum_parts),
            }
        )
    return dragon_tiger
