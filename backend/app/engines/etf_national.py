"""国家队持仓多季度穿透、尾盘护盘+IOPV监测与 18 只核心宽基 ETF 交易所真实份额资金流引擎（OPT-04 & OPT-12）。

核心口径与数据对齐规范（与上交所/深交所/东方财富/同花顺完全一致）：
1. 份额来源：直接并发请求上交所官方 `COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L`（单位严格为万份 × 1e4）
   与深交所官方 `scsj_fund_jjgm`（支持按单只 ETF 一次拉取 6 个月日度官方份额，单位严格为份/万份），
   采用 `httpx.AsyncClient(trust_env=False)` 直连，彻底规避系统代理劫持与单位错位；
2. 净值口径：接入天天基金/东方财富官方历史单位净值 `pingzhongdata/{code}.js`（与同花顺 F10 净值四位小数一致），
   严格按 `NetFlow_t = (Shares_t - Shares_{t-1}) × NAV_t` 与 `AUM_t = Shares_t × NAV_t` 核算真实净申赎与规模；
3. 零脏数据与零平线污染：DuckDB `etf_share_daily` 引入 `source` 核验字段，自动隔离并清洗旧版 `legacy` 脏数据，
   严禁将缺失交易日的平线插值写回数据库；
4. 长周期时间线：支持 60 / 120 / 250 / 500 交易日（近 3 月至近 2 年）自由切换，首屏同步拉取近 65 日保证实时准确，
   更长历史自动后台分批回补入库并持久化；同步提供单品、同跟踪指数合并、18 大宽基全口径三条长周期资金流曲线；
5. 国家队季报穿透：直连东财数据中心 `RPT_F10_EH_FREEHOLDERS` 一次拉取近 8 个财报季（约 2 年）全历史十大流通股东，
   支持多季度报告期切换与国家队持仓演变趋势追踪，彻底告别单季度固定截面与错配变动文案。
"""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake

from .etf_national_analysis import NationalEtfEngineAnalysisMixin, _classify_volume_surge
from .etf_national_common import _CTX_FORCE_REFRESH as _CTX_FORCE_REFRESH
from .etf_national_common import _CTX_WINDOW_DAYS as _CTX_WINDOW_DAYS
from .etf_national_common import _EM_DATACENTER_URL as _EM_DATACENTER_URL
from .etf_national_common import _EM_NAV_URL_TMPL as _EM_NAV_URL_TMPL
from .etf_national_common import _NAV_TREND_RE as _NAV_TREND_RE
from .etf_national_common import _SHAREHOLDER_SCAN_TARGETS as _SHAREHOLDER_SCAN_TARGETS
from .etf_national_common import _SSE_HEADERS as _SSE_HEADERS
from .etf_national_common import _SSE_URL as _SSE_URL
from .etf_national_common import _SZSE_HEADERS as _SZSE_HEADERS
from .etf_national_common import _SZSE_JSON_URL as _SZSE_JSON_URL
from .etf_national_common import _SZSE_XLSX_URL as _SZSE_XLSX_URL
from .etf_national_common import BROAD_ETF_CATALOG as BROAD_ETF_CATALOG
from .etf_national_common import _classify_national_holder as _classify_national_holder
from .etf_national_common import _format_report_period as _format_report_period
from .etf_national_common import _parse_szse_xlsx_bytes as _parse_szse_xlsx_bytes
from .etf_national_common import _recent_trading_days as _recent_trading_days
from .etf_national_common import _safe_f as _safe_f
from .etf_national_history import NationalEtfEngineHistoryMixin
from .etf_national_holders import NationalEtfEngineHoldersMixin


