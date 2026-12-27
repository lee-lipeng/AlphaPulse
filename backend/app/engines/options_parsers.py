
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

import csv
import io
import math
import re
from collections import defaultdict
from datetime import date
from typing import Any

# =============================================================================
# 权威品种元数据目录（9 大 A 股场内股票期权 + 7 大中金所股指衍生品）
# =============================================================================
ETF_OPTION_UNDERLYINGS: dict[str, dict[str, Any]] = {
    "510050.SH": {
        "symbol": "510050.SH",
        "code": "510050",
        "name": "上证50ETF",
        "exchange": "SSE",
        "sina_cate": "50ETF",
        "index_symbol": "000016.SH",
        "index_name": "上证50",
        "cffex_futures": "IH",
        "cffex_option": "HO",
        "style": "超大盘蓝筹",
        "contract_unit": 10_000,
        "qvix_cols": (1, 2, 3, 4),
    },
    "510300.SH": {
        "symbol": "510300.SH",
        "code": "510300",
        "name": "沪深300ETF(华泰)",
        "exchange": "SSE",
        "sina_cate": "300ETF",
        "index_symbol": "000300.SH",
        "index_name": "沪深300",
        "cffex_futures": "IF",
        "cffex_option": "IO",
        "style": "大盘核心资产",
        "contract_unit": 10_000,
        "qvix_cols": (9, 10, 11, 12),
    },
    "510500.SH": {
        "symbol": "510500.SH",
        "code": "510500",
        "name": "中证500ETF(南方)",
        "exchange": "SSE",
        "sina_cate": "500ETF",
        "index_symbol": "000905.SH",
        "index_name": "中证500",
        "cffex_futures": "IC",
        "cffex_option": "MO",
        "style": "中盘成长",
        "contract_unit": 10_000,
        "qvix_cols": (67, 68, 69, 70),
    },
    "588000.SH": {
        "symbol": "588000.SH",
        "code": "588000",
        "name": "科创50ETF(华夏)",
        "exchange": "SSE",
        "sina_cate": "科创50",
        "index_symbol": "000688.SH",
        "index_name": "科创50",
        "cffex_futures": "IC",
        "cffex_option": "MO",
        "style": "科创硬科技",
        "contract_unit": 10_000,
        "qvix_cols": (83, 84, 85, 86),
    },
    "588080.SH": {
        "symbol": "588080.SH",
        "code": "588080",
        "name": "科创50ETF(易方达)",
        "exchange": "SSE",
        "sina_cate": "易方达科创50",
        "index_symbol": "000688.SH",
        "index_name": "科创50",
        "cffex_futures": "IC",
        "cffex_option": "MO",
        "style": "科创硬科技",
        "contract_unit": 10_000,
        "qvix_cols": (83, 84, 85, 86),
    },
    "159915.SZ": {
        "symbol": "159915.SZ",
        "code": "159915",
        "name": "创业板ETF",
        "exchange": "SZSE",
        "sina_cate": "创业板ETF",
        "index_symbol": "399006.SZ",
        "index_name": "创业板指",
        "cffex_futures": "IM",
        "cffex_option": "MO",
        "style": "创业板成长",
        "contract_unit": 10_000,
        "qvix_cols": (71, 72, 73, 74),
    },
    "159919.SZ": {
        "symbol": "159919.SZ",
        "code": "159919",
        "name": "沪深300ETF(嘉实)",
        "exchange": "SZSE",
        "sina_cate": "嘉实300ETF",
        "index_symbol": "000300.SH",
        "index_name": "沪深300",
        "cffex_futures": "IF",
        "cffex_option": "IO",
        "style": "大盘核心资产",
        "contract_unit": 10_000,
        "qvix_cols": (9, 10, 11, 12),
    },
    "159922.SZ": {
        "symbol": "159922.SZ",
        "code": "159922",
        "name": "中证500ETF(嘉实)",
        "exchange": "SZSE",
        "sina_cate": "嘉实500ETF",
        "index_symbol": "000905.SH",
        "index_name": "中证500",
        "cffex_futures": "IC",
        "cffex_option": "MO",
        "style": "中盘成长",
        "contract_unit": 10_000,
        "qvix_cols": (67, 68, 69, 70),
    },
    "159901.SZ": {
        "symbol": "159901.SZ",
        "code": "159901",
        "name": "深证100ETF",
        "exchange": "SZSE",
        "sina_cate": "深证100ETF",
        "index_symbol": "399001.SZ",
        "index_name": "深证成指",
        "cffex_futures": "IF",
        "cffex_option": "IO",
        "style": "深市核心龙头",
        "contract_unit": 10_000,
        "qvix_cols": (75, 76, 77, 78),
    },
}

