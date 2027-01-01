from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import GLOBAL_V8_LOCK
from app.operations.scope import observing
from app.storage.lake import run_lake_async

from .macro_timing_common import (
    _to_f,
)


class MacroTimingEngineValuationMixin:
    async def _compute_erp_valuation(self, *, sync_target: date | None = None) -> dict[str, Any]:
        """结合中债 10 年期国债收益率与沪深300真实滚动 PE_TTM 核算 5 年 ERP 分位（OPT-07 & FIX-07）。"""
        # 首页只读查询可以缓存展示结果，但它不能证明历史序列已持久化。
        if sync_target is None:
            cached = await self._cache.get("macro:erp_valuation_v2")
            if cached is not None:
                return cached

        # 单飞并发锁：避免多请求并发穿透慢速外网与 V8 引擎
        async with self._erp_lock:
            if sync_target is None:
                cached = await self._cache.get("macro:erp_valuation_v2")
                if cached is not None:
                    return cached

            lake_hist = await run_lake_async(
                self._lake, lambda: self._lake.get_macro_pe_history(limit=1300)
            )
            latest_lake_dt = str(lake_hist[-1]["trade_date"])[:10] if lake_hist else ""
            valid_erp_cnt = sum(1 for r in lake_hist if r.get("erp_pct") is not None)
            fresh_cutoff = (date.today() - timedelta(days=5)).isoformat()
            if sync_target is not None:
                # 优先复用首页刚取得的完整原始序列。缺目标日时即使旧数据在 5 日内也必须追平。
                sync_res = await self._cache.get("macro:erp_pending_series") or {}
                target = sync_target.isoformat()
                if target not in sync_res.get("pe_by_dt", {}) or target not in sync_res.get("bond_by_dt", {}):
                    sync_res = await _fetch_erp_series(True, valid_erp_cnt)
            else:
                need_remote = not (latest_lake_dt >= fresh_cutoff and valid_erp_cnt >= 30)
                sync_res = await _fetch_erp_series(need_remote, valid_erp_cnt)
                if observing.get() and sync_res.get("pe_by_dt") and sync_res.get("bond_by_dt"):
                    await self._cache.set("macro:erp_pending_series", sync_res, ttl_seconds=1800.0)

            bond_by_dt: dict[str, tuple[float, float]] = sync_res.get("bond_by_dt") or {}
            pe_by_dt: dict[str, float] = sync_res.get("pe_by_dt") or {}
            cn10y = float(sync_res.get("cn10y") or 0.0)
            us10y = float(sync_res.get("us10y") or 0.0)
            as_of_dt = str(sync_res.get("as_of") or "")

            # 将真实 (trade_date, cn10y_yield, hs300_pe, erp_pct) 增量持久化至 DuckDB macro_market_daily
            # W1-05：严格仅对 bond_by_dt 覆盖起始日及之后日期做前向填充（ffill），严禁用未来今日值 cn10y 倒填前 4 年历史
            if pe_by_dt:
                existing_valid_dts = {
                    str(r["trade_date"])[:10]
                    for r in lake_hist
                    if r.get("cn10y_yield") is not None and r.get("erp_pct") is not None
                }
                upsert_rows: list[dict[str, Any]] = []
                sorted_bond_dts = sorted(bond_by_dt.keys())
                first_bond_dt = sorted_bond_dts[0] if sorted_bond_dts else ""
                bond_cursor = 0
                last_y: float | None = None
                for d_s in sorted(pe_by_dt.keys()):
                    pe_val = pe_by_dt[d_s]
                    while bond_cursor < len(sorted_bond_dts) and sorted_bond_dts[bond_cursor] <= d_s:
                        last_y = bond_by_dt[sorted_bond_dts[bond_cursor]][0]
                        bond_cursor += 1
                    if first_bond_dt and d_s >= first_bond_dt and last_y is not None and last_y > 0:
                        y_val: float | None = last_y
                    else:
                        # 增量同步时保留库内既有已核验历史国债/ERP 行，不被 NULL 覆盖
                        if d_s in existing_valid_dts:
                            continue
                        y_val = None
                    erp_val = (
                        round((100.0 / pe_val) - y_val, 3)
                        if (y_val is not None and y_val > 0 and pe_val > 0)
                        else None
                    )
                    try:
                        dt_obj = date.fromisoformat(d_s)
                    except ValueError:
                        continue
                    upsert_rows.append(
                        {
                            "trade_date": dt_obj,
                            "cn10y_yield": round(y_val, 4) if (y_val is not None and y_val > 0) else None,
                            "hs300_pe": round(pe_val, 3),
                            "erp_pct": erp_val,
                        }
                    )
                if upsert_rows and not observing.get():
                    try:
                        await run_lake_async(
                            self._lake, self._lake.upsert_macro_market_daily, upsert_rows
                        )
                    except Exception as exc:  # noqa: BLE001
                        if sync_target is not None:
                            raise
                        logger.debug(f"缓存沪深300真实 PE 至 DuckDB 跳过: {exc}")
                    if sync_target is not None:
                        await self._cache.delete("macro:erp_pending_series")
                        await self._cache.delete("macro:overview_v2")
                lake_hist = await run_lake_async(
                    self._lake, lambda: self._lake.get_macro_pe_history(limit=1300)
                )

            # 合并 DuckDB 已落盘的历史真实 PE_TTM 序列作为离线/降级底座
            if not pe_by_dt and lake_hist:
                for row in lake_hist:
                    pe_v = float(row.get("hs300_pe") or 0.0)
                    if pe_v > 0:
                        pe_by_dt[str(row["trade_date"])[:10]] = pe_v
                    if row.get("cn10y_yield"):
                        cn10y = float(row["cn10y_yield"])
                        as_of_dt = str(row["trade_date"])[:10]

            if cn10y <= 0 or not pe_by_dt:
                unavail = {
                    "data_status": "unavailable",
                    "status_note": "沪深300真实滚动 PE 或中债 10Y 收益率暂不可用，不采用估算值替代",
                }
                # 失败短冷却 120s，避免每次并发请求重复阻塞超时
                await self._cache.set("macro:erp_valuation_v2", unavail, ttl_seconds=120.0)
                return unavail

            latest_pe_dt = max(pe_by_dt.keys())
            hs300_pe = round(pe_by_dt[latest_pe_dt], 2)
            earnings_yield_pct = 100.0 / hs300_pe
            erp_pct = round(earnings_yield_pct - cn10y, 2)

            hist_erps: list[float] = []
            if lake_hist:
                hist_erps = [
                    float(r["erp_pct"])
                    for r in lake_hist
                    if r.get("erp_pct") is not None
                ]
            if not hist_erps:
                sorted_bond_dts = sorted(bond_by_dt.keys())
                first_bond_dt = sorted_bond_dts[0] if sorted_bond_dts else ""
                bond_cursor = 0
                last_y_fb: float | None = None
                for d_s, pe_v in sorted(pe_by_dt.items()):
                    while bond_cursor < len(sorted_bond_dts) and sorted_bond_dts[bond_cursor] <= d_s:
                        last_y_fb = bond_by_dt[sorted_bond_dts[bond_cursor]][0]
                        bond_cursor += 1
                    if first_bond_dt and d_s >= first_bond_dt and last_y_fb is not None and last_y_fb > 0 and pe_v > 0:
                        hist_erps.append((100.0 / pe_v) - last_y_fb)

            below_cnt = sum(1 for v in hist_erps if v <= erp_pct)
            erp_pctile = round(below_cnt / max(1, len(hist_erps)) * 100.0, 1)

            if erp_pctile >= 80.0:
                regime = "战略左侧高赔率区（股票相对国债极具性价比）"
            elif erp_pctile >= 55.0:
                regime = "权益性价比偏优区（中线多头配置窗口）"
            elif erp_pctile >= 25.0:
                regime = "股债估值中性均衡区（重结构轻指数）"
            else:
                regime = "权益风险溢价偏低区（警惕中长期估值透支）"

            out = {
                "data_status": "live" if sync_res.get("pe_by_dt") else "cached",
                "as_of": as_of_dt or latest_pe_dt,
                "pe_as_of": latest_pe_dt,
                "cn10y_yield_pct": round(cn10y, 3),
                "us10y_yield_pct": round(us10y, 3) if us10y > 0 else None,
                "cn_us_spread_bp": round((cn10y - us10y) * 100.0, 1) if us10y > 0 else None,
                "hs300_pe": hs300_pe,
                "hs300_pe_ttm": hs300_pe,
                "erp_pct": erp_pct,
                "percentile_5y": erp_pctile,
                "erp_5y_percentile": erp_pctile,
                "regime": regime,
            }
            await self._cache.set("macro:erp_valuation_v2", out, ttl_seconds=1800.0)
            return out

    # =========================================================================
    # V4 跨市场「大盘五维顶底共振灯」（市场宽度 + 期权PCR/QVIX + 中金所机构 + 国家队ETF + 宏观ERP）
    # =========================================================================
    async def get_five_dim_cycle_resonance(
        self,
        *,
        options_engine: Any | None = None,
    ) -> dict[str, Any]:
        """聚合五大本地量化维度输出 0~100 市场周期温度计（0=极度冰点黄金坑，50=中性，100=过热顶背离）。"""
        cached = await self._cache.get("macro:five_dim_cycle_resonance")
        if cached is not None:
            return cached

        # 一次性在专用 DuckDB 线程池批量拉取五大维度本地数据，彻底避免阻塞主事件循环
        def _load_five_dim_lake() -> tuple[Any, ...]:
            b_hist = self._lake.get_market_breadth_history(limit=5)
            o_dt, o_rows = self._lake.get_option_daily_stats_by_date()
            if_h = self._lake.get_cffex_net_history("IF", broker=None, limit=5)
            im_h = self._lake.get_cffex_net_history("IM", broker=None, limit=5)
            etf_hists = {
                sym: self._lake.get_etf_share_history(sym, limit=5, verified_only=True)
                for sym in ("510300.SH", "510050.SH", "510500.SH", "159915.SZ", "510310.SH")
            }
            e_hist = self._lake.get_macro_pe_history(limit=250)
            return b_hist, o_dt, o_rows, if_h, im_h, etf_hists, e_hist

        (
            breadth_hist,
            opt_date,
            opt_rows,
            if_hist,
            im_hist,
            _etf_hists,
            erp_hist,
        ) = await run_lake_async(self._lake, _load_five_dim_lake)

        # 1. 市场宽度（MA20 占比 + NH-NL 差）
        b_latest = breadth_hist[-1] if breadth_hist else None
        if b_latest:
            ma20_pct = float(b_latest.get("pct_above_ma20") or 50.0)
            nh_nl = int(b_latest.get("nh_nl_diff") or 0)
            temp_breadth = max(0.0, min(100.0, ma20_pct * 0.85 + max(0.0, min(100.0, 50.0 + nh_nl * 0.25)) * 0.15))
            b_detail = f"MA20宽度 {ma20_pct:.1f}% · 新高新低差 {nh_nl:+d} ({b_latest.get('trade_date')})"
            b_signal = "冰点极值" if ma20_pct <= 20.0 else ("过热拥挤" if ma20_pct >= 78.0 else "正常区间")
        else:
            ma20_pct = 50.0
            temp_breadth = 50.0
            b_detail = "本地市场宽度序列尚未落湖，暂按中性 50 估测"
            b_signal = "待同步"

        # 2. 期权情绪与恐慌温度（9 大股票期权持仓 PCR + QVIX）
        # PCR 越高（恐慌/卖沽护盘）→ 市场越冷（温度低）；PCR 越低（认购极度亢奋）→ 市场越热（温度高）
        if opt_rows:
            c_oi = sum(float(r.get("call_oi") or 0.0) for r in opt_rows)
            p_oi = sum(float(r.get("put_oi") or 0.0) for r in opt_rows)
            oi_pcr = round(p_oi / c_oi * 100.0, 2) if c_oi > 0 else 75.0
            qvix_vals = [float(r["qvix"]) for r in opt_rows if r.get("qvix")]
            avg_qvix = round(sum(qvix_vals) / len(qvix_vals), 2) if qvix_vals else None
            # oi_pcr 105% -> temp ~15; 75% -> 50; 48% -> ~85
            pcr_temp = max(0.0, min(100.0, 50.0 + (75.0 - oi_pcr) * 1.25))
            qvix_adj = -10.0 if (avg_qvix and avg_qvix >= 28.0) else (6.0 if (avg_qvix and avg_qvix <= 14.0) else 0.0)
            temp_option = max(0.0, min(100.0, pcr_temp + qvix_adj))
            opt_detail = (
                f"9大股票期权持仓PCR {oi_pcr:.1f}%"
                + (f" · 均QVIX {avg_qvix:.1f}" if avg_qvix is not None else "")
                + f" ({opt_date})"
            )
            opt_signal = "恐慌冰点/卖沽护盘" if oi_pcr >= 95.0 else ("认购亢奋过热" if oi_pcr <= 55.0 else "情绪均衡")
        else:
            oi_pcr = 75.0
            temp_option = 50.0
            opt_detail = "期权统计尚未落湖（可前往 /options 同步）"
            opt_signal = "待同步"

        # 3. 中金所机构多空风向（IF + IM 前 20 机构近 3 日净多空变动）
        if if_hist or im_hist:
            net_3d = sum(float(x.get("net_chg") or 0.0) for x in if_hist[-3:]) + sum(
                float(x.get("net_chg") or 0.0) for x in im_hist[-3:]
            )
            # 机构近3日大幅加空（net_3d < -5000）→ 过热/见顶风险升温（温度偏高警戒）；大幅减空加多（> +5000）→ 见底回暖（温度偏低机会）
            temp_cffex = max(0.0, min(100.0, 50.0 - net_3d / 200.0))
            cffex_detail = f"IF+IM 前20机构近3日净变动 {net_3d:+.0f} 手（正=加多/平空，负=加空对冲）"
            cffex_signal = "机构回补做多" if net_3d >= 3000 else ("机构大举加空预警" if net_3d <= -3000 else "多空均衡")
        else:
            net_3d = 0.0
            temp_cffex = 50.0
            cffex_detail = "中金所机构持仓尚未落湖"
            cffex_signal = "待同步"

        # 4. 国家队宽基 ETF 资金流（近 5 日 510300/510050/510500/159915 合并净申购亿元）
        etf_5d_flow_yi = 0.0
        etf_has_data = False
        for sym in ("510300.SH", "510050.SH", "510500.SH", "159915.SZ", "510310.SH"):
            hist = _etf_hists.get(sym) or []
            if hist:
                etf_has_data = True
                etf_5d_flow_yi += sum(float(x.get("net_flow_yuan") or 0.0) for x in hist) / 1e8
        etf_5d_flow_yi = round(etf_5d_flow_yi, 2)
        if etf_has_data:
            # 国家队大额净申购（如 > +100亿）通常出现在左侧下跌托底期 → 温度偏低(左侧机会)；大幅净赎回 → 高位派发(温度偏高)
            temp_etf = max(0.0, min(100.0, 50.0 - etf_5d_flow_yi * 0.28))
            etf_detail = f"核心宽基ETF近5日合计净申赎 {etf_5d_flow_yi:+.1f} 亿元"
            etf_signal = "疑似托底护盘" if etf_5d_flow_yi >= 80.0 else ("高位减仓兑现" if etf_5d_flow_yi <= -80.0 else "平稳申赎")
        else:
            temp_etf = 50.0
            etf_detail = "宽基 ETF 官方份额尚未落湖"
            etf_signal = "待同步"

        # 5. 宏观股债性价比（ERP）与 IM 贴水率
        basis_fast: dict[str, Any] = {}
        if self._router is not None:
            try:
                basis_fast = await self.get_futures_basis_fast()
            except Exception:  # noqa: BLE001
                basis_fast = {}
        im_basis_row = next(
            (r for r in (basis_fast.get("futures_basis") or []) if r.get("contract") == "IM0"),
            None,
        )
        im_ann = float(im_basis_row["annualized_basis_pct"]) if im_basis_row else None
        if erp_hist:
            latest_erp = float(erp_hist[-1].get("erp_pct") or 5.0)
            hist_erps = [float(x["erp_pct"]) for x in erp_hist if x.get("erp_pct") is not None]
            erp_pctile = round(sum(1 for v in hist_erps if v <= latest_erp) / max(1, len(hist_erps)) * 100.0, 1)
            # ERP 分位越高（股票越便宜）→ 温度越低（左侧高赔率）
            temp_macro = max(0.0, min(100.0, 100.0 - erp_pctile))
            macro_detail = (
                f"股债ERP {latest_erp:.2f}% (分位 {erp_pctile:.0f}%)"
                + (f" · IM年化基差 {im_ann:+.1f}%" if im_ann is not None else "")
            )
            macro_signal = "估值高赔率区间" if erp_pctile >= 75.0 else ("估值偏贵区" if erp_pctile <= 25.0 else "估值中性")
        else:
            temp_macro = 50.0
            macro_detail = (
                f"IM年化基差 {im_ann:+.1f}%（ERP 历史待同步）" if im_ann is not None else "宏观估值历史待同步"
            )
            macro_signal = "待同步"

        # 综合加权周期温度（0=极度冰点黄金坑，50=中性震荡，100=极度过热顶背离）
        temperature = round(
            temp_breadth * 0.28
            + temp_option * 0.24
            + temp_cffex * 0.18
            + temp_etf * 0.15
            + temp_macro * 0.15,
            1,
        )

        resonance_alerts: list[str] = []
        if ma20_pct <= 22.0 and oi_pcr >= 90.0:
            resonance_alerts.append("左侧冰点共振：市场宽度极低 + 期权持仓PCR高位恐慌，历史高胜率左侧布局窗口")
        if etf_5d_flow_yi >= 80.0 and ma20_pct <= 35.0:
            resonance_alerts.append("国家队宽基托底共振：宽基ETF近5日大额净申购叠加低宽度，下行空间受限")
        if ma20_pct >= 75.0 and net_3d <= -3000:
            resonance_alerts.append("右侧顶背离预警：市场宽度高位拥挤但中金所前20机构连续加空对冲，警惕指数回撤")
        if oi_pcr <= 55.0 and ma20_pct >= 70.0:
            resonance_alerts.append("期权认购亢奋预警：持仓PCR极低叠加普涨高潮，短线谨防获利盘集中兑现")

        if temperature <= 25.0:
            regime_code, regime_label, pos_advice = "golden_pit", "左侧黄金坑（极度冰点共振）", "建议 70%~85% 分批左侧定投宽基或核心超跌龙头"
        elif temperature <= 40.0:
            regime_code, regime_label, pos_advice = "accumulation", "偏低估蓄势区", "建议 55%~75% 逢分歧低吸主线中军与高赔率标的"
        elif temperature <= 62.0:
            regime_code, regime_label, pos_advice = "neutral", "中性结构震荡区", "建议 40%~60% 精选独立主线，严控追高"
        elif temperature <= 78.0:
            regime_code, regime_label, pos_advice = "crowded", "偏热拥挤区（注意止盈）", "建议 30%~45% 去弱留强，逐步兑现高位浮盈"
        else:
            regime_code, regime_label, pos_advice = "overheated_top", "右侧过热顶背离风险区", "建议 ≤25% 防御控仓，防范系统性退潮与踩踏"

        payload = {
            "as_of": (
                datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
                if trading_calendar.is_market_live()
                else f"{trading_calendar.effective_data_trading_day().isoformat()} 收盘"
            ),
            "temperature_score": temperature,
            "regime_code": regime_code,
            "regime_label": regime_label,
            "position_advice": pos_advice,
            "resonance_alerts": resonance_alerts,
            "dimensions": [
                {
                    "id": "breadth",
                    "name": "市场宽度",
                    "weight_pct": 28,
                    "temperature": round(temp_breadth, 1),
                    "signal": b_signal,
                    "detail": b_detail,
                },
                {
                    "id": "options",
                    "name": "期权情绪与QVIX",
                    "weight_pct": 24,
                    "temperature": round(temp_option, 1),
                    "signal": opt_signal,
                    "detail": opt_detail,
                },
                {
                    "id": "cffex",
                    "name": "中金所机构多空",
                    "weight_pct": 18,
                    "temperature": round(temp_cffex, 1),
                    "signal": cffex_signal,
                    "detail": cffex_detail,
                },
                {
                    "id": "national_etf",
                    "name": "国家队宽基资金",
                    "weight_pct": 15,
                    "temperature": round(temp_etf, 1),
                    "signal": etf_signal,
                    "detail": etf_detail,
                },
                {
                    "id": "macro_erp",
                    "name": "宏观ERP与基差",
                    "weight_pct": 15,
                    "temperature": round(temp_macro, 1),
                    "signal": macro_signal,
                    "detail": macro_detail,
                },
            ],
        }
        await self._cache.set("macro:five_dim_cycle_resonance", payload, ttl_seconds=90.0)
        return payload


