from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from loguru import logger

from app.core.calendar import trading_calendar
from app.core.symbol import (
    get_limit_pct,
    normalize_symbol,
)

from .short_term_common import _to_num


class ShortTermEngineAkshareMixin:
    async def _try_fetch_akshare_four_pools(self, ind_map: dict[str, str]) -> dict[str, Any]:
        """并发拉取东财真实涨停池、炸板池、跌停池与昨日涨停今日表现（OPT-05 优先异步直连 ~80ms）。"""
        cached = await self._cache.get("short_term:ak_four_pools")
        if cached is not None:
            return cached

        trade_str = trading_calendar.effective_data_trading_day().strftime("%Y%m%d")

        # 首选通道：通过 EastmoneyDirectProvider 异步并发直连 push2ex 四池（~80ms 零阻塞）
        get_prov = getattr(self._router, "get_provider", None)
        em_prov = get_prov("eastmoney") if callable(get_prov) else None
        if em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
            try:
                fast_res = await asyncio.wait_for(
                    em_prov.fetch_four_pools_fast(trade_str, ind_map), timeout=4.0
                )
                if fast_res["limit_up"] or fast_res["prev_limit_up"]:
                    ak_ttl = 30.0 if trading_calendar.is_market_live() else 300.0
                    await self._cache.set(
                        "short_term:ak_four_pools", fast_res, ttl_seconds=ak_ttl, stale_ttl_seconds=900.0
                    )
                    return fast_res
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"东财高速直连四池降级备源: {exc}")

        if em_prov is None:
            return {
                "limit_up": [],
                "broken": [],
                "limit_down": [],
                "prev_limit_up": [],
                "prev_board_counts": {},
            }

        try:
            res = await asyncio.wait_for(
                asyncio.to_thread(_sync_akshare_pools, trade_str, ind_map), timeout=6.0
            )
            if res["limit_up"] or res["prev_limit_up"]:
                await self._cache.set("short_term:ak_four_pools", res, ttl_seconds=45.0)
            return res
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"东财四池并发拉取跳过: {exc}")
            return {
                "limit_up": [],
                "broken": [],
                "limit_down": [],
                "prev_limit_up": [],
                "prev_board_counts": {},
            }

    async def _try_fetch_akshare_lhb(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], str]:
        """拉取东财最近已披露交易日真实龙虎榜明细（OPT-05，绝不伪造假游资席位）。"""
        cached = await self._cache.get("short_term:real_lhb")
        if cached is not None:
            return cached

        def _sync_lhb() -> tuple[list[dict[str, Any]], str]:
            import akshare as ak

            start_s = (date.today() - timedelta(days=7)).strftime("%Y%m%d")
            end_s = date.today().strftime("%Y%m%d")
            df = ak.stock_lhb_detail_em(start_date=start_s, end_date=end_s)
            if df is None or df.empty:
                return [], ""

            # 取最近一个已披露榜单交易日
            df["日期_str"] = df["上榜日"].astype(str).str.slice(0, 10)
            latest_dt = str(df["日期_str"].max())
            sub = df[df["日期_str"] == latest_dt]

            seen: set[str] = set()
            items: list[dict[str, Any]] = []
            for r in sub.to_dict(orient="records"):
                code = str(r.get("代码") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                if std in seen:
                    continue
                seen.add(std)
                buy_amt = _to_num(r.get("龙虎榜买入额"))
                sell_amt = _to_num(r.get("龙虎榜卖出额"))
                net_amt = _to_num(r.get("龙虎榜净买额")) or (buy_amt - sell_amt)
                reason = str(r.get("上榜原因") or "异常波动上榜")
                tag = "净买主导" if net_amt > 2e7 else ("净卖兑现" if net_amt < -2e7 else "多空均衡")
                items.append(
                    {
                        "symbol": std,
                        "name": str(r.get("名称") or std),
                        "theme": ind_map.get(std, "龙虎榜"),
                        "price": _to_num(r.get("收盘价")),
                        "pct_chg": round(_to_num(r.get("涨跌幅")), 2),
                        "reason": f"{reason} ({latest_dt})",
                        "buy_amount": buy_amt,
                        "sell_amount": sell_amt,
                        "net_amount": net_amt,
                        "top_seats": [f"上榜日 {latest_dt}", reason[:18]],
                        "seat_tag": tag,
                        "summary": f"龙虎榜净买额 {net_amt / 1e8:+.2f} 亿 · 占总成交 {_to_num(r.get('净买额占总成交比')):.1f}%",
                    }
                )
            items.sort(key=lambda x: abs(x["net_amount"]), reverse=True)
            return items[:20], latest_dt

        get_prov = getattr(self._router, "get_provider", None)
        if not (callable(get_prov) and get_prov("eastmoney") is not None):
            return [], ""

        try:
            res = await asyncio.wait_for(asyncio.to_thread(_sync_lhb), timeout=4.5)
            if res[0]:
                await self._cache.set(
                    "short_term:real_lhb", res, ttl_seconds=300.0, stale_ttl_seconds=3600.0
                )
            return res
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"真实龙虎榜拉取暂空: {exc}")
            stale = await self._cache.get_stale("short_term:real_lhb")
            return stale if stale is not None else ([], "")