_CODE_TO_UNDERLYING: dict[str, str] = {v["code"]: k for k, v in ETF_OPTION_UNDERLYINGS.items()}

CFFEX_PRODUCTS: dict[str, dict[str, Any]] = {
    "IF": {
        "product": "IF",
        "name": "沪深300股指期货",
        "kind": "futures",
        "index_symbol": "000300.SH",
        "etf_symbol": "510300.SH",
        "multiplier": 300,
        "style": "大盘核心权重",
    },
    "IH": {
        "product": "IH",
        "name": "上证50股指期货",
        "kind": "futures",
        "index_symbol": "000016.SH",
        "etf_symbol": "510050.SH",
        "multiplier": 300,
        "style": "超大盘蓝筹",
    },
    "IC": {
        "product": "IC",
        "name": "中证500股指期货",
        "kind": "futures",
        "index_symbol": "000905.SH",
        "etf_symbol": "510500.SH",
        "multiplier": 200,
        "style": "中盘成长/量化中性",
    },
    "IM": {
        "product": "IM",
        "name": "中证1000股指期货",
        "kind": "futures",
        "index_symbol": "000852.SH",
        "etf_symbol": "159915.SZ",
        "multiplier": 200,
        "style": "中小微盘/雪球对冲",
    },
    "IO": {
        "product": "IO",
        "name": "沪深300股指期权",
        "kind": "option",
        "index_symbol": "000300.SH",
        "etf_symbol": "510300.SH",
        "multiplier": 100,
        "style": "大盘期权持仓",
    },
    "MO": {
        "product": "MO",
        "name": "中证1000股指期权",
        "kind": "option",
        "index_symbol": "000852.SH",
        "etf_symbol": "159915.SZ",
        "multiplier": 100,
        "style": "中小盘期权持仓",
    },
    "HO": {
        "product": "HO",
        "name": "上证50股指期权",
        "kind": "option",
        "index_symbol": "000016.SH",
        "etf_symbol": "510050.SH",
        "multiplier": 100,
        "style": "蓝筹期权持仓",
    },
}

KEY_INSTITUTIONS: tuple[str, ...] = (
    "中信期货",
    "国泰君安",
    "东证期货",
    "海通期货",
    "华泰期货",
    "银河期货",
    "广发期货",
    "光大期货",
    "申银万国",
    "浙商期货",
)

A_SHARE_OPTION_DISCLOSURE = (
    "制度口径说明：中国大陆 A 股目前尚未上市单只普通股票的场内期权（个股期权仅存在券商柜台私下报价的 OTC 场外期权，"
    "无公开逐日机构多空持仓明细）。本模块实时接入上交所/深交所全部 9 大场内股票期权（ETF 期权）、中金所 7 大股指期货与股指期权"
    "前 20 机构每日多空持仓龙虎榜、ETF 期权经营机构龙虎榜，并与个股每日融资融券杠杆多空单及龙虎榜机构席位深度联动分析。"
)

_BROKER_SUFFIX_RE = re.compile(r"[\(（]代客[\)）]|\s+")
_CON_OP_RE = re.compile(r"CON_OP_(\d+)")
_HQ_LINE_RE = re.compile(r'var\s+hq_str_(\w+)\s*=\s*"([^"]*)"')


# =============================================================================
# 通用数值清洗与纯函数解析器（严格可单测）
# =============================================================================
def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return default if (math.isnan(val) or math.isinf(val)) else float(val)
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s or s in ("-", "--", "None", "null", "nan", "NaN"):
        return default
    try:
        v = float(s)
        return default if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return default


def _to_opt_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s or s in ("-", "--", "None", "null", "nan", "NaN"):
        return None
    try:
        v = float(s)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return None


def normalize_broker_name(raw: str) -> str:
    """标准化期货/期权会员机构简称，去除 `(代客)` 后缀以便跨日聚合追踪。"""
    cleaned = _BROKER_SUFFIX_RE.sub("", (raw or "").strip())
    return cleaned


