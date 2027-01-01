from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import date
from typing import Any

from app.operations.scope import lake_write


def rate_path_panel(
    dates: Iterable[date], fetch: Callable[[date], list[dict[str, Any]]]
) -> dict[str, Any]:
    """自举与落库快照共用交易日选择口径，节假日缺测时回退到可用观测。"""
    available = sorted(set(dates), reverse=True)
    if not available:
        return {"latest_date": None, "date_7d": None, "date_30d": None, "latest": [], "snap_7d": [], "snap_30d": []}
    latest, *prior = available
    week = next((d for d in prior if (latest - d).days >= 6), prior[0] if prior else None)
    month = next((d for d in prior if (latest - d).days >= 25), prior[-1] if prior else None)
    return {
        "latest_date": latest.isoformat(),
        "date_7d": week.isoformat() if week else None,
        "date_30d": month.isoformat() if month else None,
        "latest": fetch(latest),
        "snap_7d": fetch(week) if week else [],
        "snap_30d": fetch(month) if month else [],
    }


def rate_path_from_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """只读场景按湖表主键去重，同一观测日按议息日排序。"""
    grouped: dict[date, dict[str, dict[str, Any]]] = {}
    for row in rows:
        day = date.fromisoformat(row["snapshot_date"])
        grouped.setdefault(day, {})[row["meeting_date"]] = row

    def fetch(day: date) -> list[dict[str, Any]]:
        meetings = grouped[day]
        return [meetings[key] for key in sorted(meetings)]

    return rate_path_panel(grouped, fetch)


