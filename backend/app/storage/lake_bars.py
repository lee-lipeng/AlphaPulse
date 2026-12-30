from __future__ import annotations

import math
import time
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")



class MarketDataLakeBarsMixin:
    @staticmethod
    def valid_daily_bar(row: dict[str, Any]) -> bool:
        """拒绝非有限或不自洽的 OHLC/成交数据，不用金额阈值猜测单位。"""
        try:
            open_, high, low, close, volume = (
                float(row[k]) for k in ("open", "high", "low", "close", "volume")
            )
            amount = float(row["amount"]) if row.get("amount") is not None else None
            optional = (row.get(k) for k in ("pct_chg", "turnover_rate", "adj_factor"))
            return (
                all(math.isfinite(x) for x in (open_, high, low, close, volume))
                and low > 0 and low <= min(open_, close) <= max(open_, close) <= high
                and volume >= 0 and (amount is None or (math.isfinite(amount) and amount >= 0))
                and all(x is None or math.isfinite(float(x)) for x in optional)
            )
        except (KeyError, ValueError, TypeError, OverflowError):
            return False

    def upsert_execution_bars(self, rows: list[dict[str, Any]], *, source: str) -> int:
        """Store only explicitly unadjusted OHLC plus a published exchange reference.

        Callers must attest the price basis, session status and source (not qfq,
        a computed previous close, or a historical snapshot with no timestamp).
        Reject a malformed batch instead of silently creating a coverage hole.
        """
        if not source.strip():
            raise ValueError("原始行情缺少数据来源")
        values = []
        for row in rows:
            reference = float(row["reference"])
            if (
                not self.valid_daily_bar(row) or not math.isfinite(reference) or reference <= 0
                or not isinstance(row["suspended"], bool)
            ):
                raise ValueError("无效的原始日线、前收参考或停牌状态")
            values.append((row["symbol"], row["trade_date"], *(float(row[k]) for k in
                           ("open", "high", "low", "close")), reference, row["suspended"], source))
        return self._bulk_upsert_tx(
            "daily_execution_bars",
            ["symbol", "trade_date", "open", "high", "low", "close", "reference", "suspended", "source"],
            values,
        ) if values else 0

    def get_qfq_verified_through(self, symbol: str) -> date | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT last_verified FROM daily_qfq_verified WHERE symbol = ?", [symbol]
            ).fetchone()
        return row[0] if row else None

    def mark_qfq_verified_through(self, symbol: str, trade_date: date) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO daily_qfq_verified VALUES (?, ?)
                ON CONFLICT (symbol) DO UPDATE SET
                    last_verified = GREATEST(daily_qfq_verified.last_verified, excluded.last_verified)
                """,
                [symbol, trade_date],
            )

    def upsert_daily_bars(
        self, rows: list[dict[str, Any]], is_index: bool = False, *, keep_existing: bool = False
    ) -> int:
        """幂等写入或更新日 K 线数据，自动过滤非法异常记录。"""
        if not rows:
            return 0

        valid_rows = [r for r in rows if self.valid_daily_bar(r)]
        if not valid_rows:
            return 0

        table = "index_daily_bars" if is_index else "daily_bars"

        if is_index:
            params_list = [
                (
                    str(r["symbol"]),
                    r["trade_date"],
                    float(r["open"]),
                    float(r["high"]),
                    float(r["low"]),
                    float(r["close"]),
                    float(r["volume"]),
                    float(r["amount"]) if r.get("amount") is not None else None,
                    float(r["pct_chg"]) if r.get("pct_chg") is not None else None,
                )
                for r in valid_rows
            ]
            return self._bulk_upsert_tx(
                table,
                ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "pct_chg"],
                params_list,
                keep_existing=keep_existing,
            )
        else:
            # W1-04：按批次中每个标的最新交易日量纲识别已规范为『股』的 qfq 序列，避免高分红老股历史前复权因子过大时被误乘 100
            latest_by_sym: dict[str, tuple[Any, float, float, float]] = {}
            for r in valid_rows:
                sym_k = str(r["symbol"])
                td_k = r["trade_date"]
                prev_latest = latest_by_sym.get(sym_k)
                if prev_latest is None or td_k >= prev_latest[0]:
                    latest_by_sym[sym_k] = (
                        td_k,
                        float(r["close"]),
                        float(r["volume"]),
                        float(r.get("amount") or 0.0),
                    )
            batch_confirmed_shares: set[str] = set()
            for sym_k, (_, lc, lv, la) in latest_by_sym.items():
                if lc > 0 and lv > 0 and la > 0:
                    latest_ratio = (la / lc) / lv
                    if 0.5 <= latest_ratio <= 2.0:
                        batch_confirmed_shares.add(sym_k)

            params_list = []
            for r in valid_rows:
                sym_str = str(r["symbol"])
                open_v = float(r["open"])
                high_v = float(r["high"])
                low_v = float(r["low"])
                close_v = float(r["close"])
                vol_v = float(r["volume"])
                amt_v = float(r["amount"]) if r.get("amount") is not None else None
                # 仅在非已确认股数批次且量纲精确偏离 100 倍（对应换算均价落入当日 [low, high] 区间）时校准，防止高分红老股 qfq 误放大
                if sym_str not in batch_confirmed_shares and close_v > 0 and amt_v is not None and amt_v > 0 and vol_v > 0:
                    est_shares = amt_v / close_v
                    ratio = est_shares / vol_v
                    inv_ratio = vol_v / est_shares
                    if 80.0 <= ratio <= 125.0:
                        vwap_lots = amt_v / (vol_v * 100.0)
                        if low_v * 0.95 <= vwap_lots <= high_v * 1.05:
                            vol_v *= 100.0
                    elif 80.0 <= inv_ratio <= 125.0:
                        vwap_div = amt_v / (vol_v / 100.0)
                        if low_v * 0.95 <= vwap_div <= high_v * 1.05:
                            vol_v /= 100.0
                params_list.append(
                    (
                        sym_str,
                        r["trade_date"],
                        open_v,
                        high_v,
                        low_v,
                        close_v,
                        vol_v,
                        amt_v,
                        float(r["pct_chg"]) if r.get("pct_chg") is not None else None,
                        float(r["turnover_rate"]) if r.get("turnover_rate") is not None else None,
                        float(r.get("adj_factor") or 1.0),
                    )
                )
            if not params_list:
                return 0
            return self._bulk_upsert_tx(
                table,
                [
                    "symbol", "trade_date", "open", "high", "low", "close",
                    "volume", "amount", "pct_chg", "turnover_rate", "adj_factor",
                ],
                params_list,
                keep_existing=keep_existing,
            )

    def fill_missing_bar_amount(self, row: dict[str, Any], *, is_index: bool = False) -> bool:
        """原子地补同一根日K的缺失成交额，保护已存在的真实值及复权基准。"""
        if not self.valid_daily_bar(row) or not (row.get("amount") or 0) > 0:
            return False
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            result = self.conn.execute(
                f"""
                UPDATE {table} SET amount = ?
                WHERE symbol = ? AND trade_date = ? AND amount IS NULL
                  AND ABS(open - ?) <= 0.0001 AND ABS(high - ?) <= 0.0001
                  AND ABS(low - ?) <= 0.0001 AND ABS(close - ?) <= 0.0001
                  AND ABS(volume - ?) <= 1
                RETURNING 1
                """,
                [row[k] for k in ("amount", "symbol", "trade_date", "open", "high", "low", "close", "volume")],
            ).fetchone()
            if result is not None:
                self._stats_cache = None
            return result is not None

    def get_session_close_map(self, trade_date: date) -> dict[str, float]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT symbol, close FROM daily_bars WHERE trade_date = ?",
                [trade_date],
            ).fetchall()
        return {symbol: float(close) for symbol, close in rows}

    def get_close_map(self, symbol: str, limit: int = 15, is_index: bool = False) -> dict[date, float]:
        """获取指定标的最近若干交易日的日期→收盘价映射（用于 OPT-02 除权跳变连续性校验）。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            rows = self.conn.execute(
                f"SELECT trade_date, close FROM {table} WHERE symbol = ? ORDER BY trade_date DESC LIMIT ?",
                [symbol, limit],
            ).fetchall()
        return {r[0]: float(r[1]) for r in rows if r and r[0] is not None and r[1] is not None}

    def get_daily_bars(
        self,
        symbol: str,
        limit: int = 360,
        start_date: date | None = None,
        end_date: date | None = None,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> pl.DataFrame:
        """查询指定标的日 K 线，支持按复权因子动态输出前复权(qfq)/后复权(hfq)/不复权(none)。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        clauses = ["symbol = ?"]
        params: list[Any] = [symbol]

        if start_date is not None:
            clauses.append("trade_date >= ?")
            params.append(start_date)
        if end_date is not None:
            clauses.append("trade_date <= ?")
            params.append(end_date)

        where_sql = " AND ".join(clauses)
        query = f"""
            SELECT * FROM (
                SELECT * FROM {table}
                WHERE {where_sql}
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        params.append(limit)

        with self._lock:
            cur = self.conn.execute(query, params)
            cols = [desc[0] for desc in cur.description] if cur.description else []
            rows = cur.fetchall()

        if not rows or not cols:
            return pl.DataFrame()

        typed_schema: dict[str, pl.DataType] = {}
        for col in cols:
            if col == "symbol":
                typed_schema[col] = pl.String
            elif col == "trade_date":
                typed_schema[col] = pl.Date
            else:
                typed_schema[col] = pl.Float64
        df = pl.DataFrame(rows, schema=typed_schema, orient="row")

        if df.is_empty() or is_index or adjust == "none" or "adj_factor" not in df.columns:
            return df

        factors = df["adj_factor"].fill_null(1.0)
        latest_factor = float(factors[-1]) if len(factors) > 0 and float(factors[-1]) > 0 else 1.0
        if adjust == "qfq":
            ratio = pl.col("adj_factor").fill_null(1.0) / latest_factor
        elif adjust == "hfq":
            ratio = pl.col("adj_factor").fill_null(1.0)
        else:
            return df

        return df.with_columns(
            [
                (pl.col("open") * ratio).round(4).alias("open"),
                (pl.col("high") * ratio).round(4).alias("high"),
                (pl.col("low") * ratio).round(4).alias("low"),
                (pl.col("close") * ratio).round(4).alias("close"),
            ]
        )

    def get_oldest_trade_date(self, symbol: str) -> date | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT MIN(trade_date) FROM daily_bars WHERE symbol = ?", [symbol]
            ).fetchone()
        return row[0] if row else None

    def get_latest_trade_date(self, symbol: str, is_index: bool = False) -> date | None:
        """获取指定标的在本地数据湖中的最新交易日，用于增量同步。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            row = self.conn.execute(
                f"SELECT MAX(trade_date) FROM {table} WHERE symbol = ?", [symbol]
            ).fetchone()
        return row[0] if row and row[0] is not None else None

    def get_bar_stats(self, symbol: str, is_index: bool = False) -> tuple[date | None, int]:
        """返回指定标的本地数据湖中的 (最新交易日, 历史条数)，用于 DATA-FIX-02 历史深度自检。"""
        table = "index_daily_bars" if is_index else "daily_bars"
        with self._lock:
            row = self.conn.execute(
                f"SELECT MAX(trade_date), COUNT(*) FROM {table} WHERE symbol = ?", [symbol]
            ).fetchone()
        if not row:
            return None, 0
        return (row[0] if row[0] is not None else None), int(row[1] or 0)

    def get_hydration_stats(self, min_bars: int = 30) -> dict[str, int]:
        """统计数据湖中已覆盖标的数与具备完整日线历史 (>= min_bars) 的成熟标的数。"""
        with self._lock:
            row = self.conn.execute(
                """
                SELECT
                    COUNT(*) AS covered,
                    COALESCE(SUM(CASE WHEN cnt >= ? THEN 1 ELSE 0 END), 0) AS mature
                FROM (
                    SELECT symbol, COUNT(*) AS cnt FROM daily_bars GROUP BY symbol
                ) sub
                """,
                [min_bars],
            ).fetchone()
        if not row:
            return {"covered_count": 0, "mature_count": 0}
        return {"covered_count": int(row[0] or 0), "mature_count": int(row[1] or 0)}

    def list_underhydrated_symbols(self, min_bars: int = 60, limit: int = 80) -> list[str]:
        """按最近成交额降序筛选历史日线不足 min_bars 根的活跃股票，供后台渐进水合。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT symbol, COUNT(*) AS cnt, MAX(amount) AS max_amt
                FROM daily_bars
                GROUP BY symbol
                HAVING COUNT(*) < ?
                ORDER BY max_amt DESC NULLS LAST
                LIMIT ?
                """,
                [min_bars, limit],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]

    def list_stale_active_symbols(
        self, target_date: date, min_bars: int = 60, limit: int = 60
    ) -> list[str]:
        """优先返回历史不足 min_bars 根、或最近 10 个交易日存在断档/未更新至 target_date 的活跃标的。"""
        under = self.list_underhydrated_symbols(min_bars=min_bars, limit=limit)
        if len(under) >= limit:
            return under[:limit]

        remain = limit - len(under)
        seen = set(under)
        with self._lock:
            # 取近 10 个真实指数交易日作为连续性窗口基准
            idx_rows = self.conn.execute(
                """
                SELECT trade_date FROM index_daily_bars
                WHERE symbol = '000001.SH' AND trade_date <= ?
                ORDER BY trade_date DESC
                LIMIT 10
                """,
                [target_date],
            ).fetchall()
            if len(idx_rows) < 2:
                return under
            window_start = idx_rows[-1][0]
            expected_days = len(idx_rows)
            rows = self.conn.execute(
                """
                SELECT symbol,
                       MAX(trade_date) AS max_dt,
                       SUM(CASE WHEN trade_date >= ? AND trade_date <= ? THEN 1 ELSE 0 END) AS recent_cnt,
                       MAX(amount) AS max_amt
                FROM daily_bars
                GROUP BY symbol
                HAVING MAX(trade_date) < ?
                    OR SUM(CASE WHEN trade_date >= ? AND trade_date <= ? THEN 1 ELSE 0 END) < ?
                ORDER BY max_amt DESC NULLS LAST
                LIMIT ?
                """,
                [window_start, target_date, target_date, window_start, target_date, expected_days, remain + 20],
            ).fetchall()
        out = list(under)
        for r in rows:
            sym = str(r[0]) if r and r[0] else ""
            if sym and sym not in seen:
                seen.add(sym)
                out.append(sym)
                if len(out) >= limit:
                    break
        return out

    def list_daily_hydration_candidates(
        self, target_date: date, *, min_bars: int, after_symbol: str, limit: int
    ) -> list[str]:
        """按证券代码分页轮询，短历史、新股和临时失败不会阻塞其他股票。"""
        with self._lock:
            rows = self.conn.execute(
                """
                WITH recent AS (
                    SELECT trade_date FROM index_daily_bars
                    WHERE symbol = '000001.SH' AND trade_date <= ?
                    ORDER BY trade_date DESC LIMIT 10
                ),
                ref AS (
                    SELECT MIN(trade_date) AS first_date, COUNT(*) AS expected FROM recent
                )
                SELECT b.symbol
                FROM daily_bars b
                LEFT JOIN daily_qfq_verified q USING (symbol)
                CROSS JOIN ref
                WHERE b.symbol > ?
                GROUP BY b.symbol
                HAVING COUNT(*) < ? OR MAX(b.trade_date) < ?
                    OR COALESCE(MAX(q.last_verified), DATE '1900-01-01') < ?
                    OR SUM(CASE WHEN b.trade_date BETWEEN ref.first_date AND ? THEN 1 ELSE 0 END)
                       < MAX(ref.expected)
                ORDER BY b.symbol
                LIMIT ?
                """,
                [target_date, after_symbol, min_bars, target_date, target_date, target_date, limit],
            ).fetchall()
        return [str(row[0]) for row in rows]

    def get_lake_freshness_summary(self, target_date: date) -> dict[str, Any]:
        """单次轻量扫描各核心行情表的最新覆盖日期，供自动入库编排器决定需要补齐的环节。"""
        with self._lock:
            idx_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM index_daily_bars WHERE symbol = '000001.SH'"
            ).fetchone()
            full_bars_dt = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM (
                    SELECT trade_date FROM daily_bars
                    GROUP BY trade_date
                    HAVING COUNT(DISTINCT symbol) >= 3500
                ) sub
                """
            ).fetchone()
            target_bars_cnt = self.conn.execute(
                "SELECT COUNT(DISTINCT symbol) FROM daily_bars WHERE trade_date = ?",
                [target_date],
            ).fetchone()
            breadth_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM market_breadth_daily"
            ).fetchone()
            sent_dt = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM sentiment_daily
                WHERE NOT (limit_up_count = 0 AND limit_down_count = 0 AND max_continuous = 0)
                  AND NOT (COALESCE(source, 'legacy') = 'legacy' AND total_amount_yi > 500000)
                """
            ).fetchone()
            etf_dt = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM etf_share_daily
                WHERE COALESCE(source, 'legacy') != 'legacy'
                """
            ).fetchone()
            opt_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM option_daily_stats"
            ).fetchone()
            macro_dt = self.conn.execute(
                "SELECT MAX(trade_date) FROM macro_market_daily"
            ).fetchone()

        def _fmt(row: Any) -> str:
            return str(row[0])[:10] if row and row[0] is not None else ""

        return {
            "target_date": target_date.isoformat(),
            "indices_date": _fmt(idx_dt),
            "daily_bars_full_date": _fmt(full_bars_dt),
            "daily_bars_target_count": int(target_bars_cnt[0]) if target_bars_cnt and target_bars_cnt[0] else 0,
            "breadth_date": _fmt(breadth_dt),
            "sentiment_date": _fmt(sent_dt),
            "etf_date": _fmt(etf_dt),
            "options_date": _fmt(opt_dt),
            "macro_date": _fmt(macro_dt),
        }

    def export_parquet_snapshot(self) -> Path:
        """将日 K 表以 ZSTD 高压缩比导出为 Parquet 归档。"""
        out_path = self._parquet_dir / "daily_bars.parquet"
        safe_posix = out_path.as_posix().replace("'", "''")
        with self._lock:
            self.conn.execute(
                f"COPY daily_bars TO '{safe_posix}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        return out_path

    def get_stats(self) -> dict[str, int]:
        """返回数据湖基础统计信息。"""
        with self.read_cursor() as cursor:
            bar_count = cursor.execute("SELECT COUNT(*) FROM daily_bars").fetchone()
            symbol_count = cursor.execute(
                "SELECT COUNT(DISTINCT symbol) FROM daily_bars"
            ).fetchone()
            idx_count = cursor.execute("SELECT COUNT(*) FROM index_daily_bars").fetchone()
        stats = {
            "daily_bar_rows": int(bar_count[0]) if bar_count else 0,
            "covered_symbols": int(symbol_count[0]) if symbol_count else 0,
            "index_bar_rows": int(idx_count[0]) if idx_count else 0,
        }
        self._stats_cache = (time.monotonic() + 15.0, stats)
        return stats

    def get_stats_cached(self) -> dict[str, int]:
        """供 /health 高频探针使用的 15s 内存缓存统计，避免重复全表聚合扫描。"""
        cached = self._stats_cache
        if cached is not None and time.monotonic() < cached[0]:
            return dict(cached[1])
        return self.get_stats()

    def list_covered_symbols(self, limit: int = 6000) -> list[str]:
        """列出本地 DuckDB 日 K 数据湖中已入库的所有股票/ETF 代码（OPT-01 放开至全市场容量）。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT symbol FROM daily_bars ORDER BY symbol ASC LIMIT ?",
                [limit],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]

    def list_mature_symbols(self, min_bars: int = 30, limit: int = 6000) -> list[str]:
        """列出本地拥有足够历史日 K 条数（如 ≥30 根）的标的，用于计算全市场均线宽度与选股因子。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT symbol FROM daily_bars
                GROUP BY symbol
                HAVING COUNT(*) >= ?
                ORDER BY symbol ASC
                LIMIT ?
                """,
                [min_bars, limit],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]
