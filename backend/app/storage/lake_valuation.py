from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module
from app.operations.scope import lake_write
from app.providers.base import TurnoverRecord
from app.storage.lake_common import BREADTH_MIN_BARS, BREADTH_MIN_STOCKS, breadth_required_samples

if TYPE_CHECKING:
    import polars as pl
else:
    pl = lazy_module("polars")



class MarketDataLakeValuationMixin:
    @lake_write
    def upsert_equity_turnovers(self, day: date, rows: list[TurnoverRecord]) -> int:
        """不同交易方式独立入库，重试缺源不抹除已核实的分项，也不降低原有精度。"""
        if not rows:
            return 0
        if any(r.trade_date != day for r in rows) or len({(r.symbol, r.segment) for r in rows}) != len(rows):
            raise ValueError("成交分项日期不符或重复")
        columns = [
            "symbol", "trade_date", "segment", "source", "volume", "amount",
            "volume_step", "amount_step", "records", "close",
        ]
        with self._lock:
            previous = {
                (r[0], r[2]): r for r in self.conn.execute(
                    f"SELECT {', '.join(columns)} FROM daily_equity_turnover WHERE trade_date = ?", [day],
                ).fetchall()
            }
            changed = []
            for row in rows:
                old = previous.get((row.symbol, row.segment))
                if old and (row.volume_step > old[6] or row.amount_step > old[7]):
                    continue
                values = tuple(getattr(row, col) for col in columns)
                if old != values:
                    changed.append(values)
            return self._bulk_upsert_tx("daily_equity_turnover", columns, changed)

    def get_equity_turnovers(self, day: date, symbols: list[str]) -> list[dict[str, Any]]:
        if not symbols:
            return []
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT symbol, trade_date, segment, source, volume, amount, volume_step, amount_step, close
                FROM daily_equity_turnover
                WHERE trade_date = ? AND symbol IN (SELECT unnest(?))
                ORDER BY symbol, segment
                """, [day, symbols],
            )
            fields = [c[0] for c in cur.description]
            return [dict(zip(fields, row, strict=True)) for row in cur.fetchall()]

    @lake_write
    def upsert_valuation_snapshots(self, rows: list[dict[str, Any]]) -> int:
        """批量写入全市场每日估值与市值横截面快照（OPT-01）。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r.get("name") or ""),
                float(r["close"]),
                float(r.get("pct_chg") or 0.0),
                float(r.get("amount") or 0.0),
                float(r["turnover_rate"]) if r.get("turnover_rate") is not None else None,
                float(r["volume_ratio"]) if r.get("volume_ratio") is not None else None,
                float(r["pe_ttm"]) if r.get("pe_ttm") is not None else None,
                float(r["pb"]) if r.get("pb") is not None else None,
                float(r["total_mv"]) if r.get("total_mv") is not None else None,
                float(r["circ_mv"]) if r.get("circ_mv") is not None else None,
                bool(r.get("is_st", False)),
                r.get("no_trade"),
            )
            for r in rows
            if r.get("close", 0) > 0
        ]
        self._bulk_upsert_tx(
            "daily_valuation_snapshot",
            [
                "symbol", "trade_date", "name", "close", "pct_chg", "amount",
                "turnover_rate", "volume_ratio", "pe_ttm", "pb", "total_mv",
                "circ_mv", "is_st", "no_trade",
            ],
            params_list,
        )
        return len(params_list)

    def get_latest_valuations(self, symbols: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """批量查询每个标的最新的估值与市值快照（PE_TTM / PB / 总市值 / ST 状态）。"""
        if symbols is not None and not symbols:
            return {}
        with self._lock:
            if symbols:
                cur = self.conn.execute(
                    """
                    SELECT symbol, trade_date, pe_ttm, pb, total_mv, circ_mv, turnover_rate, is_st
                    FROM daily_valuation_snapshot
                    WHERE symbol IN (SELECT UNNEST(?))
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                    """,
                    [list(symbols)],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT symbol, trade_date, pe_ttm, pb, total_mv, circ_mv, turnover_rate, is_st
                    FROM daily_valuation_snapshot
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                    """
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            out[str(item["symbol"])] = item
        return out

    def get_valuation_percentile(
        self,
        symbol: str,
        *,
        current_pe: float | None = None,
        current_pb: float | None = None,
        lookback_days: int = 1250,
    ) -> dict[str, Any]:
        """计算个股 PE-TTM / PB 在本地数据湖近 N 交易日（最高约 5 年）中的真实历史分位（0~100）。"""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT pe_ttm, pb
                FROM daily_valuation_snapshot
                WHERE symbol = ?
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                [symbol, max(20, int(lookback_days))],
            )
            rows = cur.fetchall()
        pe_vals = [float(r[0]) for r in rows if r[0] is not None and float(r[0]) > 0]
        pb_vals = [float(r[1]) for r in rows if r[1] is not None and float(r[1]) > 0]
        pe_pct: float | None = None
        pb_pct: float | None = None
        if len(pe_vals) >= 15 and current_pe is not None and current_pe > 0:
            pe_pct = round(sum(1 for x in pe_vals if x <= current_pe) / len(pe_vals) * 100.0, 1)
        if len(pb_vals) >= 15 and current_pb is not None and current_pb > 0:
            pb_pct = round(sum(1 for x in pb_vals if x <= current_pb) / len(pb_vals) * 100.0, 1)
        return {
            "sample_days": len(rows),
            "pe_samples": len(pe_vals),
            "pb_samples": len(pb_vals),
            "pe_percentile": pe_pct,
            "pb_percentile": pb_pct,
        }

    def get_daily_bars_batch(
        self, symbols: list[str], limit_per_symbol: int = 260, *, include_execution: bool = False
    ) -> dict[str, pl.DataFrame]:
        """利用 DuckDB 窗口函数单次查询批量拉取多标的近 N 日前复权日线（全市场宽度秒级计算）。"""
        if not symbols:
            return {}
        unique_syms = list(dict.fromkeys(symbols))
        # Ordinary screens do not pay for a raw-price join. No legacy migration:
        # most old rows with adj_factor=1 are already provider-adjusted.
        raw_fields = ", ".join(f"r.{c} AS raw_{c}" for c in (
            "open", "high", "low", "close", "reference", "suspended"
        ))
        projection = f"sub.*, {raw_fields}" if include_execution else "sub.*"
        join = "LEFT JOIN daily_execution_bars r USING (symbol, trade_date)" if include_execution else ""
        with self._lock:
            # 统一使用 DuckDB 原生 UNNEST(?) 集合下推过滤，避免拼接海量占位符或 >400 标的时误扫全市场 5300+ 表
            cur = self.conn.execute(
                f"""
                SELECT {projection}
                FROM (
                    SELECT * FROM daily_bars
                    WHERE symbol IN (SELECT UNNEST(?))
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) <= ?
                ) sub {join}
                ORDER BY sub.symbol ASC, sub.trade_date ASC
                """,
                [unique_syms, limit_per_symbol],
            )
            # Fetch columns without constructing a Python tuple and boxed numbers for every row.
            columns = cur.fetchnumpy()

        if not len(columns["symbol"]):
            return {}

        # DuckDB nullable doubles arrive as masked arrays; preserve nulls (and keep unmasked
        # NaNs distinct) instead of letting the underlying masked storage become valid data.
        series = []
        for name, values in columns.items():
            if name == "trade_date":
                series.append(pl.Series(name, values.astype("datetime64[D]"), dtype=pl.Date))
            elif name == "symbol":
                series.append(pl.Series(name, values.astype(str), dtype=pl.String))
            elif hasattr(values, "mask"):
                series.append(
                    pl.Series(name, values.data, dtype=pl.Float64).set(
                        pl.Series(values.mask), None
                    )
                )
            else:
                series.append(pl.Series(name, values, dtype=pl.Float64))
        df_all = pl.DataFrame(series)

        # One vectorized adjustment per batch, preserving historical behavior: only groups
        # whose factors differ are rounded, and missing/nonpositive latest factors use 1.0.
        factor = pl.col("adj_factor").fill_null(1.0)
        last = factor.last().over("symbol")
        latest = pl.when(last > 0).then(last).otherwise(1.0)
        adjusted = (factor - latest).abs().gt(1e-6).any().over("symbol")
        ratio = factor / latest
        df_all = df_all.with_columns(
            pl.when(adjusted)
            .then((pl.col(c) * ratio).round(4))
            .otherwise(pl.col(c))
            .alias(c)
            for c in ("open", "high", "low", "close")
        )
        return {
            str(part["symbol"][0]): part
            for part in df_all.partition_by("symbol", maintain_order=True)
        }

    @lake_write
    def upsert_capital_flows(self, rows: list[dict[str, Any]]) -> int:
        """批量持久化个股真实主力资金流（OPT-03）。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r.get("name") or ""),
                float(r.get("pct_chg") or 0.0),
                float(r["main_net"]),
                float(r.get("main_net_ratio") or 0.0),
                float(r.get("super_large_net") or 0.0),
                float(r.get("large_net") or 0.0),
                float(r.get("mid_net") or 0.0),
                float(r.get("small_net") or 0.0),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "capital_flow_daily",
            [
                "symbol", "trade_date", "name", "pct_chg", "main_net",
                "main_net_ratio", "super_large_net", "large_net", "mid_net", "small_net",
            ],
            params_list,
        )
        return len(params_list)

    @lake_write
    def upsert_sentiment_daily(self, rows: list[dict[str, Any]]) -> int:
        """写入或更新每日情绪周期量化记录（带来源标记，防空池/旧假数据污染）。"""
        if not rows:
            return 0
        params_list = [
            (
                r["trade_date"],
                float(r["score"]),
                str(r["stage"]),
                int(r["limit_up_count"]),
                int(r["limit_down_count"]),
                float(r["broken_board_rate"]),
                int(r["max_continuous"]),
                float(r["prev_zt_premium"]),
                float(r["promotion_rate"]),
                float(r["up_ratio"]),
                float(r["total_amount_yi"]),
                float(r.get("index_pct_chg") or 0.0),
                str(r.get("source") or "live"),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "sentiment_daily",
            [
                "trade_date", "score", "stage", "limit_up_count", "limit_down_count",
                "broken_board_rate", "max_continuous", "prev_zt_premium",
                "promotion_rate", "up_ratio", "total_amount_yi", "index_pct_chg", "source",
            ],
            params_list,
        )
        return len(params_list)

    def get_sentiment_by_date(self, trade_date: date) -> dict[str, Any] | None:
        """按单个交易日查询情绪记录。"""
        with self._lock:
            cur = self.conn.execute(
                "SELECT * FROM sentiment_daily WHERE trade_date = ?", [trade_date]
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            row = cur.fetchone()
        if not row:
            return None
        item = dict(zip(cols, row, strict=False))
        item["trade_date"] = str(item["trade_date"])
        return item

    @lake_write
    def purge_corrupt_sentiment_rows(self) -> int:
        """清除明确失真的历史脏行：旧版指数倒推遗留脏行（legacy 且 total_amount_yi > 500000）与空池全零行。"""
        with self._lock:
            cnt_row = self.conn.execute(
                """
                SELECT COUNT(*) FROM sentiment_daily
                WHERE (COALESCE(source, 'legacy') = 'legacy' AND total_amount_yi > 500000)
                   OR (limit_up_count = 0 AND limit_down_count = 0 AND max_continuous = 0)
                """
            ).fetchone()
            self.conn.execute(
                """
                DELETE FROM sentiment_daily
                WHERE (COALESCE(source, 'legacy') = 'legacy' AND total_amount_yi > 500000)
                   OR (limit_up_count = 0 AND limit_down_count = 0 AND max_continuous = 0)
                """
            )
        return int(cnt_row[0]) if cnt_row else 0

    def get_sentiment_history(
        self, limit: int = 60, *, end_date: date | None = None
    ) -> list[dict[str, Any]]:
        return self._daily_history("sentiment_daily", limit, end_date)

    def get_market_breadth_history(
        self, limit: int = 60, *, end_date: date | None = None
    ) -> list[dict[str, Any]]:
        return self._daily_history("market_breadth_daily", limit, end_date)

    def _daily_history(self, table: str, limit: int, end_date: date | None) -> list[dict[str, Any]]:
        """历史回放必须先按截止日期筛选，再从该日向前截取窗口。"""
        if table not in {"sentiment_daily", "market_breadth_daily"}:
            raise ValueError("不支持的日度统计表")
        query = f"""
            SELECT * FROM (
                SELECT * FROM {table}
                WHERE trade_date <= COALESCE(?, trade_date)
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [end_date, limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    @lake_write
    def upsert_etf_shares(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入宽基 ETF 每日份额、净值与严格份额净申购资金流。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                float(r["shares"]),
                float(r["nav"]),
                float(r["net_flow_yuan"]),
                float(r["close"]),
                float(r["amount"]),
                float(r.get("pct_chg") or 0.0),
                str(r.get("source") or "official"),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "etf_share_daily",
            [
                "symbol",
                "trade_date",
                "shares",
                "nav",
                "net_flow_yuan",
                "close",
                "amount",
                "pct_chg",
                "source",
            ],
            params_list,
        )
        return len(params_list)

    def get_etf_share_history(
        self, symbol: str, limit: int = 60, *, verified_only: bool = False
    ) -> list[dict[str, Any]]:
        """查询单只宽基 ETF 按交易日升序排列的份额与净流历史。"""
        where_clause = "WHERE symbol = ? AND COALESCE(source, 'legacy') != 'legacy'" if verified_only else "WHERE symbol = ?"
        query = f"""
            SELECT * FROM (
                SELECT * FROM etf_share_daily
                {where_clause}
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [symbol, limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    @lake_write
    def purge_legacy_etf_shares(self, symbol: str | None = None) -> int:
        """清除旧版本未核验/平线插值残留的 `legacy` 份额记录，避免与交易所官方数据拼接产生假断崖。"""
        with self._lock:
            if symbol:
                cnt_row = self.conn.execute(
                    "SELECT COUNT(*) FROM etf_share_daily WHERE symbol = ? AND COALESCE(source, 'legacy') = 'legacy'",
                    [symbol],
                ).fetchone()
                self.conn.execute(
                    "DELETE FROM etf_share_daily WHERE symbol = ? AND COALESCE(source, 'legacy') = 'legacy'",
                    [symbol],
                )
            else:
                cnt_row = self.conn.execute(
                    "SELECT COUNT(*) FROM etf_share_daily WHERE COALESCE(source, 'legacy') = 'legacy'"
                ).fetchone()
                self.conn.execute(
                    "DELETE FROM etf_share_daily WHERE COALESCE(source, 'legacy') = 'legacy'"
                )
        return int(cnt_row[0]) if cnt_row else 0

    @lake_write
    def delete_etf_shares(self, symbol: str | None = None) -> None:
        """强制清空指定或全部宽基 ETF 本地份额缓存，用于全量重新校准。"""
        with self._lock:
            if symbol:
                self.conn.execute("DELETE FROM etf_share_daily WHERE symbol = ?", [symbol])
            else:
                self.conn.execute("DELETE FROM etf_share_daily")

    @lake_write
    def upsert_market_breadth(self, rows: list[dict[str, Any]]) -> int:
        """写入或更新每日市场宽度指标快照。"""
        if not rows:
            return 0
        params_list = [
            (
                r["trade_date"],
                float(r["pct_above_ma20"]) if r.get("pct_above_ma20") is not None else None,
                float(r["pct_above_ma60"]) if r.get("pct_above_ma60") is not None else None,
                float(r["pct_above_ma120"]) if r.get("pct_above_ma120") is not None else None,
                float(r["pct_above_ma250"]) if r.get("pct_above_ma250") is not None else None,
                int(r["nh_count"]),
                int(r["nl_count"]),
                int(r["nh_nl_diff"]),
                str(r["regime"]),
            )
            for r in rows
        ]
        self._bulk_upsert_tx(
            "market_breadth_daily",
            [
                "trade_date", "pct_above_ma20", "pct_above_ma60", "pct_above_ma120",
                "pct_above_ma250", "nh_count", "nl_count", "nh_nl_diff", "regime",
            ],
            params_list,
        )
        return len(params_list)

    def get_latest_daily_bar_date(self) -> str | None:
        """毫秒级获取 daily_bars 最新交易日字符串，用于判断宽度持久化缓存是否新鲜。"""
        with self._lock:
            row = self.conn.execute("SELECT MAX(trade_date) FROM equity_daily_bars").fetchone()
        if not row or row[0] is None:
            return None
        return str(row[0])[:10]

    def get_breadth_sample_count(self, day: date | str) -> int:
        """最近观察日有交易且至少积累 15 根日线的 A 股数量，和 MA20 分母一致。"""
        with self._lock:
            return self.conn.execute(
                """
                SELECT count(*) FROM (
                    SELECT symbol FROM equity_daily_bars
                    WHERE trade_date <= ? AND close > 0
                    GROUP BY symbol HAVING max(trade_date) = ? AND count(*) >= ?
                )
                """, [day, day, BREADTH_MIN_BARS],
            ).fetchone()[0]

    def list_breadth_history_gaps(self, day: date) -> list[str]:
        """只补目标日有行情的短历史 A 股，打散交易所和板块，避免按代码顺序取样。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT symbol FROM equity_daily_bars
                WHERE trade_date <= ? AND close > 0
                GROUP BY symbol HAVING max(trade_date) = ? AND count(*) < ?
                ORDER BY hash(symbol), symbol
                """, [day, day, BREADTH_MIN_BARS],
            ).fetchall()
        return [row[0] for row in rows]

    def compute_market_breadth_sql(
        self, limit_days: int = 30, *, min_stocks_per_day: int | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """盘后同步和趋势分析共享同一批股票、复权价格和分周期分母，停牌不补虚拟 K 线。"""
        with self._lock:
            if min_stocks_per_day is None:
                count = self.conn.execute("SELECT COUNT(DISTINCT symbol) FROM equity_daily_bars").fetchone()[0]
                min_stocks_per_day = BREADTH_MIN_STOCKS if count >= 3500 else max(1, count // 2)
            dates = self.conn.execute(
                """
                SELECT trade_date FROM equity_daily_bars
                WHERE close > 0 GROUP BY trade_date HAVING COUNT(*) >= ?
                ORDER BY trade_date DESC LIMIT ?
                """, [min_stocks_per_day, limit_days],
            ).fetchall()
            if not dates:
                return [], 0
            # 最早目标日之前只需每只证券最近的 249 根，按交易记录截取，长停牌也不会截短均线。
            rows = self.conn.execute(
                """
                WITH history AS (
                    SELECT symbol, trade_date, close, high, low, adj_factor FROM equity_daily_bars
                    WHERE trade_date < ? AND close > 0
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) <= 249
                    UNION ALL
                    SELECT symbol, trade_date, close, high, low, adj_factor FROM equity_daily_bars
                    WHERE trade_date BETWEEN ? AND ? AND close > 0
                ), adj AS (
                    SELECT symbol, trade_date,
                        close * IF(adj_factor > 0, adj_factor, 1) AS c,
                        high * IF(adj_factor > 0, adj_factor, 1) AS h,
                        low * IF(adj_factor > 0, adj_factor, 1) AS l
                    FROM history
                ), indicators AS (
                    SELECT trade_date, c, h, l, ROW_NUMBER() OVER w AS n,
                        AVG(c) OVER (w ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS ma20,
                        AVG(c) OVER (w ROWS BETWEEN 59 PRECEDING AND CURRENT ROW) AS ma60,
                        AVG(c) OVER (w ROWS BETWEEN 119 PRECEDING AND CURRENT ROW) AS ma120,
                        AVG(c) OVER (w ROWS BETWEEN 249 PRECEDING AND CURRENT ROW) AS ma250,
                        MAX(h) OVER (w ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS high20,
                        MIN(l) OVER (w ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS low20
                    FROM adj WINDOW w AS (PARTITION BY symbol ORDER BY trade_date)
                )
                SELECT trade_date, COUNT(*) AS n20, COUNT_IF(c >= ma20),
                       COUNT_IF(n >= 50), COUNT_IF(n >= 50 AND c >= ma60),
                       COUNT_IF(n >= 100), COUNT_IF(n >= 100 AND c >= ma120),
                       COUNT_IF(n >= 200), COUNT_IF(n >= 200 AND c >= ma250),
                       COUNT_IF(h >= high20 * 0.995), COUNT_IF(l <= low20 * 1.005)
                FROM indicators
                WHERE trade_date IN (SELECT unnest(?)) AND n >= ?
                GROUP BY trade_date HAVING COUNT(*) >= ?
                ORDER BY trade_date
                """,
                [dates[-1][0], dates[-1][0], dates[0][0], [r[0] for r in dates],
                 BREADTH_MIN_BARS, breadth_required_samples(min_stocks_per_day)],
            ).fetchall()
        out_rows: list[dict[str, Any]] = []
        for td_val, n20, s20, n60, s60, n120, s120, n250, s250, nh_cnt, nl_cnt in rows:
            p20 = round(float(s20) / float(n20) * 100.0, 1) if n20 else None
            p60 = round(float(s60) / float(n60) * 100.0, 1) if n60 else None
            p120 = round(float(s120) / float(n120) * 100.0, 1) if n120 else None
            p250 = round(float(s250) / float(n250) * 100.0, 1) if n250 else None
            nh = int(nh_cnt or 0)
            nl = int(nl_cnt or 0)
            regime = (
                "分化整固"
                if p20 is None
                else "宽度过热警戒"
                if p20 >= 82.0
                else "健康多头宽度"
                if p20 >= 55.0
                else "宽度冰点机会区"
                if p20 <= 22.0
                else "分化整固"
            )
            out_rows.append(
                {
                    "trade_date": td_val if isinstance(td_val, date) else date.fromisoformat(str(td_val)[:10]),
                    "pct_above_ma20": p20,
                    "pct_above_ma60": p60,
                    "pct_above_ma120": p120,
                    "pct_above_ma250": p250,
                    "nh_count": nh,
                    "nl_count": nl,
                    "nh_nl_diff": nh - nl,
                    "regime": regime,
                }
            )
        return out_rows, rows[-1][1] if rows else 0

    def get_rrg_daily_panel(
        self, limit_per_symbol: int = 70, min_bars: int = 30
    ) -> pl.DataFrame:
        """在 DuckDB 内直接计算行业 RRG 所需的紧凑日收益、成交额与末日 MA20 站上标记。"""
        with self._lock:
            cur = self.conn.execute(
                """
                WITH mature AS (
                    SELECT symbol
                    FROM equity_daily_bars
                    GROUP BY symbol
                    HAVING COUNT(*) >= ?
                ),
                recent AS (
                    SELECT
                        d.symbol,
                        d.trade_date,
                        d.close,
                        d.amount,
                        CASE WHEN d.adj_factor > 0 THEN d.adj_factor ELSE 1.0 END AS adj_f,
                        ROW_NUMBER() OVER (PARTITION BY d.symbol ORDER BY d.trade_date DESC) AS rn_desc
                    FROM equity_daily_bars d
                    INNER JOIN mature m ON d.symbol = m.symbol
                    QUALIFY rn_desc <= ?
                ),
                adj AS (
                    SELECT
                        symbol,
                        trade_date,
                        rn_desc,
                        COUNT(*) OVER (PARTITION BY symbol) AS cnt_win,
                        COALESCE(amount, 0.0) AS amount,
                        close * (adj_f / FIRST_VALUE(adj_f) OVER (PARTITION BY symbol ORDER BY trade_date DESC)) AS adj_close
                    FROM recent
                ),
                calc AS (
                    SELECT
                        symbol,
                        trade_date,
                        rn_desc,
                        cnt_win,
                        amount,
                        adj_close,
                        LAG(adj_close) OVER (PARTITION BY symbol ORDER BY trade_date ASC) AS prev_close,
                        AVG(adj_close) OVER (PARTITION BY symbol ORDER BY trade_date ASC ROWS BETWEEN 19 PRECEDING AND CURRENT ROW) AS ma20
                    FROM adj
                )
                SELECT
                    symbol,
                    trade_date,
                    CASE
                        WHEN prev_close > 0 AND adj_close > 0
                        THEN (adj_close - prev_close) / prev_close
                        ELSE NULL
                    END AS ret,
                    CASE WHEN amount > 0 THEN amount ELSE 0.0 END AS amount,
                    CASE
                        WHEN rn_desc = 1 AND adj_close > 0
                        THEN (CASE WHEN adj_close >= ma20 THEN 1 ELSE 0 END)
                        ELSE NULL
                    END AS above_ma20,
                    rn_desc
                FROM calc
                WHERE cnt_win >= 20 AND adj_close > 0
                """,
                [min_bars, limit_per_symbol],
            )
            columns = cur.fetchnumpy()

        if not len(columns["symbol"]):
            return pl.DataFrame()

        series = []
        for name, values in columns.items():
            if name == "trade_date":
                series.append(pl.Series(name, values.astype("datetime64[D]"), dtype=pl.Date))
            elif name == "symbol":
                series.append(pl.Series(name, values.astype(str), dtype=pl.String))
            elif hasattr(values, "mask"):
                dtype = pl.Int64 if name in ("above_ma20", "rn_desc") else pl.Float64
                series.append(
                    pl.Series(name, values.data, dtype=dtype).set(
                        pl.Series(values.mask), None
                    )
                )
            else:
                dtype = pl.Int64 if name in ("above_ma20", "rn_desc") else pl.Float64
                series.append(pl.Series(name, values, dtype=dtype))
        return pl.DataFrame(series)
