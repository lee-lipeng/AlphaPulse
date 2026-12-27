"""本地模拟交易流水、账户净值曲线与 MAE/MFE 交易行为诊断引擎（V4）。

核心职责（纯本地记账与量化诊断，绝不连接实盘交易）：
1. 分批买卖/加减仓/做 T 流水记账，自动按加权平均法同步维护 `PortfolioPosition` 与真实 A 股印花税/佣金；
2. 结合 DuckDB 历史日线逐日重演账户净值曲线，并与沪深 300 基准对比最大回撤、年化收益、胜率与盈亏比；
3. 对每笔已完结交易计算持有期 MAE（最大不利偏移/最大浮亏%）与 MFE（最大有利偏移/最大浮盈%），
   自动诊断散户高频痛点（止损过紧被洗盘、盈利坐过山车、弱势大盘追高胜率低等）。
"""

from __future__ import annotations

import base64
import csv
import io
import math
import re
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import MarketBoard, normalize_symbol


def estimate_a_share_fee(amount_yuan: float, side: str, board: MarketBoard) -> float:
    """按 A 股现行费率估算单笔佣金与印花税（买/卖佣金万2.5最低5元，卖出非ETF收万5印花税）。"""
    amt = max(0.0, float(amount_yuan))
    if amt <= 0:
        return 0.0
    commission = max(5.0, amt * 0.00025)
    stamp_duty = amt * 0.0005 if (side in ("sell", "t_sell") and board != MarketBoard.ETF) else 0.0
    return round(commission + stamp_duty, 2)


def decode_uploaded_text(raw_text: str | None = None, content_base64: str | None = None) -> str:
    """兼容 UTF-8-SIG 与 Windows 国内券商常用的 GB18030/GBK 编码文本解码。"""
    if raw_text is not None and raw_text.strip():
        return raw_text.lstrip("\ufeff")
    if content_base64:
        raw_bytes = base64.b64decode(content_base64)
        for enc in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
            try:
                return raw_bytes.decode(enc).lstrip("\ufeff")
            except UnicodeDecodeError:
                continue
        return raw_bytes.decode("utf-8", errors="replace").lstrip("\ufeff")
    return ""


_COL_ALIASES: dict[str, tuple[str, ...]] = {
    "trade_date": ("成交日期", "发生日期", "交割日期", "委托日期", "交易日期", "日期", "trade_date", "date"),
    "symbol": ("证券代码", "股票代码", "标的代码", "代码", "symbol", "code", "ticker"),
    "name": ("证券名称", "股票名称", "标的名称", "名称", "name"),
    "side": ("买卖标志", "业务名称", "委托方向", "交易方向", "操作", "买卖", "交易类别", "方向", "side", "action"),
    "price": ("成交均价", "成交价格", "成交价", "价格", "price", "avg_price"),
    "shares": ("成交数量", "成交股数", "发生数量", "数量", "股数", "shares", "volume", "qty", "quantity"),
    "fee": ("总费用", "费用", "手续费", "佣金", "净佣金", "fee", "fee_yuan", "commission"),
    "stamp_tax": ("印花税", "stamp_tax"),
    "transfer_fee": ("过户费", "其他杂费", "transfer_fee"),
    "strategy_tag": ("策略标签", "策略模式", "策略", "标签", "strategy_tag", "playbook", "strategy"),
    "market_stage": ("市场阶段", "情绪阶段", "大盘阶段", "market_stage"),
    "stop_loss": ("初始止损", "止损价", "止损", "initial_stop_loss", "stop_loss"),
    "thesis": ("交易逻辑", "备注", "说明", "thesis", "note", "notes"),
}


def _clean_header_token(token: str) -> str:
    return re.sub(r"[\s\"'（()）\[\]]+", "", (token or "").strip()).lower()


def _parse_trade_date(val: str) -> str | None:
    s = (val or "").strip()
    if not s:
        return None
    m = re.search(r"(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})", s)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _parse_broker_side(val: str) -> str | None:
    s = (val or "").strip().lower()
    if not s:
        return None
    if s in ("t_buy", "做t买", "做t低买", "日内买"):
        return "t_buy"
    if s in ("t_sell", "做t卖", "做t高卖", "日内卖"):
        return "t_sell"
    if any(k in s for k in ("银证", "转账", "利息", "红利", "派息", "股息", "托管", "申购", "配号", "中签", "融券", "回购")):
        return None
    if s in ("buy", "b", "买", "买入") or "买入" in s or "买进" in s:
        return "buy"
    if s in ("sell", "s", "卖", "卖出") or "卖出" in s:
        return "sell"
    return None


