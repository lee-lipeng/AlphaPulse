from __future__ import annotations

import math
from typing import Any

from app.operations.scope import lake_write

_LHB_COLUMNS = [
    "trade_date", "symbol", "name", "reason_type", "side", "rank", "branch_name",
    "buy_amount", "sell_amount", "net_amount", "pct_of_total", "is_3day_list",
]


class MarketDataLakeEvolutionMixin:
    # =========================================================================
    # v4.0 自进化智能体、龙虎榜席位动力学与盘中反事实特征宽表访问接口
    # =========================================================================
    @staticmethod
    def _lhb_coverage_sql(condition: str = "") -> str:
        # 清单逐只记录买卖两侧的实际披露数，能识别漏掉末名、重复名次或整组错位。
        return f"""
            WITH sides AS (
                SELECT trade_date, symbol, side, count(*) AS n,
                       min(rank) = 1 AND max(rank) = count(*) AND count(DISTINCT rank) = count(*) AS contiguous
                FROM lhb_seat_history {condition}
                GROUP BY trade_date, symbol, side
            )
            SELECT trade_date, string_agg(symbol || ':' || side || ':' || n, ',' ORDER BY symbol, side) AS manifest
            FROM sides GROUP BY trade_date HAVING bool_and(contiguous)
        """

    def completed_lhb_dates(self) -> set[str]:
        """单股缓存回灌或缺失任何名次都不能代替全日同步。"""
        with self.read_cursor() as conn:
            rows = conn.execute(
                f"""
                SELECT CAST(c.trade_date AS VARCHAR) FROM ({self._lhb_coverage_sql()}) c
                JOIN lake_meta m ON m.key = 'lhb:complete:' || CAST(c.trade_date AS VARCHAR)
                                AND m.value = c.manifest
                """
            ).fetchall()
        return {row[0] for row in rows}

    @lake_write
    def save_lhb_day(
        self, trade_date: str, rows: list[dict[str, Any]], expected_symbols: set[str], summary_only: set[str],
    ) -> tuple[int, bool]:
        """按证券整组替换，失败标的保留原记录，明细与全日清单在同一事务提交。"""
        params = self._lhb_params(rows)
        if len(params) != len(rows) or expected_symbols & summary_only:
            raise ValueError("龙虎榜明细与上榜名单不符")
        ranks: dict[tuple[str, str], list[int]] = {}
        for row in params:
            if row[0] != trade_date or row[1] not in expected_symbols or not all(map(math.isfinite, row[7:11])):
                raise ValueError("龙虎榜标的、交易日或金额无效")
            ranks.setdefault((row[1], row[4]), []).append(row[5])
        received = {s for s, _ in ranks}
        for symbol in received:
            for side in ("buy", "sell"):
                values = ranks.get((symbol, side), [])
                if not 1 <= len(values) <= 5 or sorted(values) != list(range(1, len(values) + 1)):
                    raise ValueError("龙虎榜缺失买卖侧或名次不连续")
        expected = ",".join(f"{s}:{side}:{len(ranks[s, side])}" for s, side in sorted(ranks))
        key = f"lhb:complete:{trade_date}"
        with self._lock:
            conn = self.conn
            conn.execute("BEGIN TRANSACTION")
            try:
                conn.execute("DELETE FROM lake_meta WHERE key = ?", [key])
                if received or summary_only:
                    conn.execute(
                        "DELETE FROM lhb_seat_history WHERE trade_date = ? AND symbol IN (SELECT unnest(?))",
                        [trade_date, sorted(received | summary_only)],
                    )
                if params:
                    conn.execute(
                        f"INSERT INTO lhb_seat_history ({', '.join(_LHB_COLUMNS)}) "
                        f"SELECT {', '.join('unnest(?)' for _ in _LHB_COLUMNS)}",
                        [list(column) for column in zip(*params, strict=True)],
                    )
                complete = bool(received) and received == expected_symbols
                if complete:
                    actual = conn.execute(self._lhb_coverage_sql("WHERE trade_date = ?"), [trade_date]).fetchone()
                    # 缩水的备源名单不可抹除其他已存证券，也不能据此宣告齐备。
                    complete = bool(actual) and actual[1] == expected
                    if complete:
                        conn.execute("INSERT INTO lake_meta (key, value) VALUES (?, ?)", [key, expected])
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            self._stats_cache = None
        return len(params), complete

    @staticmethod
    def _lhb_params(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            sym = str(r.get("symbol") or "").strip()
            side = str(r.get("side") or "").strip()
            bname = str(r.get("branch_name") or "").strip()
            if not td or not sym or side not in ("buy", "sell") or not bname:
                continue
            params.append(
                (
                    td,
                    sym,
                    str(r.get("name") or ""),
                    str(r.get("reason_type") or ""),
                    side,
                    int(r.get("rank") or 1),
                    bname,
                    float(r.get("buy_amount") or 0.0),
                    float(r.get("sell_amount") or 0.0),
                    float(r.get("net_amount") or 0.0),
                    float(r.get("pct_of_total") or 0.0),
                    bool(r.get("is_3day_list") or False),
                )
            )
        return params

    @lake_write
    def upsert_lhb_seat_history(self, rows: list[dict[str, Any]], *, keep_existing: bool = False) -> int:
        """冷启动只填补尚无任何明细的证券，防止旧缓存重新添加已撤销名次。"""
        params = self._lhb_params(rows)
        with self._lock:
            if keep_existing and params:
                dates = sorted({r[0] for r in params})
                complete = {
                    key.removeprefix("lhb:complete:") for (key,) in self.conn.execute(
                        "SELECT key FROM lake_meta WHERE key LIKE 'lhb:complete:%'"
                    ).fetchall()
                }
                known = set(self.conn.execute(
                    "SELECT DISTINCT CAST(trade_date AS VARCHAR), symbol FROM lhb_seat_history "
                    "WHERE trade_date IN (SELECT CAST(unnest(?) AS DATE))", [dates],
                ).fetchall())
                params = [r for r in params if r[0] not in complete and r[:2] not in known]
            return self._bulk_upsert_tx("lhb_seat_history", _LHB_COLUMNS, params, keep_existing=keep_existing)

    @lake_write
    def upsert_lhb_trajectories(self, rows: list[dict[str, Any]]) -> int:
        """批量写入席位跨日操作轨迹与次日实盘反馈样本。"""
        cols = [
            "entry_date",
            "symbol",
            "branch_name",
            "entry_buy_amount",
            "entry_net_amount",
            "entry_is_t0",
            "entry_boards",
            "entry_board_type",
            "entry_circ_mv_yi",
            "entry_regime",
            "t1_listed",
            "t1_sell_amount",
            "t1_buy_amount",
            "t2_3_sell_amount",
            "t1_open_ret_pct",
            "t1_high_ret_pct",
            "t1_low_ret_pct",
            "t1_close_ret_pct",
            "t1_intraday_fade",
            "t1_sealed_limit_up",
            "t3_close_ret_pct",
            "observed_action",
            "action_confidence",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            ed = str(r.get("entry_date") or "").strip()[:10]
            sym = str(r.get("symbol") or "").strip()
            bname = str(r.get("branch_name") or "").strip()
            if not ed or not sym or not bname:
                continue
            params.append(
                (
                    ed,
                    sym,
                    bname,
                    float(r.get("entry_buy_amount") or 0.0),
                    float(r.get("entry_net_amount") or 0.0),
                    bool(r.get("entry_is_t0") or False),
                    int(r.get("entry_boards") or 0),
                    str(r.get("entry_board_type") or ""),
                    float(r.get("entry_circ_mv_yi") or 0.0),
                    str(r.get("entry_regime") or "ALL"),
                    bool(r.get("t1_listed") or False),
                    float(r.get("t1_sell_amount") or 0.0),
                    float(r.get("t1_buy_amount") or 0.0),
                    float(r.get("t2_3_sell_amount") or 0.0),
                    r.get("t1_open_ret_pct"),
                    r.get("t1_high_ret_pct"),
                    r.get("t1_low_ret_pct"),
                    r.get("t1_close_ret_pct"),
                    r.get("t1_intraday_fade"),
                    bool(r.get("t1_sealed_limit_up") or False),
                    r.get("t3_close_ret_pct"),
                    str(r.get("observed_action") or "UNOBSERVED_CENSORED"),
                    float(r.get("action_confidence") or 1.0),
                )
            )
        return self._bulk_upsert_tx("lhb_seat_trajectories", cols, params)

    @lake_write
    def upsert_lhb_seat_profiles(self, rows: list[dict[str, Any]]) -> int:
        """批量写入动态席位五态概率画像宽表。"""
        cols = [
            "branch_name",
            "as_of",
            "regime_scope",
            "effective_samples",
            "observed_samples",
            "avg_buy_wan",
            "pref_20cm_ratio",
            "pref_cap_mv_yi",
            "p_dump_open",
            "p_sell_on_strength",
            "p_lock_hold",
            "p_add_position",
            "p_intraday_t0",
            "exp_t1_open_pct",
            "exp_t1_high_pct",
            "exp_t1_fade_pct",
            "exp_t1_seal_rate",
            "exp_t3_ret_pct",
            "drift_js_divergence",
            "drift_alert_flag",
            "inferred_archetype",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            bname = str(r.get("branch_name") or "").strip()
            as_of = str(r.get("as_of") or "").strip()[:10]
            if not bname or not as_of:
                continue
            params.append(
                (
                    bname,
                    as_of,
                    str(r.get("regime_scope") or "ALL"),
                    float(r.get("effective_samples") or 0.0),
                    float(r.get("observed_samples") or 0.0),
                    float(r.get("avg_buy_wan") or 0.0),
                    float(r.get("pref_20cm_ratio") or 0.0),
                    float(r.get("pref_cap_mv_yi") or 0.0),
                    float(r.get("p_dump_open") or 0.2),
                    float(r.get("p_sell_on_strength") or 0.2),
                    float(r.get("p_lock_hold") or 0.2),
                    float(r.get("p_add_position") or 0.2),
                    float(r.get("p_intraday_t0") or 0.2),
                    r.get("exp_t1_open_pct"),
                    r.get("exp_t1_high_pct"),
                    r.get("exp_t1_fade_pct"),
                    r.get("exp_t1_seal_rate"),
                    r.get("exp_t3_ret_pct"),
                    float(r.get("drift_js_divergence") or 0.0),
                    bool(r.get("drift_alert_flag") or False),
                    str(r.get("inferred_archetype") or ""),
                )
            )
        return self._bulk_upsert_tx("lhb_seat_profiles_dynamic", cols, params)

    @lake_write
    def upsert_lhb_cooccurrence(self, rows: list[dict[str, Any]]) -> int:
        """批量写入席位协同与博弈图谱边表。"""
        cols = [
            "as_of",
            "branch_a",
            "branch_b",
            "co_buy_count",
            "pmi_score",
            "same_exit_ratio",
            "co_t1_open_avg",
            "co_t1_close_avg",
            "solo_t1_close_avg",
            "synergy_alpha_pct",
            "relation_tag",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            as_of = str(r.get("as_of") or "").strip()[:10]
            ba = str(r.get("branch_a") or "").strip()
            bb = str(r.get("branch_b") or "").strip()
            if not as_of or not ba or not bb or ba == bb:
                continue
            params.append(
                (
                    as_of,
                    ba,
                    bb,
                    int(r.get("co_buy_count") or 0),
                    float(r.get("pmi_score") or 0.0),
                    float(r.get("same_exit_ratio") or 0.0),
                    r.get("co_t1_open_avg"),
                    r.get("co_t1_close_avg"),
                    r.get("solo_t1_close_avg"),
                    r.get("synergy_alpha_pct"),
                    str(r.get("relation_tag") or ""),
                )
            )
        return self._bulk_upsert_tx("lhb_seat_cooccurrence", cols, params)

    @lake_write
    def upsert_intraday_candidate_features(self, rows: list[dict[str, Any]]) -> int:
        """批量落盘盘中准入围 Near-Miss 特征快照（供反事实回放优化）。"""
        cols = [
            "trade_date",
            "strategy_id",
            "symbol",
            "name",
            "theme",
            "regime",
            "gate_score",
            "price",
            "pct_chg",
            "vwap",
            "dist_vwap_pct",
            "above_vwap_ratio",
            "ret_1m",
            "ret_3m",
            "ret_5m",
            "vol_burst_3m",
            "seal_to_amount_pct",
            "seal_to_circ_pct",
            "turnover_rate",
            "circ_mv_yi",
            "lhb_p_dump",
            "lhb_p_lock",
            "base_confidence",
            "was_emitted",
            "open_pct", "auction_ratio", "board_scale",
            "t1_open_ret_pct",
            "t1_high_ret_pct",
            "t1_close_ret_pct",
            "t3_close_ret_pct",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            sid = str(r.get("strategy_id") or "").strip()
            sym = str(r.get("symbol") or "").strip()
            if not td or not sid or not sym:
                continue
            params.append(
                (
                    td,
                    sid,
                    sym,
                    str(r.get("name") or ""),
                    str(r.get("theme") or ""),
                    str(r.get("regime") or "ALL"),
                    float(50.0 if r.get("gate_score") is None else r["gate_score"]),
                    float(r.get("price") or 0.0),
                    float(r.get("pct_chg") or 0.0),
                    float(r.get("vwap") or 0.0),
                    float(r.get("dist_vwap_pct") or 0.0),
                    float(0.5 if r.get("above_vwap_ratio") is None else r["above_vwap_ratio"]),
                    float(r.get("ret_1m") or 0.0),
                    float(r.get("ret_3m") or 0.0),
                    float(r.get("ret_5m") or 0.0),
                    float(1.0 if r.get("vol_burst_3m") is None else r["vol_burst_3m"]),
                    float(r.get("seal_to_amount_pct") or 0.0),
                    float(r.get("seal_to_circ_pct") or 0.0),
                    float(r.get("turnover_rate") or 0.0),
                    float(r.get("circ_mv_yi") or 0.0),
                    r.get("lhb_p_dump"),
                    r.get("lhb_p_lock"),
                    float(50.0 if r.get("base_confidence") is None else r["base_confidence"]),
                    bool(r.get("was_emitted") or False),
                    r.get("open_pct"), r.get("auction_ratio"), r.get("board_scale"),
                    r.get("t1_open_ret_pct"),
                    r.get("t1_high_ret_pct"),
                    r.get("t1_close_ret_pct"),
                    r.get("t3_close_ret_pct"),
                )
            )
        if not params:
            return 0
        # 每日每策略每标的只保留首次触发。候选首次转为正式信号时允许升级，已有收益不回写。
        with self.write_connection() as conn:
            dates = sorted({r[0] for r in params})
            marks = ", ".join("?" for _ in dates)
            existing = conn.execute(
                f"SELECT CAST(trade_date AS VARCHAR), strategy_id, symbol, was_emitted, t1_close_ret_pct "
                f"FROM intraday_candidate_features WHERE trade_date IN ({marks})",
                dates,
            ).fetchall()
            frozen = {r[:3] for r in existing if r[3] or r[4] is not None}
            seen = {r[:3] for r in existing}
            emitted_index = cols.index("was_emitted")
            selected = {}
            for row in params:
                key = row[:3]
                if key in frozen or (key in seen and not row[emitted_index]):
                    continue
                selected[key] = row
                seen.add(key)
                if row[emitted_index]:
                    frozen.add(key)
            return self._bulk_upsert_tx("intraday_candidate_features", cols, list(selected.values()))

    @lake_write
    def upsert_regime_history_daily(self, row: dict[str, Any]) -> int:
        """写入单日顺指数大周期 Regime 识别归档。"""
        td = str(row.get("trade_date") or "").strip()[:10]
        reg = str(row.get("regime") or "").strip()
        if not td or not reg:
            return 0
        cols = [
            "trade_date",
            "regime",
            "confidence",
            "index_trend_score",
            "breadth_score",
            "sentiment_score",
            "volume_ratio_ma5",
            "broken_board_rate",
            "summary",
        ]
        return self._bulk_upsert_tx(
            "regime_history_daily",
            cols,
            [
                (
                    td,
                    reg,
                    row.get("confidence"),
                    row.get("index_trend_score"),
                    row.get("breadth_score"),
                    row.get("sentiment_score"),
                    row.get("volume_ratio_ma5"),
                    row.get("broken_board_rate"),
                    str(row.get("summary") or "")[:240],
                )
            ],
        )

    def get_recent_regime_history(self, limit: int = 30) -> list[dict[str, Any]]:
        """读取近期顺指数周期历史序列。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT trade_date, regime, confidence, index_trend_score, breadth_score,
                       sentiment_score, volume_ratio_ma5, broken_board_rate, summary
                FROM regime_history_daily
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                [max(1, min(int(limit), 240))],
            ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "regime": str(r[1]),
                "confidence": round(r[2], 3) if r[2] is not None else None,
                "index_trend_score": round(r[3], 1) if r[3] is not None else None,
                "breadth_score": round(r[4], 1) if r[4] is not None else None,
                "sentiment_score": round(r[5], 1) if r[5] is not None else None,
                "volume_ratio_ma5": round(r[6], 2) if r[6] is not None else None,
                "broken_board_rate": round(r[7], 1) if r[7] is not None else None,
                "summary": str(r[8] or ""),
            }
            for r in rows
        ]
