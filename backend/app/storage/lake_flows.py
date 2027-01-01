from __future__ import annotations

import time
from datetime import date
from typing import Any

from app.operations.scope import lake_write

from .lake_common import _ALLOWED_LAKE_TABLES


class MarketDataLakeFlowsMixin:
    # =========================================================================
    # 股票期权日度统计、中金所机构多空单与期权龙虎榜落湖读写
    # =========================================================================
    @lake_write
    def upsert_option_daily_stats(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入上交所/深交所股票期权每日统计与 QVIX。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["underlying"]),
                r["trade_date"],
                str(r.get("name") or ""),
                str(r.get("exchange") or ""),
                int(r.get("contract_count") or 0),
                float(r.get("total_volume") or 0.0),
                float(r.get("call_volume") or 0.0),
                float(r.get("put_volume") or 0.0),
                float(r.get("volume_pcr") or 0.0),
                float(r.get("total_oi") or 0.0),
                float(r.get("call_oi") or 0.0),
                float(r.get("put_oi") or 0.0),
                float(r.get("oi_pcr") or 0.0),
                float(r.get("total_amount_wan") or 0.0),
                float(r["qvix"]) if r.get("qvix") is not None else None,
            )
            for r in rows
            if r.get("underlying") and r.get("trade_date") is not None
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "option_daily_stats",
            [
                "underlying",
                "trade_date",
                "name",
                "exchange",
                "contract_count",
                "total_volume",
                "call_volume",
                "put_volume",
                "volume_pcr",
                "total_oi",
                "call_oi",
                "put_oi",
                "oi_pcr",
                "total_amount_wan",
                "qvix",
            ],
            params_list,
        )
        return len(params_list)

    def get_option_daily_stats_history(
        self,
        underlying: str | None = None,
        limit: int = 60,
        *,
        end_date: date | None = None,
    ) -> list[dict[str, Any]]:
        """获取按日期升序排列的股票期权日度统计历史序列。"""
        with self._lock:
            if underlying:
                cur = self.conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM option_daily_stats
                        WHERE underlying = ? AND trade_date <= COALESCE(?, trade_date)
                        ORDER BY trade_date DESC
                        LIMIT ?
                    ) sub
                    ORDER BY trade_date ASC
                    """,
                    [underlying, end_date, limit],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_daily_stats
                    WHERE trade_date IN (
                        SELECT DISTINCT trade_date FROM option_daily_stats
                        WHERE trade_date <= COALESCE(?, trade_date)
                        ORDER BY trade_date DESC
                        LIMIT ?
                    )
                    ORDER BY trade_date ASC, underlying ASC
                    """,
                    [end_date, limit],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def get_option_daily_stats_by_date(
        self, trade_date: date | None = None
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """读取指定交易日或各标的各自最新可用日的股票期权日度统计（避免沪深披露时间差导致部分标的缺失）。"""
        with self._lock:
            if trade_date is None:
                cur = self.conn.execute(
                    """
                    SELECT
                        underlying, trade_date, name, exchange, contract_count,
                        total_volume, call_volume, put_volume, volume_pcr,
                        total_oi, call_oi, put_oi, oi_pcr, total_amount_wan, qvix
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (PARTITION BY underlying ORDER BY trade_date DESC) AS rn
                        FROM option_daily_stats
                    ) sub
                    WHERE rn = 1
                    ORDER BY total_oi DESC, total_volume DESC
                    """
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_daily_stats
                    WHERE trade_date = ?
                    ORDER BY total_oi DESC, total_volume DESC
                    """,
                    [trade_date],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        if not rows:
            return None, []
        out: list[dict[str, Any]] = []
        dates_seen: list[str] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            td_str = str(item["trade_date"])
            item["trade_date"] = td_str
            dates_seen.append(td_str)
            out.append(item)
        latest_d = max(dates_seen)
        return latest_d, out

    @lake_write
    def upsert_cffex_inst_positions(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入中金所股指期货/股指期权每日机构合并多空持仓。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["product"]).upper(),
                r["trade_date"],
                str(r["broker"]),
                float(r.get("volume") or 0.0),
                float(r.get("volume_chg") or 0.0),
                float(r.get("long_oi") or 0.0),
                float(r.get("long_chg") or 0.0),
                float(r.get("short_oi") or 0.0),
                float(r.get("short_chg") or 0.0),
                float(r.get("net_oi") or 0.0),
                float(r.get("net_chg") or 0.0),
            )
            for r in rows
            if r.get("product") and r.get("broker") and r.get("trade_date") is not None
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "cffex_inst_positions",
            [
                "product",
                "trade_date",
                "broker",
                "volume",
                "volume_chg",
                "long_oi",
                "long_chg",
                "short_oi",
                "short_chg",
                "net_oi",
                "net_chg",
            ],
            params_list,
        )
        return len(params_list)

    def get_cffex_inst_positions_by_date(
        self,
        product: str,
        trade_date: date | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """读取指定品种及日期（或最新可用日）的中金所机构合并多空持仓明细。"""
        prod = product.strip().upper()
        with self._lock:
            if trade_date is None:
                latest_row = self.conn.execute(
                    "SELECT MAX(trade_date) FROM cffex_inst_positions WHERE product = ?",
                    [prod],
                ).fetchone()
                if not latest_row or latest_row[0] is None:
                    return None, []
                target_d = latest_row[0]
            else:
                target_d = trade_date
            cur = self.conn.execute(
                """
                SELECT * FROM cffex_inst_positions
                WHERE product = ? AND trade_date = ?
                ORDER BY (long_oi + short_oi) DESC
                """,
                [prod, target_d],
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return str(target_d), out

    def get_cffex_net_history(
        self,
        product: str,
        broker: str | None = None,
        limit: int = 45,
    ) -> list[dict[str, Any]]:
        """获取中金所指定品种的前20机构合计或单一头部机构（如中信期货）历史净多空曲线。"""
        prod = product.strip().upper()
        with self._lock:
            if broker:
                cur = self.conn.execute(
                    """
                    SELECT * FROM (
                        SELECT trade_date, long_oi, long_chg, short_oi, short_chg, net_oi, net_chg, volume
                        FROM cffex_inst_positions
                        WHERE product = ? AND broker = ?
                        ORDER BY trade_date DESC
                        LIMIT ?
                    ) sub
                    ORDER BY trade_date ASC
                    """,
                    [prod, broker, limit],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM (
                        SELECT
                            trade_date,
                            SUM(long_oi) AS long_oi,
                            SUM(long_chg) AS long_chg,
                            SUM(short_oi) AS short_oi,
                            SUM(short_chg) AS short_chg,
                            SUM(net_oi) AS net_oi,
                            SUM(net_chg) AS net_chg,
                            SUM(volume) AS volume
                        FROM cffex_inst_positions
                        WHERE product = ?
                        GROUP BY trade_date
                        ORDER BY trade_date DESC
                        LIMIT ?
                    ) sub
                    ORDER BY trade_date ASC
                    """,
                    [prod, limit],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    @lake_write
    def upsert_option_lhb_daily(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入 ETF 股票期权经营机构每日龙虎榜明细。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["underlying"]),
                r["trade_date"],
                str(r["trade_type"]),
                str(r["broker"]),
                int(r.get("rank") or 0),
                float(r.get("qty") or 0.0),
                float(r.get("qty_change") or 0.0),
                float(r.get("net_qty") or 0.0),
                float(r.get("ratio") or 0.0),
            )
            for r in rows
            if r.get("underlying")
            and r.get("trade_date") is not None
            and r.get("trade_type")
            and r.get("broker")
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "option_lhb_daily",
            [
                "underlying",
                "trade_date",
                "trade_type",
                "broker",
                "rank",
                "qty",
                "qty_change",
                "net_qty",
                "ratio",
            ],
            params_list,
        )
        return len(params_list)

    def get_option_lhb_by_date(
        self,
        underlying: str | None = None,
        trade_date: date | None = None,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """读取指定 ETF 标的与日期（或最新可用日）的期权经营机构龙虎榜。"""
        with self._lock:
            if trade_date is None:
                if underlying:
                    latest_row = self.conn.execute(
                        "SELECT MAX(trade_date) FROM option_lhb_daily WHERE underlying = ?",
                        [underlying],
                    ).fetchone()
                else:
                    latest_row = self.conn.execute(
                        "SELECT MAX(trade_date) FROM option_lhb_daily"
                    ).fetchone()
                if not latest_row or latest_row[0] is None:
                    return None, []
                target_d = latest_row[0]
            else:
                target_d = trade_date

            if underlying:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_lhb_daily
                    WHERE underlying = ? AND trade_date = ?
                    ORDER BY trade_type ASC, rank ASC
                    """,
                    [underlying, target_d],
                )
            else:
                cur = self.conn.execute(
                    """
                    SELECT * FROM option_lhb_daily
                    WHERE trade_date = ?
                    ORDER BY underlying ASC, trade_type ASC, rank ASC
                    """,
                    [target_d],
                )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return str(target_d), out

    def get_stock_capital_flow_history(
        self, symbol: str, limit: int = 10
    ) -> list[dict[str, Any]]:
        """读取单只个股最近 N 个交易日落湖主力资金流明细（按日期升序）。"""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT * FROM (
                    SELECT trade_date, main_net, main_net_ratio, super_large_net, large_net, mid_net, small_net
                    FROM capital_flow_daily
                    WHERE symbol = ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                ) sub
                ORDER BY trade_date ASC
                """,
                [symbol, limit],
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def get_latest_capital_flows_batch(
        self, symbols: list[str], days: int = 5
    ) -> dict[str, dict[str, float]]:
        """批量聚合多只个股最近 N 日主力资金净流入总额（万元）与最新主力净流占比（%）。"""
        if not symbols:
            return {}
        with self._lock:
            cur = self.conn.execute(
                """
                WITH ranked AS (
                    SELECT
                        symbol,
                        main_net,
                        main_net_ratio,
                        ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) AS rn
                    FROM capital_flow_daily
                    WHERE symbol IN (SELECT UNNEST(?))
                )
                SELECT
                    symbol,
                    SUM(main_net) AS main_net_sum,
                    MAX(CASE WHEN rn = 1 THEN main_net_ratio END) AS latest_ratio
                FROM ranked
                WHERE rn <= ?
                GROUP BY symbol
                """,
                [list(symbols), max(1, int(days))],
            )
            rows = cur.fetchall()
        return {
            str(r[0]): {
                "main_net_5d_wan": round(float(r[1] or 0.0) / 1e4, 2),
                "main_net_ratio": round(float(r[2] or 0.0), 2),
            }
            for r in rows
        }

    def get_valuations_history_batch(
        self, symbols: list[str], start_date: str | None = None
    ) -> dict[str, list[tuple[str, dict[str, Any]]]]:
        """批量拉取多标的估值历史序列（按日期升序，供无未来函数组合回测按日对齐）。"""
        if not symbols:
            return {}
        with self._lock:
            params: list[Any] = [list(symbols)]
            date_clause = ""
            if start_date:
                date_clause = " AND trade_date >= ?"
                params.append(start_date)
            cur = self.conn.execute(
                f"""
                SELECT symbol, trade_date, pe_ttm, pb, total_mv, circ_mv, is_st, turnover_rate
                FROM daily_valuation_snapshot
                WHERE symbol IN (SELECT UNNEST(?)){date_clause}
                ORDER BY symbol ASC, trade_date ASC
                """,
                params,
            )
            rows = cur.fetchall()
        out: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for r in rows:
            sym = str(r[0])
            td = str(r[1])
            total_mv = float(r[4]) if r[4] is not None else None
            total_mv_yi = (
                round(total_mv / 1e8, 2)
                if (total_mv is not None and total_mv > 1e6)
                else (round(total_mv, 2) if total_mv is not None else None)
            )
            out.setdefault(sym, []).append(
                (
                    td,
                    {
                        "pe_ttm": round(float(r[2]), 2) if r[2] is not None else None,
                        "pb": round(float(r[3]), 2) if r[3] is not None else None,
                        "total_mv_yi": total_mv_yi,
                        "is_st": bool(r[6]) if r[6] is not None else False,
                        "turnover_rate": float(r[7]) if r[7] is not None else None,
                    },
                )
            )
        return out

    def get_capital_flows_history_batch(
        self, symbols: list[str], start_date: str | None = None
    ) -> dict[str, list[tuple[str, float, float | None]]]:
        """批量拉取多标的主力资金日度历史（按日期升序，供回测无未来函数计算滚动 5 日净流）。"""
        if not symbols:
            return {}
        with self._lock:
            params: list[Any] = [list(symbols)]
            date_clause = ""
            if start_date:
                date_clause = " AND trade_date >= ?"
                params.append(start_date)
            cur = self.conn.execute(
                f"""
                SELECT symbol, trade_date, main_net, main_net_ratio
                FROM capital_flow_daily
                WHERE symbol IN (SELECT UNNEST(?)){date_clause}
                ORDER BY symbol ASC, trade_date ASC
                """,
                params,
            )
            rows = cur.fetchall()
        out: dict[str, list[tuple[str, float, float | None]]] = {}
        for r in rows:
            out.setdefault(str(r[0]), []).append(
                (str(r[1]), float(r[2]), float(r[3]) if r[3] is not None else None)
            )
        return out

    def get_session_prices(
        self, sessions: list[tuple[str, str]]
    ) -> dict[tuple[str, str], tuple[float, float, float, float | None]]:
        """Fetch exact sessions and their stored adjustment factors, never a substitute date."""
        if not sessions:
            return {}
        symbols, dates = zip(*dict.fromkeys(sessions), strict=True)
        with self._lock:
            rows = self.conn.execute(
                """
                WITH requested AS (
                    SELECT UNNEST(?::VARCHAR[]) AS symbol, UNNEST(?::DATE[]) AS trade_date
                )
                SELECT b.symbol, b.trade_date, b.open, b.high, b.close, b.adj_factor
                FROM daily_bars b JOIN requested r USING (symbol, trade_date)
                """,
                [list(symbols), list(dates)],
            ).fetchall()
        return {
            (str(sym), str(td)): (float(op), float(hi), float(cl), float(factor) if factor else None)
            for sym, td, op, hi, cl, factor in rows
        }

    def get_latest_adj_factors(self, symbols: list[str]) -> dict[str, float]:
        """批量获取每只标的在 daily_bars 中最新交易日的复权因子，用于跨除权日实时区间收益对齐。"""
        if not symbols:
            return {}
        unique_syms = list(dict.fromkeys(symbols))
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT symbol, COALESCE(NULLIF(adj_factor, 0), 1.0) AS latest_factor
                FROM daily_bars
                WHERE symbol IN (SELECT UNNEST(?))
                QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                """,
                [unique_syms],
            ).fetchall()
        return {str(sym): float(fac) for sym, fac in rows if fac and float(fac) > 0}

    def get_qfq_closes_from_date(
        self, symbols: list[str], start_date: str
    ) -> dict[str, list[tuple[str, float]]]:
        """批量拉取指定日期起的前复权收盘序列（按日期升序，用于 AI 研报 T+3/5/10 真实收益回填）。"""
        if not symbols:
            return {}
        with self._lock:
            sym_list = list(symbols)
            cur = self.conn.execute(
                """
                WITH latest_adj AS (
                    SELECT symbol, adj_factor AS latest_factor
                    FROM daily_bars
                    WHERE symbol IN (SELECT UNNEST(?))
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                )
                SELECT
                    b.symbol,
                    b.trade_date,
                    CASE
                        WHEN COALESCE(l.latest_factor, 1.0) > 1e-6
                        THEN b.close * (COALESCE(b.adj_factor, 1.0) / COALESCE(l.latest_factor, 1.0))
                        ELSE b.close
                    END AS qfq_close
                FROM daily_bars b
                LEFT JOIN latest_adj l ON b.symbol = l.symbol
                WHERE b.symbol IN (SELECT UNNEST(?)) AND b.trade_date >= ?
                ORDER BY b.symbol ASC, b.trade_date ASC
                """,
                [sym_list, sym_list, start_date],
            )
            rows = cur.fetchall()
        out: dict[str, list[tuple[str, float]]] = {}
        for r in rows:
            px = float(r[2] or 0.0)
            if px > 0:
                out.setdefault(str(r[0]), []).append((str(r[1]), round(px, 4)))
        return out

    def get_health_dashboard(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """汇总数据湖全部时序表的覆盖度、最新日期与成熟度体检报告（带 20s 缓存）。"""
        now_m = time.monotonic()
        if not force_refresh and self._health_cache is not None and (now_m - self._health_cache[0]) < 20.0:
            return self._health_cache[1]
        table_specs: list[tuple[str, str, str | None, str | None]] = [
            ("daily_bars", "全市场个股日K线", "symbol", "trade_date"),
            ("daily_execution_bars", "回测不复权成交日线", "symbol", "trade_date"),
            ("daily_qfq_verified", "除权连续性校验记录", "symbol", "last_verified"),
            ("index_daily_bars", "核心指数日K线", "symbol", "trade_date"),
            ("daily_valuation_snapshot", "全市场估值横截面", "symbol", "trade_date"),
            ("daily_equity_turnover", "股票成交分项与交易所全天披露", "symbol", "trade_date"),
            ("capital_flow_daily", "个股主力资金流", "symbol", "trade_date"),
            ("sentiment_daily", "情绪周期日度史", None, "trade_date"),
            ("market_breadth_daily", "市场宽度日度史", None, "trade_date"),
            ("etf_share_daily", "宽基ETF官方份额", "symbol", "trade_date"),
            ("macro_market_daily", "宏观ERP与基差史", None, "trade_date"),
            ("global_macro_series", "全球宏观时序序列", "series_id", "obs_date"),
            ("global_economic_calendar", "全球宏观重磅日历", None, "event_time"),
            ("cftc_cot_weekly", "CFTC COT周度持仓", "market_code", "report_date"),
            ("global_rate_path_snapshots", "FedWatch利率路径快照", "central_bank", "snapshot_date"),
            ("auction_ticks", "集合竞价三时点切片", "symbol", "trade_date"),
            ("auction_curve_ticks", "集合竞价10s微结构曲线", "symbol", "trade_date"),
            ("option_daily_stats", "9大股票期权日统计", "underlying", "trade_date"),
            ("cffex_inst_positions", "中金所机构多空单", "product", "trade_date"),
            ("option_lhb_daily", "ETF期权机构龙虎榜", "underlying", "trade_date"),
            ("intraday_sector_timeline", "盘中板块强度分时轨", "sector_name", "trade_date"),
            ("intraday_sentiment_timeline", "盘中情绪微观分时轨", None, "trade_date"),
            ("intraday_focus_bars_1m", "核心梯队1m分时归档", "symbol", "trade_date"),
            ("hot_rank_daily", "全网人气与飙升榜", "symbol", "trade_date"),
            ("stock_gene_snapshot", "全市场涨停股性基因", "symbol", "as_of"),
            ("lhb_seat_history", "全量龙虎榜历史明细", "symbol", "trade_date"),
            ("lhb_seat_trajectories", "席位跨日操作轨迹", "branch_name", "entry_date"),
            ("lhb_seat_profiles_dynamic", "五态席位动态画像", "branch_name", "as_of"),
            ("lhb_seat_cooccurrence", "协同马甲与毒药图谱", "branch_a", "as_of"),
            ("intraday_candidate_features", "盘中反事实候选特征", "symbol", "trade_date"),
            ("policy_observations", "策略事件观察样本", "symbol", "observed_on"),
            ("regime_history_daily", "顺指数大周期历史", None, "trade_date"),
            ("lake_meta", "数据湖元信息与迁移标记", "key", None),
        ]
        tables: list[dict[str, Any]] = []
        cur = self.read_cursor()
        try:
            for tbl, label, entity_col, date_col in table_specs:
                if tbl not in _ALLOWED_LAKE_TABLES:
                    continue
                if date_col is None:
                    row = cur.execute(
                        f"SELECT COUNT(*), COUNT(DISTINCT {entity_col or '*'}), NULL, NULL FROM {tbl}"
                    ).fetchone()
                elif entity_col:
                    row = cur.execute(
                        f"SELECT COUNT(*), COUNT(DISTINCT {entity_col}), MIN({date_col}), MAX({date_col}) FROM {tbl}"
                    ).fetchone()
                else:
                    row = cur.execute(
                        f"SELECT COUNT(*), COUNT(DISTINCT {date_col}), MIN({date_col}), MAX({date_col}) FROM {tbl}"
                    ).fetchone()
                cnt = int(row[0] or 0) if row else 0
                entities = int(row[1] or 0) if row else 0
                min_d = str(row[2]) if (row and row[2] is not None) else None
                max_d = str(row[3]) if (row and row[3] is not None) else None
                status = "healthy" if cnt > 0 else "empty"
                tables.append(
                    {
                        "table": tbl,
                        "label": label,
                        "row_count": cnt,
                        "entity_count": entities,
                        "earliest_date": min_d,
                        "latest_date": max_d,
                        "status": status,
                    }
                )
        finally:
            cur.close()

        hyd = self.get_hydration_stats(min_bars=120)
        total_syms = int(hyd.get("covered_count") or 0)
        mature_syms = int(hyd.get("mature_count") or 0)
        mature_pct = round(mature_syms / total_syms * 100.0, 1) if total_syms > 0 else 0.0

        gaps: list[str] = []
        for t in tables:
            if t["row_count"] == 0:
                gaps.append(f"{t['label']} ({t['table']}) 尚未同步入库")
        if total_syms > 0 and mature_pct < 40.0:
            gaps.append(f"日线成熟池（≥120根K线）覆盖率仅 {mature_pct}%，建议保持后台水合或触发日线同步")

        result = {
            "db_path": str(self._db_path),
            "table_count": len(tables),
            "total_symbols": total_syms,
            "mature_symbols_120d": mature_syms,
            "mature_ratio_pct": mature_pct,
            "tables": tables,
            "gaps": gaps,
        }
        self._health_cache = (time.monotonic(), result)
        return result