def _standard_option_underlying(raw_code: str) -> str | None:
    """将 6 位代码或标准代码规范化为 9 大场内股票期权标准代码。"""
    clean = (raw_code or "").strip().upper()
    if clean in ETF_OPTION_UNDERLYINGS:
        return clean
    code6 = clean.split(".")[0]
    return _CODE_TO_UNDERLYING.get(code6)


def parse_sse_daily_stats(rows: list[dict[str, Any]], trade_date: date) -> list[dict[str, Any]]:
    """解析上交所官网股票期权每日统计 JSON。"""
    out: list[dict[str, Any]] = []
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "").strip()
        underlying = _standard_option_underlying(code)
        if not underlying:
            continue
        meta = ETF_OPTION_UNDERLYINGS[underlying]
        call_vol = _to_float(r.get("CALL_VOLUME"))
        put_vol = _to_float(r.get("PUT_VOLUME"))
        total_vol = _to_float(r.get("TOTAL_VOLUME")) or (call_vol + put_vol)
        call_oi = _to_float(r.get("LEAVES_CALL_QTY"))
        put_oi = _to_float(r.get("LEAVES_PUT_QTY"))
        total_oi = _to_float(r.get("LEAVES_QTY")) or (call_oi + put_oi)
        vol_pcr = _to_float(r.get("CP_RATE"))
        if vol_pcr <= 0 and call_vol > 0:
            vol_pcr = round(put_vol / call_vol * 100.0, 2)
        oi_pcr = round(put_oi / call_oi * 100.0, 2) if call_oi > 0 else 0.0
        out.append(
            {
                "underlying": underlying,
                "trade_date": trade_date,
                "name": meta["name"],
                "exchange": "SSE",
                "contract_count": int(_to_float(r.get("CONTRACT_VOLUME"))),
                "total_volume": total_vol,
                "call_volume": call_vol,
                "put_volume": put_vol,
                "volume_pcr": round(vol_pcr, 2),
                "total_oi": total_oi,
                "call_oi": call_oi,
                "put_oi": put_oi,
                "oi_pcr": oi_pcr,
                "total_amount_wan": _to_float(r.get("TOTAL_MONEY")),
                "qvix": None,
            }
        )
    return out


def parse_szse_daily_stats(rows: list[dict[str, Any]], trade_date: date) -> list[dict[str, Any]]:
    """解析深交所官网股票期权日度概况 JSON。"""
    out: list[dict[str, Any]] = []
    for r in rows:
        code = str(r.get("bddm") or "").strip()
        underlying = _standard_option_underlying(code)
        if not underlying:
            continue
        meta = ETF_OPTION_UNDERLYINGS[underlying]
        call_vol = _to_float(r.get("rccjl"))
        put_vol = _to_float(r.get("rpcjl"))
        total_vol = _to_float(r.get("cjl")) or (call_vol + put_vol)
        call_oi = _to_float(r.get("wpcrchys"))
        put_oi = _to_float(r.get("wpcrphys"))
        total_oi = _to_float(r.get("wpchyzs")) or (call_oi + put_oi)
        vol_pcr = round(put_vol / call_vol * 100.0, 2) if call_vol > 0 else 0.0
        oi_pcr = _to_float(r.get("rcrpccb"))
        if oi_pcr <= 0 and call_oi > 0:
            oi_pcr = round(put_oi / call_oi * 100.0, 2)
        out.append(
            {
                "underlying": underlying,
                "trade_date": trade_date,
                "name": meta["name"],
                "exchange": "SZSE",
                "contract_count": 0,
                "total_volume": total_vol,
                "call_volume": call_vol,
                "put_volume": put_vol,
                "volume_pcr": vol_pcr,
                "total_oi": total_oi,
                "call_oi": call_oi,
                "put_oi": put_oi,
                "oi_pcr": round(oi_pcr, 2),
                "total_amount_wan": 0.0,
                "qvix": None,
            }
        )
    return out


