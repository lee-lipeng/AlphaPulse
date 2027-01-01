"""龙虎榜席位动力学、跨日操作轨迹、五态次日行为预测与协同图谱引擎（LhbDynamicsEngine · AEE v4.0）。

核心算法设计：
1. **全量历史沉淀与零付费水合**：每日 18:30 全量采集当日全部上榜个股买卖前五至 DuckDB `lhb_seat_history`，
   并支持后台渐进水合近 90 交易日与自动回灌已有 SQLite `lhb_seat_details`；
2. **跨日轨迹配对与 Censoring Bias（未上榜审查偏误）双轨处理**：
   - 仅在 T+1 再次上榜（或 T+1/T+2 出三日榜）时打上可观测 5 态行为标签：
     `DUMP_OPEN`（核按钮/早盘砸盘）、`SELL_ON_STRENGTH`（冲高顺势兑现）、`LOCK_HOLD`（锁仓格局）、
     `ADD_POSITION`（分歧继续加仓）、`INTRADAY_T0`（高频双向做 T）；
   - 对 T+1 未上榜样本标记 `UNOBSERVED_CENSORED`，绝不污染行动转移概率，但 100% 参与全样本次日竞价/冲高/回撤/3日溢价期望统计；
3. **时间指数衰减 + Dirichlet-Multinomial 经验贝叶斯收缩**：
   - 半衰期与先验强度均由 `PolicyRegistry("lhb.seat_dynamics")` 实时控制，样本少时向类别先验平滑收缩，杜绝小样本极端误判；
4. **风格漂移侦测（JS 散度）+ 轻量 PMI 协同/马甲/毒药同车图谱**：
   - 自动识别老游资近期由格局变砸盘、新晋高胜率马甲席位、疑似分仓协同军团与毒药同车风险；
5. **单股多席位博弈聚合与反向联动**：
   - 输出单股次日五态概率向量、协同修正与具名反制剧本，直接反哺复盘观察池、盘中策略置信度与买前风控体检。
"""
from __future__ import annotations

import asyncio
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from app.core.calendar import trading_calendar
from app.core.event_bus import DomainEvent, EventBus
from app.core.policy_registry import LhbSeatDynamicsPolicy, PolicyRegistry
from app.core.symbol import MarketBoard, normalize_symbol
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import LhbBranchLabel, LhbSeatDetail

from .lhb_dynamics_common import ACTION_KEYS as ACTION_KEYS
from .lhb_dynamics_common import ACTION_LABELS as ACTION_LABELS
from .lhb_dynamics_common import CATEGORY_PRIORS as CATEGORY_PRIORS
from .lhb_dynamics_common import OBSERVED_ACTION_TO_KEY as OBSERVED_ACTION_TO_KEY
from .lhb_dynamics_common import _infer_seat_category_prior as _infer_seat_category_prior
from .lhb_dynamics_common import _js_divergence as _js_divergence
from .lhb_dynamics_common import classify_trajectory_action as classify_trajectory_action
from .lhb_dynamics_common import distinct_seat_trades
from .lhb_dynamics_common import infer_seat_archetype as infer_seat_archetype
from .lhb_dynamics_forecast import LhbDynamicsEngineForecastMixin
from .lhb_dynamics_profiles import LhbDynamicsEngineProfilesMixin


