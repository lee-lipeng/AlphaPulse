from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np

else:
    np = lazy_module("numpy")
from app.core.symbol import calc_limit_prices
from app.engines.technical import TechnicalEngine
from app.engines.universe import compute_adaptive_vwap
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.storage.models import PortfolioPosition, WatchlistItem

from .automation_common import _alert_timestamp_is_fresh


def _compute_position_atr_stop(
    *,
    avg_cost: float,
    opened_at: str,
    quote_price: float,
    quote_high: float,
    df_bar: Any,
    atr_mult: float,
    today_str: str,
    trailing_trigger_pct: float = 8.0,
) -> tuple[float | None, bool]:
    """计算未设硬止损持仓的 ATR 参考止损/移动止盈位。

    约束：
    - 严格按 `opened_at` 过滤持仓期峰值（建仓当日仅参考收盘价，建仓次日起才计入日内高点），
      避免把建仓前 20 日历史高点或买入前早盘高点误算为追踪基准；
    - 建仓后浮盈未达标时，锚定 `avg_cost` 计算硬止损并约束严格低于成本线；
    - 仅当建仓后真实浮盈达到 `trailing_trigger_pct` 后，才启用高于成本线的移动止盈保护位。
    """
    if df_bar is None or df_bar.is_empty() or len(df_bar) < 6:
        return None, False
    h_arr = np.asarray([float(x) for x in df_bar["high"].to_list()], dtype=np.float64)
    l_arr = np.asarray([float(x) for x in df_bar["low"].to_list()], dtype=np.float64)
    c_arr = np.asarray([float(x) for x in df_bar["close"].to_list()], dtype=np.float64)
    atr_arr = TechnicalEngine._calc_atr(h_arr, l_arr, c_arr, min(14, max(2, len(c_arr) - 1)))
    valid_atr = [float(v) for v in atr_arr if not np.isnan(v)]
    if not valid_atr:
        return None, False
    atr14 = valid_atr[-1]
    if atr14 <= 0:
        return None, False

    clean_open = opened_at.strip()[:10]
    peak_since_open = max(avg_cost, quote_price) if avg_cost > 0 else quote_price
    if clean_open:
        for r in df_bar.to_dicts():
            td = str(r.get("trade_date") or "").strip()[:10]
            if not td or td < clean_open:
                continue
            if td > clean_open:
                peak_since_open = max(peak_since_open, float(r.get("high") or 0.0))
            elif not today_str or td < today_str:
                peak_since_open = max(peak_since_open, float(r.get("close") or 0.0))
        if today_str and today_str > clean_open and quote_high > 0:
            peak_since_open = max(peak_since_open, quote_high)

    if avg_cost > 0:
        max_pnl_pct = (peak_since_open / avg_cost - 1.0) * 100.0
        if max_pnl_pct >= trailing_trigger_pct:
            trail_stop = max(avg_cost * 1.012, peak_since_open - atr_mult * atr14)
            return round(trail_stop, 3), True
        raw_cost_stop = avg_cost - atr_mult * atr14
        bounded_stop = max(avg_cost * 0.88, min(avg_cost * 0.97, raw_cost_stop))
        return (round(bounded_stop, 3) if bounded_stop > 0 else None), False

    fallback = quote_price - atr_mult * atr14
    return (round(fallback, 3) if fallback > 0 else None), False


