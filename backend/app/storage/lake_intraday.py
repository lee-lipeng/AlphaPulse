from __future__ import annotations

import math
from typing import Any

from app.operations.scope import lake_write


class MarketDataLakeIntradayMixin:
    # =========================================================================
    # 短线情绪周期与盘中联动分时升级：时序落湖与极速查询接口
    # =========================================================================
    @lake_write
    def upsert_intraday_sector_timeline(self, rows: list[dict[str, Any]]) -> int:
        """批量写入盘中板块强弱与资金流分时轨迹点。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "tick_time",
            "sector_name",
            "sector_type",
            "avg_pct",
            "ret_3m",
            "main_net_inflow",
            "amount_share_pct",
            "limit_up_count",
            "broken_count",
            "up_ratio",
            "leader_symbol",
            "leader_name",
            "leader_pct",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            tt = str(r.get("tick_time") or "").strip()[:8]
            sname = str(r.get("sector_name") or "").strip()
            if not td or not tt or not sname:
                continue
            params.append(
                (
                    td,
                    tt,
                    sname,
                    str(r.get("sector_type") or "concept"),
                    float(r.get("avg_pct") or 0.0),
                    float(r.get("ret_3m") or 0.0),
                    float(r.get("main_net_inflow") or 0.0),
                    float(r.get("amount_share_pct") or 0.0),
                    int(r.get("limit_up_count") or 0),
                    int(r.get("broken_count") or 0),
                    float(r["up_ratio"]) if r.get("up_ratio") is not None else None,
                    str(r.get("leader_symbol") or ""),
                    str(r.get("leader_name") or ""),
                    float(r.get("leader_pct") or 0.0),
                )
            )
        return self._bulk_upsert_tx("intraday_sector_timeline", cols, params)

    def get_intraday_sector_timeline(
        self,
        trade_date: str,
        sector_names: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """读取指定交易日全天板块分时强弱与资金流轨迹（按时间升序）。"""
        td = str(trade_date or "").strip()[:10]
        if not td:
            return []
        with self._lock:
            if sector_names:
                clean = [s.strip() for s in sector_names if s and s.strip()]
                if not clean:
                    return []
                ph = ", ".join(["?"] * len(clean))
                rows = self.conn.execute(
                    f"""
                    SELECT trade_date, tick_time, sector_name, sector_type, avg_pct, ret_3m,
                           main_net_inflow, amount_share_pct, limit_up_count, broken_count,
                           up_ratio, leader_symbol, leader_name, leader_pct
                    FROM intraday_sector_timeline
                    WHERE trade_date = ? AND sector_name IN ({ph})
                    ORDER BY tick_time ASC, sector_name ASC
                    """,
                    [td, *clean],
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT trade_date, tick_time, sector_name, sector_type, avg_pct, ret_3m,
                           main_net_inflow, amount_share_pct, limit_up_count, broken_count,
                           up_ratio, leader_symbol, leader_name, leader_pct
                    FROM intraday_sector_timeline
                    WHERE trade_date = ?
                    ORDER BY tick_time ASC, sector_name ASC
                    """,
                    [td],
                ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "tick_time": str(r[1]),
                "sector_name": str(r[2]),
                "sector_type": str(r[3] or "concept"),
                "avg_pct": round(float(r[4] or 0.0), 2),
                "ret_3m": round(float(r[5] or 0.0), 2),
                "main_net_inflow": round(float(r[6] or 0.0), 2),
                "amount_share_pct": round(float(r[7] or 0.0), 2),
                "limit_up_count": int(r[8] or 0),
                "broken_count": int(r[9] or 0),
                "up_ratio": round(float(r[10]), 1) if r[10] is not None else None,
                "leader_symbol": str(r[11] or ""),
                "leader_name": str(r[12] or ""),
                "leader_pct": round(float(r[13] or 0.0), 2),
            }
            for r in rows
        ]

    @lake_write
    def upsert_intraday_sentiment_timeline(self, rows: list[dict[str, Any]]) -> int:
        """批量写入盘中情绪微观分时曲线切片。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "tick_time",
            "score",
            "stage",
            "limit_up_count",
            "broken_count",
            "limit_down_count",
            "broken_rate",
            "up_ratio",
            "median_pct",
            "prev_zt_premium",
            "big_drawdown_count",
            "yellow_white_diff",
            "total_amount_yi",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            tt = str(r.get("tick_time") or "").strip()[:8]
            if not td or not tt:
                continue
            params.append(
                (
                    td,
                    tt,
                    float(r.get("score") or 0.0),
                    str(r.get("stage") or ""),
                    int(r.get("limit_up_count") or 0),
                    int(r.get("broken_count") or 0),
                    int(r.get("limit_down_count") or 0),
                    float(r.get("broken_rate") or 0.0),
                    float(r.get("up_ratio") or 0.0),
                    float(r.get("median_pct") or 0.0),
                    float(r.get("prev_zt_premium") or 0.0),
                    int(r.get("big_drawdown_count") or 0),
                    float(r.get("yellow_white_diff") or 0.0),
                    float(r.get("total_amount_yi") or 0.0),
                )
            )
        return self._bulk_upsert_tx("intraday_sentiment_timeline", cols, params)

    def get_intraday_sentiment_timeline(self, trade_date: str) -> list[dict[str, Any]]:
        """查询指定交易日盘中情绪微观分时曲线（按时间升序）。"""
        td = str(trade_date or "").strip()[:10]
        if not td:
            return []
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT trade_date, tick_time, score, stage, limit_up_count, broken_count,
                       limit_down_count, broken_rate, up_ratio, median_pct, prev_zt_premium,
                       big_drawdown_count, yellow_white_diff, total_amount_yi
                FROM intraday_sentiment_timeline
                WHERE trade_date = ?
                ORDER BY tick_time ASC
                """,
                [td],
            ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "tick_time": str(r[1]),
                "score": round(float(r[2] or 0.0), 1),
                "stage": str(r[3] or ""),
                "limit_up_count": int(r[4] or 0),
                "broken_count": int(r[5] or 0),
                "limit_down_count": int(r[6] or 0),
                "broken_rate": round(float(r[7] or 0.0), 1),
                "up_ratio": round(float(r[8] or 0.0), 1),
                "median_pct": round(float(r[9] or 0.0), 2),
                "prev_zt_premium": round(float(r[10] or 0.0), 2),
                "big_drawdown_count": int(r[11] or 0),
                "yellow_white_diff": round(float(r[12] or 0.0), 2),
                "total_amount_yi": round(float(r[13] or 0.0), 1),
            }
            for r in rows
        ]

    @lake_write
    def upsert_intraday_focus_bars(self, rows: list[dict[str, Any]]) -> int:
        """批量归档当日核心梯队/龙头/中军/异动股 1m 分时数据（供盘后卡位共振回放）。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "symbol",
            "hhmm",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "amount",
            "vwap",
            "pct_chg",
            "prev_close",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            sym = str(r.get("symbol") or "").strip()
            hhmm = str(r.get("hhmm") or "").strip()[:5]
            c = float(r.get("close") or 0.0)
            if not td or not sym or not hhmm or c <= 0:
                continue
            v_raw = r.get("vwap")
            vwap_v = float(v_raw) if (v_raw is not None and math.isfinite(float(v_raw))) else None
            params.append(
                (
                    td,
                    sym,
                    hhmm,
                    float(r.get("open") or c),
                    float(r.get("high") or c),
                    float(r.get("low") or c),
                    c,
                    float(r.get("volume") or 0.0),
                    float(r.get("amount") or 0.0),
                    vwap_v,
                    float(r.get("pct_chg") or 0.0),
                    float(r["prev_close"]) if r.get("prev_close") else None,
                )
            )
        return self._bulk_upsert_tx("intraday_focus_bars_1m", cols, params)

    def list_unfinished_focus_symbols(self, trade_date: str, limit: int) -> list[str]:
        """找回盘中入选但收盘时已退出热门池的标的，以免历史回放停留在半日。"""
        with self.read_cursor() as conn:
            rows = conn.execute(
                """
                SELECT symbol FROM intraday_focus_bars_1m
                WHERE trade_date = ?
                GROUP BY symbol HAVING max(hhmm) < '15:00'
                ORDER BY symbol LIMIT ?
                """,
                [trade_date, limit],
            ).fetchall()
        return [row[0] for row in rows]

    def get_intraday_focus_bars(
        self, trade_date: str, symbols: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        """批量读取指定交易日一组标的已归档的 1m 分时序列。"""
        td = str(trade_date or "").strip()[:10]
        clean = [s.strip() for s in symbols if s and s.strip()]
        if not td or not clean:
            return {}
        ph = ", ".join(["?"] * len(clean))
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT symbol, hhmm, open, high, low, close, volume, amount, vwap, pct_chg, prev_close
                FROM intraday_focus_bars_1m
                WHERE trade_date = ? AND symbol IN ({ph})
                ORDER BY symbol ASC, hhmm ASC
                """,
                [td, *clean],
            ).fetchall()
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(str(r[0]), []).append(
                {
                    "time": f"{td} {r[1]}",
                    "hhmm": str(r[1]),
                    "open": round(float(r[2] or 0.0), 4),
                    "high": round(float(r[3] or 0.0), 4),
                    "low": round(float(r[4] or 0.0), 4),
                    "close": round(float(r[5] or 0.0), 4),
                    "volume": round(float(r[6] or 0.0), 2),
                    "amount": round(float(r[7] or 0.0), 2),
                    "vwap": round(float(r[8]), 4) if r[8] is not None else None,
                    "pct_chg": round(float(r[9] or 0.0), 2),
                    "prev_close": float(r[10]) if r[10] else None,
                }
            )
        return out

    def list_focus_bar_dates(self, limit: int = 30) -> list[str]:
        """列出数据湖中已归档核心 1m 分时或板块分时的交易日列表（降序）。"""
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT DISTINCT d FROM (
                    SELECT trade_date AS d FROM intraday_focus_bars_1m
                    UNION
                    SELECT trade_date AS d FROM intraday_sector_timeline
                ) ORDER BY d DESC LIMIT ?
                """,
                [int(limit)],
            ).fetchall()
        return [str(r[0]) for r in rows if r and r[0] is not None]

    @lake_write
    def upsert_hot_rank_daily(self, rows: list[dict[str, Any]]) -> int:
        """批量写入全网个股人气榜与排名跃升快照。"""
        if not rows:
            return 0
        cols = [
            "trade_date",
            "symbol",
            "name",
            "rank",
            "prev_rank",
            "rank_change",
            "price",
            "pct_chg",
            "source",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            td = str(r.get("trade_date") or "").strip()[:10]
            sym = str(r.get("symbol") or "").strip()
            rk = int(r.get("rank") or 0)
            if not td or not sym or rk <= 0:
                continue
            prev_r = r.get("prev_rank")
            params.append(
                (
                    td,
                    sym,
                    str(r.get("name") or sym),
                    rk,
                    int(prev_r) if prev_r is not None else None,
                    int(r.get("rank_change") or 0),
                    float(r.get("price") or 0.0),
                    float(r.get("pct_chg") or 0.0),
                    str(r.get("source") or "eastmoney"),
                )
            )
        return self._bulk_upsert_tx("hot_rank_daily", cols, params)

    def get_hot_rank_daily(self, trade_date: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """读取指定交易日（默认最新有效日）全网人气榜快照。"""
        with self._lock:
            td = str(trade_date or "").strip()[:10]
            if not td:
                row = self.conn.execute("SELECT MAX(trade_date) FROM hot_rank_daily").fetchone()
                td = str(row[0]) if (row and row[0] is not None) else ""
            if not td:
                return []
            rows = self.conn.execute(
                """
                SELECT trade_date, symbol, name, rank, prev_rank, rank_change, price, pct_chg, source
                FROM hot_rank_daily
                WHERE trade_date = ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                [td, int(limit)],
            ).fetchall()
        return [
            {
                "trade_date": str(r[0]),
                "symbol": str(r[1]),
                "name": str(r[2] or r[1]),
                "rank": int(r[3]),
                "prev_rank": int(r[4]) if r[4] is not None else None,
                "rank_change": int(r[5] or 0),
                "price": round(float(r[6] or 0.0), 2),
                "pct_chg": round(float(r[7] or 0.0), 2),
                "source": str(r[8] or "eastmoney"),
            }
            for r in rows
        ]

    @lake_write
    def upsert_stock_gene_snapshot(self, rows: list[dict[str, Any]]) -> int:
        """批量写入全市场历史涨停股性基因宽表。"""
        if not rows:
            return 0
        cols = [
            "symbol",
            "as_of",
            "lu_count_60d",
            "lu_count_180d",
            "max_streak_180d",
            "rebound_win_rate",
            "avg_t1_premium",
            "gene_score",
            "gene_tag",
        ]
        params: list[tuple[Any, ...]] = []
        for r in rows:
            sym = str(r.get("symbol") or "").strip()
            as_of = str(r.get("as_of") or "").strip()[:10]
            if not sym or not as_of:
                continue
            params.append(
                (
                    sym,
                    as_of,
                    int(r.get("lu_count_60d") or 0),
                    int(r.get("lu_count_180d") or 0),
                    int(r.get("max_streak_180d") or 0),
                    float(r.get("rebound_win_rate") or 0.0),
                    float(r.get("avg_t1_premium") or 0.0),
                    float(r.get("gene_score") or 0.0),
                    str(r.get("gene_tag") or ""),
                )
            )
        return self._bulk_upsert_tx("stock_gene_snapshot", cols, params)

    def get_stock_gene_map(self, symbols: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """按标的列表或全量读取历史涨停股性基因映射。"""
        with self._lock:
            if symbols:
                clean = [s.strip() for s in symbols if s and s.strip()]
                if not clean:
                    return {}
                ph = ", ".join(["?"] * len(clean))
                rows = self.conn.execute(
                    f"""
                    SELECT symbol, as_of, lu_count_60d, lu_count_180d, max_streak_180d,
                           rebound_win_rate, avg_t1_premium, gene_score, gene_tag
                    FROM stock_gene_snapshot
                    WHERE symbol IN ({ph})
                    """,
                    clean,
                ).fetchall()
            else:
                rows = self.conn.execute(
                    """
                    SELECT symbol, as_of, lu_count_60d, lu_count_180d, max_streak_180d,
                           rebound_win_rate, avg_t1_premium, gene_score, gene_tag
                    FROM stock_gene_snapshot
                    """
                ).fetchall()
        return {
            str(r[0]): {
                "symbol": str(r[0]),
                "as_of": str(r[1]),
                "lu_count_60d": int(r[2] or 0),
                "lu_count_180d": int(r[3] or 0),
                "max_streak_180d": int(r[4] or 0),
                "rebound_win_rate": round(float(r[5] or 0.0), 1),
                "avg_t1_premium": round(float(r[6] or 0.0), 2),
                "gene_score": round(float(r[7] or 0.0), 1),
                "gene_tag": str(r[8] or ""),
            }
            for r in rows
        }
