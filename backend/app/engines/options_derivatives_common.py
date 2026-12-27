"""A 股每日股票期权、中金所机构多空单与个股衍生品联合分析引擎。

核心设计原则（100% 零付费公开数据源，透明制度口径）：
1. 明确披露市场制度边界：中国大陆 A 股目前尚未推出单只普通股票的场内期权（个股期权仅存在券商柜台私下报价的
   OTC 场外期权，无公开逐日机构多空明细）；交易所官方「股票期权」为 9 大宽基 ETF 期权，叠加中金所 3 大股指期权
   （HO/IO/MO）与 4 大股指期货（IH/IF/IC/IM）。
2. 全市场衍生品与机构多空双层架构：
   - 交易所官方日度统计：直连上交所 (`query.sse.com.cn`) 与深交所 (`investor.szse.cn`) 全部 9 大 ETF 股票期权
     每日认购/认沽成交量、未平仓量 (OI)、成交量 PCR、持仓量 PCR 与总成交额，持久化写入 DuckDB；
   - 中金所每日机构多空单：直连中金所官网 `ccpm` 每日会员成交及持仓排名 CSV（全覆盖 IF/IH/IC/IM/IO/MO/HO），
     跨合约聚合前 20 机构及中信/国泰/海通/东证/华泰等头部机构每日多单、空单、净多空单与日增减变动；
   - ETF 期权经营机构龙虎榜：直连东方财富 `RPT_IF_BILLBOARD_TD` 获取券商/期货机构每日认购/认沽持仓与交易排名；
   - 实时/收盘期权链与量化建模：直连新浪财经 `hq.sinajs.cn` 获取 9 大 ETF 期权 T 型报价 + 完整 Greeks/IV，
     本地精准计算 Max Pain（最大痛点）、Call 阻力墙、Put 支撑墙、IV Skew 偏度、估算净 Gamma 敞口 (Net GEX) 及异动合约；
   - 波动率恐慌指数：接入 optbbs QVIX 获取 9 大期权波动率历史序列与近 1 年分位；
3. 个股级「每日机构/两融多空单 + 锚定股票期权与期指机构」深度融合分析：
   - 拉取任意 A 股个股每日融资融券多空明细（杠杆多单融资净买入 vs 合规空单融券净卖出）+ 近 60 日机构龙虎榜净买卖
     + 本地数据湖主力资金流，结合自动匹配的锚定宽基股票期权（或自身 ETF 期权）与中金所机构多空变动及 20/60 日滚动 Beta，
     给出 0-100 综合多空共振/背离评分与实战风控提示。
"""
from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.symbol import MarketBoard

from .options_parsers import _BROKER_SUFFIX_RE as _BROKER_SUFFIX_RE
from .options_parsers import _CODE_TO_UNDERLYING as _CODE_TO_UNDERLYING
from .options_parsers import _CON_OP_RE as _CON_OP_RE
from .options_parsers import _HQ_LINE_RE as _HQ_LINE_RE
from .options_parsers import A_SHARE_OPTION_DISCLOSURE as A_SHARE_OPTION_DISCLOSURE
from .options_parsers import CFFEX_PRODUCTS as CFFEX_PRODUCTS
from .options_parsers import ETF_OPTION_UNDERLYINGS as ETF_OPTION_UNDERLYINGS
from .options_parsers import KEY_INSTITUTIONS as KEY_INSTITUTIONS
from .options_parsers import _standard_option_underlying as _standard_option_underlying
from .options_parsers import _to_float as _to_float
from .options_parsers import _to_opt_float as _to_opt_float
from .options_parsers import normalize_broker_name as normalize_broker_name
from .options_parsers import parse_cffex_ccpm_csv as parse_cffex_ccpm_csv
from .options_parsers import parse_em_option_lhb as parse_em_option_lhb
from .options_parsers import parse_sina_option_quotes as parse_sina_option_quotes
from .options_parsers import parse_sse_daily_stats as parse_sse_daily_stats
from .options_parsers import parse_szse_daily_stats as parse_szse_daily_stats


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _bs_price(
    spot: float, strike: float, t_years: float, rate: float, sigma: float, side: str
) -> float:
    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * t_years) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    disc = math.exp(-rate * t_years)
    if side == "call":
        return spot * _norm_cdf(d1) - strike * disc * _norm_cdf(d2)
    return strike * disc * _norm_cdf(-d2) - spot * _norm_cdf(-d1)


