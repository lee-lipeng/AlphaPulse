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
from app.core.config_center import RuntimeConfigCenter, runtime_config_center
from app.operations.scope import observing

if TYPE_CHECKING:

    from app.engines.cross_market_fusion import CrossMarketFusionEngine
from app.core.symbol import normalize_symbol
from app.engines.etf_national import NationalEtfEngine
from app.engines.short_term import ShortTermEngine
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.notifiers.dispatcher import NotifierDispatcher
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.models import AlertRule, SystemSetting, WatchlistItem

if TYPE_CHECKING:
    from app.engines.intraday_strategy import IntradayStrategyEngine
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.options_derivatives import OptionsDerivativesEngine
    from app.engines.risk_radar import RiskRadarEngine
    from app.engines.trade_advisor import TradeAdvisorEngine
    from app.engines.universe import MarketUniverseEngine

from .automation_brief import AutomationAlertEngineBriefMixin
from .automation_common import _ALERT_QUOTE_CLOCK_SKEW as _ALERT_QUOTE_CLOCK_SKEW
from .automation_common import _ALERT_QUOTE_MAX_AGE as _ALERT_QUOTE_MAX_AGE
from .automation_common import _SETTING_KEY as _SETTING_KEY
from .automation_common import BUILTIN_STRUCTURAL_RULES as BUILTIN_STRUCTURAL_RULES
from .automation_common import DEFAULT_AUTOMATION_CONFIG as DEFAULT_AUTOMATION_CONFIG
from .automation_common import _alert_timestamp_is_fresh as _alert_timestamp_is_fresh
from .automation_common import _parse_composite_and_spec as _parse_composite_and_spec
from .automation_common import evaluate_composite_and_rule as evaluate_composite_and_rule
from .automation_intraday import AutomationAlertEngineIntradayMixin
from .automation_micro import AutomationAlertEngineMicroMixin


class AutomationAlertEngine(
    AutomationAlertEngineMicroMixin,
    AutomationAlertEngineIntradayMixin,
    AutomationAlertEngineBriefMixin,
):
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
        fusion_engine: CrossMarketFusionEngine | None = None,
        policy_registry: Any = None,
        runtime_config: RuntimeConfigCenter | None = None,
    ) -> None:
        self._policy = policy_registry
        self._runtime_config = runtime_config or runtime_config_center
        self._fusion = fusion_engine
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
        self._last_runs: dict[str, str] = {}
        # OPT-26：追踪持仓股连续有效跌破 VWAP -1.5% 的起始时刻（>= 10 分钟才触发，跨日自动清空）
        self._below_vwap_since: dict[str, datetime] = {}
        self._below_vwap_date: str = ""
        self._prev_lu_state: dict[str, str] = {}  # symbol -> "sealed" | "broken" | "limit_down" | "normal"
        self._prev_lu_date: str = ""
        self._builtin_rules_seeded: bool = False
        self._seed_rules_lock = asyncio.Lock()
        self._intraday_poll_lock = asyncio.Lock()
        self._price_alert_lock = asyncio.Lock()
        self._micro_alert_lock = asyncio.Lock()
        self._news_sync_lock = asyncio.Lock()
        from collections import OrderedDict as _OrderedDict

        self._seen_s_news_ids: _OrderedDict[int, None] = _OrderedDict()
        self._last_price_alerts: dict[tuple[int, str, float], datetime] = {}
        # 全局 '*' 规则命中的单票冷却记录保留在内存（按时间惰性裁剪上限 4000，防长周期内存泄漏）
        self._runtime_rule_cooldowns: dict[tuple[str, str], datetime] = {}

    async def _ensure_builtin_alert_rules(self) -> list[AlertRule]:
        """初始化并返回零配置盘中动态结构预警规则（并发加锁 + 冲突容错，杜绝首次访问 409）。"""
        if not self._builtin_rules_seeded and not observing.get():
            async with self._seed_rules_lock:
                if not self._builtin_rules_seeded and not observing.get():
                    from sqlalchemy.exc import IntegrityError

                    try:
                        async with self._db.session() as sess:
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
                    except IntegrityError:
                        # 多进程/并发初始化时唯一索引冲突直接忽略，后续只读即可
                        pass
                    self._builtin_rules_seeded = True
        async with self._db.read_session() as sess:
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
                effective_cd = max(
                    1,
                    int(global_rule.cooldown_minutes)
                    if (global_rule is not None and global_rule.cooldown_minutes)
                    else cooldown_minutes,
                )
                cd_key = (symbol, rule_type)
                last_mem = self._runtime_rule_cooldowns.get(cd_key)
                if last_mem is not None and (now_dt - last_mem) < timedelta(minutes=effective_cd):
                    return False
                self._runtime_rule_cooldowns[cd_key] = now_dt
                if global_rule is not None:
                    global_rule.last_triggered_at = now_dt
                    global_rule.updated_at = now_dt
        return True

    @staticmethod
    def _resolve_rule_threshold(
        all_rules: list[AlertRule], symbol: str, rule_type: str, default_val: float
    ) -> float:
        """优先读取个股自定义规则阈值，未配置时回退全局 '*' 阈值，解决单票规则阈值不生效问题。"""
        global_val: float | None = None
        for r in all_rules:
            if r.rule_type != rule_type:
                continue
            if r.symbol == symbol:
                return float(r.threshold)
            if r.symbol == "*":
                global_val = float(r.threshold)
        return global_val if global_val is not None else default_val

    async def get_config(self) -> dict[str, Any]:
        """读取持久化自动推送配置。"""
        async with self._db.read_session() as sess:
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
        async with self._db.read_session() as sess:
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
        note: str | None = None,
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
                    note=(note or "").strip(),
                    created_at=now_dt,
                    updated_at=now_dt,
                )
                sess.add(row)
                await sess.flush()
            else:
                row.threshold = float(threshold)
                row.enabled = bool(enabled)
                row.cooldown_minutes = max(1, int(cooldown_minutes))
                if note is not None:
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
        max_cached_age: timedelta | None = None,
    ) -> tuple[dict[str, QuoteSnapshot], set[str]]:
        """仅采用带可核验交易所时刻的新鲜行情，抓取或推算时间不能触发告警。"""
        age = timedelta(seconds=self._runtime_config.current.runtime_profiles.alert_quote_max_age_seconds)
        max_cached_age = min(max_cached_age, age) if max_cached_age is not None else age

        def is_fresh(
            quote: QuoteSnapshot, reference: datetime, max_age: timedelta = age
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
