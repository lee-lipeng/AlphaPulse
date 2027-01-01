from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_bindings import typed_policy
from app.core.policy_models import AlertThresholdPolicy
from app.core.symbol import calc_limit_prices
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.storage.models import PortfolioPosition, WatchlistItem

from .automation_common import evaluate_composite_and_rule


class AutomationAlertEngineMicroMixin:
    async def run_fast_micro_alerts(self, now: datetime | None = None) -> dict[str, Any]:
        """10 秒级零额外外网请求微观预警：实时捕获炸板瞬间、回封、封单骤降、跌停/撬板、3m 火箭跳水、持仓硬止损与止盈目标位。"""
        dt_cn = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if self._micro_alert_lock.locked() or not trading_calendar.is_market_live(dt_cn):
            return {"skipped": True}
        async with self._micro_alert_lock:
            if not (await self.get_config()).get("intraday_alert_enabled"):
                return {"skipped": True}
            today_key = dt_cn.strftime("%Y-%m-%d")
            if today_key != self._prev_lu_date:
                self._prev_lu_state.clear()
                self._prev_lu_date = today_key

            observations = []
            policy = self._policy.get_policy("automation.alert_thresholds") if self._policy else None
            min_turnover = typed_policy(policy, AlertThresholdPolicy).min_turnover_yuan
            all_rules = await self._ensure_builtin_alert_rules()
            dt_utc = dt_cn.astimezone(UTC)
            async with self._db.read_session() as sess:
                wl_all = (await sess.execute(select(WatchlistItem))).scalars().all()
                pf_all = (await sess.execute(select(PortfolioPosition))).scalars().all()

            held_syms = {p.symbol for p in pf_all if p.shares > 0}
            watched_syms = {w.symbol for w in wl_all}
            composite_rules = [
                r
                for r in all_rules
                if r.enabled and str(r.rule_type or "").startswith("composite_and:")
            ]
            composite_syms = {
                r.symbol for r in composite_rules if r.symbol not in ("*", "MARKET", "GLOBAL")
            }
            focus_syms = held_syms | watched_syms | composite_syms
            if not focus_syms:
                return {"triggered_count": 0, "triggered": []}

            quote_map = self._universe.get_latest_quotes_map() if self._universe is not None else {}
            micro_map = self._universe.get_microstructure_map() if self._universe is not None else {}
            triggered: list[dict[str, Any]] = []

            # 1) 持仓硬止损 & 止盈目标位极速触发（不等待 60s 慢循环）
            await self._check_micro_position_limits(dt_utc, pf_all, quote_map, triggered)

            # 2) 炸板瞬间、回封、封单骤降、跌停/撬板、3m 火箭/跳水
            for sym in focus_syms:
                q = quote_map.get(sym)
                m = micro_map.get(sym)
                if not q or q.price <= 0:
                    continue
                up_lim, dn_lim = calc_limit_prices(q.prev_close, sym, q.name)
                eps = 0.004
                is_lu = bool(m.is_at_limit_up) if m is not None else (up_lim > 0 and q.price >= up_lim - eps and q.pct_chg > 0)
                is_ld = dn_lim > 0 and q.price <= dn_lim + eps and q.pct_chg < 0
                prev_st = self._prev_lu_state.get(sym, "normal")
                role_txt = "持仓" if sym in held_syms else "自选"

                # 炸板瞬间：上一帧封死涨停，当前已开板（价格跌离涨停 > 0.4% 或出现有效卖一）
                if prev_st == "sealed" and not is_lu and up_lim > 0:
                    self._prev_lu_state[sym] = "broken"
                    if await self._check_and_mark_rule_cooldown(
                        symbol=sym,
                        rule_type="limit_up_broken",
                        cooldown_minutes=10,
                        threshold=0.4,
                        note="涨停瞬间炸板开板",
                        now_utc=dt_utc,
                    ):
                        payload = NotificationPayload(
                            topic="intraday.limit_up_broken",
                            priority=NotifyPriority.P0,
                            title=f"炸板警报：{q.name} ({sym}) 开板！现价 {q.price:.2f} ({q.pct_chg:+.2f}%)",
                            summary=f"【{role_txt}】涨停板已被砸开，请立即核查分时承接与板块龙头动向，果断决断去留。",
                            metrics=[
                                MetricItem(label="最新价", value=f"{q.price:.2f}", trend="down"),
                                MetricItem(label="涨幅", value=f"{q.pct_chg:+.2f}%", trend="warn"),
                            ],
                            markdown_body=f"- **标的**：{q.name} ({sym} · {role_txt})\n- **事件**：涨停板瞬间炸板，现价 {q.price:.2f}",
                            tags=["炸板预警", role_txt],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="立即打开分时图",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "limit_up_broken", "symbol": sym, "results": res})
                elif prev_st == "broken" and is_lu:
                    self._prev_lu_state[sym] = "sealed"
                    if await self._check_and_mark_rule_cooldown(
                        symbol=sym,
                        rule_type="limit_up_reseal",
                        cooldown_minutes=15,
                        threshold=0.0,
                        note="炸板强势回封涨停",
                        now_utc=dt_utc,
                    ):
                        seal_txt = f"{m.seal_amount / 1e4:.0f}万" if (m and m.seal_amount > 0) else "—"
                        payload = NotificationPayload(
                            topic="intraday.limit_up_reseal",
                            priority=NotifyPriority.P1,
                            title=f"回封涨停：{q.name} ({sym}) 强势回封（封单 {seal_txt}）",
                            summary=f"【{role_txt}】炸板换手后重新封死涨停，留意封单稳定性与板块共振。",
                            metrics=[
                                MetricItem(label="涨停价", value=f"{q.price:.2f}", trend="up"),
                                MetricItem(label="封单额", value=seal_txt, trend="up"),
                            ],
                            markdown_body=f"- **标的**：{q.name} ({sym} · {role_txt})\n- **事件**：开板后重新回封涨停",
                            tags=["回封预警", role_txt],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="查看回封封单",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "limit_up_reseal", "symbol": sym, "results": res})
                elif is_lu:
                    self._prev_lu_state[sym] = "sealed"
                elif is_ld:
                    if prev_st != "limit_down":
                        self._prev_lu_state[sym] = "limit_down"
                        if await self._check_and_mark_rule_cooldown(
                            symbol=sym, rule_type="limit_down_or_open", cooldown_minutes=15,
                            threshold=0.0, note="触及跌停核按钮", now_utc=dt_utc,
                        ):
                            payload = NotificationPayload(
                                topic="intraday.limit_down",
                                priority=NotifyPriority.P0,
                                title=f"跌停警报：{q.name} ({sym}) 封跌停 {q.price:.2f}",
                                summary=f"【{role_txt}】标的已触及跌停板（{q.pct_chg:+.2f}%），警惕板块负反馈传染。",
                                metrics=[MetricItem(label="最新价", value=f"{q.price:.2f}", trend="down")],
                                markdown_body=f"- **标的**：{q.name} ({sym})\n- **状态**：触及跌停",
                                tags=["跌停核按钮", role_txt],
                                action_url=f"{self._web_base}/technical/{sym}",
                                action_label="查看盘口",
                            )
                            res = await self._notifier.dispatch(payload)
                            triggered.append({"type": "limit_down_or_open", "symbol": sym, "results": res})
                elif prev_st == "limit_down" and not is_ld:
                    self._prev_lu_state[sym] = "normal"
                    if await self._check_and_mark_rule_cooldown(
                        symbol=sym, rule_type="limit_down_or_open", cooldown_minutes=15,
                        threshold=0.0, note="跌停撬板异动", now_utc=dt_utc,
                    ):
                        payload = NotificationPayload(
                            topic="intraday.limit_down_open",
                            priority=NotifyPriority.P1,
                            title=f"跌停撬板：{q.name} ({sym}) 打开跌停 ({q.pct_chg:+.2f}%)",
                            summary=f"【{role_txt}】跌停板已撬开，关注承接量能与反核意愿。",
                            metrics=[MetricItem(label="最新价", value=f"{q.price:.2f}", trend="warn")],
                            markdown_body=f"- **标的**：{q.name} ({sym})\n- **状态**：跌停撬板",
                            tags=["跌停撬板", role_txt],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="查看分时",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "limit_down_or_open", "symbol": sym, "results": res})

                # 3m 火箭发射 / 高台跳水微观异动
                if m is not None:
                    surge_thr = abs(self._resolve_rule_threshold(all_rules, sym, "intraday_surge_or_dive", 3.2))
                    if abs(m.ret_3m) >= surge_thr and q.amount >= 5e6 and now is None:
                        observations.append((sym, "surge" if m.ret_3m > 0 else "dive",
                                             {"amount": q.amount, "return_3m": m.ret_3m}))
                    if abs(m.ret_3m) >= surge_thr and q.amount >= min_turnover:
                        direction_lbl = "火箭发射" if m.ret_3m > 0 else "高台跳水"
                        if await self._check_and_mark_rule_cooldown(
                            symbol=sym,
                            rule_type="intraday_surge_or_dive",
                            cooldown_minutes=15,
                            threshold=surge_thr,
                            note=f"3m {direction_lbl} {m.ret_3m:+.2f}%",
                            now_utc=dt_utc,
                        ):
                            payload = NotificationPayload(
                                topic="intraday.surge_or_dive",
                                priority=NotifyPriority.P1 if m.ret_3m > 0 else NotifyPriority.P0,
                                title=f"{direction_lbl}：{q.name} ({sym}) 3分钟 {m.ret_3m:+.2f}%",
                                summary=f"【{role_txt}】现价 {q.price:.2f}（日涨幅 {q.pct_chg:+.2f}%），3分钟爆发量能 {m.vol_burst_3m:.1f}x。",
                                metrics=[
                                    MetricItem(label="3m涨速", value=f"{m.ret_3m:+.2f}%", trend="up" if m.ret_3m > 0 else "down"),
                                    MetricItem(label="现价", value=f"{q.price:.2f}", trend="up" if m.ret_3m > 0 else "down"),
                                ],
                                markdown_body=f"- **标的**：{q.name} ({sym})\n- **事件**：3分钟{direction_lbl} {m.ret_3m:+.2f}%",
                                tags=[direction_lbl, role_txt],
                                action_url=f"{self._web_base}/technical/{sym}",
                                action_label="查看分时",
                            )
                            res = await self._notifier.dispatch(payload)
                            triggered.append({"type": "intraday_surge_or_dive", "symbol": sym, "results": res})

                # 用户自定义复合 AND 多条件规则实时求值
                for comp_rule in composite_rules:
                    if comp_rule.symbol not in ("*", sym):
                        continue
                    matched, parts, comp_label = evaluate_composite_and_rule(
                        comp_rule.note or "", q, m
                    )
                    if not matched:
                        continue
                    cd_min = max(1, int(comp_rule.cooldown_minutes or 15))
                    if await self._check_and_mark_rule_cooldown(
                        symbol=sym,
                        rule_type=comp_rule.rule_type,
                        cooldown_minutes=cd_min,
                        threshold=float(comp_rule.threshold or 0.0),
                        note=comp_rule.note or comp_label,
                        now_utc=dt_utc,
                    ):
                        detail_txt = " · ".join(parts)
                        payload = NotificationPayload(
                            topic="intraday.composite_and",
                            priority=NotifyPriority.P1,
                            title=f"复合预警命中：{q.name} ({sym}) · {comp_label}",
                            summary=f"【{role_txt}】同时满足 {len(parts)} 项 AND 条件：{detail_txt}",
                            metrics=[
                                MetricItem(label="最新价", value=f"{q.price:.2f}", trend="up" if q.pct_chg >= 0 else "down"),
                                MetricItem(label="涨幅", value=f"{q.pct_chg:+.2f}%", trend="up" if q.pct_chg >= 0 else "down"),
                            ],
                            markdown_body=f"- **标的**：{q.name} ({sym} · {role_txt})\n- **规则**：{comp_label}\n- **命中项**：{detail_txt}",
                            tags=["复合AND预警", role_txt],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="立即查看分时",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": comp_rule.rule_type, "symbol": sym, "results": res})

            from app.engines.evolution.ledger import observe
            await observe(self._policy, "automation.alert_thresholds", observations)
            return {"job": "fast_micro_alerts", "triggered_count": len(triggered), "triggered": triggered}

    async def _check_micro_position_limits(
        self, dt_utc, pf_all, quote_map, triggered: list[dict[str, Any]]
    ) -> None:
        for pos in pf_all:
            if pos.shares <= 0:
                continue
            q = quote_map.get(pos.symbol)
            if not q or q.price <= 0:
                continue
            nm = pos.name or q.name or pos.symbol
            pnl_pct = (
                round((q.price - pos.avg_cost) / pos.avg_cost * 100.0, 2)
                if pos.avg_cost > 0
                else 0.0
            )
            if pos.stop_loss is not None and pos.stop_loss > 0 and q.price <= pos.stop_loss:
                if await self._check_and_mark_rule_cooldown(
                    symbol=pos.symbol,
                    rule_type="holding_stop_or_atr",
                    cooldown_minutes=20,
                    threshold=float(pos.stop_loss),
                    note=f"极速触发硬止损 ¥{pos.stop_loss:.2f}",
                    now_utc=dt_utc,
                ):
                    payload = NotificationPayload(
                        topic="portfolio.stop_loss",
                        priority=NotifyPriority.P0,
                        title=f"硬止损触发：{nm} ({pos.symbol}) 跌破 ¥{pos.stop_loss:.2f}",
                        summary=f"现价 {q.price:.2f}（浮亏 {pnl_pct:+.2f}%），已击穿预设硬止损位。",
                        metrics=[
                            MetricItem(label="最新价", value=f"{q.price:.2f}", trend="down"),
                            MetricItem(label="硬止损", value=f"{pos.stop_loss:.2f}", trend="warn"),
                            MetricItem(
                                label="盈亏",
                                value=f"{pnl_pct:+.2f}%",
                                trend="down" if pnl_pct < 0 else "up",
                            ),
                        ],
                        markdown_body=f"- **标的**：{nm} ({pos.symbol})\n- **硬止损**：{pos.stop_loss:.2f}，现价 {q.price:.2f}",
                        tags=["模拟持仓", "硬止损"],
                        action_url=f"{self._web_base}/technical/{pos.symbol}",
                        action_label="立即看盘处置",
                    )
                    res = await self._notifier.dispatch(payload)
                    triggered.append(
                        {"type": "holding_stop_or_atr", "symbol": pos.symbol, "results": res}
                    )
            elif (
                pos.target_price is not None
                and pos.target_price > 0
                and q.price >= pos.target_price
            ):
                if await self._check_and_mark_rule_cooldown(
                    symbol=pos.symbol,
                    rule_type="holding_target_hit",
                    cooldown_minutes=30,
                    threshold=float(pos.target_price),
                    note=f"触达止盈目标位 ¥{pos.target_price:.2f}",
                    now_utc=dt_utc,
                ):
                    payload = NotificationPayload(
                        topic="portfolio.target_hit",
                        priority=NotifyPriority.P1,
                        title=f"止盈目标触达：{nm} ({pos.symbol}) 达 ¥{pos.target_price:.2f}",
                        summary=f"现价 {q.price:.2f}（浮盈 {pnl_pct:+.2f}%），已触及目标价，建议分批兑现或上移保本止损。",
                        metrics=[
                            MetricItem(label="最新价", value=f"{q.price:.2f}", trend="up"),
                            MetricItem(label="止盈位", value=f"{pos.target_price:.2f}", trend="up"),
                            MetricItem(label="盈亏", value=f"{pnl_pct:+.2f}%", trend="up"),
                        ],
                        markdown_body=f"- **标的**：{nm} ({pos.symbol})\n- **止盈目标**：{pos.target_price:.2f}，现价 {q.price:.2f}",
                        tags=["模拟持仓", "止盈兑现"],
                        action_url=f"{self._web_base}/technical/{pos.symbol}",
                        action_label="查看分时兑现",
                    )
                    res = await self._notifier.dispatch(payload)
                    triggered.append(
                        {"type": "holding_target_hit", "symbol": pos.symbol, "results": res}
                    )

    async def run_auction_curve_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """09:15–09:25 竞价微结构分秒曲线采集任务。"""
        dt_cn = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not trading_calendar.is_trading_day(dt_cn.date()):
            return {"skipped": True}
        return await self._short_term.capture_auction_curve_tick(now=dt_cn)

    async def run_intraday_news_sync(self, news_engine: Any, now: datetime | None = None) -> dict[str, Any]:
        """盘中 30 秒后台快讯主动拉取与 S 级重磅催化即时预警。"""
        dt_cn = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if self._news_sync_lock.locked() or not trading_calendar.is_market_live(dt_cn):
            return {"skipped": True}
        async with self._news_sync_lock:
            try:
                feed = await news_engine.get_news_feed(limit=25, force_refresh=True, hide_noise=True)
            except Exception as exc:  # noqa: BLE001
                return {"error": str(exc)}
            items = feed.get("items") or []
            pushed = 0
            for it in items:
                nid = int(it.get("id") or 0)
                if nid <= 0 or nid in self._seen_s_news_ids:
                    continue
                self._seen_s_news_ids[nid] = None
                while len(self._seen_s_news_ids) > 1000:
                    self._seen_s_news_ids.popitem(last=False)
                if str(it.get("importance") or "") == "S":
                    themes = it.get("themes") or []
                    syms = it.get("symbols") or []
                    full_title = str(it.get("title") or "").strip()
                    full_content = str(it.get("content") or "").strip()
                    source_str = str(it.get("source") or "快讯").strip()
                    published_at = str(it.get("published_at") or "").strip()
                    md_lines = [f"- **来源**：{source_str}"]
                    if published_at:
                        md_lines.append(f"- **发布时间**：{published_at}")
                    md_lines.append(f"- **关联题材**：{', '.join(themes) or '—'}")
                    md_lines.append(f"- **关联标的**：{', '.join(syms[:6]) or '—'}")
                    if full_title:
                        md_lines.append(f"\n### {full_title}")
                    if full_content and full_content != full_title:
                        md_lines.append(f"\n{full_content[:2000]}")
                    payload = NotificationPayload(
                        topic="news.breaking_s",
                        priority=NotifyPriority.P0,
                        title=f"突发S级催化：{full_title[:80]}",
                        summary=(full_content or full_title)[:180],
                        metrics=[
                            MetricItem(label="来源", value=source_str, trend="warn"),
                            MetricItem(label="题材", value=",".join(themes[:2]) or "突发催化", trend="up"),
                        ],
                        markdown_body="\n".join(md_lines),
                        tags=["突发催化", *themes[:2]],
                        action_url=f"{self._web_base}/news",
                        action_label="查看突发催化与联动前排",
                        dedup_key=f"news_s:{nid}",
                        cooldown_seconds=3600,
                    )
                    await self._notifier.dispatch(payload)
                    pushed += 1
            return {"synced": len(items), "s_pushed": pushed}

    async def run_intraday_alerts(
        self, force: bool = False, now: datetime | None = None, *, include_price_alerts: bool = True
    ) -> dict[str, Any]:
        """检测自选价格、护盘脉冲与 OPT-26 零配置动态结构预警（互斥防重叠 + 跨日清理 + 30 分钟冷却去重）。"""
        if not force and self._intraday_poll_lock.locked():
            return {"skipped": True, "reason": "上一轮盘中巡检尚未结束，已自动跳过重叠执行"}
        async with self._intraday_poll_lock:
            return await self._run_intraday_alerts_impl(
                force=force, now=now, include_price_alerts=include_price_alerts
            )