def parse_cffex_ccpm_csv(
    raw_bytes: bytes,
    product: str,
    trade_date: date,
) -> tuple[list[dict[str, Any]], list[str]]:
    """解析中金所官网每日会员成交及持仓排名 CSV（全合约合并为单品种机构净多空单）。

    返回 `(broker_merged_rows, contracts_seen)`。
    """
    if not raw_bytes or b"<html" in raw_bytes[:240].lower():
        return [], []
    text = raw_bytes.decode("gbk", errors="replace")
    reader = csv.reader(io.StringIO(text))
    prod = product.strip().upper()

    agg: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "volume": 0.0,
            "volume_chg": 0.0,
            "long_oi": 0.0,
            "long_chg": 0.0,
            "short_oi": 0.0,
            "short_chg": 0.0,
        }
    )
    contracts: list[str] = []
    seen_contracts: set[str] = set()

    for row in reader:
        if len(row) < 12:
            continue
        first = row[0].strip()
        if not first or not first[0].isdigit():
            continue
        contract = row[1].strip().upper()
        rank_str = row[2].strip()
        if not contract or not rank_str.isdigit():
            continue
        if contract not in seen_contracts:
            seen_contracts.add(contract)
            contracts.append(contract)

        # 三组独立排名的会员席位：成交量(3..5)、持买单量/多单(6..8)、持卖单量/空单(9..11)
        vol_broker = normalize_broker_name(row[3])
        if vol_broker and "合计" not in vol_broker:
            agg[vol_broker]["volume"] += _to_float(row[4])
            agg[vol_broker]["volume_chg"] += _to_float(row[5])

        long_broker = normalize_broker_name(row[6])
        if long_broker and "合计" not in long_broker:
            agg[long_broker]["long_oi"] += _to_float(row[7])
            agg[long_broker]["long_chg"] += _to_float(row[8])

        short_broker = normalize_broker_name(row[9])
        if short_broker and "合计" not in short_broker:
            agg[short_broker]["short_oi"] += _to_float(row[10])
            agg[short_broker]["short_chg"] += _to_float(row[11])

    out: list[dict[str, Any]] = []
    for broker, stats in agg.items():
        net_oi = stats["long_oi"] - stats["short_oi"]
        net_chg = stats["long_chg"] - stats["short_chg"]
        out.append(
            {
                "product": prod,
                "trade_date": trade_date,
                "broker": broker,
                "volume": round(stats["volume"], 1),
                "volume_chg": round(stats["volume_chg"], 1),
                "long_oi": round(stats["long_oi"], 1),
                "long_chg": round(stats["long_chg"], 1),
                "short_oi": round(stats["short_oi"], 1),
                "short_chg": round(stats["short_chg"], 1),
                "net_oi": round(net_oi, 1),
                "net_chg": round(net_chg, 1),
            }
        )
    out.sort(key=lambda x: x["long_oi"] + x["short_oi"], reverse=True)
    return out, contracts


