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

from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ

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
