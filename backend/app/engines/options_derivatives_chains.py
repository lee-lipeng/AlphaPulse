from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.operations.scope import observing

from .options_derivatives_common import (
    _CON_OP_RE,
    A_SHARE_OPTION_DISCLOSURE,
    CFFEX_PRODUCTS,
    ETF_OPTION_UNDERLYINGS,
    KEY_INSTITUTIONS,
    _standard_option_underlying,
    analyze_option_chain,
    normalize_broker_name,
    parse_sina_option_quotes,
)


class OptionsDerivativesEngineChainsMixin:
    # -------------------------------------------------------------------------
    # 公开查询 API 1：单标的期权链 T 型报价 + Max Pain / 持仓墙 / Net GEX
    # -------------------------------------------------------------------------
    async def get_option_chain(
        self,
        underlying: str = "510300.SH",
        expiry_month: str | None = None,
    ) -> dict[str, Any]:
        """获取指定 A 股 ETF 股票期权的完整 T 型期权链与量化衍生指标。"""
        std = _standard_option_underlying(underlying) or "510300.SH"
        meta = ETF_OPTION_UNDERLYINGS[std]

        months = await self._fetch_sina_expiry_months(std)
        selected_month = expiry_month if (expiry_month and expiry_month in months) else months[0]
        ym = selected_month.replace("-", "")[2:6]  # e.g. '2612'

        cache_key = f"options:chain:{std}:{selected_month}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        async def _load_chain() -> dict[str, Any]:
            # 1. 拉取该到期月全部认购/认沽合约代码 + 标的现货实时价
            spot_price = 0.0
            spot_pct = 0.0
            try:
                quotes, _ = await self._router.fetch_spot_quotes([std])
                if quotes:
                    spot_price = float(quotes[0].price)
                    spot_pct = float(quotes[0].pct_chg)
            except Exception:  # noqa: BLE001
                pass

            list_url = f"https://hq.sinajs.cn/list=OP_UP_{meta['code']}{ym},OP_DOWN_{meta['code']}{ym}"
            call_codes: list[str] = []
            put_codes: list[str] = []
            last_opt_exc: Exception | None = None
            for attempt in range(2):
                try:
                    r_list = await self._client.get(
                        list_url,
                        headers={"Referer": "https://finance.sina.com.cn/"},
                        timeout=4.5,
                    )
                    r_list.raise_for_status()
                    for line in r_list.text.splitlines():
                        codes = _CON_OP_RE.findall(line)
                        if "OP_UP_" in line:
                            call_codes.extend(codes)
                        elif "OP_DOWN_" in line:
                            put_codes.extend(codes)
                    last_opt_exc = None
                    break
                except Exception as exc:  # noqa: BLE001
                    last_opt_exc = exc
                    if attempt == 0:
                        await asyncio.sleep(0.15)
            if last_opt_exc is not None:
                logger.warning(
                    f"新浪期权合约列表拉取失败 [{std} {selected_month}]: {type(last_opt_exc).__name__}: {last_opt_exc}"
                )

            all_codes = list(dict.fromkeys(call_codes + put_codes))
            contracts: list[dict[str, Any]] = []
            if all_codes:
                # 批量并发拉取 CON_OP_ 与 CON_SO_（每批 40 个合约代码，80 条新浪序列，耗时 ~120ms）
                chunks = [all_codes[i : i + 40] for i in range(0, len(all_codes), 40)]

                async def _fetch_chunk(chunk: list[str]) -> str:
                    q_items = [f"CON_OP_{c}" for c in chunk] + [f"CON_SO_{c}" for c in chunk]
                    resp = await self._client.get(
                        f"https://hq.sinajs.cn/list={','.join(q_items)}",
                        headers={"Referer": "https://finance.sina.com.cn/"},
                        timeout=5.5,
                    )
                    return resp.text

                texts = await asyncio.gather(*[_fetch_chunk(ch) for ch in chunks], return_exceptions=True)
                merged_txt = "\n".join(t for t in texts if isinstance(t, str))
                contracts = parse_sina_option_quotes(merged_txt, set(call_codes), set(put_codes))

            analytics = analyze_option_chain(
                contracts,
                spot_price=spot_price,
                contract_unit=int(meta["contract_unit"]),
            )
            payload = {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "data_status": "live" if contracts else "unavailable",
                "underlying": std,
                "name": meta["name"],
                "exchange": meta["exchange"],
                "style": meta["style"],
                "spot_pct_chg": round(spot_pct, 2),
                "expiry_months": months,
                "selected_expiry_month": selected_month,
                **analytics,
            }
            if contracts:
                await self._cache.set(cache_key, payload, ttl_seconds=30.0, stale_ttl_seconds=600.0)
            else:
                stale = await self._cache.get_stale(cache_key)
                if stale is not None:
                    return stale
            return payload

        return await self._cache.singleflight(cache_key, _load_chain)

    # -------------------------------------------------------------------------
    # 公开查询 API 2：中金所机构每日多空单排行榜 & 头部机构历史追踪
    # -------------------------------------------------------------------------
    async def get_institution_positions(
        self,
        product: str = "IF",
        trade_date: str | None = None,
        window_days: int = 30,
        focus_broker: str = "中信期货",
    ) -> dict[str, Any]:
        """获取中金所指定衍生品（IF/IH/IC/IM/IO/MO/HO）的每日机构多空持仓与头部机构历史曲线。"""
        prod = product.strip().upper()
        if prod not in CFFEX_PRODUCTS:
            prod = "IF"
        meta = CFFEX_PRODUCTS[prod]

        target_d: date | None = None
        if trade_date:
            try:
                target_d = date.fromisoformat(trade_date.strip()[:10])
            except ValueError:
                target_d = None

        resolved_date, rows = await self._lake.run_async(
            self._lake.get_cffex_inst_positions_by_date, prod, target_d
        )
        if not rows:
            # 实时向中金所拉取最近可用交易日并写湖
            candidates = [target_d] if target_d else self._recent_trading_days(5)
            for d in candidates:
                if d is None:
                    continue
                fetched, _ = await self._fetch_cffex_ccpm_for_date(prod, d)
                if fetched:
                    if observing.get():
                        resolved_date = d.isoformat()
                        rows = [{**r, "trade_date": resolved_date} for r in fetched]
                        break
                    def _write_and_read(f_rows: list[dict[str, Any]], td_d: date) -> tuple[Any, Any]:
                        self._lake.upsert_cffex_inst_positions(f_rows)
                        return self._lake.get_cffex_inst_positions_by_date(prod, td_d)

                    resolved_date, rows = await self._lake.run_async(_write_and_read, fetched, d)
                    break

        top20_long = sum(float(r["long_oi"]) for r in rows)
        top20_short = sum(float(r["short_oi"]) for r in rows)
        top20_long_chg = sum(float(r["long_chg"]) for r in rows)
        top20_short_chg = sum(float(r["short_chg"]) for r in rows)
        top20_net = top20_long - top20_short
        top20_net_chg = top20_long_chg - top20_short_chg
        ls_ratio = round(top20_long / top20_short, 3) if top20_short > 0 else None

        # 提取头部重点机构快照
        broker_map = {str(r["broker"]): r for r in rows}
        key_brokers_snapshot: list[dict[str, Any]] = []
        for b in KEY_INSTITUTIONS:
            if b in broker_map:
                key_brokers_snapshot.append(broker_map[b])

        citic_row = broker_map.get("中信期货")
        gtja_row = broker_map.get("国泰君安")

        # 历史趋势：前 20 机构合并净持仓 + 焦点机构（默认中信期货）历史净持仓，叠加对应现货指数收盘价
        limit = max(5, min(int(window_days), 120))
        focus_broker_clean = normalize_broker_name(focus_broker) or "中信期货"
        idx_sym = str(meta.get("index_symbol") or "")

        def _load_inst_hist() -> tuple[Any, Any, Any]:
            t20 = self._lake.get_cffex_net_history(prod, broker=None, limit=limit)
            brk = self._lake.get_cffex_net_history(prod, broker=focus_broker_clean, limit=limit)
            idf = (
                self._lake.get_daily_bars(idx_sym, limit=limit + 25, is_index=True)
                if idx_sym
                else None
            )
            return t20, brk, idf

        top20_history, broker_history, idx_df_init = await self._lake.run_async(_load_inst_hist)

        idx_close_map: dict[str, float] = {}
        try:
            if idx_sym and idx_df_init is not None:
                idx_df = idx_df_init
                latest_cffex_td = str(top20_history[-1]["trade_date"]) if top20_history else ""
                latest_idx_td = str(idx_df["trade_date"][-1]) if not idx_df.is_empty() else ""
                need_sync_idx = (
                    idx_df.is_empty()
                    or len(idx_df) < 10
                    or (latest_cffex_td and latest_idx_td < latest_cffex_td)
                )
                if need_sync_idx and self._market_sync is not None:
                    try:
                        idx_df, _ = await asyncio.wait_for(
                            self._market_sync.ensure_daily_bars(
                                idx_sym,
                                limit=max(limit + 30, 90),
                                adjust="none",
                                force_refresh=False,
                            ),
                            timeout=3.5,
                        )
                    except Exception:  # noqa: BLE001
                        pass
                if not idx_df.is_empty():
                    idx_close_map = {
                        str(r["trade_date"]): round(float(r["close"]), 2)
                        for r in idx_df.select(["trade_date", "close"]).to_dicts()
                        if r["close"] and float(r["close"]) > 0
                    }
        except Exception:  # noqa: BLE001
            idx_close_map = {}

        if idx_close_map:
            for pt in top20_history:
                pt["index_close"] = idx_close_map.get(pt["trade_date"])
            for pt in broker_history:
                pt["index_close"] = idx_close_map.get(pt["trade_date"])

        # 机构多空研判信号
        if top20_net_chg >= 2000:
            signal_label = "机构合力做多/大幅平空"
        elif top20_net_chg <= -2000:
            signal_label = "机构合力加空/防御对冲"
        elif top20_net_chg >= 500:
            signal_label = "机构温和偏多"
        elif top20_net_chg <= -500:
            signal_label = "机构温和偏空"
        else:
            signal_label = "机构多空分歧均衡"

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "data_status": "live" if rows else "unavailable",
            "product": prod,
            "product_meta": meta,
            "trade_date": resolved_date,
            "summary": {
                "product": prod,
                "broker_count": len(rows),
                "top20_long_oi": round(top20_long, 1),
                "top20_short_oi": round(top20_short, 1),
                "top20_long_chg": round(top20_long_chg, 1),
                "top20_short_chg": round(top20_short_chg, 1),
                "top20_net_oi": round(top20_net, 1),
                "top20_net_chg": round(top20_net_chg, 1),
                "long_short_ratio": ls_ratio,
                "signal_label": signal_label,
                "citic_net_oi": round(float(citic_row["net_oi"]), 1) if citic_row else None,
                "citic_net_chg": round(float(citic_row["net_chg"]), 1) if citic_row else None,
                "gtja_net_oi": round(float(gtja_row["net_oi"]), 1) if gtja_row else None,
                "gtja_net_chg": round(float(gtja_row["net_chg"]), 1) if gtja_row else None,
            },
            "key_brokers": key_brokers_snapshot,
            "brokers": rows,
            "focus_broker": focus_broker_clean,
            "top20_history": top20_history,
            "focus_broker_history": broker_history,
            "available_products": list(CFFEX_PRODUCTS.values()),
        }

    # -------------------------------------------------------------------------
    # 公开查询 API 3：全市场股票期权与机构多空雷达总览
    # -------------------------------------------------------------------------
    async def get_options_overview(
        self,
        underlying: str = "510300.SH",
        cffex_var: str = "IF",
        expiry_month: str | None = None,
        window_days: int = 30,
        focus_broker: str = "中信期货",
    ) -> dict[str, Any]:
        """聚合全市场 9 大股票期权每日统计、QVIX、期权链分析、中金所机构多空单与期权龙虎榜。"""
        std = _standard_option_underlying(underlying) or "510300.SH"
        prod = cffex_var.strip().upper()
        if prod not in CFFEX_PRODUCTS:
            prod = ETF_OPTION_UNDERLYINGS[std]["cffex_futures"]
        win = max(5, min(int(window_days), 120))

        cache_key = f"options:overview:{std}:{prod}:{expiry_month or 'near'}:{win}:{focus_broker}"
        ttl = 30.0 if trading_calendar.is_market_live() else 300.0
        return await self._cache.get_or_swr(
            cache_key,
            lambda: self._compute_options_overview(
                std=std,
                prod=prod,
                expiry_month=expiry_month,
                win=win,
                focus_broker=focus_broker,
            ),
            ttl_seconds=ttl,
            stale_ttl_seconds=3600.0,
        )

    async def _compute_options_overview(
        self,
        *,
        std: str,
        prod: str,
        expiry_month: str | None,
        win: int,
        focus_broker: str,
    ) -> dict[str, Any]:
        await self._ensure_minimal_lake_hydrated(prod)

        chain_task = self.get_option_chain(std, expiry_month=expiry_month)
        inst_task = self.get_institution_positions(
            prod, window_days=win, focus_broker=focus_broker
        )
        qvix_task = self._fetch_qvix_map()
        quotes_task = self._router.fetch_spot_quotes(list(ETF_OPTION_UNDERLYINGS.keys()))

        chain_data, inst_data, qvix_map, quotes_res = await asyncio.gather(
            chain_task, inst_task, qvix_task, quotes_task, return_exceptions=True
        )

        chain_payload = chain_data if isinstance(chain_data, dict) else {}
        inst_payload = inst_data if isinstance(inst_data, dict) else {}
        qvix_dict = qvix_map if isinstance(qvix_map, dict) else {}
        quote_list = quotes_res[0] if isinstance(quotes_res, tuple) else []
        quote_map = {q.symbol: q for q in quote_list}

        def _load_overview_lake() -> tuple[Any, Any, Any, Any, Any, str]:
            st_dt, d_stats = self._lake.get_option_daily_stats_by_date()
            f_pcr = self._lake.get_option_daily_stats_history(underlying=std, limit=win)
            ld, lr = self._lake.get_option_lhb_by_date(underlying=std)
            lu = std
            if not lr:
                ld, lr = self._lake.get_option_lhb_by_date(underlying="510300.SH")
                lu = "510300.SH"
            if not lr:
                ld, lr = self._lake.get_option_lhb_by_date(underlying=None)
                lu = lr[0]["underlying"] if lr else std
            return st_dt, d_stats, f_pcr, ld, lr, lu

        (
            latest_stat_date,
            daily_stats,
            focus_pcr_history,
            lhb_date,
            lhb_rows,
            lhb_underlying,
        ) = await self._lake.run_async(_load_overview_lake)
        # 补充最新现价、涨跌幅、QVIX 及近 1 年 QVIX 分位
        enriched_stats: list[dict[str, Any]] = []
        for item in daily_stats:
            sym = item["underlying"]
            meta = ETF_OPTION_UNDERLYINGS.get(sym, {})
            q = quote_map.get(sym)
            q_pts = qvix_dict.get(sym) or []
            latest_qvix = q_pts[-1]["close"] if q_pts else item.get("qvix")
            prev_qvix = q_pts[-2]["close"] if len(q_pts) >= 2 else None
            qvix_pctile: float | None = None
            if latest_qvix is not None and len(q_pts) >= 20:
                hist_vals = [p["close"] for p in q_pts[-250:]]
                qvix_pctile = round(
                    sum(1 for v in hist_vals if v <= latest_qvix) / len(hist_vals) * 100.0, 1
                )
            enriched_stats.append(
                {
                    **item,
                    "style": meta.get("style", ""),
                    "cffex_futures": meta.get("cffex_futures", ""),
                    "cffex_option": meta.get("cffex_option", ""),
                    "spot_price": round(q.price, 3) if q else None,
                    "spot_pct_chg": round(q.pct_chg, 2) if q else None,
                    "qvix": round(float(latest_qvix), 2) if latest_qvix is not None else None,
                    "qvix_chg": (
                        round(float(latest_qvix) - float(prev_qvix), 2)
                        if (latest_qvix is not None and prev_qvix is not None)
                        else None
                    ),
                    "qvix_percentile_1y": qvix_pctile,
                }
            )

        # 全市场汇总 KPI
        mkt_call_vol = sum(float(x["call_volume"]) for x in enriched_stats)
        mkt_put_vol = sum(float(x["put_volume"]) for x in enriched_stats)
        mkt_call_oi = sum(float(x["call_oi"]) for x in enriched_stats)
        mkt_put_oi = sum(float(x["put_oi"]) for x in enriched_stats)
        mkt_total_vol = mkt_call_vol + mkt_put_vol
        mkt_total_oi = mkt_call_oi + mkt_put_oi
        mkt_vol_pcr = round(mkt_put_vol / mkt_call_vol * 100.0, 2) if mkt_call_vol > 0 else 0.0
        mkt_oi_pcr = round(mkt_put_oi / mkt_call_oi * 100.0, 2) if mkt_call_oi > 0 else 0.0

        # 焦点标的 PCR 历史 + QVIX 历史曲线（若 optbbs QVIX 存在末日滞后，用当前期权链平值 IV 自动补齐末点）
        focus_qvix_history = [dict(p) for p in (qvix_dict.get(std) or [])[-win:]]
        chain_atm_iv = chain_payload.get("atm_iv_pct")
        latest_eff_d = trading_calendar.last_trading_day(datetime.now(CN_TZ).date()).isoformat()
        if (
            chain_atm_iv is not None
            and float(chain_atm_iv) > 0
            and (not focus_qvix_history or focus_qvix_history[-1]["trade_date"] < latest_eff_d)
        ):
            focus_qvix_history.append(
                {
                    "trade_date": latest_eff_d,
                    "open": float(chain_atm_iv),
                    "high": float(chain_atm_iv),
                    "low": float(chain_atm_iv),
                    "close": float(chain_atm_iv),
                    "source": "atm_iv_fallback",
                }
            )

        # 市场情绪综合判定
        if mkt_oi_pcr >= 92.0:
            sentiment_tag = "高 PCR 恐慌/卖沽护盘区"
        elif mkt_oi_pcr <= 60.0 and mkt_oi_pcr > 0:
            sentiment_tag = "低 PCR 认购亢奋/警惕分化"
        else:
            sentiment_tag = "期权多空情绪均衡"

        # 计算沪深双交易所各自最新披露日期提示（若两者盘后发布存在时间差，明确标注不藏匿）
        sse_dates = sorted({x["trade_date"] for x in enriched_stats if x.get("exchange") == "SSE"})
        szse_dates = sorted({x["trade_date"] for x in enriched_stats if x.get("exchange") == "SZSE"})
        if sse_dates and szse_dates and sse_dates[-1] != szse_dates[-1]:
            stats_date_label = f"深 {szse_dates[-1]} / 沪 {sse_dates[-1]}"
        else:
            stats_date_label = latest_stat_date

        payload = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "data_status": "live" if (enriched_stats or chain_payload.get("t_chain")) else "partial",
            "disclosure": A_SHARE_OPTION_DISCLOSURE,
            "focus_underlying": std,
            "focus_cffex_var": prod,
            "stats_trade_date": stats_date_label,
            "market_summary": {
                "etf_option_count": len(enriched_stats),
                "total_volume": round(mkt_total_vol, 1),
                "call_volume": round(mkt_call_vol, 1),
                "put_volume": round(mkt_put_vol, 1),
                "total_oi": round(mkt_total_oi, 1),
                "call_oi": round(mkt_call_oi, 1),
                "put_oi": round(mkt_put_oi, 1),
                "volume_pcr": mkt_vol_pcr,
                "oi_pcr": mkt_oi_pcr,
                "sentiment_tag": sentiment_tag,
            },
            "etf_daily_stats": enriched_stats,
            "focus_pcr_history": focus_pcr_history,
            "focus_qvix_history": focus_qvix_history,
            "option_chain": chain_payload,
            "cffex_institutions": inst_payload,
            "option_lhb": {
                "underlying": lhb_underlying,
                "underlying_name": ETF_OPTION_UNDERLYINGS.get(lhb_underlying, {}).get("name", lhb_underlying),
                "trade_date": lhb_date,
                "rows": lhb_rows,
            },
            "catalog": {
                "etf_options": list(ETF_OPTION_UNDERLYINGS.values()),
                "cffex_products": list(CFFEX_PRODUCTS.values()),
                "key_institutions": list(KEY_INSTITUTIONS),
            },
        }
        return payload
