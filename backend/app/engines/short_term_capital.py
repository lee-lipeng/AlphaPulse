from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.http import push2_cooldown_guard, shared_http_pool
from app.operations.scope import observing

from .short_term_common import _to_num


class ShortTermEngineCapitalMixin:
    # =========================================================================
    # 真实数据子通道与严密量化算法（Zero-Fake 核心实现）
    # =========================================================================
    async def _get_real_turnover_baselines(self) -> tuple[float, float]:
        """从 DuckDB 指数日线获取三市真实昨日总成交额与近 5 日平均总成交额（OPT-06）。"""
        cached = await self._cache.get("short_term:turnover_baselines")
        if cached is not None:
            return cached

        syms = ["000001.SH", "399001.SZ", "899050.BJ"]
        date_sums: dict[str, float] = {}
        date_markets: dict[str, set[str]] = {}
        today_iso = date.today().isoformat()

        for sym in syms:
            df = await self._lake.run_async(
                lambda s=sym: self._lake.get_daily_bars(s, limit=10, is_index=True)
            )
            # 自愈检查：若历史缓存中存在旧版点位估算导致的异常巨量 (>5万亿/单指数) 或全零成交额，自动强制重拉校准
            amts_raw = [float(x or 0.0) for x in df["amount"].to_list()] if not df.is_empty() else []
            has_corrupt_amt = (
                not df.is_empty()
                and (
                    any(x > 5_000_000_000_000.0 for x in amts_raw)
                    or (sym in ("000001.SH", "399001.SZ") and sum(1 for x in amts_raw if x > 0) < 3)
                )
            )
            if (df.is_empty() or has_corrupt_amt) and self._market_sync is not None:
                try:
                    df, _ = await self._market_sync.ensure_daily_bars(
                        sym, lookback_days=30, limit=10, force_refresh=has_corrupt_amt
                    )
                except Exception:  # noqa: BLE001
                    pass
            if not df.is_empty():
                for r in df.to_dicts():
                    d_str = str(r["trade_date"])[:10]
                    amt_val = float(r.get("amount") or 0.0)
                    if amt_val <= 0 or amt_val > 5_000_000_000_000.0:
                        continue
                    if d_str < today_iso or not trading_calendar.is_market_live():
                        date_sums[d_str] = date_sums.get(d_str, 0.0) + amt_val
                        date_markets.setdefault(d_str, set()).add(sym)

        # DATA-FIX-03：仅保留沪深两市主指数同时有效且合计成交额 >= 3000 亿元的完整交易日，杜绝单市场/零成交脏日拉低 5 日均量
        complete_dates = sorted(
            d
            for d, mkts in date_markets.items()
            if {"000001.SH", "399001.SZ"}.issubset(mkts) and date_sums.get(d, 0.0) >= 300_000_000_000.0
        )
        # 若本地缺少至少 2 个完整两市有效交易日，强制刷新沪深主指数日线重算基准
        if len(complete_dates) < 2 and self._market_sync is not None:
            for idx_sym in ("000001.SH", "399001.SZ"):
                try:
                    df_ref, _ = await self._market_sync.ensure_daily_bars(
                        idx_sym, lookback_days=30, limit=10, force_refresh=True
                    )
                    if not df_ref.is_empty():
                        for r in df_ref.to_dicts():
                            d_str = str(r["trade_date"])[:10]
                            amt_val = float(r.get("amount") or 0.0)
                            if amt_val <= 0 or amt_val > 5_000_000_000_000.0:
                                continue
                            if d_str < today_iso or not trading_calendar.is_market_live():
                                if idx_sym not in date_markets.get(d_str, set()):
                                    date_sums[d_str] = date_sums.get(d_str, 0.0) + amt_val
                                    date_markets.setdefault(d_str, set()).add(idx_sym)
                except Exception:  # noqa: BLE001
                    pass
            complete_dates = sorted(
                d
                for d, mkts in date_markets.items()
                if {"000001.SH", "399001.SZ"}.issubset(mkts) and date_sums.get(d, 0.0) >= 300_000_000_000.0
            )
        sorted_dates = complete_dates if complete_dates else [
            d for d in sorted(date_sums.keys()) if date_sums.get(d, 0.0) >= 300_000_000_000.0
        ]
        eff_td_iso = trading_calendar.effective_data_trading_day().isoformat()
        # 严格取小于当前有效交易日 (eff_td_iso) 的上一已完成交易日与近 5 日均值，杜绝盘前/未落湖时错取前天 T-2
        prior_dates = [d for d in sorted_dates if d < eff_td_iso]
        if prior_dates:
            prev_amt = date_sums[prior_dates[-1]]
            recent5 = [date_sums[d] for d in prior_dates[-5:]]
            ma5_amt = sum(recent5) / len(recent5)
            res = (prev_amt, ma5_amt)
            await self._cache.set("short_term:turnover_baselines", res, ttl_seconds=300.0)
            return res

        if not sorted_dates:
            return 0.0, 0.0

        prev_amt = date_sums[sorted_dates[-1]]
        recent5 = [date_sums[d] for d in sorted_dates[-5:]]
        ma5_amt = sum(recent5) / len(recent5)
        res = (prev_amt, ma5_amt)
        await self._cache.set("short_term:turnover_baselines", res, ttl_seconds=300.0)
        return res

    @staticmethod
    def _calc_intraday_volume_curve_ratio() -> float:
        """按 A 股真实 15 分钟分段 U 型累计成交经验分布曲线计算当前已成交权重（OPT-06）。"""
        now = datetime.now(CN_TZ)
        session = trading_calendar.get_session(now)
        if session not in (MarketSession.MORNING, MarketSession.LUNCH_BREAK, MarketSession.AFTERNOON):
            return 1.0
        if session == MarketSession.LUNCH_BREAK:
            return 0.575

        # 关键时间节点累计成交占比锚点 (经过开盘分钟数 -> 累计成交权重)
        knots = [
            (0, 0.03),
            (15, 0.145),   # 09:45
            (30, 0.245),   # 10:00
            (60, 0.385),   # 10:30
            (90, 0.488),   # 11:00
            (120, 0.575),  # 11:30
            (150, 0.668),  # 13:30
            (180, 0.758),  # 14:00
            (210, 0.862),  # 14:30
            (240, 1.000),  # 15:00
        ]
        t = now.time()
        elapsed_min = (
            max(1, (t.hour * 60 + t.minute) - (9 * 60 + 30))
            if t < time(11, 30)
            else 120 + max(1, (t.hour * 60 + t.minute) - (13 * 60))
        )
        elapsed_min = min(240, elapsed_min)
        for i in range(1, len(knots)):
            m0, w0 = knots[i - 1]
            m1, w1 = knots[i]
            if elapsed_min <= m1:
                ratio = (elapsed_min - m0) / max(1, m1 - m0)
                return round(w0 + (w1 - w0) * ratio, 4)
        return 1.0

    async def _fetch_real_capital_flows(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str, str]:
        """拉取东财多节点高速直连 / 新浪真实板块与个股主力资金流，并检测量价背离（OPT-03 单飞并发保护）。"""
        cached = await self._cache.get("short_term:real_capital_flows")
        if cached is not None:
            return cached

        async with self._cap_flow_lock:
            cached = await self._cache.get("short_term:real_capital_flows")
            if cached is not None:
                return cached
            return await self._fetch_real_capital_flows_unlocked(ind_map)

    async def _fetch_real_capital_flows_unlocked(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str, str]:

        sector_flows: list[dict[str, Any]] = []
        stock_flows: list[dict[str, Any]] = []
        sec_src = "unavailable"
        stk_src = "unavailable"

        # 通道 1（首选 · ~350ms 免反爬）：新浪 MoneyFlow 官方 JSON 优先，避免东财 push2 限流拖慢与日志降级刷屏
        get_prov = getattr(self._router, "get_provider", None)
        em_prov = get_prov("eastmoney") if callable(get_prov) else None
        sina_prov = get_prov("sina") if callable(get_prov) else None

        if sina_prov is not None and hasattr(sina_prov, "fetch_capital_flows_fast"):
            try:
                s_sec, s_stk = await asyncio.wait_for(
                    sina_prov.fetch_capital_flows_fast(ind_map), timeout=3.5
                )
                if s_sec:
                    sector_flows = s_sec
                    sec_src = "sina_moneyflow_sector"
                if s_stk:
                    stock_flows = s_stk
                    stk_src = "sina_moneyflow_individual"
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"新浪高速资金流主通道降级: {exc}")

        # 通道 2（备源）：仅当新浪缺失且东财 push2 未处于限流冷却期时才调用东财补齐，绝不反复撞墙
        if (
            (not sector_flows or not stock_flows)
            and em_prov is not None
            and hasattr(em_prov, "fetch_capital_flows_fast")
            and not push2_cooldown_guard.is_cooling()
        ):
            try:
                em_sec, em_stk = await asyncio.wait_for(
                    em_prov.fetch_capital_flows_fast(ind_map), timeout=3.0
                )
                if not sector_flows and em_sec:
                    sector_flows = em_sec
                    sec_src = "eastmoney_direct_sector"
                if not stock_flows and em_stk:
                    stock_flows = em_stk
                    stk_src = "eastmoney_direct_individual"
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"东财高速直连资金流备源跳过: {exc}")

        # 若全部上游瞬时不可达但存在容灾宽限期内的上次真实快照，平滑回退热快照避免空白或超时
        if not sector_flows and not stock_flows:
            stale_bundle = await self._cache.get_stale("short_term:real_capital_flows")
            if stale_bundle is not None:
                return stale_bundle

        if stock_flows:
            trade_dt = trading_calendar.effective_data_trading_day()
            cf_rows_to_persist = [
                {
                    "symbol": s["symbol"],
                    "trade_date": trade_dt,
                    "name": s["name"],
                    "pct_chg": s["pct_chg"],
                    "main_net": s["main_net_inflow"],
                    "main_net_ratio": s["main_net_ratio"],
                    "super_large_net": s["super_large_net"],
                    "large_net": s["large_net"],
                    "mid_net": s.get("mid_net", 0.0),
                    "small_net": s["retail_net"],
                }
                for s in stock_flows[:500]
            ]
            try:
                if not observing.get():
                    await self._lake.run_async(self._lake.upsert_capital_flows, cf_rows_to_persist)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"持久化个股主力资金流跳过: {exc}")

        stock_flows.sort(key=lambda x: x["main_net_inflow"], reverse=True)
        inflow_top = [x for x in stock_flows if x["main_net_inflow"] > 0][:20]
        outflow_top = sorted(
            [x for x in stock_flows if x["main_net_inflow"] < 0],
            key=lambda x: x["main_net_inflow"],
        )[:20]
        divergences = sorted(
            [x for x in stock_flows if x.get("divergence_tag")],
            key=lambda x: abs(x["main_net_inflow"]),
            reverse=True,
        )[:15]

        status = (
            "live"
            if (sector_flows or stock_flows) and trading_calendar.is_market_live()
            else ("cached" if (sector_flows or stock_flows) else "unavailable")
        )
        combined_src = f"{sec_src}+{stk_src}"
        bundle = (sector_flows, inflow_top, outflow_top, divergences, status, combined_src)
        if status != "unavailable":
            ttl = 25.0 if trading_calendar.is_market_live() else 300.0
            await self._cache.set(
                "short_term:real_capital_flows", bundle, ttl_seconds=ttl, stale_ttl_seconds=900.0
            )
        return bundle

    async def _fetch_real_post_northbound_macro(self, market_turnover: float) -> dict[str, Any]:
        """获取沪深交易所真实两融余额、陆股通成交占比与实时离岸人民币汇率（OPT-06）。"""
        cached = await self._cache.get("short_term:real_macro_nb")
        if cached is not None:
            return cached

        def _sync_margin_and_hsgt() -> dict[str, Any]:
            import akshare as ak

            margin_bal_yi: float | None = None
            margin_buy_yi: float | None = None
            margin_dt = ""
            hsgt_share: float | None = None

            try:
                # DATA-FIX-09：扩大拉取窗口并按信用交易日期升序排序后再取最新行（AKShare 上交所两融默认倒序返回！）
                start_s = (date.today() - timedelta(days=30)).strftime("%Y%m%d")
                end_s = date.today().strftime("%Y%m%d")
                df_sh = ak.stock_margin_sse(start_date=start_s, end_date=end_s)
                if df_sh is not None and not df_sh.empty:
                    if "信用交易日期" in df_sh.columns:
                        df_sh = df_sh.sort_values(by="信用交易日期", ascending=True)
                    last_sh = df_sh.iloc[-1]
                    sh_bal = _to_num(last_sh.get("融资融券余额")) / 1e8
                    sh_buy = _to_num(last_sh.get("融资买入额")) / 1e8
                    raw_dt = str(last_sh.get("信用交易日期") or "").replace("-", "")[:8]
                    margin_dt = f"{raw_dt[:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}" if len(raw_dt) == 8 else raw_dt

                    sz_bal = 0.0
                    sz_buy = 0.0
                    if len(raw_dt) == 8:
                        try:
                            df_sz = ak.stock_margin_szse(date=raw_dt)
                            if df_sz is not None and not df_sz.empty:
                                raw_sz_bal = _to_num(df_sz.iloc[0].get("融资融券余额"))
                                raw_sz_buy = _to_num(df_sz.iloc[0].get("融资买入额"))
                                sz_bal = raw_sz_bal / 1e8 if raw_sz_bal > 1e6 else raw_sz_bal
                                sz_buy = raw_sz_buy / 1e8 if raw_sz_buy > 1e6 else raw_sz_buy
                        except Exception:  # noqa: BLE001
                            pass
                    margin_bal_yi = round(sh_bal + sz_bal, 1) if sh_bal > 0 else None
                    margin_buy_yi = round(sh_buy + sz_buy, 1) if sh_buy > 0 else None
            except Exception:  # noqa: BLE001
                pass

            try:
                df_hsgt = ak.stock_hsgt_fund_flow_summary_em()
                if df_hsgt is not None and not df_hsgt.empty:
                    nb_rows = df_hsgt[df_hsgt["资金方向"].astype(str).str.contains("北向")]
                    nb_amt_yi = sum(_to_num(r.get("成交总额")) for r in nb_rows.to_dict(orient="records"))
                    if nb_amt_yi > 0 and market_turnover > 0:
                        hsgt_share = round((nb_amt_yi * 1e8) / market_turnover * 100.0, 2)
            except Exception:  # noqa: BLE001
                pass

            return {
                "margin_balance_yi": margin_bal_yi,
                "margin_net_buy_yi": margin_buy_yi,
                "margin_as_of": margin_dt,
                "hsgt_share_pct": hsgt_share,
            }

        async def _fetch_fx() -> str:
            try:
                client = shared_http_pool.get_client()
                resp = await client.get(
                    "https://hq.sinajs.cn/list=fx_susdcnh",
                    headers={"Referer": "https://finance.sina.com.cn"},
                    timeout=httpx.Timeout(2.5, connect=1.5),
                )
                txt = resp.content.decode("gbk", errors="ignore")
                if '"' in txt:
                    fields = txt.split('"', 2)[1].split(",")
                    for candidate in (fields[1] if len(fields) > 1 else "", fields[8] if len(fields) > 8 else ""):
                        val = _to_num(candidate)
                        if 5.5 < val < 9.5:
                            return f"{val:.4f}"
                resp_t = await client.get(
                    "https://qt.gtimg.cn/q=whUSDCNH",
                    headers={"Referer": "https://gu.qq.com/"},
                    timeout=httpx.Timeout(2.5, connect=1.5),
                )
                parts = resp_t.content.decode("gbk", errors="ignore").split("~")
                if len(parts) > 3 and 5.5 < _to_num(parts[3]) < 9.5:
                    return f"{_to_num(parts[3]):.4f}"
            except Exception:  # noqa: BLE001
                pass
            return "—"

        get_prov = getattr(self._router, "get_provider", None)
        has_live_providers = callable(get_prov) and get_prov("eastmoney") is not None
        if not has_live_providers:
            out_offline = {
                "margin_balance_yi": None,
                "margin_net_buy_yi": None,
                "margin_as_of": "",
                "hsgt_share_pct": None,
                "usd_cnh": "—",
                "status": "partial",
            }
            return out_offline

        m_res, fx_str = await asyncio.gather(
            asyncio.wait_for(asyncio.to_thread(_sync_margin_and_hsgt), timeout=4.0),
            _fetch_fx(),
            return_exceptions=True,
        )
        m_dict = m_res if isinstance(m_res, dict) else {}
        fx_val = fx_str if isinstance(fx_str, str) else "—"
        out = {
            "margin_balance_yi": m_dict.get("margin_balance_yi"),
            "margin_net_buy_yi": m_dict.get("margin_net_buy_yi"),
            "margin_as_of": m_dict.get("margin_as_of") or "",
            "hsgt_share_pct": m_dict.get("hsgt_share_pct"),
            "usd_cnh": fx_val,
            "status": "live" if m_dict.get("margin_balance_yi") else "partial",
        }
        await self._cache.set("short_term:real_macro_nb", out, ttl_seconds=600.0, stale_ttl_seconds=7200.0)
        return out
