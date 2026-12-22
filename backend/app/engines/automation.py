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

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.symbol import calc_limit_prices, normalize_symbol
from app.engines.etf_national import NationalEtfEngine
from app.engines.short_term import ShortTermEngine
from app.engines.technical import TechnicalEngine
from app.engines.universe import compute_adaptive_vwap
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.models import AlertRule, PortfolioPosition, SystemSetting, WatchlistItem

if TYPE_CHECKING:
    from app.engines.intraday_strategy import IntradayStrategyEngine
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.options_derivatives import OptionsDerivativesEngine
    from app.engines.risk_radar import RiskRadarEngine
    from app.engines.trade_advisor import TradeAdvisorEngine
    from app.engines.universe import MarketUniverseEngine

_SETTING_KEY = "automation_push_config"
_ALERT_QUOTE_MAX_AGE = timedelta(seconds=45)
_ALERT_QUOTE_CLOCK_SKEW = timedelta(seconds=5)


def _alert_timestamp_is_fresh(
    updated_at: datetime, as_of: datetime, max_age: timedelta = _ALERT_QUOTE_MAX_AGE
) -> bool:
    tick = updated_at.astimezone(CN_TZ) if updated_at.tzinfo else updated_at.replace(tzinfo=CN_TZ)
    return tick.date() == as_of.date() and (
        -_ALERT_QUOTE_CLOCK_SKEW <= as_of - tick <= max_age
    )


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
    # V4 新增六大复合结构与衍生品极端预警规则
    {
        "symbol": "*",
        "rule_type": "breakout_20d",
        "threshold": 1.5,
        "cooldown_minutes": 60,
        "note": "自选/持仓股放量突破近 20 日新高（量比 >= 1.5x）",
    },
    {
        "symbol": "*",
        "rule_type": "supertrend_break",
        "threshold": 0.0,
        "cooldown_minutes": 60,
        "note": "持仓/自选股跌破 SuperTrend(10,3) 动态趋势生命线",
    },
    {
        "symbol": "*",
        "rule_type": "margin_surge",
        "threshold": 5000.0,
        "cooldown_minutes": 180,
        "note": "自选/持仓股最新单日融资净买入骤增 >= 5000 万元",
    },
    {
        "symbol": "*",
        "rule_type": "option_pcr_extreme",
        "threshold": 95.0,
        "cooldown_minutes": 90,
        "note": "ETF 期权持仓 PCR 触及极端区（>= 95% 恐慌或 <= 55% 过热）",
    },
    {
        "symbol": "*",
        "rule_type": "qvix_spike",
        "threshold": 10.0,
        "cooldown_minutes": 90,
        "note": "510300 期权隐含波动率指数 QVIX 单日飙升 >= 10%",
    },
    {
        "symbol": "*",
        "rule_type": "cffex_short_surge",
        "threshold": 3000.0,
        "cooldown_minutes": 120,
        "note": "中金所 IF/IM 前20机构单日净空单暴增 >= 3000 手",
    },
    # 全球宏观黑天鹅预警规则（支持 24×5 全球巡检，独立冷却防刷屏）
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_hy_oas_surge",
        "threshold": 5.0,
        "cooldown_minutes": 360,
        "note": "美国高收益债信用利差 HY OAS >= 5.0% 或 5 日急扩 >= 45bp（信用危机警报）",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_sahm_recession",
        "threshold": 0.5,
        "cooldown_minutes": 1440,
        "note": "美国萨姆规则衰退指标 >= 0.50pp（劳动力市场非线性衰退红线）",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_real_yield_shock",
        "threshold": 2.4,
        "cooldown_minutes": 360,
        "note": "美债 10Y 实际利率 DFII10 >= 2.40% 或 20 日急升 >= 28bp（科技成长杀估值预警）",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_liquidity_drain",
        "threshold": -250.0,
        "cooldown_minutes": 360,
        "note": "美元净流动性 4 周骤降 >= 250B 或美联储贴现窗口/SRF 紧急救助脉冲",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_vix_stress",
        "threshold": 28.0,
        "cooldown_minutes": 240,
        "note": "CBOE 恐慌指数 VIX 突破 28.0（全球波动率冲击警报）",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_cnh_stress",
        "threshold": 0.8,
        "cooldown_minutes": 240,
        "note": "离岸人民币 USD/CNH 单日急贬 >= 0.80%（跨境资金与港A承压预警）",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_yen_carry_unwind",
        "threshold": 75.0,
        "cooldown_minutes": 360,
        "note": "日元套息交易脆弱度 >= 75 或极端拥挤平仓（跨资产无差别去杠杆冲击警报）",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_fedwatch_repricing",
        "threshold": 25.0,
        "cooldown_minutes": 360,
        "note": "自研 FedWatch 未来 12M 利率路径 7 日鹰鸽再定价突变 >= 25bp",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "macro_open_rai_extreme",
        "threshold": 1.5,
        "cooldown_minutes": 720,
        "note": "Open-RAI 风险偏好触及极值（<-1.5 极度恐慌左侧黄金窗口 或 >+1.5 拥挤回落警报）",
    },
    # P1 跨模块六层资金共振与事件护栏复合预警规则
    {
        "symbol": "GLOBAL",
        "rule_type": "cross_bottom_institutional_resonance",
        "threshold": 1.0,
        "cooldown_minutes": 360,
        "note": "跨层底部共振：短线情绪冰点但国家队宽基 ETF 与期权/中金所机构同步托底转多",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "cross_top_distribution_divergence",
        "threshold": 1.0,
        "cooldown_minutes": 240,
        "note": "跨层高位背离：短线亢奋但衍生品机构加空/负Gamma或全球宏观显著转冷，防高位派发",
    },
    {
        "symbol": "GLOBAL",
        "rule_type": "cross_event_risk_guard",
        "threshold": 20.0,
        "cooldown_minutes": 360,
        "note": "高危事件护栏触发（24h重磅央行/通胀日历 + 交割日 + 持仓红灯公告叠加仓位折扣 >= 20%）",
    },
]

