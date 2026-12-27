"""全市场跨模块深度融合引擎（CrossMarketFusionEngine）。

以华尔街多策略基金（Top-Down × Cross-Asset × Bottom-Up）视角打通 AlphaPulse 全部核心子系统：
1. 六层资金流向与风偏共振/背离雷达（L1 全球宏观与跨境资金 → L2 国家队宽基 ETF → L3 期权与中金所机构衍生品
   → L4 国内 5 维周期温度与宽度 → L5 行业 RRG 轮动与风格剪刀差 → L6 短线游资情绪与微结构）；
2. 事件窗口风险护栏（72h 全球高危宏观日历 + 中金所股指/期权交割日倒计时 + 持仓股隔夜红黄灯公告）；
3. 四层级联风控总闸门 2.0 修正器（将全球尾部风险与事件护栏透明联动到 GATE-01 盘中仓位上限）；
4. 跨层复合共振/背离预警规则评估（供 AutomationAlertEngine 统一推送与首页驾驶舱提示）。

设计约束：
- 所有核心量化打分逻辑为纯确定性静态函数（无外部 I/O），便于 100% 单元测试覆盖；
- 在线聚合严格遵循「热缓存优先 + asyncio.wait_for 超时隔离 + 局部缺失优雅降级」，绝不阻塞首页或盘中主链路。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.core.calendar import CN_TZ
from app.engines.macro_timing import _days_to_cffex_settlement

if TYPE_CHECKING:
    from app.core.policy_registry import PolicyRegistry
    from app.engines.global_macro import GlobalMacroEngine
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.options_derivatives import OptionsDerivativesEngine
    from app.engines.short_term import ShortTermEngine
    from app.engines.trend_sides import TrendAndSidesEngine
    from app.engines.universe import MarketUniverseEngine
    from app.storage.cache import MemoryTTLCache
    from app.storage.db import DatabaseManager
    from app.storage.lake import MarketDataLake

from .cross_market_fusion_common import _HIGH_IMPACT_EVENT_KEYWORDS as _HIGH_IMPACT_EVENT_KEYWORDS
from .cross_market_fusion_common import _clamp as _clamp
from .cross_market_fusion_common import _parse_event_dt as _parse_event_dt
from .cross_market_fusion_common import _safe_float as _safe_float
from .cross_market_fusion_common import _stance_from_score as _stance_from_score
from .cross_market_fusion_holdings import CrossMarketFusionEngineHoldingsMixin
from .cross_market_fusion_hologram import CrossMarketFusionEngineHologramMixin
from .cross_market_fusion_resonance import CrossMarketFusionEngineResonanceMixin
from .cross_market_fusion_screening import CrossMarketFusionEngineScreeningMixin


class CrossMarketFusionEngine(
    CrossMarketFusionEngineResonanceMixin,
    CrossMarketFusionEngineHoldingsMixin,
    CrossMarketFusionEngineHologramMixin,
    CrossMarketFusionEngineScreeningMixin,
):
    """跨模块全维数据融合与决策总控引擎。"""

    def __init__(
        self,
        *,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        global_macro_engine: GlobalMacroEngine | None = None,
        macro_engine: MacroTimingEngine | None = None,
        options_engine: OptionsDerivativesEngine | None = None,
        trend_sides_engine: TrendAndSidesEngine | None = None,
        short_term_engine: ShortTermEngine | None = None,
        universe_engine: MarketUniverseEngine | None = None,
        risk_engine: Any | None = None,
        technical_engine: Any | None = None,
        market_sync: Any | None = None,
        policy_registry: PolicyRegistry | None = None,
    ) -> None:
        self._policy = policy_registry
        self._lake = lake
        self._db = db
        self._cache = cache
        self._global_macro = global_macro_engine
        self._macro = macro_engine
        self._options = options_engine
        self._trend_sides = trend_sides_engine
        self._short_term = short_term_engine
        self._universe = universe_engine
        self._risk = risk_engine
        self._tech = technical_engine
        self._market_sync = market_sync

    # =========================================================================
    # 1. 事件窗口风险护栏（72h 高危全球日历 + 中金所交割日 + 持仓红灯公告）
    # =========================================================================
    @staticmethod
    def evaluate_event_risk_guard_deterministic(
        *,
        calendar_events: list[dict[str, Any]],
        holding_announcements: list[dict[str, Any]],
        today: date | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """确定性计算事件风险护栏等级、事件明细与建议仓位折扣。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        ref_day = today or dt_now.date()
        window_end = dt_now + timedelta(hours=72)
        window_start = dt_now - timedelta(hours=3)

        upcoming_macro: list[dict[str, Any]] = []
        imminent_24h = 0
        for ev in calendar_events or []:
            name = str(ev.get("event_name") or "").strip()
            if not name:
                continue
            imp = str(ev.get("importance") or "B").strip().upper()
            is_kw = any(k.upper() in name.upper() for k in _HIGH_IMPACT_EVENT_KEYWORDS)
            is_high = imp in {"S", "A", "3", "HIGH", "★3", "★★★"} or is_kw
            if not is_high:
                continue
            ev_dt = _parse_event_dt(ev.get("event_time"))
            if ev_dt is None or not (window_start <= ev_dt <= window_end):
                continue
            hours_away = round((ev_dt - dt_now).total_seconds() / 3600.0, 1)
            if hours_away <= 24.0:
                imminent_24h += 1
            upcoming_macro.append(
                {
                    "event_id": str(ev.get("event_id") or ""),
                    "event_time": ev_dt.strftime("%Y-%m-%d %H:%M"),
                    "country": str(ev.get("country") or ""),
                    "event_name": name,
                    "importance": "S" if imp == "S" else ("A" if imp in {"A", "3", "HIGH"} or is_kw else imp),
                    "hours_away": hours_away,
                }
            )
        upcoming_macro.sort(key=lambda x: x["hours_away"])

        # 中金所股指期货/期权交割日倒计时（每月第三个周五）
        settle_date, settle_days = _days_to_cffex_settlement(ref_day, roll_delivery_week=False)
        is_delivery_window = settle_days <= 2

        red_holdings = [a for a in (holding_announcements or []) if str(a.get("risk_level")) == "red"]
        yellow_holdings = [
            a for a in (holding_announcements or []) if str(a.get("risk_level")) == "yellow"
        ]

        def _fmt_ev_title(ev: dict[str, Any]) -> str:
            c = str(ev.get("country") or "").strip()
            n = str(ev.get("event_name") or "").strip()
            if not c or (n and n.startswith(c)):
                return n or c
            return f"{c} {n}"

        reasons: list[str] = []
        penalty_pct = 0
        if imminent_24h > 0:
            penalty_pct += 15 if imminent_24h >= 2 else 10
            top_ev = upcoming_macro[0]
            reasons.append(
                f"未来24h内有 {imminent_24h} 项重磅宏观事件（最近：{_fmt_ev_title(top_ev)}，{top_ev['hours_away']:+.1f}h）"
            )
        elif upcoming_macro:
            top_ev = upcoming_macro[0]
            reasons.append(
                f"未来72h关注宏观事件：{_fmt_ev_title(top_ev)}（{top_ev['event_time'][5:]}）"
            )

        if is_delivery_window:
            penalty_pct += 8 if settle_days == 0 else 5
            reasons.append(
                f"临近中金所股指交割日（{settle_date.isoformat()}，余 {settle_days} 天），警惕尾盘移仓与期权 Pinning 波动"
            )

        if red_holdings:
            penalty_pct += min(20, len(red_holdings) * 10)
            syms = "、".join(
                dict.fromkeys(str(x.get("name") or x.get("symbol") or "") for x in red_holdings[:3])
            )
            reasons.append(f"持仓股存在 {len(red_holdings)} 条红灯高危公告（{syms}），优先处理个股雷区")
        elif yellow_holdings:
            penalty_pct += 5
            reasons.append(f"持仓股存在 {len(yellow_holdings)} 条黄灯关注公告，注意开盘波动")

        penalty_pct = min(35, penalty_pct)
        if penalty_pct >= 20 or len(red_holdings) > 0:
            level = "high_alert"
            level_label = "高危事件护栏"
        elif penalty_pct >= 8 or len(upcoming_macro) > 0:
            level = "elevated"
            level_label = "事件波动警戒"
        else:
            level = "normal"
            level_label = "事件窗口平稳"

        return {
            "level": level,
            "level_label": level_label,
            "position_penalty_pct": penalty_pct,
            "imminent_24h_macro_count": imminent_24h,
            "upcoming_macro_events": upcoming_macro[:6],
            "cffex_settlement": {
                "date": settle_date.isoformat(),
                "days_remaining": settle_days,
                "is_delivery_window": is_delivery_window,
            },
            "holding_risk_announcements": {
                "red_count": len(red_holdings),
                "yellow_count": len(yellow_holdings),
                "items": (red_holdings + yellow_holdings)[:5],
            },
            "reasons": reasons or ["未来 72h 暂无重磅宏观撞期或持仓红灯公告，事件窗口平稳"],
        }
