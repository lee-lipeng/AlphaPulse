from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import push2_cooldown_guard
from app.core.symbol import normalize_symbol
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot

from .etf_national_common import (
    _SSE_HEADERS,
    _SSE_URL,
    _SZSE_HEADERS,
    _SZSE_JSON_URL,
    _SZSE_XLSX_URL,
    BROAD_ETF_CATALOG,
    _parse_szse_xlsx_bytes,
    _recent_trading_days,
    _safe_f,
)


class NationalEtfEngineHistoryMixin:
    def _get_common_verified_dates(self, syms: list[str], limit: int = 650) -> set[date]:
        """返回所选 ETF 均已有已核验份额记录的公共日期集合（排除新上市 ETF 干扰）。"""
        if not syms:
            return set()
        # 以长期存续的核心锚 ETF 作为上交所日期覆盖基准（510300 / 510050 / 510500 / 588000）
        anchor_syms = [s for s in ("510300.SH", "510050.SH", "510500.SH", "588000.SH") if s in syms]
        check_syms = anchor_syms or syms[:3]
        common: set[date] | None = None
        for sym in check_syms:
            hist = self._lake.get_etf_share_history(sym, limit=limit, verified_only=True)
            dset = {date.fromisoformat(str(r["trade_date"])[:10]) for r in hist}
            common = dset if common is None else (common & dset)
        return common or set()

    async def _fetch_sse_dates_batch(
        self, sse_syms: list[str], target_dates: list[date]
    ) -> dict[str, list[tuple[date, float]]]:
        """并发直连上交所官网查询指定交易日列表的全部上交所宽基 ETF 官方份额（单位：万份 -> 份）。"""
        if not sse_syms or not target_dates:
            return {}

        code_to_std = {normalize_symbol(s).code: s for s in sse_syms}
        sem = asyncio.Semaphore(12)
        out: dict[str, list[tuple[date, float]]] = {}

        async def _fetch_day(
            client: httpx.AsyncClient, dt: date
        ) -> tuple[date, list[tuple[str, float]], bool]:
            async with sem:
                try:
                    resp = await client.get(
                        _SSE_URL,
                        params={
                            "isPagination": "true",
                            "pageHelp.pageSize": "2000",
                            "pageHelp.pageNo": "1",
                            "pageHelp.beginPage": "1",
                            "pageHelp.cacheSize": "1",
                            "pageHelp.endPage": "1",
                            "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
                            "STAT_DATE": dt.isoformat(),
                        },
                        headers=_SSE_HEADERS,
                    )
                    if resp.status_code != 200:
                        return dt, [], False
                    payload = resp.json()
                    rows = payload.get("result") or []
                    if not rows:
                        # 上交所无当日记录（法定节假日或尚未清算）
                        return dt, [], True
                    day_hits: list[tuple[str, float]] = []
                    for r in rows:
                        code = str(r.get("SEC_CODE") or "").strip()
                        std = code_to_std.get(code)
                        if not std:
                            continue
                        # 上交所 TOT_VOL 字段固定单位为「万份」，严格 × 10000 换算为「份」
                        tot_vol_wan = _safe_f(r.get("TOT_VOL"))
                        if tot_vol_wan > 0:
                            day_hits.append((std, tot_vol_wan * 10_000.0))
                    return dt, day_hits, False
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"上交所 ETF 份额 {dt} 拉取失败: {exc}")
                    return dt, [], False

        today_dt = datetime.now(CN_TZ).date()
        async with httpx.AsyncClient(timeout=12.0, trust_env=False) as client:
            results = await asyncio.gather(*[_fetch_day(client, d) for d in target_dates])

        for dt, hits, is_empty in results:
            if is_empty and dt < today_dt - timedelta(days=2):
                # 确认属于历史非交易日/节假日，缓存避免重复探测
                self._sse_empty_dates.add(dt)
            for std, shares in hits:
                out.setdefault(std, []).append((dt, shares))
        return out

    async def _fetch_szse_ranges_batch(
        self, requests: list[tuple[str, date, date]]
    ) -> dict[str, list[tuple[date, float]]]:
        """并发直连深交所官方 `scsj_fund_jjgm` 拉取指定区间日度份额（自动拆分为 <= 175 天窗口）。"""
        if not requests:
            return {}

        # 拆分超过 175 天的区间（深交所接口单次最大允许 6 个月）
        chunks: list[tuple[str, date, date]] = []
        for sym, start_d, end_d in requests:
            if start_d > end_d:
                continue
            cur_end = end_d
            while cur_end >= start_d:
                cur_start = max(start_d, cur_end - timedelta(days=175))
                chunks.append((sym, cur_start, cur_end))
                cur_end = cur_start - timedelta(days=1)

        sem = asyncio.Semaphore(6)
        out: dict[str, list[tuple[date, float]]] = {}

        async def _fetch_chunk(
            client: httpx.AsyncClient, sym: str, s_dt: date, e_dt: date
        ) -> tuple[str, list[tuple[date, float]]]:
            code = normalize_symbol(sym).code
            async with sem:
                # 优先深交所官方 xlsx（单只 6 个月仅 6KB、1 次请求拿全量，列名明确为「基金规模(份)」）
                try:
                    resp = await client.get(
                        _SZSE_XLSX_URL,
                        params={
                            "SHOWTYPE": "xlsx",
                            "CATALOGID": "scsj_fund_jjgm",
                            "TABKEY": "tab1",
                            "txtStart": s_dt.isoformat(),
                            "txtEnd": e_dt.isoformat(),
                            "txtDm": code,
                            "jjlb": "ETF",
                        },
                        headers=_SZSE_HEADERS,
                    )
                    if resp.status_code == 200 and len(resp.content) > 500:
                        parsed = await asyncio.to_thread(_parse_szse_xlsx_bytes, resp.content, code)
                        if parsed:
                            return sym, parsed
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"深交所 xlsx 拉取 {sym} ({s_dt}~{e_dt}) 降级 JSON: {exc}")

                # 兜底深交所官方 JSON 分页接口（current_size 字段固定单位为「万份」）
                try:
                    pairs = await self._fetch_szse_json_chunk(client, code, s_dt, e_dt)
                    return sym, pairs
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"深交所 JSON 拉取 {sym} ({s_dt}~{e_dt}) 失败: {exc}")
                    return sym, []

        async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
            results = await asyncio.gather(*[_fetch_chunk(client, s, sd, ed) for s, sd, ed in chunks])

        for sym, pairs in results:
            if pairs:
                out.setdefault(sym, []).extend(pairs)
        return out

    async def _fetch_szse_json_chunk(
        self, client: httpx.AsyncClient, code: str, s_dt: date, e_dt: date
    ) -> list[tuple[date, float]]:
        """深交所官方 JSON 接口分页拉取（字段 `current_size` 严格为万份 × 10000）。"""
        pairs: list[tuple[date, float]] = []
        page = 1
        max_pages = 10
        while page <= max_pages:
            resp = await client.get(
                _SZSE_JSON_URL,
                params={
                    "SHOWTYPE": "JSON",
                    "CATALOGID": "scsj_fund_jjgm",
                    "TABKEY": "tab1",
                    "txtStart": s_dt.isoformat(),
                    "txtEnd": e_dt.isoformat(),
                    "txtDm": code,
                    "jjlb": "ETF",
                    "PAGENO": str(page),
                    "PAGESIZE": "20",
                },
                headers=_SZSE_HEADERS,
            )
            if resp.status_code != 200:
                break
            payload = resp.json()
            if not isinstance(payload, list) or not payload:
                break
            meta = payload[0].get("metadata") or {}
            max_pages = min(15, int(meta.get("pagecount") or 1))
            rows = payload[0].get("data") or []
            for r in rows:
                f_code = str(r.get("fund_code") or "").strip()
                if f_code != code:
                    continue
                d_str = str(r.get("size_date") or "").strip()[:10]
                sz_wan = _safe_f(r.get("current_size"))
                if len(d_str) == 10 and sz_wan > 0:
                    try:
                        pairs.append((date.fromisoformat(d_str), sz_wan * 10_000.0))
                    except ValueError:
                        continue
            page += 1
        return pairs

    def _trigger_background_backfill(self, target_days: int) -> None:
        """启动单实例去重后台长周期回补任务（最多补齐 1~2 年交易所官方真实日度份额）。"""
        eff_target = min(520, max(target_days + 10, 260))
        if self._backfill_task is not None and not self._backfill_task.done():
            if eff_target <= self._backfill_target_days:
                return
            # 已有任务在跑但需要更长窗口，记录更大目标待续补
            self._backfill_target_days = eff_target
            return
        self._backfill_target_days = eff_target
        self._backfill_task = asyncio.create_task(self._run_background_backfill(eff_target))

    async def _run_background_backfill(self, target_days: int) -> None:
        """后台分批拉取深历史交易所官方份额与官方净值，并逐批幂等落库 DuckDB。"""
        syms = [item["symbol"] for item in BROAD_ETF_CATALOG]
        sse_syms = [s for s in syms if s.endswith(".SH")]
        szse_syms = [s for s in syms if s.endswith(".SZ")]
        t1_day = trading_calendar.latest_completed_trading_day()

        try:
            nav_history = await self._fetch_official_nav_history(syms)
            cur_target = target_days
            while True:
                candidate_days = _recent_trading_days(t1_day, cur_target)
                if not candidate_days:
                    break

                # 1) 深交所回补全部缺失区间
                oldest_needed = candidate_days[-1]
                sz_hists = await self._lake.run_async(
                    lambda: {
                        s: self._lake.get_etf_share_history(s, limit=650, verified_only=True)
                        for s in szse_syms
                    }
                )
                sz_reqs: list[tuple[str, date, date]] = []
                for sym in szse_syms:
                    hist = sz_hists.get(sym) or []
                    if not hist:
                        sz_reqs.append((sym, oldest_needed, t1_day))
                    else:
                        min_have = min(date.fromisoformat(str(r["trade_date"])[:10]) for r in hist)
                        if min_have > oldest_needed + timedelta(days=7):
                            sz_reqs.append((sym, oldest_needed, min_have))
                if sz_reqs:
                    sz_fetched = await self._fetch_szse_ranges_batch(sz_reqs)
                    await self._persist_backfill_batch(sz_fetched, nav_history)

                # 2) 上交所按每批 25 个缺失日增量回补并立即持久化，前端轮询即可实时看到时间线延伸
                existing_sse = self._get_common_verified_dates(sse_syms, limit=650)
                missing_sse = [
                    d for d in candidate_days if d not in existing_sse and d not in self._sse_empty_dates
                ]
                batch_size = 25
                for idx in range(0, len(missing_sse), batch_size):
                    batch_dates = missing_sse[idx : idx + batch_size]
                    sse_fetched = await self._fetch_sse_dates_batch(sse_syms, batch_dates)
                    if sse_fetched:
                        await self._persist_backfill_batch(sse_fetched, nav_history)
                    await asyncio.sleep(0.15)

                await self._cache.delete("etf:official_exchange_shares")
                logger.info(
                    f"[ETF长周期回补完成] 目标 {cur_target} 个交易日（上交所补齐 {len(missing_sse)} 日，深交所补齐 {len(sz_reqs)} 段）"
                )
                # 若运行期间用户切换了更长周期（如 250 日 -> 500 日），自动无缝续补至更大目标
                if self._backfill_target_days > cur_target:
                    cur_target = self._backfill_target_days
                else:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[ETF长周期回补异常] {exc}")

    async def _persist_backfill_batch(
        self,
        fetched_shares: dict[str, list[tuple[date, float]]],
        nav_history: dict[str, dict[date, float]],
    ) -> None:
        """将后台回补批次与本地已核验历史合并，重新按官方净值精确核算每日净申赎并落库。"""
        def _persist_sync() -> None:
            for sym, pairs in fetched_shares.items():
                if not pairs:
                    continue
                df = self._lake.get_daily_bars(sym, limit=650, is_index=False, adjust="qfq")
                self._sync_real_share_series(
                    sym=sym,
                    df=df,
                    spot=None,
                    official_history=pairs,
                    nav_map=nav_history.get(sym) or {},
                    window_days=600,
                )

        await self._lake.run_async(_persist_sync)

    # =========================================================================
    # 3. 实时 IOPV 与严格份额序列融合（零平线伪造）
    # =========================================================================
    async def _fetch_live_etf_iopv_map(self, target_syms: list[str]) -> dict[str, dict[str, Any]]:
        """获取场内 ETF 实时 IOPV 估值、折溢价率与流通参考份额（优先免反爬天天基金 ~40ms + SWR）。"""
        ttl = 25.0 if trading_calendar.is_market_live() else 300.0
        return await self._cache.get_or_swr(
            "etf:live_iopv_map",
            lambda: self._fetch_live_etf_iopv_map_core(target_syms),
            ttl_seconds=ttl,
            stale_ttl_seconds=1800.0,
            validator=bool,
        )

    async def _fetch_live_etf_iopv_map_core(self, target_syms: list[str]) -> dict[str, dict[str, Any]]:
        get_prov = getattr(self._router, "get_provider", None)
        em_prov = get_prov("eastmoney") if callable(get_prov) else None
        sina_prov = get_prov("sina") if callable(get_prov) else None
        if em_prov is None and sina_prov is None:
            return {}

        out: dict[str, dict[str, Any]] = {}
        # 1. 优先使用免反爬的新浪/天天基金实时估值通道（实测 ~40ms，杜绝东财 push2 限流与日志噪音）
        if sina_prov is not None and hasattr(sina_prov, "fetch_tiantian_fund_estimates"):
            try:
                gz_map = await asyncio.wait_for(
                    sina_prov.fetch_tiantian_fund_estimates(target_syms), timeout=2.2
                )
                for sym in target_syms:
                    code = normalize_symbol(sym).code
                    gz = gz_map.get(code)
                    if gz and gz.get("gsz", 0.0) > 0:
                        out[sym] = {
                            "iopv": float(gz["gsz"]),
                            "premium_pct": None,
                            "shares": 0.0,
                        }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"天天基金实时估值拉取跳过: {exc}")

        # 2. 仅当存在缺失 ETF 且东财 push2 未冷却时再按需补缺
        missing_syms = [s for s in target_syms if s not in out or not out[s].get("iopv")]
        if (
            missing_syms
            and em_prov is not None
            and hasattr(em_prov, "fetch_etf_iopv_batch")
            and not push2_cooldown_guard.is_cooling()
        ):
            try:
                em_out = await asyncio.wait_for(
                    em_prov.fetch_etf_iopv_batch(missing_syms), timeout=2.0
                )
                for sym, entry in em_out.items():
                    if entry and entry.get("iopv"):
                        out[sym] = entry
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"东财 ulist 补缺 ETF IOPV 跳过: {exc}")

        return out

    def _sync_real_share_series(
        self,
        sym: str,
        df: Any,
        spot: QuoteSnapshot | None,
        official_history: list[tuple[date, float]],
        nav_map: dict[date, float],
        window_days: int = 250,
    ) -> tuple[list[dict[str, Any]], str]:
        """严格合并本地已核验历史与交易所最新官方份额，严禁写入平线插值或估算份额。"""
        query_limit = max(650, window_days + 40)
        existing = self._lake.get_etf_share_history(sym, limit=query_limit, verified_only=True)
        t1_cutoff = trading_calendar.latest_completed_trading_day()

        known_shares: dict[date, float] = {}
        existing_meta: dict[date, dict[str, float]] = {}
        for row in existing:
            dt_val = date.fromisoformat(str(row["trade_date"])[:10])
            sh_v = float(row.get("shares") or 0.0)
            if dt_val <= t1_cutoff and sh_v > 0:
                known_shares[dt_val] = sh_v
                existing_meta[dt_val] = {
                    "nav": float(row.get("nav") or 0.0),
                    "close": float(row.get("close") or 0.0),
                    "amount": float(row.get("amount") or 0.0),
                    "pct_chg": float(row.get("pct_chg") or 0.0),
                }

        has_new_official = False
        for dt_val, sh_val in official_history:
            if dt_val <= t1_cutoff and sh_val > 0:
                known_shares[dt_val] = sh_val
                has_new_official = True

        if has_new_official and not observing.get():
            self._lake.purge_legacy_etf_shares(sym)

        bar_map: dict[date, dict[str, float]] = {}
        if df is not None and not df.is_empty():
            for r in df.to_dicts():
                if r.get("close") is None:
                    continue
                d_obj = (
                    r["trade_date"]
                    if isinstance(r["trade_date"], date)
                    else date.fromisoformat(str(r["trade_date"])[:10])
                )
                bar_map[d_obj] = {
                    "close": float(r["close"]),
                    "amount": float(r.get("amount") or 0.0),
                    "pct_chg": float(r.get("pct_chg") or 0.0),
                }

        if not known_shares:
            return [], ""

        # 严格只遍历交易所真实披露的日期，绝不向缺失交易日平线填充并落库
        official_dates = sorted(known_shares.keys())
        latest_official_dt = official_dates[-1]
        source_tag = "sse" if sym.endswith(".SH") else "szse"

        upsert_rows: list[dict[str, Any]] = []
        prev_real_shares: float | None = None
        last_known_nav: float = 0.0

        for d_obj in official_dates:
            cur_sh = known_shares[d_obj]
            b_info = bar_map.get(d_obj)
            e_info = existing_meta.get(d_obj)

            official_nav = nav_map.get(d_obj, 0.0)
            px = (
                b_info["close"]
                if (b_info and b_info["close"] > 0)
                else (
                    e_info["close"]
                    if (e_info and e_info["close"] > 0)
                    else (
                        official_nav
                        if official_nav > 0
                        else (spot.price if spot and spot.price > 0 else last_known_nav or 1.0)
                    )
                )
            )
            amt = b_info["amount"] if b_info else (e_info["amount"] if e_info else 0.0)

            # 净值优先级：官方单位净值(天天基金/同花顺) > 本地已存净值 > 收盘价
            if official_nav > 0:
                nav = official_nav
            elif e_info and e_info["nav"] > 0 and not b_info:
                nav = e_info["nav"]
            else:
                nav = px

            # 深历史无日 K 线时，按连续两日官方单位净值推算当日真实涨跌幅，保证长周期事件归类准确
            if b_info:
                pct = b_info["pct_chg"]
            elif e_info and e_info["pct_chg"] != 0.0:
                pct = e_info["pct_chg"]
            elif last_known_nav > 0 and nav > 0:
                pct = round((nav - last_known_nav) / last_known_nav * 100.0, 2)
            else:
                pct = 0.0

            if nav > 0:
                last_known_nav = nav

            net_flow = (
                (cur_sh - prev_real_shares) * nav
                if (prev_real_shares is not None and prev_real_shares > 0 and nav > 0)
                else 0.0
            )
            prev_real_shares = cur_sh

            upsert_rows.append(
                {
                    "symbol": sym,
                    "trade_date": d_obj,
                    "shares": round(cur_sh, 2),
                    "nav": round(nav, 4),
                    "net_flow_yuan": round(net_flow, 2),
                    "close": round(px, 4),
                    "amount": round(amt, 2),
                    "pct_chg": round(pct, 2),
                    "source": source_tag if has_new_official or not e_info else "official",
                }
            )

        if not observing.get() and upsert_rows and (has_new_official or nav_map or bar_map):
            self._lake.upsert_etf_shares(upsert_rows)

        hist = [
            pt
            for pt in self._lake.get_etf_share_history(sym, limit=query_limit, verified_only=True)
            if str(pt["trade_date"])[:10] <= latest_official_dt.isoformat()
        ]
        return hist, latest_official_dt.isoformat()

    def _build_single_series_payload(
        self, series: list[dict[str, Any]], window_days: int
    ) -> list[dict[str, Any]]:
        """构造单只 ETF 长周期前端绘图序列（含每日份额变动与窗口累计净申赎）。"""
        sliced = series[-window_days:] if len(series) > window_days else series
        out: list[dict[str, Any]] = []
        cum_flow_yi = 0.0
        prev_shares: float | None = None
        # 若窗口截断，取截断前一日份额计算窗口首日变动
        if len(series) > window_days:
            prev_shares = float(series[-window_days - 1]["shares"])

        for pt in sliced:
            cur_sh = float(pt["shares"])
            sh_chg_yi = (
                round((cur_sh - prev_shares) / 1e8, 2)
                if (prev_shares is not None and prev_shares > 0)
                else 0.0
            )
            prev_shares = cur_sh
            nf_yi = float(pt["net_flow_yuan"]) / 1e8
            cum_flow_yi += nf_yi
            nav_v = float(pt.get("nav") or pt["close"])
            out.append(
                {
                    "trade_date": str(pt["trade_date"])[:10],
                    "close": round(float(pt["close"]), 3),
                    "nav": round(nav_v, 4),
                    "shares_yi": round(cur_sh / 1e8, 2),
                    "shares_change_yi": sh_chg_yi,
                    "net_flow_yi": round(nf_yi, 2),
                    "cum_net_flow_yi": round(cum_flow_yi, 2),
                    "aum_yi": round(cur_sh * nav_v / 1e8, 1),
                    "amount_yi": round(float(pt["amount"]) / 1e8, 2),
                }
            )
        return out

    def _build_aggregate_series_payload(
        self,
        series_list: list[list[dict[str, Any]]],
        window_days: int,
        ref_series: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """按交易日对齐合并多只 ETF 的份额、规模、每日净申赎与累计净流曲线。"""
        ref_px_by_date: dict[str, tuple[float, float]] = {
            str(pt["trade_date"])[:10]: (float(pt["close"]), float(pt.get("nav") or pt["close"]))
            for pt in ref_series
        }
        # 仅保留有效非空序列
        valid_series = [s for s in series_list if s]
        if not valid_series:
            return []

        by_date: dict[str, dict[str, float]] = {}
        for s in valid_series:
            prev_sh: float | None = None
            for pt in s:
                dt = str(pt["trade_date"])[:10]
                sh = float(pt["shares"])
                nav = float(pt.get("nav") or pt["close"])
                nf = float(pt["net_flow_yuan"])
                amt = float(pt["amount"])
                sh_chg = (sh - prev_sh) if (prev_sh is not None and prev_sh > 0) else 0.0
                prev_sh = sh

                bucket = by_date.setdefault(
                    dt,
                    {
                        "shares": 0.0,
                        "shares_chg": 0.0,
                        "net_flow": 0.0,
                        "aum": 0.0,
                        "amount": 0.0,
                        "count": 0.0,
                    },
                )
                bucket["shares"] += sh
                bucket["shares_chg"] += sh_chg
                bucket["net_flow"] += nf
                bucket["aum"] += sh * nav
                bucket["amount"] += amt
                bucket["count"] += 1.0

        # 过滤掉仅个别成分有数据的稀疏日期（避免合并份额曲线因缺口跳变）
        min_required = max(1, int(len(valid_series) * 0.6))
        sorted_dates = [d for d in sorted(by_date.keys()) if by_date[d]["count"] >= min_required]
        sorted_dates = sorted_dates[-window_days:]

        out: list[dict[str, Any]] = []
        cum_flow_yi = 0.0
        for dt in sorted_dates:
            b = by_date[dt]
            nf_yi = b["net_flow"] / 1e8
            cum_flow_yi += nf_yi
            ref_close, ref_nav = ref_px_by_date.get(dt, (0.0, 0.0))
            out.append(
                {
                    "trade_date": dt,
                    "close": round(ref_close, 3),
                    "nav": round(ref_nav, 4),
                    "shares_yi": round(b["shares"] / 1e8, 2),
                    "shares_change_yi": round(b["shares_chg"] / 1e8, 2),
                    "net_flow_yi": round(nf_yi, 2),
                    "cum_net_flow_yi": round(cum_flow_yi, 2),
                    "aum_yi": round(b["aum"] / 1e8, 1),
                    "amount_yi": round(b["amount"] / 1e8, 2),
                }
            )
        return out