async def _fetch_erp_series(need_remote, valid_erp_cnt):
    sync_res: dict[str, Any] = {}
    if need_remote:
        # 若本地已有较完整历史底座则仅增量拉取近 90 天；冷启动拉满 5 年历史中债收益率（失败安全降级 365 天）
        is_incremental = valid_erp_cnt >= 250
        bond_lookback_days = 90 if is_incremental else (365 * 5 + 30)

        def _sync_bond_and_pe() -> dict[str, Any]:
            import akshare as ak

            bond_by_dt: dict[str, tuple[float, float]] = {}
            cn10y_local = 0.0
            us10y_local = 0.0
            as_of_local = ""
            lookback_attempts = (
                [bond_lookback_days] if is_incremental else [bond_lookback_days, 365]
            )
            for lb_days in lookback_attempts:
                start_s = (date.today() - timedelta(days=lb_days)).strftime("%Y%m%d")
                try:
                    df = ak.bond_zh_us_yield_em(start_date=start_s)
                    if df is not None and not df.empty:
                        cn_col = "中国国债收益率10年"
                        us_col = "美国国债收益率10年"
                        valid = df.dropna(subset=[cn_col])
                        if not valid.empty:
                            for r in valid.to_dict(orient="records"):
                                d_s = str(r.get("日期") or "")[:10]
                                c_v = _to_f(r.get(cn_col))
                                u_v = _to_f(r.get(us_col))
                                if d_s and c_v > 0:
                                    bond_by_dt[d_s] = (c_v, u_v)
                            last_row = valid.iloc[-1]
                            cn10y_local = _to_f(last_row.get(cn_col))
                            us10y_local = _to_f(last_row.get(us_col))
                            as_of_local = str(last_row.get("日期") or "")[:10]
                            break
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"拉取中美国债收益率({lb_days}天)跳过: {exc}")

            # FIX-07：废除硬编码 EPS=312，接入真实沪深300滚动 PE_TTM 序列（受全局 V8 锁保护防多线程崩溃）
            pe_by_dt_local: dict[str, float] = {}
            try:
                with GLOBAL_V8_LOCK:
                    df_pe = ak.stock_index_pe_lg(symbol="沪深300")
                if df_pe is not None and not df_pe.empty:
                    cutoff_str = (date.today() - timedelta(days=365 * 5 + 30)).isoformat()
                    for r in df_pe.to_dict(orient="records"):
                        d_s = str(r.get("日期") or "")[:10]
                        pe_v = _to_f(r.get("滚动市盈率") or r.get("市盈率") or r.get("静态市盈率"))
                        if d_s >= cutoff_str and 3.0 < pe_v < 80.0:
                            pe_by_dt_local[d_s] = pe_v
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取乐咕沪深300真实 PE_TTM 跳过: {exc}")

            return {
                "cn10y": cn10y_local,
                "us10y": us10y_local,
                "as_of": as_of_local,
                "bond_by_dt": bond_by_dt,
                "pe_by_dt": pe_by_dt_local,
            }

        try:
            sync_timeout = 10.0 if is_incremental else 15.0
            sync_res = await asyncio.wait_for(
                asyncio.to_thread(_sync_bond_and_pe), timeout=sync_timeout
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"同步中债与沪深300真实PE超时: {exc}")
            sync_res = {}
    return sync_res
