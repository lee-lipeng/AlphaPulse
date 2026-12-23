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

import asyncio
import json
import math
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.engines.macro_timing import _days_to_cffex_settlement
from app.storage.models import (
    CorporateAnnouncement,
    GlobalMacroICReport,
    NewsArticle,
    PortfolioPosition,
    Security,
    SecurityConcept,
)

if TYPE_CHECKING:
    from app.engines.global_macro import GlobalMacroEngine
    from app.engines.macro_timing import MacroTimingEngine
    from app.engines.options_derivatives import OptionsDerivativesEngine
    from app.engines.short_term import ShortTermEngine
    from app.engines.trend_sides import TrendAndSidesEngine
    from app.engines.universe import MarketUniverseEngine
    from app.storage.cache import MemoryTTLCache
    from app.storage.db import DatabaseManager
    from app.storage.lake import MarketDataLake

_HIGH_IMPACT_EVENT_KEYWORDS = (
    "FOMC",
    "美联储",
    "利率决议",
    "CPI",
    "核心PCE",
    "PCE",
    "非农",
    "失业率",
    "GDP",
    "日本央行",
    "日央行",
    "BOJ",
    "欧央行",
    "ECB",
    "LPR",
    "社融",
    "PMI",
    "鲍威尔",
    "议息",
)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _parse_event_dt(raw: Any) -> datetime | None:
    """将经济日历时间字符串解析为北京时间（CN_TZ），正确转换带 Z 或时区偏移的 ISO 时间。"""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        iso_dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if iso_dt.tzinfo is not None:
            return iso_dt.astimezone(CN_TZ)
        return iso_dt.replace(tzinfo=CN_TZ)
    except ValueError:
        pass
    cleaned = text.replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(cleaned[: len(fmt) + 2].strip(), fmt)
            return dt.replace(tzinfo=CN_TZ)
        except ValueError:
            continue
    return None


def _stance_from_score(score: float) -> tuple[str, str]:
    """将 [-100, +100] 动能分映射为标准方向代码与中文标签。"""
    if score >= 30.0:
        return "bullish", "明显偏多"
    if score >= 10.0:
        return "mild_bull", "温和偏多"
    if score <= -30.0:
        return "bearish", "明显承压"
    if score <= -10.0:
        return "mild_bear", "温和偏空"
    return "neutral", "中性均衡"


