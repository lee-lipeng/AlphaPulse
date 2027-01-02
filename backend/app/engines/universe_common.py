"""全市场 5300+ A 股实时横截面、11 档涨跌分布、黄白线剪刀差与收盘批量落湖引擎（OPT-01 & OPT-09）。

核心设计：
- 根除原有 16~32 只硬编码样本局限，自动维护 SQLite 全市场 5300+ A 股目录；
- 盘中通过腾讯 CDN 高并发批量通道（备源东财全量快照）在 ~1.2 秒内拉取全市场实时截面并缓存；
- 实时产出：11 档涨跌分布直方图、全市场涨跌幅中位数、真实涨跌停/炸板名单、上证黄白线剪刀差及主线拥挤度；
- 收盘后一键将全市场当日 OHLCV 与估值市值单事务批量写入 DuckDB 数据湖。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

# OPT-23：非业务宽泛噪音概念黑名单（严禁污染主线题材五维共振矩阵）
NOISE_CONCEPTS: frozenset[str] = frozenset(
    {
        "融资融券",
        "深股通",
        "沪股通",
        "富时罗素",
        "标普道琼斯",
        "标普概念",
        "转融券标的",
        "MSCI中国",
        "证金持股",
        "央企国企改革",
        "国企改革",
        "机构重仓",
        "基金重仓",
        "社保重仓",
        "HS300_",
        "中证500",
        "上证180_",
        "深成500",
        "深证100R",
        "创业板综",
        "预盈预增",
        "预亏预减",
        "昨日涨停",
        "昨日连板",
        "昨日触板",
        "昨日涨停_含一字",
        "昨日连板_含一字",
        "百元股",
        "高价股",
        "破净股",
        "ST股",
        "注册制次新股",
        "次新股",
        "标准普尔",
        "北交所概念",
        "科创板做市商",
        "送转预期",
        "股权激励",
        "含H股",
        "含B股",
        "AH股",
        "AB股",
        "超大盘",
        "大盘股",
        "中盘股",
        "小盘股",
        "低价股",
        "绩优股",
        "ST板块",
        "证金汇金",
        "国家队",
        "上证50",
        "上证380",
        "沪深300",
        "中证100",
        "中证1000",
        "中证2000",
        "深证100",
        "创业50",
        "科创50",
    }
)

_NOISE_CONCEPT_SUBSTRINGS: tuple[str, ...] = (
    "融资融券",
    "深股通",
    "沪股通",
    "富时罗素",
    "标普",
    "MSCI",
    "转融券",
    "重仓",
    "昨日涨停",
    "昨日连板",
    "昨日触板",
    "HS300",
    "沪深300",
    "中证500",
    "中证1000",
    "中证2000",
    "上证50",
    "上证180",
    "上证380",
    "深成500",
    "深证100",
    "含H股",
    "含B股",
    "超大盘",
    "百元股",
    "高价股",
    "低价股",
    "绩优股",
    "破净",
    "预盈",
    "预亏",
)

# 离线/网络降级兜底：A 股核心跨行业炒作主线种子映射（真实产业链龙头，绝非噪音标签）
CURATED_CONCEPT_SEEDS: list[tuple[str, str, list[str]]] = [
    ("BK_HW_ASCEND", "华为算力", ["000158.SZ", "002261.SZ", "603019.SH", "000977.SZ", "300418.SZ"]),
    ("BK_CPO_OPTIC", "CPO光模块", ["300308.SZ", "300502.SZ", "300394.SZ", "601138.SH", "002281.SZ"]),
    ("BK_ROBOT", "人形机器人", ["002050.SZ", "603728.SH", "688017.SH", "002472.SZ", "300124.SZ"]),
    ("BK_LOW_ALT", "低空经济", ["000099.SZ", "002085.SZ", "002313.SZ", "300045.SZ", "600893.SH"]),
    ("BK_SEMI_CN", "国产半导体", ["688981.SH", "688256.SH", "002371.SZ", "600584.SH", "688012.SH"]),
    ("BK_SOLID_BAT", "固态电池", ["300750.SZ", "002594.SZ", "603659.SH", "002074.SZ", "300014.SZ"]),
    ("BK_AI_APP", "AI应用", ["002230.SZ", "300418.SZ", "300033.SZ", "300059.SZ", "688111.SH"]),
    ("BK_SPACE", "商业航天", ["600118.SH", "600879.SH", "002151.SZ", "600150.SH", "300045.SZ"]),
]


def select_sector_flow_extremes(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """同一榜单保留净流入和净流出两端。单侧不足时由另一侧补足，结果仍按净流入降序。"""
    ranked = sorted(rows, key=lambda row: row["main_net_inflow"], reverse=True)
    if len(ranked) <= limit:
        return ranked
    negative = sum(row["main_net_inflow"] < 0 for row in ranked)
    tail = min(negative, max(limit // 2, limit - (len(ranked) - negative)))
    return ranked[:limit - tail] + (ranked[-tail:] if tail else [])


def is_noise_concept(concept_name: str) -> bool:
    """判断题材/概念标签是否属于应剔除的宽泛非业务噪音标签（OPT-23）。"""
    clean = str(concept_name or "").strip()
    if not clean or len(clean) <= 1:
        return True
    if clean in NOISE_CONCEPTS:
        return True
    upper = clean.upper()
    return any(sub.upper() in upper for sub in _NOISE_CONCEPT_SUBSTRINGS)

HISTOGRAM_BUCKETS: list[str] = [
    "涨停",
    ">7%",
    "5~7%",
    "3~5%",
    "0~3%",
    "平盘",
    "0~-3%",
    "-3~-5%",
    "-5~-7%",
    "<-7%",
    "跌停",
]


@dataclass(slots=True)
class SnapshotFrame:
    """全市场单帧紧凑行情切片（RING-01，单帧约 <600KB，环形缓存 24 帧）。"""

    ts: float
    wall_time: str
    trade_date: str
    prices: dict[str, float]
    pcts: dict[str, float]
    volumes: dict[str, float]
    amounts: dict[str, float]
    highs: dict[str, float]
    lows: dict[str, float]
    prev_closes: dict[str, float]
    opens: dict[str, float]
    bid1_vols: dict[str, float]
    bid1_prices: dict[str, float]
    circ_mvs: dict[str, float]
    names: dict[str, str]
    has_orderbook: bool = True
    ask1_vols: dict[str, float] | None = None


@dataclass(slots=True)
class StockMicroMetrics:
    """单只股票实时盘中微结构指标（RING-01，支持属性与字典下标双读取）。"""

    symbol: str
    vwap: float
    dist_vwap_pct: float
    above_vwap_ratio: float
    ret_1m: float
    ret_3m: float
    ret_5m: float
    amt_3m: float
    vol_burst_3m: float
    drawdown_from_high_pct: float
    rebound_from_low_pct: float
    is_at_limit_up: bool
    seal_amount: float
    seal_to_amount_pct: float
    seal_to_circ_pct: float
    seal_delta_1m_pct: float
    first_seal_time: str = ""
    broken_count: int = 0
    has_orderbook: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


def compute_adaptive_vwap(
    price: float, volume: float, amount: float, low: float, high: float
) -> float:
    """计算实时分时均价线 VWAP 并执行 10 倍量纲偏差自适应校准（RING-01）。"""
    if volume <= 0 or amount <= 0:
        return round(price, 4)

    raw_vwap = amount / volume
    lo_ref = low if low > 0 else price
    hi_ref = high if (high > 0 and high >= lo_ref) else price
    lo_bound = lo_ref * 0.98
    hi_bound = hi_ref * 1.02

    if lo_bound <= raw_vwap <= hi_bound:
        return round(raw_vwap, 4)

    # 单位错位校准（如个别上游 volume 为“手”未乘 100，或 amount 为万元）
    for scale in (100.0, 0.01, 10000.0, 0.0001):
        cand = amount / (volume * scale)
        if lo_bound <= cand <= hi_bound:
            return round(cand, 4)

    # 极端异常偏离时绝不强行钳位到当日最低价/最高价冒充均价（防止共振条出现 +7% 假 VWAP 偏离），回退为现价避免失真
    return round(price, 4)


def _elapsed_trading_minutes(wall_time: str) -> float:
    """由 HH:MM:SS 计算当前处于 A 股连续竞价累计已开盘分钟数（09:30 起算，扣除午休 90 分钟）。"""
    try:
        parts = wall_time.split(":")
        hh, mm = int(parts[0]), int(parts[1])
        ss = int(parts[2]) if len(parts) >= 3 else 0
    except (ValueError, IndexError):
        return 0.0
    total_min = hh * 60.0 + mm + ss / 60.0
    if total_min < 9 * 60 + 30:
        return 0.0
    if total_min <= 11 * 60 + 30:
        return max(1.0, total_min - (9 * 60 + 30))
    if total_min < 13 * 60:
        return 120.0
    if total_min <= 15 * 60:
        return 120.0 + (total_min - 13 * 60)
    return 240.0