def _parse_float_safe(val: str | None) -> float | None:
    if val is None:
        return None
    s = re.sub(r"[,，¥￥元股手%\s]", "", str(val).strip())
    if not s or s in ("-", "--", "—", "nan", "null", "none"):
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def parse_broker_executions_csv(
    raw_text: str,
    *,
    default_strategy_tag: str = "券商导入",
) -> dict[str, Any]:
    """智能解析同花顺/东方财富/华泰/雪球/通用券商导出的成交明细 CSV/TSV 文本。"""
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return {
            "records": [],
            "detected_columns": {},
            "skipped_non_trade": 0,
            "skipped_invalid": 0,
            "errors": ["导入文本为空"],
        }

    lines = [ln for ln in text.split("\n") if ln.strip()]
    # 自动识别分隔符（支持制表符 / 逗号 / 分号）
    sample_block = "\n".join(lines[:15])
    delimiter = "\t" if sample_block.count("\t") >= max(sample_block.count(","), 2) else (
        ";" if sample_block.count(";") > sample_block.count(",") and sample_block.count(";") >= 3 else ","
    )

    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
    header_idx = -1
    col_map: dict[str, int] = {}

    # 扫描前 15 行定位真正的表头（跳过券商导出前置摘要行）
    for idx, row in enumerate(rows[:15]):
        candidate_map: dict[str, int] = {}
        for ci, cell in enumerate(row):
            tok = _clean_header_token(cell)
            if not tok:
                continue
            for field, aliases in _COL_ALIASES.items():
                if field in candidate_map:
                    continue
                if any(tok == _clean_header_token(a) for a in aliases):
                    candidate_map[field] = ci
                    break
        if {"symbol", "side", "price", "shares"}.issubset(candidate_map.keys()):
            header_idx = idx
            col_map = candidate_map
            break

    if header_idx < 0:
        return {
            "records": [],
            "detected_columns": {},
            "skipped_non_trade": 0,
            "skipped_invalid": len(rows),
            "errors": [
                "未能识别成交明细表头：至少需要包含「证券代码」「买卖标志/方向」「成交均价」「成交数量」四列（支持逗号或制表符分隔）。"
            ],
        }

    records: list[dict[str, Any]] = []
    skipped_non_trade = 0
    skipped_invalid = 0
    errors: list[str] = []
    fallback_td = trading_calendar.last_trading_day(datetime.now(CN_TZ).date()).isoformat()

    for line_no, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not any((c or "").strip() for c in row):
            continue

        def _cell(key: str, cur_row: list[str] = row) -> str:
            ci = col_map.get(key)
            if ci is None or ci >= len(cur_row):
                return ""
            return (cur_row[ci] or "").strip()

        raw_side = _cell("side")
        side = _parse_broker_side(raw_side)
        if side is None:
            skipped_non_trade += 1
            continue

        raw_sym = re.sub(r"[\s\"'=]", "", _cell("symbol"))
        if raw_sym.isdigit() and 1 <= len(raw_sym) < 6:
            raw_sym = raw_sym.zfill(6)
        try:
            norm = normalize_symbol(raw_sym)
        except ValueError:
            skipped_invalid += 1
            if len(errors) < 10:
                errors.append(f"第 {line_no} 行证券代码无法识别: {raw_sym!r}")
            continue

        px = _parse_float_safe(_cell("price"))
        qty_raw = _parse_float_safe(_cell("shares"))
        if px is None or px <= 0 or qty_raw is None or abs(qty_raw) < 1:
            skipped_invalid += 1
            if len(errors) < 10:
                errors.append(f"第 {line_no} 行价格或股数无效: price={_cell('price')!r}, shares={_cell('shares')!r}")
            continue

        shares = int(round(abs(qty_raw)))
        td = _parse_trade_date(_cell("trade_date")) or fallback_td

        # 合并券商分列费用（佣金+印花税+过户费），缺失时自动按 A 股费率估算
        fee_parts = [
            _parse_float_safe(_cell("fee")),
            _parse_float_safe(_cell("stamp_tax")),
            _parse_float_safe(_cell("transfer_fee")),
        ]
        valid_fees = [abs(x) for x in fee_parts if x is not None]
        fee_yuan = round(sum(valid_fees), 2) if valid_fees else estimate_a_share_fee(px * shares, side, norm.board)

        sl_val = _parse_float_safe(_cell("stop_loss"))
        if sl_val is not None and (sl_val <= 0 or sl_val >= px):
            sl_val = None

        records.append(
            {
                "trade_date": td,
                "symbol": norm.standard,
                "name": _cell("name")[:64],
                "side": side,
                "price": round(px, 4),
                "shares": shares,
                "fee_yuan": fee_yuan,
                "strategy_tag": (_cell("strategy_tag") or default_strategy_tag).strip()[:64] or "券商导入",
                "market_stage": _cell("market_stage").strip()[:32],
                "stop_loss": round(sl_val, 4) if sl_val is not None else None,
                "thesis": _cell("thesis").strip()[:255],
            }
        )

    # 按交易日期正序排列，确保先买后卖顺畅配对
    records.sort(key=lambda r: (r["trade_date"], 0 if r["side"] in ("buy", "t_buy") else 1, r["symbol"]))
    return {
        "records": records,
        "detected_columns": {k: rows[header_idx][v].strip() for k, v in col_map.items()},
        "skipped_non_trade": skipped_non_trade,
        "skipped_invalid": skipped_invalid,
        "errors": errors,
    }