def compute_bs_iv_and_greeks(
    *,
    spot: float,
    strike: float,
    option_price: float,
    days_left: int | None,
    side: str,
    rate: float = 0.02,
) -> dict[str, float | None]:
    """当上游缺失 Greeks/IV 时，基于 Black-Scholes-Merton 模型二分法反解 IV 并计算解析 Greeks。"""
    if spot <= 0 or strike <= 0 or option_price <= 0:
        return {"iv_pct": None, "delta": None, "gamma": None, "theta": None, "vega": None}

    t_years = max(float(days_left if days_left is not None else 20), 1.0) / 365.0
    disc = math.exp(-rate * t_years)
    intrinsic = max(0.0, spot - strike * disc) if side == "call" else max(0.0, strike * disc - spot)
    if option_price <= intrinsic + 1e-5:
        fallback_delta = 1.0 if (side == "call" and spot > strike) else (-1.0 if (side == "put" and spot < strike) else 0.0)
        return {"iv_pct": None, "delta": fallback_delta, "gamma": 0.0, "theta": 0.0, "vega": 0.0}

    lo, hi = 0.01, 3.0
    p_lo = _bs_price(spot, strike, t_years, rate, lo, side)
    p_hi = _bs_price(spot, strike, t_years, rate, hi, side)
    if option_price < p_lo or option_price > p_hi:
        return {"iv_pct": None, "delta": None, "gamma": None, "theta": None, "vega": None}

    sigma = 0.25
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        p_mid = _bs_price(spot, strike, t_years, rate, mid, side)
        if abs(p_mid - option_price) < 1e-6:
            sigma = mid
            break
        if p_mid > option_price:
            hi = mid
        else:
            lo = mid
        sigma = mid

    sqrt_t = math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * sigma * sigma) * t_years) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    pdf_d1 = _norm_pdf(d1)
    delta = _norm_cdf(d1) if side == "call" else (_norm_cdf(d1) - 1.0)
    gamma = pdf_d1 / (spot * sigma * sqrt_t)
    vega = spot * pdf_d1 * sqrt_t / 100.0
    if side == "call":
        theta = (-(spot * pdf_d1 * sigma) / (2.0 * sqrt_t) - rate * strike * disc * _norm_cdf(d2)) / 365.0
    else:
        theta = (-(spot * pdf_d1 * sigma) / (2.0 * sqrt_t) + rate * strike * disc * _norm_cdf(-d2)) / 365.0

    return {
        "iv_pct": round(sigma * 100.0, 2),
        "delta": round(delta, 4),
        "gamma": round(gamma, 4),
        "theta": round(theta, 4),
        "vega": round(vega, 4),
    }


# =============================================================================
# 量化期权分析核心纯函数（Max Pain / 持仓墙 / Net GEX / IV Skew / 个股联动）
# =============================================================================
def compute_max_pain(
    strike_rows: list[dict[str, Any]],
    spot_price: float,
    contract_unit: int = 10_000,
) -> dict[str, Any]:
    """计算期权最大痛点（到期时卖方机构总行权赔付最小的行权价）。"""
    valid = [r for r in strike_rows if r["strike"] > 0 and (r["call_oi"] > 0 or r["put_oi"] > 0)]
    if not valid:
        return {
            "max_pain_price": None,
            "distance_pct": None,
            "min_payout_yi": None,
            "payout_curve": [],
        }

    strikes = sorted({r["strike"] for r in valid})
    best_strike = strikes[0]
    min_payout = float("inf")
    curve: list[dict[str, Any]] = []

    for settle_px in strikes:
        total_payout = 0.0
        for row in valid:
            k = row["strike"]
            if settle_px > k:
                total_payout += (settle_px - k) * row["call_oi"] * contract_unit
            elif settle_px < k:
                total_payout += (k - settle_px) * row["put_oi"] * contract_unit
        payout_yi = round(total_payout / 1e8, 4)
        curve.append({"strike": settle_px, "payout_yi": payout_yi})
        if total_payout < min_payout:
            min_payout = total_payout
            best_strike = settle_px

    dist_pct = (
        round((best_strike - spot_price) / spot_price * 100.0, 2)
        if spot_price > 0
        else None
    )
    return {
        "max_pain_price": best_strike,
        "distance_pct": dist_pct,
        "min_payout_yi": round(min_payout / 1e8, 4),
        "payout_curve": curve,
    }