def parse_em_option_lhb(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """解析东方财富 `RPT_IF_BILLBOARD_TD` ETF 股票期权机构龙虎榜。"""
    out: list[dict[str, Any]] = []
    for r in rows:
        underlying = _standard_option_underlying(str(r.get("SECURITY_CODE") or ""))
        if not underlying:
            continue
        raw_date = str(r.get("TRADE_DATE") or "")[:10]
        try:
            td = date.fromisoformat(raw_date)
        except ValueError:
            continue
        trade_type = str(r.get("TRADE_TYPE") or "").strip()
        broker = str(r.get("MEMBER_NAME_ABBR") or "").strip()
        if not trade_type or not broker:
            continue
        rank = int(_to_float(r.get("MEMBER_RANK")))
        if trade_type == "认购交易量":
            qty = _to_float(r.get("BUY_VOLUME"))
            chg = _to_float(r.get("BUY_VOLUME_CHANGE"))
            net_qty = _to_float(r.get("NET_BUY_VOLUME"))
            ratio = _to_float(r.get("BUY_VOLUME_RATIO"))
        elif trade_type == "认沽交易量":
            qty = _to_float(r.get("SELL_VOLUME"))
            chg = _to_float(r.get("SELL_VOLUME_CHANGE"))
            net_qty = _to_float(r.get("NET_SELL_VOLUME"))
            ratio = _to_float(r.get("SELL_VOLUME_RATIO"))
        elif trade_type == "认购持仓量":
            qty = _to_float(r.get("BUY_POSITION"))
            chg = _to_float(r.get("BUY_POSITION_CHANGE"))
            net_qty = _to_float(r.get("NET_BUY_POSITION"))
            ratio = _to_float(r.get("BUY_POSITION_RATIO"))
        elif trade_type == "认沽持仓量":
            qty = _to_float(r.get("SELL_POSITION"))
            chg = _to_float(r.get("SELL_POSITION_CHANGE"))
            net_qty = _to_float(r.get("NET_SELL_POSITION"))
            ratio = _to_float(r.get("SELL_POSITION_RATIO"))
        else:
            continue
        out.append(
            {
                "underlying": underlying,
                "trade_date": td,
                "trade_type": trade_type,
                "broker": broker,
                "rank": rank,
                "qty": round(qty, 1),
                "qty_change": round(chg, 1),
                "net_qty": round(net_qty, 1),
                "ratio": round(ratio, 4),
            }
        )
    return out


def parse_sina_option_quotes(
    hq_text: str,
    call_codes: set[str],
    put_codes: set[str],
) -> list[dict[str, Any]]:
    """解析新浪 `CON_OP_`（实时量价与持仓）和 `CON_SO_`（Greeks 与 IV）批量快照。"""
    op_map: dict[str, list[str]] = {}
    so_map: dict[str, list[str]] = {}
    for m in _HQ_LINE_RE.finditer(hq_text or ""):
        key, payload = m.group(1), m.group(2)
        if not payload:
            continue
        parts = payload.split(",")
        if key.startswith("CON_OP_"):
            op_map[key[7:]] = parts
        elif key.startswith("CON_SO_"):
            so_map[key[7:]] = parts

    contracts: list[dict[str, Any]] = []
    for code, op in op_map.items():
        if len(op) < 43:
            continue
        side = "call" if code in call_codes else ("put" if code in put_codes else "")
        if not side:
            # 兜底根据合约简称判断认购/认沽
            name_hint = op[37] if len(op) > 37 else ""
            if "购" in name_hint:
                side = "call"
            elif "沽" in name_hint:
                side = "put"
            else:
                continue

        so = so_map.get(code) or []
        strike = _to_float(op[7])
        if strike <= 0:
            continue
        name = op[37].strip() if len(op) > 37 else code
        # 识别除权除息非标准调整合约（名称含 A/B/C 或 op[43] != 'M'）
        is_adjusted = (len(op) > 43 and op[43].strip() not in ("", "M")) or bool(
            re.search(r"[ABC]$", name)
        )
        expiry_date = op[46].strip() if len(op) > 46 else ""
        days_left = int(_to_float(op[47])) if len(op) > 47 else None
        # CON_SO 字段：0=简称, 4=成交量, 5=Delta, 6=Gamma, 7=Theta, 8=Vega, 9=IV, 12=交易代码, 15=理论价
        delta = _to_opt_float(so[5]) if len(so) > 5 else None
        gamma = _to_opt_float(so[6]) if len(so) > 6 else None
        theta = _to_opt_float(so[7]) if len(so) > 7 else None
        vega = _to_opt_float(so[8]) if len(so) > 8 else None
        iv = _to_opt_float(so[9]) if len(so) > 9 else None
        # 新浪返回的 IV 为小数形式（如 0.215 代表 21.5%），统一转为百分比便于阅读
        iv_pct = round(iv * 100.0, 2) if (iv is not None and 0.0 < iv < 5.0) else (round(iv, 2) if iv is not None and iv >= 5.0 else None)

        contracts.append(
            {
                "code": code,
                "name": name,
                "side": side,
                "strike": round(strike, 4),
                "is_adjusted": is_adjusted,
                "price": round(_to_float(op[2]), 4),
                "bid": round(_to_float(op[1]), 4),
                "ask": round(_to_float(op[3]), 4),
                "prev_close": round(_to_float(op[8]), 4),
                "pct_chg": round(_to_float(op[6]), 2),
                "volume": round(_to_float(op[41]), 1),
                "amount": round(_to_float(op[42]), 2),
                "oi": round(_to_float(op[5]), 1),
                "delta": round(delta, 4) if delta is not None else None,
                "gamma": round(gamma, 4) if gamma is not None else None,
                "theta": round(theta, 4) if theta is not None else None,
                "vega": round(vega, 4) if vega is not None else None,
                "iv_pct": iv_pct,
                "expiry_date": expiry_date,
                "days_left": days_left,
            }
        )
    return contracts


# =============================================================================
# 本地 Black-Scholes-Merton 隐含波动率反解与 Greeks 补算（解决深交所期权缺少 CON_SO 问题）
# =============================================================================
