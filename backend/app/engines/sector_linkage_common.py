"""盘中板块联动分时对比、带动性/防诱多诊断与资金进攻退潮雷达引擎（SectorLinkageEngine）。

核心职责（严守零付费公开数据源 & Zero-Fake 零伪造数据红线）：
1. 盘中时间轴采集（capture_intraday_timeline_frame）：
   - 复用全市场 5,300+ 快照与东财/新浪双源行业+概念资金流，每分钟落盘板块强弱轨迹与盘中情绪微观曲线；
   - 同步东财全网人气榜并批量补齐真实行情涨跌幅（hot_rank_daily）。
2. 板块联动与五类角色分时对比舱（get_sector_compare_cockpit）：
   - 自动拆分同主线五类角色（前排情绪龙 / 百亿容量中军 / 20cm 弹性套利 / 低位补涨 / 负反馈拖累锚）；
   - 并发拉取核心角色 1m 分时（TDX TCP / 东财 / 腾讯故障切换 + 12s 内存缓存，盘后/历史日优先 DuckDB 归档）；
   - 支持历史交易日真实收盘截面还原，绝不拿今日实时价串位历史复盘；
   - 输出板块整体带动性 5 维评分（0~100，无成分股时如实返回 null）与 5 大拉高诱多/主力出货红灯诊断。
3. 盘中资金进攻 vs 退潮双翼雷达（get_intraday_radar）：
   - 全天板块强度分时赛跑、进攻/退潮双翼、实时跷跷板检测、电风扇轮动强度、
     盘中情绪微观分时曲线、与官方四池严格对齐的负反馈监控墙、全网人气飙升榜、竞价板块矩阵及场景化决策指引。
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from app.core.calendar import trading_calendar
from app.core.symbol import safe_float
from app.providers.base import QuoteSnapshot


def sector_flow_cache_key(now: datetime) -> str:
    """资金榜、盘中策略共用同一交易日及时段的快照。"""
    return f"linkage:dual_sector_flows:{trading_calendar.effective_data_trading_day(now)}:{trading_calendar.get_session(now).value}"


def is_current_quote_day(target: str, now: datetime) -> bool:
    """竞价定盘前，上一交易日的归档不能搭配今天的实时报价。"""
    return target == trading_calendar.effective_data_trading_day(now).isoformat() == trading_calendar.effective_quote_datetime(now).date().isoformat()


# 新浪大类行业名称 -> 东财细粒度行业/概念映射，消除跨源点击「金融行业/陶瓷行业」匹配 0 只股的问题
_SINA_INDUSTRY_ALIAS_MAP: dict[str, tuple[str, ...]] = {
    "金融行业": ("银行", "证券", "保险", "多元金融", "互联网金融"),
    "电子信息": ("软件开发", "计算机设备", "IT服务", "消费电子", "电子元件"),
    "电子器件": ("半导体", "电子元件", "光学光电子", "消费电子"),
    "机械行业": ("通用设备", "专用设备", "工程机械", "自动化设备"),
    "生物制药": ("化学制药", "生物制品", "中药", "医疗器械", "医药商业"),
    "医药制造": ("化学制药", "中药", "生物制品", "医疗服务"),
    "有色金属": ("小金属", "工业金属", "贵金属", "能源金属"),
    "电力行业": ("电力", "绿色电力", "电网设备"),
    "化工行业": ("化学制品", "化学原料", "农化制品", "塑料制品"),
    "建筑建材": ("水泥建材", "装修建材", "工程建设", "基础建设"),
    "陶瓷行业": ("装修建材", "玻璃玻纤", "家居用品", "非金属材料"),
    "石油行业": ("石油行业", "油服工程", "采掘行业", "化学原料"),
    "煤炭行业": ("煤炭行业", "焦炭"),
    "钢铁行业": ("钢铁行业", "特钢"),
    "汽车制造": ("汽车整车", "汽车零部件", "摩托车及其他"),
    "房地产": ("房地产开发", "房地产服务"),
    "食品行业": ("食品饮料", "酿酒行业", "农牧饲渔"),
    "酿酒行业": ("酿酒行业", "白酒", "食品饮料"),
    "家电行业": ("家电行业", "白色家电", "小家电", "黑色家电"),
    "纺织服装": ("纺织服装", "服装家纺"),
    "交通运输": ("航运港口", "物流行业", "铁路公路", "航空机场"),
    "传媒娱乐": ("文化传媒", "游戏", "影视院线", "出版"),
    "农林牧渔": ("农牧饲渔", "种植业与林业", "养殖业", "渔业"),
    "商业百货": ("商业百货", "零售", "旅游酒店"),
    "综合行业": ("综合行业", "贸易行业"),
    # 新闻催化聚合大类标签 -> 真实行业/概念映射，消除 /news 点开联动抽屉空白问题
    "半导体/芯片": ("半导体", "芯片", "集成电路", "电子元件", "光刻机", "存储芯片"),
    "AI算力/芯片": ("算力", "人工智能", "半导体", "计算机设备", "软件开发", "通信设备", "服务器", "东数西算"),
    "CPO/光模块": ("通信设备", "光通信", "CPO", "算力", "光学光电子", "电子元件"),
    "人形机器人": ("机器人", "人形机器人", "自动化设备", "通用设备", "电机", "专用设备", "减速器"),
    "低空经济": ("低空经济", "航天航空", "航空机场", "无人机", "通用航空", "军工"),
    "固态电池/锂电": ("固态电池", "电池", "能源金属", "电网设备", "电源设备", "新能源汽车", "锂电池"),
    "银行/大金融": ("银行", "证券", "保险", "多元金融", "互联网金融"),
    "白酒/酿酒": ("酿酒行业", "白酒", "食品饮料"),
    "大消费/零售": ("商业百货", "食品饮料", "家电行业", "旅游酒店", "纺织服装", "零售", "美容护理", "酿酒行业"),
    "原油/能源化工": ("石油行业", "化学原料", "化学制品", "煤炭行业", "燃气", "油服工程", "采掘行业"),
    "有色金属/黄金": ("贵金属", "工业金属", "小金属", "能源金属", "有色金属", "黄金"),
    "高股息/红利": ("电力", "银行", "煤炭行业", "石油行业", "航运港口", "铁路公路", "央企国企改革"),
}


def _circ_mv_yi(q: QuoteSnapshot) -> float:
    raw = float(getattr(q, "circ_mv", 0.0) or getattr(q, "total_mv", 0.0) or 0.0)
    if raw <= 0:
        return 0.0
    return round(raw / 1e8, 2) if raw > 1e6 else round(raw, 2)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = min(len(xs), len(ys))
    if n < 5:
        return None
    ax = sum(xs[:n]) / n
    ay = sum(ys[:n]) / n
    num = sum((xs[i] - ax) * (ys[i] - ay) for i in range(n))
    dx = math.sqrt(sum((xs[i] - ax) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - ay) ** 2 for i in range(n)))
    if dx <= 1e-9 or dy <= 1e-9:
        return None
    return round(num / (dx * dy), 3)


def _order_book_pressure(q: QuoteSnapshot) -> tuple[float, float, float]:
    """返回（买五档金额、卖五档金额、卖买比）。无五档数据时返回 0。"""
    bids = getattr(q, "bids", None) or []
    asks = getattr(q, "asks", None) or []
    bid_amt = sum(float(lv.price) * float(lv.volume_lots) * 100.0 for lv in bids if lv.price > 0)
    ask_amt = sum(float(lv.price) * float(lv.volume_lots) * 100.0 for lv in asks if lv.price > 0)
    ratio = round(ask_amt / bid_amt, 2) if bid_amt > 1e4 else 0.0
    return round(bid_amt, 2), round(ask_amt, 2), ratio


def _extract_hhmm(raw_time: str) -> str:
    txt = str(raw_time or "").strip().replace("T", " ")
    if len(txt) >= 16:
        return txt[11:16]
    if len(txt) == 5 and txt[2] == ":":
        return txt
    return ""


def _bar_field(bar: Any, key: str, default: Any = None) -> Any:
    """兼容 dict 与 dataclass/BaseModel 两种 K 线条目读取（同时兼容 time/timestamp 字段）。"""
    if isinstance(bar, dict):
        val = bar.get(key)
        if val is None and key == "time":
            val = bar.get("timestamp")
        return default if val is None else val
    val = getattr(bar, key, None)
    if val is None and key == "time":
        val = getattr(bar, "timestamp", None)
    return default if val is None else val


def minute_reference_price(first_bar: Any, quote_previous: float = 0.0) -> float:
    """分时涨幅以当日昨收为基准，缺失时不可用开盘价或首笔成交价替代。"""
    previous = safe_float(_bar_field(first_bar, "prev_close"))
    return previous if previous > 0 else max(0.0, safe_float(quote_previous))
