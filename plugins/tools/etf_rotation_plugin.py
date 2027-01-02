"""官方数据工具插件：全天候多资产 ETF 动量轮动与跨境溢价风险雷达。

核心量化逻辑（100% 免费行情源 + 本地 DuckDB，绝不伪造数据）：
1. 覆盖 17 只高流动性全天候代表性 ETF（宽基 / 红利低波 / 核心行业 / 黄金 / 国债 / 跨境全球）；
2. 计算经典对数收盘价 OLS 年化斜率 × R² 动量综合分（有效过滤高波毛刺），并辅以 20 日均线与简化 RSRS 斜率择时闸门；
3. 对跨境 ETF（纳指/标普/恒生互联）实时比对场内市价与公开最新单位净值/估值，计算折溢价率并标红高溢价风险。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from datetime import datetime, timedelta
from typing import Any, ClassVar

import httpx
from loguru import logger
from pydantic import BaseModel, Field

from app.core.calendar import CN_TZ
from app.core.http import shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.operations import Input
from app.tools.base import BaseDataTool

# 全天候核心 ETF 标尺池：(标准代码, 简称, 资产类别, 是否跨境需监控溢价)
ALL_WEATHER_ETFS: tuple[tuple[str, str, str, bool], ...] = (
    ("510300.SH", "沪深300ETF", "A股宽基", False),
    ("510500.SH", "中证500ETF", "A股宽基", False),
    ("512100.SH", "中证1000ETF", "A股宽基", False),
    ("159915.SZ", "创业板ETF", "A股宽基", False),
    ("588000.SH", "科创50ETF", "A股宽基", False),
    ("510880.SH", "红利ETF", "红利防御", False),
    ("512890.SH", "红利低波ETF", "红利防御", False),
    ("512480.SH", "半导体ETF", "成长主线", False),
    ("515030.SH", "新能源车ETF", "成长主线", False),
    ("512010.SH", "医药ETF", "医药消费", False),
    ("512660.SH", "军工ETF", "周期制造", False),
    ("518880.SH", "黄金ETF", "避险商品", False),
    ("511090.SH", "30年国债ETF", "利率防御", False),
    ("511260.SH", "十年国债ETF", "利率防御", False),
    ("513100.SH", "纳指ETF", "跨境全球", True),
    ("513500.SH", "标普500ETF", "跨境全球", True),
    ("513330.SH", "恒生互联网ETF", "跨境港股", True),
)


def compute_etf_momentum_metrics(
    closes: list[float],
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    *,
    lookback: int = 25,
) -> dict[str, Any]:
    """计算单只 ETF 的对数斜率×R²动量分、阶段涨跌幅、20日波动率与 RSRS/MA20 择时状态。"""
    clean_c = [float(x) for x in closes if x is not None and math.isfinite(float(x)) and float(x) > 0]
    n = len(clean_c)
    lb = max(10, min(int(lookback), 60))
    if n < lb:
        return {
            "available": False,
            "momentum_score": None,
            "annualized_return_pct": None,
            "r2": None,
            "ret_5d_pct": None,
            "ret_20d_pct": None,
            "ret_60d_pct": None,
            "vol_20d_pct": None,
            "above_ma20": None,
            "rsrs_slope": None,
            "timing_state": "样本不足",
        }

    window = clean_c[-lb:]
    ys = [math.log(p) for p in window]
    xs = list(range(lb))
    x_mean = (lb - 1) / 2.0
    y_mean = sum(ys) / lb
    sxx = sum((x - x_mean) ** 2 for x in xs)
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys, strict=False))
    slope = sxy / sxx if sxx > 1e-12 else 0.0
    intercept = y_mean - slope * x_mean
    ss_tot = sum((y - y_mean) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys, strict=False))
    r2 = max(0.0, min(1.0, 1.0 - ss_res / ss_tot)) if ss_tot > 1e-12 else 0.0

    # 年化收益率限制极端指数溢出（[-95%, +500%]）
    ann_ret = max(-0.95, min(5.0, math.exp(max(-0.15, min(0.08, slope)) * 250.0) - 1.0))
    momentum_score = round(ann_ret * r2 * 100.0, 2)

    last_px = clean_c[-1]
    ret_5d = round((last_px / clean_c[-6] - 1.0) * 100.0, 2) if n >= 6 else None
    ret_20d = round((last_px / clean_c[-21] - 1.0) * 100.0, 2) if n >= 21 else None
    ret_60d = round((last_px / clean_c[-61] - 1.0) * 100.0, 2) if n >= 61 else None

    ma20 = sum(clean_c[-20:]) / 20.0 if n >= 20 else last_px
    above_ma20 = last_px >= ma20

    # 20 日年化波动率
    vol_20d: float | None = None
    if n >= 21:
        rets = [clean_c[i] / clean_c[i - 1] - 1.0 for i in range(n - 20, n)]
        m_r = sum(rets) / len(rets)
        var_r = sum((r - m_r) ** 2 for r in rets) / len(rets)
        vol_20d = round(math.sqrt(var_r) * math.sqrt(252.0) * 100.0, 2)

    # 简化 18 日 RSRS 斜率（最高价对最低价 OLS 斜率）
    rsrs_slope: float | None = None
    if highs and lows and len(highs) >= 18 and len(lows) >= 18:
        h_win = [float(x) for x in highs[-18:]]
        l_win = [float(x) for x in lows[-18:]]
        lm = sum(l_win) / 18.0
        hm = sum(h_win) / 18.0
        lxx = sum((lv - lm) ** 2 for lv in l_win)
        lxy = sum((lv - lm) * (hv - hm) for lv, hv in zip(l_win, h_win, strict=False))
        if lxx > 1e-12:
            rsrs_slope = round(lxy / lxx, 3)

    if momentum_score > 5.0 and above_ma20 and (rsrs_slope is None or rsrs_slope >= 0.82):
        timing_state = "强势可配"
    elif momentum_score > 0.0 and above_ma20:
        timing_state = "温和偏多"
    elif not above_ma20 and momentum_score <= 0.0:
        timing_state = "趋势走弱"
    else:
        timing_state = "震荡观望"

    return {
        "available": True,
        "last_close": round(last_px, 4),
        "ma20": round(ma20, 4),
        "above_ma20": above_ma20,
        "momentum_score": momentum_score,
        "annualized_return_pct": round(ann_ret * 100.0, 2),
        "r2": round(r2, 3),
        "ret_5d_pct": ret_5d,
        "ret_20d_pct": ret_20d,
        "ret_60d_pct": ret_60d,
        "vol_20d_pct": vol_20d,
        "rsrs_slope": rsrs_slope,
        "timing_state": timing_state,
    }


def classify_etf_macro_alignment(
    *,
    symbol: str,
    asset_class: str,
    quadrant_code: str,
    real_10y_tips: float | None,
    dollar_smile_zone: str,
) -> tuple[str, str, str]:
    """根据当前华尔街全球宏观四象限与实际利率环境，判定单只全天候 ETF 的 Top-Down 宏观顺逆风徽标。

    返回 `(macro_fit, macro_badge, macro_reason)`，其中 `macro_fit` 为 `tailwind` / `neutral` / `headwind`。
    """
    if not quadrant_code:
        return "neutral", "", ""

    is_high_tips = real_10y_tips is not None and real_10y_tips >= 2.40
    is_usd_squeeze = dollar_smile_zone in ("left_stress", "right_exceptionalism")

    # 黄金（518880）：滞胀与衰退象限核心首选，再通胀亦温和顺风
    if asset_class == "避险商品":
        if quadrant_code in ("stagflation", "deflation"):
            return "tailwind", "宏观象限首选", "滞胀/衰退周期下黄金兼具抗通胀与避险对冲优势"
        if quadrant_code == "reflation":
            return "tailwind", "抗通胀顺风", "再通胀周期下实物贵金属享有通胀对冲溢价"
        return "neutral", "底仓对冲", "金发姑娘周期下作为组合波动平衡底仓"

    # 中国国债（511090 / 511260）：衰退与通缩核心首选，过热承压
    if asset_class == "利率防御":
        if quadrant_code == "deflation":
            return "tailwind", "衰退长债首选", "通缩/衰退象限下主权长债胜率与赔率双优"
        if quadrant_code == "stagflation":
            return "tailwind", "国内稳健防御", "全球滞胀期国内利率债提供稳健防御缓冲"
        if quadrant_code == "reflation":
            return "headwind", "再通胀逆风", "再通胀周期下通胀粘性抬升对长久期利率债形成压制"
        return "neutral", "均衡防御", "稳健低波配置"

    # 红利低波（510880 / 512890）：滞胀/高折现率防御首选
    if asset_class == "红利防御":
        if quadrant_code in ("stagflation", "deflation") or is_high_tips:
            return "tailwind", "宏观防御首选", "高实际利率或滞胀环境下高股息低波资产显著抗跌"
        return "neutral", "稳健底仓", "提供稳定股息回报"

    # 跨境美股（513100 纳指 / 513500 标普）
    if asset_class == "跨境全球":
        return _global_equity_alignment(symbol, quadrant_code, is_high_tips, dollar_smile_zone)

    # 跨境港股（513330 恒生互联）
    if asset_class == "跨境港股":
        if quadrant_code == "goldilocks" and dollar_smile_zone == "bottom_recovery":
            return "tailwind", "弱美元双击", "弱美元复苏期港股离岸科技迎外资回流与估值双击"
        if is_usd_squeeze or is_high_tips or quadrant_code == "stagflation":
            return "headwind", "离岸汇率/TIPS逆风", "强美元或高 TIPS 实际利率压制离岸港股流动性与估值"
        return "neutral", "离岸观察", "关注美元与国内政策边际变化"

    # 成长主线（512480 半导体 / 515030 新能源）
    if asset_class == "成长主线":
        if quadrant_code == "goldilocks":
            return "tailwind", "复苏成长顺风", "金发姑娘期全球风险偏好顺风利好高弹性成长主线"
        if quadrant_code in ("stagflation", "deflation") or is_high_tips:
            return "headwind", "折现率/周期逆风", "高实际利率或滞胀/衰退期成长估值弹性受外部折现率制约"
        return "neutral", "景气精选", "聚焦自主可控与盈利兑现主线"

    # 周期制造（512660 军工）
    if asset_class == "周期制造":
        if quadrant_code == "reflation":
            return "tailwind", "再通胀顺风", "再通胀与制造资本开支扩张期顺周期占优"
        if quadrant_code == "deflation":
            return "headwind", "衰退逆风", "经济收缩期顺周期制造承压"
        return "neutral", "结构轮动", "结合景气订单与右侧趋势"

    # A 股宽基与医药消费
    if quadrant_code == "goldilocks":
        return "tailwind", "复苏权益顺风", "全球增长韧性叠加温和通胀构成权益顺风"
    if quadrant_code == "reflation" and asset_class == "A股宽基":
        return "tailwind", "顺周期权重顺风", "再通胀期价值与顺周期权重具备相对支撑"
    if quadrant_code == "deflation" and asset_class == "医药消费":
        return "tailwind", "防御消费观察", "需求放缓期必需防御属性具相对韧性"
    if dollar_smile_zone == "left_stress":
        return "headwind", "避险美元逆风", "全球避险强美元期外资风险偏好承压"
    return "neutral", "中性均衡", "以本土政策与趋势动量主导"


def _global_equity_alignment(symbol: str, quadrant_code: str, is_high_tips, dollar_smile_zone: str):
    is_nasdaq = symbol == "513100.SH"
    if quadrant_code == "goldilocks":
        return "tailwind", "金发姑娘首选", "增长韧性叠加温和通胀最利好美股核心资产"
    if is_nasdaq and (quadrant_code == "stagflation" or is_high_tips):
        return "headwind", "高TIPS承压", "美债实际利率高企或滞胀环境直接压制长久期科技估值"
    if dollar_smile_zone == "right_exceptionalism" and not is_nasdaq:
        return "tailwind", "强美元虹吸", "美国例外论强美元期资金相对偏好美股大盘权重"
    if quadrant_code == "deflation":
        return "headwind", "衰退盈利逆风", "衰退周期警惕权益盈利下修风险"
    return "neutral", "结构分化", "结合跨境溢价与趋势动量动态跟踪"


def classify_etf_premium_risk(premium_pct: float | None) -> str:
    """根据真实场内溢价率判定跨境 ETF 溢价风险等级。"""
    if premium_pct is None:
        return "净值待披露"
    if premium_pct >= 5.0:
        return "高溢价警惕"
    if premium_pct >= 2.0:
        return "中度溢价"
    if premium_pct <= -1.5:
        return "折价关注"
    return "溢价合理"


_NAV_TREND_RE = re.compile(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", re.DOTALL)


async def _fetch_public_fund_nav(code6: str) -> tuple[float | None, str]:
    """获取跨境 ETF 最新真实单位净值（优先东财官方 pingzhongdata，回退天天基金估值，失败返回 None 绝不伪造）。"""
    client = shared_http_pool.get_client()
    # 1. 优先拉取东财官方历史净值趋势最新一期（QDII/跨境 ETF 权威披露净值，稳定性极高）
    try:
        resp = await client.get(
            f"https://fund.eastmoney.com/pingzhongdata/{code6}.js",
            headers={"Referer": "https://fund.eastmoney.com/"},
            timeout=httpx.Timeout(3.5, connect=1.5),
        )
        if resp.status_code == 200 and resp.text:
            m = _NAV_TREND_RE.search(resp.text)
            if m:
                arr = json.loads(m.group(1))
                if isinstance(arr, list) and arr:
                    latest = arr[-1]
                    y_val = latest.get("y")
                    x_ms = latest.get("x")
                    if y_val is not None:
                        v = float(y_val)
                        if math.isfinite(v) and v > 0:
                            dt_str = (
                                datetime.fromtimestamp(float(x_ms) / 1000.0, CN_TZ).strftime("%Y-%m-%d")
                                if x_ms is not None
                                else ""
                            )
                            return round(v, 4), dt_str
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, OverflowError, OSError) as exc:
        logger.debug(f"ETF {code6} 历史净值不可用，尝试盘中估值 ({type(exc).__name__})")

    # 2. 回退天天基金盘中实时估值接口
    try:
        resp = await client.get(
            f"https://fundgz.1234567.com.cn/js/{code6}.js",
            headers={"Referer": "https://fund.eastmoney.com/"},
            timeout=httpx.Timeout(2.2, connect=1.2),
        )
        if resp.status_code == 200 and resp.text:
            m = re.search(r"jsonpgz\((\{.*\})\)", resp.text.strip())
            if m:
                obj = json.loads(m.group(1))
                val_raw = obj.get("gsz") or obj.get("dwjz")
                nav_date = str(obj.get("gztime") or obj.get("jzrq") or "")
                if val_raw is not None:
                    v = float(val_raw)
                    if math.isfinite(v) and v > 0:
                        return round(v, 4), nav_date
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, OverflowError, OSError) as exc:
        logger.debug(f"ETF {code6} 盘中估值不可用 ({type(exc).__name__})")
    return None, ""


class Request(Input):
    lookback_days: int = Field(25, ge=10, le=60, description="动量回归窗口交易日数")
    top_n: int = Field(3, ge=1, le=6, description="轮动候选数量")


class Momentum(BaseModel):
    symbol: str
    name: str
    momentum_score: float | None
    macro_badge: str


class Pick(Momentum):
    asset_class: str
    r2: float | None
    timing_state: str
    macro_fit: str


class Premium(BaseModel):
    symbol: str
    name: str
    price: float | None
    ref_nav: float | None
    premium_pct: float | None
    premium_tag: str


class RotationItem(Pick, Premium):
    available: bool
    is_cross_border: bool
    pct_chg: float | None
    nav_time: str
    macro_reason: str
    last_close: float | None = None
    ma20: float | None = None
    above_ma20: bool | None
    annualized_return_pct: float | None
    ret_5d_pct: float | None
    ret_20d_pct: float | None
    ret_60d_pct: float | None
    vol_20d_pct: float | None
    rsrs_slope: float | None


class MacroOverlay(BaseModel):
    available: bool
    as_of: str | None = None
    quadrant_code: str | None = None
    quadrant_label: str | None = None
    liquidity_signal: str | None = None
    dollar_smile_zone: str | None = None
    dollar_smile_label: str | None = None
    open_rai_score: float | None = None
    real_10y_tips: float | None = None
    favored_assets: list[str] = Field(default_factory=list)
    black_swan_count: int | None = None
    resonance_picks: list[Momentum] = Field(default_factory=list)


class Result(BaseModel):
    as_of: str
    lookback_days: int
    top_n: int
    regime: str
    allocation_hint: str
    macro_overlay: MacroOverlay
    top_picks: list[Pick]
    cross_border_alerts: list[Premium]
    items: list[RotationItem]


class EtfMomentumRotationTool(BaseDataTool):
    """全天候多资产 ETF 动量轮动与跨境溢价风险监控工具插件。"""

    tool_name: ClassVar[str] = "get_etf_momentum_rotation"
    label: ClassVar[str] = "全天候 ETF 动量轮动与跨境溢价雷达"
    category: ClassVar[str] = "research"
    pages: ClassVar[tuple[str, ...]] = ("national", "trend", "screener")
    tags: ClassVar[tuple[str, ...]] = ("ETF", "动量轮动", "全天候", "跨境溢价", "RSRS择时", "插件")
    description: ClassVar[str] = (
        "计算 17 只全天候核心 ETF（宽基/红利/行业/黄金/国债/跨境）的对数斜率×R²动量评分、"
        "MA20 与 RSRS 择时状态以及跨境 ETF 实时溢价风险，输出当前轮动配置建议。"
    )
    publication = "shared"
    input_model = Request
    result_model = Result
    timeout_sec: ClassVar[float] = 20.0

    grants = ('bars', 'quotes')

    async def execute(self, container: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        lookback = max(10, min(60, int(arguments.get("lookback_days") or 25)))
        top_n = max(1, min(6, int(arguments.get("top_n") or 3)))

        cache_obj = getattr(container, "cache", None)
        cache_key = f"plugin:etf_rotation:{lookback}:{top_n}"
        if cache_obj is not None:
            cached = await cache_obj.get(cache_key)
            if cached is not None:
                return cached

        symbols = [item[0] for item in ALL_WEATHER_ETFS]
        lake = getattr(container, "lake", None)
        router = getattr(container, "data_router", None)

        bars_map: dict[str, Any] = {}
        if lake is not None:
            try:
                if hasattr(lake, "run_async"):
                    bars_map = await lake.run_async(lake.get_daily_bars_batch, symbols, 80)
                else:
                    bars_map = await asyncio.to_thread(lake.get_daily_bars_batch, symbols, limit_per_symbol=80)
            except Exception:  # noqa: BLE001
                bars_map = {}

        # 统一提取 (closes, highs, lows, last_date) 序列，兼容本地 DuckDB DataFrame 与实时补拉 list[DailyBar]
        ohlc_map: dict[str, tuple[list[float], list[float], list[float], str]] = {}
        for sym, df in bars_map.items():
            if df is not None and not df.is_empty():
                cols_pick = ["close", "high", "low", "trade_date"] if "trade_date" in df.columns else ["close", "high", "low"]
                rows = df.select(cols_pick).to_dicts()
                last_dt = str(rows[-1].get("trade_date") or "")[:10] if rows else ""
                ohlc_map[sym] = (
                    [float(r["close"]) for r in rows],
                    [float(r["high"]) for r in rows],
                    [float(r["low"]) for r in rows],
                    last_dt,
                )

        # 对本地 DuckDB 样本不足的 ETF，限量并发补拉最近 150 自然日免费前复权日线
        missing_syms = [
            sym for sym in symbols if sym not in ohlc_map or len(ohlc_map[sym][0]) < lookback
        ]
        if missing_syms and router is not None:
            sem = asyncio.Semaphore(5)
            end_d = datetime.now(CN_TZ).date()
            start_d = end_d - timedelta(days=150)

            async def _fetch_missing(sym: str) -> None:
                async with sem:
                    try:
                        bar_list, _ = await asyncio.wait_for(
                            router.fetch_daily_bars(
                                sym, start_d, end_d, is_index=False, adjust="qfq"
                            ),
                            timeout=6.0,
                        )
                        if bar_list:
                            ordered = sorted(bar_list, key=lambda b: b.trade_date)
                            ohlc_map[sym] = (
                                [float(b.close) for b in ordered],
                                [float(b.high) for b in ordered],
                                [float(b.low) for b in ordered],
                                ordered[-1].trade_date.isoformat(),
                            )
                    except Exception as exc:  # noqa: BLE001 - 单源异常不应中断其余 ETF 计算
                        logger.debug(f"ETF {sym} 日线补拉失败 ({type(exc).__name__})")

            await asyncio.gather(*(_fetch_missing(s) for s in missing_syms))

        # 实时行情快照（用于展示当日最新市价与跨境溢价比对）
        spot_map: dict[str, Any] = {}
        if router is not None:
            try:
                quotes, _ = await asyncio.wait_for(router.fetch_spot_quotes(symbols), timeout=4.0)
                for q in quotes or []:
                    spot_map[q.symbol] = q
            except Exception as exc:  # noqa: BLE001 - 单源异常不应中断其余 ETF 计算
                logger.debug(f"ETF 实时行情不可用 ({type(exc).__name__})")

        # 跨境 ETF 优先尝试官方实时 IOPV，再并发拉取东财官方最新单位净值补齐
        nav_map = await _cross_border_nav(router)

        # Phase 3: 读取全球宏观象限与 TIPS 实际利率，实现 Top-Down 宏观共振标注（严格亚秒级本地湖读取）
        macro_overlay: dict[str, Any] = {"available": False}
        gm_engine = getattr(container, "global_macro_engine", None)
        if gm_engine is not None:
            try:
                cached_gm = await cache_obj.get("global_macro:overview_v1") if cache_obj is not None else None
                gm_ov = (
                    cached_gm
                    if isinstance(cached_gm, dict)
                    else await asyncio.wait_for(
                        gm_engine.get_overview(include_live_anchors=False, auto_bootstrap=False),
                        timeout=4.5,
                    )
                )
                if isinstance(gm_ov, dict) and (gm_ov.get("lake_stats") or {}).get("row_count", 0) > 0:
                    banner = gm_ov.get("banner") or {}
                    quad = (gm_ov.get("cycle_risk") or {}).get("quadrant") or {}
                    decomp = (gm_ov.get("rates") or {}).get("us10y_decomposition") or {}
                    macro_overlay = {
                        "available": True,
                        "as_of": gm_ov.get("as_of"),
                        "quadrant_code": str(banner.get("cycle_quadrant") or ""),
                        "quadrant_label": str(banner.get("cycle_quadrant_label") or ""),
                        "liquidity_signal": str(banner.get("liquidity_signal") or ""),
                        "dollar_smile_zone": str(banner.get("dollar_smile_zone") or ""),
                        "dollar_smile_label": str(banner.get("dollar_smile_label") or ""),
                        "open_rai_score": banner.get("open_rai_score"),
                        "real_10y_tips": decomp.get("real_10y_tips"),
                        "favored_assets": list(quad.get("favored_assets") or []),
                        "black_swan_count": len(gm_ov.get("black_swan_alerts") or []),
                    }
            except Exception:  # noqa: BLE001
                macro_overlay = {"available": False}

        today_str = datetime.now(CN_TZ).date().isoformat()
        items: list[dict[str, Any]] = []
        for sym, name, asset_class, is_cross_border in ALL_WEATHER_ETFS:
            closes, highs, lows, last_dt = ohlc_map.get(sym, ([], [], [], ""))

            spot = spot_map.get(sym)
            live_price = float(spot.price) if (spot and getattr(spot, "price", 0) > 0) else None
            live_pct = float(spot.pct_chg) if (spot and getattr(spot, "pct_chg", None) is not None) else None
            if live_price and closes and abs(live_price - closes[-1]) / max(closes[-1], 1e-6) < 0.25:
                # 仅当序列尾日已是当日时替换收盘价，否则追加当日实时价避免覆盖昨收导致窗口错位
                closes_eval = [*closes[:-1], live_price] if last_dt == today_str else [*closes, live_price]
            else:
                closes_eval = closes

            metrics = compute_etf_momentum_metrics(
                closes_eval, highs or None, lows or None, lookback=lookback
            )
            display_price = live_price or metrics.get("last_close")

            ref_nav: float | None = None
            nav_time = ""
            premium_pct: float | None = None
            premium_tag = "—"
            if is_cross_border:
                ref_nav, nav_time = nav_map.get(sym, (None, ""))
                if display_price and ref_nav and ref_nav > 0:
                    premium_pct = round((display_price / ref_nav - 1.0) * 100.0, 2)
                premium_tag = classify_etf_premium_risk(premium_pct)

            macro_fit, macro_badge, macro_reason = classify_etf_macro_alignment(
                symbol=sym,
                asset_class=asset_class,
                quadrant_code=str(macro_overlay.get("quadrant_code") or ""),
                real_10y_tips=macro_overlay.get("real_10y_tips"),
                dollar_smile_zone=str(macro_overlay.get("dollar_smile_zone") or ""),
            )

            items.append(
                {
                    "symbol": sym,
                    "name": name,
                    "asset_class": asset_class,
                    "is_cross_border": is_cross_border,
                    "price": round(display_price, 4) if display_price is not None else None,
                    "pct_chg": round(live_pct, 2) if live_pct is not None else None,
                    "ref_nav": ref_nav,
                    "nav_time": nav_time,
                    "premium_pct": premium_pct,
                    "premium_tag": premium_tag,
                    "macro_fit": macro_fit,
                    "macro_badge": macro_badge,
                    "macro_reason": macro_reason,
                    **metrics,
                }
            )

        ranked = sorted(
            items,
            key=lambda x: (
                0 if x.get("available") else 1,
                -(x["momentum_score"] if x.get("momentum_score") is not None else -9999.0),
            ),
        )

        # 生成确定性全天候轮动结论（排除高溢价>=5%与趋势走弱标的）
        eligible = [
            it
            for it in ranked
            if it.get("available")
            and it.get("above_ma20")
            and (it.get("momentum_score") or 0.0) > 0.0
            and (it.get("premium_pct") is None or it["premium_pct"] < 5.0)
        ]
        top_picks = eligible[:top_n]

        if not any(it.get("available") for it in ranked):
            regime = "数据暂不可用"
            allocation_hint = "本地 DuckDB 尚未同步 ETF 日线且实时行情源暂不可达，请先在设置页执行盘后同步或稍后重试。"
        elif not top_picks:
            regime = "防御避险 / 空仓观望"
            allocation_hint = "全部观察 ETF 均处于 MA20 下方或负动量区间，建议暂停右侧进攻并保留现金或短久期货币防御。"
        elif all(p["asset_class"] in ("避险商品", "利率防御", "红利防御") for p in top_picks):
            regime = "防御资产占优（黄金/国债/红利领跑）"
            allocation_hint = f"防御类资产动量领先，当前优先关注：{'、'.join(p['name'] for p in top_picks)}。"
        else:
            regime = "权益/多资产趋势轮动活跃"
            picks_desc = "、".join(
                f"{p['name']}({p['momentum_score']:+.1f})" for p in top_picks
            )
            allocation_hint = f"动量斜率×R² 最优前 {len(top_picks)} 标的：{picks_desc}。"

        premium_alerts = [
            it
            for it in ranked
            if it.get("is_cross_border") and it.get("premium_pct") is not None and it["premium_pct"] >= 2.0
        ]

        resonance_picks = [
            {
                "symbol": p["symbol"],
                "name": p["name"],
                "macro_badge": p["macro_badge"],
                "momentum_score": p["momentum_score"],
            }
            for p in eligible
            if p.get("macro_fit") == "tailwind"
        ][:top_n]
        if macro_overlay.get("available"):
            macro_overlay["resonance_picks"] = resonance_picks

        result = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "lookback_days": lookback,
            "top_n": top_n,
            "regime": regime,
            "allocation_hint": allocation_hint,
            "macro_overlay": macro_overlay,
            "top_picks": [
                {
                    "symbol": p["symbol"],
                    "name": p["name"],
                    "asset_class": p["asset_class"],
                    "momentum_score": p["momentum_score"],
                    "r2": p["r2"],
                    "timing_state": p["timing_state"],
                    "macro_fit": p.get("macro_fit", "neutral"),
                    "macro_badge": p.get("macro_badge", ""),
                }
                for p in top_picks
            ],
            "cross_border_alerts": [
                {
                    "symbol": p["symbol"],
                    "name": p["name"],
                    "price": p["price"],
                    "ref_nav": p["ref_nav"],
                    "premium_pct": p["premium_pct"],
                    "premium_tag": p["premium_tag"],
                }
                for p in premium_alerts
            ],
            "items": ranked,
        }
        if cache_obj is not None and regime != "数据暂不可用":
            await cache_obj.set(cache_key, result, ttl_seconds=180.0)
        return result

    def summarize(self, result: dict[str, Any]) -> str:
        return f"全天候 ETF 动量轮动（{result.get('regime', '')}）：{result.get('allocation_hint', '')}"


async def _cross_border_nav(router):
    cross_border_codes = [
        (sym, sym.split(".")[0]) for sym, _, _, is_cb in ALL_WEATHER_ETFS if is_cb
    ]
    nav_map: dict[str, tuple[float | None, str]] = {}
    em_prov = (
        router.get_provider("eastmoney")
        if (router is not None and hasattr(router, "get_provider"))
        else None
    )
    if em_prov is not None and hasattr(em_prov, "fetch_etf_iopv_batch"):
        try:
            iopv_batch = await asyncio.wait_for(
                em_prov.fetch_etf_iopv_batch([sym for sym, _ in cross_border_codes]),
                timeout=3.0,
            )
            for sym, info in (iopv_batch or {}).items():
                iv = info.get("iopv")
                prem_raw = info.get("premium_pct")
                # 仅当东财实时返回有效差异 IOPV 时采用，否则落到官方最新单位净值
                if iv and float(iv) > 0 and prem_raw is not None and abs(float(prem_raw)) > 1e-6:
                    nav_map[sym] = (round(float(iv), 4), "实时IOPV")
        except Exception as exc:  # noqa: BLE001 - 单源异常不应中断其余 ETF 计算
            logger.debug(f"ETF 实时 IOPV 不可用，尝试公开净值 ({type(exc).__name__})")

    missing_nav = [(sym, code6) for sym, code6 in cross_border_codes if sym not in nav_map]
    if missing_nav:
        nav_results = await asyncio.gather(
            *(_fetch_public_fund_nav(code6) for _, code6 in missing_nav)
        )
        for (sym, _), res in zip(missing_nav, nav_results, strict=False):
            nav_map[sym] = res
    return nav_map


def register(manager: PluginManager) -> None:
    tool = EtfMomentumRotationTool()
    manager.register(
        PluginDescriptor(
            plugin_id=tool.tool_name,
            name=tool.label,
            category=PluginCategory.TOOL,
            version="1.0.0",
            builtin=False,
            description=tool.description,
            author="AlphaPulse",
            instance=tool,
        )
    )