DEFAULT_AUTOMATION_CONFIG: dict[str, Any] = {
    "auction_brief_enabled": True,
    "auction_brief_time": "09:26",
    "personal_brief_enabled": True,
    "personal_brief_time": "08:45",
    "intraday_alert_enabled": True,
    "intervention_threshold": 70.0,
    "daily_review_enabled": True,
    "daily_review_time": "15:35",
    "macro_black_swan_enabled": True,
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
        options_engine: OptionsDerivativesEngine | None = None,
        trade_advisor: TradeAdvisorEngine | None = None,
        global_macro_engine: Any | None = None,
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
        self._options = options_engine
        self._trade_advisor = trade_advisor
        self._global_macro = global_macro_engine
        self._fusion: Any | None = None
        self._last_runs: dict[str, str] = {}
        # OPT-26：追踪持仓股连续有效跌破 VWAP -1.5% 的起始时刻（>= 10 分钟才触发，跨日自动清空）
        self._below_vwap_since: dict[str, datetime] = {}
        self._below_vwap_date: str = ""
        self._builtin_rules_seeded: bool = False
        self._intraday_poll_lock = asyncio.Lock()
        self._price_alert_lock = asyncio.Lock()
        self._last_price_alerts: dict[tuple[int, str, float], datetime] = {}

    async def _ensure_builtin_alert_rules(self) -> list[AlertRule]:
        """初始化并返回零配置盘中动态结构预警规则（首次种子后直接读取，避免 60s 轮询 N+1 查询）。"""
        async with self._db.session() as sess:
            if not self._builtin_rules_seeded:
                existing_pairs = {
                    (r.symbol, r.rule_type)
                    for r in (await sess.execute(select(AlertRule))).scalars().all()
                }
                for item in BUILTIN_STRUCTURAL_RULES:
                    if (item["symbol"], item["rule_type"]) not in existing_pairs:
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
                self._builtin_rules_seeded = True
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
                if r.symbol in ("*", "GLOBAL")
            ],
        }

    async def list_alert_rules(self) -> list[dict[str, Any]]:
        """返回全部复合结构预警规则（含全局内置规则与用户按标的定制规则；自动去重遗留 MARKET 冷却行）。"""
        rules = await self._ensure_builtin_alert_rules()
        global_rule_types = {r.rule_type for r in rules if r.symbol == "*"}
        legacy_market_triggers: dict[str, datetime] = {}
        for r in rules:
            if r.symbol == "MARKET" and r.rule_type in global_rule_types and r.last_triggered_at:
                prev_dt = legacy_market_triggers.get(r.rule_type)
                cur_dt = (
                    r.last_triggered_at.replace(tzinfo=UTC)
                    if r.last_triggered_at.tzinfo is None
                    else r.last_triggered_at
                )
                if prev_dt is None or cur_dt > prev_dt:
                    legacy_market_triggers[r.rule_type] = cur_dt

        out: list[dict[str, Any]] = []
        for r in rules:
            if r.symbol == "MARKET" and r.rule_type in global_rule_types:
                continue
            trig_dt = r.last_triggered_at
            if r.symbol == "*" and r.rule_type in legacy_market_triggers:
                legacy_dt = legacy_market_triggers[r.rule_type]
                if trig_dt is None:
                    trig_dt = legacy_dt
                else:
                    norm_trig = trig_dt.replace(tzinfo=UTC) if trig_dt.tzinfo is None else trig_dt
                    if legacy_dt > norm_trig:
                        trig_dt = legacy_dt
            out.append(
                {
                    "id": r.id,
                    "symbol": r.symbol,
                    "rule_type": r.rule_type,
                    "threshold": float(r.threshold or 0.0),
                    "enabled": bool(r.enabled),
                    "cooldown_minutes": int(r.cooldown_minutes or 30),
                    "last_triggered_at": trig_dt.isoformat() if trig_dt else None,
                    "note": r.note or "",
                }
            )
        return out

    async def upsert_alert_rule(
        self,
        *,
        rule_type: str,
        symbol: str = "*",
        threshold: float = 0.0,
        enabled: bool = True,
        cooldown_minutes: int = 30,
        note: str = "",
    ) -> dict[str, Any]:
        """新增或更新一条复合结构预警规则（支持修改阈值、启停开关与冷却时间）。"""
        await self._ensure_builtin_alert_rules()
        raw_sym = symbol.strip()
        if raw_sym in ("", "*"):
            clean_sym = "*"
        elif raw_sym.upper() == "MARKET":
            clean_sym = "MARKET"
        elif raw_sym.upper() == "GLOBAL":
            clean_sym = "GLOBAL"
        else:
            clean_sym = normalize_symbol(raw_sym).standard
        now_dt = datetime.now(UTC)
        async with self._db.session() as sess:
            row = await sess.scalar(
                select(AlertRule).where(
                    AlertRule.symbol == clean_sym,
                    AlertRule.rule_type == rule_type.strip(),
                )
            )
            if row is None:
                row = AlertRule(
                    symbol=clean_sym,
                    rule_type=rule_type.strip(),
                    threshold=float(threshold),
                    enabled=bool(enabled),
                    cooldown_minutes=max(1, int(cooldown_minutes)),
                    note=note.strip(),
                    created_at=now_dt,
                    updated_at=now_dt,
                )
                sess.add(row)
                await sess.flush()
            else:
                row.threshold = float(threshold)
                row.enabled = bool(enabled)
                row.cooldown_minutes = max(1, int(cooldown_minutes))
                if note.strip():
                    row.note = note.strip()
                row.updated_at = now_dt
                await sess.flush()
            return {
                "id": row.id,
                "symbol": row.symbol,
                "rule_type": row.rule_type,
                "threshold": float(row.threshold or 0.0),
                "enabled": bool(row.enabled),
                "cooldown_minutes": int(row.cooldown_minutes or 30),
                "last_triggered_at": (
                    row.last_triggered_at.isoformat() if row.last_triggered_at else None
                ),
                "note": row.note or "",
            }

    async def delete_alert_rule(self, rule_id: int) -> bool:
        """删除用户自定义的预警规则（保护内置全局 '*' 规则不被误删，只允许禁用）。"""
        async with self._db.session() as sess:
            row = await sess.scalar(select(AlertRule).where(AlertRule.id == rule_id))
            if row is None:
                return False
            if row.symbol in ("*", "GLOBAL") and any(b["rule_type"] == row.rule_type for b in BUILTIN_STRUCTURAL_RULES):
                row.enabled = False
                row.updated_at = datetime.now(UTC)
                return True
            await sess.execute(delete(AlertRule).where(AlertRule.id == rule_id))
            return True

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

    async def _get_alert_quotes(
        self,
        symbols: set[str],
        as_of: datetime,
        *,
        max_cached_age: timedelta = _ALERT_QUOTE_MAX_AGE,
    ) -> tuple[dict[str, QuoteSnapshot], set[str]]:
        """仅采用带可核验交易所时刻的新鲜行情，抓取或推算时间不能触发告警。"""
        def is_fresh(
            quote: QuoteSnapshot, reference: datetime, max_age: timedelta = _ALERT_QUOTE_MAX_AGE
        ) -> bool:
            timestamp = quote.exchange_timestamp
            return (
                quote.price > 0
                and timestamp is not None
                and timestamp.tzinfo is not None
                and _alert_timestamp_is_fresh(timestamp, reference, max_age)
            )

        quotes: dict[str, QuoteSnapshot] = {}
        if symbols and self._universe is not None:
            quotes.update({
                symbol: quote
                for symbol, quote in self._universe.get_latest_quotes_map().items()
                if symbol in symbols and is_fresh(quote, as_of, max_cached_age)
            })
        from_frame = set(quotes)
        missing = sorted(symbols - from_frame)
        if missing:
            try:
                clock = asyncio.get_running_loop().time
                requested_at = clock()

                def accept(quote: QuoteSnapshot) -> bool:
                    reference = as_of + timedelta(seconds=clock() - requested_at)
                    return is_fresh(quote, reference)

                fetched, _ = await self._router.fetch_verified_spot_quotes(missing, accept=accept)
                missing_set = set(missing)
                for q in fetched:
                    if (
                        q.symbol in missing_set
                        and accept(q)
                    ):
                        quotes[q.symbol] = q
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"动态预警新鲜行情补拉失败，跳过不可用标的: {exc}")
        return quotes, from_frame

    async def _publish_price_alerts(
        self,
        wl_rows: list[WatchlistItem],
        quote_map: dict[str, QuoteSnapshot],
        now: datetime,
    ) -> list[dict[str, Any]]:
        triggered: list[dict[str, Any]] = []
        self._last_price_alerts = {
            key: since for key, since in self._last_price_alerts.items()
            if now - since < timedelta(minutes=30)
        }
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

            key = (w.id, hit_type, threshold)
            if key in self._last_price_alerts:
                continue
            self._last_price_alerts[key] = now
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
                dedup_key=f"price:{w.symbol}:{hit_type}",
                cooldown_seconds=1800,
            )
            res = await self._notifier.dispatch(payload)
            triggered.append({"type": "price_alert", "symbol": w.symbol, "event": hit_type, "results": res})

        return triggered

    async def run_watchlist_price_alerts(self, now: datetime | None = None) -> dict[str, Any]:
        """Fast watchlist thresholds: no derivatives, technical calculations or full-market pull."""
        dt_cn = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if self._price_alert_lock.locked() or not trading_calendar.is_market_live(dt_cn):
            return {"skipped": True}
        async with self._price_alert_lock:
            if not (await self.get_config()).get("intraday_alert_enabled"):
                return {"skipped": True}
            async with self._db.read_session() as sess:
                rows = list((await sess.execute(
                    select(WatchlistItem).where(
                        (WatchlistItem.alert_above.is_not(None))
                        | (WatchlistItem.alert_below.is_not(None))
                    )
                )).scalars())
            quotes, _ = await self._get_alert_quotes(
                {row.symbol for row in rows}, dt_cn, max_cached_age=timedelta(seconds=5)
            )
            triggered = await self._publish_price_alerts(rows, quotes, dt_cn.astimezone(UTC))
            return {
                "job": "watchlist_price_alerts",
                "triggered_count": len(triggered),
                "triggered": triggered,
                "quote_unavailable_symbols": sorted({row.symbol for row in rows} - quotes.keys()),
            }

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

        async with self._db.session() as sess:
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
            if frame_dt is not None and _alert_timestamp_is_fresh(frame_dt, quote_ref):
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
                                MetricItem(label="分时 VWAP", value=f"{vwap_val:.2f}", trend="warn"),
                                MetricItem(label="偏离 / 持续", value=f"{dist_v:.2f}% · {mins}m", trend="down"),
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
                    atr_stop = round(ref_high - atr_mult * atr14, 3)

            breach_reason = ""
            stop_ref = 0.0
            if hard_stop is not None and q.price <= hard_stop:
                breach_reason = f"跌破硬止损价 ¥{hard_stop:.2f}"
                stop_ref = hard_stop
            elif atr_stop is not None and atr_stop > 0 and q.price <= atr_stop:
                breach_reason = f"跌破 {atr_mult:g}×ATR14 追踪止损位 ¥{atr_stop:.2f}"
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

        # 5. 持仓/自选涨停股买一封单 1 分钟内降幅达到可配置阈值。
        seal_thr = min(0.0, global_thresh.get("limit_up_seal_decay", -50.0))
        for sym in held_syms | watched_syms:
            m = micro_map.get(sym)
            q = quote_map.get(sym)
            if m is None or q is None or q.price <= 0:
                continue
            up_lim, _ = calc_limit_prices(q.prev_close, sym, q.name)
            is_lu = m.is_at_limit_up or (up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0)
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

        # 7. V4 复合结构预警：20 日放量突破 + SuperTrend(10,3) 趋势跌破 + 单日融资骤增
        monitor_syms = list(held_syms | watched_syms)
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
                prev_h20 = float(np.max(h_arr[-21:-1])) if len(h_arr) >= 21 else float(np.max(h_arr[:-1]))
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
                                MetricItem(label="20日高点", value=f"¥{prev_h20:.2f}", trend="neutral"),
                                MetricItem(label="实时量比", value=f"{live_vr:.2f}x", trend="up"),
                            ],
                            markdown_body=f"- **形态触发**：{nm}（{sym}）放量上穿 20 日箱体压力 ¥{prev_h20:.2f}，可结合买前风控体检评估右击质量。",
                            tags=["结构突破", "20日新高", role_txt],
                            action_url=f"{self._web_base}/technical/{sym}",
                            action_label="打开个股作战台",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "breakout_20d", "symbol": sym, "price": q.price, "results": res})

                # 7b. supertrend_break：昨日处于 SuperTrend 多头且现价跌破 SuperTrend(10,3) 生命线
                try:
                    st_line, st_dir = TechnicalEngine._calc_supertrend(h_arr, l_arr, c_arr, period=10, mult=3.0)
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
                                priority=NotifyPriority.P0 if sym in held_syms else NotifyPriority.P1,
                                title=f"趋势破位预警：{nm} ({sym}) 跌破 SuperTrend",
                                summary=f"【{role_txt}】现价 ¥{q.price:.2f} 已有效跌破 SuperTrend(10,3) 趋势生命线 ¥{float(last_st):.2f}，上升趋势结构遭破坏。",
                                metrics=[
                                    MetricItem(label="最新价", value=f"¥{q.price:.2f}", trend="down"),
                                    MetricItem(label="SuperTrend 线", value=f"¥{float(last_st):.2f}", trend="warn"),
                                    MetricItem(label="涨跌幅", value=f"{q.pct_chg:+.2f}%", trend="down"),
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
                                MetricItem(label="加权持仓 PCR", value=f"{float(oi_pcr):.1f}%", trend="down" if is_panic else "warn"),
                                MetricItem(label="净 Gamma(GEX)", value=f"{pulse.get('net_gex_yi', '—')}亿", trend="neutral"),
                            ],
                            markdown_body="- **期权情绪含义**：高 PCR 反映认沽对冲极度拥挤（往往临近恐慌出清）；低 PCR 反映认购极度亢奋（严防追高回落）。",
                            tags=["期权极值", "PCR"],
                            action_url=f"{self._web_base}/options",
                            action_label="打开期权与机构多空",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "option_pcr_extreme", "oi_pcr": oi_pcr, "results": res})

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
                                MetricItem(label="QVIX 最新", value=f"{pulse.get('qvix_value', '—')}", trend="warn"),
                                MetricItem(label="单日涨幅", value=f"+{float(qvix_chg):.1f}%", trend="down"),
                            ],
                            markdown_body="- **风控提示**：波动率急剧扩张时，日内剧烈宽幅洗盘概率大增，请勿盲目加杠杆追高。",
                            tags=["波动率预警", "QVIX"],
                            action_url=f"{self._web_base}/options",
                            action_label="查看 QVIX 波动率",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "qvix_spike", "qvix_chg_pct": qvix_chg, "results": res})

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
                        prod = "IM(中证1000)" if (im_chg is not None and float(im_chg) == worst_chg) else "IF(沪深300)"
                        payload = NotificationPayload(
                            topic="derivatives.cffex_short_surge",
                            priority=NotifyPriority.P1,
                            title=f"中金所机构大幅加空：{prod} 前20席位单日 {worst_chg:+.0f} 手",
                            summary=f"中金所 {prod} 前 20 机构席位单日净多空变动 {worst_chg:+.0f} 手（超阈值 {cffex_thr:.0f} 手），机构对冲压制增强。",
                            metrics=[
                                MetricItem(label="触发品种", value=prod, trend="warn"),
                                MetricItem(label="净单变动", value=f"{worst_chg:+.0f}手", trend="down"),
                            ],
                            markdown_body="- **对冲信号**：机构在股指期货端密集增加空头对冲头寸，请防范次日指数冲高回落与中小盘抽血。",
                            tags=["中金所机构", "净空骤增"],
                            action_url=f"{self._web_base}/options",
                            action_label="查看中金所机构多空",
                        )
                        res = await self._notifier.dispatch(payload)
                        triggered.append({"type": "cffex_short_surge", "net_chg": worst_chg, "results": res})
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"衍生品极端预警巡检跳过: {exc}")

        self._last_runs["intraday_alerts"] = dt_cn.strftime("%Y-%m-%d %H:%M:%S")
        return {
            "job": "intraday_alerts",
            "triggered_count": len(triggered),
            "triggered": triggered,
            "quote_unavailable_symbols": sorted((held_syms | watched_syms) - quote_map.keys()),
        }

    async def run_personal_brief(self, push: bool = True, force: bool = True) -> dict[str, Any]:
        """生成（并可选推送）个人专属自选+持仓盘前/盘后战术作战简报。"""
        cfg = await self.get_config()
        if not force and (not cfg.get("personal_brief_enabled", True) or not trading_calendar.is_trading_day()):
            return {"skipped": True, "reason": "未开启或非交易日"}

        dt_cn = datetime.now(CN_TZ)
        async with self._db.session() as sess:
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