class MarketDataLakeMacroMixin:
    @lake_write
    def upsert_auction_ticks(self, rows: list[dict[str, Any]]) -> int:
        """批量幂等写入全市场集合竞价三时点定格切片（0919_trial / 0920_locked / 0925_final, FIX-01）。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r["phase"]),
                str(r.get("tick_time") or ""),
                float(r["price"]),
                float(r["prev_close"]),
                float(r["open_pct"]),
                float(r.get("matched_vol") or 0.0),
                float(r.get("matched_amount") or 0.0),
                float(r.get("bid1_vol") or 0.0),
                float(r.get("ask1_vol") or 0.0),
                float(r.get("unmatched_bid_vol") or 0.0),
                float(r.get("unmatched_ask_vol") or 0.0),
            )
            for r in rows
            if r.get("symbol") and r.get("prev_close", 0) > 0 and r.get("price", 0) > 0
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "auction_ticks",
            [
                "symbol", "trade_date", "phase", "tick_time", "price", "prev_close",
                "open_pct", "matched_vol", "matched_amount", "bid1_vol", "ask1_vol",
                "unmatched_bid_vol", "unmatched_ask_vol",
            ],
            params_list,
        )
        return len(params_list)

    @lake_write
    def upsert_auction_curve_ticks(self, rows: list[dict[str, Any]]) -> int:
        """批量写入 09:15–09:25 集合竞价分秒微结构曲线切片。"""
        if not rows:
            return 0
        params_list = [
            (
                str(r["symbol"]),
                r["trade_date"],
                str(r.get("tick_time") or ""),
                float(r["price"]),
                float(r["prev_close"]),
                float(r["open_pct"]),
                float(r.get("bid1_vol") or 0.0),
                float(r.get("ask1_vol") or 0.0),
                float(r.get("unmatched_bid_vol") or 0.0),
                float(r.get("unmatched_ask_vol") or 0.0),
            )
            for r in rows
            if r.get("symbol") and r.get("prev_close", 0) > 0 and r.get("price", 0) > 0
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "auction_curve_ticks",
            [
                "symbol", "trade_date", "tick_time", "price", "prev_close",
                "open_pct", "bid1_vol", "ask1_vol", "unmatched_bid_vol", "unmatched_ask_vol",
            ],
            params_list,
        )
        return len(params_list)

    def get_auction_curve_ticks(self, symbol: str, trade_date: date) -> list[dict[str, Any]]:
        """读取单只标的指定交易日 09:15–09:25 竞价微结构曲线（按时间升序）。"""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT symbol, trade_date, tick_time, price, prev_close, open_pct,
                       bid1_vol, ask1_vol, unmatched_bid_vol, unmatched_ask_vol
                FROM auction_curve_ticks
                WHERE symbol = ? AND trade_date = ?
                ORDER BY tick_time ASC
                """,
                [symbol, trade_date],
            )
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    def get_auction_ticks(
        self, trade_date: date, phase: str | None = None, *, symbol: str | None = None,
    ) -> dict[str, Any]:
        """读取指定交易日集合竞价切片：传 phase 返回 {symbol: row}，不传返回 {phase: {symbol: row}}。"""
        sql = "SELECT * FROM auction_ticks WHERE trade_date = ?"
        params: list[date | str] = [trade_date]
        if phase is not None:
            sql += " AND phase = ?"
            params.append(phase)
        if symbol is not None:
            sql += " AND symbol = ?"
            params.append(symbol)
        with self._lock:
            cur = self.conn.execute(sql, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()

        if phase is not None:
            out_single: dict[str, dict[str, Any]] = {}
            for row in rows:
                item = dict(zip(cols, row, strict=False))
                item["trade_date"] = str(item["trade_date"])
                out_single[str(item["symbol"])] = item
            return out_single

        out_grouped: dict[str, dict[str, dict[str, Any]]] = {}
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            ph = str(item["phase"])
            out_grouped.setdefault(ph, {})[str(item["symbol"])] = item
        return out_grouped

    @lake_write
    def upsert_macro_market_daily(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入宏观择时日频序列（中债10Y / 沪深300真实滚动PE / ERP，FIX-07）。"""
        if not rows:
            return 0
        params_list = [
            (
                r["trade_date"],
                float(r["cn10y_yield"]) if r.get("cn10y_yield") is not None else None,
                float(r["hs300_pe"]) if r.get("hs300_pe") is not None else None,
                float(r["erp_pct"]) if r.get("erp_pct") is not None else None,
                float(r["margin_balance_yi"]) if r.get("margin_balance_yi") is not None else None,
                float(r["margin_net_buy_yi"]) if r.get("margin_net_buy_yi") is not None else None,
                float(r["hsgt_turnover_yi"]) if r.get("hsgt_turnover_yi") is not None else None,
                float(r["usd_cnh"]) if r.get("usd_cnh") is not None else None,
                float(r["if_basis"]) if r.get("if_basis") is not None else None,
                float(r["ic_basis"]) if r.get("ic_basis") is not None else None,
                float(r["im_basis"]) if r.get("im_basis") is not None else None,
            )
            for r in rows
            if r.get("trade_date") is not None
        ]
        if not params_list:
            return 0
        self._bulk_upsert_tx(
            "macro_market_daily",
            [
                "trade_date", "cn10y_yield", "hs300_pe", "erp_pct",
                "margin_balance_yi", "margin_net_buy_yi", "hsgt_turnover_yi",
                "usd_cnh", "if_basis", "ic_basis", "im_basis",
            ],
            params_list,
        )
        return len(params_list)

    def get_latest_erp_date(self, target: date) -> str:
        """仅 PE、国债收益率和 ERP 均有效的记录才算估值已入库。"""
        with self._lock:
            day = self.conn.execute(
                """
                SELECT MAX(trade_date) FROM macro_market_daily
                WHERE trade_date <= ? AND hs300_pe > 0 AND isfinite(hs300_pe)
                    AND cn10y_yield > 0 AND isfinite(cn10y_yield) AND isfinite(erp_pct)
                """, [target],
            ).fetchone()[0]
        return day.isoformat() if day else ""

    def get_macro_pe_history(self, limit: int = 1300) -> list[dict[str, Any]]:
        """获取按日期升序排列的沪深300真实 PE_TTM 与中债收益率历史序列（FIX-07）。"""
        query = """
            SELECT * FROM (
                SELECT trade_date, cn10y_yield, hs300_pe, erp_pct
                FROM macro_market_daily
                WHERE hs300_pe IS NOT NULL AND hs300_pe > 0
                ORDER BY trade_date DESC
                LIMIT ?
            ) sub
            ORDER BY trade_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [limit])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["trade_date"] = str(item["trade_date"])
            out.append(item)
        return out

    # =========================================================================
    # 全球宏观经济分析模块时序与财经日历读写（Point-in-Time）
    # =========================================================================
    @lake_write
    def upsert_global_macro_series(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入全球宏观通用时序窄表（带 release_date 发布日防前视偏差）。"""
        if not rows:
            return 0
        dedup: dict[tuple[str, date], tuple[Any, ...]] = {}
        for r in rows:
            sid = str(r.get("series_id") or "").strip()
            obs = r.get("obs_date")
            val = r.get("value")
            if not sid or obs is None or val is None:
                continue
            if isinstance(obs, str):
                try:
                    obs = date.fromisoformat(obs[:10])
                except ValueError:
                    continue
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(fval):
                continue
            rel = r.get("release_date")
            if isinstance(rel, str):
                try:
                    rel = date.fromisoformat(rel[:10])
                except ValueError:
                    rel = None
            dedup[(sid, obs)] = (
                sid,
                obs,
                fval,
                rel,
                str(r.get("region") or "GLOBAL")[:16],
                str(r.get("category") or "macro")[:32],
                str(r.get("frequency") or "daily")[:16],
                str(r.get("unit") or "")[:32],
                str(r.get("source") or "")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "global_macro_series",
            [
                "series_id", "obs_date", "value", "release_date",
                "region", "category", "frequency", "unit", "source",
            ],
            list(dedup.values()),
        )

    def get_global_macro_series(self, series_id: str, limit: int = 500) -> list[dict[str, Any]]:
        """按观测日期升序读取单条全球宏观时间序列。"""
        query = """
            SELECT * FROM (
                SELECT series_id, obs_date, value, release_date, region, category, frequency, unit, source
                FROM global_macro_series
                WHERE series_id = ?
                ORDER BY obs_date DESC
                LIMIT ?
            ) sub
            ORDER BY obs_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [series_id, max(1, min(int(limit), 5000))])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["obs_date"] = str(item["obs_date"])[:10]
            item["release_date"] = str(item["release_date"])[:10] if item.get("release_date") else None
            out.append(item)
        return out

    def get_global_macro_series_batch(
        self, series_ids: list[str], limit_per_series: int = 260
    ) -> dict[str, list[dict[str, Any]]]:
        """批量查询多条全球宏观历史序列（单次窗口查询，供量化引擎毫秒级计算）。"""
        clean_ids = [s.strip() for s in series_ids if s and s.strip()]
        if not clean_ids:
            return {}
        placeholders = ", ".join(["?"] * len(clean_ids))
        query = f"""
            WITH ranked AS (
                SELECT
                    series_id, obs_date, value, release_date, region, category, frequency, unit, source,
                    ROW_NUMBER() OVER (PARTITION BY series_id ORDER BY obs_date DESC) AS rn
                FROM global_macro_series
                WHERE series_id IN ({placeholders})
            )
            SELECT series_id, obs_date, value, release_date, region, category, frequency, unit, source
            FROM ranked
            WHERE rn <= ?
            ORDER BY series_id ASC, obs_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [*clean_ids, max(1, min(int(limit_per_series), 2500))])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["obs_date"] = str(item["obs_date"])[:10]
            item["release_date"] = str(item["release_date"])[:10] if item.get("release_date") else None
            grouped.setdefault(str(item["series_id"]), []).append(item)
        return grouped

    def get_global_macro_latest(
        self, series_ids: list[str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """获取每条全球宏观序列的最新观测值与前一期值。"""
        where_clause = ""
        params: list[Any] = []
        if series_ids:
            clean = [s.strip() for s in series_ids if s and s.strip()]
            if not clean:
                return {}
            where_clause = f"WHERE series_id IN ({', '.join(['?'] * len(clean))})"
            params.extend(clean)
        query = f"""
            WITH ranked AS (
                SELECT
                    series_id, obs_date, value, release_date, region, category, frequency, unit, source,
                    ROW_NUMBER() OVER (PARTITION BY series_id ORDER BY obs_date DESC) AS rn
                FROM global_macro_series
                {where_clause}
            )
            SELECT series_id, obs_date, value, release_date, region, category, frequency, unit, source, rn
            FROM ranked
            WHERE rn <= 2
            ORDER BY series_id ASC, rn ASC
        """
        with self._lock:
            cur = self.conn.execute(query, params)
            rows = cur.fetchall()
        out: dict[str, dict[str, Any]] = {}
        for sid, obs, val, rel, reg, cat, freq, unit, src, rn in rows:
            sid_s = str(sid)
            if int(rn) == 1:
                out[sid_s] = {
                    "series_id": sid_s,
                    "obs_date": str(obs)[:10],
                    "value": float(val),
                    "prev_value": None,
                    "prev_date": None,
                    "release_date": str(rel)[:10] if rel else None,
                    "region": str(reg or ""),
                    "category": str(cat or ""),
                    "frequency": str(freq or ""),
                    "unit": str(unit or ""),
                    "source": str(src or ""),
                }
            elif int(rn) == 2 and sid_s in out:
                out[sid_s]["prev_value"] = float(val)
                out[sid_s]["prev_date"] = str(obs)[:10]
        return out

    @lake_write
    def upsert_global_economic_calendar(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入全球重磅宏观财经日历事件。"""
        if not rows:
            return 0
        dedup: dict[str, tuple[Any, ...]] = {}
        for r in rows:
            eid = str(r.get("event_id") or "").strip()
            etime = str(r.get("event_time") or "").strip()
            ename = str(r.get("event_name") or "").strip()
            if not eid or not etime or not ename:
                continue

            def _opt_f(v: Any) -> float | None:
                if v is None or v == "":
                    return None
                try:
                    fv = float(v)
                    return fv if math.isfinite(fv) else None
                except (TypeError, ValueError):
                    return None

            dedup[eid] = (
                eid[:96],
                etime[:32],
                str(r.get("country") or "")[:32],
                ename[:240],
                str(r.get("importance") or "B")[:4],
                _opt_f(r.get("previous")),
                _opt_f(r.get("consensus")),
                _opt_f(r.get("actual")),
                _opt_f(r.get("surprise_z")),
                str(r.get("source") or "")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "global_economic_calendar",
            [
                "event_id", "event_time", "country", "event_name", "importance",
                "previous", "consensus", "actual", "surprise_z", "source",
            ],
            list(dedup.values()),
        )

    def get_global_economic_calendar(
        self,
        *,
        start_iso: str | None = None,
        end_iso: str | None = None,
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        """读取全球重磅宏观事件日历（按时间升序）。"""
        conds: list[str] = []
        params: list[Any] = []
        if start_iso:
            conds.append("event_time >= ?")
            params.append(start_iso)
        if end_iso:
            conds.append("event_time <= ?")
            params.append(end_iso)
        where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""
        query = f"""
            SELECT event_id, event_time, country, event_name, importance,
                   previous, consensus, actual, surprise_z, source
            FROM global_economic_calendar
            {where_sql}
            ORDER BY event_time ASC
            LIMIT ?
        """
        params.append(max(1, min(int(limit), 500)))
        with self._lock:
            cur = self.conn.execute(query, params)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        return [dict(zip(cols, r, strict=False)) for r in rows]

    @lake_write
    def upsert_cftc_cot_weekly(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入 CFTC COT 周度机构持仓（TFF 金融期货 + Disaggregated 商品期货）。"""
        if not rows:
            return 0
        dedup: dict[tuple[str, str, date], tuple[Any, ...]] = {}

        def _opt_f(v: Any) -> float | None:
            if v is None or v == "":
                return None
            try:
                fv = float(v)
                return fv if math.isfinite(fv) else None
            except (TypeError, ValueError):
                return None

        for r in rows:
            rtype = str(r.get("report_type") or "").strip()[:16]
            mcode = str(r.get("market_code") or "").strip()[:24]
            rdate = r.get("report_date")
            if not rtype or not mcode or not rdate:
                continue
            if isinstance(rdate, str):
                try:
                    rdate = date.fromisoformat(rdate[:10])
                except ValueError:
                    continue
            dedup[(rtype, mcode, rdate)] = (
                rtype,
                mcode,
                rdate,
                str(r.get("market_name") or "")[:96],
                str(r.get("asset_class") or "")[:32],
                float(_opt_f(r.get("open_interest")) or 0.0),
                _opt_f(r.get("asset_mgr_net")),
                _opt_f(r.get("lev_funds_net")),
                _opt_f(r.get("dealer_net")),
                _opt_f(r.get("managed_money_net")),
                _opt_f(r.get("net_chg_1w")),
                _opt_f(r.get("cot_pctile_52w")),
                _opt_f(r.get("cot_zscore_156w")),
                str(r.get("source") or "cftc")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "cftc_cot_weekly",
            [
                "report_type", "market_code", "report_date", "market_name", "asset_class",
                "open_interest", "asset_mgr_net", "lev_funds_net", "dealer_net",
                "managed_money_net", "net_chg_1w", "cot_pctile_52w", "cot_zscore_156w", "source",
            ],
            list(dedup.values()),
        )

    def get_cftc_cot_latest(self) -> list[dict[str, Any]]:
        """读取每个追踪期货品种最新一期 CFTC COT 持仓分位与 Z-Score。"""
        query = """
            WITH ranked AS (
                SELECT
                    report_type, market_code, report_date, market_name, asset_class,
                    open_interest, asset_mgr_net, lev_funds_net, dealer_net,
                    managed_money_net, net_chg_1w, cot_pctile_52w, cot_zscore_156w, source,
                    ROW_NUMBER() OVER (PARTITION BY report_type, market_code ORDER BY report_date DESC) AS rn
                FROM cftc_cot_weekly
            )
            SELECT
                report_type, market_code, report_date, market_name, asset_class,
                open_interest, asset_mgr_net, lev_funds_net, dealer_net,
                managed_money_net, net_chg_1w, cot_pctile_52w, cot_zscore_156w, source
            FROM ranked
            WHERE rn = 1
            ORDER BY asset_class ASC, market_code ASC
        """
        with self._lock:
            cur = self.conn.execute(query)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["report_date"] = str(item["report_date"])[:10]
            out.append(item)
        return out

    def get_cftc_cot_history(self, market_code: str, limit: int = 156) -> list[dict[str, Any]]:
        """按日期升序查询单个期货品种近 N 周 CFTC COT 持仓历史。"""
        query = """
            SELECT * FROM (
                SELECT
                    report_type, market_code, report_date, market_name, asset_class,
                    open_interest, asset_mgr_net, lev_funds_net, dealer_net,
                    managed_money_net, net_chg_1w, cot_pctile_52w, cot_zscore_156w, source
                FROM cftc_cot_weekly
                WHERE market_code = ?
                ORDER BY report_date DESC
                LIMIT ?
            ) sub
            ORDER BY report_date ASC
        """
        with self._lock:
            cur = self.conn.execute(query, [market_code.strip(), max(1, min(int(limit), 520))])
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(zip(cols, row, strict=False))
            item["report_date"] = str(item["report_date"])[:10]
            out.append(item)
        return out

    @lake_write
    def upsert_global_rate_path_snapshots(self, rows: list[dict[str, Any]]) -> int:
        """幂等写入央行市场隐含利率路径快照（支持 T-0 / T-7D / T-30D 鹰鸽再定价对比）。"""
        if not rows:
            return 0
        dedup: dict[tuple[date, str, date], tuple[Any, ...]] = {}

        def _opt_f(v: Any) -> float | None:
            if v is None or v == "":
                return None
            try:
                fv = float(v)
                return fv if math.isfinite(fv) else None
            except (TypeError, ValueError):
                return None

        for r in rows:
            sdate = r.get("snapshot_date")
            cb = str(r.get("central_bank") or "FED").strip().upper()[:16]
            mdate = r.get("meeting_date")
            if not sdate or not mdate:
                continue
            if isinstance(sdate, str):
                try:
                    sdate = date.fromisoformat(sdate[:10])
                except ValueError:
                    continue
            if isinstance(mdate, str):
                try:
                    mdate = date.fromisoformat(mdate[:10])
                except ValueError:
                    continue
            dedup[(sdate, cb, mdate)] = (
                sdate,
                cb,
                mdate,
                _opt_f(r.get("current_rate")),
                _opt_f(r.get("implied_rate")),
                _opt_f(r.get("prob_cut_50bp")),
                _opt_f(r.get("prob_cut_25bp")),
                _opt_f(r.get("prob_hold")),
                _opt_f(r.get("prob_hike_25bp")),
                _opt_f(r.get("cum_change_bp")),
                str(r.get("source") or "")[:32],
            )
        if not dedup:
            return 0
        return self._bulk_upsert_tx(
            "global_rate_path_snapshots",
            [
                "snapshot_date", "central_bank", "meeting_date", "current_rate", "implied_rate",
                "prob_cut_50bp", "prob_cut_25bp", "prob_hold", "prob_hike_25bp", "cum_change_bp", "source",
            ],
            list(dedup.values()),
        )

    def get_global_rate_path_snapshots(self, central_bank: str = "FED") -> dict[str, Any]:
        """读取最新一期及 T-7D / T-30D 市场隐含利率路径快照用于再定价分析。"""
        cb = central_bank.strip().upper()
        with self._lock:
            dt_rows = self.conn.execute(
                """
                SELECT DISTINCT snapshot_date
                FROM global_rate_path_snapshots
                WHERE central_bank = ?
                ORDER BY snapshot_date DESC
                LIMIT 60
                """,
                [cb],
            ).fetchall()

            def _fetch(target_dt: date) -> list[dict[str, Any]]:
                cur = self.conn.execute(
                    """
                    SELECT snapshot_date, central_bank, meeting_date, current_rate, implied_rate,
                           prob_cut_50bp, prob_cut_25bp, prob_hold, prob_hike_25bp, cum_change_bp, source
                    FROM global_rate_path_snapshots
                    WHERE central_bank = ? AND snapshot_date = ?
                    ORDER BY meeting_date ASC
                    """,
                    [cb, target_dt],
                )
                cols = [d[0] for d in cur.description] if cur.description else []
                res = []
                for row in cur.fetchall():
                    item = dict(zip(cols, row, strict=False))
                    item["snapshot_date"] = str(item["snapshot_date"])[:10]
                    item["meeting_date"] = str(item["meeting_date"])[:10]
                    res.append(item)
                return res

            return rate_path_panel((row[0] for row in dt_rows), _fetch)

    def get_global_macro_stats(self) -> dict[str, Any]:
        """返回全球宏观数据湖覆盖统计（总行数、指标数、来源分布、COT 与利率路径快照数）。"""
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT series_id), MIN(obs_date), MAX(obs_date) FROM global_macro_series"
            ).fetchone()
            src_rows = self.conn.execute(
                "SELECT source, COUNT(DISTINCT series_id), MAX(obs_date) FROM global_macro_series GROUP BY source"
            ).fetchall()
            cal_cnt = self.conn.execute("SELECT COUNT(*) FROM global_economic_calendar").fetchone()
            cot_row = self.conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT market_code), MAX(report_date) FROM cftc_cot_weekly"
            ).fetchone()
            rp_row = self.conn.execute(
                "SELECT COUNT(DISTINCT snapshot_date), MAX(snapshot_date) FROM global_rate_path_snapshots"
            ).fetchone()
        return {
            "row_count": int(row[0] or 0) if row else 0,
            "series_count": int(row[1] or 0) if row else 0,
            "earliest_date": str(row[2])[:10] if (row and row[2]) else None,
            "latest_date": str(row[3])[:10] if (row and row[3]) else None,
            "calendar_events": int(cal_cnt[0] or 0) if cal_cnt else 0,
            "cot_rows": int(cot_row[0] or 0) if cot_row else 0,
            "cot_markets": int(cot_row[1] or 0) if cot_row else 0,
            "cot_latest_date": str(cot_row[2])[:10] if (cot_row and cot_row[2]) else None,
            "rate_path_snapshots": int(rp_row[0] or 0) if rp_row else 0,
            "rate_path_latest_date": str(rp_row[1])[:10] if (rp_row and rp_row[1]) else None,
            "sources": [
                {"source": str(s or ""), "series_count": int(c or 0), "latest_date": str(d)[:10] if d else None}
                for s, c, d in src_rows
            ],
        }