class LhbDynamicsEngine(
    LhbDynamicsEngineProfilesMixin,
    LhbDynamicsEngineForecastMixin,
):
    """龙虎榜席位动力学、跨日轨迹五态预测与协同图谱分析引擎。"""

    def __init__(
        self,
        *,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        policy_registry: PolicyRegistry,
        event_bus: EventBus | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._policy = policy_registry
        self._event_bus = event_bus
        self._sync_lock = asyncio.Lock()

    def _get_policy(self, regime: str | None = None) -> LhbSeatDynamicsPolicy:
        model = self._policy.get_policy("lhb.seat_dynamics", regime=regime)
        assert isinstance(model, LhbSeatDynamicsPolicy)
        return model

    async def _load_custom_labels(self) -> list[dict[str, Any]]:
        cached = await self._cache.get("lhb:custom_labels")
        if cached is not None:
            return cached

        async def _fetch() -> list[dict[str, Any]]:
            try:
                async with self._db.read_session() as sess:
                    rows = (await sess.execute(select(LhbBranchLabel))).scalars().all()
                items = [
                    {
                        "branch_keyword": r.branch_keyword,
                        "seat_category": r.seat_category,
                        "seat_label": r.seat_label,
                        "source": r.source,
                    }
                    for r in rows
                ]
                await self._cache.set("lhb:custom_labels", items, ttl_seconds=60.0)
                return items
            except Exception:  # noqa: BLE001
                return []

        return await self._cache.singleflight("lhb:custom_labels:load", _fetch)

    async def backfill_from_sqlite_seats(self) -> int:
        """将 SQLite 中既有 `lhb_seat_details` 零成本回灌至 DuckDB `lhb_seat_history` 作为冷启动种子。"""
        try:
            async with self._db.read_session() as sess:
                rows = (await sess.execute(select(LhbSeatDetail))).scalars().all()
        except Exception:  # noqa: BLE001
            return 0
        if not rows:
            return 0
        payload = [
            {
                "trade_date": str(r.trade_date)[:10],
                "symbol": r.symbol,
                "name": r.name,
                "reason_type": r.explanation,
                "side": r.side,
                "rank": int(r.rank or 1),
                "branch_name": r.branch_name,
                "buy_amount": float(r.buy_amount or 0.0),
                "sell_amount": float(r.sell_amount or 0.0),
                "net_amount": float(r.net_amount or 0.0),
                "pct_of_total": 0.0,
                "is_3day_list": r.is_3day_list,
            }
            for r in rows
        ]
        return await self._lake.run_async(self._lake.upsert_lhb_seat_history, payload, keep_existing=True)

    async def sync_daily_lhb_full(
        self, trade_date_str: str | None = None
    ) -> dict[str, Any]:
        """全量拉取指定交易日龙虎榜全部上榜个股买卖前五至 DuckDB `lhb_seat_history`。"""
        td = (trade_date_str or trading_calendar.latest_completed_trading_day().isoformat())[:10]
        day = date.fromisoformat(td)

        async with self._sync_lock:
            try:
                items, listing_source = await self._router.fetch_lhb_list(day)
            except AllProvidersFailedError:
                return {"trade_date": td, "stocks": 0, "rows": 0, "status": "provider_unavailable"}
            if not items:
                return {"trade_date": td, "stocks": 0, "rows": 0, "status": "empty"}

            summaries = {
                item["symbol"]: item["reason"] for item in items
                if item.get("seat_period", 1) is None
            }
            items = [item for item in items if item["symbol"] not in summaries]
            sem = asyncio.Semaphore(3)
            sources: dict[str, str] = {}

            symbols = [it["symbol"] for it in items]
            bulk = await self._router.fetch_lhb_batch(symbols, day, listing_source)

            async def _fetch_one(it: dict[str, Any]) -> list[dict[str, Any]]:
                detail = bulk.get(it["symbol"])
                source = listing_source
                if not detail:
                    async with sem:
                        await asyncio.sleep(random.uniform(0.06, 0.16))
                        try:
                            detail, source = await self._router.fetch_lhb_details(it["symbol"], day)
                        except AllProvidersFailedError:
                            return []
                out: list[dict[str, Any]] = []
                tot_amt = float(it.get("total_amount") or 0.0)
                for side in ("buy", "sell"):
                    for row in detail.get(side) or []:
                        b_amt = float(row.get("buy_amount") or 0.0)
                        s_amt = float(row.get("sell_amount") or 0.0)
                        pct_tot = round((max(b_amt, s_amt) / tot_amt) * 100.0, 2) if tot_amt > 0 else 0.0
                        out.append(
                            {
                                "trade_date": td,
                                "symbol": it["symbol"],
                                "name": it.get("name") or it["symbol"],
                                "reason_type": str(row.get("explanation") or it.get("reason") or "")[:80],
                                "side": side,
                                "rank": int(row.get("rank") or 1),
                                "branch_name": str(row.get("branch_name") or "").strip(),
                                "buy_amount": b_amt,
                                "sell_amount": s_amt,
                                "net_amount": float(row.get("net_amount") or (b_amt - s_amt)),
                                "pct_of_total": pct_tot,
                                "is_3day_list": bool(row.get("is_3day_list", it.get("is_3day_list", False))),
                            }
                        )
                if {r["side"] for r in out if r["branch_name"]} == {"buy", "sell"}:
                    sources[it["symbol"]] = source
                else:
                    return []
                return out

            batches = await asyncio.gather(*[_fetch_one(it) for it in items])
            flat_rows = [r for sub in batches for r in sub if r.get("branch_name")]
            saved, complete = await self._lake.run_async(
                self._lake.save_lhb_day, td, flat_rows, set(symbols), set(summaries),
            )
            missing = [symbol for symbol in symbols if symbol not in sources]

        return {
            "trade_date": td,
            "stocks": len(sources),
            "expected_stocks": len(items),
            "summary_only": summaries,
            "missing_symbols": missing,
            "listing_source": listing_source,
            "seat_sources": sources,
            "rows": saved,
            "status": "ok" if complete else "partial" if items else "empty",
        }

    async def hydrate_history_batch(self, *, target_days: int = 90, batch_days: int = 3) -> dict[str, Any]:
        """后台静默渐进水合近 N 个交易日全市场龙虎榜买卖明细（防封禁断点续传）。"""
        await self.backfill_from_sqlite_seats()
        today = trading_calendar.latest_completed_trading_day()
        candidate_dates: list[str] = []
        cursor = today
        while len(candidate_dates) < target_days:
            if trading_calendar.is_trading_day(cursor):
                candidate_dates.append(cursor.isoformat())
            cursor -= timedelta(days=1)

        existing = await self._lake.run_async(self._lake.completed_lhb_dates)
        missing_dates = [d for d in candidate_dates if d not in existing][: max(1, min(batch_days, 8))]
        total_rows = 0
        synced_dates: list[str] = []
        for d_str in missing_dates:
            res = await self.sync_daily_lhb_full(d_str)
            total_rows += int(res.get("rows", 0))
            if res.get("status") == "ok":
                synced_dates.append(d_str)

        if synced_dates:
            await self.rebuild_trajectories_and_profiles()

        return {
            "checked_missing": len(missing_dates),
            "synced_dates": synced_dates,
            "incomplete_dates": [d for d in missing_dates if d not in synced_dates],
            "rows_inserted": total_rows,
        }

    # =========================================================================
    # 核心数学计算：跨日轨迹配对 + 贝叶斯五态概率 + JS 风格漂移 + PMI 协同图谱
    # =========================================================================
    async def rebuild_trajectories_and_profiles(
        self, *, lookback_days: int = 120, as_of: str | None = None
    ) -> dict[str, Any]:
        """纯本地 DuckDB 向量化重算全部席位跨日轨迹、动态五态画像与协同图谱，并触发领域事件。"""
        await self.backfill_from_sqlite_seats()
        custom_labels = await self._load_custom_labels()
        policy = self._get_policy("ALL")
        as_of_str = (as_of or trading_calendar.latest_completed_trading_day().isoformat())[:10]

        def _compute_sync() -> dict[str, Any]:
            with self._lake.read_cursor() as conn:
                hist_rows = conn.execute(
                    """
                    SELECT CAST(trade_date AS VARCHAR) AS td, symbol, name, side, branch_name,
                           buy_amount, sell_amount, net_amount, is_3day_list
                    FROM lhb_seat_history
                    ORDER BY trade_date ASC
                    """
                ).fetchall()
                if not hist_rows:
                    return {"trajectories": 0, "profiles": 0, "cooccurrence": 0, "drift_alerts": 0}

                all_dates = sorted({str(r[0]) for r in hist_rows})
                if len(all_dates) > lookback_days:
                    cutoff_date = all_dates[-lookback_days]
                    hist_rows = [r for r in hist_rows if str(r[0]) >= cutoff_date]
                    all_dates = [d for d in all_dates if d >= cutoff_date]

                # 读取全量相关股票的日线与交易日序，计算精确 T+1 / T+3 价格冲击
                symbols = sorted({str(r[1]) for r in hist_rows})
                ph = ", ".join(["?"] * len(symbols))
                bar_rows = conn.execute(
                    f"""
                    SELECT symbol, CAST(trade_date AS VARCHAR) AS td, open, high, low, close, pct_chg,
                           COALESCE(NULLIF(adj_factor, 0), 1.0) AS adj_f
                    FROM daily_bars
                    WHERE symbol IN ({ph}) AND trade_date >= CAST(? AS DATE) - INTERVAL 10 DAY
                    ORDER BY symbol, trade_date ASC
                    """,
                    [*symbols, all_dates[0]],
                ).fetchall()

                # 读取历史 Regime 映射表
                reg_rows = conn.execute(
                    "SELECT CAST(trade_date AS VARCHAR), regime FROM regime_history_daily"
                ).fetchall()
                regime_by_date = {str(r[0]): str(r[1]) for r in reg_rows}

                # 读取估值快照获取流通市值
                mv_rows = conn.execute(
                    f"""
                    SELECT symbol, circ_mv
                    FROM daily_valuation_snapshot
                    WHERE symbol IN ({ph})
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY symbol ORDER BY trade_date DESC) = 1
                    """,
                    symbols,
                ).fetchall()
                mv_yi_map = {str(r[0]): round(float(r[1] or 0.0) / 1e8, 1) for r in mv_rows if r[1]}

            # 构建每个 symbol 的按交易日有序日线索引（携带复权因子防止跨除权日失真）
            bars_by_sym: dict[str, list[tuple[str, float, float, float, float, float, float]]] = defaultdict(list)
            for sym, td, op, hi, lo, cl, pct, adj_f in bar_rows:
                bars_by_sym[str(sym)].append(
                    (
                        str(td),
                        float(op or 0.0),
                        float(hi or 0.0),
                        float(lo or 0.0),
                        float(cl or 0.0),
                        float(pct or 0.0),
                        float(adj_f or 1.0),
                    )
                )
            bar_idx_map: dict[tuple[str, str], int] = {}
            for sym, blist in bars_by_sym.items():
                for idx, item in enumerate(blist):
                    bar_idx_map[(sym, item[0])] = idx

            # 按 (date, symbol) 聚合买卖席位：严格隔离三日榜，避免把三日累计额当成单日 T 日建仓污染 T+1 转移概率
            listed_by_date_sym: set[tuple[str, str]] = set()
            seat_agg: dict[tuple[str, str, str], dict[str, float]] = defaultdict(
                lambda: {"buy": 0.0, "sell": 0.0, "net": 0.0}
            )
            buy_entries: list[tuple[str, str, str, float, float, float]] = []
            trades = distinct_seat_trades(
                (row[3], (row[0], row[1], row[4], row[5], row[6]), row)
                for row in hist_rows if not row[8]
            )
            for td, sym, _nm, _side, bname, b_amt, s_amt, _n_amt, _is3 in trades:
                td_s, sym_s, bn_s = str(td), str(sym), str(bname)
                listed_by_date_sym.add((td_s, sym_s))
                slot = seat_agg[(td_s, sym_s, bn_s)]
                is_multi_inst = any(k in bn_s for k in ("机构专用", "沪股通专用", "深股通专用"))
                if is_multi_inst:
                    slot["buy"] += float(b_amt or 0.0)
                    slot["sell"] += float(s_amt or 0.0)
                else:
                    slot["buy"] = max(slot["buy"], float(b_amt or 0.0))
                    slot["sell"] = max(slot["sell"], float(s_amt or 0.0))
                slot["net"] = slot["buy"] - slot["sell"]

            for (td_s, sym_s, bn_s), agg in seat_agg.items():
                if agg["buy"] >= 3e6 and (agg["net"] > 0 or agg["buy"] >= agg["sell"] * 0.55):
                    buy_entries.append((td_s, sym_s, bn_s, agg["buy"], agg["sell"], agg["net"]))

            # 交易日历序映射（同时兼容无日线时按历史出现日期顺推）
            all_bar_dates = sorted({b[0] for blist in bars_by_sym.values() for b in blist} | set(all_dates))
            date_pos = {d: i for i, d in enumerate(all_bar_dates)}

            trajectories: list[dict[str, Any]] = []
            for td_s, sym_s, bn_s, e_buy, e_sell, e_net in buy_entries:
                d_idx = date_pos.get(td_s)
                if d_idx is None:
                    continue
                t1_date = all_bar_dates[d_idx + 1] if d_idx + 1 < len(all_bar_dates) else None
                t2_date = all_bar_dates[d_idx + 2] if d_idx + 2 < len(all_bar_dates) else None
                t3_date = all_bar_dates[d_idx + 3] if d_idx + 3 < len(all_bar_dates) else None

                t1_listed = bool(t1_date and (t1_date, sym_s) in listed_by_date_sym)
                t1_agg = seat_agg.get((t1_date, sym_s, bn_s), {"buy": 0.0, "sell": 0.0}) if t1_date else {"buy": 0.0, "sell": 0.0}
                t2_sell = seat_agg.get((t2_date, sym_s, bn_s), {"sell": 0.0})["sell"] if t2_date else 0.0
                t3_sell = seat_agg.get((t3_date, sym_s, bn_s), {"sell": 0.0})["sell"] if t3_date else 0.0

                t1_open = t1_high = t1_low = t1_close = t1_fade = t3_close = None
                t1_sealed = False
                b_i = bar_idx_map.get((sym_s, td_s))
                blist = bars_by_sym.get(sym_s) or []
                if b_i is not None and blist[b_i][4] > 0:
                    base_close = blist[b_i][4]
                    base_adj = blist[b_i][6] if blist[b_i][6] > 0 else 1.0
                    if b_i + 1 < len(blist):
                        _, op1, hi1, lo1, cl1, pct1, adj1 = blist[b_i + 1]
                        r1 = (adj1 / base_adj) if (base_adj > 0 and adj1 > 0) else 1.0
                        t1_open = round((op1 * r1 / base_close - 1.0) * 100.0, 2) if op1 > 0 else None
                        t1_high = round((hi1 * r1 / base_close - 1.0) * 100.0, 2) if hi1 > 0 else None
                        t1_low = round((lo1 * r1 / base_close - 1.0) * 100.0, 2) if lo1 > 0 else None
                        t1_close = round((cl1 * r1 / base_close - 1.0) * 100.0, 2) if cl1 > 0 else None
                        t1_fade = round(t1_close - t1_high, 2) if (t1_close is not None and t1_high is not None) else None
                        board = normalize_symbol(sym_s).board
                        lim_th = 19.5 if board in (MarketBoard.CHINEXT, MarketBoard.STAR) else 9.6
                        t1_sealed = pct1 >= lim_th and abs(cl1 - hi1) <= max(0.02, cl1 * 0.002)
                    if b_i + 3 < len(blist):
                        cl3 = blist[b_i + 3][4]
                        adj3 = blist[b_i + 3][6]
                        r3 = (adj3 / base_adj) if (base_adj > 0 and adj3 > 0) else 1.0
                        t3_close = round((cl3 * r3 / base_close - 1.0) * 100.0, 2) if cl3 > 0 else None

                obs_action, act_conf = classify_trajectory_action(
                    entry_buy=e_buy,
                    entry_sell=e_sell,
                    t1_listed=t1_listed,
                    t1_buy=t1_agg["buy"],
                    t1_sell=t1_agg["sell"],
                    t1_open_ret=t1_open,
                    t1_high_ret=t1_high,
                    t1_close_ret=t1_close,
                    t1_fade=t1_fade,
                )
                board = normalize_symbol(sym_s).board
                btype = "20cm" if board in (MarketBoard.CHINEXT, MarketBoard.STAR) else ("30cm" if board == MarketBoard.BSE else "10cm")
                # 基于连续涨停日线回算真实连板高度 entry_boards，区分首板与高位连板席位行为
                entry_boards = 0
                if b_i is not None:
                    lim_pct_b = 19.5 if btype == "20cm" else (29.5 if btype == "30cm" else 9.6)
                    k_idx = b_i
                    while k_idx >= 0 and entry_boards < 15:
                        _, _, hi_k, _, cl_k, pct_k, _ = blist[k_idx]
                        if pct_k >= lim_pct_b and abs(cl_k - hi_k) <= max(0.02, cl_k * 0.002):
                            entry_boards += 1
                            k_idx -= 1
                        else:
                            break
                trajectories.append(
                    {
                        "entry_date": td_s,
                        "symbol": sym_s,
                        "branch_name": bn_s,
                        "entry_buy_amount": round(e_buy, 2),
                        "entry_net_amount": round(e_net, 2),
                        "entry_is_t0": obs_action == "INTRADAY_T0",
                        "entry_boards": entry_boards,
                        "entry_board_type": btype,
                        "entry_circ_mv_yi": mv_yi_map.get(sym_s, 0.0),
                        "entry_regime": regime_by_date.get(td_s, "ALL"),
                        "t1_listed": t1_listed,
                        "t1_sell_amount": round(t1_agg["sell"], 2),
                        "t1_buy_amount": round(t1_agg["buy"], 2),
                        "t2_3_sell_amount": round(t2_sell + t3_sell, 2),
                        "t1_open_ret_pct": t1_open,
                        "t1_high_ret_pct": t1_high,
                        "t1_low_ret_pct": t1_low,
                        "t1_close_ret_pct": t1_close,
                        "t1_intraday_fade": t1_fade,
                        "t1_sealed_limit_up": t1_sealed,
                        "t3_close_ret_pct": t3_close,
                        "observed_action": obs_action,
                        "action_confidence": act_conf,
                    }
                )

            traj_saved = self._lake.upsert_lhb_trajectories(trajectories) if trajectories else 0

            # 2. 按席位与 Regime 聚合计算五态贝叶斯后验概率 + 风格漂移 JS 散度
            profile_context = _SeatProfileContext(
                custom_labels=custom_labels,
                date_pos=date_pos,
                latest_pos=len(all_bar_dates) - 1,
                half_life=max(10.0, float(policy.decay_half_life_days)),
                prior_strength=max(2.0, float(policy.bayes_prior_strength)),
                drift_threshold=float(policy.drift_js_threshold),
                as_of_str=as_of_str,
            )

            by_branch: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for tr in trajectories:
                by_branch[tr["branch_name"]].append(tr)

            profiles_to_save: list[dict[str, Any]] = []
            drift_count = 0

            for bname, items in by_branch.items():
                all_prof = _build_seat_profile(profile_context, bname, items, "ALL")
                if all_prof["drift_alert_flag"]:
                    drift_count += 1
                profiles_to_save.append(all_prof)
                by_reg: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for it in items:
                    reg = str(it.get("entry_regime") or "ALL")
                    if reg != "ALL":
                        by_reg[reg].append(it)
                for reg, reg_items in by_reg.items():
                    if len(reg_items) >= 3:
                        profiles_to_save.append(
                            _build_seat_profile(profile_context, bname, reg_items, reg)
                        )

            prof_saved = self._lake.upsert_lhb_seat_profiles(profiles_to_save) if profiles_to_save else 0

            # 3. 轻量级席位协同与马甲图谱计算（近 60 交易日 PMI + 同步卖出率 + 协同超额收益）
            co_rows = _seat_cooccurrence(
                all_bar_dates, profile_context.latest_pos, trajectories, as_of_str, policy
            )

            co_saved = self._lake.upsert_lhb_cooccurrence(co_rows) if co_rows else 0
            return {
                "as_of": as_of_str,
                "trajectories": traj_saved,
                "profiles": prof_saved,
                "cooccurrence": co_saved,
                "drift_alerts": drift_count,
            }

        summary = await self._lake.run_async(_compute_sync)
        await self._cache.invalidate_prefix("lhb_dynamics:")
        await self._cache.invalidate_prefix("replay:")
        await self._cache.invalidate_prefix("short_term:sentiment_ladder")
        if self._event_bus is not None and summary.get("profiles", 0) > 0:
            await self._event_bus.publish(
                DomainEvent(
                    topic="lhb.trajectories_updated",
                    payload=summary,
                    source="lhb_dynamics",
                )
            )
        return summary


@dataclass(frozen=True, slots=True)
class _SeatProfileContext:
    custom_labels: list[dict[str, Any]]
    date_pos: dict[str, int]
    latest_pos: int
    half_life: float
    prior_strength: float
    drift_threshold: float
    as_of_str: str


def _build_seat_profile(
    context: _SeatProfileContext,
    bname: str,
    items: list[dict[str, Any]],
    scope: str,
) -> dict[str, Any]:
    cat = _infer_seat_category_prior(bname, context.custom_labels)
    prior = CATEGORY_PRIORS.get(cat, CATEGORY_PRIORS["normal_branch"])
    counts = {k: 0.0 for k in ACTION_KEYS}
    short_counts = {k: 0.0 for k in ACTION_KEYS}
    short_obs = 0.0
    eff_n = 0.0
    obs_n = 0.0

    w_buy = w_20cm = w_mv = mv_w_sum = 0.0
    open_acc = high_acc = fade_acc = seal_acc = t3_acc = 0.0
    open_w = high_w = fade_w = seal_w = t3_w = 0.0

    for it in items:
        pos = context.date_pos.get(it["entry_date"], context.latest_pos)
        age = max(0, context.latest_pos - pos)
        w = math.exp(-math.log(2.0) * age / context.half_life)
        eff_n += w
        w_buy += w * (float(it["entry_buy_amount"]) / 1e4)
        if it["entry_board_type"] == "20cm":
            w_20cm += w
        if float(it["entry_circ_mv_yi"] or 0.0) > 0:
            w_mv += w * float(it["entry_circ_mv_yi"])
            mv_w_sum += w

        act_key = OBSERVED_ACTION_TO_KEY.get(it["observed_action"])
        if act_key is not None:
            aw = w * float(it["action_confidence"] or 1.0)
            counts[act_key] += aw
            obs_n += aw
            if age <= 15:
                short_counts[act_key] += float(it["action_confidence"] or 1.0)
                short_obs += float(it["action_confidence"] or 1.0)

        if it["t1_open_ret_pct"] is not None:
            open_acc += w * float(it["t1_open_ret_pct"])
            open_w += w
        if it["t1_high_ret_pct"] is not None:
            high_acc += w * float(it["t1_high_ret_pct"])
            high_w += w
        if it["t1_intraday_fade"] is not None:
            fade_acc += w * float(it["t1_intraday_fade"])
            fade_w += w
        if it["t1_close_ret_pct"] is not None:
            seal_acc += w * (100.0 if it["t1_sealed_limit_up"] else 0.0)
            seal_w += w
        if it["t3_close_ret_pct"] is not None:
            t3_acc += w * float(it["t3_close_ret_pct"])
            t3_w += w

    denom = obs_n + context.prior_strength
    probs = {
        k: round((counts[k] + context.prior_strength * prior[i]) / denom, 4)
        for i, k in enumerate(ACTION_KEYS)
    }
    # 归一化补偿浮点尾差
    p_sum = sum(probs.values()) or 1.0
    probs = {k: round(v / p_sum, 4) for k, v in probs.items()}

    js_div = 0.0
    drift_flag = False
    if scope == "ALL" and short_obs >= 3.5 and obs_n >= 6.0:
        p_short = [
            (short_counts[k] + 0.5 * prior[i]) / (short_obs + 0.5)
            for i, k in enumerate(ACTION_KEYS)
        ]
        p_long = [probs[k] for k in ACTION_KEYS]
        js_div = _js_divergence(p_short, p_long)
        drift_flag = js_div >= context.drift_threshold

    exp_open = round(open_acc / open_w, 2) if open_w > 0 else None
    return {
        "branch_name": bname,
        "as_of": context.as_of_str,
        "regime_scope": scope,
        "effective_samples": round(eff_n, 2),
        "observed_samples": round(obs_n, 2),
        "avg_buy_wan": round(w_buy / max(eff_n, 1e-6), 1),
        "pref_20cm_ratio": round(w_20cm / max(eff_n, 1e-6) * 100.0, 1),
        "pref_cap_mv_yi": round(w_mv / mv_w_sum, 1) if mv_w_sum > 0 else 0.0,
        "p_dump_open": probs["dump_open"],
        "p_sell_on_strength": probs["sell_on_strength"],
        "p_lock_hold": probs["lock_hold"],
        "p_add_position": probs["add_position"],
        "p_intraday_t0": probs["intraday_t0"],
        "exp_t1_open_pct": exp_open,
        "exp_t1_high_pct": round(high_acc / high_w, 2) if high_w > 0 else None,
        "exp_t1_fade_pct": round(fade_acc / fade_w, 2) if fade_w > 0 else None,
        "exp_t1_seal_rate": round(seal_acc / seal_w, 1) if seal_w > 0 else None,
        "exp_t3_ret_pct": round(t3_acc / t3_w, 2) if t3_w > 0 else None,
        "drift_js_divergence": js_div,
        "drift_alert_flag": drift_flag,
        "inferred_archetype": infer_seat_archetype(probs, exp_open),
    }


def _seat_cooccurrence(
    all_bar_dates, latest_pos, trajectories: list[dict[str, Any]], as_of_str, policy
):
    recent_cut = all_bar_dates[max(0, latest_pos - 60)] if all_bar_dates else "2000-01-01"
    recent_trajs = [t for t in trajectories if t["entry_date"] >= recent_cut]
    event_seats: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    branch_events: dict[str, int] = defaultdict(int)
    branch_solo_rets: dict[str, list[float]] = defaultdict(list)

    for tr in recent_trajs:
        event_seats[(tr["entry_date"], tr["symbol"])].append(tr)
        branch_events[tr["branch_name"]] += 1
        if tr["t1_close_ret_pct"] is not None:
            branch_solo_rets[tr["branch_name"]].append(float(tr["t1_close_ret_pct"]))

    total_events = max(1, len(event_seats))
    pair_stats: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"cnt": 0, "same_exit": 0, "t1_listed_cnt": 0, "opens": [], "closes": []}
    )
    for _ev_key, ev_list in event_seats.items():
        if len(ev_list) < 2:
            continue
        ordered = sorted(ev_list, key=lambda x: x["branch_name"])
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                a, b = ordered[i], ordered[j]
                pk = (a["branch_name"], b["branch_name"])
                st = pair_stats[pk]
                st["cnt"] += 1
                if a["t1_listed"] and b["t1_listed"]:
                    st["t1_listed_cnt"] += 1
                    a_sold = a["observed_action"] in ("DUMP_OPEN", "SELL_ON_STRENGTH")
                    b_sold = b["observed_action"] in ("DUMP_OPEN", "SELL_ON_STRENGTH")
                    if a_sold and b_sold:
                        st["same_exit"] += 1
                if a["t1_open_ret_pct"] is not None:
                    st["opens"].append(float(a["t1_open_ret_pct"]))
                if a["t1_close_ret_pct"] is not None:
                    st["closes"].append(float(a["t1_close_ret_pct"]))

    co_rows: list[dict[str, Any]] = []
    for (ba, bb), st in pair_stats.items():
        cnt = int(st["cnt"])
        if cnt < 2:
            continue
        pa = branch_events[ba] / total_events
        pb = branch_events[bb] / total_events
        pab = cnt / total_events
        pmi = round(math.log2(max(1e-9, pab) / max(1e-9, pa * pb)), 3)
        same_exit = (
            round(st["same_exit"] / max(1, st["t1_listed_cnt"]), 3)
            if st["t1_listed_cnt"] > 0
            else 0.0
        )
        co_open = round(sum(st["opens"]) / len(st["opens"]), 2) if st["opens"] else None
        co_close = round(sum(st["closes"]) / len(st["closes"]), 2) if st["closes"] else None

        solo_pool = branch_solo_rets[ba] + branch_solo_rets[bb]
        solo_avg = round(sum(solo_pool) / len(solo_pool), 2) if solo_pool else None
        syn_alpha = (
            round(co_close - solo_avg, 2)
            if (co_close is not None and solo_avg is not None)
            else None
        )

        rel_tag = "normal_co"
        if (
            cnt >= 3
            and pmi >= policy.alliance_pmi_min
            and same_exit >= policy.alliance_same_exit_min
        ):
            rel_tag = "suspected_alliance"
        elif syn_alpha is not None and syn_alpha <= policy.toxic_synergy_alpha_max:
            rel_tag = "toxic_pair"
        elif syn_alpha is not None and syn_alpha >= 2.2 and (co_close or 0.0) > 1.0:
            rel_tag = "golden_synergy"

        if rel_tag != "normal_co" or cnt >= 3:
            co_rows.append(
                {
                    "as_of": as_of_str,
                    "branch_a": ba,
                    "branch_b": bb,
                    "co_buy_count": cnt,
                    "pmi_score": pmi,
                    "same_exit_ratio": same_exit,
                    "co_t1_open_avg": co_open,
                    "co_t1_close_avg": co_close,
                    "solo_t1_close_avg": solo_avg,
                    "synergy_alpha_pct": syn_alpha,
                    "relation_tag": rel_tag,
                }
            )
    return co_rows