def analyze_option_chain(
    contracts: list[dict[str, Any]],
    spot_price: float,
    contract_unit: int = 10_000,
) -> dict[str, Any]:
    """对单到期月期权链执行 T 型对齐、Max Pain、持仓墙、Net GEX、IV Skew 与异动合约分析。"""
    # 优先使用标准合约（非分红调整）构建 T 型矩阵，若全为调整合约则全部保留
    std_contracts = [c for c in contracts if not c.get("is_adjusted")]
    working = std_contracts if len(std_contracts) >= 6 else contracts

    by_strike: dict[float, dict[str, Any]] = {}
    for c in working:
        k = round(float(c["strike"]), 4)
        slot = by_strike.setdefault(
            k,
            {
                "strike": k,
                "call": None,
                "put": None,
                "call_oi": 0.0,
                "put_oi": 0.0,
                "call_vol": 0.0,
                "put_vol": 0.0,
                "call_iv": None,
                "put_iv": None,
                "net_gex_wan": 0.0,
            },
        )
        side = c["side"]
        slot[side] = c
        if side == "call":
            slot["call_oi"] = float(c["oi"])
            slot["call_vol"] = float(c["volume"])
            slot["call_iv"] = c.get("iv_pct")
        else:
            slot["put_oi"] = float(c["oi"])
            slot["put_vol"] = float(c["volume"])
            slot["put_iv"] = c.get("iv_pct")

    strike_rows = sorted(by_strike.values(), key=lambda x: x["strike"])

    # 自动推算标的参考现价（若外部实时价缺失则以 Call-Put 平价中值估测）
    ref_spot = spot_price
    if ref_spot <= 0 and strike_rows:
        best_diff = float("inf")
        for r in strike_rows:
            c_item, p_item = r["call"], r["put"]
            if c_item and p_item and c_item["price"] > 0 and p_item["price"] > 0:
                diff = abs(c_item["price"] - p_item["price"])
                if diff < best_diff:
                    best_diff = diff
                    ref_spot = r["strike"] + (c_item["price"] - p_item["price"])
        if ref_spot <= 0:
            ref_spot = strike_rows[len(strike_rows) // 2]["strike"]

    # 对缺少 IV 或 Gamma 的合约（如深交所 9000xxxx 期权）使用本地 BSM 模型自动反解补全
    if ref_spot > 0:
        for r in strike_rows:
            for side in ("call", "put"):
                item = r.get(side)
                if not item:
                    continue
                need_bsm = (
                    item.get("iv_pct") is None
                    or item.get("gamma") is None
                    or (item.get("gamma") == 0.0 and item.get("iv_pct") is None)
                )
                if need_bsm and item.get("price", 0) > 0:
                    bsm = compute_bs_iv_and_greeks(
                        spot=ref_spot,
                        strike=float(item["strike"]),
                        option_price=float(item["price"]),
                        days_left=item.get("days_left"),
                        side=side,
                    )
                    if item.get("iv_pct") is None and bsm["iv_pct"] is not None:
                        item["iv_pct"] = bsm["iv_pct"]
                        r[f"{side}_iv"] = bsm["iv_pct"]
                    if (
                        item.get("delta") is None
                        or item.get("delta") in (0.0, -1.0, 1.0)
                    ) and bsm["delta"] is not None:
                        item["delta"] = bsm["delta"]
                    if (item.get("gamma") is None or item.get("gamma") == 0.0) and bsm["gamma"] is not None:
                        item["gamma"] = bsm["gamma"]
                    if item.get("theta") is None and bsm["theta"] is not None:
                        item["theta"] = bsm["theta"]
                    if item.get("vega") is None and bsm["vega"] is not None:
                        item["vega"] = bsm["vega"]

    total_call_vol = sum(r["call_vol"] for r in strike_rows)
    total_put_vol = sum(r["put_vol"] for r in strike_rows)
    total_call_oi = sum(r["call_oi"] for r in strike_rows)
    total_put_oi = sum(r["put_oi"] for r in strike_rows)
    vol_pcr = round(total_put_vol / total_call_vol * 100.0, 2) if total_call_vol > 0 else 0.0
    oi_pcr = round(total_put_oi / total_call_oi * 100.0, 2) if total_call_oi > 0 else 0.0

    # 1. 最大痛点 Max Pain
    max_pain = compute_max_pain(strike_rows, ref_spot, contract_unit=contract_unit)

    # 2. Call 阻力墙 / Put 支撑墙（按未平仓量 Top 3）
    call_walls = [
        {
            "strike": r["strike"],
            "oi": round(r["call_oi"], 1),
            "volume": round(r["call_vol"], 1),
            "distance_pct": round((r["strike"] - ref_spot) / ref_spot * 100.0, 2) if ref_spot > 0 else 0.0,
        }
        for r in sorted(strike_rows, key=lambda x: x["call_oi"], reverse=True)[:3]
        if r["call_oi"] > 0
    ]
    put_walls = [
        {
            "strike": r["strike"],
            "oi": round(r["put_oi"], 1),
            "volume": round(r["put_vol"], 1),
            "distance_pct": round((r["strike"] - ref_spot) / ref_spot * 100.0, 2) if ref_spot > 0 else 0.0,
        }
        for r in sorted(strike_rows, key=lambda x: x["put_oi"], reverse=True)[:3]
        if r["put_oi"] > 0
    ]

    # 3. 净 Gamma 敞口估算（每 1% 标的波动对应的做市商对冲金额，万元/亿元）
    # 口径：GEX(元) = (Call_OI * Call_Gamma - Put_OI * Put_Gamma) * contract_unit * S^2 * 0.01
    net_gex_total_wan = 0.0
    for r in strike_rows:
        c_g = float((r["call"] or {}).get("gamma") or 0.0)
        p_g = float((r["put"] or {}).get("gamma") or 0.0)
        if ref_spot > 0 and (c_g > 0 or p_g > 0):
            gex_yuan = (r["call_oi"] * c_g - r["put_oi"] * p_g) * contract_unit * (ref_spot ** 2) * 0.01
            r["net_gex_wan"] = round(gex_yuan / 1e4, 2)
            net_gex_total_wan += r["net_gex_wan"]
        else:
            r["net_gex_wan"] = 0.0

    # 4. 平值 IV 与 25Δ/5% 虚值 Skew 偏度
    atm_row = min(strike_rows, key=lambda r: abs(r["strike"] - ref_spot)) if strike_rows else None
    atm_ivs = [v for v in ((atm_row or {}).get("call_iv"), (atm_row or {}).get("put_iv")) if v and v > 0]
    atm_iv = round(sum(atm_ivs) / len(atm_ivs), 2) if atm_ivs else None

    otm_put_ivs = [
        r["put_iv"]
        for r in strike_rows
        if r["put_iv"] and r["put_iv"] > 0 and ref_spot > 0 and 0.90 <= r["strike"] / ref_spot <= 0.975
    ]
    otm_call_ivs = [
        r["call_iv"]
        for r in strike_rows
        if r["call_iv"] and r["call_iv"] > 0 and ref_spot > 0 and 1.025 <= r["strike"] / ref_spot <= 1.10
    ]
    iv_skew: float | None = None
    if otm_put_ivs and otm_call_ivs:
        iv_skew = round(
            (sum(otm_put_ivs) / len(otm_put_ivs)) - (sum(otm_call_ivs) / len(otm_call_ivs)),
            2,
        )

    # 5. 异动合约监控（量仓比高 + 成交活跃）
    unusual: list[dict[str, Any]] = []
    for c in working:
        vol = float(c["volume"])
        oi = float(c["oi"])
        if vol < 500:
            continue
        vol_oi_ratio = round(vol / max(oi, 1.0), 2)
        moneyness_pct = round((c["strike"] - ref_spot) / ref_spot * 100.0, 2) if ref_spot > 0 else 0.0
        is_otm = (c["side"] == "call" and moneyness_pct >= 2.0) or (
            c["side"] == "put" and moneyness_pct <= -2.0
        )
        score = vol_oi_ratio * math.log10(vol + 10.0) * (1.25 if is_otm else 1.0)
        unusual.append(
            {
                "code": c["code"],
                "name": c["name"],
                "side": c["side"],
                "strike": c["strike"],
                "price": c["price"],
                "pct_chg": c["pct_chg"],
                "volume": vol,
                "oi": oi,
                "vol_oi_ratio": vol_oi_ratio,
                "iv_pct": c.get("iv_pct"),
                "moneyness_pct": moneyness_pct,
                "tag": (
                    "虚值放量扫货"
                    if (is_otm and vol_oi_ratio >= 1.2)
                    else ("高频换手异动" if vol_oi_ratio >= 1.5 else "大额活跃合约")
                ),
                "_score": score,
            }
        )
    unusual.sort(key=lambda x: x["_score"], reverse=True)
    for item in unusual:
        item.pop("_score", None)

    gex_yi = round(net_gex_total_wan / 1e4, 2)
    gex_regime = (
        "正 Gamma（做市商高抛低吸，抑制日内振幅）"
        if gex_yi >= 0.5
        else ("负 Gamma（做市商追涨杀跌，警惕波动放大）" if gex_yi <= -0.5 else "Gamma 中性区间")
    )

    expiry_date = next((c["expiry_date"] for c in working if c.get("expiry_date")), "")
    days_left = next((c["days_left"] for c in working if c.get("days_left") is not None), None)

    return {
        "spot_price": round(ref_spot, 4),
        "expiry_date": expiry_date,
        "days_left": days_left,
        "contract_count": len(working),
        "total_call_vol": round(total_call_vol, 1),
        "total_put_vol": round(total_put_vol, 1),
        "total_call_oi": round(total_call_oi, 1),
        "total_put_oi": round(total_put_oi, 1),
        "volume_pcr": vol_pcr,
        "oi_pcr": oi_pcr,
        "max_pain": max_pain,
        "call_walls": call_walls,
        "put_walls": put_walls,
        "atm_iv_pct": atm_iv,
        "iv_skew_pct": iv_skew,
        "net_gex_yi": gex_yi,
        "gex_regime": gex_regime,
        "gex_note": "基于 SpotGamma 标准做市商敞口口径测算（假设每 1% 标的波动对应的 Gamma 对冲金额）",
        "t_chain": strike_rows,
        "unusual_contracts": unusual[:10],
    }


def map_stock_to_derivatives(
    symbol: str,
    board: MarketBoard,
    circ_mv_yi: float | None = None,
) -> dict[str, Any]:
    """将任意 A 股代码映射至最契合的场内股票期权与中金所机构持仓锚点。"""
    std = symbol.strip().upper()
    if std in ETF_OPTION_UNDERLYINGS:
        meta = ETF_OPTION_UNDERLYINGS[std]
        return {
            "match_mode": "direct_etf_option",
            "match_reason": f"{meta['name']} 为交易所直接挂牌的场内股票期权标的，直接关联自身全套期权链与机构多空数据",
            "anchor_etf": std,
            "anchor_etf_name": meta["name"],
            "anchor_index": meta["index_symbol"],
            "cffex_futures": meta["cffex_futures"],
            "cffex_option": meta["cffex_option"],
            "style": meta["style"],
        }

    # 指数直接匹配对应期权
    index_map = {
        "000016.SH": "510050.SH",
        "000300.SH": "510300.SH",
        "000001.SH": "510300.SH",
        "000905.SH": "510500.SH",
        "000688.SH": "588000.SH",
        "399006.SZ": "159915.SZ",
        "399001.SZ": "159901.SZ",
        "000852.SH": "159915.SZ",
    }
    if std in index_map:
        etf = index_map[std]
        meta = ETF_OPTION_UNDERLYINGS[etf]
        fut = "IM" if std == "000852.SH" else meta["cffex_futures"]
        opt = "MO" if std == "000852.SH" else meta["cffex_option"]
        return {
            "match_mode": "index_benchmark_option",
            "match_reason": f"该指数直接锚定 {meta['name']} 股票期权及中金所 {fut}/{opt} 机构持仓",
            "anchor_etf": etf,
            "anchor_etf_name": meta["name"],
            "anchor_index": std,
            "cffex_futures": fut,
            "cffex_option": opt,
            "style": meta["style"],
        }

    mv = circ_mv_yi or 0.0
    if board == MarketBoard.STAR:
        etf, fut, opt = "588000.SH", "IC", "MO"
        reason = "科创板标的，锚定科创50ETF股票期权及中盘成长/中证1000衍生品机构风向"
    elif board == MarketBoard.CHINEXT:
        etf, fut, opt = "159915.SZ", "IM", "MO"
        reason = "创业板标的，锚定创业板ETF股票期权及中小盘中证1000衍生品机构风向"
    elif board == MarketBoard.BSE:
        etf, fut, opt = "510500.SH", "IM", "MO"
        reason = "北交所小微盘标的，锚定中证500ETF期权及中证1000(IM/MO)中小盘风险偏好风向"
    elif std.endswith(".SH") and mv >= 2500.0:
        etf, fut, opt = "510050.SH", "IH", "HO"
        reason = f"沪市超大盘权重（流通市值约 {mv:.0f} 亿），锚定上证50ETF股票期权与 IH/HO 蓝筹机构多空"
    elif mv >= 800.0:
        etf = "159901.SZ" if std.endswith(".SZ") else "510300.SH"
        fut, opt = "IF", "IO"
        reason = f"大盘核心权重（流通市值约 {mv:.0f} 亿），锚定 {ETF_OPTION_UNDERLYINGS[etf]['name']} 期权与 IF/IO 机构多空"
    elif mv >= 200.0:
        etf, fut, opt = "510500.SH", "IC", "MO"
        reason = f"中盘成长风格（流通市值约 {mv:.0f} 亿），锚定中证500ETF股票期权与 IC/MO 机构多空"
    else:
        etf, fut, opt = "510500.SH", "IM", "MO"
        reason = "中小盘高弹性标的，锚定中证500ETF股票期权与中证1000(IM/MO)机构多空对冲温度计"

    meta = ETF_OPTION_UNDERLYINGS[etf]
    return {
        "match_mode": "style_beta_anchor",
        "match_reason": reason,
        "anchor_etf": etf,
        "anchor_etf_name": meta["name"],
        "anchor_index": meta["index_symbol"],
        "cffex_futures": fut,
        "cffex_option": opt,
        "style": meta["style"],
    }


def compute_rolling_beta_corr(
    stock_series: list[tuple[str, float]],
    bench_series: list[tuple[str, float]],
    window: int = 60,
) -> dict[str, float | int | None]:
    """按交易日期对齐计算个股相对锚定 ETF/指数的滚动 Beta 与相关系数。"""
    bench_map = {d: c for d, c in bench_series if c > 0}
    aligned = [(d, c, bench_map[d]) for d, c in stock_series if c > 0 and d in bench_map]
    aligned = aligned[-(window + 1) :]
    if len(aligned) < 12:
        return {"beta": None, "correlation": None, "sample_days": len(aligned)}

    s_px = np.array([x[1] for x in aligned], dtype=np.float64)
    b_px = np.array([x[2] for x in aligned], dtype=np.float64)
    s_ret = np.diff(s_px) / s_px[:-1]
    b_ret = np.diff(b_px) / b_px[:-1]

    b_var = float(np.var(b_ret))
    s_std = float(np.std(s_ret))
    b_std = float(np.std(b_ret))
    if b_var <= 1e-12 or s_std <= 1e-12 or b_std <= 1e-12:
        return {"beta": None, "correlation": None, "sample_days": len(s_ret)}

    cov = float(np.cov(s_ret, b_ret, ddof=0)[0, 1])
    beta = round(cov / b_var, 2)
    corr = round(cov / (s_std * b_std), 2)
    return {"beta": beta, "correlation": corr, "sample_days": len(s_ret)}


def evaluate_stock_derivatives_fusion(
    *,
    margin_latest: dict[str, Any] | None,
    org_lhb_summary: dict[str, Any] | None,
    anchor_stat: dict[str, Any] | None,
    anchor_chain: dict[str, Any] | None,
    cffex_summary: dict[str, Any] | None,
    stock_pct_chg: float = 0.0,
) -> dict[str, Any]:
    """融合个股两融杠杆多空、龙虎榜机构买卖、锚定期权情绪与中金所机构多空，输出量化共振研判。"""
    score = 50.0
    bull_factors: list[str] = []
    bear_factors: list[str] = []
    divergence_alerts: list[str] = []

    # 1. 个股融资融券杠杆多空单（±18分）
    score = _score_margin_signal(
        margin_latest, score, bear_factors, bull_factors, divergence_alerts
    )

    # 2. 个股龙虎榜机构专用席位净买卖（±12分）
    if org_lhb_summary and org_lhb_summary.get("appearances", 0) > 0:
        net_yi = float(org_lhb_summary.get("total_net_buy_yi") or 0.0)
        if net_yi >= 0.3:
            score += min(12.0, 5.0 + net_yi * 3.0)
            bull_factors.append(
                f"近 60 日龙虎榜机构席位上榜 {org_lhb_summary['appearances']} 次，累计净买入 +{net_yi:.2f} 亿元"
            )
        elif net_yi <= -0.3:
            score -= min(12.0, 5.0 + abs(net_yi) * 3.0)
            bear_factors.append(
                f"近 60 日龙虎榜机构席位上榜 {org_lhb_summary['appearances']} 次，累计净卖出 {net_yi:.2f} 亿元"
            )

    # 3. 锚定股票期权 PCR / Max Pain / IV 环境（±12分）
    if anchor_stat:
        oi_pcr = float(anchor_stat.get("oi_pcr") or 0.0)
        vol_pcr = float(anchor_stat.get("volume_pcr") or 0.0)
        if oi_pcr >= 95.0:
            score += 5.0
            bull_factors.append(f"锚定股票期权持仓 PCR={oi_pcr:.1f}% 处于高位，机构卖沽护盘/悲观情绪接近极值")
        elif 0 < oi_pcr <= 55.0:
            score -= 4.0
            bear_factors.append(f"锚定股票期权持仓 PCR={oi_pcr:.1f}% 偏低，认购拥挤警惕短期获利回吐")
        if vol_pcr >= 105.0:
            score -= 4.0
            bear_factors.append(f"当日认沽成交激增（成交量 PCR={vol_pcr:.1f}%），短线避险买盘升温")

    if anchor_chain:
        mp = (anchor_chain.get("max_pain") or {}).get("distance_pct")
        if mp is not None:
            if -1.5 <= mp <= 3.5:
                score += 2.0
                bull_factors.append(f"锚定期权最大痛点距现价 {mp:+.2f}%，到期引力偏暖")
            elif mp <= -4.0:
                score -= 3.0
                bear_factors.append(f"锚定标的显著高于最大痛点（痛点偏离 {mp:+.2f}%），警惕交割前向痛点回归")
        gex_yi = float(anchor_chain.get("net_gex_yi") or 0.0)
        if gex_yi <= -1.0:
            divergence_alerts.append(f"锚定期权处于负 Gamma 区间（Net GEX={gex_yi:+.2f} 亿），单边波动易被做市商对冲放大")

    # 4. 中金所机构每日多空单变动（±12分）
    if cffex_summary:
        top20_net_chg = float(cffex_summary.get("top20_net_chg") or 0.0)
        citic_net_chg = cffex_summary.get("citic_net_chg")
        prod = str(cffex_summary.get("product") or "")
        if top20_net_chg >= 1500:
            score += 7.0
            bull_factors.append(f"中金所 {prod} 前20机构当日净增仓 +{top20_net_chg:.0f} 手（加多/减空）")
        elif top20_net_chg <= -1500:
            score -= 7.0
            bear_factors.append(f"中金所 {prod} 前20机构当日净增空 {top20_net_chg:.0f} 手（加空/减多）")
            if stock_pct_chg >= 2.5:
                divergence_alerts.append(f"量价背离预警：个股上涨 {stock_pct_chg:+.2f}% 但对应 {prod} 机构大举加空，警惕冲高回落")

        if citic_net_chg is not None:
            if citic_net_chg >= 600:
                score += 5.0
                bull_factors.append(f"中信期货席位 {prod} 当日净加多/平空 +{citic_net_chg:.0f} 手")
            elif citic_net_chg <= -600:
                score -= 5.0
                bear_factors.append(f"中信期货席位 {prod} 当日净加空/减多 {citic_net_chg:.0f} 手")

    final_score = round(max(0.0, min(100.0, score)), 1)
    if final_score >= 65.0:
        regime = "多空共振偏多"
        stance = "bullish"
    elif final_score >= 54.0:
        regime = "温和偏多"
        stance = "mild_bull"
    elif final_score <= 35.0:
        regime = "机构对冲承压"
        stance = "bearish"
    elif final_score <= 46.0:
        regime = "温和偏空/谨慎"
        stance = "mild_bear"
    else:
        regime = "多空均衡博弈"
        stance = "neutral"

    return {
        "score": final_score,
        "regime": regime,
        "stance": stance,
        "bull_factors": bull_factors,
        "bear_factors": bear_factors,
        "divergence_alerts": divergence_alerts,
    }


def _score_margin_signal(
    margin_latest: dict[str, Any] | None,
    score,
    bear_factors: list[str],
    bull_factors: list[str],
    divergence_alerts: list[str],
):
    if margin_latest:
        rz_net_1d_wan = float(margin_latest.get("rz_net_buy_wan") or 0.0)
        rz_net_5d_wan = float(margin_latest.get("rz_net_buy_5d_wan") or 0.0)
        rq_net_1d_shares = float(margin_latest.get("rq_net_sell_shares") or 0.0)
        rz_ratio = float(margin_latest.get("rz_balance_ratio_pct") or 0.0)
        if rz_net_1d_wan >= 1500.0:
            score += 7.0
            bull_factors.append(
                f"个股当日融资净买入 +{rz_net_1d_wan / 1e4:.2f} 亿元，杠杆多头主动加仓"
            )
        elif rz_net_1d_wan <= -1500.0:
            score -= 7.0
            bear_factors.append(f"个股当日融资净偿还 {rz_net_1d_wan / 1e4:.2f} 亿元，杠杆多头撤离")

        if rz_net_5d_wan >= 3000.0:
            score += 6.0
            bull_factors.append(
                f"近 5 日融资累计净买入 +{rz_net_5d_wan / 1e4:.2f} 亿元，多头资金延续"
            )
        elif rz_net_5d_wan <= -3000.0:
            score -= 6.0
            bear_factors.append(f"近 5 日融资累计净流出 {rz_net_5d_wan / 1e4:.2f} 亿元，杠杆承压")

        if rq_net_1d_shares >= 50_000:
            score -= 5.0
            bear_factors.append(
                f"当日融券净卖出 +{rq_net_1d_shares / 1e4:.2f} 万股，空头对冲/做空意愿抬头"
            )
        elif rq_net_1d_shares <= -50_000:
            score += 3.0
            bull_factors.append(f"当日融券净偿还 {abs(rq_net_1d_shares) / 1e4:.2f} 万股，空头回补")

        if rz_ratio >= 8.0:
            divergence_alerts.append(
                f"融资余额占流通市值达 {rz_ratio:.2f}%，高杠杆筹码拥挤需防波动踩踏"
            )
    return score


def classify_capital_profile(
    *,
    main_net_5d_wan: float | None,
    main_net_ratio: float | None,
    margin_latest: dict[str, Any] | None,
    org_lhb_summary: dict[str, Any] | None,
    turnover_rate: float | None = None,
    stock_pct_chg: float = 0.0,
) -> dict[str, Any]:
    """融合主力资金流、两融杠杆、机构龙虎榜与换手率生成四维资金画像（识别真机构 vs 杠杆接盘）。"""
    rz_net_5d = float((margin_latest or {}).get("rz_net_buy_5d_wan") or 0.0)
    rz_ratio = float((margin_latest or {}).get("rz_balance_ratio_pct") or 0.0)
    rq_net_1d = float((margin_latest or {}).get("rq_net_sell_shares") or 0.0)
    org_net_yi = float((org_lhb_summary or {}).get("total_net_buy_yi") or 0.0)
    org_apps = int((org_lhb_summary or {}).get("appearances") or 0)
    mn_5d = float(main_net_5d_wan) if main_net_5d_wan is not None else 0.0
    mn_ratio = float(main_net_ratio) if main_net_ratio is not None else 0.0
    tr = float(turnover_rate) if turnover_rate is not None else 0.0

    evidences: list[str] = []
    if main_net_5d_wan is not None:
        evidences.append(f"近5日主力净流 {mn_5d:+.0f} 万元（最新占比 {mn_ratio:+.1f}%）")
    if margin_latest:
        evidences.append(
            f"5日融资净买 {rz_net_5d:+.0f} 万元（融资占比 {rz_ratio:.1f}%），当日融券净卖 {rq_net_1d / 1e4:+.2f} 万股"
        )
    if org_apps > 0:
        evidences.append(f"近90日机构龙虎榜上榜 {org_apps} 次，累计净买 {org_net_yi:+.2f} 亿元")

    # 1. 高危：散户杠杆接盘型（主力净流出，但融资大幅加杠杆且占比高）
    if (mn_5d <= -2000.0 and rz_net_5d >= 2000.0) or (rz_ratio >= 8.0 and mn_5d < 0):
        return {
            "profile_code": "retail_leverage_baghold",
            "label": "散户杠杆接盘型（高危预警）",
            "tone": "danger",
            "risk_warning": "主力资金暗中派发而杠杆融资盘逆势加仓，一旦趋势转弱易引发融资盘踩踏，切忌高位追接",
            "evidences": evidences,
        }

    # 2. 机构趋势锁仓型（主力净流入 / 机构龙虎榜净买，换手温和，融券无异动）
    if (mn_5d >= 1500.0 or org_net_yi >= 0.4) and (tr <= 10.0 or tr == 0.0) and rq_net_1d < 80_000:
        return {
            "profile_code": "institution_trend_lock",
            "label": "机构趋势锁仓型",
            "tone": "ok",
            "risk_warning": "",
            "evidences": evidences,
        }

    # 3. 游资接力博弈型（高换手、大振幅或频繁上榜短线博弈）
    if tr >= 12.0 or (abs(stock_pct_chg) >= 7.0 and org_apps > 0 and org_net_yi < 0.2):
        return {
            "profile_code": "hot_money_relay",
            "label": "游资接力博弈型",
            "tone": "warn",
            "risk_warning": "筹码高频换手驱动，短线弹性大但延续性依赖大盘情绪与连板高度，严守快进快出止损纪律",
            "evidences": evidences,
        }

    return {
        "profile_code": "balanced_transition",
        "label": "多空均衡过渡型",
        "tone": "muted",
        "risk_warning": "",
        "evidences": evidences,
    }


def _default_expiry_months(ref_date: date) -> list[str]:
    """按 A 股 ETF 期权标准到期规则（当月、下月及随后两个季月）生成 YYYY-MM 列表。"""
    # 每月第 4 个周三到期，若超过 25 号则当月视为已到期顺延至下月
    start_m = ref_date.month + (1 if ref_date.day >= 26 else 0)
    start_y = ref_date.year + (1 if start_m > 12 else 0)
    start_m = ((start_m - 1) % 12) + 1

    months: list[tuple[int, int]] = [(start_y, start_m)]
    # 下月
    nm_y = start_y + (1 if start_m == 12 else 0)
    nm_m = 1 if start_m == 12 else start_m + 1
    months.append((nm_y, nm_m))
    # 随后两个季月（3/6/9/12）
    y, m = nm_y, nm_m
    while len(months) < 4:
        m += 1
        if m > 12:
            m = 1
            y += 1
        if m in (3, 6, 9, 12) and (y, m) not in months:
            months.append((y, m))
    return [f"{yy:04d}-{mm:02d}" for yy, mm in months]


# =============================================================================
# 核心异步引擎类
# =============================================================================
