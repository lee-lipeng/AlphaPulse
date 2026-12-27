"""大盘宏观择时、全球跨市场映射、股债性价比 (ERP) 与期指基差/股债跷跷板引擎（OPT-07 & OPT-08）。

核心能力（100% 免费真实数据源，零硬编码假数据）：
1. OPT-07 隔夜外盘与跨市场映射：
   - 并发采集恒生指数、恒生科技、纳斯达克、标普500、道琼斯、离岸人民币(USD/CNH) 等实时快照，输出开盘风险偏好映射提示；
2. OPT-07 中长期股债性价比（ERP = 1/PE_HS300 - Y_CN10Y）：
   - 对接 `ak.bond_zh_us_yield_em` 获取中债 10 年期与美债 10 年期真实国债收益率序列，结合沪深300估值计算当前 ERP 及近 5 年分位水位；
3. OPT-08 股指期货升贴水基差（IF / IH / IC / IM）与国债跷跷板监测：
   - 拉取中金所四大期指当月连续合约实时价对比对应现货指数，核算升贴水点位与年化基差率（重点预警 IM 中证1000 深度贴水异动）；
   - 结合 30 年国债 ETF (`511090.SH`) 与 10 年国债 ETF (`511260.SH`) 实时涨跌识别日内「股债跷跷板」资金流向。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.core.calendar import trading_calendar

GLOBAL_TENCENT_CODES: list[tuple[str, str, str]] = [
    ("hkHSI", "恒生指数", "港股宽基"),
    ("hkHSTECH", "恒生科技", "港股科技"),
    ("usIXIC", "纳斯达克", "美股科技"),
    ("usINX", "标普500", "美股宽基"),
    ("usDJI", "道琼斯", "美股蓝筹"),
    ("whUSDCNH", "离岸人民币", "汇率锚"),
]

# FIX-07 & DATA-FIX-04：新浪免密期货锚点（A50 / 黄金 / 原油 / 伦铜）；金龙与费半改走东财 fltt=2 精确指数通道
GLOBAL_SINA_CODES: list[tuple[str, str, str, str]] = [
    ("hf_CHA50CFD", "富时中国A50", "A50期指", "hf"),
    ("hf_GC", "COMEX黄金", "大宗商品", "hf"),
    ("hf_CL", "WTI原油", "大宗商品", "hf"),
    ("hf_CAD", "LME伦铜", "大宗商品", "hf"),
]

GLOBAL_EM_INDEX_CODES: list[tuple[str, str, str, str, float]] = [
    ("100.HXC", "100.HXC", "纳斯达克金龙", "中概金龙", 1000.0),
    ("100.SOX", "100.SOX", "费城半导体", "海外半导体", 1000.0),
]

FUTURES_BENCHMARKS: list[tuple[str, str, str, str]] = [
    ("IF0", "沪深300期指", "000300.SH", "大盘权重对冲"),
    ("IH0", "上证50期指", "510050.SH", "超大盘蓝筹"),
    ("IC0", "中证500期指", "000905.SH", "中盘成长对冲"),
    ("IM0", "中证1000期指", "000852.SH", "小盘雪球/量化对冲"),
]


def _third_friday_settlement(year: int, month: int) -> date:
    """计算中金所指定年月的合约最后交易日（当月第三个周五，遇法定节假日顺延至下一交易日）。"""
    first_day = date(year, month, 1)
    # weekday(): Monday=0 ... Friday=4
    days_to_first_friday = (4 - first_day.weekday()) % 7
    third_friday = first_day + timedelta(days=days_to_first_friday + 14)
    settle = third_friday
    for _ in range(15):
        if trading_calendar.is_trading_day(settle):
            return settle
        settle += timedelta(days=1)
    return settle


def _days_to_cffex_settlement(
    today: date, *, roll_delivery_week: bool = False
) -> tuple[date, int]:
    """计算中金所股指期货交割日与剩余自然天数（FIX-07 & W1-14）。

    当 `roll_delivery_week=True`（适用于新浪 nf_IF0/IH0/IC0/IM0 主力连续合约）且距当月第 3 个周五
    <= 2 天或已过交割日时，主力持仓已移仓切换至下月合约，自动顺延至下月第 3 个周五，
    避免 0~2 天剩余天数将年化基差放大百倍畸变。
    """
    settle = _third_friday_settlement(today.year, today.month)
    should_roll = (settle - today).days <= 2 if roll_delivery_week else today > settle
    if should_roll:
        next_year = today.year + (1 if today.month == 12 else 0)
        next_month = 1 if today.month == 12 else today.month + 1
        settle = _third_friday_settlement(next_year, next_month)
    remaining = max(0, (settle - today).days)
    return settle, remaining




def _to_f(val: Any) -> float:
    try:
        if val in (None, "", "-", "--"):
            return 0.0
        f = float(val)
        return 0.0 if f != f else f
    except (TypeError, ValueError):
        return 0.0
