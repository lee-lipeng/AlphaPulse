from __future__ import annotations

from app.providers.base import QuoteSnapshot


class SectorLinkageEngineHistoryMixin:
    # =========================================================================
    # 2. 板块联动与五类角色同屏分时对比舱（看整体带动性 · 防拉高出货诱多）
    # =========================================================================
    async def _load_historical_quote_map(
        self, target_td: str, symbols: list[str], name_map: dict[str, str]
    ) -> dict[str, QuoteSnapshot]:
        """历史复盘日：从 DuckDB daily_bars 还原该交易日真实收盘快照（严禁拿今日现价串位）。"""
        if not symbols:
            return {}

        def _query_hist() -> dict[str, QuoteSnapshot]:
            bars_batch = self._lake.get_daily_bars_batch(symbols[:120], limit_per_symbol=15)
            out: dict[str, QuoteSnapshot] = {}
            for sym, df_b in bars_batch.items():
                if df_b is None or df_b.is_empty():
                    continue
                recs = df_b.to_dicts()
                idx = next((i for i, r in enumerate(recs) if str(r.get("trade_date"))[:10] == target_td), None)
                if idx is None:
                    continue
                row = recs[idx]
                prev_close = float(recs[idx - 1]["close"]) if idx > 0 and float(recs[idx - 1]["close"] or 0) > 0 else float(row["open"] or row["close"])
                close_px = float(row["close"] or 0.0)
                if close_px <= 0:
                    continue
                pct = float(row.get("pct_chg") or 0.0)
                if pct == 0.0 and prev_close > 0:
                    pct = round((close_px - prev_close) / prev_close * 100.0, 2)
                out[sym] = QuoteSnapshot(
                    symbol=sym,
                    name=name_map.get(sym, sym),
                    price=close_px,
                    prev_close=prev_close,
                    open=float(row.get("open") or close_px),
                    high=float(row.get("high") or close_px),
                    low=float(row.get("low") or close_px),
                    volume=float(row.get("volume") or 0.0),
                    amount=float(row.get("amount") or 0.0),
                    pct_chg=round(pct, 2),
                    turnover_rate=float(row.get("turnover_rate") or 0.0),
                )
            return out

        return await self._lake.run_async(_query_hist)
