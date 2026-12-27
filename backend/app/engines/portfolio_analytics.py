"""本地模拟交易流水、账户净值曲线与 MAE/MFE 交易行为诊断引擎（V4）。

核心职责（纯本地记账与量化诊断，绝不连接实盘交易）：
1. 分批买卖/加减仓/做 T 流水记账，自动按加权平均法同步维护 `PortfolioPosition` 与真实 A 股印花税/佣金；
2. 结合 DuckDB 历史日线逐日重演账户净值曲线，并与沪深 300 基准对比最大回撤、年化收益、胜率与盈亏比；
3. 对每笔已完结交易计算持有期 MAE（最大不利偏移/最大浮亏%）与 MFE（最大有利偏移/最大浮盈%），
   自动诊断散户高频痛点（止损过紧被洗盘、盈利坐过山车、弱势大盘追高胜率低等）。
"""
from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime
from typing import Any

from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import PortfolioPosition, Security, TradeExecution

from .portfolio_analytics_common import _COL_ALIASES as _COL_ALIASES
from .portfolio_analytics_common import _clean_header_token as _clean_header_token
from .portfolio_analytics_common import _parse_broker_side as _parse_broker_side
from .portfolio_analytics_common import _parse_float_safe as _parse_float_safe
from .portfolio_analytics_common import _parse_trade_date as _parse_trade_date
from .portfolio_analytics_common import decode_uploaded_text as decode_uploaded_text
from .portfolio_analytics_common import estimate_a_share_fee as estimate_a_share_fee
from .portfolio_analytics_common import parse_broker_executions_csv as parse_broker_executions_csv
from .portfolio_analytics_performance import PortfolioAnalyticsEnginePerformanceMixin


class PortfolioAnalyticsEngine(
    PortfolioAnalyticsEnginePerformanceMixin,
):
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
                    # sell / t_sell：严格校验 A 股股票 T+1 可卖底仓（场内 ETF 豁免 T+0）
                    if pos is None or int(shares) > int(pos.shares):
                        raise ValueError(f"卖出数量超过本地持仓：{std} 仅有 {int(pos.shares) if pos else 0} 股")
                    if norm.board != MarketBoard.ETF:
                        same_day_buys = (
                            await sess.execute(
                                select(TradeExecution.shares).where(
                                    TradeExecution.symbol == std,
                                    TradeExecution.trade_date == td,
                                    TradeExecution.side.in_(["buy", "t_buy"]),
                                )
                            )
                        ).scalars().all()
                        frozen_today = sum(int(x or 0) for x in same_day_buys)
                        avail_for_sell = max(0, int(pos.shares) - frozen_today)
                        if int(shares) > avail_for_sell:
                            raise ValueError(
                                f"触发 A 股 T+1 冻结限制：{std} 当日买入冻结 {frozen_today} 股，当前可卖底仓仅 {avail_for_sell} 股"
                            )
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