class NationalEtfEngine(
    NationalEtfEngineHistoryMixin,
    NationalEtfEngineAnalysisMixin,
    NationalEtfEngineHoldersMixin,
):
    """国家队多季度持仓穿透与 18 大宽基 ETF 交易所真实份额长周期资金流引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        market_sync: MarketSyncService,
        cache: MemoryTTLCache,
        db: DatabaseManager | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._market_sync = market_sync
        self._cache = cache
        self._db = db
        self._holder_lock = asyncio.Lock()
        self._sync_lock = asyncio.Lock()
        self._backfill_task: asyncio.Task[None] | None = None
        self._backfill_target_days: int = 0
        self._sse_empty_dates: set[date] = set()
        self._legacy_checked: bool = False

    async def close(self) -> None:
        """先结束历史回补，再由容器关闭行情源和数据湖。"""
        task = self._backfill_task
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._backfill_task = None

    def _has_live_market_provider(self) -> bool:
        """判断路由是否挂载真实行情源（离线单测桩未挂载 eastmoney 时跳过外网请求）。"""
        get_prov = getattr(self._router, "get_provider", None)
        return callable(get_prov) and get_prov("eastmoney") is not None

    async def get_overview(
        self,
        focus_symbol: str = "510300.SH",
        holder_category: str = "ALL",
        window_days: int = 250,
        report_period: str = "LATEST",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """聚合 18 只宽基 ETF 交易所真实份额矩阵、长周期历史曲线、尾盘+IOPV 护盘监测与多季度国家队持仓。"""
        syms = [item["symbol"] for item in BROAD_ETF_CATALOG]
        if focus_symbol not in syms:
            focus_symbol = "510300.SH"
        eff_window = max(20, min(600, int(window_days or 250)))

        # 协程隔离传参（保持 `_fetch_official_exchange_shares(syms)` 单参签名兼容单测 monkeypatch）
        tok_win = _CTX_WINDOW_DAYS.set(eff_window)
        tok_ref = _CTX_FORCE_REFRESH.set(bool(force_refresh))
        try:
            return await self._get_overview_impl(
                syms=syms,
                focus_symbol=focus_symbol,
                holder_category=holder_category,
                eff_window=eff_window,
                report_period=report_period,
                force_refresh=force_refresh,
            )
        finally:
            _CTX_WINDOW_DAYS.reset(tok_win)
            _CTX_FORCE_REFRESH.reset(tok_ref)

    async def _get_overview_impl(
        self,
        syms: list[str],
        focus_symbol: str,
        holder_category: str,
        eff_window: int,
        report_period: str,
        force_refresh: bool,
    ) -> dict[str, Any]:

        if force_refresh:
            await self._cache.delete("etf:official_exchange_shares")
            await self._cache.delete("etf:official_nav_history")
            await self._cache.delete("etf:live_iopv_map")
            await self._cache.invalidate_prefix("etf:tail_surge_map:")

        quotes_task = self._router.fetch_spot_quotes(syms + ["000001.SH", "000300.SH"])
        exchange_shares_task = self._fetch_official_exchange_shares(syms)
        nav_history_task = self._fetch_official_nav_history(syms)
        iopv_task = self._fetch_live_etf_iopv_map(syms)
        bars_task = asyncio.gather(*[self._load_etf_bars(s, eff_window) for s in syms])

        (quotes, source), official_shares, nav_history, iopv_map, bars_list = await asyncio.gather(
            quotes_task, exchange_shares_task, nav_history_task, iopv_task, bars_task
        )
        quote_map: dict[str, QuoteSnapshot] = {q.symbol: q for q in quotes}
        sh_quote = quote_map.get("000001.SH")

        # 针对核心护盘锚 ETF 计算 14:00-15:00 尾盘放量倍数（OPT-12）
        core_syms = [m["symbol"] for m in BROAD_ETF_CATALOG if m["national_core"]][:5]
        tail_surge_map = await self._compute_late_session_surge(core_syms)

        etf_rows: list[dict[str, Any]] = []
        series_by_symbol: dict[str, list[dict[str, Any]]] = {}
        national_core_factors: list[dict[str, Any]] = []
        index_agg_map: dict[str, dict[str, Any]] = {}
        latest_shares_as_of = ""

        eff_td_iso = trading_calendar.effective_data_trading_day().isoformat()
        session = trading_calendar.get_session().value
        elapsed_min = trading_calendar.elapsed_trading_minutes()
        any_intraday_projected = False
        global_projection_factor = 1.0

        for meta, df in zip(BROAD_ETF_CATALOG, bars_list, strict=False):
            sym = meta["symbol"]
            q = quote_map.get(sym)
            iopv_info = iopv_map.get(sym) or {}
            sym_nav_map = nav_history.get(sym) or {}
            sym_official_hist = official_shares.get(sym) or []
            series, sym_shares_as_of = await self._lake.run_async(
                lambda _sym=sym, _df=df, _q=q, _oh=sym_official_hist, _nm=sym_nav_map: self._sync_real_share_series(
                    sym=_sym,
                    df=_df,
                    spot=_q,
                    official_history=_oh,
                    nav_map=_nm,
                    window_days=eff_window,
                )
            )
            series_by_symbol[sym] = series
            if sym_shares_as_of and sym_shares_as_of > latest_shares_as_of:
                latest_shares_as_of = sym_shares_as_of

            latest = series[-1] if series else None
            prev = series[-2] if len(series) >= 2 else None
            flow_1d = float(latest["net_flow_yuan"]) if latest else 0.0
            flow_5d = sum(float(x["net_flow_yuan"]) for x in series[-5:])
            flow_20d = sum(float(x["net_flow_yuan"]) for x in series[-20:])
            flow_60d = sum(float(x["net_flow_yuan"]) for x in series[-60:])

            cur_shares = float(latest["shares"]) if latest else 0.0
            cur_shares_yi = round(cur_shares / 1e8, 2)
            shares_chg_1d_yi = (
                round((cur_shares - float(prev["shares"])) / 1e8, 2)
                if (latest and prev and float(prev["shares"]) > 0)
                else 0.0
            )
            shares_chg_5d_yi = (
                round((cur_shares - float(series[-6]["shares"])) / 1e8, 2)
                if len(series) >= 6 and float(series[-6]["shares"]) > 0
                else (
                    round((cur_shares - float(series[0]["shares"])) / 1e8, 2)
                    if len(series) >= 2 and float(series[0]["shares"]) > 0
                    else 0.0
                )
            )
            shares_chg_20d_yi = (
                round((cur_shares - float(series[-21]["shares"])) / 1e8, 2)
                if len(series) >= 21 and float(series[-21]["shares"]) > 0
                else (
                    round((cur_shares - float(series[0]["shares"])) / 1e8, 2)
                    if len(series) >= 2 and float(series[0]["shares"]) > 0
                    else 0.0
                )
            )

            hist_rows = (
                [
                    r
                    for r in df.tail(30).to_dicts()
                    if str(r.get("trade_date", ""))[:10] < eff_td_iso
                ]
                if not df.is_empty()
                else []
            )
            hist_amts = [
                float(r["amount"]) for r in hist_rows if float(r.get("amount") or 0.0) > 0
            ][-20:]
            bar_amts = (
                [float(x) for x in df["amount"].tail(20).to_list() if x is not None and x > 0]
                if (not df.is_empty() and "amount" in df.columns)
                else []
            )
            base_amts = hist_amts or bar_amts
            avg_amt_20d = sum(base_amts) / len(base_amts) if base_amts else 0.0

            hist_vols = [
                float(r["volume"]) for r in hist_rows if float(r.get("volume") or 0.0) > 0
            ][-20:]
            bar_vols = (
                [float(x) for x in df["volume"].tail(20).to_list() if x is not None and x > 0]
                if (not df.is_empty() and "volume" in df.columns)
                else []
            )
            base_vols = hist_vols or bar_vols
            vol_baseline_days = len(base_vols)
            avg_vol_20d = sum(base_vols) / len(base_vols) if base_vols else 0.0

            today_price = (
                q.price
                if (q and q.price > 0)
                else (
                    float(latest["close"])
                    if latest
                    else (
                        float(df["close"][-1] or 0.0)
                        if (not df.is_empty() and "close" in df.columns)
                        else 0.0
                    )
                )
            )
            today_pct = q.pct_chg if q else (float(latest["pct_chg"]) if latest else 0.0)
            today_amt = (
                q.amount
                if (q and q.amount > 0)
                else (
                    float(df["amount"][-1] or 0.0)
                    if (not df.is_empty() and "amount" in df.columns)
                    else 0.0
                )
            )
            today_vol = (
                q.volume
                if (q and q.volume > 0)
                else (
                    float(df["volume"][-1] or 0.0)
                    if (not df.is_empty() and "volume" in df.columns)
                    else 0.0
                )
            )
            if today_vol <= 0 and today_amt > 0 and today_price > 0:
                today_vol = today_amt / today_price

            is_intraday_row = (
                0 < elapsed_min < 240 and q is not None and (q.volume > 0 or q.amount > 0)
            )
            proj_factor = (240.0 / max(5, elapsed_min)) if is_intraday_row else 1.0
            if is_intraday_row:
                any_intraday_projected = True
                global_projection_factor = proj_factor

            proj_today_vol = today_vol * proj_factor
            proj_today_amt = today_amt * proj_factor

            vol_ratio_actual_20d = (
                round(today_vol / avg_vol_20d, 2) if (avg_vol_20d > 0 and today_vol > 0) else 0.0
            )
            vol_surge_ratio_20d = (
                round(proj_today_vol / avg_vol_20d, 2)
                if (avg_vol_20d > 0 and today_vol > 0)
                else 0.0
            )
            vol_surge_pct_20d = (
                round((vol_surge_ratio_20d - 1.0) * 100.0, 1)
                if (avg_vol_20d > 0 and today_vol > 0)
                else 0.0
            )
            vol_delta_20d = (
                round(proj_today_vol - avg_vol_20d, 2)
                if (avg_vol_20d > 0 and today_vol > 0)
                else 0.0
            )
            has_amt_baseline = avg_amt_20d > 0
            amt_ratio_actual_20d = (
                round(today_amt / avg_amt_20d, 2) if (has_amt_baseline and today_amt > 0) else None
            )
            amt_surge_ratio_20d = (
                round(proj_today_amt / avg_amt_20d, 2)
                if (has_amt_baseline and today_amt > 0)
                else None
            )
            vol_multiple = (
                amt_surge_ratio_20d
                if (amt_surge_ratio_20d is not None and avg_amt_20d > 1.0)
                else (vol_surge_ratio_20d if vol_surge_ratio_20d > 0 else 1.0)
            )
            surge_level, vp_signal = _classify_volume_surge(
                vol_surge_ratio_20d, today_pct, today_vol > 0 and avg_vol_20d > 0
            )
            latest_nav = (
                float(latest["nav"])
                if (latest and float(latest.get("nav") or 0.0) > 0)
                else today_price
            )

            # 规模严格按官方份额 × 单位净值核算（与东方财富/同花顺/Choice 一致）
            aum_yi = round(cur_shares * latest_nav / 1e8, 1) if (cur_shares > 0 and latest_nav > 0) else 0.0
            iopv_val = iopv_info.get("iopv")
            iopv_prem = iopv_info.get("premium_pct")
            exchange_label = "上交所官方" if sym.endswith(".SH") else "深交所官方"

            row = {
                "symbol": sym,
                "name": meta["name"],
                "index_name": meta["index_name"],
                "style": meta["style"],
                "national_core": meta["national_core"],
                "price": round(today_price, 3),
                "nav": round(latest_nav, 4),
                "pct_chg": round(today_pct, 2),
                "volume": round(today_vol, 2),
                "projected_volume": round(proj_today_vol, 2),
                "avg_volume_20d": round(avg_vol_20d, 2),
                "volume_delta_20d": vol_delta_20d,
                "volume_ratio_actual_20d": vol_ratio_actual_20d,
                "volume_surge_ratio_20d": vol_surge_ratio_20d,
                "volume_surge_pct_20d": vol_surge_pct_20d,
                "volume_baseline_days": vol_baseline_days,
                "surge_level": surge_level,
                "volume_price_signal": vp_signal,
                "amount": round(today_amt, 2),
                "projected_amount": round(proj_today_amt, 2),
                "avg_amount_20d": round(avg_amt_20d, 2) if has_amt_baseline else None,
                "amount_ratio_actual_20d": amt_ratio_actual_20d,
                "amount_surge_ratio_20d": amt_surge_ratio_20d,
                "vol_multiple_20d": vol_multiple,
                "tail_surge_multiple": tail_surge_map.get(sym),
                "iopv": round(float(iopv_val), 4) if iopv_val else None,
                "premium_rate_pct": iopv_prem,
                "iopv_premium_pct": iopv_prem,
                "shares_yi": cur_shares_yi,
                "shares_change_1d_yi": shares_chg_1d_yi,
                "shares_change_5d_yi": shares_chg_5d_yi,
                "shares_change_20d_yi": shares_chg_20d_yi,
                "shares_as_of": sym_shares_as_of,
                "aum_yi": aum_yi,
                "net_flow_1d": round(flow_1d, 2),
                "net_flow_5d": round(flow_5d, 2),
                "net_flow_20d": round(flow_20d, 2),
                "net_flow_60d": round(flow_60d, 2),
                "share_source": exchange_label,
            }
            etf_rows.append(row)

            # 同跟踪指数多只 ETF 合并统计（并记录规模最大的龙头 ETF 作为 lead_symbol）
            idx_bucket = index_agg_map.setdefault(
                meta["index_name"],
                {
                    "index_name": meta["index_name"],
                    "style": meta["style"],
                    "etf_count": 0,
                    "total_shares_yi": 0.0,
                    "shares_change_1d_yi": 0.0,
                    "total_aum_yi": 0.0,
                    "total_amount": 0.0,
                    "total_volume": 0.0,
                    "total_projected_volume": 0.0,
                    "total_avg_volume_20d": 0.0,
                    "net_flow_1d": 0.0,
                    "net_flow_5d": 0.0,
                    "net_flow_20d": 0.0,
                    "net_flow_60d": 0.0,
                    "lead_symbol": sym,
                    "_lead_aum": -1.0,
                },
            )
            idx_bucket["etf_count"] += 1
            idx_bucket["total_shares_yi"] = round(idx_bucket["total_shares_yi"] + cur_shares_yi, 2)
            idx_bucket["shares_change_1d_yi"] = round(
                idx_bucket["shares_change_1d_yi"] + shares_chg_1d_yi, 2
            )
            idx_bucket["total_aum_yi"] = round(idx_bucket["total_aum_yi"] + aum_yi, 1)
            idx_bucket["total_amount"] = round(idx_bucket["total_amount"] + today_amt, 2)
            idx_bucket["total_volume"] = round(idx_bucket["total_volume"] + today_vol, 2)
            idx_bucket["total_projected_volume"] = round(
                idx_bucket["total_projected_volume"] + proj_today_vol, 2
            )
            idx_bucket["total_avg_volume_20d"] = round(
                idx_bucket["total_avg_volume_20d"] + avg_vol_20d, 2
            )
            idx_bucket["net_flow_1d"] = round(idx_bucket["net_flow_1d"] + flow_1d, 2)
            idx_bucket["net_flow_5d"] = round(idx_bucket["net_flow_5d"] + flow_5d, 2)
            idx_bucket["net_flow_20d"] = round(idx_bucket["net_flow_20d"] + flow_20d, 2)
            idx_bucket["net_flow_60d"] = round(idx_bucket["net_flow_60d"] + flow_60d, 2)
            if aum_yi > idx_bucket["_lead_aum"]:
                idx_bucket["_lead_aum"] = aum_yi
                idx_bucket["lead_symbol"] = sym

            if meta["national_core"] and sym in core_syms:
                tail_mult = tail_surge_map.get(sym, 1.0)
                eff_vol_mult = max(vol_multiple, tail_mult * 0.9)
                vol_score = min(100.0, max(0.0, (eff_vol_mult - 0.85) / 1.75 * 100.0))

                sh_pct = sh_quote.pct_chg if sh_quote else 0.0
                dir_score = 20.0
                if sh_pct <= 0 and today_pct > sh_pct:
                    dir_score = min(100.0, 55.0 + (today_pct - sh_pct) * 35.0)
                elif (
                    q
                    and q.low > 0
                    and q.prev_close > 0
                    and ((q.price - q.low) / q.prev_close * 100.0) >= 0.75
                ):
                    dir_score = 70.0
                if iopv_prem is not None and iopv_prem >= 0.08:
                    dir_score = min(100.0, dir_score + 20.0)

                share_surge_pct = (
                    (flow_1d / max(1.0, aum_yi * 1e8)) * 100.0 if aum_yi > 0 else 0.0
                )
                share_score = min(100.0, max(0.0, 20.0 + share_surge_pct * 45.0))
                composite = round(vol_score * 0.50 + dir_score * 0.20 + share_score * 0.30, 1)

                national_core_factors.append(
                    {
                        "symbol": sym,
                        "name": meta["name"],
                        "index_name": meta["index_name"],
                        "vol_multiple_20d": vol_multiple,
                        "tail_surge_multiple": tail_mult,
                        "premium_rate_pct": iopv_prem,
                        "iopv_premium_pct": iopv_prem,
                        "pct_chg": round(today_pct, 2),
                        "net_flow_1d": round(flow_1d, 2),
                        "volume_factor": round(vol_score, 1),
                        "direction_factor": round(dir_score, 1),
                        "share_factor": round(share_score, 1),
                        "composite_score": composite,
                    }
                )

        # 清理内部排序辅助键，并补充跟踪指数级爆量倍数
        index_aggregates = []
        for bucket in index_agg_map.values():
            cleaned = {k: v for k, v in bucket.items() if not k.startswith("_")}
            avg_v = float(cleaned.get("total_avg_volume_20d") or 0.0)
            proj_v = float(cleaned.get("total_projected_volume") or 0.0)
            cleaned["volume_surge_ratio_20d"] = (
                round(proj_v / avg_v, 2) if (avg_v > 0 and float(cleaned.get("total_volume") or 0.0) > 0) else 0.0
            )
            index_aggregates.append(cleaned)

        volume_analysis = self._build_volume_surge_analysis(
            etf_rows,
            as_of=eff_td_iso,
            session=session,
            elapsed_minutes=elapsed_min,
            is_intraday_projected=any_intraday_projected,
            projection_factor=global_projection_factor,
        )

        # 构造焦点单品、同指数合并、18宽基全口径长周期时间线
        focus_meta = next((m for m in BROAD_ETF_CATALOG if m["symbol"] == focus_symbol), BROAD_ETF_CATALOG[0])
        focus_series = self._build_single_series_payload(
            series_by_symbol.get(focus_symbol) or [], eff_window
        )
        same_index_syms = [
            m["symbol"] for m in BROAD_ETF_CATALOG if m["index_name"] == focus_meta["index_name"]
        ]
        focus_index_series = self._build_aggregate_series_payload(
            [series_by_symbol.get(s) or [] for s in same_index_syms],
            eff_window,
            ref_series=series_by_symbol.get(focus_symbol) or [],
        )
        all_broad_series = self._build_aggregate_series_payload(
            [series_by_symbol.get(s) or [] for s in syms],
            eff_window,
            ref_series=series_by_symbol.get("510300.SH") or [],
        )

        # 若用户请求长周期而本地尚未回补完成，触发后台非阻塞深历史回补
        focus_avail = len(focus_series)
        if (
            not observing.get()
            and self._has_live_market_provider()
            and eff_window > 65
            and focus_avail < min(eff_window - 5, 240 if eff_window <= 260 else eff_window - 10)
        ):
            self._trigger_background_backfill(max(eff_window, 260))

        backfill_running = self._backfill_task is not None and not self._backfill_task.done()

        overall_intervention_score = round(
            sum(x["composite_score"] for x in national_core_factors)
            / max(1, len(national_core_factors)),
            1,
        )
        max_tail = max((x["tail_surge_multiple"] for x in national_core_factors), default=1.0)
        if overall_intervention_score >= 70.0 or max_tail >= 2.8:
            alert_level = "高度疑似护盘"
            alert_summary = (
                f"核心宽基 ETF 出现显著放量托底（尾盘放量峰值 {max_tail:.2f}x），重点关注大盘探底企稳信号。"
            )
        elif overall_intervention_score >= 48.0:
            alert_level = "温和托底信号"
            alert_summary = "核心宽基 ETF 量能温和放大且存在承接买盘，处于稳盘观测区间。"
        else:
            alert_level = "常态监测"
            alert_summary = "当前宽基 ETF 量能、尾盘成交与份额变化处于常态自然波动范围。"

        large_cap_5d = sum(
            r["net_flow_5d"]
            for r in etf_rows
            if r["index_name"] in ("沪深300", "上证50", "中证A500")
        )
        mid_small_5d = sum(
            r["net_flow_5d"]
            for r in etf_rows
            if r["index_name"] in ("中证500", "中证1000", "中证2000")
        )
        growth_5d = sum(
            r["net_flow_5d"] for r in etf_rows if r["index_name"] in ("创业板指", "科创50")
        )
        total_1d = sum(r["net_flow_1d"] for r in etf_rows)
        total_5d = sum(r["net_flow_5d"] for r in etf_rows)
        total_20d = sum(r["net_flow_20d"] for r in etf_rows)
        total_60d = sum(r["net_flow_60d"] for r in etf_rows)
        total_aum_yi = sum(r["aum_yi"] for r in etf_rows)

        # 加载多季度国家队持仓（保持 `_load_real_national_holdings(holder_category)` 签名兼容）
        holdings_raw, holdings_status = await self._load_real_national_holdings(holder_category)
        holdings, report_periods, active_period, holdings_timeline = (
            await self._enrich_holdings_multi_quarter(
                holdings_raw=holdings_raw,
                holder_category=holder_category,
                requested_period=report_period,
            )
        )

        # 深度推演国家队持仓周期、波段估算成本线、异常大额出手事件与大小盘风格偏好
        deep_analysis = self._build_national_team_deep_analysis(
            etf_rows=etf_rows,
            series_by_symbol=series_by_symbol,
            window_days=eff_window,
            holdings_latest=holdings,
            holdings_timeline=holdings_timeline,
            intervention_score=overall_intervention_score,
        )

        return {
            "data_status": "live" if any(r["shares_yi"] > 0 for r in etf_rows) else "partial",
            "holdings_status": holdings_status,
            "as_of": eff_td_iso,
            "shares_as_of": latest_shares_as_of or trading_calendar.latest_completed_trading_day().isoformat(),
            "source": source,
            "focus_symbol": focus_symbol,
            "focus_index_name": focus_meta["index_name"],
            "window_days": eff_window,
            "history_coverage": {
                "available_days": focus_avail,
                "requested_days": eff_window,
                "earliest_date": focus_series[0]["trade_date"] if focus_series else "",
                "latest_date": focus_series[-1]["trade_date"] if focus_series else "",
                "backfill_in_progress": backfill_running,
            },
            "formula_note": (
                "沪深交易所 T-1 官方真实份额 × 天天基金/同花顺官方单位净值："
                "NetFlow_t = (Shares_t - Shares_{t-1}) × NAV_t"
            ),
            "summary": {
                "total_aum_yi": round(total_aum_yi, 1),
                "total_net_flow_1d": round(total_1d, 2),
                "total_net_flow_5d": round(total_5d, 2),
                "total_net_flow_20d": round(total_20d, 2),
                "total_net_flow_60d": round(total_60d, 2),
                "large_cap_5d": round(large_cap_5d, 2),
                "mid_small_5d": round(mid_small_5d, 2),
                "growth_5d": round(growth_5d, 2),
            },
            "volume_analysis": volume_analysis,
            "index_aggregates": index_aggregates,
            "etf_matrix": etf_rows,
            "focus_series": focus_series,
            "focus_index_series": focus_index_series,
            "all_broad_series": all_broad_series,
            "intervention_monitor": {
                "overall_score": overall_intervention_score,
                "alert_level": alert_level,
                "summary": alert_summary,
                "weights": {"volume_and_tail": 50, "direction_and_iopv": 20, "share": 30},
                "disclaimer": (
                    "合规披露：监测指标基于公开宽基 ETF 全日/尾盘量能、IOPV 折溢价与交易所官方披露份额统计计算，"
                    "非官方指令披露。"
                ),
                "core_etfs": national_core_factors,
            },
            "deep_analysis": deep_analysis,
            "national_holdings": holdings,
            "report_periods": report_periods,
            "active_report_period": active_period,
            "holdings_timeline": holdings_timeline,
            "holder_categories": ["ALL", "中央汇金", "中国证金", "社保基金", "养老金", "国新/诚通"],
        }

    # =========================================================================
    # 1. 行情 K 线与官方单位净值加载
    # =========================================================================
    async def _load_etf_bars(self, symbol: str, window_days: int = 250):
        lookback_cal = max(120, int(window_days * 1.65))
        bar_limit = max(60, window_days + 20)
        try:
            df, _ = await asyncio.wait_for(
                self._market_sync.ensure_daily_bars(
                    symbol=symbol, lookback_days=lookback_cal, limit=bar_limit, adjust="qfq"
                ),
                timeout=8.0,
            )
            return df
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取宽基 ETF {symbol} 日线跳过: {exc}")
            return await self._lake.run_async(
                lambda: self._lake.get_daily_bars(symbol, limit=bar_limit, is_index=False, adjust="qfq")
            )

    async def _fetch_official_nav_history(
        self, target_syms: list[str]
    ) -> dict[str, dict[date, float]]:
        """并发拉取天天基金/东方财富官方历史单位净值（与同花顺 F10 净值精确一致）。"""
        if not self._has_live_market_provider():
            return {}

        cached = await self._cache.get("etf:official_nav_history")
        if cached is not None:
            return cached

        sem = asyncio.Semaphore(8)

        async def _fetch_one(
            client: httpx.AsyncClient, sym: str
        ) -> tuple[str, dict[date, float]]:
            code = normalize_symbol(sym).code
            async with sem:
                try:
                    resp = await client.get(
                        _EM_NAV_URL_TMPL.format(code=code),
                        headers={
                            "Referer": "https://fund.eastmoney.com/",
                            "User-Agent": _SSE_HEADERS["User-Agent"],
                        },
                    )
                    if resp.status_code != 200 or not resp.text:
                        return sym, {}
                    match = _NAV_TREND_RE.search(resp.text)
                    if not match:
                        return sym, {}
                    arr = json.loads(match.group(1))
                    nav_map: dict[date, float] = {}
                    for item in arr:
                        ts_ms = item.get("x")
                        val = _safe_f(item.get("y"))
                        if ts_ms is None or val <= 0:
                            continue
                        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0, CN_TZ).date()
                        nav_map[dt] = val
                    return sym, nav_map
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"拉取 {sym} 官方历史单位净值跳过: {exc}")
                    return sym, {}

        try:
            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
                pairs = await asyncio.wait_for(
                    asyncio.gather(*[_fetch_one(client, s) for s in target_syms]),
                    timeout=10.0,
                )
            out = {sym: mp for sym, mp in pairs if mp}
            if out:
                await self._cache.set(
                    "etf:official_nav_history", out, ttl_seconds=14400.0, stale_ttl_seconds=86400.0
                )
                return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"批量拉取宽基 ETF 官方净值异常: {exc}")

        stale = await self._cache.get_stale("etf:official_nav_history")
        return stale if stale is not None else {}

    # =========================================================================
    # 2. 上交所 & 深交所官方日度份额直连引擎（零单位错位、增量同步 + 后台长周期回补）
    # =========================================================================
    async def _fetch_official_exchange_shares(
        self, target_syms: list[str]
    ) -> dict[str, list[tuple[date, float]]]:
        """直连上交所与深交所官方日度接口同步宽基 ETF 真实份额。

        策略：
        - 首次运行自动隔离旧版 `legacy` 脏数据；
        - 深交所按单只 ETF 一次拉取 6~12 个月官方日度份额（约 1~4 秒）；
        - 上交所按缺失交易日增量并发拉取（每次同步最多 65 个缺失日以保证首屏 < 4s），
          若用户请求 1 年/2 年长周期，超出部分自动由后台分批回补并入库持久化。
        """
        if not self._has_live_market_provider():
            return {}

        if not self._legacy_checked and not observing.get():
            self._legacy_checked = True
            purged = await self._lake.run_async(self._lake.purge_legacy_etf_shares)
            if purged > 0:
                logger.info(f"[ETF份额校准] 自动清理旧版未核验 legacy 份额记录 {purged} 条")

        force_refresh = _CTX_FORCE_REFRESH.get()
        requested_window = _CTX_WINDOW_DAYS.get()

        if force_refresh and not observing.get():
            await self._lake.run_async(self._lake.purge_legacy_etf_shares)

        cached = await self._cache.get("etf:official_exchange_shares")
        if cached is not None and not force_refresh:
            return cached

        t1_day = trading_calendar.latest_completed_trading_day()
        # 至少需要 window_days + 5 天（保证窗口边界与 20 日净流无缺口）
        needed_days = max(65, requested_window + 5)
        candidate_days = _recent_trading_days(t1_day, needed_days)

        sse_syms = [s for s in target_syms if s.endswith(".SH")]
        szse_syms = [s for s in target_syms if s.endswith(".SZ")]

        # 统计本地已入库核验日期（卸载至 DuckDB 线程池）
        sse_existing_dates, sz_hist_map = await self._lake.run_async(
            lambda: (
                self._get_common_verified_dates(sse_syms, limit=650),
                {
                    sym: self._lake.get_etf_share_history(sym, limit=650, verified_only=True)
                    for sym in szse_syms
                },
            )
        )
        missing_sse_dates = [
            d for d in candidate_days if d not in sse_existing_dates and d not in self._sse_empty_dates
        ]
        # 强制刷新时额外重拉最近 5 个交易日以校准 T-1 晚间清算修正
        if force_refresh:
            for d in candidate_days[:5]:
                if d not in missing_sse_dates:
                    missing_sse_dates.insert(0, d)

        # 首屏同步最多拉取最近 65 个缺失交易日（并发 12 约 3s），保证 1D/5D/20D/60D 立即精确
        sync_sse_dates = missing_sse_dates[:65]

        # 深交所按缺失范围拉取（单只 6 个月约 0.4s，1 年约 0.8s）
        sz_oldest_needed = candidate_days[-1] if candidate_days else (t1_day - timedelta(days=365))
        sz_missing_syms: list[tuple[str, date, date]] = []
        for sym in szse_syms:
            hist = sz_hist_map.get(sym) or []
            if not hist or force_refresh:
                # 首次拉取覆盖最多 370 天（约 1 年），更长区间交给后台回补
                start_d = max(sz_oldest_needed, t1_day - timedelta(days=370))
                sz_missing_syms.append((sym, start_d, t1_day))
            else:
                dates_have = [date.fromisoformat(str(r["trade_date"])[:10]) for r in hist]
                max_have, min_have = max(dates_have), min(dates_have)
                if max_have < t1_day:
                    sz_missing_syms.append((sym, max_have - timedelta(days=3), t1_day))
                if min_have > sz_oldest_needed + timedelta(days=10):
                    # 补齐更早历史段（首屏最多补 370 天，超出交给后台）
                    earlier_start = max(sz_oldest_needed, min_have - timedelta(days=370))
                    sz_missing_syms.append((sym, earlier_start, min_have))

        out: dict[str, list[tuple[date, float]]] = {}
        try:
            async with self._sync_lock:
                sse_res, sz_res = await asyncio.gather(
                    self._fetch_sse_dates_batch(sse_syms, sync_sse_dates),
                    self._fetch_szse_ranges_batch(sz_missing_syms),
                )
            for sym, pairs in sse_res.items():
                out.setdefault(sym, []).extend(pairs)
            for sym, pairs in sz_res.items():
                out.setdefault(sym, []).extend(pairs)
            for sym in out:
                dedup = {d: v for d, v in out[sym] if v > 0}
                out[sym] = sorted(dedup.items(), key=lambda x: x[0])

            # 仅在拉到数据或本地已齐全时缓存（30 分钟）
            if out or (not sync_sse_dates and not sz_missing_syms):
                await self._cache.set(
                    "etf:official_exchange_shares", out, ttl_seconds=1800.0, stale_ttl_seconds=14400.0
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"拉取沪深交易所官方 ETF 份额异常: {exc}")
            stale = await self._cache.get_stale("etf:official_exchange_shares")
            return stale if stale is not None else {}
