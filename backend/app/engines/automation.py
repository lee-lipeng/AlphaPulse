"""定时自动化推送与盘中自选股/疑似护盘预警引擎（FR-15 进阶）。

支持三大交易日历感知自动化任务：
1. 09:26 早盘集合竞价异动与弱转强简报自动推送（topic: `auction.brief`）；
2. 盘中每 60 秒轮询检测：
   - 自选股上下界价格触达预警（`alert_above` / `alert_below`，topic: `watchlist.price_alert`）；
   - 国家队三因子疑似护盘脉冲告警（综合分 >= 70，topic: `national.intervention`）；
3. 15:35 盘后每日复盘卡片自动推送（topic: `review.daily`）。

所有推送均经过 `NotifierDispatcher` 的 10 分钟防刷屏冷却去重，并支持前端随时开关或手动一键触发。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np
from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import calc_limit_prices
from app.engines.etf_national import NationalEtfEngine
from app.engines.short_term import ShortTermEngine
from app.engines.technical import TechnicalEngine
from app.engines.universe import compute_adaptive_vwap
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.models import AlertRule, PortfolioPosition, SystemSetting, WatchlistItem

if TYPE_CHECKING:
    from app.engines.intraday_strategy import IntradayStrategyEngine
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.risk_radar import RiskRadarEngine
    from app.engines.universe import MarketUniverseEngine

_SETTING_KEY = "automation_push_config"

# OPT-26：四类零配置内置盘中动态结构预警规则（30 分钟冷却去重）
BUILTIN_STRUCTURAL_RULES: list[dict[str, Any]] = [
    {
        "symbol": "*",
        "rule_type": "holding_below_vwap",
        "threshold": -1.5,
        "cooldown_minutes": 30,
        "note": "持仓股有效跌破分时均价线 VWAP 超 -1.5% 且持续 >= 10 分钟",
    },
    {
        "symbol": "*",
        "rule_type": "holding_stop_or_atr",
        "threshold": 2.0,
        "cooldown_minutes": 30,
        "note": "持仓股跌破预设硬止损价 stop_loss 或 2*ATR14 追踪止损位",
    },
    {
        "symbol": "*",
        "rule_type": "limit_up_seal_decay",
        "threshold": -50.0,
        "cooldown_minutes": 30,
        "note": "持仓或自选涨停股买一封单 1 分钟内骤降 >= 50%",
    },
    {
        "symbol": "*",
        "rule_type": "market_systemic_risk",
        "threshold": 40.0,
        "cooldown_minutes": 30,
        "note": "全市场实时炸板率 >= 40% 或 IM 期指年化贴水日内急扩",
    },
]

DEFAULT_AUTOMATION_CONFIG: dict[str, Any] = {
    "auction_brief_enabled": True,
    "auction_brief_time": "09:26",
    "intraday_alert_enabled": True,
    "intervention_threshold": 70.0,
    "daily_review_enabled": True,
    "daily_review_time": "15:35",
}


class AutomationAlertEngine:
    """盘前/盘中/盘后定时自动化推送与预警守护引擎。"""

    def __init__(
        self,
        router: DataRouter,
        db: DatabaseManager,
        short_term: ShortTermEngine,
        national_etf: NationalEtfEngine,
        notifier: NotifierDispatcher,
        web_base_url: str = "http://127.0.0.1:15173",
        risk_engine: RiskRadarEngine | None = None,
        macro_engine: MacroTimingEngine | None = None,
        universe_engine: MarketUniverseEngine | None = None,
        intraday_engine: IntradayStrategyEngine | None = None,
    ) -> None:
        self._router = router
        self._db = db
        self._short_term = short_term
        self._national_etf = national_etf
        self._notifier = notifier
        self._web_base = web_base_url.rstrip("/")
        self._risk = risk_engine
        self._macro = macro_engine
        self._universe = universe_engine
        self._intraday = intraday_engine
        self._last_runs: dict[str, str] = {}
        # OPT-26：追踪持仓股连续有效跌破 VWAP -1.5% 的起始时刻（>= 10 分钟才触发）
        self._below_vwap_since: dict[str, datetime] = {}

    async def _ensure_builtin_alert_rules(self) -> list[AlertRule]:
        """初始化并返回四类零配置盘中动态结构预警规则（SQLite alert_rules，OPT-26）。"""
        async with self._db.session() as sess:
            for item in BUILTIN_STRUCTURAL_RULES:
                exists = await sess.scalar(
                    select(AlertRule).where(
                        AlertRule.symbol == item["symbol"],
                        AlertRule.rule_type == item["rule_type"],
                    )
                )
                if exists is None:
                    sess.add(
                        AlertRule(
                            symbol=item["symbol"],
                            rule_type=item["rule_type"],
                            threshold=float(item["threshold"]),
                            enabled=True,
                            cooldown_minutes=int(item["cooldown_minutes"]),
                            note=str(item["note"]),
                            created_at=datetime.now(UTC),
                            updated_at=datetime.now(UTC),
                        )
                    )
            await sess.flush()
            rows = (
                await sess.execute(select(AlertRule).order_by(AlertRule.id.asc()))
            ).scalars().all()
            return list(rows)

    async def _check_and_mark_rule_cooldown(
        self,
        *,
        symbol: str,
        rule_type: str,
        cooldown_minutes: int = 30,
        threshold: float = 0.0,
        note: str = "",
        now_utc: datetime | None = None,
    ) -> bool:
        """检查规则是否已启用且度过冷却期（默认 30 分钟）；若可触发则原子更新 last_triggered_at。"""
        now_dt = now_utc or datetime.now(UTC)
        async with self._db.session() as sess:
            # 若存在全局开关规则且被用户关闭，则不触发
            global_rule = await sess.scalar(
                select(AlertRule).where(
                    AlertRule.symbol == "*",
                    AlertRule.rule_type == rule_type,
                )
            )
            if global_rule is not None and not global_rule.enabled:
                return False

            row = await sess.scalar(
                select(AlertRule).where(
                    AlertRule.symbol == symbol,
                    AlertRule.rule_type == rule_type,
                )
            )
            if row is not None:
                if not row.enabled:
                    return False
                if row.last_triggered_at is not None:
                    last_dt = (
                        row.last_triggered_at.replace(tzinfo=UTC)
                        if row.last_triggered_at.tzinfo is None
                        else row.last_triggered_at
                    )
                    cd_min = max(1, int(row.cooldown_minutes or cooldown_minutes))
                    if (now_dt - last_dt) < timedelta(minutes=cd_min):
                        return False
                row.last_triggered_at = now_dt
                row.updated_at = now_dt
            else:
                sess.add(
                    AlertRule(
                        symbol=symbol,
                        rule_type=rule_type,
                        threshold=threshold,
                        enabled=True,
                        cooldown_minutes=cooldown_minutes,
                        last_triggered_at=now_dt,
                        note=note,
                        created_at=now_dt,
                        updated_at=now_dt,
                    )
                )
        return True

    async def get_config(self) -> dict[str, Any]:
        """读取持久化自动推送配置。"""
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, _SETTING_KEY)
            if row and row.value:
                try:
                    loaded = json.loads(row.value)
                    return {**DEFAULT_AUTOMATION_CONFIG, **loaded}
                except json.JSONDecodeError:
                    pass
        return dict(DEFAULT_AUTOMATION_CONFIG)

    async def save_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        """更新并持久化自动推送开关与阈值配置。"""
        cfg = await self.get_config()
        for k in DEFAULT_AUTOMATION_CONFIG:
            if k in patch and patch[k] is not None:
                cfg[k] = patch[k]
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, _SETTING_KEY)
            val_str = json.dumps(cfg, ensure_ascii=False)
            if row is None:
                sess.add(SystemSetting(key=_SETTING_KEY, value=val_str, updated_at=datetime.now(UTC)))
            else:
                row.value = val_str
                row.updated_at = datetime.now(UTC)
        return cfg

    async def get_status(self) -> dict[str, Any]:
        """返回前端可展示的自动化规则状态、自选股价格预警与动态结构预警列表。"""
        cfg = await self.get_config()
        rules = await self._ensure_builtin_alert_rules()
        async with self._db.session() as sess:
            wl_rows = (
                await sess.execute(
                    select(WatchlistItem).where(
                        (WatchlistItem.alert_above.is_not(None))
                        | (WatchlistItem.alert_below.is_not(None))
                    )
                )
            ).scalars().all()

        return {
            "config": cfg,
            "is_trading_day": trading_calendar.is_trading_day(),
            "is_market_live": trading_calendar.is_market_live(),
            "last_runs": dict(self._last_runs),
            "active_price_alerts": [
                {
                    "id": w.id,
                    "symbol": w.symbol,
                    "name": w.name,
                    "alert_above": w.alert_above,
                    "alert_below": w.alert_below,
                }
                for w in wl_rows
            ],
            "structural_alert_rules": [
                {
                    "id": r.id,
                    "symbol": r.symbol,
                    "rule_type": r.rule_type,
                    "threshold": r.threshold,
                    "enabled": r.enabled,
                    "cooldown_minutes": r.cooldown_minutes,
                    "last_triggered_at": (
                        r.last_triggered_at.isoformat() if r.last_triggered_at else None
                    ),
                    "note": r.note,
                }
                for r in rules
                if r.symbol == "*"
            ],
        }

    async def run_auction_brief(self, force: bool = False) -> dict[str, Any]:
        """09:26 早盘集合竞价异动与弱转强简报推送。"""
        cfg = await self.get_config()
        if not force and (not cfg.get("auction_brief_enabled") or not trading_calendar.is_trading_day()):
            return {"skipped": True, "reason": "未开启或非交易日"}

        data = await self._short_term.get_auction_analysis()
        bm = data["benchmark"]
        top_burst = data["tabs"]["volume_burst"][:3]
        top_w2s = data["tabs"]["weak_to_strong"][:3]
        top_sec = data["sectors"][:3]

        md_lines = [
            f"- **早盘定调**：{bm['verdict']}（均开 {bm['avg_open_pct']:+.2f}% · 红盘率 {bm['high_open_ratio']}%）",
        ]
        if top_sec:
            sec_str = "、".join(f"{s['theme']}({s['avg_open_pct']:+.2f}%)" for s in top_sec)
            md_lines.append(f"- **竞价强势板块**：{sec_str}")
        if top_w2s:
            w_str = "、".join(f"{x['name']}({x['open_pct_0925']:+.2f}%)" for x in top_w2s)
            md_lines.append(f"- **弱转强扫描**：{w_str}")
        if top_burst:
            b_str = "、".join(
                f"{x['name']}(占昨量{x['auction_ratio_prev']:.1f}%)"
                if x.get("auction_ratio_prev") is not None
                else f"{x['name']}(开{x['open_pct_0925']:+.2f}%)"
                for x in top_burst
            )
            md_lines.append(f"- **竞价爆量先锋**：{b_str}")

        payload = NotificationPayload(
            topic="auction.brief",
            priority=NotifyPriority.P1,
            title=f"AlphaPulse 早盘集合竞价简报 ({datetime.now(CN_TZ).strftime('%Y-%m-%d %H:%M')})",
            summary=f"竞价定调【{bm['verdict']}】，弱转强 {bm['weak_to_strong_count']} 家，核按钮风险 {bm['nuclear_count']} 家。",
            metrics=[
                MetricItem(label="核心池均开", value=f"{bm['avg_open_pct']:+.2f}%", trend="up" if bm["avg_open_pct"] >= 0 else "down"),
                MetricItem(label="红盘高开率", value=f"{bm['high_open_ratio']:.1f}%", trend="up" if bm["high_open_ratio"] >= 50 else "down"),
                MetricItem(label="爆量 / 弱转强", value=f"{bm['burst_count']} / {bm['weak_to_strong_count']} 家", trend="up"),
                MetricItem(label="核按钮风险", value=f"{bm['nuclear_count']} 家", trend="down" if bm["nuclear_count"] > 0 else "neutral"),
            ],
            markdown_body="\n".join(md_lines),
            tags=["集合竞价", bm["verdict"]],
            action_url=f"{self._web_base}/auction",
            action_label="查看集合竞价雷达",
        )
        results = await self._notifier.dispatch(payload)
        self._last_runs["auction_brief"] = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        return {"job": "auction_brief", "results": results}

    async def run_intraday_alerts(
        self, force: bool = False, now: datetime | None = None
    ) -> dict[str, Any]:
        """检测自选价格、护盘脉冲与 OPT-26 四类零配置动态结构预警（30 分钟冷却去重）。"""
        cfg = await self.get_config()
        dt_cn = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        dt_utc = dt_cn.astimezone(UTC)
        if not force and (
            not cfg.get("intraday_alert_enabled")
            or not trading_calendar.is_market_live(dt_cn)
        ):
            return {"skipped": True, "reason": "未开启或当前非盘中交易时段"}

        await self._ensure_builtin_alert_rules()
        triggered: list[dict[str, Any]] = []

        async with self._db.session() as sess:
            wl_all = (await sess.execute(select(WatchlistItem))).scalars().all()
            pf_all = (await sess.execute(select(PortfolioPosition))).scalars().all()

        wl_rows = [w for w in wl_all if w.alert_above is not None or w.alert_below is not None]
        held_syms = {p.symbol for p in pf_all if p.shares > 0}
        watched_syms = {w.symbol for w in wl_all}

        # 合并获取持仓 + 自选最新行情（优先复用环形队列零外网开销，缺失再小批量补拉）
        quote_map: dict[str, Any] = {}
        micro_map: dict[str, Any] = {}
        if self._universe is not None:
            quote_map.update(self._universe.get_latest_quotes_map())
            micro_map = self._universe.get_microstructure_map()
        need_syms = list((held_syms | watched_syms) - set(quote_map.keys()))
        if need_syms:
            try:
                fetched, _ = await self._router.fetch_spot_quotes(need_syms)
                for q in fetched:
                    quote_map[q.symbol] = q
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"动态预警行情补拉跳过: {exc}")

        # 1. 检测自选股静态上下界价格预警
        for w in wl_rows:
            q = quote_map.get(w.symbol)
            if not q or q.price <= 0:
                continue
            hit_type = ""
            threshold = 0.0
            if w.alert_above is not None and q.price >= w.alert_above:
                hit_type = "上破预警价"
                threshold = w.alert_above
            elif w.alert_below is not None and q.price <= w.alert_below:
                hit_type = "下穿止损/预警价"
                threshold = w.alert_below
            if not hit_type:
                continue

            label_name = w.name or q.name or w.symbol
            payload = NotificationPayload(
                topic="watchlist.price_alert",
                priority=NotifyPriority.P0,
                title=f"价格预警：{label_name} ({w.symbol}) {hit_type}",
                summary=f"最新价 {q.price:.2f}（{q.pct_chg:+.2f}%），已触发预设阈值 {threshold:.2f}。",
                metrics=[
                    MetricItem(label="最新价", value=f"{q.price:.2f}", trend="up" if q.pct_chg >= 0 else "down"),
                    MetricItem(label="涨跌幅", value=f"{q.pct_chg:+.2f}%", trend="up" if q.pct_chg >= 0 else "down"),
                    MetricItem(label="触发阈值", value=f"{threshold:.2f}", trend="warn"),
                ],
                markdown_body=f"- **标的**：{label_name}（{w.symbol}）\n- **事件**：{hit_type}（阈值 {threshold:.2f}，现价 {q.price:.2f}）",
                tags=["价格预警", hit_type],
                action_url=f"{self._web_base}/technical/{w.symbol}",
                action_label="查看个股 K 线",
            )
            res = await self._notifier.dispatch(payload)
            triggered.append({"type": "price_alert", "symbol": w.symbol, "event": hit_type, "results": res})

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
                )
                res = await self._notifier.dispatch(payload)
                triggered.append({"type": "national_intervention", "score": mon["overall_score"], "results": res})
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"三因子护盘监测巡检跳过: {exc}")

        # 3. OPT-26 规则①：持仓股有效跌破分时 VWAP 超过 -1.5% 且持续 >= 10 分钟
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

            if dist_v <= -1.5:
                since = self._below_vwap_since.get(pos.symbol)
                if since is None:
                    self._below_vwap_since[pos.symbol] = dt_utc
                elif (dt_utc - since) >= timedelta(minutes=10):
                    if await self._check_and_mark_rule_cooldown(
                        symbol=pos.symbol,
                        rule_type="holding_below_vwap",
                        cooldown_minutes=30,
                        threshold=-1.5,
                        note="持仓有效跌破分时 VWAP 超 -1.5% 持续 >= 10 分钟",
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
                                MetricItem(label="分时 VWAP", value=f"{vwap_val:.2f}", trend="warn"),
                                MetricItem(label="偏离 / 持续", value=f"{dist_v:.2f}% · {mins}m", trend="down"),
                            ],
                            markdown_body=(
                                f"- **持仓标的**：{nm}（{pos.symbol}）\n"
                                f"- **动态结构破位**：连续 {mins} 分钟位于分时均价线 VWAP 下方超 -1.5%，建议评估反抽减仓防守。"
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

        # 4. OPT-26 规则②：持仓股跌破预设硬止损价 stop_loss 或 2 * ATR14 追踪止损位
        bars_by_sym: dict[str, Any] = {}
        lake_ref = getattr(self._short_term, "_lake", None)
        if pf_all and lake_ref is not None:
            try:
                bars_by_sym = lake_ref.get_daily_bars_batch(
                    [p.symbol for p in pf_all if p.shares > 0], limit_per_symbol=35
                )
            except Exception:  # noqa: BLE001
                bars_by_sym = {}

        for pos in pf_all:
            if pos.shares <= 0:
                continue
            q = quote_map.get(pos.symbol)
            if not q or q.price <= 0:
                continue

            hard_stop = float(pos.stop_loss) if pos.stop_loss is not None and pos.stop_loss > 0 else None
            atr_stop: float | None = None
            df_bar = bars_by_sym.get(pos.symbol)
            if df_bar is not None and not df_bar.is_empty() and len(df_bar) >= 6:
                h_arr = np.asarray([float(x) for x in df_bar["high"].to_list()], dtype=np.float64)
                l_arr = np.asarray([float(x) for x in df_bar["low"].to_list()], dtype=np.float64)
                c_arr = np.asarray([float(x) for x in df_bar["close"].to_list()], dtype=np.float64)
                atr_arr = TechnicalEngine._calc_atr(h_arr, l_arr, c_arr, min(14, max(2, len(c_arr) - 1)))
                valid_atr = [float(v) for v in atr_arr if not np.isnan(v)]
                if valid_atr:
                    atr14 = valid_atr[-1]
                    ref_high = max(float(np.max(h_arr[-20:])), float(pos.avg_cost or 0.0), float(q.high or 0.0))
                    atr_stop = round(ref_high - 2.0 * atr14, 3)

            breach_reason = ""
            stop_ref = 0.0
            if hard_stop is not None and q.price <= hard_stop:
                breach_reason = f"跌破硬止损价 ¥{hard_stop:.2f}"
                stop_ref = hard_stop
            elif atr_stop is not None and atr_stop > 0 and q.price <= atr_stop:
                breach_reason = f"跌破 2×ATR14 追踪止损位 ¥{atr_stop:.2f}"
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

        # 5. OPT-26 规则③：持仓/自选涨停股买一封单 1 分钟内骤降 >= 50%
        for sym in held_syms | watched_syms:
            m = micro_map.get(sym)
            q = quote_map.get(sym)
            if m is None or q is None or q.price <= 0:
                continue
            up_lim, _ = calc_limit_prices(q.prev_close, sym, q.name)
            is_lu = m.is_at_limit_up or (up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0)
            if is_lu and m.seal_delta_1m_pct <= -50.0:
                if await self._check_and_mark_rule_cooldown(
                    symbol=sym,
                    rule_type="limit_up_seal_decay",
                    cooldown_minutes=30,
                    threshold=-50.0,
                    note="持仓/自选涨停股买一封单 1m 骤降 >= 50%",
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
                    (r for r in (macro_ov.get("futures_basis") or []) if r.get("contract") == "IM0"),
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

            broken_hit = lu_cnt >= 8 and broken_rate >= 40.0
            im_hit = im_shift <= -4.0 or (im_ann is not None and im_ann <= -12.0)
            if (broken_hit or im_hit) and await self._check_and_mark_rule_cooldown(
                symbol="MARKET",
                rule_type="market_systemic_risk",
                cooldown_minutes=30,
                threshold=40.0,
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
                        MetricItem(label="实时炸板率", value=f"{broken_rate:.1f}%", trend="down" if broken_hit else "warn"),
                        MetricItem(
                            label="IM 年化基差",
                            value=f"{im_ann:+.1f}%" if im_ann is not None else "—",
                            trend="down" if im_hit else "neutral",
                        ),
                        MetricItem(label="情绪综合分", value=f"{s_obj.get('score', 0)}", trend="warn"),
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

        self._last_runs["intraday_alerts"] = dt_cn.strftime("%Y-%m-%d %H:%M:%S")
        return {"job": "intraday_alerts", "triggered_count": len(triggered), "triggered": triggered}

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