class AutomationAlertEngineIntradayMixin:
    async def _run_intraday_alerts_impl(
        self, force: bool, now: datetime | None, include_price_alerts: bool
    ) -> dict[str, Any]:
        cfg = await self.get_config()
        dt_cn = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        dt_utc = dt_cn.astimezone(UTC)
        today_key = dt_cn.strftime("%Y-%m-%d")
        if today_key != self._below_vwap_date:
            self._below_vwap_since.clear()
            self._below_vwap_date = today_key
        if not force and (
            not cfg.get("intraday_alert_enabled")
            or not trading_calendar.is_market_live(dt_cn)
        ):
            return {"skipped": True, "reason": "未开启或当前非盘中交易时段"}

        all_rules = await self._ensure_builtin_alert_rules()
        global_thresh = {r.rule_type: float(r.threshold) for r in all_rules if r.symbol == "*"}
        triggered: list[dict[str, Any]] = []

        async with self._db.read_session() as sess:
            wl_all = (await sess.execute(select(WatchlistItem))).scalars().all()
            pf_all = (await sess.execute(select(PortfolioPosition))).scalars().all()

        wl_rows = [w for w in wl_all if w.alert_above is not None or w.alert_below is not None]
        held_syms = {p.symbol for p in pf_all if p.shares > 0}
        watched_syms = {w.symbol for w in wl_all}

        # 强制演练仍遵守行情时效性；休市时允许有效交易日收盘快照。
        quote_ref = trading_calendar.effective_quote_datetime(dt_cn)
        quote_map, from_frame = await self._get_alert_quotes(held_syms | watched_syms, quote_ref)
        micro_map: dict[str, Any] = {}
        if self._universe is not None and from_frame:
            frame_dt = self._universe.latest_snapshot_frame_time
            if frame_dt is not None and _alert_timestamp_is_fresh(frame_dt, quote_ref, timedelta(seconds=self._runtime_config.current.runtime_profiles.alert_quote_max_age_seconds)):
                micro_map = {
                    s: m for s, m in self._universe.get_microstructure_map().items()
                    if s in from_frame
                }

        if include_price_alerts:
            async with self._price_alert_lock:
                triggered.extend(await self._publish_price_alerts(wl_rows, quote_map, dt_utc))

        # 2. 检测国家队三因子疑似护盘脉冲（综合分 >= 设定阈值）
        try:
            threshold_score = float(cfg.get("intervention_threshold") or 70.0)
            etf_ov = await self._national_etf.get_overview(focus_symbol="510300.SH")
            mon = etf_ov["intervention_monitor"]
            if mon["overall_score"] >= threshold_score:
                payload = NotificationPayload(
                    topic="national.intervention",
                    priority=NotifyPriority.P0,
                    title=f"国家队三因子疑似护盘监测触发 ({mon['overall_score']}分)",
                    summary=mon["summary"],
                    metrics=[
                        MetricItem(label="护盘置信分", value=f"{mon['overall_score']} / 100", trend="warn"),
                        MetricItem(label="监测级别", value=mon["alert_level"], trend="up"),
                    ],
                    markdown_body=f"{mon['summary']}\n\n> {mon['disclaimer']}",
                    tags=["宽基ETF", "疑似护盘"],
                    action_url=f"{self._web_base}/national-etf",
                    action_label="查看国家队与宽基 ETF",
                    dedup_key="national:intervention",
                    cooldown_seconds=1800,
                )
                res = await self._notifier.dispatch(payload)
                triggered.append({"type": "national_intervention", "score": mon["overall_score"], "results": res})
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"三因子护盘监测巡检跳过: {exc}")

        # 3. 持仓股持续跌破可配置的分时 VWAP 偏离阈值。
        vwap_thr = min(0.0, global_thresh.get("holding_below_vwap", -1.5))
        self._below_vwap_since = {
            s: since for s, since in self._below_vwap_since.items()
            if s in held_syms and s in quote_map
        }
        await self._alert_below_vwap(pf_all, quote_map, micro_map, vwap_thr, dt_utc, triggered)

        # 4. 固定止损价优先，其次使用可配置 ATR14 倍数计算追踪止损位。
        atr_mult = max(0.0, global_thresh.get("holding_stop_or_atr", 2.0))
        bars_by_sym: dict[str, Any] = {}
        lake_ref = getattr(self._short_term, "_lake", None)
        if pf_all and lake_ref is not None:
            try:
                bars_by_sym = await asyncio.to_thread(
                    lake_ref.get_daily_bars_batch,
                    [p.symbol for p in pf_all if p.shares > 0], limit_per_symbol=35
                )
            except Exception:  # noqa: BLE001
                bars_by_sym = {}

        today_cn_str = dt_cn.date().isoformat()
        for pos in pf_all:
            if pos.shares <= 0:
                continue
            q = quote_map.get(pos.symbol)
            if not q or q.price <= 0:
                continue

            hard_stop = float(pos.stop_loss) if pos.stop_loss is not None and pos.stop_loss > 0 else None
            atr_stop, atr_is_trailing = _compute_position_atr_stop(
                avg_cost=float(pos.avg_cost or 0.0),
                opened_at=str(getattr(pos, "opened_at", "") or ""),
                quote_price=float(q.price),
                quote_high=float(q.high or 0.0),
                df_bar=bars_by_sym.get(pos.symbol),
                atr_mult=atr_mult,
                today_str=today_cn_str,
            )

            breach_reason = ""
            stop_ref = 0.0
            if hard_stop is not None and q.price <= hard_stop:
                breach_reason = f"跌破硬止损价 ¥{hard_stop:.2f}"
                stop_ref = hard_stop
            elif hard_stop is None and atr_stop is not None and atr_stop > 0 and q.price <= atr_stop:
                mode_txt = "移动止盈保护位" if atr_is_trailing else "成本锚定止损位"
                breach_reason = f"跌破 {atr_mult:g}×ATR14 {mode_txt} ¥{atr_stop:.2f}"
                stop_ref = atr_stop

            if breach_reason and await self._check_and_mark_rule_cooldown(
                symbol=pos.symbol,
                rule_type="holding_stop_or_atr",
                cooldown_minutes=30,
                threshold=stop_ref,
                note=breach_reason,
                now_utc=dt_utc,
            ):
                nm = pos.name or q.name or pos.symbol
                pnl_pct = (
                    round((q.price - pos.avg_cost) / pos.avg_cost * 100.0, 2)
                    if pos.avg_cost > 0
                    else 0.0
                )
                payload = NotificationPayload(
                    topic="portfolio.stop_loss",
                    priority=NotifyPriority.P0,
                    title=f"模拟持仓止损触发：{nm} ({pos.symbol})",
                    summary=f"现价 {q.price:.2f} 已{breach_reason}（持仓浮亏 {pnl_pct:+.2f}%）。",
                    metrics=[
                        MetricItem(label="最新价", value=f"{q.price:.2f}", trend="down"),
                        MetricItem(label="止损红线", value=f"{stop_ref:.2f}", trend="warn"),
                        MetricItem(label="持仓盈亏", value=f"{pnl_pct:+.2f}%", trend="down" if pnl_pct < 0 else "up"),
                    ],
                    markdown_body=(
                        f"- **持仓标的**：{nm}（{pos.symbol}）\n"
                        f"- **纪律信号**：最新价 {q.price:.2f} 已{breach_reason}，请严格审视止损纪律。"
                    ),
                    tags=["模拟持仓", "止损预警"],
                    action_url=f"{self._web_base}/",
                    action_label="查看模拟持仓风控面板",
                )
                res = await self._notifier.dispatch(payload)
                triggered.append(
                    {
                        "type": "holding_stop_or_atr",
                        "symbol": pos.symbol,
                        "reason": breach_reason,
                        "stop_price": stop_ref,
                        "results": res,
                    }
                )

        # 5. 持仓/自选涨停股买一封单 1 分钟内降幅达到可配置阈值（须具备真实五档盘口，且支持个股自定义阈值）。
        for sym in held_syms | watched_syms:
            m = micro_map.get(sym)
            q = quote_map.get(sym)
            if m is None or q is None or q.price <= 0 or not getattr(m, "has_orderbook", True):
                continue
            seal_thr = min(0.0, self._resolve_rule_threshold(all_rules, sym, "limit_up_seal_decay", -50.0))
            up_lim, _ = calc_limit_prices(q.prev_close, sym, q.name)
            is_lu = m.is_at_limit_up or (up_lim > 0 and q.price >= up_lim - 0.004 and q.pct_chg > 0)
            if is_lu and m.seal_delta_1m_pct < 0 and m.seal_delta_1m_pct <= seal_thr:
                if await self._check_and_mark_rule_cooldown(
                    symbol=sym,
                    rule_type="limit_up_seal_decay",
                    cooldown_minutes=30,
                    threshold=seal_thr,
                    note=f"持仓/自选涨停股买一封单 1m 变化 ≤ {seal_thr:+.1f}%",
                    now_utc=dt_utc,
                ):
                    role_txt = "持仓" if sym in held_syms else "自选"
                    payload = NotificationPayload(
                        topic="intraday.seal_decay",
                        priority=NotifyPriority.P0,
                        title=f"防炸撤单急报：{q.name} ({sym}) 买一封单 1m 骤降 {m.seal_delta_1m_pct:.1f}%",
                        summary=f"【{role_txt}涨停股】当前买一封单额 {m.seal_amount / 1e4:.0f} 万（封流比 {m.seal_to_circ_pct:.2f}%），1 分钟骤降 {m.seal_delta_1m_pct:.1f}%，高度警惕炸板！",
                        metrics=[
                            MetricItem(label="1m 封单变化", value=f"{m.seal_delta_1m_pct:.1f}%", trend="down"),
                            MetricItem(label="当前封单额", value=f"{m.seal_amount / 1e4:.0f}万", trend="warn"),
                            MetricItem(label="封流比", value=f"{m.seal_to_circ_pct:.2f}%", trend="warn"),
                        ],
                        markdown_body=f"- **监控标的**：{q.name}（{sym} · {role_txt}）\n- **防炸提示**：买一封单短时剧烈撤单，请第一时间确认排板撤单或分批兑现止盈。",
                        tags=["防炸撤单", role_txt],
                        action_url=f"{self._web_base}/intraday",
                        action_label="打开封单防炸雷达",
                    )
                    res = await self._notifier.dispatch(payload)
                    triggered.append(
                        {
                            "type": "limit_up_seal_decay",
                            "symbol": sym,
                            "seal_delta_1m_pct": m.seal_delta_1m_pct,
                            "results": res,
                        }
                    )

        # 6. OPT-26 规则④：全市场实时炸板率 >= 40% 或 IM 期指年化贴水日内急扩触发系统性风险预警
        await self._alert_market_breadth(global_thresh, dt_cn, dt_utc, triggered)

        # 7. V4 复合结构预警：20 日放量突破 + SuperTrend(10,3) 趋势跌破 + 单日融资骤增
        monitor_syms = list(held_syms | watched_syms)
        await self._alert_technical_breakouts(
            monitor_syms, held_syms, lake_ref, quote_map, global_thresh, dt_utc, triggered
        )

        # 7c. margin_surge：监控池融资单日净买入骤增（最多抽检前 8 只避免外网压力）
        if self._options is not None and monitor_syms:
            margin_thr = max(500.0, global_thresh.get("margin_surge", 5000.0))
            for sym in monitor_syms[:8]:
                try:
                    m_info = await self._options.fetch_stock_margin_history(sym, limit=3)
                    latest_m = m_info.get("latest") if isinstance(m_info, dict) else None
                    if latest_m is None:
                        continue
                    rz_net = float(latest_m.get("rz_net_buy_wan") or 0.0)
                    if rz_net >= margin_thr and await self._check_and_mark_rule_cooldown(
                        symbol=sym,
                        rule_type="margin_surge",
                        cooldown_minutes=180,
                        threshold=margin_thr,
                        note=f"单日融资净买入 +{rz_net:.0f} 万元",
                        now_utc=dt_utc,
                    ):
                        q = quote_map.get(sym)
                        nm = (q.name if q else "") or sym
                        payload = NotificationPayload(
                            topic="capital.margin_surge",
                            priority=NotifyPriority.P1,
                            title=f"杠杆异动：{nm} ({sym}) 融资净买 +{rz_net:.0f} 万",
                            summary=f"最新融资净买入 +{rz_net:.0f} 万元（超过阈值 {margin_thr:.0f} 万），杠杆资金显著加仓，请结合主力净流辨别真加速还是散户接盘。",
                            metrics=[
                                MetricItem(label="融资净买入", value=f"+{rz_net:.0f}万", trend="warn"),
                                MetricItem(label="触发阈值", value=f"{margin_thr:.0f}万", trend="neutral"),
                            ],
                            markdown_body=f"- **两融杠杆监控**：{nm}（{sym}）最新交易日（{latest_m.get('trade_date', '')}）融资净买入 +{rz_net:.0f} 万元。",
                            tags=["融资骤增", "两融杠杆"],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="查看四维资金画像",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "margin_surge", "symbol": sym, "rz_net_buy_wan": rz_net, "results": res})
                except Exception:  # noqa: BLE001
                    continue

        # 8. V4 衍生品极端预警：option_pcr_extreme / qvix_spike / cffex_short_surge
        await self._alert_derivative_extremes(global_thresh, dt_utc, triggered)

        self._last_runs["intraday_alerts"] = dt_cn.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "job": "intraday_alerts",
            "triggered_count": len(triggered),
            "triggered": triggered,
            "quote_unavailable_symbols": sorted((held_syms | watched_syms) - quote_map.keys()),
        }

    async def _alert_below_vwap(
        self,
        pf_all,
        quote_map,
        micro_map: dict[str, Any],
        vwap_thr,
        dt_utc,
        triggered: list[dict[str, Any]],
    ) -> None:
        for pos in pf_all:
            if pos.shares <= 0:
                continue
            q = quote_map.get(pos.symbol)
            if not q or q.price <= 0:
                continue
            m = micro_map.get(pos.symbol)
            if m is not None and m.vwap > 0:
                vwap_val = m.vwap
                dist_v = m.dist_vwap_pct
            else:
                vwap_val = compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high)
                dist_v = round((q.price - vwap_val) / vwap_val * 100.0, 2) if vwap_val > 0 else 0.0

            if dist_v <= vwap_thr:
                since = self._below_vwap_since.get(pos.symbol)
                if since is None:
                    self._below_vwap_since[pos.symbol] = dt_utc
                elif (dt_utc - since) >= timedelta(minutes=10):
                    if await self._check_and_mark_rule_cooldown(
                        symbol=pos.symbol,
                        rule_type="holding_below_vwap",
                        cooldown_minutes=30,
                        threshold=vwap_thr,
                        note=f"持仓有效跌破分时 VWAP {vwap_thr:+.2f}% 持续 >= 10 分钟",
                        now_utc=dt_utc,
                    ):
                        mins = int((dt_utc - since).total_seconds() // 60)
                        nm = pos.name or q.name or pos.symbol
                        payload = NotificationPayload(
                            topic="portfolio.vwap_breach",
                            priority=NotifyPriority.P0,
                            title=f"持仓破均线预警：{nm} ({pos.symbol}) 持续跌破 VWAP {dist_v:.2f}%",
                            summary=f"现价 {q.price:.2f} 已跌破分时均价线 VWAP ({vwap_val:.2f}) 达 {dist_v:.2f}%，持续 {mins} 分钟，警惕弱势阴跌。",
                            metrics=[
                                MetricItem(label="最新价", value=f"{q.price:.2f}", trend="down"),
                                MetricItem(
                                    label="分时 VWAP", value=f"{vwap_val:.2f}", trend="warn"
                                ),
                                MetricItem(
                                    label="偏离 / 持续",
                                    value=f"{dist_v:.2f}% · {mins}m",
                                    trend="down",
                                ),
                            ],
                            markdown_body=(
                                f"- **持仓标的**：{nm}（{pos.symbol}）\n"
                                f"- **动态结构破位**：连续 {mins} 分钟达到 VWAP 偏离阈值 {vwap_thr:+.2f}%，建议评估反抽减仓防守。"
                            ),
                            tags=["持仓守护", "跌破VWAP"],
                            action_url=f"{self._web_base}/intraday",
                            action_label="打开盘中实战策略台",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append(
                            {
                                "type": "holding_below_vwap",
                                "symbol": pos.symbol,
                                "dist_vwap_pct": dist_v,
                                "minutes": mins,
                                "results": res,
                            }
                        )
            else:
                self._below_vwap_since.pop(pos.symbol, None)

    async def _alert_market_breadth(
        self, global_thresh, dt_cn, dt_utc, triggered: list[dict[str, Any]]
    ) -> None:
        try:
            sent_pack = await self._short_term.get_sentiment_and_ladder()
            s_obj = sent_pack.get("sentiment") or {}
            broken_rate = float(s_obj.get("broken_board_rate") or 0.0)
            lu_cnt = int(s_obj.get("limit_up_count") or 0)

            im_ann: float | None = None
            im_shift = 0.0
            if self._macro is not None:
                macro_ov = await self._macro.get_macro_overview()
                im_row = next(
                    (
                        r
                        for r in (macro_ov.get("futures_basis") or [])
                        if r.get("contract") == "IM0"
                    ),
                    None,
                )
                if im_row is not None:
                    im_ann = float(im_row.get("annualized_basis_pct") or 0.0)
                    if self._intraday is not None:
                        gate_res = self._intraday.gate.evaluate(
                            sentiment_score=float(s_obj.get("score") or 50.0),
                            broken_board_rate=broken_rate,
                            limit_down_count=int(s_obj.get("limit_down_count") or 0),
                            up_ratio=float(s_obj.get("up_ratio") or 50.0),
                            median_pct=0.0,
                            yellow_white_diff=0.0,
                            im_basis_annualized_pct=im_ann,
                            now=dt_cn,
                        )
                        im_shift = float(gate_res.get("im_basis_intraday_shift") or 0.0)

            broken_thr = min(100.0, max(0.0, global_thresh.get("market_systemic_risk", 40.0)))
            broken_hit = lu_cnt >= 8 and broken_rate >= broken_thr
            im_hit = im_shift <= -4.0 or (im_ann is not None and im_ann <= -12.0)
            if (broken_hit or im_hit) and await self._check_and_mark_rule_cooldown(
                symbol="*",
                rule_type="market_systemic_risk",
                cooldown_minutes=30,
                threshold=broken_thr,
                note="全市场高炸板率或 IM 期指贴水急扩",
                now_utc=dt_utc,
            ):
                reasons_sys: list[str] = []
                if broken_hit:
                    reasons_sys.append(f"实时炸板率突破 {broken_rate:.1f}%（涨停 {lu_cnt} 家）")
                if im_hit:
                    reasons_sys.append(
                        f"IM 中证1000 期指年化贴水 {im_ann:+.1f}%（日内急扩 {im_shift:+.1f}%）"
                        if im_ann is not None
                        else f"IM 期指贴水日内急扩 {im_shift:+.1f}%"
                    )
                reason_str = "；".join(reasons_sys)
                payload = NotificationPayload(
                    topic="market.regime_risk",
                    priority=NotifyPriority.P1,
                    title=f"系统性盘面退潮预警：{reason_str}",
                    summary=f"情绪阶段【{s_obj.get('stage', '')}】，{reason_str}，严防中高位接力大面与计划外补仓。",
                    metrics=[
                        MetricItem(
                            label="实时炸板率",
                            value=f"{broken_rate:.1f}%",
                            trend="down" if broken_hit else "warn",
                        ),
                        MetricItem(
                            label="IM 年化基差",
                            value=f"{im_ann:+.1f}%" if im_ann is not None else "—",
                            trend="down" if im_hit else "neutral",
                        ),
                        MetricItem(
                            label="情绪综合分", value=f"{s_obj.get('score', 0)}", trend="warn"
                        ),
                    ],
                    markdown_body=f"- **风险提示**：{reason_str}，建议严格收缩开新仓，遵守【{s_obj.get('position_advice', '轻仓防守')}】纪律。",
                    tags=["市场风控", "系统性预警"],
                    action_url=f"{self._web_base}/intraday",
                    action_label="查看盘中红绿灯总闸门",
                )
                res = await self._notifier.dispatch(payload)
                triggered.append(
                    {
                        "type": "market_systemic_risk",
                        "broken_board_rate": broken_rate,
                        "im_basis_annualized_pct": im_ann,
                        "im_shift": im_shift,
                        "results": res,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"盘中系统性风控巡检跳过: {exc}")

    async def _alert_technical_breakouts(
        self,
        monitor_syms,
        held_syms,
        lake_ref,
        quote_map,
        global_thresh,
        dt_utc,
        triggered: list[dict[str, Any]],
    ) -> None:
        if monitor_syms and lake_ref is not None:
            try:
                ext_bars = await asyncio.to_thread(
                    lake_ref.get_daily_bars_batch, monitor_syms, limit_per_symbol=40
                )
            except Exception:  # noqa: BLE001
                ext_bars = {}

            vol_ratio_thr = max(1.0, global_thresh.get("breakout_20d", 1.5))
            for sym in monitor_syms:
                q = quote_map.get(sym)
                df_b = ext_bars.get(sym)
                if q is None or q.price <= 0 or df_b is None or df_b.is_empty() or len(df_b) < 22:
                    continue
                h_arr = np.asarray([float(x) for x in df_b["high"].to_list()], dtype=np.float64)
                l_arr = np.asarray([float(x) for x in df_b["low"].to_list()], dtype=np.float64)
                c_arr = np.asarray([float(x) for x in df_b["close"].to_list()], dtype=np.float64)
                v_arr = np.asarray([float(x) for x in df_b["volume"].to_list()], dtype=np.float64)
                nm = q.name or sym
                role_txt = "持仓" if sym in held_syms else "自选"

                # 7a. breakout_20d：现价站上前 20 日最高价且量比达标
                prev_h20 = (
                    float(np.max(h_arr[-21:-1])) if len(h_arr) >= 21 else float(np.max(h_arr[:-1]))
                )
                avg_v5 = float(np.mean(v_arr[-6:-1])) if len(v_arr) >= 6 else float(np.mean(v_arr))
                live_vr = float(q.volume_ratio or 0.0)
                if live_vr <= 0 and avg_v5 > 0 and q.volume > 0:
                    live_vr = q.volume / avg_v5
                if prev_h20 > 0 and q.price > prev_h20 * 1.002 and live_vr >= vol_ratio_thr:
                    if await self._check_and_mark_rule_cooldown(
                        symbol=sym,
                        rule_type="breakout_20d",
                        cooldown_minutes=60,
                        threshold=vol_ratio_thr,
                        note=f"放量突破20日新高 ¥{prev_h20:.2f}",
                        now_utc=dt_utc,
                    ):
                        payload = NotificationPayload(
                            topic="structure.breakout_20d",
                            priority=NotifyPriority.P1,
                            title=f"放量突破20日新高：{nm} ({sym})",
                            summary=f"【{role_txt}】现价 ¥{q.price:.2f}（{q.pct_chg:+.2f}%）突破前20日高点 ¥{prev_h20:.2f}，量比 {live_vr:.2f}x。",
                            metrics=[
                                MetricItem(label="最新价", value=f"¥{q.price:.2f}", trend="up"),
                                MetricItem(
                                    label="20日高点", value=f"¥{prev_h20:.2f}", trend="neutral"
                                ),
                                MetricItem(label="实时量比", value=f"{live_vr:.2f}x", trend="up"),
                            ],
                            markdown_body=f"- **形态触发**：{nm}（{sym}）放量上穿 20 日箱体压力 ¥{prev_h20:.2f}，可结合买前风控体检评估右击质量。",
                            tags=["结构突破", "20日新高", role_txt],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="打开个股作战台",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append(
                            {
                                "type": "breakout_20d",
                                "symbol": sym,
                                "price": q.price,
                                "results": res,
                            }
                        )

                # 7b. supertrend_break：昨日处于 SuperTrend 多头且现价跌破 SuperTrend(10,3) 生命线
                try:
                    st_line, st_dir = TechnicalEngine._calc_supertrend(
                        h_arr, l_arr, c_arr, period=10, mult=3.0
                    )
                    last_st = st_line[-1]
                    prev_dir = st_dir[-2] if len(st_dir) >= 2 else st_dir[-1]
                    if (
                        last_st is not None
                        and not np.isnan(last_st)
                        and prev_dir == 1
                        and q.price < float(last_st) * 0.998
                    ):
                        if await self._check_and_mark_rule_cooldown(
                            symbol=sym,
                            rule_type="supertrend_break",
                            cooldown_minutes=60,
                            threshold=float(last_st),
                            note=f"跌破 SuperTrend(10,3) 趋势线 ¥{float(last_st):.2f}",
                            now_utc=dt_utc,
                        ):
                            payload = NotificationPayload(
                                topic="structure.supertrend_break",
                                priority=NotifyPriority.P0
                                if sym in held_syms
                                else NotifyPriority.P1,
                                title=f"趋势破位预警：{nm} ({sym}) 跌破 SuperTrend",
                                summary=f"【{role_txt}】现价 ¥{q.price:.2f} 已有效跌破 SuperTrend(10,3) 趋势生命线 ¥{float(last_st):.2f}，上升趋势结构遭破坏。",
                                metrics=[
                                    MetricItem(
                                        label="最新价", value=f"¥{q.price:.2f}", trend="down"
                                    ),
                                    MetricItem(
                                        label="SuperTrend 线",
                                        value=f"¥{float(last_st):.2f}",
                                        trend="warn",
                                    ),
                                    MetricItem(
                                        label="涨跌幅", value=f"{q.pct_chg:+.2f}%", trend="down"
                                    ),
                                ],
                                markdown_body=f"- **趋势防守**：{nm}（{sym}）跌破动态 ATR 趋势下轨 ¥{float(last_st):.2f}，建议持仓严格对照止损/减仓纪律执行。",
                                tags=["趋势破位", "SuperTrend", role_txt],
                                action_url=f"{self._web_base}/technical/{sym}",
                                action_label="查看个股 SuperTrend",
                            )
                            res = await self._notifier.dispatch(payload)
                            triggered.append(
                                {
                                    "type": "supertrend_break",
                                    "symbol": sym,
                                    "supertrend": round(float(last_st), 3),
                                    "results": res,
                                }
                            )
                except Exception:  # noqa: BLE001
                    pass

    async def _alert_derivative_extremes(
        self, global_thresh, dt_utc, triggered: list[dict[str, Any]]
    ) -> None:
        if self._options is not None:
            try:
                pulse = await self._options.get_intraday_derivatives_pulse()
                oi_pcr = pulse.get("oi_pcr")
                pcr_hi = max(70.0, global_thresh.get("option_pcr_extreme", 95.0))
                if oi_pcr is not None and (float(oi_pcr) >= pcr_hi or float(oi_pcr) <= 55.0):
                    if await self._check_and_mark_rule_cooldown(
                        symbol="*",
                        rule_type="option_pcr_extreme",
                        cooldown_minutes=90,
                        threshold=float(oi_pcr),
                        note=f"期权持仓 PCR 触及极值 {float(oi_pcr):.1f}%",
                        now_utc=dt_utc,
                    ):
                        is_panic = float(oi_pcr) >= pcr_hi
                        payload = NotificationPayload(
                            topic="derivatives.option_pcr_extreme",
                            priority=NotifyPriority.P1,
                            title=f"期权情绪极值：持仓 PCR = {float(oi_pcr):.1f}%（{'极度恐慌/左侧窗口' if is_panic else '极度亢奋/防冲高回落'}）",
                            summary=f"全市场 ETF 期权加权持仓 PCR 达 {float(oi_pcr):.1f}%，已触及极端阈值（>={pcr_hi:.0f}% 或 <=55%）。",
                            metrics=[
                                MetricItem(
                                    label="加权持仓 PCR",
                                    value=f"{float(oi_pcr):.1f}%",
                                    trend="down" if is_panic else "warn",
                                ),
                                MetricItem(
                                    label="净 Gamma(GEX)",
                                    value=f"{pulse.get('net_gex_yi', '—')}亿",
                                    trend="neutral",
                                ),
                            ],
                            markdown_body="- **期权情绪含义**：高 PCR 反映认沽对冲极度拥挤（往往临近恐慌出清）；低 PCR 反映认购极度亢奋（严防追高回落）。",
                            tags=["期权极值", "PCR"],
                            action_url=f"{self._web_base}/options",
                            action_label="打开期权与机构多空",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append(
                            {"type": "option_pcr_extreme", "oi_pcr": oi_pcr, "results": res}
                        )

                qvix_chg = pulse.get("qvix_chg_pct")
                qvix_thr = max(3.0, global_thresh.get("qvix_spike", 10.0))
                if qvix_chg is not None and float(qvix_chg) >= qvix_thr:
                    if await self._check_and_mark_rule_cooldown(
                        symbol="*",
                        rule_type="qvix_spike",
                        cooldown_minutes=90,
                        threshold=qvix_thr,
                        note=f"QVIX 恐慌指数飙升 +{float(qvix_chg):.1f}%",
                        now_utc=dt_utc,
                    ):
                        payload = NotificationPayload(
                            topic="derivatives.qvix_spike",
                            priority=NotifyPriority.P1,
                            title=f"波动率飙升预警：510300 QVIX 单日暴涨 +{float(qvix_chg):.1f}%",
                            summary=f"510300 期权隐含波动率 QVIX 最新 {pulse.get('qvix_value', '—')}（日变化 +{float(qvix_chg):.1f}%），市场尾部风险定价陡升。",
                            metrics=[
                                MetricItem(
                                    label="QVIX 最新",
                                    value=f"{pulse.get('qvix_value', '—')}",
                                    trend="warn",
                                ),
                                MetricItem(
                                    label="单日涨幅", value=f"+{float(qvix_chg):.1f}%", trend="down"
                                ),
                            ],
                            markdown_body="- **风控提示**：波动率急剧扩张时，日内剧烈宽幅洗盘概率大增，请勿盲目加杠杆追高。",
                            tags=["波动率预警", "QVIX"],
                            action_url=f"{self._web_base}/options",
                            action_label="查看 QVIX 波动率",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append(
                            {"type": "qvix_spike", "qvix_chg_pct": qvix_chg, "results": res}
                        )

                im_chg = pulse.get("cffex_im_net_chg")
                if_chg = pulse.get("cffex_if_net_chg")
                worst_chg = min(
                    [float(x) for x in (im_chg, if_chg) if x is not None],
                    default=0.0,
                )
                cffex_thr = max(500.0, global_thresh.get("cffex_short_surge", 3000.0))
                if worst_chg <= -cffex_thr:
                    if await self._check_and_mark_rule_cooldown(
                        symbol="*",
                        rule_type="cffex_short_surge",
                        cooldown_minutes=120,
                        threshold=cffex_thr,
                        note=f"中金所前20机构净单骤变 {worst_chg:+.0f} 手",
                        now_utc=dt_utc,
                    ):
                        prod = (
                            "IM(中证1000)"
                            if (im_chg is not None and float(im_chg) == worst_chg)
                            else "IF(沪深300)"
                        )
                        payload = NotificationPayload(
                            topic="derivatives.cffex_short_surge",
                            priority=NotifyPriority.P1,
                            title=f"中金所机构大幅加空：{prod} 前20席位单日 {worst_chg:+.0f} 手",
                            summary=f"中金所 {prod} 前 20 机构席位单日净多空变动 {worst_chg:+.0f} 手（超阈值 {cffex_thr:.0f} 手），机构对冲压制增强。",
                            metrics=[
                                MetricItem(label="触发品种", value=prod, trend="warn"),
                                MetricItem(
                                    label="净单变动", value=f"{worst_chg:+.0f}手", trend="down"
                                ),
                            ],
                            markdown_body="- **对冲信号**：机构在股指期货端密集增加空头对冲头寸，请防范次日指数冲高回落与中小盘抽血。",
                            tags=["中金所机构", "净空骤增"],
                            action_url=f"{self._web_base}/options",
                            action_label="查看中金所机构多空",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append(
                            {"type": "cffex_short_surge", "net_chg": worst_chg, "results": res}
                        )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"衍生品极端预警巡检跳过: {exc}")
