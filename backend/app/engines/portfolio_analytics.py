"""本地模拟交易流水、账户净值曲线与 MAE/MFE 交易行为诊断引擎（V4）。

核心职责（纯本地记账与量化诊断，绝不连接实盘交易）：
1. 分批买卖/加减仓/做 T 流水记账，自动按加权平均法同步维护 `PortfolioPosition` 与真实 A 股印花税/佣金；
2. 结合 DuckDB 历史日线逐日重演账户净值曲线，并与沪深 300 基准对比最大回撤、年化收益、胜率与盈亏比；
3. 对每笔已完结交易计算持有期 MAE（最大不利偏移/最大浮亏%）与 MFE（最大有利偏移/最大浮盈%），
   自动诊断散户高频痛点（止损过紧被洗盘、盈利坐过山车、弱势大盘追高胜率低等）。
"""

from __future__ import annotations

import asyncio
import base64
import csv
import io
import math
import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import PortfolioPosition, Security, TradeExecution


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


class PortfolioAnalyticsEngine:
    """本地模拟账本流水、净值曲线与 MAE/MFE 行为诊断引擎。"""

    def __init__(
        self,
        db: DatabaseManager,
        lake: MarketDataLake,
        risk_engine: Any,
        data_router: Any | None = None,
    ) -> None:
        self._db = db
        self._lake = lake
        self._risk = risk_engine
        self._router = data_router

    async def record_execution(
        self,
        *,
        symbol: str,
        side: str,
        price: float,
        shares: int,
        trade_date: str | None = None,
        name: str = "",
        theme: str = "",
        strategy_tag: str = "常规交易",
        market_stage: str = "",
        thesis: str = "",
        stop_loss: float | None = None,
        target_price: float | None = None,
        sync_position: bool = True,
    ) -> dict[str, Any]:
        """录入一笔分批买入/卖出/做 T 流水，并自动同步本地模拟持仓表。"""
        clean_side = side.strip().lower()
        if clean_side not in ("buy", "sell", "t_buy", "t_sell"):
            raise ValueError("side 必须为 buy / sell / t_buy / t_sell")
        if not math.isfinite(price) or price <= 0 or shares <= 0:
            raise ValueError("成交价与股数必须大于 0")

        norm = normalize_symbol(symbol)
        std = norm.standard
        td = (trade_date or trading_calendar.last_trading_day(datetime.now(CN_TZ).date()).isoformat()).strip()
        try:
            td = date.fromisoformat(td).isoformat()
        except ValueError as exc:
            raise ValueError("成交日期须为有效的 YYYY-MM-DD") from exc
        fee = estimate_a_share_fee(price * shares, clean_side, norm.board)

        realized_pnl: float | None = None
        realized_pct: float | None = None
        cost_before: float | None = None
        resolved_name = name.strip()
        resolved_theme = theme.strip()

        async with self._db.session() as sess:
            sec = await sess.get(Security, std)
            if not resolved_name:
                resolved_name = (sec.name if sec and sec.name else "") or CORE_INDICES.get(std, std)
            if not resolved_theme and sec and sec.industry:
                resolved_theme = sec.industry

            pos = await sess.scalar(
                select(PortfolioPosition).where(PortfolioPosition.symbol == std)
            )
            if pos is not None:
                cost_before = float(pos.avg_cost)

            if sync_position:
                if clean_side in ("buy", "t_buy"):
                    if pos is None:
                        eff_cost = round((price * shares + fee) / shares, 4)
                        pos = PortfolioPosition(
                            symbol=std,
                            name=resolved_name,
                            theme=resolved_theme,
                            shares=int(shares),
                            avg_cost=eff_cost,
                            stop_loss=stop_loss,
                            target_price=target_price,
                            thesis=thesis[:255],
                            opened_at=td,
                            updated_at=datetime.now(CN_TZ),
                        )
                        sess.add(pos)
                    else:
                        new_shares = int(pos.shares) + int(shares)
                        total_cost = pos.avg_cost * pos.shares + price * shares + fee
                        pos.shares = new_shares
                        pos.avg_cost = round(total_cost / max(1, new_shares), 4)
                        if resolved_name:
                            pos.name = resolved_name
                        if resolved_theme and not pos.theme:
                            pos.theme = resolved_theme
                        if stop_loss is not None:
                            pos.stop_loss = stop_loss
                        if target_price is not None:
                            pos.target_price = target_price
                        if thesis:
                            pos.thesis = thesis[:255]
                        pos.updated_at = datetime.now(CN_TZ)
                else:
                    # sell / t_sell
                    if pos is None or int(shares) > int(pos.shares):
                        raise ValueError(f"卖出数量超过本地持仓：{std} 仅有 {int(pos.shares) if pos else 0} 股")
                    if pos.shares > 0:
                        sell_qty = int(shares)
                        realized_pnl = round((price - pos.avg_cost) * sell_qty - fee, 2)
                        denom = pos.avg_cost * sell_qty
                        realized_pct = round(realized_pnl / denom * 100.0, 2) if denom > 0 else 0.0
                        rem_shares = int(pos.shares) - sell_qty
                        if rem_shares <= 0:
                            await sess.delete(pos)
                        else:
                            # 做 T 卖出摊薄剩余持仓成本；常规减仓保持均价
                            if clean_side == "t_sell":
                                rem_cost = (pos.avg_cost * pos.shares - (price * sell_qty - fee)) / rem_shares
                                pos.avg_cost = round(max(0.01, rem_cost), 4)
                            pos.shares = rem_shares
                            pos.updated_at = datetime.now(CN_TZ)

            valid_initial_sl = (
                round(float(stop_loss), 4)
                if (clean_side in ("buy", "t_buy") and stop_loss is not None and 0 < float(stop_loss) < float(price))
                else None
            )
            rec = TradeExecution(
                trade_date=td,
                symbol=std,
                name=resolved_name,
                side=clean_side,
                price=round(float(price), 4),
                shares=int(shares),
                fee_yuan=fee,
                strategy_tag=strategy_tag.strip()[:64] or "常规交易",
                market_stage=market_stage.strip()[:32],
                thesis=thesis.strip()[:255],
                cost_basis_before=round(cost_before, 4) if cost_before is not None else None,
                initial_stop_loss=valid_initial_sl,
                realized_pnl_yuan=realized_pnl,
                realized_pnl_pct=realized_pct,
            )
            sess.add(rec)
            await sess.flush()
            out_id = rec.id

        return {
            "id": out_id,
            "trade_date": td,
            "symbol": std,
            "name": resolved_name,
            "side": clean_side,
            "price": round(float(price), 4),
            "shares": int(shares),
            "fee_yuan": fee,
            "realized_pnl_yuan": realized_pnl,
            "realized_pnl_pct": realized_pct,
        }

    async def list_executions(
        self, *, limit: int = 120, symbol: str | None = None
    ) -> list[dict[str, Any]]:
        async with self._db.session() as sess:
            stmt = select(TradeExecution).order_by(
                desc(TradeExecution.trade_date), desc(TradeExecution.id)
            )
            if symbol:
                stmt = stmt.where(TradeExecution.symbol == normalize_symbol(symbol).standard)
            rows = (await sess.execute(stmt.limit(max(1, min(limit, 500))))).scalars().all()
        return [
            {
                "id": r.id,
                "trade_date": r.trade_date,
                "symbol": r.symbol,
                "name": r.name,
                "side": r.side,
                "price": r.price,
                "shares": r.shares,
                "amount_yuan": round(r.price * r.shares, 2),
                "fee_yuan": r.fee_yuan,
                "strategy_tag": r.strategy_tag,
                "market_stage": r.market_stage,
                "thesis": r.thesis,
                "cost_basis_before": r.cost_basis_before,
                "initial_stop_loss": r.initial_stop_loss,
                "realized_pnl_yuan": r.realized_pnl_yuan,
                "realized_pnl_pct": r.realized_pnl_pct,
            }
            for r in rows
        ]

    async def import_executions_from_csv(
        self,
        *,
        raw_text: str | None = None,
        content_base64: str | None = None,
        default_strategy_tag: str = "券商导入",
        sync_position: bool = False,
        deduplicate: bool = True,
    ) -> dict[str, Any]:
        """批量解析券商成交明细 CSV/TSV 并幂等导入本地流水账本。"""
        text = decode_uploaded_text(raw_text=raw_text, content_base64=content_base64)
        parsed = parse_broker_executions_csv(text, default_strategy_tag=default_strategy_tag)
        records: list[dict[str, Any]] = parsed["records"]
        if not records:
            return {
                "imported": 0,
                "parsed_total": 0,
                "skipped_duplicates": 0,
                "skipped_non_trade": parsed["skipped_non_trade"],
                "skipped_invalid": parsed["skipped_invalid"],
                "detected_columns": parsed["detected_columns"],
                "errors": parsed["errors"],
            }

        existing_keys: set[tuple[str, str, str, float, int]] = set()
        if deduplicate:
            async with self._db.session() as sess:
                rows = (await sess.execute(select(TradeExecution))).scalars().all()
                for r in rows:
                    existing_keys.add(
                        (r.trade_date, r.symbol, r.side, round(float(r.price), 3), int(r.shares))
                    )

        imported = 0
        import_errors = list(parsed["errors"])
        skipped_duplicates = 0
        for rec in records:
            key = (
                rec["trade_date"],
                rec["symbol"],
                rec["side"],
                round(float(rec["price"]), 3),
                int(rec["shares"]),
            )
            if deduplicate and key in existing_keys:
                skipped_duplicates += 1
                continue
            try:
                await self.record_execution(
                    symbol=rec["symbol"],
                    side=rec["side"],
                    price=rec["price"],
                    shares=rec["shares"],
                    trade_date=rec["trade_date"],
                    name=rec["name"],
                    strategy_tag=rec["strategy_tag"],
                    market_stage=rec["market_stage"],
                    thesis=rec["thesis"],
                    stop_loss=rec["stop_loss"],
                    sync_position=sync_position,
                )
            except ValueError as exc:
                import_errors.append(f"{rec['trade_date']} {rec['symbol']}: {exc}")
                continue
            existing_keys.add(key)
            imported += 1

        return {
            "imported": imported,
            "parsed_total": len(records),
            "skipped_duplicates": skipped_duplicates,
            "skipped_non_trade": parsed["skipped_non_trade"],
            "skipped_invalid": parsed["skipped_invalid"] + len(import_errors) - len(parsed["errors"]),
            "detected_columns": parsed["detected_columns"],
            "errors": import_errors,
        }

    async def export_executions_csv(self) -> str:
        """导出全部模拟交易流水为标准 UTF-8 CSV 文本。"""
        items = await self.list_executions(limit=500)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "成交日期",
                "证券代码",
                "证券名称",
                "买卖标志",
                "成交均价",
                "成交数量",
                "总费用",
                "初始止损",
                "策略标签",
                "市场阶段",
                "实现盈亏(元)",
                "实现盈亏(%)",
                "备注",
            ]
        )
        side_cn = {"buy": "买入", "sell": "卖出", "t_buy": "做T买", "t_sell": "做T卖"}
        for it in reversed(items):
            writer.writerow(
                [
                    it["trade_date"],
                    it["symbol"],
                    it["name"],
                    side_cn.get(it["side"], it["side"]),
                    it["price"],
                    it["shares"],
                    it["fee_yuan"],
                    it["initial_stop_loss"] if it["initial_stop_loss"] is not None else "",
                    it["strategy_tag"],
                    it["market_stage"],
                    it["realized_pnl_yuan"] if it["realized_pnl_yuan"] is not None else "",
                    it["realized_pnl_pct"] if it["realized_pnl_pct"] is not None else "",
                    it["thesis"],
                ]
            )
        return "\ufeff" + buf.getvalue()

    async def delete_execution(self, exec_id: int) -> bool:
        async with self._db.session() as sess:
            row = await sess.get(TradeExecution, exec_id)
            if row is None:
                return False
            await sess.delete(row)
        return True

    async def get_performance_analytics(self, window_days: int = 180) -> dict[str, Any]:
        """计算本地模拟账户净值曲线 vs 沪深300、逐笔 MAE/MFE 偏移与个人交易行为毒瘤诊断。"""
        total_cap = await self._risk.get_total_capital()
        async with self._db.session() as sess:
            execs = (
                await sess.execute(
                    select(TradeExecution).order_by(TradeExecution.trade_date.asc(), TradeExecution.id.asc())
                )
            ).scalars().all()

        if not execs:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "initial_capital": round(total_cap, 2),
                "has_executions": False,
                "summary": {
                    "execution_count": 0,
                    "closed_trades": 0,
                    "win_rate_pct": 0.0,
                    "profit_loss_ratio": None,
                    "profit_factor": None,
                    "expectancy_pct": 0.0,
                    "avg_r_multiple": None,
                    "r_sample_count": 0,
                    "avg_win_pct": 0.0,
                    "avg_loss_pct": 0.0,
                    "total_realized_pnl_yuan": 0.0,
                    "total_return_pct": 0.0,
                    "max_drawdown_pct": 0.0,
                    "sharpe_ratio": None,
                    "avg_mae_pct": None,
                    "avg_mfe_pct": None,
                },
                "equity_curve": [],
                "closed_trade_diagnostics": [],
                "strategy_attribution": [],
                "stage_attribution": [],
                "environment_attribution": {
                    "sentiment_regime": [],
                    "breadth_regime": [],
                    "global_vix_regime": [],
                },
                "behavior_diagnostics": [
                    "尚未录入分批买卖流水。建议在下方「买卖流水记账」中记录每次买入/加减仓/做 T，系统将自动生成净值曲线与 MAE/MFE 行为体检。"
                ],
            }

        # 1. 拉取涉及标的和沪深 300 的本地日线用于逐日市值重演与 MAE/MFE 计算
        symbols = sorted({e.symbol for e in execs})
        bars_map = self._lake.get_daily_bars_batch(
            symbols, limit_per_symbol=max(window_days + 40, 260)
        )
        bench_df = self._lake.get_daily_bars("000300.SH", limit=max(window_days + 40, 260), is_index=True)

        px_by_sym_date: dict[str, dict[str, tuple[float, float, float]]] = {}
        all_dates: set[str] = {e.trade_date for e in execs}
        for sym, df in bars_map.items():
            if df.is_empty():
                continue
            dmap: dict[str, tuple[float, float, float]] = {}
            for r in df.select(["trade_date", "high", "low", "close"]).to_dicts():
                td = str(r["trade_date"])
                dmap[td] = (float(r["high"]), float(r["low"]), float(r["close"]))
                all_dates.add(td)
            px_by_sym_date[sym] = dmap

        bench_map: dict[str, float] = {}
        if not bench_df.is_empty():
            for r in bench_df.select(["trade_date", "close"]).to_dicts():
                td = str(r["trade_date"])
                bench_map[td] = float(r["close"])
                all_dates.add(td)

        first_exec_date = execs[0].trade_date
        # W1-21：先沿 first_exec_date 起完整交易日序列重演全量 cash/holdings/equity_curve，返回前再按 window_days 切片
        timeline = sorted(d for d in all_dates if d >= first_exec_date)

        # 2. 按时间轴重演每日现金、持仓市值与净值，同时追踪每笔闭环交易（含 MAE / MFE）
        execs_by_date: dict[str, list[TradeExecution]] = defaultdict(list)
        for e in execs:
            execs_by_date[e.trade_date].append(e)

        cash = float(total_cap)
        holdings: dict[str, dict[str, Any]] = {}  # sym -> {shares, avg_cost, open_date, strategy_tag, market_stage, name}
        last_close: dict[str, float] = {}
        closed_trades: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []
        peak_eq = float(total_cap)
        unmatched_sell_count = 0
        unmatched_sell_shares = 0
        max_dd = 0.0
        bench_base: float | None = None

        for td in timeline:
            # 更新当日最新已知收盘价
            for sym in symbols:
                bar = (px_by_sym_date.get(sym) or {}).get(td)
                if bar:
                    last_close[sym] = bar[2]

            for e in execs_by_date.get(td, []):
                sym = e.symbol
                last_close.setdefault(sym, e.price)
                if e.side in ("buy", "t_buy"):
                    cash -= e.price * e.shares + e.fee_yuan
                    h = holdings.get(sym)
                    if h is None:
                        holdings[sym] = {
                            "shares": e.shares,
                            "avg_cost": (e.price * e.shares + e.fee_yuan) / max(1, e.shares),
                            "initial_stop_loss": e.initial_stop_loss,
                            "open_date": td,
                            "strategy_tag": e.strategy_tag or "常规交易",
                            "market_stage": e.market_stage or "未标注",
                            "name": e.name or sym,
                        }
                    else:
                        new_sh = h["shares"] + e.shares
                        h["avg_cost"] = (h["avg_cost"] * h["shares"] + e.price * e.shares + e.fee_yuan) / max(1, new_sh)
                        h["shares"] = new_sh
                        if e.initial_stop_loss is not None and e.initial_stop_loss > 0:
                            h["initial_stop_loss"] = e.initial_stop_loss
                else:
                    h = holdings.get(sym)
                    sell_sh = min(e.shares, h["shares"]) if h else 0
                    if sell_sh < e.shares:
                        unmatched_sell_count += 1
                        unmatched_sell_shares += e.shares - sell_sh
                    if h and sell_sh > 0:
                        sell_fee = (
                            e.fee_yuan if sell_sh == e.shares else
                            estimate_a_share_fee(e.price * sell_sh, e.side, normalize_symbol(sym).board)
                        )
                        cash += e.price * sell_sh - sell_fee
                        rem_sh = h["shares"] - sell_sh
                        # 做 T 减仓（仍有底仓）将本次做 T 盈亏直接摊薄进剩余持仓成本，避免与最终清仓重复计入已实现盈亏
                        if e.side == "t_sell" and rem_sh > 0:
                            rem_cost = (
                                h["avg_cost"] * h["shares"] - (e.price * sell_sh - sell_fee)
                            ) / rem_sh
                            h["avg_cost"] = max(0.01, rem_cost)
                            h["shares"] = rem_sh
                        else:
                            entry_px = h["avg_cost"]
                            pnl_yuan = round((e.price - entry_px) * sell_sh - sell_fee, 2)
                            pnl_pct = round(pnl_yuan / max(entry_px * sell_sh, 1e-6) * 100.0, 2)
                            # 计算持有期 [open_date, td] 内的 MAE（最大浮亏%）与 MFE（最大浮盈%）
                            s_bars = px_by_sym_date.get(sym) or {}
                            hold_bars = [
                                (d, b) for d, b in sorted(s_bars.items()) if h["open_date"] <= d <= td
                            ]
                            if hold_bars:
                                min_low = min(b[1] for _, b in hold_bars)
                                max_high = max(b[0] for _, b in hold_bars)
                                mae_pct = round(min(0.0, (min_low - entry_px) / entry_px * 100.0), 2)
                                mfe_pct = round(max(0.0, (max_high - entry_px) / entry_px * 100.0), 2)
                            else:
                                mae_pct = round(min(0.0, pnl_pct), 2)
                                mfe_pct = round(max(0.0, pnl_pct), 2)

                            # 检查卖出后 5 日最高价（诊断是否被洗盘止损在地板上）
                            after_bars = [
                                b[0] for d, b in sorted(s_bars.items()) if d > td
                            ][:5]
                            post5_rebound_pct = (
                                round((max(after_bars) - e.price) / max(e.price, 1e-6) * 100.0, 2)
                                if after_bars
                                else None
                            )
                            init_sl = h.get("initial_stop_loss")
                            r_multiple: float | None = None
                            if init_sl is not None and 0 < float(init_sl) < entry_px:
                                one_r = (entry_px - float(init_sl)) * sell_sh
                                if one_r > 1e-6:
                                    r_multiple = round(pnl_yuan / one_r, 2)
                            closed_trades.append(
                                {
                                    "symbol": sym,
                                    "name": h["name"],
                                    "open_date": h["open_date"],
                                    "close_date": td,
                                    "entry_price": round(entry_px, 3),
                                    "exit_price": round(e.price, 3),
                                    "initial_stop_loss": round(float(init_sl), 3) if init_sl is not None else None,
                                    "shares": sell_sh,
                                    "pnl_yuan": pnl_yuan,
                                    "pnl_pct": pnl_pct,
                                    "r_multiple": r_multiple,
                                    "mae_pct": mae_pct,
                                    "mfe_pct": mfe_pct,
                                    "post5_rebound_pct": post5_rebound_pct,
                                    "strategy_tag": e.strategy_tag or h["strategy_tag"],
                                    "market_stage": e.market_stage or h["market_stage"],
                                }
                            )
                            if rem_sh <= 0:
                                holdings.pop(sym, None)
                            else:
                                h["shares"] = rem_sh

            mv = sum(
                h["shares"] * last_close.get(sym, h["avg_cost"])
                for sym, h in holdings.items()
            )
            equity = cash + mv
            if equity > peak_eq:
                peak_eq = equity
            dd = (equity - peak_eq) / max(peak_eq, 1.0) * 100.0
            if dd < max_dd:
                max_dd = dd

            bc = bench_map.get(td)
            if bc and bc > 0 and bench_base is None:
                bench_base = bc
            bench_ret = round((bc / bench_base - 1.0) * 100.0, 2) if (bc and bench_base) else None

            equity_curve.append(
                {
                    "trade_date": td,
                    "equity": round(equity, 2),
                    "return_pct": round((equity / max(total_cap, 1.0) - 1.0) * 100.0, 2),
                    "drawdown_pct": round(dd, 2),
                    "benchmark_return_pct": bench_ret,
                }
            )

        # 仅对返回的资金曲线按 window_days 切片，保留完整重演后的净值与闭环交易统计
        equity_curve = equity_curve[-window_days:]

        # 3. 统计与个人交易行为毒瘤诊断
        wins = [t for t in closed_trades if t["pnl_yuan"] > 0]
        losses = [t for t in closed_trades if t["pnl_yuan"] <= 0]
        win_rate = round(len(wins) / len(closed_trades) * 100.0, 1) if closed_trades else 0.0
        avg_win = sum(t["pnl_pct"] for t in wins) / len(wins) if wins else 0.0
        avg_loss = abs(sum(t["pnl_pct"] for t in losses) / len(losses)) if losses else 0.0
        pl_ratio = round(avg_win / avg_loss, 2) if avg_loss > 1e-6 else None
        total_realized = round(sum(t["pnl_yuan"] for t in closed_trades), 2)
        gross_profit = sum(t["pnl_yuan"] for t in wins)
        gross_loss = abs(sum(t["pnl_yuan"] for t in losses))
        profit_factor = (
            round(gross_profit / gross_loss, 2)
            if gross_loss > 1e-6
            else None
        )
        expectancy_pct = (
            round(sum(t["pnl_pct"] for t in closed_trades) / len(closed_trades), 2)
            if closed_trades
            else 0.0
        )
        r_vals = [float(t["r_multiple"]) for t in closed_trades if t.get("r_multiple") is not None]
        avg_r_multiple = round(sum(r_vals) / len(r_vals), 2) if r_vals else None
        avg_mae = round(sum(t["mae_pct"] for t in closed_trades) / len(closed_trades), 2) if closed_trades else None
        avg_mfe = round(sum(t["mfe_pct"] for t in closed_trades) / len(closed_trades), 2) if closed_trades else None

        # 按策略 Playbook & 大盘阶段归因（补齐 Profit Factor / 期望值 / 平均 R 倍数）
        def _group_attr(key_field: str) -> list[dict[str, Any]]:
            buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for t in closed_trades:
                buckets[str(t.get(key_field) or "未标注")].append(t)
            rows = []
            for k, arr in buckets.items():
                w = sum(1 for x in arr if x["pnl_yuan"] > 0)
                gp = sum(x["pnl_yuan"] for x in arr if x["pnl_yuan"] > 0)
                gl = abs(sum(x["pnl_yuan"] for x in arr if x["pnl_yuan"] <= 0))
                pf = round(gp / gl, 2) if gl > 1e-6 else (None if gp <= 0 else 99.0)
                r_bucket = [float(x["r_multiple"]) for x in arr if x.get("r_multiple") is not None]
                rows.append(
                    {
                        "label": k,
                        "trades": len(arr),
                        "win_rate_pct": round(w / len(arr) * 100.0, 1),
                        "avg_pnl_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                        "expectancy_pct": round(sum(x["pnl_pct"] for x in arr) / len(arr), 2),
                        "profit_factor": pf,
                        "avg_r_multiple": round(sum(r_bucket) / len(r_bucket), 2) if r_bucket else None,
                        "avg_mae_pct": round(sum(x["mae_pct"] for x in arr) / len(arr), 2),
                        "avg_mfe_pct": round(sum(x["mfe_pct"] for x in arr) / len(arr), 2),
                        "total_pnl_yuan": round(sum(x["pnl_yuan"] for x in arr), 2),
                    }
                )
            rows.sort(key=lambda x: x["total_pnl_yuan"], reverse=True)
            return rows

        strat_attr = _group_attr("strategy_tag")
        stage_attr = _group_attr("market_stage")

        # P2：个人交易 × 市场环境交叉归因（自动按开仓日 JOIN DuckDB 情绪、宽度与全球 VIX 波动率）
        environment_attribution: dict[str, list[dict[str, Any]]] = {
            "sentiment_regime": [],
            "breadth_regime": [],
            "global_vix_regime": [],
        }
        if closed_trades:
            try:
                run_fn = getattr(self._lake, "run_async", None)
                sent_rows, breadth_rows, gm_vix_map = await asyncio.gather(
                    run_fn(self._lake.get_sentiment_history, 400) if callable(run_fn) else asyncio.to_thread(self._lake.get_sentiment_history, 400),
                    run_fn(self._lake.get_market_breadth_history, 400) if callable(run_fn) else asyncio.to_thread(self._lake.get_market_breadth_history, 400),
                    run_fn(self._lake.get_global_macro_series_batch, ["GLOBAL_VIX"], 500) if callable(run_fn) else asyncio.to_thread(self._lake.get_global_macro_series_batch, ["GLOBAL_VIX"], 500),
                )
                sent_by_d: dict[str, float] = {}
                for r in sent_rows or []:
                    raw_s = r.get("sentiment_score") if r.get("sentiment_score") is not None else r.get("score")
                    if raw_s is not None and r.get("trade_date"):
                        sent_by_d[str(r["trade_date"])[:10]] = float(raw_s)
                breadth_by_d: dict[str, float] = {}
                for r in breadth_rows or []:
                    raw_b = r.get("pct_above_ma20")
                    if raw_b is not None and r.get("trade_date"):
                        breadth_by_d[str(r["trade_date"])[:10]] = float(raw_b)
                vix_rows = (gm_vix_map or {}).get("GLOBAL_VIX") or []
                vix_dates = [str(r["obs_date"])[:10] for r in vix_rows if r.get("value") is not None]
                vix_vals = [float(r["value"]) for r in vix_rows if r.get("value") is not None]

                def _lookup_prev_vix(od: str) -> float | None:
                    # 严格使用开仓日前已知的隔夜美盘 VIX (d_s < od)，杜绝开仓当晚收盘前视偏差
                    val: float | None = None
                    for d_s, v_f in zip(vix_dates, vix_vals, strict=False):
                        if d_s < od:
                            val = v_f
                        else:
                            break
                    return val

                for tr in closed_trades:
                    od = str(tr.get("open_date") or "")[:10]
                    s_val = sent_by_d.get(od)
                    if s_val is None:
                        tr["env_sentiment"] = "无情绪快照"
                    elif s_val < 35.0:
                        tr["env_sentiment"] = "情绪冰点(<35)"
                    elif s_val >= 68.0:
                        tr["env_sentiment"] = "情绪亢奋(≥68)"
                    else:
                        tr["env_sentiment"] = "情绪常态(35~68)"

                    b_val = breadth_by_d.get(od)
                    if b_val is None:
                        tr["env_breadth"] = "无宽度快照"
                    elif b_val < 25.0:
                        tr["env_breadth"] = "宽度冰点(<25%)"
                    elif b_val >= 70.0:
                        tr["env_breadth"] = "宽度过热(≥70%)"
                    else:
                        tr["env_breadth"] = "宽度常态(25~70%)"

                    vx = _lookup_prev_vix(od) if od else None
                    if vx is None:
                        tr["env_vix"] = "无全球VIX快照"
                    elif vx >= 25.0:
                        tr["env_vix"] = "高波冲击(VIX≥25)"
                    elif vx < 18.0:
                        tr["env_vix"] = "低波顺风(VIX<18)"
                    else:
                        tr["env_vix"] = "常规波动(18~25)"

                environment_attribution = {
                    "sentiment_regime": [r for r in _group_attr("env_sentiment") if not r["label"].startswith("无")],
                    "breadth_regime": [r for r in _group_attr("env_breadth") if not r["label"].startswith("无")],
                    "global_vix_regime": [r for r in _group_attr("env_vix") if not r["label"].startswith("无")],
                }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"交易环境交叉归因降级: {exc}")

        diagnostics: list[str] = []
        if closed_trades:
            coaster_cnt = sum(1 for t in closed_trades if t["mfe_pct"] >= 7.0 and t["pnl_pct"] <= 1.0)
            if coaster_cnt >= 1:
                diagnostics.append(
                    f"【盈利坐过山车预警】共有 {coaster_cnt} 笔交易持有期浮盈曾超 +7%，最终却回吐至微利或亏损平仓；建议严格执行「+7% 上移成本保本止盈」纪律。"
                )
            shakeout_cnt = sum(
                1
                for t in losses
                if t["post5_rebound_pct"] is not None and t["post5_rebound_pct"] >= 6.0 and t["pnl_pct"] >= -4.5
            )
            if shakeout_cnt >= 1:
                diagnostics.append(
                    f"【止损过窄被洗盘】共有 {shakeout_cnt} 笔小幅止损单在平仓后 5 日内反弹超 +6%，建议止损线参考 2×ATR14 或 SuperTrend 轨避免在正常波动内被洗出。"
                )
            if pl_ratio is not None and pl_ratio < 1.2 and len(closed_trades) >= 3:
                diagnostics.append(
                    f"【盈亏比偏低】当前平均盈亏比仅 {pl_ratio:.2f}:1（均盈 +{avg_win:.1f}% vs 均亏 -{avg_loss:.1f}%），需严控亏损单截断速度并提高开仓前盈亏比门槛至 ≥2:1。"
                )
            worst_strat = next((s for s in reversed(strat_attr) if s["trades"] >= 2 and s["total_pnl_yuan"] < 0), None)
            if worst_strat:
                diagnostics.append(
                    f"【策略失血点】「{worst_strat['label']}」共 {worst_strat['trades']} 笔，胜率仅 {worst_strat['win_rate_pct']}%（累计 {worst_strat['total_pnl_yuan']:+.0f} 元），建议暂停该模式或加严大盘闸门过滤。"
                )
            # P2 环境错配毒瘤与个人舒适区诊断
            all_env_buckets = (
                environment_attribution.get("sentiment_regime", [])
                + environment_attribution.get("breadth_regime", [])
                + environment_attribution.get("global_vix_regime", [])
            )
            worst_env = min(
                (b for b in all_env_buckets if b["trades"] >= 2 and b["total_pnl_yuan"] < 0 and b["win_rate_pct"] <= 40.0),
                key=lambda x: x["total_pnl_yuan"],
                default=None,
            )
            if worst_env:
                diagnostics.append(
                    f"【环境错配失血】你在「{worst_env['label']}」环境下交易 {worst_env['trades']} 笔，胜率仅 {worst_env['win_rate_pct']}%（累计 {worst_env['total_pnl_yuan']:+.0f} 元），建议在此类市场环境下强制降仓或空仓观望。"
                )
            best_env = max(
                (b for b in all_env_buckets if b["trades"] >= 2 and b["total_pnl_yuan"] > 0 and b["win_rate_pct"] >= 60.0),
                key=lambda x: x["total_pnl_yuan"],
                default=None,
            )
            if best_env:
                diagnostics.append(
                    f"【个人黄金舒适区】你在「{best_env['label']}」环境下胜率高达 {best_env['win_rate_pct']}%（{best_env['trades']} 笔累计 {best_env['total_pnl_yuan']:+.0f} 元），可作为重点加仓窗口。"
                )
        if not diagnostics:
            diagnostics.append("当前交易纪律整体健康，暂无显著过山车回吐或频繁洗盘异常；继续坚持每笔记录与复盘。")

        last_ret = equity_curve[-1]["return_pct"] if equity_curve else 0.0
        # 计算年化夏普近似
        sharpe: float | None = None
        if len(equity_curve) >= 10:
            daily_rets = [
                (equity_curve[i]["equity"] / equity_curve[i - 1]["equity"] - 1.0)
                for i in range(1, len(equity_curve))
                if equity_curve[i - 1]["equity"] > 0
            ]
            if daily_rets:
                mean_r = sum(daily_rets) / len(daily_rets)
                var_r = sum((r - mean_r) ** 2 for r in daily_rets) / len(daily_rets)
                std_r = math.sqrt(var_r)
                if std_r > 1e-9:
                    sharpe = round((mean_r - 0.02 / 252.0) / std_r * math.sqrt(252.0), 2)

        if unmatched_sell_count:
            diagnostics.insert(0, f"有 {unmatched_sell_count} 笔卖出缺少可对账的期初/买入流水（共 {unmatched_sell_shares} 股），未对账数量及其回款已排除，请补齐流水。")
        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "initial_capital": round(total_cap, 2),
            "has_executions": True,
            "summary": {
                "execution_count": len(execs),
                "unmatched_sell_count": unmatched_sell_count,
                "unmatched_sell_shares": unmatched_sell_shares,
                "closed_trades": len(closed_trades),
                "win_rate_pct": win_rate,
                "profit_loss_ratio": pl_ratio,
                "profit_factor": profit_factor,
                "expectancy_pct": expectancy_pct,
                "avg_r_multiple": avg_r_multiple,
                "r_sample_count": len(r_vals),
                "avg_win_pct": round(avg_win, 2),
                "avg_loss_pct": round(avg_loss, 2),
                "total_realized_pnl_yuan": total_realized,
                "total_return_pct": last_ret,
                "max_drawdown_pct": round(max_dd, 2),
                "sharpe_ratio": sharpe,
                "avg_mae_pct": avg_mae,
                "avg_mfe_pct": avg_mfe,
            },
            "equity_curve": equity_curve,
            "closed_trade_diagnostics": list(reversed(closed_trades[-40:])),
            "strategy_attribution": strat_attr,
            "stage_attribution": stage_attr,
            "environment_attribution": environment_attribution,
            "behavior_diagnostics": diagnostics,
        }
