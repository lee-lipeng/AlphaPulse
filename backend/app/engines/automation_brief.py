from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np

else:
    np = lazy_module("numpy")
from app.engines.technical import TechnicalEngine
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.storage.models import PortfolioPosition, WatchlistItem


class AutomationAlertEngineBriefMixin:
    async def run_personal_brief(self, push: bool = True, force: bool = True) -> dict[str, Any]:
        """生成（并可选推送）个人专属自选+持仓盘前/盘后战术作战简报。"""
        cfg = await self.get_config()
        if not force and (not cfg.get("personal_brief_enabled", True) or not trading_calendar.is_trading_day()):
            return {"skipped": True, "reason": "未开启或非交易日"}

        dt_cn = datetime.now(CN_TZ)
        async with self._db.read_session() as sess:
            pf_rows = (await sess.execute(select(PortfolioPosition).order_by(PortfolioPosition.id.asc()))).scalars().all()
            wl_rows = (await sess.execute(select(WatchlistItem).order_by(WatchlistItem.id.asc()))).scalars().all()

        held = [p for p in pf_rows if p.shares > 0]
        watched = [w for w in wl_rows if w.symbol not in {p.symbol for p in held}]
        all_syms = [p.symbol for p in held] + [w.symbol for w in watched]

        quote_map: dict[str, Any] = {}
        if all_syms:
            if self._universe is not None:
                quote_map.update(self._universe.get_latest_quotes_map())
            missing = [s for s in all_syms if s not in quote_map]
            if missing:
                try:
                    fetched, _ = await self._router.fetch_spot_quotes(missing[:30])
                    for q in fetched:
                        quote_map[q.symbol] = q
                except Exception:  # noqa: BLE001
                    pass

        # 市场五维共振温度
        resonance: dict[str, Any] = {}
        if self._macro is not None:
            try:
                resonance = await self._macro.get_five_dim_cycle_resonance(options_engine=self._options)
            except Exception:  # noqa: BLE001
                resonance = {}

        # 读取日线计算 SuperTrend 与 20 日高低位
        lake_ref = getattr(self._short_term, "_lake", None)
        bars_map: dict[str, Any] = {}
        if all_syms and lake_ref is not None:
            try:
                bars_map = lake_ref.get_daily_bars_batch(all_syms[:30], limit_per_symbol=35)
            except Exception:  # noqa: BLE001
                bars_map = {}

        def _struct_levels(sym: str, fallback_px: float) -> dict[str, Any]:
            df_b = bars_map.get(sym)
            if df_b is None or df_b.is_empty() or len(df_b) < 12:
                return {"supertrend": None, "supertrend_dir": None, "high_20d": None, "low_20d": None}
            h = np.asarray([float(x) for x in df_b["high"].to_list()], dtype=np.float64)
            lo = np.asarray([float(x) for x in df_b["low"].to_list()], dtype=np.float64)
            c = np.asarray([float(x) for x in df_b["close"].to_list()], dtype=np.float64)
            st_line, st_dir = TechnicalEngine._calc_supertrend(h, lo, c, 10, 3.0)
            st_val = round(float(st_line[-1]), 3) if not np.isnan(st_line[-1]) else None
            return {
                "supertrend": st_val,
                "supertrend_dir": int(st_dir[-1]),
                "high_20d": round(float(np.max(h[-20:])), 3),
                "low_20d": round(float(np.min(lo[-20:])), 3),
            }

        # 1. 持仓诊断摘要
        holdings_brief: list[dict[str, Any]] = []
        risk_warnings: list[str] = []
        for p in held:
            q = quote_map.get(p.symbol)
            px = float(q.price) if q and q.price > 0 else float(p.avg_cost)
            pct = float(q.pct_chg) if q else 0.0
            pnl_pct = round((px - p.avg_cost) / p.avg_cost * 100.0, 2) if p.avg_cost > 0 else 0.0
            lv = _struct_levels(p.symbol, px)
            action = "持有观察"
            if p.stop_loss and px <= p.stop_loss:
                action = "触发硬止损红线"
                risk_warnings.append(f"持仓 {p.name or p.symbol} 现价 ¥{px:.2f} 已跌破止损线 ¥{p.stop_loss:.2f}")
            elif lv["supertrend"] and lv["supertrend_dir"] == -1:
                action = "SuperTrend 空头防守"
                risk_warnings.append(f"持仓 {p.name or p.symbol} 位于 SuperTrend(¥{lv['supertrend']:.2f}) 下方")
            elif p.target_price and px >= p.target_price:
                action = "已达目标位·分批止盈"
            holdings_brief.append(
                {
                    "symbol": p.symbol,
                    "name": p.name or (q.name if q else p.symbol),
                    "price": round(px, 3),
                    "pct_chg": round(pct, 2),
                    "avg_cost": round(float(p.avg_cost), 3),
                    "pnl_pct": pnl_pct,
                    "stop_loss": p.stop_loss,
                    "target_price": p.target_price,
                    "supertrend": lv["supertrend"],
                    "action": action,
                }
            )

        # 2. 自选关注摘要（最多 10 只）
        watchlist_brief: list[dict[str, Any]] = []
        for w in watched[:10]:
            q = quote_map.get(w.symbol)
            px = float(q.price) if q and q.price > 0 else 0.0
            pct = float(q.pct_chg) if q else 0.0
            lv = _struct_levels(w.symbol, px)
            hint = "区间震荡"
            if lv["high_20d"] and px > 0 and px >= lv["high_20d"] * 0.985:
                hint = f"逼近/突破20日高点(¥{lv['high_20d']:.2f})"
            elif lv["supertrend"] and lv["supertrend_dir"] == 1:
                hint = f"多头趋势(支撑 ¥{lv['supertrend']:.2f})"
            elif lv["supertrend"] and lv["supertrend_dir"] == -1:
                hint = f"空头压制(阻力 ¥{lv['supertrend']:.2f})"
            watchlist_brief.append(
                {
                    "symbol": w.symbol,
                    "name": w.name or (q.name if q else w.symbol),
                    "price": round(px, 3),
                    "pct_chg": round(pct, 2),
                    "high_20d": lv["high_20d"],
                    "supertrend": lv["supertrend"],
                    "hint": hint,
                }
            )

        temp_score = resonance.get("temperature_score")
        regime_label = resonance.get("regime_label") or "震荡轮动期"
        pos_advice = resonance.get("position_advice") or "按计划控制仓位"

        md_lines = [
            f"### 个人专属战术简报（{dt_cn.strftime('%Y-%m-%d %H:%M')}）",
            f"- **大盘五维周期温度**：{temp_score if temp_score is not None else '—'} / 100（{regime_label}）· 仓位纪律：{pos_advice}",
        ]
        if risk_warnings:
            md_lines.append("- **优先风控警示**：")
            for rw in risk_warnings[:5]:
                md_lines.append(f"  - ⚠️ {rw}")
        if holdings_brief:
            md_lines.append(f"- **模拟持仓跟踪（{len(holdings_brief)} 只）**：")
            for h_item in holdings_brief[:8]:
                md_lines.append(
                    f"  - **{h_item['name']}**（{h_item['symbol']}）：现价 ¥{h_item['price']:.2f}，"
                    f"浮盈 {h_item['pnl_pct']:+.2f}%，SuperTrend ¥{h_item['supertrend'] or '—'} → **{h_item['action']}**"
                )
        else:
            md_lines.append("- **模拟持仓跟踪**：当前空仓（可在「每日复盘」或「市场全景」录入持仓）。")
        if watchlist_brief:
            md_lines.append(f"- **核心自选锚点（{len(watchlist_brief)} 只）**：")
            for w_item in watchlist_brief[:6]:
                md_lines.append(
                    f"  - {w_item['name']}（{w_item['symbol']}）：¥{w_item['price']:.2f}（{w_item['pct_chg']:+.2f}%）· {w_item['hint']}"
                )

        markdown_body = "\n".join(md_lines)
        push_results: list[dict[str, Any]] = []
        if push:
            payload = NotificationPayload(
                topic="personal.tactical_brief",
                priority=NotifyPriority.P1,
                title=f"个人专属战术简报 · 周期温度 {temp_score if temp_score is not None else '—'} ({regime_label})",
                summary=f"持仓 {len(holdings_brief)} 只、自选 {len(watchlist_brief)} 只、风控警示 {len(risk_warnings)} 条；仓位纪律：{pos_advice}",
                metrics=[
                    MetricItem(
                        label="五维周期温度",
                        value=f"{temp_score if temp_score is not None else '—'} / 100",
                        trend="up" if (temp_score or 50) <= 35 else ("down" if (temp_score or 50) >= 75 else "neutral"),
                    ),
                    MetricItem(label="持仓 / 自选", value=f"{len(holdings_brief)} / {len(watchlist_brief)}", trend="neutral"),
                    MetricItem(label="风控警示", value=f"{len(risk_warnings)} 条", trend="warn" if risk_warnings else "up"),
                ],
                markdown_body=markdown_body,
                tags=["专属简报", regime_label],
                action_url=f"{self._web_base}/review",
                action_label="打开每日复盘与持仓诊断",
            )
            push_results = await self._notifier.dispatch(payload)
            self._last_runs["personal_brief"] = dt_cn.strftime("%Y-%m-%d %H:%M:%S")

        return {
            "job": "personal_brief",
            "as_of": dt_cn.strftime("%Y-%m-%d %H:%M:%S"),
            "market_tone": {
                "temperature_score": temp_score,
                "regime_label": regime_label,
                "position_advice": pos_advice,
                "resonance_alerts": resonance.get("resonance_alerts") or [],
            },
            "holdings_brief": holdings_brief,
            "watchlist_brief": watchlist_brief,
            "risk_warnings": risk_warnings,
            "markdown_body": markdown_body,
            "pushed": push,
            "results": push_results,
        }

    async def run_auction_tick_capture(self, phase: str) -> dict[str, Any]:
        """后台三时点自动定格全市场集合竞价快照（09:19:50 / 09:20:08 / 09:25:05, FIX-01）。"""
        if not trading_calendar.is_trading_day():
            return {"skipped": True, "phase": phase, "reason": "非交易日"}
        res = await self._short_term.capture_auction_phase(phase)
        self._last_runs[f"auction_tick_{phase}"] = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        return res

    async def run_daily_review_push(self, force: bool = False) -> dict[str, Any]:
        """15:35 盘后自动推送每日复盘摘要卡片。"""
        cfg = await self.get_config()
        if not force and (not cfg.get("daily_review_enabled") or not trading_calendar.is_trading_day()):
            return {"skipped": True, "reason": "未开启或非交易日"}
        results = await self._short_term.push_review_notification(self._web_base)
        self._last_runs["daily_review"] = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        return {"job": "daily_review", "results": results}

    async def run_global_macro_black_swan_alerts(
        self,
        *,
        push: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """执行 6 项全球宏观黑天鹅红线巡检并按规则冷却去重推送至社交渠道（topic: `macro.black_swan`）。"""
        now_cn = datetime.now(CN_TZ)
        if self._global_macro is None:
            return {"job": "global_macro_black_swan", "skipped": True, "reason": "GlobalMacroEngine 未装配", "alerts": []}

        cfg = await self.get_config()
        if not force and push and not cfg.get("macro_black_swan_enabled", True):
            return {"job": "global_macro_black_swan", "skipped": True, "reason": "全局宏观黑天鹅推送已关闭", "alerts": []}

        ov = await self._global_macro.get_overview(include_live_anchors=True, auto_bootstrap=False)
        alerts: list[dict[str, Any]] = list(ov.get("black_swan_alerts") or [])
        # P1：叠加六层跨市场共振与事件护栏复合预警
        if self._fusion is not None:
            try:
                cl_res = await self._fusion.get_cross_layer_resonance()
                for c_al in self._fusion.evaluate_cross_layer_alerts(cl_res):
                    alerts.append(
                        {
                            "rule_type": c_al["rule_type"],
                            "severity": "P0" if c_al.get("severity") == "high" else "P1",
                            "title": c_al["title"],
                            "metric": cl_res.get("regime_label", "跨层共振"),
                            "threshold": "多维跨层复合红线",
                            "impact": f"{c_al.get('detail', '')} {c_al.get('action', '')}".strip(),
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"跨层复合预警评估降级: {exc}")
        rules = await self._ensure_builtin_alert_rules()
        rule_by_type = {r.rule_type: r for r in rules if r.symbol == "GLOBAL"}

        dispatched: list[dict[str, Any]] = []
        for item in alerts:
            rtype = str(item.get("rule_type") or "")
            rule_obj = rule_by_type.get(rtype)
            if rule_obj is not None and not rule_obj.enabled and not force:
                continue
            if not push:
                continue
            if rule_obj is not None and not force:
                can_fire = await self._check_and_mark_rule_cooldown(
                    symbol="GLOBAL",
                    rule_type=rtype,
                    cooldown_minutes=int(rule_obj.cooldown_minutes or 360),
                    threshold=float(rule_obj.threshold or 0.0),
                    note=str(rule_obj.note or ""),
                )
                if not can_fire:
                    continue
            priority = NotifyPriority.P0 if item.get("severity") == "P0" else NotifyPriority.P1
            payload = NotificationPayload(
                topic="macro.black_swan",
                priority=priority,
                title=f"🌍 全球宏观黑天鹅预警：{item['title']}",
                summary=f"{item['metric']}（红线：{item['threshold']}）",
                metrics=[
                    MetricItem(label="风险指标", value=str(item["metric"]), trend="down"),
                    MetricItem(label="风控红线", value=str(item["threshold"]), trend="warn"),
                    MetricItem(
                        label="全球风险温度",
                        value=f"{(ov.get('banner') or {}).get('risk_temperature', '-')}/100",
                        trend="down",
                    ),
                ],
                markdown_body=(
                    f"**触发指标**：{item['metric']}\n\n"
                    f"**风控红线**：{item['threshold']}\n\n"
                    f"**跨市场影响与应对**：{item['impact']}\n\n"
                    f"**当前宏观总定调**：{(ov.get('banner') or {}).get('cio_headline', '')}"
                ),
                tags=["全球宏观", "黑天鹅预警", str(item.get("severity") or "P1")],
                action_url=f"{self._web_base}/global-macro",
                action_label="打开全球宏观分析驾驶舱",
            )
            res = await self._notifier.dispatch(payload)
            dispatched.append({"rule_type": rtype, "title": item["title"], "channels": res})

        self._last_runs["global_macro_black_swan"] = now_cn.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "job": "global_macro_black_swan",
            "as_of": now_cn.strftime("%Y-%m-%d %H:%M:%S"),
            "alert_count": len(alerts),
            "alerts": alerts,
            "pushed_count": len(dispatched),
            "dispatched": dispatched,
        }
