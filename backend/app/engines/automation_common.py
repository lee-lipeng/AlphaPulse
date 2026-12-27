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
from datetime import datetime, timedelta
from typing import Any

from app.core.calendar import CN_TZ
from app.providers.base import QuoteSnapshot

_SETTING_KEY = "automation_push_config"
_ALERT_QUOTE_MAX_AGE = timedelta(seconds=45)
_ALERT_QUOTE_CLOCK_SKEW = timedelta(seconds=5)


def _parse_composite_and_spec(note: str) -> tuple[str, list[dict[str, Any]]]:
    """解析复合 AND 预警规则说明与条件数组（格式：`人类描述 || {"logic":"AND","conditions":[...]}`）。"""
    raw = (note or "").strip()
    if "||" not in raw:
        return raw, []
    label_part, json_part = raw.split("||", 1)
    try:
        parsed = json.loads(json_part.strip())
    except json.JSONDecodeError:
        return label_part.strip(), []
    if not isinstance(parsed, dict):
        return label_part.strip(), []
    conds = parsed.get("conditions")
    if not isinstance(conds, list):
        return label_part.strip(), []
    return label_part.strip(), [c for c in conds if isinstance(c, dict)]


def evaluate_composite_and_rule(
    note: str,
    quote: QuoteSnapshot,
    micro: Any = None,
) -> tuple[bool, list[str], str]:
    """对单只标的实时行情与微观结构执行多条件 AND 复合求值，全部成立才触发告警。"""
    label, conds = _parse_composite_and_spec(note)
    if not conds:
        return False, [], label

    # 实时计算 VWAP 偏离
    dist_vwap = getattr(micro, "dist_vwap_pct", None)
    if dist_vwap is None and quote.volume > 0 and quote.amount > 0 and quote.price > 0:
        est_vwap = quote.amount / quote.volume
        if quote.low > 0 and quote.high > 0 and quote.low * 0.95 <= est_vwap <= quote.high * 1.05:
            dist_vwap = (quote.price - est_vwap) / est_vwap * 100.0
    ret_3m = getattr(micro, "ret_3m", None)
    vol_ratio = getattr(quote, "volume_ratio", None)
    if (vol_ratio is None or vol_ratio <= 0) and micro is not None:
        vol_ratio = getattr(micro, "vol_burst_3m", None)
    amount_yi = float(quote.amount or 0.0) / 1e8

    matched_parts: list[str] = []
    for cond in conds:
        metric = str(cond.get("metric") or "").strip()
        try:
            thr = float(cond.get("value"))
        except (TypeError, ValueError):
            return False, [], label

        if metric == "price_ge":
            if quote.price < thr:
                return False, [], label
            matched_parts.append(f"现价{quote.price:.2f}≥{thr:g}")
        elif metric == "price_le":
            if quote.price > thr:
                return False, [], label
            matched_parts.append(f"现价{quote.price:.2f}≤{thr:g}")
        elif metric == "pct_ge":
            if quote.pct_chg < thr:
                return False, [], label
            matched_parts.append(f"涨幅{quote.pct_chg:+.2f}%≥{thr:g}%")
        elif metric == "pct_le":
            if quote.pct_chg > thr:
                return False, [], label
            matched_parts.append(f"涨幅{quote.pct_chg:+.2f}%≤{thr:g}%")
        elif metric == "dist_vwap_ge":
            if dist_vwap is None or float(dist_vwap) < thr:
                return False, [], label
            matched_parts.append(f"站上均价{float(dist_vwap):+.2f}%≥{thr:g}%")
        elif metric == "dist_vwap_le":
            if dist_vwap is None or float(dist_vwap) > thr:
                return False, [], label
            matched_parts.append(f"破均价{float(dist_vwap):+.2f}%≤{thr:g}%")
        elif metric == "ret_3m_ge":
            if ret_3m is None or float(ret_3m) < thr:
                return False, [], label
            matched_parts.append(f"3m涨速{float(ret_3m):+.2f}%≥{thr:g}%")
        elif metric == "vol_ratio_ge":
            if vol_ratio is None or float(vol_ratio) < thr:
                return False, [], label
            matched_parts.append(f"量比{float(vol_ratio):.2f}x≥{thr:g}x")
        elif metric == "amount_yi_ge":
            if amount_yi < thr:
                return False, [], label
            matched_parts.append(f"成交{amount_yi:.2f}亿≥{thr:g}亿")
        else:
            return False, [], label

    return True, matched_parts, label or "复合AND条件"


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
        "rule_type": "holding_target_hit",
        "threshold": 0.0,
        "cooldown_minutes": 30,
        "note": "持仓股触达或突破预设止盈目标位 target_price，提示分批兑现或上移保本止损",
    },
    {
        "symbol": "*",
        "rule_type": "limit_up_seal_decay",
        "threshold": -50.0,
        "cooldown_minutes": 15,
        "note": "持仓或自选涨停股买一封单 1 分钟内骤降 >= 50%",
    },
    {
        "symbol": "*",
        "rule_type": "limit_up_broken",
        "threshold": 0.4,
        "cooldown_minutes": 10,
        "note": "持仓或自选涨停股瞬间炸板开板（实时 10 秒高频微观监测）",
    },
    {
        "symbol": "*",
        "rule_type": "limit_up_reseal",
        "threshold": 0.0,
        "cooldown_minutes": 15,
        "note": "持仓或自选炸板股盘中强势回封涨停（实时 10 秒高频微观监测）",
    },
    {
        "symbol": "*",
        "rule_type": "intraday_surge_or_dive",
        "threshold": 3.2,
        "cooldown_minutes": 15,
        "note": "持仓或自选股 3 分钟急速拉升(火箭发射)或急跌跳水 >= ±3.2%",
    },
    {
        "symbol": "*",
        "rule_type": "limit_down_or_open",
        "threshold": 0.0,
        "cooldown_minutes": 15,
        "note": "持仓或自选股触及跌停核按钮或跌停撬板提醒",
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
