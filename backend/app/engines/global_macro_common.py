"""华尔街投行级全球宏观经济、流动性管道、货币周期与全球股市传导引擎（Phase 1 MVP）。

核心金融方法论（严格确定性计算、零编造、支持国内无代理优雅降级）：
1. **L1 全球流动性管道**：
   - 美联储美元净流动性精准口径 `USD Net Liquidity = WALCL - WDTGAL - RRPONTSYD`（统一 USD Billions，严防前视倒填）；
   - 银行准备金 (`WRBWFRBL`)、常备回购 (`RPONTSYD`) 与贴现窗口 (`WLCFLPCL`) 金融管道压力探针；
   - G4 央行扩表脉冲扩散度（Fed / ECB / BoJ / 中国 M2）+ 中国社融与 M1-M2 剪刀差；
2. **L2 央行货币政策与利率曲线结构**：
   - 全球主要央行政策利率矩阵（BIS + 国内东财双源合并）与净降息扩散指数；
   - 美债 10Y 三因子拆解（名义 = TIPS 实际利率 + 盈亏平衡通胀，叠加 Kim-Wright 期限溢价）；
   - 美中收益率曲线（2Y/5Y/10Y/30Y）与 20 日曲线四象限形态（牛陡/熊陡/牛平/熊平）；
3. **L3 增长-通胀四象限与衰退/信贷雷达**：
   - 桥水四象限动态周期时钟（复苏 Goldilocks / 过热 Reflation / 滞胀 Stagflation / 衰退 Deflation）+ 12 个月移动轨迹；
   - 萨姆规则 (`SAHMREALTIME`)、SLOOS 银行信贷标准 (`DRTSCILM`)、HY/IG/CCC 信用利差、NFCI/STLFSI、美国财政债务付息压力；
   - 美元微笑曲线（Dollar Smile）定量定位；
4. **L4/L5 两级全球股市传导剧本（核心-卫星架构）**：
   - Tier 1：全球 10 大资产（美股科技/美股价值/欧日/新兴市场/港股/A股/黄金/美债/中债/铜油）客观顺逆风打分；
   - Tier 2：AlphaPulse 实盘落地映射（A股风格倾斜 + 国内全天候 ETF 标尺 + 与 A 股五维晴雨表内外共振诊断）；
5. **宏观黑天鹅预警检测**：
   - 6 项确定性黑天鹅/拐点探针（HY OAS 飙升、萨姆规则触发、实际利率冲击、美元净流动性抽水、VIX 恐慌、离岸人民币急贬）。
"""

from __future__ import annotations

from typing import Any

_NET_CFG_SETTING_KEY = "global_macro_network_config"

_CORE_CB_META: tuple[tuple[str, str, str, str | None], ...] = (
    ("CB_RATE_US", "美联储 (Fed)", "US", "US_CPI_YOY"),
    ("CB_RATE_EU", "欧洲央行 (ECB)", "EU", "DE_CPI_YOY"),
    ("CB_RATE_CN", "中国人民银行 (PBoC · 1Y LPR)", "CN", "CN_CPI_YOY"),
    ("CB_RATE_JP", "日本央行 (BoJ)", "JP", "JP_CPI_YOY"),
    ("CB_RATE_GB", "英国央行 (BoE)", "GB", "UK_CPI_YOY"),
    ("CB_RATE_CH", "瑞士央行 (SNB)", "CH", None),
    ("CB_RATE_AU", "澳洲联储 (RBA)", "AU", None),
    ("CB_RATE_CA", "加拿大央行 (BoC)", "CA", None),
    ("CB_RATE_KR", "韩国央行 (BoK)", "KR", None),
    ("CB_RATE_IN", "印度央行 (RBI)", "IN", None),
    ("CB_RATE_BR", "巴西央行 (BCB)", "BR", None),
)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _latest_val(series: list[dict[str, Any]]) -> tuple[float | None, str | None]:
    if not series:
        return None, None
    last = series[-1]
    return float(last["value"]), str(last["obs_date"])


def _delta_lookback(series: list[dict[str, Any]], steps: int) -> float | None:
    if len(series) <= steps:
        return None
    cur = float(series[-1]["value"])
    prev = float(series[-1 - steps]["value"])
    return round(cur - prev, 4)


def _pct_change_lookback(series: list[dict[str, Any]], steps: int) -> float | None:
    if len(series) <= steps:
        return None
    cur = float(series[-1]["value"])
    prev = float(series[-1 - steps]["value"])
    if abs(prev) < 1e-9:
        return None
    return round((cur - prev) / abs(prev) * 100.0, 2)


def _percentile_rank(series: list[dict[str, Any]], current: float) -> float | None:
    vals = [float(x["value"]) for x in series if x.get("value") is not None]
    if len(vals) < 12:
        return None
    below = sum(1 for v in vals if v <= current)
    return round(below / len(vals) * 100.0, 1)


def _align_ffill_value(series: list[dict[str, Any]], target_date: str) -> float | None:
    """严格前向填充（只取 obs_date <= target_date 的最新已观测值，杜绝前视偏差）。"""
    best: float | None = None
    for row in series:
        if str(row["obs_date"]) <= target_date:
            best = float(row["value"])
        else:
            break
    return best
