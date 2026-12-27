"""上市公司公告排雷雷达（CNINFO）、以损定仓测算器与本地模拟持仓风控账本引擎（OPT-15 / OPT-18 / OPT-19）。

核心能力：
1. OPT-15 基本面与巨潮资讯（CNINFO）正式公告红黄绿排雷雷达：
   - 直连巨潮资讯官方公开检索接口拉取标的近期正式公告（自动剥离高亮标签并直链官方 PDF）；
   - 结合 ST/退市整理状态、面值退市红线（<1.50元）、亏损/极端估值、立案/处罚/预亏/减持/问询/质押解禁，输出红/黄/绿三级排雷信号；
2. OPT-19 「以损定仓」动态仓位与赔率测算器：
   - 基于账户本金、单笔最大容忍亏损比例、入场价、止损价、目标价与双边摩擦成本，精确计算建议股数；
   - 严格适配科创板（200股起购）与主板/创业板（100股整手）交易制度及单票最大仓位上限约束；
3. OPT-18 本地隐私优先模拟持仓与组合暴露体检（Local-First）：
   - 本地 SQLite 维护持仓成本、股数与止损/目标位，实时核算组合总仓位、主线集中度、止损破位预警及情绪周期仓位对齐度；
   - 严守合规边界：仅作本地投研风控辅助，绝不连接任何实盘交易通道。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.config_center import RiskRadarThresholdsConfig

_HTML_RE = re.compile(r"<[^>]+>")
_PORTFOLIO_CAPITAL_KEY = "portfolio_total_capital"
DEFAULT_PORTFOLIO_CAPITAL = 500_000.0

CNINFO_QUERY_URL = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
CNINFO_STOCK_LIST_URL = "http://www.cninfo.com.cn/new/data/szse_stock.json"
CNINFO_STATIC_BASE = "http://static.cninfo.com.cn/"
EASTMONEY_NOTICE_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
_ORG_MAP_TTL_SEC = 7 * 86400

# 公告标题排雷分类词典（先判否定安全词，再判高危红灯与黄灯）
_SAFE_NEGATIONS = ("不减持", "未减持", "提前终止减持", "解除质押", "撤销退市风险警示", "撤销其他风险警示")
_RED_KEYWORDS = (
    "立案",
    "行政处罚",
    "重大违法",
    "退市风险警示",
    "终止上市",
    "暂停上市",
    "无法表示意见",
    "否定意见",
    "业绩预亏",
    "首亏",
    "续亏",
    "增亏",
    "被实施其他风险警示",
    "财务造假",
    "破产重整",
    "停牌核查",
    "异常波动停牌",
    "严重异常波动",
    "重点监控",
    "提前赎回",
    "强赎",
)
_YELLOW_KEYWORDS = (
    "问询函",
    "监管函",
    "关注函",
    "警示函",
    "质押",
    "冻结",
    "诉讼",
    "仲裁",
    "限售股上市流通",
    "解除限售",
    "延期披露",
    "保留意见",
    "业绩快报",
)
_GREEN_POSITIVE_KEYWORDS = (
    "回购",
    "增持",
    "不减持",
    "业绩预增",
    "扭亏",
    "中标",
    "签署重大合同",
    "分红",
    "权益分派",
    "获得政府补助",
)


def classify_announcement_title(title: str) -> tuple[str, str]:
    """根据巨潮正式公告标题识别业务分类与红/黄/绿排雷等级。"""
    t = title.strip()
    has_safe_neg = any(neg in t for neg in _SAFE_NEGATIONS)

    if any(k in t for k in _RED_KEYWORDS) and not has_safe_neg:
        if any(k in t for k in ("业绩预亏", "首亏", "续亏", "增亏")):
            return "业绩预亏风险", "red"
        return "立案/退市高危", "red"

    if "减持" in t and not has_safe_neg:
        # 控股股东/实控人减持或大比例减持升级为红灯，常规减持进展列为黄灯
        if any(k in t for k in ("控股股东", "实际控制人", "清仓", "预披露", "计划")):
            return "股东减持计划", "red"
        return "股东减持进展", "yellow"

    if any(k in t for k in _YELLOW_KEYWORDS) and not has_safe_neg:
        if any(k in t for k in ("问询函", "监管函", "关注函", "警示函")):
            return "监管问询", "yellow"
        if any(k in t for k in ("限售股上市流通", "解除限售")):
            return "限售解禁", "yellow"
        return "质押/诉讼关注", "yellow"

    if any(k in t for k in _GREEN_POSITIVE_KEYWORDS):
        return "回购/增持/催化", "green"

    return "常规公告", "green"


def evaluate_structural_risk_flags(
    structural: dict[str, Any],
    *,
    ref_date: date | None = None,
    thresholds: RiskRadarThresholdsConfig | None = None,
) -> tuple[list[str], list[str]]:
    """根据限售股解禁、股权质押、商誉占净资产与财报披露窗口生成确定性红/黄灯排雷条款。"""
    red: list[str] = []
    yellow: list[str] = []
    today = ref_date or datetime.now(CN_TZ).date()

    # 1. 限售股解禁预警（未来 30 天 ≥10% 红灯；未来 90 天 ≥5% 黄灯）
    for ul in structural.get("upcoming_unlocks") or []:
        days_away = int(ul.get("days_away", 999))
        ratio = float(ul.get("ratio_circ_pct") or 0.0)
        ul_date = str(ul.get("unlock_date") or "")
        if 0 <= days_away <= 30 and ratio >= 10.0:
            red.append(
                f"巨额限售股解禁高危：{ul_date}（{days_away}天后）拟解禁占流通盘 {ratio:.1f}%，谨防集中减持抛压"
            )
        elif 0 <= days_away <= 90 and ratio >= 5.0:
            yellow.append(
                f"大额解禁窗口：{ul_date}（{days_away}天后）拟解禁占流通盘 {ratio:.1f}%，留意阶段压制"
            )

    # 2. 股权质押率预警（>=65% 红灯；>=50% 黄灯）
    limits = thresholds or RiskRadarThresholdsConfig()
    pledge = structural.get("pledge_ratio_pct")
    if pledge is not None:
        pv = float(pledge)
        if pv >= limits.pledge_red_pct:
            red.append(f"高比例股权质押高危：全股本累计质押比例达 {pv:.1f}%（≥{limits.pledge_red_pct:g}% 强平风险区）")
        elif pv >= limits.pledge_warn_pct:
            yellow.append(f"股权质押偏高：累计质押比例达 {pv:.1f}%（≥{limits.pledge_warn_pct:g}% 关注线）")

    # 3. 商誉占净资产比例（>=30% 黄灯）
    gw = structural.get("goodwill_ratio_pct")
    if gw is not None and float(gw) >= limits.goodwill_warn_pct:
        yellow.append(f"商誉减值隐患：商誉占归母净资产比例达 {float(gw):.1f}%（≥{limits.goodwill_warn_pct:g}% 警戒线）")

    # 4. 定期财报披露前 5 天窗口期预警
    ear_days = structural.get("earnings_window_days")
    ear_date = str(structural.get("next_earnings_date") or "")
    if ear_days is not None and 0 <= int(ear_days) <= 5:
        yellow.append(
            f"财报披露窗口临近：预约 {ear_date}（{int(ear_days)}天后）披露定期报告，谨防业绩波动"
        )
    elif (
        (today.month == 4 and today.day >= 22)
        or (today.month == 8 and today.day >= 25)
        or (today.month == 10 and today.day >= 25)
        or (today.month == 1 and today.day >= 24)
    ):
        yellow.append("处于 A 股定期财报/业绩预告收官密集披露期，注意规避业绩不确定性")

    return red, yellow