class CrossMarketFusionEngine:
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
    ) -> None:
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

    # =========================================================================
    # 2. 六层全市场资金与风偏共振/背离雷达（纯确定性核心）
    # =========================================================================
    @classmethod
    def compute_cross_layer_resonance_deterministic(
        cls,
        *,
        global_macro: dict[str, Any] | None = None,
        five_dim: dict[str, Any] | None = None,
        options_pulse: dict[str, Any] | None = None,
        futures_basis: list[dict[str, Any]] | None = None,
        rrg_items: list[dict[str, Any]] | None = None,
        style_scissors_diff: float | None = None,
        sentiment_pack: dict[str, Any] | None = None,
        event_guard: dict[str, Any] | None = None,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        """将 6 层跨市场资金与风险偏好标准化到 [-100, +100]，自动诊断共振与背离拐点。"""
        gm = global_macro or {}
        fd = five_dim or {}
        opt = options_pulse or {}
        sent = (sentiment_pack or {}).get("sentiment") or {}
        rrg = rrg_items or []

        layers: list[dict[str, Any]] = []

        # --- L1: 全球宏观与跨境资金 ---
        gm_banner = gm.get("banner") or {}
        gm_rates = (gm.get("rates") or {}).get("us10y_decomposition") or {}
        gm_rc = (gm.get("cycle_risk") or {}).get("recession_credit_radar") or {}
        gm_flows = gm.get("flows_positioning") or {}
        gm_etfs = gm_flows.get("global_etf_flows") or []
        gm_alerts = gm.get("black_swan_alerts") or []

        open_rai = _safe_float(gm_banner.get("open_rai_score"))
        real_tips = _safe_float(gm_rates.get("real_10y_tips"))
        vix = _safe_float(gm_rc.get("vix"))
        yen_carry = _safe_float(gm_banner.get("yen_carry_score"))
        fxi_row = next(
            (e for e in gm_etfs if str(e.get("symbol") or e.get("code") or "").upper() == "FXI"),
            None,
        )
        kweb_row = next(
            (e for e in gm_etfs if str(e.get("symbol") or e.get("code") or "").upper() == "KWEB"),
            None,
        )
        fxi_20d = _safe_float((fxi_row or {}).get("ret_20d") if (fxi_row or {}).get("ret_20d") is not None else (fxi_row or {}).get("ret_20d_pct"))
        kweb_20d = _safe_float((kweb_row or {}).get("ret_20d") if (kweb_row or {}).get("ret_20d") is not None else (kweb_row or {}).get("ret_20d_pct"))

        l1_available = any(x is not None for x in (open_rai, real_tips, vix, fxi_20d, kweb_20d))
        l1_score = 0.0
        l1_metrics: list[str] = []
        if open_rai is not None:
            l1_score += _clamp(open_rai * 24.0, -40.0, 40.0)
            l1_metrics.append(f"Open-RAI {open_rai:+.2f}")
        if real_tips is not None:
            # 10Y TIPS 越高于 2.0%，对风险资产折现压制越重
            l1_score += _clamp((2.0 - real_tips) * 26.0, -30.0, 22.0)
            l1_metrics.append(f"10Y TIPS {real_tips:.2f}%")
        if vix is not None:
            if vix >= 28.0:
                l1_score -= min(30.0, (vix - 22.0) * 2.5)
            elif vix <= 15.0:
                l1_score += 10.0
            l1_metrics.append(f"VIX {vix:.1f}")
        if yen_carry is not None and yen_carry >= 65.0:
            l1_score -= min(22.0, (yen_carry - 60.0) * 0.7)
            l1_metrics.append(f"日元套息脆弱度 {yen_carry:.0f}")
        china_offshore_vals = [x for x in (fxi_20d, kweb_20d) if x is not None]
        if china_offshore_vals:
            avg_cn_etf = sum(china_offshore_vals) / len(china_offshore_vals)
            l1_score += _clamp(avg_cn_etf * 3.5, -28.0, 28.0)
            l1_metrics.append(f"海外中国ETF 20D {avg_cn_etf:+.1f}%")
        if gm_alerts:
            p0_alerts = sum(1 for a in gm_alerts if str(a.get("severity") or "").upper() in {"P0", "CRITICAL"})
            p1_alerts = sum(1 for a in gm_alerts if str(a.get("severity") or "").upper() in {"P1", "HIGH"})
            l1_score -= min(28.0, p0_alerts * 12.0 + p1_alerts * 7.0)
        l1_score = round(_clamp(l1_score, -100.0, 100.0), 1) if l1_available else 0.0
        l1_stance, l1_label = _stance_from_score(l1_score)
        layers.append(
            {
                "layer_id": "global_cross_border",
                "rank": 1,
                "name": "L1 全球宏观与跨境外资",
                "short_name": "全球/外资",
                "route": "/global-macro",
                "available": l1_available,
                "score": l1_score,
                "stance": l1_stance,
                "stance_label": l1_label if l1_available else "待同步",
                "summary": " · ".join(l1_metrics[:4]) or "全球宏观序列尚未同步",
                "key_value": f"RAI {open_rai:+.2f}" if open_rai is not None else (f"VIX {vix:.1f}" if vix is not None else "—"),
                "raw": {
                    "quadrant": gm_banner.get("cycle_quadrant_label"),
                    "open_rai": open_rai,
                    "real_10y_tips": real_tips,
                    "vix": vix,
                    "yen_carry_score": yen_carry,
                    "fxi_20d_pct": fxi_20d,
                    "kweb_20d_pct": kweb_20d,
                    "black_swan_count": len(gm_alerts),
                },
            }
        )

        # --- L2: 国家队与宽基 ETF 官方资金流 ---
        dims = fd.get("dimensions") or []
        etf_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"national_etf", "etf_flow"}),
            None,
        )
        etf_5d_yi = _safe_float((etf_dim or {}).get("raw_value"))
        if etf_5d_yi is None:
            etf_5d_yi = _safe_float(fd.get("etf_5d_flow_yi"))
        etf_temp = _safe_float((etf_dim or {}).get("temperature"))
        l2_available = etf_dim is not None and str(etf_dim.get("signal") or "") != "待同步"
        if etf_5d_yi is not None:
            l2_score = round(_clamp(etf_5d_yi * 0.55, -100.0, 100.0), 1)
        elif l2_available and etf_temp is not None:
            # 5 维温度里：国家队大额净申购 -> 温度低(左侧托底)，因此取反映射为资金看多动能
            l2_score = round(_clamp((50.0 - etf_temp) * 2.0, -100.0, 100.0), 1)
        else:
            l2_score = 0.0
        l2_stance, l2_label = _stance_from_score(l2_score)
        layers.append(
            {
                "layer_id": "national_etf",
                "rank": 2,
                "name": "L2 国家队与宽基 ETF 申赎",
                "short_name": "国家队ETF",
                "route": "/national-etf",
                "available": l2_available,
                "score": l2_score,
                "stance": l2_stance,
                "stance_label": l2_label if l2_available else "待同步",
                "summary": str((etf_dim or {}).get("detail") or "核心宽基 ETF 官方份额尚未同步"),
                "key_value": f"{etf_5d_yi:+.1f}亿" if etf_5d_yi is not None else str((etf_dim or {}).get("signal") or "—"),
                "raw": {
                    "etf_5d_flow_yi": etf_5d_yi,
                    "signal": (etf_dim or {}).get("signal"),
                },
            }
        )

        # --- L3: 期权与中金所机构衍生品博弈 ---
        oi_pcr = _safe_float(opt.get("oi_pcr"))
        net_gex_yi = _safe_float(opt.get("net_gex_yi"))
        cffex_im_chg = _safe_float(opt.get("cffex_im_net_chg"))
        cffex_if_chg = _safe_float(opt.get("cffex_if_net_chg"))
        cffex_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"cffex_inst", "cffex"}),
            None,
        )
        opt_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"option_sentiment", "options"}),
            None,
        )
        im_row = next((r for r in (futures_basis or []) if r.get("contract") == "IM0"), None)
        im_basis = _safe_float((im_row or {}).get("annualized_basis_pct"))

        l3_available = any(
            x is not None for x in (oi_pcr, net_gex_yi, cffex_im_chg, cffex_if_chg, im_basis)
        ) or (cffex_dim is not None and str(cffex_dim.get("signal") or "") != "待同步")
        l3_score = 0.0
        l3_parts: list[str] = []
        if cffex_im_chg is not None or cffex_if_chg is not None:
            inst_net = (cffex_im_chg or 0.0) + (cffex_if_chg or 0.0)
            l3_score += _clamp(inst_net / 120.0, -45.0, 45.0)
            l3_parts.append(f"中金所机构净变 {inst_net:+.0f}手")
        elif cffex_dim is not None and str(cffex_dim.get("signal") or "") != "待同步":
            t_cf = _safe_float(cffex_dim.get("temperature"))
            if t_cf is not None:
                l3_score += _clamp((50.0 - t_cf) * 1.1, -40.0, 40.0)
            l3_parts.append(str(cffex_dim.get("signal")))
        if net_gex_yi is not None:
            l3_score += _clamp(net_gex_yi * 10.0, -25.0, 20.0)
            l3_parts.append(f"期权Net GEX {net_gex_yi:+.2f}亿")
        if oi_pcr is not None:
            # 极高 PCR (>95%) 往往代表卖沽护盘/恐慌临近反转，偏右侧保护；极低 (<55%) 为认购过热
            if oi_pcr >= 95.0:
                l3_score += 12.0
            elif oi_pcr <= 55.0:
                l3_score -= 12.0
            l3_parts.append(f"持仓PCR {oi_pcr:.1f}%")
        elif opt_dim is not None and str(opt_dim.get("signal") or "") != "待同步":
            l3_parts.append(str(opt_dim.get("signal")))
        if im_basis is not None:
            l3_score += _clamp((im_basis + 6.0) * 2.2, -25.0, 20.0)
            l3_parts.append(f"IM年化基差 {im_basis:+.1f}%")

        l3_score = round(_clamp(l3_score, -100.0, 100.0), 1) if l3_available else 0.0
        l3_stance, l3_label = _stance_from_score(l3_score)
        layers.append(
            {
                "layer_id": "derivatives_inst",
                "rank": 3,
                "name": "L3 期权与中金所机构博弈",
                "short_name": "期权/期指",
                "route": "/options",
                "available": l3_available,
                "score": l3_score,
                "stance": l3_stance,
                "stance_label": l3_label if l3_available else "待同步",
                "summary": " · ".join(l3_parts[:4]) or "期权/中金所机构数据待同步",
                "key_value": (
                    f"GEX {net_gex_yi:+.2f}亿"
                    if net_gex_yi is not None
                    else (f"IM {im_basis:+.1f}%" if im_basis is not None else "—")
                ),
                "raw": {
                    "oi_pcr": oi_pcr,
                    "net_gex_yi": net_gex_yi,
                    "cffex_im_net_chg": cffex_im_chg,
                    "cffex_if_net_chg": cffex_if_chg,
                    "im_basis_annualized_pct": im_basis,
                },
            }
        )

        # --- L4: 国内 5 维周期估值与市场宽度（左侧性价比视角） ---
        comp_temp = _safe_float(
            fd.get("temperature_score")
            if fd.get("temperature_score") is not None
            else fd.get("composite_temperature")
        )
        zone_lbl = str(fd.get("regime_label") or fd.get("zone_label") or "")
        breadth_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"breadth", "market_breadth"}),
            None,
        )
        erp_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"macro_erp", "erp_valuation", "erp"}),
            None,
        )
        l4_available = comp_temp is not None
        # 周期温度：低温度(<35)=极佳赔率/黄金坑(+score)；高温度(>75)=拥挤过热(-score)
        l4_score = round(_clamp((50.0 - comp_temp) * 1.8, -100.0, 100.0), 1) if comp_temp is not None else 0.0
        l4_stance, l4_label = _stance_from_score(l4_score)
        if comp_temp is not None:
            if comp_temp <= 30.0:
                l4_label = "冰点赔率极佳"
            elif comp_temp >= 75.0:
                l4_label = "过热拥挤警戒"
        l4_parts: list[str] = []
        if comp_temp is not None:
            l4_parts.append(f"5维温度 {comp_temp:.1f}° ({zone_lbl})")
        if breadth_dim and breadth_dim.get("detail"):
            l4_parts.append(str(breadth_dim["detail"]).split("(")[0].strip())
        if erp_dim and erp_dim.get("signal") and erp_dim.get("signal") != "待同步":
            l4_parts.append(f"ERP:{erp_dim['signal']}")
        layers.append(
            {
                "layer_id": "domestic_cycle",
                "rank": 4,
                "name": "L4 国内周期温度与估值宽度",
                "short_name": "周期/宽度",
                "route": "/trend",
                "available": l4_available,
                "score": l4_score,
                "stance": l4_stance,
                "stance_label": l4_label if l4_available else "待同步",
                "summary": " · ".join(l4_parts[:3]) or "5维周期共振尚未计算",
                "key_value": f"{comp_temp:.1f}°" if comp_temp is not None else "—",
                "raw": {
                    "composite_temperature": comp_temp,
                    "zone_label": zone_lbl,
                },
            }
        )

        # --- L5: 行业 RRG 轮动与风格扩散 ---
        l5_available = len(rrg) > 0
        leading_cnt = sum(1 for r in rrg if str(r.get("quadrant") or "").strip().lower() == "leading")
        improving_cnt = sum(1 for r in rrg if str(r.get("quadrant") or "").strip().lower() == "improving")
        lagging_cnt = sum(1 for r in rrg if str(r.get("quadrant") or "").strip().lower() == "lagging")
        crowded_cnt = sum(1 for r in rrg if r.get("crowding_alert"))
        if l5_available:
            bull_ratio = (leading_cnt + improving_cnt * 0.7) / max(1, len(rrg))
            l5_score = round(_clamp((bull_ratio - 0.45) * 165.0 - crowded_cnt * 4.0, -100.0, 100.0), 1)
            top_inds = [
                str(r.get("industry"))
                for r in rrg
                if str(r.get("quadrant") or "").strip().lower() == "leading"
            ][:3]
            l5_summary = (
                f"领先 {leading_cnt} / 改善 {improving_cnt} / 落后 {lagging_cnt} 行业"
                + (f" · 领涨：{'/'.join(top_inds)}" if top_inds else "")
                + (f" · 拥挤预警 {crowded_cnt} 个" if crowded_cnt > 0 else "")
            )
            l5_kv = f"强行业 {leading_cnt + improving_cnt}/{len(rrg)}"
        else:
            l5_score = 0.0
            l5_summary = "行业 RRG 轮动数据尚未同步"
            l5_kv = "—"
        if style_scissors_diff is not None and l5_available:
            l5_summary += f" · 大小盘差 {style_scissors_diff:+.2f}%"
        l5_stance, l5_label = _stance_from_score(l5_score)
        layers.append(
            {
                "layer_id": "sector_rrg",
                "rank": 5,
                "name": "L5 行业 RRG 轮动与主线宽度",
                "short_name": "行业RRG",
                "route": "/trend",
                "available": l5_available,
                "score": l5_score,
                "stance": l5_stance,
                "stance_label": l5_label if l5_available else "待同步",
                "summary": l5_summary,
                "key_value": l5_kv,
                "raw": {
                    "total_industries": len(rrg),
                    "leading_count": leading_cnt,
                    "improving_count": improving_cnt,
                    "lagging_count": lagging_cnt,
                    "crowded_count": crowded_cnt,
                    "style_scissors_diff": style_scissors_diff,
                },
            }
        )

        # --- L6: 短线游资情绪与微结构 ---
        sent_score = _safe_float(sent.get("score"))
        broken_rate = _safe_float(sent.get("broken_board_rate"))
        limit_up_cnt = int(sent.get("limit_up_count") or 0)
        limit_down_cnt = int(sent.get("limit_down_count") or 0)
        max_board = int(sent.get("max_continuous_boards") or sent.get("max_board") or 0)
        l6_available = sent_score is not None
        if l6_available and sent_score is not None:
            l6_raw = (sent_score - 50.0) * 1.9
            if broken_rate is not None and broken_rate >= 35.0:
                l6_raw -= (broken_rate - 30.0) * 1.2
            if limit_down_cnt >= 15:
                l6_raw -= min(30.0, (limit_down_cnt - 10) * 1.5)
            l6_score = round(_clamp(l6_raw, -100.0, 100.0), 1)
            l6_summary = (
                f"情绪分 {sent_score:.0f} ({sent.get('stage') or ''}) · 涨停 {limit_up_cnt} / 跌停 {limit_down_cnt}"
                + (f" · 炸板率 {broken_rate:.1f}%" if broken_rate is not None else "")
                + (f" · 最高 {max_board} 板" if max_board > 0 else "")
            )
            l6_kv = f"{sent_score:.0f}分"
        else:
            l6_score = 0.0
            l6_summary = "短线连板与情绪数据待同步"
            l6_kv = "—"
        l6_stance, l6_label = _stance_from_score(l6_score)
        layers.append(
            {
                "layer_id": "short_term_sentiment",
                "rank": 6,
                "name": "L6 短线游资情绪与连板微结构",
                "short_name": "短线情绪",
                "route": "/sentiment",
                "available": l6_available,
                "score": l6_score,
                "stance": l6_stance,
                "stance_label": l6_label if l6_available else "待同步",
                "summary": l6_summary,
                "key_value": l6_kv,
                "raw": {
                    "sentiment_score": sent_score,
                    "stage": sent.get("stage"),
                    "limit_up_count": limit_up_cnt,
                    "limit_down_count": limit_down_cnt,
                    "broken_board_rate": broken_rate,
                    "max_board": max_board,
                },
            }
        )

        # --- 跨层共振与背离模式自动诊断 ---
        available_layers = [x for x in layers if x["available"]]
        # 加权综合共振分（L1 22% / L2 16% / L3 20% / L4 14% / L5 13% / L6 15%，按可用层重新归一化）
        weights = {
            "global_cross_border": 0.22,
            "national_etf": 0.16,
            "derivatives_inst": 0.20,
            "domestic_cycle": 0.14,
            "sector_rrg": 0.13,
            "short_term_sentiment": 0.15,
        }
        w_sum = sum(weights[x["layer_id"]] for x in available_layers)
        composite_score = (
            round(sum(x["score"] * weights[x["layer_id"]] for x in available_layers) / w_sum, 1)
            if w_sum > 0
            else 0.0
        )

        bull_layers = sum(1 for x in available_layers if x["score"] >= 18.0)
        bear_layers = sum(1 for x in available_layers if x["score"] <= -18.0)

        divergences: list[dict[str, Any]] = []
        # 模式 1：机构/国家队左侧托底共振
        if (
            l6_available
            and l6_score <= -15.0
            and ((l2_available and l2_score >= 22.0) or (l4_available and l4_score >= 30.0))
            and (l3_available and l3_score >= 12.0)
        ):
            divergences.append(
                {
                    "code": "BOTTOM_INSTITUTIONAL_ACCUMULATION",
                    "severity": "opportunity",
                    "title": "机构/国家队左侧托底背离共振",
                    "detail": (
                        f"短线情绪偏冷（{l6_score:+.0f}），但国家队/周期赔率与期权期指机构同步转多"
                        f"（L2 {l2_score:+.0f} / L3 {l3_score:+.0f}），具备高胜率左侧低吸与反抽基础。"
                    ),
                    "action": "分批布局宽基 ETF、红利权重及 RRG 改善象限核心资产，避免在恐慌末端割肉。",
                }
            )

        # 模式 2：游资亢奋 vs 机构/宏观高位派发背离
        if (
            l6_available
            and l6_score >= 25.0
            and ((l3_available and l3_score <= -22.0) or (l1_available and l1_score <= -28.0))
        ):
            divergences.append(
                {
                    "code": "TOP_DISTRIBUTION_DIVERGENCE",
                    "severity": "warning",
                    "title": "短线亢奋 vs 机构/宏观高位派发背离",
                    "detail": (
                        f"短线游资情绪偏热（L6 {l6_score:+.0f}），但衍生品机构对冲加空或全球宏观显著转冷"
                        f"（L3 {l3_score:+.0f} / L1 {l1_score:+.0f}），谨防高位退潮与负 Gamma 踩踏。"
                    ),
                    "action": "收缩后排追涨与高位接力，兑现高弹性盈利仓位，保留核心底仓并收紧移动止盈。",
                }
            )

        # 模式 3：内外资剪刀差分裂（政策托底 vs 外资承压）
        if l2_available and l1_available and l2_score >= 22.0 and l1_score <= -22.0:
            divergences.append(
                {
                    "code": "DOMESTIC_VS_FOREIGN_SPLIT",
                    "severity": "caution",
                    "title": "内资托底 vs 海外/跨境资金承压分裂",
                    "detail": (
                        f"国家队宽基 ETF 护盘明显（L2 {l2_score:+.0f}），但全球流动性/海外中国资产偏弱"
                        f"（L1 {l1_score:+.0f}），市场易呈现指数稳、外资重仓成长承压的分化格局。"
                    ),
                    "action": "结构上偏向内需红利、央国企权重与自主可控，控制港股科技及高外资占比权重。",
                }
            )

        # 模式 4：全链路多头共振
        if bull_layers >= 4 and bear_layers == 0:
            divergences.append(
                {
                    "code": "FULL_SPECTRUM_BULL_RESONANCE",
                    "severity": "opportunity",
                    "title": "全链路多头共振主升窗口",
                    "detail": f"6 层中有 {bull_layers} 层同步偏多且无明显拖累层，跨市场资金形成合力。",
                    "action": "顺势保持较高风险预算，围绕行业 RRG 领先象限与主线核心中军做趋势持有。",
                }
            )

        # 模式 5：全链路系统性避险
        if bear_layers >= 4 or (
            l1_available and l3_available and l6_available and l1_score <= -25.0 and l3_score <= -25.0 and l6_score <= -20.0
        ):
            divergences.append(
                {
                    "code": "FULL_SPECTRUM_RISK_OFF",
                    "severity": "critical",
                    "title": "全链路跨市场系统性 Risk-Off",
                    "detail": f"全球宏观、衍生品与现货情绪出现 {bear_layers} 层联动下行，系统性波动风险高企。",
                    "action": "执行防御性仓位压缩，严控回撤，必要时通过黄金 ETF/国债/红利或现金对冲。",
                }
            )

        if any(d["severity"] == "critical" for d in divergences):
            regime_code = "SYSTEMIC_RISK_OFF"
            regime_label = "跨层系统性避险"
        elif any(d["code"] == "TOP_DISTRIBUTION_DIVERGENCE" for d in divergences):
            regime_code = "TOP_DIVERGENCE"
            regime_label = "高位背离警戒"
        elif any(d["code"] == "BOTTOM_INSTITUTIONAL_ACCUMULATION" for d in divergences):
            regime_code = "BOTTOM_RESONANCE"
            regime_label = "机构左侧托底共振"
        elif bull_layers >= 4 and bear_layers == 0:
            regime_code = "BULL_RESONANCE"
            regime_label = "全链路多头共振"
        elif composite_score >= 18.0:
            regime_code = "CONSTRUCTIVE"
            regime_label = "多维偏暖可为"
        elif composite_score <= -18.0:
            regime_code = "DEFENSIVE"
            regime_label = "偏弱防守蓄势"
        else:
            regime_code = "MIXED_ROTATION"
            regime_label = "跨层分化结构轮动"

        headline = (
            divergences[0]["detail"]
            if divergences
            else f"当前 6 层资金综合动能 {composite_score:+.1f}（偏多 {bull_layers} 层 / 承压 {bear_layers} 层），整体呈「{regime_label}」。"
        )

        return {
            "as_of": as_of or datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "composite_score": composite_score,
            "regime_code": regime_code,
            "regime_label": regime_label,
            "bull_layer_count": bull_layers,
            "bear_layer_count": bear_layers,
            "available_layer_count": len(available_layers),
            "headline": headline,
            "layers": layers,
            "divergences": divergences,
            "event_risk_guard": event_guard,
        }

    # =========================================================================
    # 3. 四层级联风控总闸门 2.0 覆盖层（叠加全球宏观 + 事件护栏到 GATE-01）
    # =========================================================================
    @staticmethod
    def compute_four_layer_gate_overlay(
        *,
        base_gate: dict[str, Any],
        global_macro: dict[str, Any] | None = None,
        event_guard: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """在现有国内 GATE-01 基础上，透明叠加「全球宏观尾部风险 + 事件风险护栏」得到四层风控上限。"""
        gm = global_macro or {}
        eg = event_guard or {}
        gm_banner = gm.get("banner") or {}
        gm_rates = (gm.get("rates") or {}).get("us10y_decomposition") or {}
        gm_rc = (gm.get("cycle_risk") or {}).get("recession_credit_radar") or {}
        gm_alerts = gm.get("black_swan_alerts") or []

        open_rai = _safe_float(gm_banner.get("open_rai_score"))
        real_tips = _safe_float(gm_rates.get("real_10y_tips"))
        vix = _safe_float(gm_rc.get("vix"))
        yen_carry = _safe_float(gm_banner.get("yen_carry_score"))
        hy_oas = _safe_float(gm_rc.get("hy_oas_pct"))

        global_adj = 0.0
        global_cap_penalty = 0
        global_notes: list[str] = []

        if vix is not None and vix >= 28.0:
            global_adj -= 5.0
            global_cap_penalty += 20
            global_notes.append(f"CBOE VIX {vix:.1f} ≥ 28：全球波动率冲击，仓位上限收紧")
        elif vix is not None and vix >= 23.0:
            global_adj -= 2.0
            global_cap_penalty += 10
            global_notes.append(f"CBOE VIX {vix:.1f} 偏高：海外波动升温")

        if yen_carry is not None and yen_carry >= 75.0:
            global_adj -= 4.0
            global_cap_penalty += 15
            global_notes.append(f"日元套息脆弱度 {yen_carry:.0f}/100：警惕跨资产去杠杆外溢")

        if hy_oas is not None and hy_oas >= 5.0:
            global_adj -= 5.0
            global_cap_penalty += 20
            global_notes.append(f"美国高收益债利差 {hy_oas:.2f}% 走阔：信用紧缩风险")

        if real_tips is not None and real_tips >= 2.55:
            global_adj -= 2.0
            global_cap_penalty += 5
            global_notes.append(f"美债 10Y TIPS {real_tips:.2f}% 高位压制：成长估值承压，宜控高弹性仓位")

        if open_rai is not None:
            if open_rai <= -1.5:
                global_adj -= 2.0
                global_notes.append(f"Open-RAI {open_rai:+.2f} 处于极度恐慌区：右侧追高需谨慎，左侧可分批盯盘")
            elif open_rai >= 0.8 and global_cap_penalty == 0:
                global_adj += 2.0
                global_notes.append(f"Open-RAI {open_rai:+.2f} 全球风险偏好顺风")

        if gm_alerts and not global_notes:
            global_adj -= 2.5
            global_cap_penalty += 10
            global_notes.append(f"全球宏观触发 {len(gm_alerts)} 项黑天鹅预警")

        global_adj = round(_clamp(global_adj, -12.0, 3.0), 1)
        event_penalty = int(eg.get("position_penalty_pct") or 0)
        total_cap_penalty = min(45, global_cap_penalty + event_penalty)

        base_cap = int(base_gate["position_cap_pct"]) if base_gate.get("position_cap_pct") is not None else 0
        base_score = float(base_gate["gate_score"]) if base_gate.get("gate_score") is not None else 50.0
        # 仅当原始总闸门允许仓位 > 0 时应用跨层折扣；不会将防守冻结态放大
        effective_cap = max(0, base_cap - total_cap_penalty) if base_cap > 0 else 0
        effective_score = round(_clamp(base_score + global_adj - event_penalty * 0.15, 0.0, 100.0), 1)

        out = dict(base_gate)
        factors = dict(base_gate.get("factors") or {})
        factors["global_macro_adj"] = global_adj
        factors["event_penalty_pct"] = event_penalty
        out["factors"] = factors
        out["base_position_cap_pct"] = base_cap
        out["effective_position_cap_pct"] = effective_cap
        out["effective_gate_score"] = effective_score
        # 若跨层风险触发明显折扣，同步收紧展示仓位上限并在 headline 末尾透明提示
        if total_cap_penalty > 0 and effective_cap < base_cap:
            out["position_cap_pct"] = effective_cap
            suffix_parts = global_notes[:1] + list((eg.get("reasons") or [])[:1])
            suffix = "；".join(p for p in suffix_parts if p and "平稳" not in p)
            if suffix:
                out["action_headline"] = (
                    f"{base_gate.get('action_headline', '')} [四层风控联动：总仓位上限由 {base_cap}% 下修至 {effective_cap}%（{suffix}）]"
                )

        out["global_macro_context"] = {
            "quadrant": gm_banner.get("cycle_quadrant_label") or "",
            "open_rai_score": open_rai,
            "real_10y_tips": real_tips,
            "vix": vix,
            "yen_carry_score": yen_carry,
            "black_swan_count": len(gm_alerts),
            "global_macro_adj": global_adj,
            "position_penalty_pct": global_cap_penalty,
            "notes": global_notes,
        }
        out["event_guard"] = eg or None
        return out

    # =========================================================================
    # 4. 在线并发聚合入口（热缓存优先，不拖慢主页面）
    # =========================================================================
    async def _load_holding_announcements(self, days: int = 3) -> list[dict[str, Any]]:
        try:
            cutoff = (datetime.now(CN_TZ).date() - timedelta(days=days)).isoformat()
            async with self._db.read_session() as sess:
                pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
                syms = [p.symbol for p in pf_rows if (p.shares or 0) > 0]
                if not syms:
                    return []
                name_map = {p.symbol: (p.name or p.symbol) for p in pf_rows}
                anns = (
                    await sess.execute(
                        select(CorporateAnnouncement)
                        .where(
                            CorporateAnnouncement.symbol.in_(syms),
                            CorporateAnnouncement.publish_date >= cutoff,
                            CorporateAnnouncement.risk_level.in_(["red", "yellow"]),
                        )
                        .order_by(CorporateAnnouncement.publish_date.desc())
                        .limit(12)
                    )
                ).scalars().all()
            return [
                {
                    "symbol": a.symbol,
                    "name": a.name or name_map.get(a.symbol, a.symbol),
                    "title": a.title,
                    "category": a.category,
                    "risk_level": a.risk_level,
                    "publish_date": a.publish_date,
                }
                for a in anns
            ]
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"加载持仓公告事件护栏降级: {exc}")
            return []

    async def get_latest_macro_ic_consensus(self) -> dict[str, Any] | None:
        """读取最近一期已归档的全球宏观 AI 投委会结论摘要（供机构联席晨报与个股辩论复用）。"""
        try:
            async with self._db.read_session() as sess:
                row = await sess.scalar(
                    select(GlobalMacroICReport)
                    .order_by(GlobalMacroICReport.created_at.desc())
                    .limit(1)
                )
            if row is None:
                return None
            raw_md = (row.report_md or "").strip()
            plain_summary = " ".join(
                line.lstrip("#>-* ")
                .replace("**", "")
                .replace("__", "")
                .replace("`", "")
                .strip()
                for line in raw_md.splitlines()
                if line.strip() and not line.strip().startswith("|")
            )[:360]
            return {
                "report_id": int(row.id),
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "regime_label": row.quadrant_label or "",
                "focus_topic": row.focus_question or "",
                "verdict": row.verdict or "",
                "confidence": row.confidence,
                "summary": plain_summary,
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"读取最新 Macro IC 归档降级: {exc}")
            return None

    async def get_event_risk_guard(self, now: datetime | None = None) -> dict[str, Any]:
        """获取实时事件窗口风险护栏（30s 缓存）。"""
        cached = await self._cache.get("fusion:event_risk_guard")
        if cached is not None and now is None:
            return cached
        dt_ref = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        cal_events: list[dict[str, Any]] = []
        try:
            cal_events = await self._lake.run_async(
                self._lake.get_global_economic_calendar,
                start_iso=(dt_ref - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M"),
                end_iso=(dt_ref + timedelta(hours=72)).strftime("%Y-%m-%d %H:%M"),
                limit=120,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"读取全球宏观日历护栏降级: {exc}")
            cal_events = []
        holding_anns = await self._load_holding_announcements(days=3)
        guard = self.evaluate_event_risk_guard_deterministic(
            calendar_events=cal_events,
            holding_announcements=holding_anns,
            now=now,
        )
        if now is None:
            await self._cache.set("fusion:event_risk_guard", guard, ttl_seconds=30.0)
        return guard

    async def get_global_macro_snapshot_fast(self) -> dict[str, Any]:
        """热缓存优先读取全球宏观总览，避免高频页面触发慢查询。"""
        cached = await self._cache.get("global_macro:overview_v1")
        if isinstance(cached, dict):
            return cached
        if self._global_macro is None:
            return {}
        try:
            return await asyncio.wait_for(
                self._global_macro.get_overview(include_live_anchors=False, auto_bootstrap=False),
                timeout=10.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"快速读取全球宏观快照降级: {exc}")
            return {}

    async def get_cross_layer_resonance(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """聚合全市场 6 层资金共振雷达与事件风险护栏（30s 缓存）。"""
        cache_key = "fusion:cross_layer_resonance:v1"
        if not force_refresh:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                return cached

        async def _safe_five_dim() -> dict[str, Any]:
            cached_fd = await self._cache.get("macro:five_dim_cycle_resonance")
            if isinstance(cached_fd, dict):
                return cached_fd
            if self._macro is None:
                return {}
            try:
                return await asyncio.wait_for(
                    self._macro.get_five_dim_cycle_resonance(options_engine=self._options),
                    timeout=10.0,
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_basis() -> list[dict[str, Any]]:
            if self._macro is None:
                return []
            try:
                res = await asyncio.wait_for(self._macro.get_futures_basis_fast(), timeout=3.0)
                return list(res.get("futures_basis") or [])
            except Exception:  # noqa: BLE001
                return []

        async def _safe_options_pulse() -> dict[str, Any]:
            if self._options is None:
                return {}
            try:
                return dict(
                    await asyncio.wait_for(self._options.get_intraday_derivatives_pulse(), timeout=3.0)
                    or {}
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_rrg() -> list[dict[str, Any]]:
            cached_rrg = await self._cache.get("trend_sides:industry_rrg")
            if isinstance(cached_rrg, list):
                return cached_rrg
            if self._trend_sides is None:
                return []
            try:
                res = await asyncio.wait_for(
                    self._trend_sides.compute_industry_rrg_and_breadth(),
                    timeout=7.5,
                )
                return list(res or [])
            except Exception:  # noqa: BLE001
                return []

        async def _safe_sent() -> dict[str, Any]:
            cached_sent = await self._cache.get("short_term:sentiment_ladder")
            if isinstance(cached_sent, dict) and (cached_sent.get("sentiment") or {}).get("score") is not None:
                return cached_sent
            if self._short_term is not None:
                try:
                    live_sent = await asyncio.wait_for(
                        self._short_term.get_sentiment_and_ladder(exclude_st=True),
                        timeout=4.5,
                    )
                    if isinstance(live_sent, dict) and (live_sent.get("sentiment") or {}).get("score") is not None:
                        return live_sent
                except Exception:  # noqa: BLE001
                    pass
            # 冷启动兜底：毫秒级读取 DuckDB 最新一日情绪快照，防止首页首次加载出现空白
            try:
                hist = await self._lake.run_async(self._lake.get_sentiment_history, 2)
                if hist:
                    last_s = hist[-1]
                    sc = last_s.get("sentiment_score") if last_s.get("sentiment_score") is not None else last_s.get("score")
                    if sc is not None:
                        return {
                            "sentiment": {
                                "score": float(sc),
                                "stage": str(last_s.get("stage") or last_s.get("trade_date") or ""),
                                "broken_board_rate": last_s.get("broken_board_rate"),
                                "limit_up_count": int(last_s.get("limit_up_count") or 0),
                                "limit_down_count": int(last_s.get("limit_down_count") or 0),
                                "max_continuous_boards": int(last_s.get("max_board") or last_s.get("max_continuous_boards") or 0),
                            }
                        }
            except Exception:  # noqa: BLE001
                pass
            return {}

        async def _safe_scissors() -> float | None:
            if self._universe is None:
                return None
            try:
                dist = await asyncio.wait_for(
                    self._universe.get_market_breadth_distribution(exclude_st=True),
                    timeout=3.0,
                )
                return _safe_float(dist.get("scissors_diff"))
            except Exception:  # noqa: BLE001
                return None

        gm, fd, basis, opt_pulse, rrg, sent, scissors, ev_guard = await asyncio.gather(
            self.get_global_macro_snapshot_fast(),
            _safe_five_dim(),
            _safe_basis(),
            _safe_options_pulse(),
            _safe_rrg(),
            _safe_sent(),
            _safe_scissors(),
            self.get_event_risk_guard(),
        )

        # 如果 options_pulse 缺中金所近 3 日数据，从 DuckDB 快速兜底补充 IF+IM 净变动
        if opt_pulse.get("cffex_im_net_chg") is None and opt_pulse.get("cffex_if_net_chg") is None:
            try:
                im_h = await self._lake.run_async(self._lake.get_cffex_net_history, "IM", None, 3)
                if_h = await self._lake.run_async(self._lake.get_cffex_net_history, "IF", None, 3)
                if im_h:
                    opt_pulse["cffex_im_net_chg"] = sum(float(x.get("net_chg") or 0.0) for x in im_h)
                if if_h:
                    opt_pulse["cffex_if_net_chg"] = sum(float(x.get("net_chg") or 0.0) for x in if_h)
            except Exception:  # noqa: BLE001
                pass

        result = self.compute_cross_layer_resonance_deterministic(
            global_macro=gm,
            five_dim=fd,
            options_pulse=opt_pulse,
            futures_basis=basis,
            rrg_items=rrg,
            style_scissors_diff=scissors,
            sentiment_pack=sent,
            event_guard=ev_guard,
        )
        # 若冷启动仍有层未就绪则缩短缓存至 3s，避免把半成品长期锁定在热缓存中
        avail_cnt = int(result.get("available_layer_count") or 0)
        ttl = 3.0 if avail_cnt < 5 else (20.0 if trading_calendar.is_market_live() else 45.0)
        await self._cache.set(cache_key, result, ttl_seconds=ttl)
        return result

    # =========================================================================
    # 5. 跨层复合共振预警信号评估（供 AutomationAlertEngine 消费）
    # =========================================================================
    @staticmethod
    def evaluate_cross_layer_alerts(resonance: dict[str, Any]) -> list[dict[str, Any]]:
        """从六层共振与事件护栏中提取高置信度跨模块复合预警信号。"""
        alerts: list[dict[str, Any]] = []
        divergences = resonance.get("divergences") or []
        ev_guard = resonance.get("event_risk_guard") or {}

        for div in divergences:
            code = str(div.get("code") or "")
            if code == "BOTTOM_INSTITUTIONAL_ACCUMULATION":
                alerts.append(
                    {
                        "rule_type": "cross_bottom_institutional_resonance",
                        "severity": "medium",
                        "title": "跨层左侧底部共振：国家队/衍生品机构同步托底",
                        "detail": str(div.get("detail") or ""),
                        "action": str(div.get("action") or ""),
                    }
                )
            elif code in {"TOP_DISTRIBUTION_DIVERGENCE", "FULL_SPECTRUM_RISK_OFF"}:
                alerts.append(
                    {
                        "rule_type": "cross_top_distribution_divergence",
                        "severity": "high" if code == "FULL_SPECTRUM_RISK_OFF" else "medium",
                        "title": str(div.get("title") or "跨层高位派发/避险预警"),
                        "detail": str(div.get("detail") or ""),
                        "action": str(div.get("action") or ""),
                    }
                )

        if str(ev_guard.get("level") or "") == "high_alert":
            alerts.append(
                {
                    "rule_type": "cross_event_risk_guard",
                    "severity": "high",
                    "title": f"高危事件窗口护栏触发（建议仓位折扣 -{int(ev_guard.get('position_penalty_pct') or 0)}%）",
                    "detail": "；".join(ev_guard.get("reasons") or []),
                    "action": "在重大事件落地前收缩高弹性敞口，优先核查持仓红灯公告。",
                }
            )

        return alerts

    # =========================================================================
    # 6. P2 个股 8 维全息评分雷达 & 买前组合边际影响分析（Stock Hologram）
    # =========================================================================
    @staticmethod
    def classify_stock_macro_sensitivity(
        *,
        symbol: str,
        name: str,
        industry: str = "",
        concepts: list[str] | None = None,
    ) -> dict[str, Any]:
        """根据代码/名称/行业/概念判定标的所属全球宏观风格敏感类型。"""
        text = f"{symbol} {name} {industry} {' '.join(concepts or [])}".upper()
        if any(k in text for k in ("黄金", "贵金属", "GOLD", "518880", "159934", "紫金", "赤峰", "中金黄金", "山东黄金")):
            return {"bucket": "gold_hedge", "label": "黄金/避险对冲资产"}
        if any(k in text for k in ("国债", "债ETF", "511090", "511260", "511010", "利率债")):
            return {"bucket": "rate_bond", "label": "防御性利率债"}
        if any(k in text for k in ("半导体", "芯片", "算力", "AI", "人工智能", "软件", "机器人", "光模块", "CPO", "科创", "创新药", "游戏", "传媒", "计算机", "电子", "688", "300")):
            return {"bucket": "high_beta_growth", "label": "高久期成长/科技"}
        if any(k in text for k in ("红利", "银行", "电力", "煤炭", "公用事业", "高速公路", "电信", "水电", "高股息", "石油", "石化", "保险")):
            return {"bucket": "value_dividend", "label": "红利低波/现金流防御"}
        if any(k in text for k in ("有色", "铜", "铝", "稀土", "锂", "油气", "能源", "化工", "矿业", "航运")):
            return {"bucket": "cyclical_commodity", "label": "顺周期资源/大宗商品"}
        if any(k in text for k in ("恒生", "港股", "中概", "互联网", "纳指", "标普", "跨境", "513")):
            return {"bucket": "offshore_china", "label": "跨境/离岸外资敏感"}
        if any(k in text for k in ("出海", "家电", "汽车", "光伏", "储能", "机械", "纺织", "外贸", "出口")):
            return {"bucket": "export_fx", "label": "出海制造/汇率敏感"}
        return {"bucket": "broad_cn", "label": "国内宽基/内需均衡"}

    @classmethod
    def compute_stock_hologram_deterministic(
        cls,
        *,
        symbol: str,
        name: str,
        industry: str,
        board: MarketBoard,
        concepts: list[str],
        global_macro: dict[str, Any] | None = None,
        rrg_items: list[dict[str, Any]] | None = None,
        news_items: list[dict[str, Any]] | None = None,
        sentiment_pack: dict[str, Any] | None = None,
        tech_analysis: dict[str, Any] | None = None,
        risk_radar: dict[str, Any] | None = None,
        options_pulse: dict[str, Any] | None = None,
        portfolio_positions: list[dict[str, Any]] | None = None,
        total_capital: float = 500_000.0,
        stock_returns: dict[str, float] | None = None,
        position_returns_map: dict[str, dict[str, float]] | None = None,
        planned_amount_yuan: float = 50_000.0,
    ) -> dict[str, Any]:
        """纯确定性计算个股 8 维全息评分雷达（0~100）与买前组合边际压力测试。"""
        gm = global_macro or {}
        gm_banner = gm.get("banner") or {}
        gm_rates = (gm.get("rates") or {}).get("us10y_decomposition") or {}
        gm_rc = (gm.get("cycle_risk") or {}).get("recession_credit_radar") or {}
        real_tips = _safe_float(gm_rates.get("real_10y_tips"))
        open_rai = _safe_float(gm_banner.get("open_rai_score"))
        vix = _safe_float(gm_rc.get("vix"))
        quadrant = str(gm_banner.get("cycle_quadrant") or "").lower()
        quad_label = str(gm_banner.get("cycle_quadrant_label") or "宏观周期中性")

        macro_prof = cls.classify_stock_macro_sensitivity(
            symbol=symbol, name=name, industry=industry, concepts=concepts
        )
        bucket = macro_prof["bucket"]

        # --- D1: 全球宏观顺逆风 (0~100) ---
        d1_score = 55.0
        d1_notes: list[str] = [f"风格定位：{macro_prof['label']}"]
        if bucket == "high_beta_growth":
            if real_tips is not None and real_tips >= 2.35:
                d1_score -= min(28.0, (real_tips - 2.0) * 32.0)
                d1_notes.append(f"10Y TIPS {real_tips:.2f}% 高位压制长久期估值")
            elif real_tips is not None and real_tips <= 1.7:
                d1_score += 18.0
                d1_notes.append(f"10Y TIPS {real_tips:.2f}% 低位利好估值扩张")
            if open_rai is not None:
                d1_score += _clamp(open_rai * 12.0, -18.0, 18.0)
            if "goldilocks" in quadrant or "recovery" in quadrant:
                d1_score += 12.0
            elif "stagflation" in quadrant:
                d1_score -= 15.0
        elif bucket == "gold_hedge":
            if vix is not None and vix >= 22.0:
                d1_score += 18.0
                d1_notes.append(f"VIX {vix:.1f} 偏高强化避险配置价值")
            if any(k in quadrant for k in ("stagflation", "deflation", "recession")):
                d1_score += 16.0
                d1_notes.append("滞胀/通缩衰退象限天然顺风黄金")
            if real_tips is not None and real_tips >= 2.6:
                d1_score -= 8.0
        elif bucket in {"value_dividend", "rate_bond"}:
            if any(k in quadrant for k in ("stagflation", "deflation", "recession")) or (vix is not None and vix >= 22.0):
                d1_score += 18.0
                d1_notes.append("偏防御宏观环境凸显高股息/低波确定性")
            if real_tips is not None and real_tips >= 2.35:
                d1_score += 8.0
        elif bucket == "cyclical_commodity":
            if "reflation" in quadrant or "overheat" in quadrant or "stagflation" in quadrant:
                d1_score += 18.0
                d1_notes.append("再通胀/供给通胀象限顺风资源品")
            elif "deflation" in quadrant or "recession" in quadrant:
                d1_score -= 20.0
                d1_notes.append("通缩/衰退预期压制工业需求定价")
        elif bucket == "offshore_china":
            if open_rai is not None:
                d1_score += _clamp(open_rai * 16.0, -24.0, 22.0)
            if real_tips is not None and real_tips >= 2.4:
                d1_score -= 12.0
                d1_notes.append("高美元实际利率抽离离岸流动性")
        else:
            if open_rai is not None:
                d1_score += _clamp(open_rai * 8.0, -14.0, 14.0)
        d1_score = round(_clamp(d1_score, 10.0, 95.0), 1)
        d1_status = "顺风共振" if d1_score >= 66 else ("宏观逆风" if d1_score <= 42 else "中性适配")

        # --- D2: 行业 RRG 轮动动量 ---
        rrg_match = None
        if industry and rrg_items:
            ind_clean = industry.strip()
            rrg_match = next(
                (
                    r
                    for r in rrg_items
                    if str(r.get("industry") or "").strip() == ind_clean
                    or ind_clean in str(r.get("industry") or "")
                    or str(r.get("industry") or "") in ind_clean
                ),
                None,
            )
        if rrg_match:
            q_val = str(rrg_match.get("quadrant") or "lagging").strip().lower()
            q_map = {
                "leading": (82.0, "领先象限(Leading)"),
                "improving": (72.0, "改善象限(Improving)"),
                "weakening": (44.0, "转弱象限(Weakening)"),
                "lagging": (28.0, "落后象限(Lagging)"),
            }
            d2_score, q_cn = q_map.get(q_val, (50.0, q_val))
            if rrg_match.get("crowding_alert"):
                d2_score -= 14.0
            d2_score = round(_clamp(d2_score, 10.0, 95.0), 1)
            d2_detail = (
                f"{rrg_match.get('industry')} · {q_cn} · 20D {float(rrg_match.get('ret_20d') or 0):+.1f}%"
                + (" · 高拥挤防兑现" if rrg_match.get("crowding_alert") else "")
            )
            d2_status = "主线领涨" if d2_score >= 68 else ("行业弱势" if d2_score <= 40 else "轮动分化")
        else:
            d2_score = 50.0
            d2_detail = f"行业({industry or '未分类'})暂未命中 RRG 轮动表，按中性计"
            d2_status = "中性待匹配"

        # --- D3: 72h 新闻与事件催化 ---
        n_list = news_items or []
        pos_cnt = sum(1 for n in n_list if str(n.get("sentiment")) == "positive")
        neg_cnt = sum(1 for n in n_list if str(n.get("sentiment")) == "negative")
        if n_list:
            d3_score = round(_clamp(54.0 + pos_cnt * 11.0 - neg_cnt * 16.0, 10.0, 95.0), 1)
            d3_detail = f"近72h关联催化 {len(n_list)} 条（利好 {pos_cnt} / 利空 {neg_cnt}）"
            if n_list[0].get("title"):
                d3_detail += f" · 最新：{str(n_list[0]['title'])[:26]}"
            d3_status = "强正面催化" if d3_score >= 68 else ("负面舆情压制" if d3_score <= 40 else "催化平稳")
        else:
            d3_score = 52.0
            d3_detail = "近 72h 暂无个股或核心概念高重要度催化电报"
            d3_status = "消息静默"

        # --- D4: 短线情绪与主线身位 ---
        sent_obj = (sentiment_pack or {}).get("sentiment") or {}
        pools = (sentiment_pack or {}).get("pools") or {}
        lu_syms = {str(x.get("symbol")) for x in (pools.get("limit_up") or []) if x.get("symbol")}
        ld_syms = {str(x.get("symbol")) for x in (pools.get("limit_down") or []) if x.get("symbol")}
        brk_syms = {str(x.get("symbol")) for x in (pools.get("broken") or []) if x.get("symbol")}
        mkt_sent = _safe_float(sent_obj.get("score"))
        d4_score = 50.0 if mkt_sent is None else round(_clamp(mkt_sent * 0.85 + 8.0, 15.0, 90.0), 1)
        d4_tags: list[str] = []
        if symbol in lu_syms:
            d4_score = min(95.0, d4_score + 18.0)
            d4_tags.append("当前涨停主线领涨")
        elif symbol in ld_syms:
            d4_score = max(10.0, d4_score - 35.0)
            d4_tags.append("处于跌停风险池")
        elif symbol in brk_syms:
            d4_score = max(15.0, d4_score - 18.0)
            d4_tags.append("今日炸板承压")
        if mkt_sent is not None:
            d4_tags.append(f"全市场情绪 {mkt_sent:.0f}分({sent_obj.get('stage') or ''})")
        d4_detail = " · ".join(d4_tags) or "短线情绪池中性"
        d4_status = "情绪顺风" if d4_score >= 66 else ("情绪退潮" if d4_score <= 40 else "情绪分化")

        # --- D5: 技术趋势与筹码结构 ---
        ta = tech_analysis or {}
        bars = ta.get("bars") or []
        inds = ta.get("indicators") or {}
        chip = ta.get("chip_summary") or {}

        def _last_ind(k: str) -> float | None:
            arr = inds.get(k) or []
            for v in reversed(arr):
                if v is not None:
                    return float(v)
            return None

        close_px = float(bars[-1]["close"]) if bars else 0.0
        ma5 = _last_ind("ma5")
        ma20 = _last_ind("ma20")
        ma60 = _last_ind("ma60")
        rsi14 = _last_ind("rsi14")
        profit_ratio = _safe_float(chip.get("profit_ratio"))
        d5_score = 50.0
        d5_notes: list[str] = []
        if close_px > 0 and ma20 is not None:
            if close_px >= ma20:
                d5_score += 14.0
                d5_notes.append("站稳MA20")
            else:
                d5_score -= 14.0
                d5_notes.append("弱于MA20")
            if ma5 is not None and ma60 is not None and ma5 > ma20 > ma60:
                d5_score += 14.0
                d5_notes.append("均线多头排列")
            elif ma5 is not None and ma60 is not None and ma5 < ma20 < ma60:
                d5_score -= 14.0
                d5_notes.append("均线空头压制")
        if profit_ratio is not None:
            if 55.0 <= profit_ratio <= 88.0:
                d5_score += 8.0
            elif profit_ratio < 20.0:
                d5_score -= 6.0
            d5_notes.append(f"获利盘 {profit_ratio:.0f}%")
        if rsi14 is not None and rsi14 >= 80.0:
            d5_score -= 10.0
            d5_notes.append(f"RSI14 {rsi14:.0f} 短线超买")
        d5_score = round(_clamp(d5_score, 10.0, 95.0), 1)
        d5_detail = " · ".join(d5_notes) or "技术形态中性"
        d5_status = "趋势多头" if d5_score >= 66 else ("技术弱势" if d5_score <= 42 else "震荡整理")

        # --- D6: 基本面与公告排雷 ---
        rr = risk_radar or {}
        r_level = str(rr.get("overall_level") or "green")
        r_flags = rr.get("structural_flags") or []
        if r_level == "red":
            d6_score = 15.0
            d6_status = "红灯一票否决"
        elif r_level == "yellow":
            d6_score = 48.0
            d6_status = "黄灯风险关注"
        else:
            d6_score = 82.0
            d6_status = "排雷绿灯安全"
        d6_detail = str(rr.get("summary") or (f"结构风险标记 {len(r_flags)} 项" if r_flags else "近期公告与基本面结构无重大红灯雷区"))

        # --- D7: 对应宽基衍生品风向 ---
        opt = options_pulse or {}
        net_gex = _safe_float(opt.get("net_gex_yi"))
        oi_pcr = _safe_float(opt.get("oi_pcr"))
        im_chg = _safe_float(opt.get("cffex_im_net_chg"))
        if_chg = _safe_float(opt.get("cffex_if_net_chg"))
        is_small_growth = board in {MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE}
        inst_ref = im_chg if is_small_growth else (if_chg if if_chg is not None else im_chg)
        inst_label = "中金所IM" if is_small_growth else "中金所IF"
        d7_score = 54.0
        d7_parts: list[str] = []
        if inst_ref is not None:
            d7_score += _clamp(inst_ref / 180.0, -24.0, 24.0)
            d7_parts.append(f"{inst_label}机构净变 {inst_ref:+.0f}手")
        if net_gex is not None:
            d7_score += _clamp(net_gex * 8.0, -16.0, 14.0)
            d7_parts.append(f"期权GEX {net_gex:+.2f}亿")
        if oi_pcr is not None:
            d7_parts.append(f"持仓PCR {oi_pcr:.1f}%")
        d7_score = round(_clamp(d7_score, 15.0, 92.0), 1)
        d7_detail = " · ".join(d7_parts) or "期权/中金所衍生品脉冲中性"
        d7_status = "衍生品顺风" if d7_score >= 65 else ("衍生品对冲承压" if d7_score <= 42 else "衍生品均衡")

        # --- D8: 组合边际适配度 & 买前压力测试（Pre-Trade Portfolio Impact） ---
        positions = portfolio_positions or []
        cap = max(1.0, float(total_capital or 500_000.0))
        planned = max(0.0, float(planned_amount_yuan or 0.0))
        planned_weight_pct = round(planned / cap * 100.0, 1)
        s_ret = stock_returns or {}
        pos_rets = position_returns_map or {}

        corrs: list[dict[str, Any]] = []
        same_ind_mv = 0.0
        already_held = False
        for p in positions:
            psym = str(p.get("symbol") or "")
            if not psym:
                continue
            if psym == symbol:
                already_held = True
            if industry and str(p.get("industry") or "") == industry:
                same_ind_mv += float(p.get("market_value") or 0.0)
            pr = pos_rets.get(psym)
            if psym != symbol and s_ret and pr:
                common = sorted(set(s_ret.keys()) & set(pr.keys()))[-60:]
                if len(common) >= 15:
                    va = [s_ret[d] for d in common]
                    vb = [pr[d] for d in common]
                    ma = sum(va) / len(va)
                    mb = sum(vb) / len(vb)
                    da = [x - ma for x in va]
                    db = [x - mb for x in vb]
                    den = math.sqrt(sum(x * x for x in da) * sum(x * x for x in db))
                    c_val = round(sum(x * y for x, y in zip(da, db, strict=False)) / den, 2) if den > 1e-10 else 0.0
                    corrs.append({"symbol": psym, "name": str(p.get("name") or psym), "corr": c_val})
        corrs.sort(key=lambda x: x["corr"], reverse=True)
        max_corr_item = corrs[0] if corrs else None
        avg_corr = round(sum(x["corr"] for x in corrs) / len(corrs), 2) if corrs else None
        post_same_ind_pct = round((same_ind_mv + planned) / cap * 100.0, 1) if industry else planned_weight_pct
        est_heat_delta_pct = round(planned * 0.07 / cap * 100.0, 2)

        d8_score = 78.0
        d8_notes: list[str] = []
        if not positions:
            d8_notes.append("当前空仓，无既有持仓相关性冲突")
        else:
            if max_corr_item is not None:
                mc = max_corr_item["corr"]
                d8_notes.append(f"与持仓「{max_corr_item['name']}」60D相关性 {mc:.2f}")
                if mc >= 0.78:
                    d8_score -= 32.0
                elif mc >= 0.62:
                    d8_score -= 16.0
                elif mc <= 0.15:
                    d8_score += 10.0
                    d8_notes.append("具备组合分散/对冲增益")
            if industry and post_same_ind_pct >= 35.0:
                d8_score -= 22.0
                d8_notes.append(f"买入后「{industry}」行业敞口升至 {post_same_ind_pct:.1f}%")
            if already_held:
                d8_notes.append("当前已持有该标的（属加仓操作）")
        d8_score = round(_clamp(d8_score, 15.0, 95.0), 1)
        d8_status = "组合分散友好" if d8_score >= 68 else ("同质化/集中度偏高" if d8_score <= 45 else "适配度中性")

        dimensions = [
            {"key": "global_macro", "label": "D1 全球宏观", "score": d1_score, "status": d1_status, "detail": " · ".join(d1_notes[:2])},
            {"key": "sector_rrg", "label": "D2 行业RRG", "score": d2_score, "status": d2_status, "detail": d2_detail},
            {"key": "news_catalyst", "label": "D3 72h催化", "score": d3_score, "status": d3_status, "detail": d3_detail},
            {"key": "sentiment_flow", "label": "D4 情绪身位", "score": d4_score, "status": d4_status, "detail": d4_detail},
            {"key": "technical_chip", "label": "D5 技术筹码", "score": d5_score, "status": d5_status, "detail": d5_detail},
            {"key": "risk_fundamental", "label": "D6 排雷基本面", "score": d6_score, "status": d6_status, "detail": d6_detail},
            {"key": "derivatives_flow", "label": "D7 衍生品风向", "score": d7_score, "status": d7_status, "detail": d7_detail},
            {"key": "portfolio_fit", "label": "D8 组合适配", "score": d8_score, "status": d8_status, "detail": " · ".join(d8_notes[:2])},
        ]

        weights = {
            "global_macro": 0.14,
            "sector_rrg": 0.14,
            "news_catalyst": 0.10,
            "sentiment_flow": 0.12,
            "technical_chip": 0.18,
            "risk_fundamental": 0.14,
            "derivatives_flow": 0.08,
            "portfolio_fit": 0.10,
        }
        composite = round(sum(d["score"] * weights[d["key"]] for d in dimensions), 1)
        bull_dims = sum(1 for d in dimensions if d["score"] >= 65.0)
        bear_dims = sum(1 for d in dimensions if d["score"] <= 42.0)

        if r_level == "red":
            verdict = "排雷红灯一票否决"
            verdict_tone = "danger"
            composite = min(composite, 32.0)
            action_note = "基本面或公告触发红灯排雷红线，无论技术面与催化多强，均严禁新开仓。"
        elif composite >= 70.0 and bear_dims <= 1:
            verdict = "八维强共振优选"
            verdict_tone = "ok"
            action_note = f"共 {bull_dims}/8 维共振向好（宏观/行业/技术/组合适配一致），可纳入核心重点执行作战计划。"
        elif composite >= 58.0:
            verdict = "结构偏多择时参与"
            verdict_tone = "accent"
            action_note = f"{bull_dims} 维偏强 / {bear_dims} 维偏弱，建议结合分时 VWAP 回踩与既定止损纪律轻仓试错。"
        elif composite >= 45.0:
            verdict = "多空分歧观望为主"
            verdict_tone = "warn"
            action_note = "顶层宏观/行业或组合适配存在明显背离，等待右侧信号明确或换选更高共振标的。"
        else:
            verdict = "多维逆风建议回避"
            verdict_tone = "danger"
            action_note = f"多达 {bear_dims}/8 个维度亮起逆风提示，当前赔率与胜率不佳，建议回避。"

        return {
            "symbol": symbol,
            "name": name,
            "industry": industry,
            "macro_profile": macro_prof,
            "global_quadrant": quad_label,
            "composite_score": composite,
            "bull_dim_count": bull_dims,
            "bear_dim_count": bear_dims,
            "verdict": verdict,
            "verdict_tone": verdict_tone,
            "action_note": action_note,
            "dimensions": dimensions,
            "portfolio_impact": {
                "planned_amount_yuan": round(planned, 2),
                "planned_weight_pct": planned_weight_pct,
                "estimated_heat_delta_pct": est_heat_delta_pct,
                "existing_position_count": len(positions),
                "already_held": already_held,
                "avg_corr_with_portfolio": avg_corr,
                "max_corr_position": max_corr_item,
                "post_same_industry_pct": post_same_ind_pct,
            },
        }

    async def build_stock_hologram(
        self,
        raw_symbol: str,
        *,
        planned_amount_yuan: float = 50_000.0,
    ) -> dict[str, Any]:
        """实时聚合单只标的的 8 维跨模块全息决策雷达与买前组合边际体检。"""
        upper_sym = raw_symbol.strip().upper()
        is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
        norm = normalize_symbol(raw_symbol, is_index=is_index)
        symbol = norm.standard

        # 读取标的元数据与近 72h 关联新闻
        cutoff_72h = (datetime.now(CN_TZ) - timedelta(hours=72)).strftime("%Y-%m-%d %H:%M:%S")
        async with self._db.read_session() as sess:
            sec = await sess.get(Security, symbol)
            c_rows = (
                await sess.execute(
                    select(SecurityConcept.concept_name)
                    .where(SecurityConcept.symbol == symbol)
                    .limit(8)
                )
            ).scalars().all()
            pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
            recent_news = (
                await sess.execute(
                    select(NewsArticle)
                    .where(NewsArticle.published_at >= cutoff_72h)
                    .order_by(NewsArticle.published_at.desc())
                    .limit(120)
                )
            ).scalars().all()

        name = (sec.name if sec else "") or CORE_INDICES.get(symbol, symbol)
        industry = (sec.industry if sec else "") or ""
        concepts = [str(c).strip() for c in c_rows if str(c).strip()]

        # 筛选与该股代码/名称/核心概念相关的新闻催化
        matched_news: list[dict[str, Any]] = []
        concept_set = set(concepts[:4])
        for n in recent_news:
            sym_hit = symbol in (n.symbols_json or "") or (name and len(name) >= 2 and name in (n.title or ""))
            theme_hit = False
            if not sym_hit and concept_set and n.themes_json:
                try:
                    t_list = json.loads(n.themes_json)
                    theme_hit = any(str(t) in concept_set for t in t_list)
                except Exception:  # noqa: BLE001
                    theme_hit = False
            if sym_hit or theme_hit:
                matched_news.append(
                    {
                        "title": n.title,
                        "sentiment": n.sentiment,
                        "importance": n.importance,
                        "published_at": n.published_at,
                    }
                )

        # 并发读取各模块热缓存/快速快照
        async def _safe_rrg() -> list[dict[str, Any]]:
            cached = await self._cache.get("trend_sides:industry_rrg")
            if isinstance(cached, list):
                return cached
            if self._trend_sides is None:
                return []
            try:
                return await asyncio.wait_for(self._trend_sides.compute_industry_rrg_and_breadth(), timeout=3.5)
            except Exception:  # noqa: BLE001
                return []

        async def _safe_sent() -> dict[str, Any]:
            cached = await self._cache.get("short_term:sentiment_ladder")
            return cached if isinstance(cached, dict) else {}

        async def _safe_risk() -> dict[str, Any] | None:
            if norm.is_index or self._risk is None:
                return None
            try:
                return await asyncio.wait_for(self._risk.scan_stock_risk(symbol), timeout=3.5)
            except Exception:  # noqa: BLE001
                return None

        async def _safe_opt() -> dict[str, Any]:
            if self._options is None:
                return {}
            try:
                return dict(
                    await asyncio.wait_for(self._options.get_intraday_derivatives_pulse(), timeout=2.5)
                    or {}
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_tech() -> tuple[dict[str, Any], Any]:
            if self._tech is None:
                return {}, None
            try:
                df = await self._lake.run_async(
                    self._lake.get_daily_bars,
                    symbol,
                    limit=120,
                    is_index=norm.is_index,
                    adjust="qfq",
                )
                if df is None or df.is_empty():
                    return {}, None
                return self._tech.analyze(df, symbol=symbol, name=name), df
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"个股全息技术面加载降级 [{symbol}]: {exc}")
                return {}, None

        async def _safe_cap() -> float:
            if self._risk is None:
                return 500_000.0
            try:
                return float(await self._risk.get_total_capital())
            except Exception:  # noqa: BLE001
                return 500_000.0

        gm, rrg, sent, risk_res, opt_pulse, (tech_res, target_df), total_cap = await asyncio.gather(
            self.get_global_macro_snapshot_fast(),
            _safe_rrg(),
            _safe_sent(),
            _safe_risk(),
            _safe_opt(),
            _safe_tech(),
            _safe_cap(),
        )

        # 读取 DuckDB 近 80 日收益序列用于与持仓的 60D 边际相关性测算
        active_pos = [p for p in pf_rows if (p.shares or 0) > 0]
        pos_syms = [p.symbol for p in active_pos]
        need_syms = list(dict.fromkeys(([symbol] if not norm.is_index else []) + pos_syms))
        bars_map: dict[str, Any] = {}
        if need_syms:
            try:
                bars_map = await self._lake.run_async(self._lake.get_daily_bars_batch, need_syms, 80)
            except Exception:  # noqa: BLE001
                bars_map = {}

        def _ret_dict(df_obj: Any) -> dict[str, float]:
            if df_obj is None or getattr(df_obj, "is_empty", lambda: True)():
                return {}
            ds = [str(x) for x in df_obj["trade_date"].to_list()]
            cs = [float(x) for x in df_obj["close"].to_list()]
            return {
                ds[i]: (cs[i] - cs[i - 1]) / cs[i - 1]
                for i in range(1, len(cs))
                if cs[i - 1] > 0 and cs[i] > 0
            }

        stock_ret = _ret_dict(target_df if (norm.is_index or symbol not in bars_map) else bars_map.get(symbol))
        pos_rets_map = {ps: _ret_dict(bars_map.get(ps)) for ps in pos_syms if ps in bars_map}

        # 补充持仓所属行业与近似市值
        pos_sec_map: dict[str, str] = {}
        if pos_syms:
            async with self._db.read_session() as sess:
                sec_rows = (
                    await sess.execute(select(Security).where(Security.symbol.in_(pos_syms)))
                ).scalars().all()
            pos_sec_map = {s.symbol: (s.industry or "") for s in sec_rows}

        positions_payload = [
            {
                "symbol": p.symbol,
                "name": p.name or p.symbol,
                "industry": pos_sec_map.get(p.symbol, ""),
                "market_value": float((p.shares or 0) * (p.avg_cost or 0.0)),
            }
            for p in active_pos
        ]

        return self.compute_stock_hologram_deterministic(
            symbol=symbol,
            name=name,
            industry=industry,
            board=norm.board,
            concepts=concepts,
            global_macro=gm,
            rrg_items=rrg,
            news_items=matched_news,
            sentiment_pack=sent,
            tech_analysis=tech_res,
            risk_radar=risk_res,
            options_pulse=opt_pulse,
            portfolio_positions=positions_payload,
            total_capital=total_cap,
            stock_returns=stock_ret,
            position_returns_map=pos_rets_map,
            planned_amount_yuan=planned_amount_yuan,
        )

    # =========================================================================
    # 7. P3 宏观-周期自适应多因子推荐配置（Macro-Adaptive Screener Profile）
    # =========================================================================
    async def build_macro_adaptive_screener_profile(self) -> dict[str, Any]:
        """基于当前全球宏观四象限、10Y TIPS、国内 5 维周期温度与行业 RRG 输出自适应选股因子权重方案。"""
        gm = await self.get_global_macro_snapshot_fast()
        fd: dict[str, Any] = {}
        if self._macro is not None:
            try:
                fd = await asyncio.wait_for(
                    self._macro.get_five_dim_cycle_resonance(options_engine=self._options),
                    timeout=3.0,
                )
            except Exception:  # noqa: BLE001
                fd = {}
        rrg: list[dict[str, Any]] = []
        cached_rrg = await self._cache.get("trend_sides:industry_rrg")
        if isinstance(cached_rrg, list):
            rrg = cached_rrg
        elif self._trend_sides is not None:
            try:
                rrg = await asyncio.wait_for(self._trend_sides.compute_industry_rrg_and_breadth(), timeout=3.5)
            except Exception:  # noqa: BLE001
                rrg = []

        banner = gm.get("banner") or {}
        quad = str(banner.get("cycle_quadrant") or "").lower()
        quad_label = str(banner.get("cycle_quadrant_label") or "宏观中性轮动")
        real_tips = _safe_float(((gm.get("rates") or {}).get("us10y_decomposition") or {}).get("real_10y_tips"))
        open_rai = _safe_float(banner.get("open_rai_score"))
        comp_temp = _safe_float(
            fd.get("temperature_score")
            if fd.get("temperature_score") is not None
            else fd.get("composite_temperature")
        )

        strong_inds = [
            str(r.get("industry"))
            for r in rrg
            if str(r.get("quadrant") or "").strip().lower() in {"leading", "improving"}
            and r.get("industry")
            and not r.get("crowding_alert")
        ]

        # 根据全球宏观 + 国内周期温度决定主导因子风格
        if any(k in quad for k in ("stagflation", "deflation", "recession")) or (real_tips is not None and real_tips >= 2.45):
            regime_style = "defensive_value_quality"
            preset_name = "宏观自适应 · 高利率防御红利低波"
            rationale = (
                f"当前「{quad_label.split('（')[0]}」"
                + (f"且 10Y TIPS 位于 {real_tips:.2f}% 高位" if real_tips is not None else "")
                + "，提高低估值、低回撤、高筹码集中度与主力净流入权重，规避高久期题材回撤。"
            )
            factors = [
                {"field": "pe_ttm", "weight": 28, "direction": "asc"},
                {"field": "pb", "weight": 17, "direction": "asc"},
                {"field": "drawdown_60d", "weight": 20, "direction": "asc"},
                {"field": "chip_conc90", "weight": 15, "direction": "asc"},
                {"field": "main_net_5d_wan", "weight": 20, "direction": "desc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": True, "macro_tailwind_boost": True}
        elif comp_temp is not None and comp_temp <= 32.0:
            regime_style = "left_side_contrarian"
            preset_name = "宏观自适应 · 冰点左侧错杀修复"
            rationale = (
                f"国内 5 维周期温度仅 {comp_temp:.1f}° 处于冰点赔率区，切换至低估值 + 筹码锁定 + 资金回补左侧修复模板。"
            )
            factors = [
                {"field": "pe_ttm", "weight": 25, "direction": "asc"},
                {"field": "drawdown_60d", "weight": 20, "direction": "desc"},
                {"field": "chip_conc90", "weight": 20, "direction": "asc"},
                {"field": "main_net_5d_wan", "weight": 20, "direction": "desc"},
                {"field": "rs_excess_20d", "weight": 15, "direction": "desc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": False, "macro_tailwind_boost": True}
        elif ("goldilocks" in quad or "recovery" in quad) or (open_rai is not None and open_rai >= 0.4):
            regime_style = "momentum_growth_leader"
            preset_name = "宏观自适应 · 顺风主升动量领袖"
            rationale = (
                f"当前「{quad_label.split('（')[0]}」与风险偏好偏暖，聚焦 RPS60 强动量、20D 超额收益、VCP 收缩与主力资金共振主线。"
            )
            factors = [
                {"field": "rps60", "weight": 30, "direction": "desc"},
                {"field": "rs_excess_20d", "weight": 25, "direction": "desc"},
                {"field": "vcp_score", "weight": 20, "direction": "desc"},
                {"field": "main_net_5d_wan", "weight": 15, "direction": "desc"},
                {"field": "overhead_supply_pct", "weight": 10, "direction": "asc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": True, "macro_tailwind_boost": True}
        else:
            regime_style = "balanced_garp_rotation"
            preset_name = "宏观自适应 · 均衡 GARP 轮动"
            rationale = (
                f"当前「{quad_label.split('（')[0]}」呈结构分化轮动，采用 RPS 强度 + 估值约束 + 主力净流入 + 低套牢盘的均衡 GARP 配置。"
            )
            factors = [
                {"field": "rps20", "weight": 25, "direction": "desc"},
                {"field": "rs_excess_20d", "weight": 20, "direction": "desc"},
                {"field": "pe_ttm", "weight": 20, "direction": "asc"},
                {"field": "main_net_5d_wan", "weight": 20, "direction": "desc"},
                {"field": "overhead_supply_pct", "weight": 15, "direction": "asc"},
            ]
            recommended_filters = {"exclude_red_risk": True, "only_rrg_strong": True, "macro_tailwind_boost": True}

        return {
            "regime_style": regime_style,
            "preset_name": preset_name,
            "global_quadrant": quad_label,
            "real_10y_tips": real_tips,
            "open_rai_score": open_rai,
            "domestic_cycle_temp": comp_temp,
            "rationale": rationale,
            "standardize": "rank",
            "industry_neutral": regime_style != "momentum_growth_leader",
            "factors": factors,
            "recommended_filters": recommended_filters,
            "strong_rrg_industries": strong_inds[:12],
        }

    # =========================================================================
    # 8. P3 多维跨市场历史状态相似窗口检索（Cross-Asset Macro-Market Analogues）
    # =========================================================================
    @staticmethod
    def find_macro_market_analogues_deterministic(
        *,
        feature_rows: list[dict[str, Any]],
        asset_series: dict[str, dict[str, float]],
        top_k: int = 5,
        forward_days: int = 20,
        min_gap_days: int = 20,
        exclude_recent_days: int = 25,
    ) -> dict[str, Any]:
        """基于多维全球宏观×国内宽度/估值/情绪联合特征向量，检索历史最相似窗口并统计后验大类收益。"""
        if len(feature_rows) < exclude_recent_days + forward_days + 10:
            return {
                "available": False,
                "reason": f"历史跨市场对齐样本仅 {len(feature_rows)} 日，需至少 {exclude_recent_days + forward_days + 10} 日以保证无重叠后验统计",
                "current_date": feature_rows[-1]["date"] if feature_rows else None,
                "active_features": [],
                "matches": [],
                "forward_summary": {},
            }

        ordered = sorted(feature_rows, key=lambda r: str(r["date"]))
        cur_row = ordered[-1]
        cur_date = str(cur_row["date"])

        # 确定当前日有值的有效特征维度
        candidate_keys = [
            ("vix", "CBOE VIX"),
            ("tips_10y", "美债10Y实际利率"),
            ("copper_gold", "铜金比代理"),
            ("erp_pct", "沪深300 ERP"),
            ("breadth_ma20", "A股MA20宽度"),
            ("sentiment_score", "A股短线情绪"),
        ]
        active_keys = [
            (k, lbl)
            for k, lbl in candidate_keys
            if _safe_float(cur_row.get(k)) is not None
            and sum(1 for r in ordered[:-exclude_recent_days] if _safe_float(r.get(k)) is not None) >= 25
        ]
        if len(active_keys) < 2:
            return {
                "available": False,
                "reason": "当前有效跨市场对齐维度不足 2 维，请先完成全球宏观与国内日线同步",
                "current_date": cur_date,
                "active_features": [lbl for _, lbl in active_keys],
                "matches": [],
                "forward_summary": {},
            }

        # 计算各维度的全样本均值与标准差（Z-Score 标准化）
        stats: dict[str, tuple[float, float]] = {}
        for k, _ in active_keys:
            vals = [float(r[k]) for r in ordered if _safe_float(r.get(k)) is not None]
            mean_v = sum(vals) / len(vals)
            std_v = math.sqrt(sum((x - mean_v) ** 2 for x in vals) / max(1, len(vals)))
            stats[k] = (mean_v, std_v if std_v > 1e-9 else 1.0)

        def _zvec(row: dict[str, Any]) -> list[float] | None:
            vec: list[float] = []
            for k, _ in active_keys:
                v = _safe_float(row.get(k))
                if v is None:
                    return None
                mu, sd = stats[k]
                vec.append((v - mu) / sd)
            return vec

        cur_vec = _zvec(cur_row)
        if cur_vec is None:
            return {
                "available": False,
                "reason": "当前最新状态向量存在缺失",
                "current_date": cur_date,
                "active_features": [lbl for _, lbl in active_keys],
                "matches": [],
                "forward_summary": {},
            }

        # 预处理后验收益查询索引
        asset_dates: dict[str, list[str]] = {
            name: sorted(series.keys()) for name, series in asset_series.items() if series
        }

        def _forward_ret(asset_key: str, anchor_date: str) -> float | None:
            dates_list = asset_dates.get(asset_key)
            if not dates_list:
                return None
            # 找 >= anchor_date 的首个交易日
            start_idx = None
            for i, d_s in enumerate(dates_list):
                if d_s >= anchor_date:
                    start_idx = i
                    break
            if start_idx is None or start_idx + forward_days >= len(dates_list):
                return None
            p0 = asset_series[asset_key].get(dates_list[start_idx])
            p1 = asset_series[asset_key].get(dates_list[start_idx + forward_days])
            if p0 and p1 and p0 > 1e-9:
                return round((p1 / p0 - 1.0) * 100.0, 2)
            return None

        scored: list[tuple[float, int, dict[str, Any]]] = []
        max_hist_idx = len(ordered) - exclude_recent_days
        for idx in range(max_hist_idx):
            row = ordered[idx]
            vec = _zvec(row)
            if vec is None:
                continue
            dist = math.sqrt(sum((a - b) ** 2 for a, b in zip(cur_vec, vec, strict=False)) / len(cur_vec))
            # 转化为 0~100 直观相似度（RMS Z-distance=0 -> 100%, =1.0 -> 60.7%, =2.0 -> 36.8%）
            sim_pct = round(math.exp(-0.5 * dist) * 100.0, 1)
            scored.append((sim_pct, idx, row))

        scored.sort(key=lambda x: x[0], reverse=True)
        picked_indices: list[int] = []
        matches: list[dict[str, Any]] = []
        for sim_pct, idx, row in scored:
            if any(abs(idx - pi) < min_gap_days for pi in picked_indices):
                continue
            d_str = str(row["date"])
            fwd = {k: _forward_ret(k, d_str) for k in asset_series}
            if not any(v is not None for v in fwd.values()):
                continue
            picked_indices.append(idx)
            matches.append(
                {
                    "match_date": d_str,
                    "similarity_pct": sim_pct,
                    "snapshot": {k: round(float(row[k]), 2) for k, _ in active_keys if _safe_float(row.get(k)) is not None},
                    "forward_returns_20d": fwd,
                }
            )
            if len(matches) >= top_k:
                break

        forward_summary: dict[str, dict[str, Any]] = {}
        for asset_key in asset_series:
            vals = [m["forward_returns_20d"][asset_key] for m in matches if m["forward_returns_20d"].get(asset_key) is not None]
            if vals:
                sv = sorted(vals)
                mid = sv[len(sv) // 2] if len(sv) % 2 == 1 else round((sv[len(sv) // 2 - 1] + sv[len(sv) // 2]) / 2.0, 2)
                forward_summary[asset_key] = {
                    "samples": len(vals),
                    "win_rate_pct": round(sum(1 for x in vals if x > 0) / len(vals) * 100.0, 1),
                    "median_ret_pct": mid,
                    "avg_ret_pct": round(sum(vals) / len(vals), 2),
                }

        return {
            "available": len(matches) > 0,
            "reason": "" if matches else "历史相似窗口暂无完整 20D 后验价格数据",
            "current_date": cur_date,
            "forward_days": forward_days,
            "active_features": [lbl for _, lbl in active_keys],
            "current_snapshot": {k: round(float(cur_row[k]), 2) for k, _ in active_keys if _safe_float(cur_row.get(k)) is not None},
            "matches": matches,
            "forward_summary": forward_summary,
        }

    async def find_macro_market_analogues(
        self, *, top_k: int = 5, forward_days: int = 20
    ) -> dict[str, Any]:
        """在线聚合 DuckDB 全球宏观 + 国内估值/宽度/情绪序列并检索 Top-K 历史最相似窗口。"""
        top_k = max(1, min(int(top_k), 10))
        forward_days = max(5, min(int(forward_days), 60))
        cache_key = f"fusion:macro_analogues:{top_k}:{forward_days}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        def _load_sync() -> tuple[list[dict[str, Any]], dict[str, dict[str, float]]]:
            gm_batch = self._lake.get_global_macro_series_batch(
                ["GLOBAL_VIX", "US_10Y_REAL_TIPS", "US_10Y", "ETF_GLD", "ETF_SLV"],
                limit_per_series=600,
            )
            erp_rows = self._lake.get_macro_pe_history(limit=600) or []
            breadth_rows = self._lake.get_market_breadth_history(limit=600) or []
            sent_rows = self._lake.get_sentiment_history(limit=600) or []
            hs300_df = self._lake.get_daily_bars("000300.SH", limit=600, is_index=True, adjust="none")
            cyb_df = self._lake.get_daily_bars("399006.SZ", limit=600, is_index=True, adjust="none")

            def _series_map(sid: str) -> dict[str, float]:
                return {str(r["obs_date"])[:10]: float(r["value"]) for r in (gm_batch.get(sid) or []) if r.get("value") is not None}

            vix_m = _series_map("GLOBAL_VIX")
            tips_m = _series_map("US_10Y_REAL_TIPS") or _series_map("US_10Y")
            gld_m = _series_map("ETF_GLD")
            erp_m = {str(r["trade_date"])[:10]: float(r["erp_pct"]) for r in erp_rows if r.get("erp_pct") is not None}
            breadth_m = {str(r["trade_date"])[:10]: float(r["pct_above_ma20"]) for r in breadth_rows if r.get("pct_above_ma20") is not None}
            sent_m: dict[str, float] = {}
            for r in sent_rows:
                raw_s = r.get("sentiment_score") if r.get("sentiment_score") is not None else r.get("score")
                if raw_s is not None and r.get("trade_date"):
                    sent_m[str(r["trade_date"])[:10]] = float(raw_s)

            def _df_close_map(df_obj: Any) -> dict[str, float]:
                if df_obj is None or df_obj.is_empty():
                    return {}
                return {str(d)[:10]: float(c) for d, c in zip(df_obj["trade_date"].to_list(), df_obj["close"].to_list(), strict=False) if c}

            hs300_m = _df_close_map(hs300_df)
            cyb_m = _df_close_map(cyb_df)

            # 以沪深300（若无则以 VIX）日期轴作为主轴做严格无前视填充对齐（美盘严格使用 < d_str 隔夜已知值）
            base_dates = sorted(hs300_m.keys()) if len(hs300_m) >= 60 else sorted(vix_m.keys())
            last_v: dict[str, float | None] = {k: None for k in ("vix", "tips_10y", "erp_pct", "breadth_ma20", "sentiment_score")}
            us_overseas_keys = {"vix", "tips_10y"} if len(hs300_m) >= 60 else set()
            all_maps = [
                ("vix", vix_m),
                ("tips_10y", tips_m),
                ("erp_pct", erp_m),
                ("breadth_ma20", breadth_m),
                ("sentiment_score", sent_m),
            ]
            sorted_keys_map = {k: sorted(m.keys()) for k, m in all_maps}
            ptrs = {k: 0 for k, _ in all_maps}
            raw_maps = dict(all_maps)

            rows: list[dict[str, Any]] = []
            for d_str in base_dates:
                for k in sorted_keys_map:
                    ks = sorted_keys_map[k]
                    p = ptrs[k]
                    strict_prev = k in us_overseas_keys
                    while p < len(ks) and (ks[p] < d_str if strict_prev else ks[p] <= d_str):
                        last_v[k] = raw_maps[k][ks[p]]
                        p += 1
                    ptrs[k] = p
                rows.append(
                    {
                        "date": d_str,
                        "vix": last_v["vix"],
                        "tips_10y": last_v["tips_10y"],
                        "copper_gold": None,
                        "erp_pct": last_v["erp_pct"],
                        "breadth_ma20": last_v["breadth_ma20"],
                        "sentiment_score": last_v["sentiment_score"],
                    }
                )

            assets = {}
            if hs300_m:
                assets["hs300"] = hs300_m
            if cyb_m:
                assets["chinext"] = cyb_m
            if gld_m:
                assets["gold_gld"] = gld_m
            return rows, assets

        f_rows, a_series = await self._lake.run_async(_load_sync)
        res = self.find_macro_market_analogues_deterministic(
            feature_rows=f_rows,
            asset_series=a_series,
            top_k=top_k,
            forward_days=forward_days,
        )
        await self._cache.set(cache_key, res, ttl_seconds=120.0)
        return res
