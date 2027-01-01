"""跨域决策账本。只冻结当时已知的数值，验证时按交易日精确关联已收盘行情。"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.operations.scope import observing


class DecisionLedger:
    def __init__(self, lake: Any) -> None:
        self.lake = lake

    async def observe(
        self,
        domain: str,
        regime: str,
        rows: list[tuple[str, str, dict[str, Any]]],
    ) -> None:
        if observing.get() or not rows:
            return
        # 以实际观测时间为准，禁止把今天补抓到的数据回写到过去的决策日。
        now = datetime.now(CN_TZ)
        try:
            day = trading_calendar.last_trading_day(now.date())
            future = [trading_calendar.add_trading_days(day, n) for n in (1, 3, 5, 10)]
            values = [
                (day, domain, regime, symbol, key, json.dumps(data, allow_nan=False), now, *future)
                for symbol, key, data in rows
                if symbol and data
            ]
            if values:
                await self.lake.run_async(self._insert, values)
        except Exception as exc:
            logger.warning(f"{domain} 决策特征未写入 {type(exc).__name__}")

    def _insert(self, values: list[tuple[Any, ...]]) -> None:
        with self.lake.write_connection() as conn:
            conn.execute(
                "INSERT INTO policy_observations VALUES "
                + ",".join(["(?,?,?,?,?,?,?,?,?,?,?)"] * len(values))
                + " ON CONFLICT DO NOTHING",
                [value for row in values for value in row],
            )

    async def load(
        self, domain: str, regime: str, days: int, since: str | None = None
    ) -> list[dict[str, Any]]:
        end = trading_calendar.latest_completed_trading_day()
        start = trading_calendar.add_trading_days(end, -max(days, 1))
        if since:
            start = max(start, date.fromisoformat(since))
        return await self.lake.run_read_async(self._load, domain, regime, start, end)

    def _load(self, domain: str, regime: str, start: date, end: date) -> list[dict[str, Any]]:
        table = (
            "index_daily_bars"
            if domain
            in {
                "market.cycle_regime",
                "intraday.regime_gate",
                "fusion.cross_market",
                "derivatives.signal_thresholds",
            }
            else "daily_bars"
        )
        # 不能跳过停牌日寻找下一根 K 线，不能把未收盘的行情作为标签。
        with self.lake.read_cursor() as conn:
            records = conn.execute(
                f"""
                WITH events AS (
                    SELECT * FROM policy_observations WHERE domain = ? AND (? = 'ALL' OR regime = ?)
                    AND observed_on >= ? AND next_day <= ?
                ), bars AS (
                    SELECT symbol, trade_date, open, close FROM {table}
                    WHERE trade_date BETWEEN ? AND ? AND isfinite(close) AND close > 0
                )
                SELECT e.observed_on, e.symbol, e.features, b.open, b.close, c.close, d.close, f.close
                FROM events e JOIN bars b ON b.trade_date=e.next_day AND b.symbol=e.symbol
                LEFT JOIN bars c ON c.trade_date=e.third_day AND c.symbol=e.symbol
                LEFT JOIN bars d ON d.trade_date=e.fifth_day AND d.symbol=e.symbol
                LEFT JOIN bars f ON f.trade_date=e.tenth_day AND f.symbol=e.symbol
                WHERE isfinite(b.open) AND b.open > 0 ORDER BY e.observed_on, e.symbol, e.event_key
            """,
                [domain, regime, regime, start, end, start, end],
            ).fetchall()
        return [
            dict(
                day=day.isoformat(),
                symbol=symbol,
                features=json.loads(payload),
                **{
                    f"t{offset}": (close / price - 1) * 100 if close else None
                    for offset, close in zip((1, 3, 5, 10), closes, strict=True)
                },
            )
            for day, symbol, payload, price, *closes in records
        ]


async def observe(policy: Any, domain: str, rows: list[tuple[str, str, dict[str, Any]]]) -> None:
    ledger = getattr(policy, "ledger", None)
    if isinstance(ledger, DecisionLedger):
        await ledger.observe(domain, policy.current_regime, rows)
