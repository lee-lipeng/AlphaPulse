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

import asyncio
import csv
import io
import math
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.http import create_direct_async_client
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.lake import MarketDataLake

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
    if margin_latest:
        rz_net_1d_wan = float(margin_latest.get("rz_net_buy_wan") or 0.0)
        rz_net_5d_wan = float(margin_latest.get("rz_net_buy_5d_wan") or 0.0)
        rq_net_1d_shares = float(margin_latest.get("rq_net_sell_shares") or 0.0)
        rz_ratio = float(margin_latest.get("rz_balance_ratio_pct") or 0.0)
        if rz_net_1d_wan >= 1500.0:
            score += 7.0
            bull_factors.append(f"个股当日融资净买入 +{rz_net_1d_wan / 1e4:.2f} 亿元，杠杆多头主动加仓")
        elif rz_net_1d_wan <= -1500.0:
            score -= 7.0
            bear_factors.append(f"个股当日融资净偿还 {rz_net_1d_wan / 1e4:.2f} 亿元，杠杆多头撤离")

        if rz_net_5d_wan >= 3000.0:
            score += 6.0
            bull_factors.append(f"近 5 日融资累计净买入 +{rz_net_5d_wan / 1e4:.2f} 亿元，多头资金延续")
        elif rz_net_5d_wan <= -3000.0:
            score -= 6.0
            bear_factors.append(f"近 5 日融资累计净流出 {rz_net_5d_wan / 1e4:.2f} 亿元，杠杆承压")

        if rq_net_1d_shares >= 50_000:
            score -= 5.0
            bear_factors.append(f"当日融券净卖出 +{rq_net_1d_shares / 1e4:.2f} 万股，空头对冲/做空意愿抬头")
        elif rq_net_1d_shares <= -50_000:
            score += 3.0
            bull_factors.append(f"当日融券净偿还 {abs(rq_net_1d_shares) / 1e4:.2f} 万股，空头回补")

        if rz_ratio >= 8.0:
            divergence_alerts.append(f"融资余额占流通市值达 {rz_ratio:.2f}%，高杠杆筹码拥挤需防波动踩踏")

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
class OptionsDerivativesEngine:
    """每日股票期权、中金所机构多空单与个股衍生品联合分析引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        cache: MemoryTTLCache,
        market_sync: MarketSyncService | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._cache = cache
        self._market_sync = market_sync
        self._sync_lock = asyncio.Lock()
        self._client = create_direct_async_client(
            timeout_sec=8.0,
            connect_timeout_sec=3.0,
            max_connections=32,
            max_keepalive_connections=8,
        )

    async def close(self) -> None:
        """关闭底层 HTTP 连接池。"""
        await self._client.aclose()

    # -------------------------------------------------------------------------
    # 底层官方/公开数据抓取（并发 + 超时安全降级）
    # -------------------------------------------------------------------------
    def _recent_trading_days(self, count: int, end_date: date | None = None) -> list[date]:
        """返回截至 end_date（默认最近交易日）的最近 N 个 A 股交易日列表（降序）。"""
        now_cn = datetime.now(CN_TZ)
        cursor = end_date or trading_calendar.last_trading_day(now_cn.date())
        # 交易日盘中 16:00 前交易所尚未公布当日终盘统计，将默认最新日包含当天及前序交易日以便自动回退
        days: list[date] = []
        guard = 0
        while len(days) < count and guard < count * 4 + 20:
            if trading_calendar.is_trading_day(cursor):
                days.append(cursor)
            cursor -= timedelta(days=1)
            guard += 1
        return days

    async def _fetch_sse_stats_for_date(self, trade_date: date) -> list[dict[str, Any]]:
        url = "https://query.sse.com.cn/commonQuery.do"
        params = {
            "isPagination": "false",
            "sqlId": "COMMON_SSE_ZQPZ_YSP_QQ_SJTJ_MRTJ_CX",
            "tradeDate": trade_date.strftime("%Y%m%d"),
        }
        try:
            resp = await self._client.get(
                url,
                params=params,
                headers={"Referer": "https://www.sse.com.cn/"},
                timeout=6.5,
            )
            if resp.status_code != 200:
                return []
            payload = resp.json()
            rows = payload.get("result") or []
            return parse_sse_daily_stats(rows, trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"上交所期权日度统计抓取失败 [{trade_date}]: {exc}")
            return []

    async def _fetch_szse_stats_for_date(self, trade_date: date) -> list[dict[str, Any]]:
        url = "https://investor.szse.cn/api/report/ShowReport/data"
        params = {
            "SHOWTYPE": "JSON",
            "CATALOGID": "ysprdzb",
            "TABKEY": "tab1",
            "txtQueryDate": trade_date.isoformat(),
        }
        try:
            resp = await self._client.get(
                url,
                params=params,
                headers={"Referer": "https://investor.szse.cn/"},
                timeout=6.5,
            )
            if resp.status_code != 200:
                return []
            payload = resp.json()
            rows = (payload[0].get("data") or []) if isinstance(payload, list) and payload else []
            return parse_szse_daily_stats(rows, trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"深交所期权日度统计抓取失败 [{trade_date}]: {exc}")
            return []

    async def _fetch_cffex_ccpm_for_date(
        self, product: str, trade_date: date
    ) -> tuple[list[dict[str, Any]], list[str]]:
        prod = product.strip().upper()
        url = (
            f"http://www.cffex.com.cn/sj/ccpm/"
            f"{trade_date.strftime('%Y%m')}/{trade_date.strftime('%d')}/{prod}_1.csv"
        )
        try:
            resp = await self._client.get(
                url,
                headers={"Referer": "http://www.cffex.com.cn/ccpm/"},
                timeout=6.5,
            )
            if resp.status_code != 200:
                return [], []
            return parse_cffex_ccpm_csv(resp.content, prod, trade_date)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"中金所 {prod} 机构持仓抓取失败 [{trade_date}]: {exc}")
            return [], []

    async def _fetch_em_option_lhb(
        self,
        trade_date: date | None = None,
        underlying: str | None = None,
    ) -> list[dict[str, Any]]:
        url = "https://datacenter-web.eastmoney.com/api/data/get"
        filters: list[str] = []
        if underlying:
            std = _standard_option_underlying(underlying)
            if std:
                filters.append(f'(SECURITY_CODE="{ETF_OPTION_UNDERLYINGS[std]["code"]}")')
        if trade_date is not None:
            filters.append(f"(TRADE_DATE='{trade_date.isoformat()}')")
        params: dict[str, str] = {
            "type": "RPT_IF_BILLBOARD_TD",
            "sty": "ALL",
            "p": "1",
            "pss": "240",
            "sr": "-1",
            "st": "TRADE_DATE",
            "source": "IFBILLBOARD",
            "client": "WEB",
            "ut": "b2884a393a59ad64002292a3e90d46a5",
        }
        if filters:
            params["filter"] = "".join(filters)
        try:
            resp = await self._client.get(url, params=params, timeout=7.0)
            if resp.status_code != 200:
                return []
            rows = (resp.json().get("result") or {}).get("data") or []
            return parse_em_option_lhb(rows)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"东财期权龙虎榜抓取失败: {exc}")
            return []

    async def _fetch_qvix_map(self) -> dict[str, list[dict[str, Any]]]:
        """抓取 optbbs 全品种日线 QVIX 波动率指数（缓存 5 分钟）。"""
        cached = await self._cache.get("options:qvix_map_v1")
        if cached is not None:
            return cached

        result: dict[str, list[dict[str, Any]]] = {k: [] for k in ETF_OPTION_UNDERLYINGS}
        try:
            resp = await self._client.get("http://1.optbbs.com/d/csv/d/k.csv", timeout=8.0)
            if resp.status_code != 200:
                return result
            text = resp.content.decode("gbk", errors="replace")
            reader = csv.reader(io.StringIO(text))
            next(reader, None)  # skip header
            rows = list(reader)[-320:]  # 仅取近约 1.3 年用于趋势与 1 年历史分位
            for row in rows:
                if not row or not row[0].strip():
                    continue
                raw_d = row[0].strip().replace("/", "-")
                try:
                    parts = raw_d.split("-")
                    td_str = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                except Exception:  # noqa: BLE001
                    continue
                for sym, meta in ETF_OPTION_UNDERLYINGS.items():
                    c_open, c_high, c_low, c_close = meta["qvix_cols"]
                    if len(row) <= c_close:
                        continue
                    close_v = _to_opt_float(row[c_close])
                    if close_v is None or close_v <= 0:
                        continue
                    result[sym].append(
                        {
                            "trade_date": td_str,
                            "open": _to_opt_float(row[c_open]) or close_v,
                            "high": _to_opt_float(row[c_high]) or close_v,
                            "low": _to_opt_float(row[c_low]) or close_v,
                            "close": round(close_v, 2),
                        }
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"optbbs QVIX 抓取失败: {exc}")

        await self._cache.set("options:qvix_map_v1", result, ttl_seconds=300.0)
        return result

    async def _fetch_sina_expiry_months(self, underlying: str) -> list[str]:
        meta = ETF_OPTION_UNDERLYINGS[underlying]
        cached_key = f"options:expiry_months:{underlying}"
        cached = await self._cache.get(cached_key)
        if cached is not None:
            return cached

        months: list[str] = []
        try:
            resp = await self._client.get(
                "https://stock.finance.sina.com.cn/futures/api/openapi.php/StockOptionService.getStockName",
                params={"exchange": "null", "cate": meta["sina_cate"]},
                headers={"Referer": "https://stock.finance.sina.com.cn/"},
                timeout=5.0,
            )
            if resp.status_code == 200:
                raw_list = (
                    ((resp.json().get("result") or {}).get("data") or {}).get("contractMonth")
                    or []
                )
                seen: set[str] = set()
                for m in raw_list:
                    ms = str(m).strip()
                    if re.match(r"^\d{4}-\d{2}$", ms) and ms not in seen:
                        seen.add(ms)
                        months.append(ms)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"新浪期权到期月查询失败 [{underlying}]: {exc}")

        if not months:
            months = _default_expiry_months(datetime.now(CN_TZ).date())
        await self._cache.set(cached_key, months, ttl_seconds=1800.0)
        return months

    async def fetch_stock_margin_history(
        self, symbol: str, limit: int = 3
    ) -> dict[str, Any]:
        """公开两融历史明细查询接口（供自动化预警与外部调用方复用，W1-08）。"""
        rows = await self._fetch_stock_margin_history(symbol, limit=limit)
        return {
            "symbol": symbol,
            "items": rows,
            "latest": rows[-1] if rows else None,
        }

    async def _fetch_stock_margin_history(
        self, symbol: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """拉取单只 A 股个股每日融资融券多空明细（东方财富公开接口）。"""
        code6 = symbol.split(".")[0]
        url = "https://datacenter-web.eastmoney.com/api/data/get"
        params = {
            "type": "RPTA_WEB_RZRQ_GGMX",
            "sty": "ALL",
            "source": "WEB",
            "p": "1",
            "ps": str(limit),
            "st": "DATE",
            "sr": "-1",
            "filter": f'(SCODE="{code6}")',
        }
        try:
            resp = await self._client.get(url, params=params, timeout=6.0)
            if resp.status_code != 200:
                return []
            rows = (resp.json().get("result") or {}).get("data") or []
            out: list[dict[str, Any]] = []
            for r in rows:
                td = str(r.get("DATE") or "")[:10]
                if not td:
                    continue
                rz_bal = _to_float(r.get("RZYE"))
                rz_buy = _to_float(r.get("RZMRE"))
                rz_repay = _to_float(r.get("RZCHE"))
                rz_net = _to_float(r.get("RZJME"))
                rq_vol = _to_float(r.get("RQYL"))
                rq_bal = _to_float(r.get("RQYE"))
                rq_sell = _to_float(r.get("RQMCL"))
                rq_repay = _to_float(r.get("RQCHL"))
                rq_net = _to_float(r.get("RQJMG"))
                out.append(
                    {
                        "trade_date": td,
                        "close": _to_opt_float(r.get("SPJ")),
                        "pct_chg": _to_opt_float(r.get("ZDF")),
                        "rz_balance_yi": round(rz_bal / 1e8, 3),
                        "rz_buy_wan": round(rz_buy / 1e4, 2),
                        "rz_repay_wan": round(rz_repay / 1e4, 2),
                        "rz_net_buy_wan": round(rz_net / 1e4, 2),
                        "rz_net_buy_3d_wan": round(_to_float(r.get("RZJME3D")) / 1e4, 2),
                        "rz_net_buy_5d_wan": round(_to_float(r.get("RZJME5D")) / 1e4, 2),
                        "rz_net_buy_10d_wan": round(_to_float(r.get("RZJME10D")) / 1e4, 2),
                        "rz_balance_ratio_pct": round(_to_float(r.get("RZYEZB")), 2),
                        "rq_balance_wan": round(rq_bal / 1e4, 2),
                        "rq_remain_shares": round(rq_vol, 0),
                        "rq_sell_shares": round(rq_sell, 0),
                        "rq_repay_shares": round(rq_repay, 0),
                        "rq_net_sell_shares": round(rq_net, 0),
                        "rq_net_sell_5d_shares": round(_to_float(r.get("RQJMG5D")), 0),
                        "rz_rq_diff_yi": round(_to_float(r.get("RZRQYECZ")) / 1e8, 3),
                    }
                )
            out.reverse()  # 按日期升序
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"个股融资融券明细抓取失败 [{symbol}]: {exc}")
            return []

    async def _fetch_stock_org_lhb_recent(
        self, symbol: str, limit: int = 12
    ) -> list[dict[str, Any]]:
        """拉取单只个股近期龙虎榜机构专用席位买卖记录（东方财富公开接口）。"""
        code6 = symbol.split(".")[0]
        url = "https://datacenter-web.eastmoney.com/api/data/get"
        params = {
            "type": "RPT_ORGANIZATION_TRADE_DETAILS",
            "sty": "ALL",
            "source": "WEB",
            "p": "1",
            "ps": str(limit),
            "st": "TRADE_DATE",
            "sr": "-1",
            "filter": f'(SECURITY_CODE="{code6}")',
        }
        try:
            resp = await self._client.get(url, params=params, timeout=6.0)
            if resp.status_code != 200:
                return []
            rows = (resp.json().get("result") or {}).get("data") or []
            cutoff = (datetime.now(CN_TZ).date() - timedelta(days=90)).isoformat()
            out: list[dict[str, Any]] = []
            for r in rows:
                td = str(r.get("TRADE_DATE") or "")[:10]
                if not td or td < cutoff:
                    continue
                out.append(
                    {
                        "trade_date": td,
                        "close": _to_opt_float(r.get("CLOSE_PRICE")),
                        "pct_chg": _to_opt_float(r.get("CHANGE_RATE")),
                        "buy_count": int(_to_float(r.get("BUY_TIMES") or r.get("BUY_COUNT"))),
                        "sell_count": int(_to_float(r.get("SELL_TIMES") or r.get("SELL_COUNT"))),
                        "buy_amt_wan": round(_to_float(r.get("BUY_AMT")) / 1e4, 2),
                        "sell_amt_wan": round(_to_float(r.get("SELL_AMT")) / 1e4, 2),
                        "net_buy_wan": round(_to_float(r.get("NET_BUY_AMT")) / 1e4, 2),
                        "net_ratio_pct": round(_to_float(r.get("RATIO")), 2),
                        "reason": str(r.get("EXPLANATION") or ""),
                    }
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"个股龙虎榜机构明细抓取失败 [{symbol}]: {exc}")
            return []

    # -------------------------------------------------------------------------
    # 落湖同步（支持定时任务 + 一键回补历史）
    # -------------------------------------------------------------------------
    async def sync_daily_options_to_lake(
        self,
        backfill_days: int = 5,
        products: list[str] | None = None,
    ) -> dict[str, Any]:
        """并发同步近 N 个交易日的 9 大股票期权统计、中金所机构多空持仓与期权龙虎榜至 DuckDB。"""
        days = max(1, min(int(backfill_days), 30))
        target_products = [p.upper() for p in (products or list(CFFEX_PRODUCTS.keys())) if p.upper() in CFFEX_PRODUCTS]
        trade_days = self._recent_trading_days(days)

        async with self._sync_lock:
            qvix_map = await self._fetch_qvix_map()
            qvix_lookup: dict[tuple[str, str], float] = {}
            for sym, pts in qvix_map.items():
                for pt in pts:
                    qvix_lookup[(sym, pt["trade_date"])] = float(pt["close"])

            sem = asyncio.Semaphore(8)

            async def _sync_day_stats(d: date) -> list[dict[str, Any]]:
                async with sem:
                    sse_rows, szse_rows = await asyncio.gather(
                        self._fetch_sse_stats_for_date(d),
                        self._fetch_szse_stats_for_date(d),
                    )
                    merged = sse_rows + szse_rows
                    d_iso = d.isoformat()
                    for r in merged:
                        r["qvix"] = qvix_lookup.get((r["underlying"], d_iso))
                    return merged

            async def _sync_cffex_one(prod: str, d: date) -> list[dict[str, Any]]:
                async with sem:
                    rows, _ = await self._fetch_cffex_ccpm_for_date(prod, d)
                    return rows

            stat_batches = await asyncio.gather(*[_sync_day_stats(d) for d in trade_days])
            all_stats = [r for b in stat_batches for r in b]
            stats_written = self._lake.upsert_option_daily_stats(all_stats)

            cffex_tasks = [_sync_cffex_one(prod, d) for prod in target_products for d in trade_days]
            cffex_batches = await asyncio.gather(*cffex_tasks)
            all_cffex = [r for b in cffex_batches for r in b]
            cffex_written = self._lake.upsert_cffex_inst_positions(all_cffex)

            # 东财期权龙虎榜：先不带日期拉最近一页获取最新披露日，再按日期补齐最近最多 5 日
            lhb_latest = await self._fetch_em_option_lhb()
            lhb_rows = list(lhb_latest)
            for d in trade_days[: min(days, 5)]:
                day_lhb = await self._fetch_em_option_lhb(trade_date=d)
                lhb_rows.extend(day_lhb)
            lhb_written = self._lake.upsert_option_lhb_daily(lhb_rows)

            # 清除概览缓存使最新落湖立即生效
            await self._cache.invalidate_prefix("options:")

            return {
                "synced": True,
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "backfill_days": days,
                "option_stats_rows": stats_written,
                "cffex_position_rows": cffex_written,
                "option_lhb_rows": lhb_written,
                "latest_option_date": self._lake.get_option_daily_stats_by_date()[0],
                "latest_cffex_date": self._lake.get_cffex_inst_positions_by_date("IF")[0],
            }

    async def _ensure_minimal_lake_hydrated(self, cffex_var: str) -> None:
        """首次访问或指定中金所品种未落湖时轻量热补，避免切换品种时重复全量同步造成延迟。"""
        latest_opt_date, opt_rows = self._lake.get_option_daily_stats_by_date()
        latest_cffex_date, cffex_rows = self._lake.get_cffex_inst_positions_by_date(cffex_var)
        recent_days = self._recent_trading_days(2)
        expected_min_date = recent_days[-1].isoformat() if recent_days else ""

        need_opt = len(opt_rows) < 5 or (
            latest_opt_date is not None and latest_opt_date < expected_min_date
        )
        need_cffex = not cffex_rows or (
            latest_cffex_date is not None and latest_cffex_date < expected_min_date
        )
        if not need_opt and not need_cffex:
            return

        # 仅缺单个中金所品种且期权日统计已齐全时，定向只拉该品种近 5 日（~0.6s 极速完成）
        if not need_opt and need_cffex:
            trade_days = self._recent_trading_days(5)
            try:
                batches = await asyncio.wait_for(
                    asyncio.gather(
                        *[self._fetch_cffex_ccpm_for_date(cffex_var, d) for d in trade_days]
                    ),
                    timeout=8.0,
                )
                rows_to_write = [r for rows, _ in batches for r in rows]
                if rows_to_write:
                    self._lake.upsert_cffex_inst_positions(rows_to_write)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"中金所 {cffex_var} 定向热补跳过: {exc}")
            return

        # 首次冷启动：并发一次性热补 9 大 ETF 统计 + 全部 7 个中金所品种近 5 交易日
        all_products = list(CFFEX_PRODUCTS.keys())
        try:
            await asyncio.wait_for(
                self.sync_daily_options_to_lake(backfill_days=5, products=all_products),
                timeout=14.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"期权数据湖首次自动热补超时或部分失败（将使用已有缓存/实时链降级）: {exc}")

    # -------------------------------------------------------------------------
    # 公开查询 API 1：单标的期权链 T 型报价 + Max Pain / 持仓墙 / Net GEX
    # -------------------------------------------------------------------------
    async def get_option_chain(
        self,
        underlying: str = "510300.SH",
        expiry_month: str | None = None,
    ) -> dict[str, Any]:
        """获取指定 A 股 ETF 股票期权的完整 T 型期权链与量化衍生指标。"""
        std = _standard_option_underlying(underlying) or "510300.SH"
        meta = ETF_OPTION_UNDERLYINGS[std]

        months = await self._fetch_sina_expiry_months(std)
        selected_month = expiry_month if (expiry_month and expiry_month in months) else months[0]
        ym = selected_month.replace("-", "")[2:6]  # e.g. '2612'

        cache_key = f"options:chain:{std}:{selected_month}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 1. 拉取该到期月全部认购/认沽合约代码 + 标的现货实时价
        spot_price = 0.0
        spot_pct = 0.0
        try:
            quotes, _ = await self._router.fetch_spot_quotes([std])
            if quotes:
                spot_price = float(quotes[0].price)
                spot_pct = float(quotes[0].pct_chg)
        except Exception:  # noqa: BLE001
            pass

        list_url = f"https://hq.sinajs.cn/list=OP_UP_{meta['code']}{ym},OP_DOWN_{meta['code']}{ym}"
        call_codes: list[str] = []
        put_codes: list[str] = []
        try:
            r_list = await self._client.get(
                list_url,
                headers={"Referer": "https://finance.sina.com.cn/"},
                timeout=6.0,
            )
            for line in r_list.text.splitlines():
                codes = _CON_OP_RE.findall(line)
                if "OP_UP_" in line:
                    call_codes.extend(codes)
                elif "OP_DOWN_" in line:
                    put_codes.extend(codes)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"新浪期权合约列表拉取失败 [{std} {selected_month}]: {exc}")

        all_codes = list(dict.fromkeys(call_codes + put_codes))
        contracts: list[dict[str, Any]] = []
        if all_codes:
            # 批量并发拉取 CON_OP_ 与 CON_SO_（每批 40 个合约代码，80 条新浪序列，耗时 ~120ms）
            chunks = [all_codes[i : i + 40] for i in range(0, len(all_codes), 40)]

            async def _fetch_chunk(chunk: list[str]) -> str:
                q_items = [f"CON_OP_{c}" for c in chunk] + [f"CON_SO_{c}" for c in chunk]
                resp = await self._client.get(
                    f"https://hq.sinajs.cn/list={','.join(q_items)}",
                    headers={"Referer": "https://finance.sina.com.cn/"},
                    timeout=6.5,
                )
                return resp.text

            texts = await asyncio.gather(*[_fetch_chunk(ch) for ch in chunks], return_exceptions=True)
            merged_txt = "\n".join(t for t in texts if isinstance(t, str))
            contracts = parse_sina_option_quotes(merged_txt, set(call_codes), set(put_codes))

        analytics = analyze_option_chain(
            contracts,
            spot_price=spot_price,
            contract_unit=int(meta["contract_unit"]),
        )
        payload = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "data_status": "live" if contracts else "unavailable",
            "underlying": std,
            "name": meta["name"],
            "exchange": meta["exchange"],
            "style": meta["style"],
            "spot_pct_chg": round(spot_pct, 2),
            "expiry_months": months,
            "selected_expiry_month": selected_month,
            **analytics,
        }
        await self._cache.set(cache_key, payload, ttl_seconds=30.0)
        return payload

    # -------------------------------------------------------------------------
    # 公开查询 API 2：中金所机构每日多空单排行榜 & 头部机构历史追踪
    # -------------------------------------------------------------------------
    async def get_institution_positions(
        self,
        product: str = "IF",
        trade_date: str | None = None,
        window_days: int = 30,
        focus_broker: str = "中信期货",
    ) -> dict[str, Any]:
        """获取中金所指定衍生品（IF/IH/IC/IM/IO/MO/HO）的每日机构多空持仓与头部机构历史曲线。"""
        prod = product.strip().upper()
        if prod not in CFFEX_PRODUCTS:
            prod = "IF"
        meta = CFFEX_PRODUCTS[prod]

        target_d: date | None = None
        if trade_date:
            try:
                target_d = date.fromisoformat(trade_date.strip()[:10])
            except ValueError:
                target_d = None

        resolved_date, rows = self._lake.get_cffex_inst_positions_by_date(prod, target_d)
        if not rows:
            # 实时向中金所拉取最近可用交易日并写湖
            candidates = [target_d] if target_d else self._recent_trading_days(5)
            for d in candidates:
                if d is None:
                    continue
                fetched, _ = await self._fetch_cffex_ccpm_for_date(prod, d)
                if fetched:
                    self._lake.upsert_cffex_inst_positions(fetched)
                    resolved_date, rows = self._lake.get_cffex_inst_positions_by_date(prod, d)
                    break

        top20_long = sum(float(r["long_oi"]) for r in rows)
        top20_short = sum(float(r["short_oi"]) for r in rows)
        top20_long_chg = sum(float(r["long_chg"]) for r in rows)
        top20_short_chg = sum(float(r["short_chg"]) for r in rows)
        top20_net = top20_long - top20_short
        top20_net_chg = top20_long_chg - top20_short_chg
        ls_ratio = round(top20_long / top20_short, 3) if top20_short > 0 else None

        # 提取头部重点机构快照
        broker_map = {str(r["broker"]): r for r in rows}
        key_brokers_snapshot: list[dict[str, Any]] = []
        for b in KEY_INSTITUTIONS:
            if b in broker_map:
                key_brokers_snapshot.append(broker_map[b])

        citic_row = broker_map.get("中信期货")
        gtja_row = broker_map.get("国泰君安")

        # 历史趋势：前 20 机构合并净持仓 + 焦点机构（默认中信期货）历史净持仓，叠加对应现货指数收盘价
        limit = max(5, min(int(window_days), 120))
        top20_history = self._lake.get_cffex_net_history(prod, broker=None, limit=limit)
        focus_broker_clean = normalize_broker_name(focus_broker) or "中信期货"
        broker_history = self._lake.get_cffex_net_history(prod, broker=focus_broker_clean, limit=limit)

        idx_close_map: dict[str, float] = {}
        try:
            idx_sym = str(meta.get("index_symbol") or "")
            if idx_sym:
                idx_df = self._lake.get_daily_bars(idx_sym, limit=limit + 25, is_index=True)
                latest_cffex_td = str(top20_history[-1]["trade_date"]) if top20_history else ""
                latest_idx_td = str(idx_df["trade_date"][-1]) if not idx_df.is_empty() else ""
                need_sync_idx = (
                    idx_df.is_empty()
                    or len(idx_df) < 10
                    or (latest_cffex_td and latest_idx_td < latest_cffex_td)
                )
                if need_sync_idx and self._market_sync is not None:
                    try:
                        idx_df, _ = await asyncio.wait_for(
                            self._market_sync.ensure_daily_bars(
                                idx_sym,
                                limit=max(limit + 30, 90),
                                adjust="none",
                                force_refresh=False,
                            ),
                            timeout=3.5,
                        )
                    except Exception:  # noqa: BLE001
                        pass
                if not idx_df.is_empty():
                    idx_close_map = {
                        str(r["trade_date"]): round(float(r["close"]), 2)
                        for r in idx_df.select(["trade_date", "close"]).to_dicts()
                        if r["close"] and float(r["close"]) > 0
                    }
        except Exception:  # noqa: BLE001
            idx_close_map = {}

        if idx_close_map:
            for pt in top20_history:
                pt["index_close"] = idx_close_map.get(pt["trade_date"])
            for pt in broker_history:
                pt["index_close"] = idx_close_map.get(pt["trade_date"])

        # 机构多空研判信号
        if top20_net_chg >= 2000:
            signal_label = "机构合力做多/大幅平空"
        elif top20_net_chg <= -2000:
            signal_label = "机构合力加空/防御对冲"
        elif top20_net_chg >= 500:
            signal_label = "机构温和偏多"
        elif top20_net_chg <= -500:
            signal_label = "机构温和偏空"
        else:
            signal_label = "机构多空分歧均衡"

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "data_status": "live" if rows else "unavailable",
            "product": prod,
            "product_meta": meta,
            "trade_date": resolved_date,
            "summary": {
                "product": prod,
                "broker_count": len(rows),
                "top20_long_oi": round(top20_long, 1),
                "top20_short_oi": round(top20_short, 1),
                "top20_long_chg": round(top20_long_chg, 1),
                "top20_short_chg": round(top20_short_chg, 1),
                "top20_net_oi": round(top20_net, 1),
                "top20_net_chg": round(top20_net_chg, 1),
                "long_short_ratio": ls_ratio,
                "signal_label": signal_label,
                "citic_net_oi": round(float(citic_row["net_oi"]), 1) if citic_row else None,
                "citic_net_chg": round(float(citic_row["net_chg"]), 1) if citic_row else None,
                "gtja_net_oi": round(float(gtja_row["net_oi"]), 1) if gtja_row else None,
                "gtja_net_chg": round(float(gtja_row["net_chg"]), 1) if gtja_row else None,
            },
            "key_brokers": key_brokers_snapshot,
            "brokers": rows,
            "focus_broker": focus_broker_clean,
            "top20_history": top20_history,
            "focus_broker_history": broker_history,
            "available_products": list(CFFEX_PRODUCTS.values()),
        }

    # -------------------------------------------------------------------------
    # 公开查询 API 3：全市场股票期权与机构多空雷达总览
    # -------------------------------------------------------------------------
    async def get_options_overview(
        self,
        underlying: str = "510300.SH",
        cffex_var: str = "IF",
        expiry_month: str | None = None,
        window_days: int = 30,
        focus_broker: str = "中信期货",
    ) -> dict[str, Any]:
        """聚合全市场 9 大股票期权每日统计、QVIX、期权链分析、中金所机构多空单与期权龙虎榜。"""
        std = _standard_option_underlying(underlying) or "510300.SH"
        prod = cffex_var.strip().upper()
        if prod not in CFFEX_PRODUCTS:
            prod = ETF_OPTION_UNDERLYINGS[std]["cffex_futures"]
        win = max(5, min(int(window_days), 120))

        cache_key = f"options:overview:{std}:{prod}:{expiry_month or 'near'}:{win}:{focus_broker}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        await self._ensure_minimal_lake_hydrated(prod)

        chain_task = self.get_option_chain(std, expiry_month=expiry_month)
        inst_task = self.get_institution_positions(
            prod, window_days=win, focus_broker=focus_broker
        )
        qvix_task = self._fetch_qvix_map()
        quotes_task = self._router.fetch_spot_quotes(list(ETF_OPTION_UNDERLYINGS.keys()))

        chain_data, inst_data, qvix_map, quotes_res = await asyncio.gather(
            chain_task, inst_task, qvix_task, quotes_task, return_exceptions=True
        )

        chain_payload = chain_data if isinstance(chain_data, dict) else {}
        inst_payload = inst_data if isinstance(inst_data, dict) else {}
        qvix_dict = qvix_map if isinstance(qvix_map, dict) else {}
        quote_list = quotes_res[0] if isinstance(quotes_res, tuple) else []
        quote_map = {q.symbol: q for q in quote_list}

        latest_stat_date, daily_stats = self._lake.get_option_daily_stats_by_date()
        # 补充最新现价、涨跌幅、QVIX 及近 1 年 QVIX 分位
        enriched_stats: list[dict[str, Any]] = []
        for item in daily_stats:
            sym = item["underlying"]
            meta = ETF_OPTION_UNDERLYINGS.get(sym, {})
            q = quote_map.get(sym)
            q_pts = qvix_dict.get(sym) or []
            latest_qvix = q_pts[-1]["close"] if q_pts else item.get("qvix")
            prev_qvix = q_pts[-2]["close"] if len(q_pts) >= 2 else None
            qvix_pctile: float | None = None
            if latest_qvix is not None and len(q_pts) >= 20:
                hist_vals = [p["close"] for p in q_pts[-250:]]
                qvix_pctile = round(
                    sum(1 for v in hist_vals if v <= latest_qvix) / len(hist_vals) * 100.0, 1
                )
            enriched_stats.append(
                {
                    **item,
                    "style": meta.get("style", ""),
                    "cffex_futures": meta.get("cffex_futures", ""),
                    "cffex_option": meta.get("cffex_option", ""),
                    "spot_price": round(q.price, 3) if q else None,
                    "spot_pct_chg": round(q.pct_chg, 2) if q else None,
                    "qvix": round(float(latest_qvix), 2) if latest_qvix is not None else None,
                    "qvix_chg": (
                        round(float(latest_qvix) - float(prev_qvix), 2)
                        if (latest_qvix is not None and prev_qvix is not None)
                        else None
                    ),
                    "qvix_percentile_1y": qvix_pctile,
                }
            )

        # 全市场汇总 KPI
        mkt_call_vol = sum(float(x["call_volume"]) for x in enriched_stats)
        mkt_put_vol = sum(float(x["put_volume"]) for x in enriched_stats)
        mkt_call_oi = sum(float(x["call_oi"]) for x in enriched_stats)
        mkt_put_oi = sum(float(x["put_oi"]) for x in enriched_stats)
        mkt_total_vol = mkt_call_vol + mkt_put_vol
        mkt_total_oi = mkt_call_oi + mkt_put_oi
        mkt_vol_pcr = round(mkt_put_vol / mkt_call_vol * 100.0, 2) if mkt_call_vol > 0 else 0.0
        mkt_oi_pcr = round(mkt_put_oi / mkt_call_oi * 100.0, 2) if mkt_call_oi > 0 else 0.0

        # 焦点标的 PCR 历史 + QVIX 历史曲线（若 optbbs QVIX 存在末日滞后，用当前期权链平值 IV 自动补齐末点）
        focus_pcr_history = self._lake.get_option_daily_stats_history(underlying=std, limit=win)
        focus_qvix_history = [dict(p) for p in (qvix_dict.get(std) or [])[-win:]]
        chain_atm_iv = chain_payload.get("atm_iv_pct")
        latest_eff_d = trading_calendar.last_trading_day(datetime.now(CN_TZ).date()).isoformat()
        if (
            chain_atm_iv is not None
            and float(chain_atm_iv) > 0
            and (not focus_qvix_history or focus_qvix_history[-1]["trade_date"] < latest_eff_d)
        ):
            focus_qvix_history.append(
                {
                    "trade_date": latest_eff_d,
                    "open": float(chain_atm_iv),
                    "high": float(chain_atm_iv),
                    "low": float(chain_atm_iv),
                    "close": float(chain_atm_iv),
                    "source": "atm_iv_fallback",
                }
            )

        # ETF 期权经营机构龙虎榜（优先查焦点标的，若无则回退至 510300.SH / 全部最新日）
        lhb_date, lhb_rows = self._lake.get_option_lhb_by_date(underlying=std)
        lhb_underlying = std
        if not lhb_rows:
            lhb_date, lhb_rows = self._lake.get_option_lhb_by_date(underlying="510300.SH")
            lhb_underlying = "510300.SH"
        if not lhb_rows:
            lhb_date, lhb_rows = self._lake.get_option_lhb_by_date(underlying=None)
            lhb_underlying = lhb_rows[0]["underlying"] if lhb_rows else std

        # 市场情绪综合判定
        if mkt_oi_pcr >= 92.0:
            sentiment_tag = "高 PCR 恐慌/卖沽护盘区"
        elif mkt_oi_pcr <= 60.0 and mkt_oi_pcr > 0:
            sentiment_tag = "低 PCR 认购亢奋/警惕分化"
        else:
            sentiment_tag = "期权多空情绪均衡"

        # 计算沪深双交易所各自最新披露日期提示（若两者盘后发布存在时间差，明确标注不藏匿）
        sse_dates = sorted({x["trade_date"] for x in enriched_stats if x.get("exchange") == "SSE"})
        szse_dates = sorted({x["trade_date"] for x in enriched_stats if x.get("exchange") == "SZSE"})
        if sse_dates and szse_dates and sse_dates[-1] != szse_dates[-1]:
            stats_date_label = f"深 {szse_dates[-1]} / 沪 {sse_dates[-1]}"
        else:
            stats_date_label = latest_stat_date

        payload = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "data_status": "live" if (enriched_stats or chain_payload.get("t_chain")) else "partial",
            "disclosure": A_SHARE_OPTION_DISCLOSURE,
            "focus_underlying": std,
            "focus_cffex_var": prod,
            "stats_trade_date": stats_date_label,
            "market_summary": {
                "etf_option_count": len(enriched_stats),
                "total_volume": round(mkt_total_vol, 1),
                "call_volume": round(mkt_call_vol, 1),
                "put_volume": round(mkt_put_vol, 1),
                "total_oi": round(mkt_total_oi, 1),
                "call_oi": round(mkt_call_oi, 1),
                "put_oi": round(mkt_put_oi, 1),
                "volume_pcr": mkt_vol_pcr,
                "oi_pcr": mkt_oi_pcr,
                "sentiment_tag": sentiment_tag,
            },
            "etf_daily_stats": enriched_stats,
            "focus_pcr_history": focus_pcr_history,
            "focus_qvix_history": focus_qvix_history,
            "option_chain": chain_payload,
            "cffex_institutions": inst_payload,
            "option_lhb": {
                "underlying": lhb_underlying,
                "underlying_name": ETF_OPTION_UNDERLYINGS.get(lhb_underlying, {}).get("name", lhb_underlying),
                "trade_date": lhb_date,
                "rows": lhb_rows,
            },
            "catalog": {
                "etf_options": list(ETF_OPTION_UNDERLYINGS.values()),
                "cffex_products": list(CFFEX_PRODUCTS.values()),
                "key_institutions": list(KEY_INSTITUTIONS),
            },
        }
        await self._cache.set(cache_key, payload, ttl_seconds=45.0)
        return payload

    # -------------------------------------------------------------------------
    # 公开查询 API 4：单只个股「每日机构/两融多空单 + 锚定股票期权深度融合分析」
    # -------------------------------------------------------------------------
    async def get_stock_derivatives_fusion(self, symbol: str) -> dict[str, Any]:
        """把个股行情、每日融资融券多空单、龙虎榜机构买卖与锚定股票期权/中金所机构多空深度融合。"""
        upper_sym = symbol.strip().upper()
        is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
        norm = normalize_symbol(symbol, is_index=is_index)
        std = norm.standard

        cache_key = f"options:stock_fusion:{std}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 1. 拉取个股实时快照（获取名称、流通市值、当日涨跌幅）
        stock_name = CORE_INDICES.get(std, std)
        stock_price = 0.0
        stock_pct = 0.0
        circ_mv_yi: float | None = None
        turnover_rate: float | None = None
        try:
            quotes, _ = await self._router.fetch_spot_quotes([std])
            if quotes:
                q0 = quotes[0]
                stock_name = q0.name or stock_name
                stock_price = float(q0.price)
                stock_pct = float(q0.pct_chg)
                circ_mv_yi = q0.circ_mv
                turnover_rate = q0.turnover_rate
        except Exception:  # noqa: BLE001
            pass

        if circ_mv_yi is None and not norm.is_index:
            try:
                val_map = self._lake.get_latest_valuations([std])
                v0 = val_map.get(std)
                if v0 and v0.get("circ_mv"):
                    circ_mv_yi = float(v0["circ_mv"])
            except Exception:  # noqa: BLE001
                pass

        # 2. 映射到最契合的场内股票期权 + 中金所机构持仓品种
        mapping = map_stock_to_derivatives(std, norm.board, circ_mv_yi=circ_mv_yi)
        anchor_etf = mapping["anchor_etf"]
        cffex_fut = mapping["cffex_futures"]
        cffex_opt = mapping["cffex_option"]

        await self._ensure_minimal_lake_hydrated(cffex_fut)

        # 3. 并发采集：个股每日两融多空单 + 龙虎榜机构明细 + 锚定期权链 + 中金所期指/期权机构持仓 + 滚动Beta日线
        async def _safe_bars(sym: str) -> list[tuple[str, float]]:
            if not self._market_sync:
                return []
            try:
                df, _ = await self._market_sync.ensure_daily_bars(sym, limit=80)
                if df.is_empty():
                    return []
                return [
                    (str(r["trade_date"]), float(r["close"]))
                    for r in df.select(["trade_date", "close"]).to_dicts()
                ]
            except Exception:  # noqa: BLE001
                return []

        (
            margin_hist,
            org_lhb,
            anchor_chain,
            fut_inst,
            opt_inst,
            stock_bars,
            bench_bars,
            qvix_map,
        ) = await asyncio.gather(
            self._fetch_stock_margin_history(std, limit=20) if not norm.is_index else asyncio.sleep(0, result=[]),
            self._fetch_stock_org_lhb_recent(std, limit=12) if not norm.is_index else asyncio.sleep(0, result=[]),
            self.get_option_chain(anchor_etf),
            self.get_institution_positions(cffex_fut, window_days=15),
            self.get_institution_positions(cffex_opt, window_days=15),
            _safe_bars(std),
            _safe_bars(anchor_etf),
            self._fetch_qvix_map(),
            return_exceptions=True,
        )

        m_hist = margin_hist if isinstance(margin_hist, list) else []
        lhb_list = org_lhb if isinstance(org_lhb, list) else []
        chain_obj = anchor_chain if isinstance(anchor_chain, dict) else {}
        fut_obj = fut_inst if isinstance(fut_inst, dict) else {}
        opt_obj = opt_inst if isinstance(opt_inst, dict) else {}
        s_bars = stock_bars if isinstance(stock_bars, list) else []
        b_bars = bench_bars if isinstance(bench_bars, list) else []
        q_map = qvix_map if isinstance(qvix_map, dict) else {}

        # 滚动 Beta 与相关性（20日 & 60日）
        beta_20 = compute_rolling_beta_corr(s_bars, b_bars, window=20)
        beta_60 = compute_rolling_beta_corr(s_bars, b_bars, window=60)

        # 锚定 ETF 期权最新日度统计 + QVIX
        _, stat_rows = self._lake.get_option_daily_stats_by_date()
        anchor_stat = next((x for x in stat_rows if x["underlying"] == anchor_etf), None)
        q_pts = q_map.get(anchor_etf) or []
        anchor_qvix = q_pts[-1]["close"] if q_pts else (anchor_stat.get("qvix") if anchor_stat else None)

        # 个股龙虎榜机构汇总
        org_lhb_summary = {
            "appearances": len(lhb_list),
            "total_buy_yi": round(sum(x["buy_amt_wan"] for x in lhb_list) / 1e4, 3),
            "total_sell_yi": round(sum(x["sell_amt_wan"] for x in lhb_list) / 1e4, 3),
            "total_net_buy_yi": round(sum(x["net_buy_wan"] for x in lhb_list) / 1e4, 3),
            "latest_date": lhb_list[0]["trade_date"] if lhb_list else None,
        }

        margin_latest = m_hist[-1] if m_hist else None
        # 若 ETF 等标的东财未给出融资占流通市值比 (0.0)，有流通市值/规模时本地补算
        if (
            margin_latest
            and margin_latest.get("rz_balance_ratio_pct", 0.0) <= 0.0
            and circ_mv_yi
            and circ_mv_yi > 0
        ):
            margin_latest = {
                **margin_latest,
                "rz_balance_ratio_pct": round(
                    float(margin_latest["rz_balance_yi"]) / circ_mv_yi * 100.0, 2
                ),
            }

        fusion = evaluate_stock_derivatives_fusion(
            margin_latest=margin_latest,
            org_lhb_summary=org_lhb_summary,
            anchor_stat=anchor_stat,
            anchor_chain=chain_obj,
            cffex_summary=fut_obj.get("summary") if isinstance(fut_obj, dict) else None,
            stock_pct_chg=stock_pct,
        )

        # V4 四维资金画像：叠加本地落湖近 5 日主力资金流 + 两融 + 机构龙虎榜 + 换手率
        cf_hist = self._lake.get_stock_capital_flow_history(std, limit=5) if not norm.is_index else []
        main_net_5d_wan = (
            round(sum(float(x.get("main_net") or 0.0) for x in cf_hist) / 1e4, 2)
            if cf_hist
            else None
        )
        main_net_ratio = (
            round(float(cf_hist[-1].get("main_net_ratio") or 0.0), 2) if cf_hist else None
        )
        capital_profile = classify_capital_profile(
            main_net_5d_wan=main_net_5d_wan,
            main_net_ratio=main_net_ratio,
            margin_latest=margin_latest,
            org_lhb_summary=org_lhb_summary,
            turnover_rate=turnover_rate,
            stock_pct_chg=stock_pct,
        )

        # 精简锚定期权摘要（PCR 优先对齐交易所全月日度统计口径，与 /options 9 大表保持一致）
        anchor_chain_compact = {
            "underlying": anchor_etf,
            "name": mapping["anchor_etf_name"],
            "spot_price": chain_obj.get("spot_price"),
            "spot_pct_chg": chain_obj.get("spot_pct_chg"),
            "selected_expiry_month": chain_obj.get("selected_expiry_month"),
            "days_left": chain_obj.get("days_left"),
            "volume_pcr": (anchor_stat or {}).get("volume_pcr") or chain_obj.get("volume_pcr"),
            "oi_pcr": (anchor_stat or {}).get("oi_pcr") or chain_obj.get("oi_pcr"),
            "total_oi": (anchor_stat or {}).get("total_oi")
            or ((chain_obj.get("total_call_oi") or 0) + (chain_obj.get("total_put_oi") or 0)),
            "atm_iv_pct": chain_obj.get("atm_iv_pct"),
            "iv_skew_pct": chain_obj.get("iv_skew_pct"),
            "qvix": anchor_qvix,
            "max_pain": (chain_obj.get("max_pain") or {}).get("max_pain_price"),
            "max_pain_distance_pct": (chain_obj.get("max_pain") or {}).get("distance_pct"),
            "call_walls": (chain_obj.get("call_walls") or [])[:2],
            "put_walls": (chain_obj.get("put_walls") or [])[:2],
            "net_gex_yi": chain_obj.get("net_gex_yi"),
            "gex_regime": chain_obj.get("gex_regime"),
        }

        payload = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": std,
            "name": stock_name,
            "board": norm.board.value,
            "price": round(stock_price, 3),
            "pct_chg": round(stock_pct, 2),
            "circ_mv_yi": round(circ_mv_yi, 2) if circ_mv_yi is not None else None,
            "disclosure": (
                "A 股单只普通股票无场内个股期权；下方展示该股自身每日融资融券多空单与龙虎榜机构买卖，"
                "并按风格/板块自动锚定对应场内 ETF 股票期权与中金所机构多空持仓执行联合研判。"
                if mapping["match_mode"] != "direct_etf_option"
                else "该标的为交易所直接挂牌场内股票期权标的，下方展示自身期权多空指标与机构衍生品持仓。"
            ),
            "mapping": mapping,
            "beta_linkage": {
                "beta_20d": beta_20["beta"],
                "corr_20d": beta_20["correlation"],
                "beta_60d": beta_60["beta"],
                "corr_60d": beta_60["correlation"],
                "sample_days_60d": beta_60["sample_days"],
            },
            "fusion": fusion,
            "capital_profile": capital_profile,
            "stock_margin": {
                "is_margin_eligible": len(m_hist) > 0,
                "latest": margin_latest,
                "history": m_hist,
            },
            "stock_org_lhb": {
                "summary": org_lhb_summary,
                "records": lhb_list[:8],
            },
            "anchor_option": anchor_chain_compact,
            "anchor_cffex_futures": {
                "product": cffex_fut,
                "trade_date": fut_obj.get("trade_date"),
                "summary": fut_obj.get("summary"),
                "key_brokers": (fut_obj.get("key_brokers") or [])[:5],
            },
            "anchor_cffex_option": {
                "product": cffex_opt,
                "trade_date": opt_obj.get("trade_date"),
                "summary": opt_obj.get("summary"),
                "key_brokers": (opt_obj.get("key_brokers") or [])[:5],
            },
        }
        await self._cache.set(cache_key, payload, ttl_seconds=90.0)
        return payload

    async def get_intraday_derivatives_pulse(self) -> dict[str, Any]:
        """毫秒级本地衍生品脉搏快照（供盘中红绿灯总闸门与预警引擎低延迟调用，绝不阻塞主链）。"""
        cached = await self._cache.get("options:intraday_pulse")
        if cached is not None:
            return cached

        _, opt_rows = self._lake.get_option_daily_stats_by_date()
        call_oi = sum(float(r.get("call_oi") or 0.0) for r in opt_rows)
        put_oi = sum(float(r.get("put_oi") or 0.0) for r in opt_rows)
        oi_pcr = round(put_oi / call_oi * 100.0, 2) if call_oi > 0 else None

        _, if_rows = self._lake.get_cffex_inst_positions_by_date("IF")
        _, im_rows = self._lake.get_cffex_inst_positions_by_date("IM")
        if_net_chg = round(sum(float(r.get("net_chg") or 0.0) for r in if_rows), 1) if if_rows else None
        im_net_chg = round(sum(float(r.get("net_chg") or 0.0) for r in im_rows), 1) if im_rows else None

        # 优先读已缓存的 300ETF 近月期权链 Net GEX（不强拉外网阻塞闸门）
        net_gex_yi: float | None = None
        for m in _default_expiry_months(datetime.now(CN_TZ).date())[:2]:
            ch = await self._cache.get(f"options:chain:510300.SH:{m}")
            if isinstance(ch, dict) and ch.get("net_gex_yi") is not None:
                net_gex_yi = float(ch["net_gex_yi"])
                break

        qvix_300 = next(
            (float(r["qvix"]) for r in opt_rows if r.get("underlying") == "510300.SH" and r.get("qvix")),
            None,
        )
        qvix_chg_pct: float | None = None
        try:
            qvix_hist = self._lake.get_option_daily_stats_history(underlying="510300.SH", limit=5)
            valid_qvix = [
                float(r["qvix"])
                for r in qvix_hist
                if r.get("qvix") is not None and float(r["qvix"]) > 0
            ]
            if valid_qvix:
                if qvix_300 is None:
                    qvix_300 = valid_qvix[-1]
                if len(valid_qvix) >= 2 and valid_qvix[-2] > 0:
                    qvix_chg_pct = round(
                        (valid_qvix[-1] - valid_qvix[-2]) / valid_qvix[-2] * 100.0, 2
                    )
        except Exception:  # noqa: BLE001
            pass

        pulse = {
            "oi_pcr": oi_pcr,
            "net_gex_yi": net_gex_yi,
            "cffex_if_net_chg": if_net_chg,
            "cffex_im_net_chg": im_net_chg,
            "qvix_300": qvix_300,
            "qvix_value": qvix_300,
            "qvix_chg_pct": qvix_chg_pct,
        }
        await self._cache.set("options:intraday_pulse", pulse, ttl_seconds=30.0)
        return pulse
