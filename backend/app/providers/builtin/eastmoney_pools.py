from __future__ import annotations

import asyncio
from typing import Any

from app.core.http import (
    get_json_with_host_failover,
)
from app.core.symbol import (
    get_limit_pct,
    normalize_symbol,
    normalize_theme_name,
)

from .eastmoney_common import (
    _EM_UT_FLOW,
    _EM_UT_KLINE,
    _em_num,
    _em_opt,
    _format_hhmmss,
)


class EastmoneyDirectProviderPoolsMixin:
    async def fetch_four_pools_fast(
        self, trade_date_str: str, ind_map: dict[str, str]
    ) -> dict[str, Any]:
        """并发直连东财 `push2ex` 四大涨跌停专题接口（~80ms 完成，替代串行阻塞 AKShare）。"""
        common = {"ut": _EM_UT_KLINE, "dpt": "wz.ztzt", "Pageindex": "0", "pagesize": "5000", "date": trade_date_str}
        zt_r, zb_r, dt_r, prev_r = await asyncio.gather(
            get_json_with_host_failover(
                self._client, self._ex_rotator, "/getTopicZTPool", params={**common, "sort": "fbt:asc"}, per_try_timeout=3.2
            ),
            get_json_with_host_failover(
                self._client, self._ex_rotator, "/getTopicZBPool", params={**common, "sort": "fbt:asc"}, per_try_timeout=3.2
            ),
            get_json_with_host_failover(
                self._client, self._ex_rotator, "/getTopicDTPool", params={**common, "sort": "fund:asc"}, per_try_timeout=3.2
            ),
            get_json_with_host_failover(
                self._client, self._ex_rotator, "/getYesterdayZTPool", params={**common, "sort": "zs:desc"}, per_try_timeout=3.2
            ),
            return_exceptions=True,
        )

        lu_list: list[dict[str, Any]] = []
        zb_list: list[dict[str, Any]] = []
        dt_list: list[dict[str, Any]] = []
        prev_list: list[dict[str, Any]] = []
        prev_board_counts: dict[int, int] = {}

        if isinstance(zt_r, dict):
            for p in ((zt_r.get("data") or {}).get("pool")) or []:
                if not isinstance(p, dict):
                    continue
                code = str(p.get("c") or "").strip().zfill(6)
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                ft = str(p.get("fbt") or "093000").zfill(6)
                lt = str(p.get("lbt") or ft).zfill(6)
                lu_list.append(
                    {
                        "symbol": std,
                        "name": str(p.get("n") or std).strip(),
                        "theme": normalize_theme_name(str(p.get("hybk") or ind_map.get(std, "涨停标的")).strip()),
                        "price": round(_em_num(p.get("p")) / 1000.0, 3),
                        "pct_chg": round(_em_num(p.get("zdp")), 2),
                        "continuous_boards": int(_em_num(p.get("lbc")) or 1),
                        "first_seal_time": f"{ft[:2]}:{ft[2:4]}:{ft[4:6]}",
                        "last_seal_time": f"{lt[:2]}:{lt[2:4]}:{lt[4:6]}",
                        "broken_count": int(_em_num(p.get("zbc"))),
                        "seal_amount": _em_num(p.get("fund")),
                        "turnover_rate": round(_em_num(p.get("hs")), 2),
                        "amount": _em_num(p.get("amount")),
                    }
                )
            lu_list.sort(key=lambda x: (x["continuous_boards"], x["seal_amount"]), reverse=True)

        if isinstance(zb_r, dict):
            for p in ((zb_r.get("data") or {}).get("pool")) or []:
                if not isinstance(p, dict):
                    continue
                code = str(p.get("c") or "").strip().zfill(6)
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                nm = str(p.get("n") or std).strip()
                pct = round(_em_num(p.get("zdp")), 2)
                lim_pct = get_limit_pct(std, nm) * 100.0
                ft = str(p.get("fbt") or "093000").zfill(6)
                zb_list.append(
                    {
                        "symbol": std,
                        "name": nm,
                        "theme": normalize_theme_name(str(p.get("hybk") or ind_map.get(std, "A股标的")).strip()),
                        "price": round(_em_num(p.get("p")) / 1000.0, 3),
                        "pct_chg": pct,
                        "high_pct": round(lim_pct, 2),
                        "pullback_pct": round(max(0.0, lim_pct - pct), 2),
                        "first_seal_time": f"{ft[:2]}:{ft[2:4]}:{ft[4:6]}",
                        "broken_count": int(_em_num(p.get("zbc")) or 1),
                        "turnover_rate": round(_em_num(p.get("hs")), 2),
                        "amount": _em_num(p.get("amount")),
                    }
                )

        if isinstance(dt_r, dict):
            for p in ((dt_r.get("data") or {}).get("pool")) or []:
                if not isinstance(p, dict):
                    continue
                code = str(p.get("c") or "").strip().zfill(6)
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                # W1-19：跌停池 fba 为封单资金额而非时间戳，严禁优先读取 fba；优先读 lbt 并严格校验 6 位 HHMMSS
                ft_fmt = _format_hhmmss(p.get("lbt")) or _format_hhmmss(p.get("fbt"))
                dt_list.append(
                    {
                        "symbol": std,
                        "name": str(p.get("n") or std).strip(),
                        "theme": normalize_theme_name(str(p.get("hybk") or ind_map.get(std, "A股标的")).strip()),
                        "price": round(_em_num(p.get("p")) / 1000.0, 3),
                        "pct_chg": round(_em_num(p.get("zdp")), 2),
                        "pullback_pct": None,
                        "seal_amount": _em_num(p.get("fba")),
                        "continuous_down": int(_em_num(p.get("lbc")) or 1),
                        "first_seal_time": ft_fmt,
                        "broken_count": int(_em_num(p.get("oc"))),
                        "turnover_rate": round(_em_num(p.get("hs")), 2),
                        "amount": _em_num(p.get("amount")),
                    }
                )

        if isinstance(prev_r, dict):
            for p in ((prev_r.get("data") or {}).get("pool")) or []:
                if not isinstance(p, dict):
                    continue
                code = str(p.get("c") or "").strip().zfill(6)
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                yb = int(_em_num(p.get("ylbc")) or 1)
                prev_board_counts[yb] = prev_board_counts.get(yb, 0) + 1
                cur_pct = round(_em_num(p.get("zdp")), 2)
                prev_list.append(
                    {
                        "symbol": std,
                        "name": str(p.get("n") or std).strip(),
                        "theme": normalize_theme_name(str(p.get("hybk") or ind_map.get(std, "昨涨停")).strip()),
                        "open_premium_pct": round(_em_num(p.get("kpzdp") if p.get("kpzdp") is not None else cur_pct), 2),
                        "current_pct": cur_pct,
                        "price": round(_em_num(p.get("p")) / 1000.0, 3),
                        "amount": _em_num(p.get("amount")),
                        "prev_boards": yb,
                    }
                )
            prev_list.sort(key=lambda x: x["current_pct"], reverse=True)

        return {
            "limit_up": lu_list,
            "broken": zb_list,
            "limit_down": dt_list,
            "prev_limit_up": prev_list,
            "prev_board_counts": prev_board_counts,
        }

    async def fetch_concept_capital_flows_fast(self, limit: int = 80) -> list[dict[str, Any]]:
        """单页高速拉取东方财富细分概念板块实时主力资金流与领涨信息（剔除噪音标签）。"""
        from app.engines.universe import is_noise_concept

        params = {
            "pn": "1",
            "pz": str(max(60, min(200, limit * 2))),
            "po": "1",
            "np": "1",
            "ut": _EM_UT_FLOW,
            "fltt": "2",
            "invt": "2",
            "fid": "f62",
            "fs": "m:90 t:3",
            "fields": "f12,f14,f2,f3,f6,f62,f184,f66,f72,f78,f84,f128,f136,f204",
        }
        # 并发拉取主力净流入前排与净流出前排，避免只看进攻看不到真实退潮概念
        in_res, out_res = await asyncio.gather(
            self._clist_get({**params, "po": "1"}, per_try_timeout=3.5),
            self._clist_get({**params, "po": "0", "pz": "50"}, per_try_timeout=3.5),
            return_exceptions=True,
        )
        by_theme: dict[str, dict[str, Any]] = {}
        for payload in (in_res, out_res):
            if not isinstance(payload, dict):
                continue
            for r in ((payload.get("data") or {}).get("diff")) or []:
                if not isinstance(r, dict):
                    continue
                raw_name = str(r.get("f14") or "").strip()
                if not raw_name or is_noise_concept(raw_name):
                    continue
                th_clean = normalize_theme_name(raw_name)
                if not th_clean or is_noise_concept(th_clean):
                    continue
                net_v = _em_num(r.get("f62"))
                ratio_v = _em_num(r.get("f184"))
                amt_v = _em_num(r.get("f6")) or (
                    round(abs(net_v) / max(0.01, abs(ratio_v) / 100.0), 2) if ratio_v != 0 else 0.0
                )
                raw_f204 = str(r.get("f204") or "").strip()
                raw_f128 = str(r.get("f128") or "").strip()
                leader_name = raw_f204 or raw_f128 or "—"
                raw_leader_pct = _em_opt(r.get("f136"))
                if raw_f204 and raw_f128 and raw_f204 != raw_f128:
                    raw_leader_pct = None
                row_cf = {
                    "concept_code": str(r.get("f12") or "").strip(),
                    "theme": th_clean,
                    "sector_type": "concept",
                    "avg_pct_chg": round(_em_num(r.get("f3")), 2),
                    "main_net_inflow": round(net_v, 2),
                    "main_net_ratio": round(ratio_v, 2),
                    "super_large_net": round(_em_num(r.get("f66")), 2),
                    "total_amount": round(amt_v, 2),
                    "leader_name": leader_name,
                    "leader_pct": round(raw_leader_pct, 2) if raw_leader_pct is not None else None,
                }
                prev = by_theme.get(th_clean)
                if prev is None or abs(net_v) > abs(prev["main_net_inflow"]):
                    by_theme[th_clean] = row_cf
        rows = sorted(by_theme.values(), key=lambda x: x["main_net_inflow"], reverse=True)
        return rows[: max(limit, 80)]

    async def fetch_hot_rank_fast(self, limit: int = 100) -> list[dict[str, Any]]:
        """免密直连东方财富个股人气榜（含排名跃升），失败时降级 AKShare；绝不伪造。"""
        out: list[dict[str, Any]] = []
        try:
            resp = await self._client.post(
                "https://emappdata.eastmoney.com/stockrank/getAllCurrentList",
                json={
                    "appId": "appId01",
                    "globalId": "786e4c21-70dc-435a-93bb-38",
                    "marketType": "",
                    "pageNo": 1,
                    "pageSize": max(20, min(100, limit)),
                },
                headers={
                    "Referer": "https://guba.eastmoney.com/",
                    "Origin": "https://guba.eastmoney.com",
                },
                timeout=3.8,
            )
            if resp.status_code == 200:
                data_list = (resp.json() or {}).get("data") or []
                for idx, item in enumerate(data_list, start=1):
                    if not isinstance(item, dict):
                        continue
                    sc = str(item.get("sc") or "").strip().upper()
                    code = sc[2:] if len(sc) == 8 and sc[:2] in ("SH", "SZ", "BJ") else sc
                    if len(code) != 6 or not code.isdigit():
                        continue
                    try:
                        std = normalize_symbol(code).standard
                    except ValueError:
                        continue
                    rk = int(_em_num(item.get("rk")) or idx)
                    rc = int(_em_num(item.get("hisRc")))
                    out.append(
                        {
                            "symbol": std,
                            "name": str(item.get("sn") or "").strip(),
                            "rank": rk,
                            "rank_change": rc,
                            "price": _em_num(item.get("np")),
                            "pct_chg": round(_em_num(item.get("zdf")), 2),
                            "source": "eastmoney_hot",
                        }
                    )
        except Exception:  # noqa: BLE001
            out = []

        if out:
            return out[:limit]

        # 备源：AKShare 东方财富个股人气榜
        def _sync_ak_hot() -> list[dict[str, Any]]:
            import akshare as ak

            df = ak.stock_hot_rank_em()
            if df is None or df.empty:
                return []
            res: list[dict[str, Any]] = []
            for idx, r in enumerate(df.head(limit).to_dict(orient="records"), start=1):
                raw_code = str(r.get("代码") or "").strip().upper()
                code = raw_code[2:] if len(raw_code) == 8 and raw_code[:2] in ("SH", "SZ", "BJ") else raw_code
                if len(code) != 6 or not code.isdigit():
                    continue
                try:
                    std = normalize_symbol(code).standard
                except ValueError:
                    continue
                res.append(
                    {
                        "symbol": std,
                        "name": str(r.get("股票名称") or "").strip(),
                        "rank": int(_em_num(r.get("当前排名")) or idx),
                        "rank_change": 0,
                        "price": _em_num(r.get("最新价")),
                        "pct_chg": round(_em_num(r.get("涨跌幅")), 2),
                        "source": "akshare_em_hot",
                    }
                )
            return res

        try:
            return await asyncio.wait_for(asyncio.to_thread(_sync_ak_hot), timeout=5.0)
        except Exception:  # noqa: BLE001
            return []

    async def fetch_lhb_seat_details_fast(
        self, symbol: str, trade_date_str: str
    ) -> dict[str, list[dict[str, Any]]]:
        """免密直连东财数据中心获取单只标的指定交易日龙虎榜买卖前五营业部明细。"""
        norm = normalize_symbol(symbol)
        td = str(trade_date_str or "").strip()[:10]
        if not td:
            return {"buy": [], "sell": []}

        async def _pull_side(report_name: str, sort_col: str) -> list[dict[str, Any]]:
            try:
                resp = await self._client.get(
                    "https://datacenter-web.eastmoney.com/api/data/v1/get",
                    params={
                        "reportName": report_name,
                        "columns": "ALL",
                        "filter": f"(SECURITY_CODE=\"{norm.code}\")(TRADE_DATE='{td}')",
                        "sortColumns": sort_col,
                        "sortTypes": "-1",
                        "pageNumber": "1",
                        "pageSize": "10",
                        "source": "WEB",
                        "client": "WEB",
                    },
                    headers={"Referer": "https://data.eastmoney.com/stock/lhb.html"},
                    timeout=3.8,
                )
                if resp.status_code != 200:
                    return []
                rows = ((resp.json() or {}).get("result") or {}).get("data") or []
                # 严格隔离 1 日榜与 3 日榜，且严禁按营业部名称吞掉同股多席位「机构专用」（三机构合力必须完整保留）
                def _is_three_day(row_obj: dict[str, Any]) -> bool:
                    exp = str(row_obj.get("EXPLANATION") or "")
                    return "三个交易日" in exp or "3个交易日" in exp

                def _parse_bucket(bucket_rows: list[dict[str, Any]], is_3d: bool) -> list[dict[str, Any]]:
                    # 按不同上榜原因分组，优先取数据最完整的一组原因，避免多条单日原因导致重复计数
                    by_reason: dict[str, list[dict[str, Any]]] = {}
                    for r in bucket_rows:
                        if not isinstance(r, dict):
                            continue
                        bname = str(r.get("OPERATEDEPT_NAME") or "").strip()
                        if not bname:
                            continue
                        reason_key = str(r.get("EXPLANATION") or "default").strip()
                        by_reason.setdefault(reason_key, []).append(r)
                    if not by_reason:
                        return []
                    # 选择席位数最多且总成交额最大的单一榜单原因，完整保留该榜内的全部“机构专用”多席位
                    best_rows = max(
                        by_reason.values(),
                        key=lambda grp: (len(grp), sum(_em_num(x.get("BUY")) + _em_num(x.get("SELL")) for x in grp)),
                    )
                    out_rows: list[dict[str, Any]] = []
                    seen_non_inst: set[str] = set()
                    for r in best_rows:
                        bname = str(r.get("OPERATEDEPT_NAME") or "").strip()
                        is_multi_seat_entity = any(k in bname for k in ("机构专用", "沪股通专用", "深股通专用"))
                        if not is_multi_seat_entity:
                            if bname in seen_non_inst:
                                continue
                            seen_non_inst.add(bname)
                        buy_v = _em_num(r.get("BUY"))
                        sell_v = _em_num(r.get("SELL"))
                        net_v = _em_num(r.get("NET")) if r.get("NET") not in (None, "", "-") else (buy_v - sell_v)
                        out_rows.append(
                            {
                                "branch_name": bname,
                                "buy_amount": round(buy_v, 2),
                                "sell_amount": round(sell_v, 2),
                                "net_amount": round(net_v, 2),
                                "is_3day_list": is_3d,
                                "explanation": str(r.get("EXPLANATION") or "").strip(),
                            }
                        )
                    sort_key = "buy_amount" if sort_col == "BUY" else "sell_amount"
                    ordered = sorted(out_rows, key=lambda x: x[sort_key], reverse=True)[:5]
                    return [{**row, "rank": idx} for idx, row in enumerate(ordered, start=1)]

                one_day_raw = [r for r in rows if isinstance(r, dict) and not _is_three_day(r)]
                three_day_raw = [r for r in rows if isinstance(r, dict) and _is_three_day(r)]
                if one_day_raw:
                    return _parse_bucket(one_day_raw, False)
                return _parse_bucket(three_day_raw, True)
            except Exception:  # noqa: BLE001
                return []

        buy_rows, sell_rows = await asyncio.gather(
            _pull_side("RPT_BILLBOARD_DAILYDETAILSBUY", "BUY"),
            _pull_side("RPT_BILLBOARD_DAILYDETAILSSELL", "SELL"),
        )
        return {"buy": buy_rows, "sell": sell_rows}

    async def fetch_lhb_list_by_date_fast(self, trade_date_str: str, limit: int = 80) -> list[dict[str, Any]]:
        """免密直连东财数据中心获取指定交易日全市场龙虎榜上榜标的清单。"""
        td = str(trade_date_str or "").strip()[:10]
        if not td:
            return []
        try:
            resp = await self._client.get(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params={
                    "reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
                    "columns": "SECURITY_CODE,SECUCODE,SECURITY_NAME_ABBR,TRADE_DATE,CLOSE_PRICE,CHANGE_RATE,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT,BILLBOARD_SELL_AMT,BILLBOARD_DEAL_AMT,ACCUM_AMOUNT,DEAL_NET_RATIO,EXPLANATION",
                    "filter": f"(TRADE_DATE='{td}')",
                    "sortColumns": "BILLBOARD_NET_AMT",
                    "sortTypes": "-1",
                    "pageNumber": "1",
                    "pageSize": str(max(20, min(150, limit))),
                    "source": "WEB",
                    "client": "WEB",
                },
                headers={"Referer": "https://data.eastmoney.com/stock/lhb.html"},
                timeout=4.5,
            )
            if resp.status_code != 200:
                return []
            rows = ((resp.json() or {}).get("result") or {}).get("data") or []
            dedup: dict[str, dict[str, Any]] = {}
            for r in rows:
                if not isinstance(r, dict):
                    continue
                raw_code = str(r.get("SECUCODE") or r.get("SECURITY_CODE") or "").strip()
                if not raw_code:
                    continue
                try:
                    sym = normalize_symbol(raw_code).standard
                except ValueError:
                    continue
                net_amt = _em_num(r.get("BILLBOARD_NET_AMT"))
                buy_amt = _em_num(r.get("BILLBOARD_BUY_AMT"))
                sell_amt = _em_num(r.get("BILLBOARD_SELL_AMT"))
                reason = str(r.get("EXPLANATION") or "")
                is_3d = ("三个交易日" in reason) or ("3日" in reason) or ("连续三" in reason)
                prev = dedup.get(sym)
                if prev is None or abs(net_amt) > abs(prev["net_amount"]):
                    dedup[sym] = {
                        "symbol": sym,
                        "name": str(r.get("SECURITY_NAME_ABBR") or sym),
                        "trade_date": td,
                        "price": _em_num(r.get("CLOSE_PRICE")),
                        "pct_chg": _em_num(r.get("CHANGE_RATE")),
                        "buy_amount": buy_amt,
                        "sell_amount": sell_amt,
                        "net_amount": net_amt,
                        "total_amount": _em_num(r.get("ACCUM_AMOUNT")),
                        "reason": reason,
                        "is_3day_list": is_3d,
                    }
            return list(dedup.values())[:limit]
        except Exception:  # noqa: BLE001
            return []

    async def fetch_active_branch_stats_fast(
        self, period: str = "近一月", limit: int = 300
    ) -> list[dict[str, Any]]:
        """免密拉取东财近一月/近三月活跃营业部统计与买后胜率排行，用于数据驱动动态席位画像。"""
        period_code_map = {"近一月": "01", "近三月": "02", "近六月": "03", "近一年": "04"}
        stat_code = period_code_map.get(period, "01")
        out: list[dict[str, Any]] = []

        # 主通道：直连东财营业部统计报表 RPT_RATEDEPT_RETURNT_RANKING（含上榜次数、买入额与1/3日上涨概率）
        try:
            resp = await self._client.get(
                "https://datacenter-web.eastmoney.com/api/data/v1/get",
                params={
                    "reportName": "RPT_RATEDEPT_RETURNT_RANKING",
                    "columns": "ALL",
                    "filter": f'(STATISTICSCYCLE="{stat_code}")',
                    "sortColumns": "TOTAL_BUYER_SALESTIMES",
                    "sortTypes": "-1",
                    "pageNumber": "1",
                    "pageSize": str(max(50, min(500, limit))),
                    "source": "WEB",
                    "client": "WEB",
                },
                headers={"Referer": "https://data.eastmoney.com/stock/yybph.html"},
                timeout=5.0,
            )
            if resp.status_code == 200:
                rows = ((resp.json() or {}).get("result") or {}).get("data") or []
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    bname = str(r.get("OPERATEDEPT_NAME") or "").strip()
                    if not bname:
                        continue
                    buy_cnt = int(_em_num(r.get("TOTAL_BUYER_SALESTIMES") or r.get("BUY_TIMES") or r.get("TOTAL_BUYER_SALESTIMES_1DAY")))
                    sell_cnt = int(_em_num(r.get("TOTAL_SELLER_SALESTIMES") or r.get("SELL_TIMES")))
                    tot_buy_yuan = _em_num(r.get("TOTAL_BUY_AMT") or r.get("TOTAL_BUYER_AMT"))
                    tot_sell_yuan = _em_num(r.get("TOTAL_SELL_AMT") or r.get("TOTAL_SELLER_AMT"))
                    win1 = _em_opt(r.get("RISE_PROBABILITY_1DAY"))
                    win3 = _em_opt(r.get("RISE_PROBABILITY_3DAY"))
                    ret3 = _em_opt(r.get("AVERAGE_INCREASE_3DAY"))
                    avg_buy_wan = round((tot_buy_yuan / max(1, buy_cnt)) / 1e4, 1) if tot_buy_yuan > 0 else 0.0
                    out.append(
                        {
                            "branch_name": bname,
                            "stat_period": period,
                            "buy_count": buy_cnt,
                            "sell_count": sell_cnt,
                            "total_buy_yi": round(tot_buy_yuan / 1e8, 2),
                            "total_sell_yi": round(tot_sell_yuan / 1e8, 2),
                            "avg_buy_wan": avg_buy_wan,
                            "win_rate_1d": round(win1, 1) if win1 is not None else None,
                            "win_rate_3d": round(win3, 1) if win3 is not None else None,
                            "avg_ret_3d": round(ret3, 2) if ret3 is not None else None,
                            "source": "eastmoney_branch_rank",
                        }
                    )
        except Exception:  # noqa: BLE001
            out = []

        if out:
            return out[:limit]

        # 备源：AKShare stock_lhb_yybph_em
        def _sync_ak_yyb() -> list[dict[str, Any]]:
            import akshare as ak

            df = ak.stock_lhb_yybph_em(symbol=period)
            if df is None or df.empty:
                return []
            res: list[dict[str, Any]] = []
            for r in df.head(limit).to_dict(orient="records"):
                bname = str(r.get("营业部名称") or "").strip()
                if not bname:
                    continue
                buy_cnt = int(_em_num(r.get("上榜次数") or r.get("买入次数")))
                win1 = _em_opt(r.get("1日后上涨概率"))
                win3 = _em_opt(r.get("3日后上涨概率"))
                ret3 = _em_opt(r.get("3日后平均涨幅"))
                tot_buy = _em_num(r.get("买入总计"))
                avg_buy_wan = round((tot_buy / max(1, buy_cnt)) / 1e4, 1) if tot_buy > 0 else 0.0
                res.append(
                    {
                        "branch_name": bname,
                        "stat_period": period,
                        "buy_count": buy_cnt,
                        "sell_count": int(_em_num(r.get("卖出次数"))),
                        "total_buy_yi": round(tot_buy / 1e8, 2),
                        "total_sell_yi": round(_em_num(r.get("卖出总计")) / 1e8, 2),
                        "avg_buy_wan": avg_buy_wan,
                        "win_rate_1d": round(win1, 1) if win1 is not None else None,
                        "win_rate_3d": round(win3, 1) if win3 is not None else None,
                        "avg_ret_3d": round(ret3, 2) if ret3 is not None else None,
                        "source": "akshare_yybph",
                    }
                )
            return res

        try:
            return await asyncio.wait_for(asyncio.to_thread(_sync_ak_yyb), timeout=6.0)
        except Exception:  # noqa: BLE001
            return []

    async def close(self) -> None:
        await self._client.aclose()
