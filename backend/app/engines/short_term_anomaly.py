from __future__ import annotations

import asyncio
from datetime import datetime, time
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    MarketBoard,
    calc_limit_prices,
    normalize_symbol,
)

from .short_term_common import UNIVERSE_THEME_MAP


class ShortTermEngineAnomalyMixin:
    def _resolve_anomaly_time(
        self, trade_date_str: str, symbol: str, event_type: str, now_dt: datetime
    ) -> str:
        """10 分钟同事件冷却去重：保留首次触发时间，休市/午间定格至收盘时间戳（严禁晚间时间伪装盘中异动）。"""
        session = trading_calendar.get_session(now_dt).value
        if session in ("post_market", "closed", "pre_market"):
            fixed_time = "15:00:00"
        elif session == "lunch_break":
            fixed_time = "11:30:00"
        else:
            fixed_time = now_dt.strftime("%H:%M:%S")

        key = (trade_date_str, symbol, event_type)
        now_ts = now_dt.timestamp()
        prev = self._anomaly_events.get(key)
        if prev is not None and (now_ts - prev[1]) <= 600.0:
            if session in ("post_market", "closed", "pre_market") and prev[0] > "15:00:05":
                return "15:00:00"
            return prev[0]
        self._anomaly_events[key] = (fixed_time, now_ts)
        # 防止跨日内存泄漏
        if len(self._anomaly_events) > 5000:
            cutoff = now_ts - 1800.0
            self._anomaly_events = {
                k: v for k, v in self._anomaly_events.items() if v[1] >= cutoff
            }
        return fixed_time

    # =========================================================================
    # FR-02 & FR-03 & FIX-02: 滑动窗口盘中异动、真实主力资金流与后北向宏观
    # =========================================================================
    async def get_anomaly_and_capital_flow(self, now: datetime | None = None) -> dict[str, Any]:
        """获取基于环形队列真实涨速的盘中异动、板块共振、真实主力资金流与后北向宏观（FIX-02）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td_str = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        idx_quotes, stock_quotes, etf_quotes, source = await self._fetch_active_pool_quotes()
        _, ind_map = await self._get_name_industry_maps()

        # 1. OPT-06 动态双基准全天量能预测（真实昨日总成交 & 真实近 5 日均量）
        sh_amt = next((q.amount for q in idx_quotes if q.symbol == "000001.SH"), 0.0)
        sz_amt = next((q.amount for q in idx_quotes if q.symbol == "399001.SZ"), 0.0)
        bj_amt = next((q.amount for q in idx_quotes if q.symbol == "899050.BJ"), 0.0)
        current_total_amt = sh_amt + sz_amt + bj_amt

        prev_day_amt, ma5_amt = await self._get_real_turnover_baselines()
        elapsed_ratio = self._calc_intraday_volume_curve_ratio()
        predicted_full_amt = (
            round(current_total_amt / elapsed_ratio, 2) if elapsed_ratio > 0 else current_total_amt
        )
        baseline_amt = ma5_amt if ma5_amt > 0 else prev_day_amt
        vs_baseline_pct = (
            round((predicted_full_amt - baseline_amt) / baseline_amt * 100.0, 2)
            if baseline_amt > 0
            else 0.0
        )
        vs_prev_day_pct = (
            round((predicted_full_amt - prev_day_amt) / prev_day_amt * 100.0, 2)
            if prev_day_amt > 0
            else 0.0
        )

        # 2. FIX-02：分时段动态成交额门槛（非盘中实时态统一按全天 9000 万门槛，防止周末上午误套用早盘 2500 万低门槛）
        t_now = dt_now.time()
        is_live_session = trading_calendar.is_market_live(dt_now)
        if is_live_session and time(9, 30) <= t_now < time(9, 45):
            min_amt = 25_000_000.0
        elif is_live_session and time(9, 45) <= t_now < time(10, 30):
            min_amt = 50_000_000.0
        else:
            min_amt = 90_000_000.0

        micro_map = (
            self._universe.get_microstructure_map()
            if self._universe is not None
            else {}
        )
        has_ring_velocity = (
            self._universe is not None and self._universe.ring_buffer_depth >= 2
        )

        anomalies: list[dict[str, Any]] = []
        theme_positive_hits: dict[str, list[dict[str, Any]]] = {}

        liquid_stocks = sorted(
            [q for q in stock_quotes if q.amount >= min_amt and q.prev_close > 0],
            key=lambda q: q.amount,
            reverse=True,
        )[:600]

        for q in liquid_stocks:
            theme = ind_map.get(q.symbol) or UNIVERSE_THEME_MAP.get(q.symbol) or "活跃标的"
            up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
            eps = 0.01
            m = micro_map.get(q.symbol)
            board = normalize_symbol(q.symbol).board
            is_high_elast = board in (MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE)

            anom_type: str | None = None
            direction = "bullish"
            detail = ""

            if m and m.is_at_limit_up and has_ring_velocity and m.seal_delta_1m_pct <= -45.0:
                anom_type = "封单骤减预警"
                direction = "bearish"
                detail = (
                    f"涨停买一封单 1 分钟骤降 {m.seal_delta_1m_pct:+.1f}%，"
                    f"当前封单 {m.seal_amount / 1e8:.2f} 亿（警惕炸板）"
                )
            elif up_lim > 0 and q.price >= up_lim - eps and q.pct_chg > 0:
                seal_yuan = (
                    m.seal_amount
                    if m
                    else (q.bids[0].price * q.bids[0].volume_lots * 100.0 if q.bids else 0.0)
                )
                anom_type = "封涨停板"
                direction = "bullish"
                detail = (
                    f"封死涨停 {q.price:.2f}，买一真实封单 {seal_yuan / 1e8:.2f} 亿"
                    if seal_yuan >= 1e7
                    else f"封涨停 {q.price:.2f} ({q.pct_chg:+.2f}%)"
                )
            elif up_lim > 0 and q.high >= up_lim - eps and q.price < up_lim - 0.03:
                anom_type = "打开涨停"
                direction = "bearish"
                detail = f"盘中触及涨停 {up_lim:.2f} 后炸板回落至 {q.pct_chg:+.2f}%"
            elif dn_lim > 0 and q.price <= dn_lim + eps and q.pct_chg < 0:
                anom_type = "封跌停板"
                direction = "bearish"
                detail = f"触及跌停 {q.price:.2f} ({q.pct_chg:+.2f}%)"
            elif (
                m
                and has_ring_velocity
                and up_lim > 0
                and 0 < (up_lim - q.price) / up_lim * 100.0 <= 1.2
                and m.ret_1m >= 1.5
            ):
                anom_type = "封板先兆"
                direction = "bullish"
                detail = f"距涨停仅 {(up_lim - q.price) / up_lim * 100.0:.2f}%，1m 急拉 {m.ret_1m:+.2f}%"
            elif (
                m
                and has_ring_velocity
                and m.ret_3m >= (4.5 if is_high_elast else 3.0)
                and m.vol_burst_3m >= 2.5
            ):
                anom_type = "火箭发射"
                direction = "bullish"
                detail = (
                    f"3m 直线拉升 {m.ret_3m:+.2f}%（3m放量 {m.vol_burst_3m:.1f}x），"
                    f"偏离VWAP {m.dist_vwap_pct:+.2f}%"
                )
            elif (
                m
                and has_ring_velocity
                and m.rebound_from_low_pct >= 3.5
                and m.ret_3m >= 2.2
                and q.price >= m.vwap
            ):
                anom_type = "快速反弹"
                direction = "bullish"
                detail = (
                    f"自日内低点回升 {m.rebound_from_low_pct:+.2f}% 且站回分时均价 {m.vwap:.2f}"
                )
            elif (
                m
                and has_ring_velocity
                and (m.ret_3m <= -3.0 or (m.drawdown_from_high_pct <= -4.5 and m.ret_5m <= -2.0))
            ):
                anom_type = "高台跳水"
                direction = "bearish"
                detail = (
                    f"3m 急跌 {m.ret_3m:+.2f}% / 自高点回撤 {m.drawdown_from_high_pct:.2f}%，"
                    f"现报 {q.pct_chg:+.2f}%"
                )
            elif q.pct_chg >= 3.0 and q.amount >= 2_500_000_000:
                anom_type = "大笔买入"
                direction = "bullish"
                detail = f"容量大票放量上攻，成交 {q.amount / 1e8:.2f} 亿"
            elif q.pct_chg <= -3.0 and q.amount >= 2_500_000_000:
                anom_type = "大笔卖出"
                direction = "bearish"
                detail = f"容量票放量承压，成交 {q.amount / 1e8:.2f} 亿"

            if anom_type:
                triggered_at = self._resolve_anomaly_time(td_str, q.symbol, anom_type, dt_now)
                evt = {
                    "time": triggered_at,
                    "symbol": q.symbol,
                    "name": q.name,
                    "theme": theme,
                    "type": anom_type,
                    "direction": direction,
                    "price": q.price,
                    "pct_chg": q.pct_chg,
                    "ret_3m": m.ret_3m if m else 0.0,
                    "vol_burst_3m": m.vol_burst_3m if m else 1.0,
                    "amount": q.amount,
                    "detail": detail,
                }
                anomalies.append(evt)
                if direction == "bullish" and theme != "活跃标的":
                    theme_positive_hits.setdefault(theme, []).append(evt)

        anomalies.sort(
            key=lambda a: (
                a["type"] in ("封单骤减预警", "封涨停板", "打开涨停", "火箭发射"),
                a["amount"],
            ),
            reverse=True,
        )

        # 3. 板块共振异动识别（同一真实行业 >= 3 只活跃股同步多头脉冲）
        sector_resonances: list[dict[str, Any]] = []
        for theme, hits in theme_positive_hits.items():
            if len(hits) >= 2:
                hits_sorted = sorted(hits, key=lambda h: h["pct_chg"], reverse=True)
                sector_resonances.append(
                    {
                        "theme": theme,
                        "hit_count": len(hits_sorted),
                        "avg_pct_chg": round(
                            sum(h["pct_chg"] for h in hits_sorted) / len(hits_sorted), 2
                        ),
                        "leader_symbol": hits_sorted[0]["symbol"],
                        "leader_name": hits_sorted[0]["name"],
                        "leader_pct": hits_sorted[0]["pct_chg"],
                        "followers": [
                            f"{h['name']}({h['pct_chg']:+.2f}%)" for h in hits_sorted[1:4]
                        ],
                    }
                )
        sector_resonances.sort(key=lambda r: (r["hit_count"], r["avg_pct_chg"]), reverse=True)

        # 4 & 5. 并发拉取真实板块主力资金流、后北向宏观与扶摇当日异动官方解读（零额外串行等待）
        (
            (sector_flows, stock_inflow, stock_outflow, divergences, flow_status, flow_src),
            macro_real,
            fuyao_anom_explanations,
        ) = await asyncio.gather(
            self._fetch_real_capital_flows(ind_map),
            self._fetch_real_post_northbound_macro(
                current_total_amt if current_total_amt > 0 else prev_day_amt
            ),
            self._try_fetch_fuyao_anomaly_explanations(),
        )
        # 用实时全市场个股快照校准板块领涨股的真实个股涨跌幅，避免误用板块平均涨幅
        if sector_flows and stock_quotes:
            pct_by_name = {q.name: q.pct_chg for q in stock_quotes if q.name}
            sector_flows = [
                {
                    **sf,
                    "leader_pct": pct_by_name.get(str(sf.get("leader_name") or ""), sf.get("leader_pct", 0.0)),
                }
                for sf in sector_flows
            ]

        if fuyao_anom_explanations:
            exp_by_sym = {e["symbol"]: e for e in fuyao_anom_explanations if e.get("symbol")}
            for ev in anomalies:
                exp = exp_by_sym.get(ev["symbol"])
                if exp:
                    ev["analysis_reason"] = exp["analysis_content"]
                    if exp["keywords"]:
                        ev["keywords"] = exp["keywords"]

        etf_total_amt = sum(q.amount for q in etf_quotes)
        net_inflow_sum = sum(x["main_net_inflow"] for x in sector_flows)

        return {
            "data_status": flow_status,
            "flow_source": flow_src,
            "session": trading_calendar.get_session().value,
            "source": source,
            "liquidity_overview": {
                "current_total_amount": current_total_amt,
                "predicted_full_day_amount": predicted_full_amt,
                "prev_day_total_amount": prev_day_amt,
                "ma5_total_amount": ma5_amt,
                "vs_baseline_pct": vs_baseline_pct,
                "vs_prev_day_pct": vs_prev_day_pct,
                "sh_amount": sh_amt,
                "sz_amount": sz_amt,
                "bj_amount": bj_amt,
                "core_main_net_inflow": round(net_inflow_sum, 2),
            },
            "post_northbound_macro": {
                "policy_note": "2024年8月19日起沪深港通停止披露日度北向净买卖额，以下为交易所与公开市场真实披露数据：",
                "broad_etf_turnover": round(etf_total_amt, 2),
                "margin_balance_est_yi": macro_real["margin_balance_yi"],
                "margin_net_buy_est_yi": macro_real["margin_net_buy_yi"],
                "margin_as_of": macro_real["margin_as_of"],
                "northbound_turnover_share_est_pct": macro_real["hsgt_share_pct"],
                "offshore_rmb_ref": macro_real["usd_cnh"],
                "macro_status": macro_real["status"],
            },
            "sector_resonances": sector_resonances[:6],
            "anomalies": anomalies[:40],
            "official_anomaly_explanations": fuyao_anom_explanations[:15],
            "sector_flows": sector_flows[:20],
            "stock_inflow_top": stock_inflow[:20],
            "stock_outflow_top": stock_outflow[:20],
            "capital_divergences": divergences[:12],
        }