def _sync_akshare_pools(trade_str, ind_map: dict[str, str]) -> dict[str, Any]:
    import akshare as ak

    lu_list: list[dict[str, Any]] = []
    zb_list: list[dict[str, Any]] = []
    dt_list: list[dict[str, Any]] = []
    prev_list: list[dict[str, Any]] = []
    prev_board_counts: dict[int, int] = {}

    try:
        df_zt = ak.stock_zt_pool_em(date=trade_str)
        if df_zt is not None and not df_zt.empty:
            for r in df_zt.to_dict(orient="records"):
                code = str(r.get("代码") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                raw_ft = str(r.get("首次封板时间") or "093000").zfill(6)
                ft_fmt = f"{raw_ft[:2]}:{raw_ft[2:4]}:{raw_ft[4:6]}"
                lu_list.append(
                    {
                        "symbol": std,
                        "name": str(r.get("名称") or std),
                        "theme": str(r.get("所属行业") or ind_map.get(std, "涨停标的")),
                        "price": _to_num(r.get("最新价")),
                        "pct_chg": round(_to_num(r.get("涨跌幅")), 2),
                        "continuous_boards": int(_to_num(r.get("连板数")) or 1),
                        "first_seal_time": ft_fmt,
                        "last_seal_time": ft_fmt,
                        "broken_count": int(_to_num(r.get("炸板次数"))),
                        "seal_amount": _to_num(r.get("封板资金")),
                        "turnover_rate": round(_to_num(r.get("换手率")), 2),
                        "amount": _to_num(r.get("成交额")),
                    }
                )
            lu_list.sort(key=lambda x: (x["continuous_boards"], x["seal_amount"]), reverse=True)
    except Exception:  # noqa: BLE001
        pass

    try:
        df_zb = ak.stock_zt_pool_zbgc_em(date=trade_str)
        if df_zb is not None and not df_zb.empty:
            for r in df_zb.to_dict(orient="records"):
                code = str(r.get("代码") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                pct = round(_to_num(r.get("涨跌幅")), 2)
                lim_pct = get_limit_pct(std, str(r.get("名称") or "")) * 100.0
                zb_list.append(
                    {
                        "symbol": std,
                        "name": str(r.get("名称") or std),
                        "theme": str(r.get("所属行业") or ind_map.get(std, "炸板股")),
                        "price": _to_num(r.get("最新价")),
                        "pct_chg": pct,
                        "high_pct": round(lim_pct, 2),
                        "pullback_pct": round(max(0.0, lim_pct - pct), 2),
                        "turnover_rate": round(_to_num(r.get("换手率")), 2),
                        "amount": _to_num(r.get("成交额")),
                    }
                )
    except Exception:  # noqa: BLE001
        pass

    try:
        df_dt = ak.stock_zt_pool_dtgc_em(date=trade_str)
        if df_dt is not None and not df_dt.empty:
            for r in df_dt.to_dict(orient="records"):
                code = str(r.get("代码") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                dt_list.append(
                    {
                        "symbol": std,
                        "name": str(r.get("名称") or std),
                        "theme": str(r.get("所属行业") or ind_map.get(std, "跌停股")),
                        "price": _to_num(r.get("最新价")),
                        "pct_chg": round(_to_num(r.get("涨跌幅")), 2),
                        "pullback_pct": 0.0,
                        "turnover_rate": round(_to_num(r.get("换手率")), 2),
                        "amount": _to_num(r.get("成交额")),
                    }
                )
    except Exception:  # noqa: BLE001
        pass

    try:
        df_prev = ak.stock_zt_pool_previous_em(date=trade_str)
        if df_prev is not None and not df_prev.empty:
            for r in df_prev.to_dict(orient="records"):
                code = str(r.get("代码") or "").strip().zfill(6)
                if not code:
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                y_boards = int(_to_num(r.get("昨日连板数")) or 1)
                prev_board_counts[y_boards] = prev_board_counts.get(y_boards, 0) + 1
                cur_pct = round(_to_num(r.get("涨跌幅")), 2)
                open_pct = round(_to_num(r.get("开盘涨幅") or r.get("涨跌幅")), 2)
                prev_list.append(
                    {
                        "symbol": std,
                        "name": str(r.get("名称") or std),
                        "theme": str(r.get("所属行业") or ind_map.get(std, "昨涨停")),
                        "open_premium_pct": open_pct,
                        "current_pct": cur_pct,
                        "price": _to_num(r.get("最新价")),
                        "amount": _to_num(r.get("成交额")),
                        "prev_boards": y_boards,
                    }
                )
            prev_list.sort(key=lambda x: x["current_pct"], reverse=True)
    except Exception:  # noqa: BLE001
        pass

    return {
        "limit_up": lu_list,
        "broken": zb_list,
        "limit_down": dt_list,
        "prev_limit_up": prev_list,
        "prev_board_counts": prev_board_counts,
    }
