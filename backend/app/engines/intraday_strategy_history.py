from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.returns import adjusted_return_pct, positive_price, valid_return
from app.core.symbol import MarketBoard, normalize_symbol, normalize_theme_name
from app.engines.trade_advisor import classify_theme_lifecycle
from app.engines.universe import StockMicroMetrics
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot
from app.storage.evolution_state import intraday_decision
from app.storage.models import (
    IntradaySignalLog,
    PortfolioPosition,
)
from app.strategies.intraday_base import IntradayStrategyContext

from .intraday_strategy_common import STRATEGY_META, _circ_mv_yi


class IntradayStrategyEngineHistoryMixin:
    async def _load_post_market_replay(
        self,
        *,
        td_str: str,
        quote_map: dict[str, QuoteSnapshot],
    ) -> tuple[list[dict[str, Any]], str]:
        """盘后/休市严格只读取当前有效交易日 (td_str) 当天真实触发信号，绝不跨日拉取旧信号造成涨幅失真（UX-04）。"""
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(IntradaySignalLog)
                    .where(IntradaySignalLog.trade_date == td_str)
                    .order_by(IntradaySignalLog.triggered_at.asc(), IntradaySignalLog.id.asc())
                )
            ).scalars().all()

        if not rows:
            return [], td_str

        lake_close_by_sym: dict[str, tuple[float, float]] = {}
        lake_ref = getattr(self, "_lake", None)
        if lake_ref is not None:
            try:
                syms = list({r.symbol for r in rows})
                bars_map = await lake_ref.run_async(
                    lambda: lake_ref.get_daily_bars_batch(syms, limit_per_symbol=5)
                )
                for sym, b_df in bars_map.items():
                    if b_df is None or b_df.is_empty():
                        continue
                    for b_row in b_df.to_dicts():
                        if str(b_row.get("trade_date") or "")[:10] == td_str:
                            lake_close_by_sym[sym] = (
                                float(b_row.get("close") or 0.0),
                                float(b_row.get("pct_chg") or 0.0),
                            )
                            break
            except Exception:  # noqa: BLE001
                pass

        timeline: list[dict[str, Any]] = []
        for r in rows:
            # 过滤旧版未加窗口校验前落库的越窗 STRAT-03 记录，保证回放口径与 09:50–14:00 窗口严格一致
            if (
                r.strategy_id == "strat_03_vwap_pullback"
                and r.triggered_at
                and (r.triggered_at < "09:50:00" or r.triggered_at > "14:00:59")
            ):
                continue
            q = quote_map.get(r.symbol)
            trig_px = float(r.trigger_price or 0.0)
            lake_hit = lake_close_by_sym.get(r.symbol)
            if lake_hit and lake_hit[0] > 0:
                close_px = round(lake_hit[0], 3)
                close_pct = round(lake_hit[1], 2)
            else:
                close_px = round(float(q.price), 3) if (q and q.price > 0) else trig_px
                close_pct = round(float(q.pct_chg), 2) if q else 0.0
            post_pnl = (
                round((close_px - trig_px) / trig_px * 100.0, 2)
                if trig_px > 0 and close_px > 0
                else None
            )
            try:
                reasons = json.loads(r.reasons_json or "[]")
                if not isinstance(reasons, list):
                    reasons = []
            except Exception:  # noqa: BLE001
                reasons = []
            timeline.append(
                {
                    "signal_id": r.signal_id,
                    "strategy_id": r.strategy_id,
                    "strategy_name": r.strategy_name or STRATEGY_META.get(r.strategy_id, {}).get("name", r.strategy_id),
                    "sub_tag": r.sub_tag,
                    "triggered_at": r.triggered_at,
                    "symbol": r.symbol,
                    "name": r.name or (q.name if q else r.symbol),
                    "theme": r.theme,
                    "price": trig_px,
                    "trigger_price": trig_px,
                    "close_price": close_px,
                    "post_trigger_pnl_pct": post_pnl,
                    "pct_chg": close_pct,
                    "vwap": float(r.vwap or trig_px),
                    "dist_vwap_pct": float(r.dist_vwap_pct or 0.0),
                    "ret_3m": 0.0,
                    "vol_burst_3m": 0.0,
                    "turnover_rate": round(float(q.turnover_rate or 0.0), 2) if q else 0.0,
                    "amount_yi": round(float(q.amount or 0.0) / 1e8, 2) if q else 0.0,
                    "confidence_score": float(r.confidence_score or 0.0),
                    "linked_leader": None,
                    "entry_zone": r.entry_zone,
                    "stop_loss_price": r.stop_loss_price,
                    "stop_rule": r.stop_rule,
                    "risk_level": "green",
                    "reasons": reasons,
                }
            )
        return timeline, td_str

    # =========================================================================
    # 独立专用接口支持：持仓做 T / 封单防炸雷达 / 信号历史与 T+1 胜率验证
    # =========================================================================
    async def get_holding_t_signals(self, now: datetime | None = None) -> dict[str, Any]:
        """仅针对本地模拟持仓股计算正 T / 倒 T 降本辅助信号（STRAT-07）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        eff_td = trading_calendar.effective_data_trading_day(dt)
        td_str = eff_td.isoformat()
        held_syms, _, pf_positions = await self._load_held_and_watched_symbols()
        if not pf_positions:
            return {
                "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "positions_count": 0,
                "signals": [],
                "note": "本地模拟持仓账本暂无持仓标的，请先在首页或个股以损定仓面板录入持仓。",
            }

        quotes, _ = await self._router.fetch_spot_quotes(list(held_syms))
        quote_map = {q.symbol: q for q in quotes}
        micro_map = self._universe.get_microstructure_map()
        _, ind_map = await self._universe.get_name_and_industry_maps()
        daily_ctx = await self._lake.run_read_async(
            self._compute_daily_metrics_batch, list(held_syms), eff_td
        )
        red_syms = await self._load_red_risk_symbols()
        gate_status = await self.evaluate_live_gate(now=dt)

        ctx = IntradayStrategyContext(
            td_str, dt, gate_status["mode"], gate_status, quote_map, micro_map, ind_map, {}, daily_ctx, [],
        )
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                positions=pf_positions,
                quote_map=quote_map,
                micro_map=micro_map,
                ind_map=ind_map,
                daily_ctx=daily_ctx,
                red_syms=red_syms,
                gate_mode=gate_status["mode"],
        )
        signals = await self.strategies.run("strat_07_holding_t0", ctx)
        return {
            "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "gate_mode": gate_status["mode"],
            "positions_count": len(pf_positions),
            "signals": signals,
        }

    async def get_seal_radar(
        self, only_watch_and_held: bool = False, now: datetime | None = None
    ) -> dict[str, Any]:
        """获取冲板封单质量优选榜与已涨停封单衰减防炸撤单雷达（STRAT-06）。"""
        ov = await self.get_overview(strategy_id="strat_06_seal_quality", exclude_st=True, now=now)
        held_syms, watched_syms, _ = await self._load_held_and_watched_symbols()
        focus_set = held_syms | watched_syms

        quality_list = ov["signals_by_strategy"]["strat_06_seal_quality"]
        decay_list = ov["seal_decay_radar"]
        if only_watch_and_held:
            quality_list = [x for x in quality_list if x["symbol"] in focus_set]
            decay_list = [x for x in decay_list if x["symbol"] in focus_set]

        return {
            "as_of": ov["as_of"],
            "gate_mode": ov["gate"]["mode"],
            "only_watch_and_held": only_watch_and_held,
            "quality_pool": quality_list,
            "decay_alerts": decay_list,
        }

    async def record_tail_t1_signals(self, now: datetime | None = None) -> dict[str, Any]:
        """每日 14:45 自动持久化尾盘 T+1 先手前 5 只命中信号并回填过往信号 T+1 兑现率（STRAT-05）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not trading_calendar.is_trading_day(dt.date()):
            return {"skipped": True, "reason": "非交易日"}

        if not observing.get():
            await self.backfill_signal_realizations()
        async with self._overview_lock:
            ov = await self._compute_overview_unlocked(
                strategy_id="strat_05_tail_t1", exclude_st=True, now=dt, capture_features=True
            )
            top5 = ov["signals_by_strategy"]["strat_05_tail_t1"][:5]
            saved = await self._persist_signal_logs(ov["trade_date"], top5, context=ov.get("_signal_context"))
        return {"trade_date": ov["trade_date"], "recorded": saved}

    async def _persist_signal_logs(
        self, trade_date_str: str, signals: list[dict[str, Any]], *, context: dict[str, Any] | None = None
    ) -> int:
        if not signals:
            return 0
        # 尾盘任务和分钟采样可能同时命中，只写入首次触发的记录。
        unique = {}
        for signal in signals:
            unique.setdefault(signal["signal_id"], signal)
        count = 0
        async with self._signal_write_lock, self._db.session() as sess:
            existing = set((await sess.scalars(
                select(IntradaySignalLog.signal_id).where(IntradaySignalLog.signal_id.in_(list(unique)))
            )).all())
            for sid_key, sig in unique.items():
                if sid_key not in existing:
                    row = IntradaySignalLog(
                        signal_id=sid_key,
                        trade_date=trade_date_str,
                        strategy_id=sig["strategy_id"],
                        strategy_name=sig["strategy_name"],
                        sub_tag=sig["sub_tag"],
                        triggered_at=sig["triggered_at"],
                        symbol=sig["symbol"],
                        name=sig["name"],
                        theme=sig["theme"],
                        trigger_price=float(sig.get("trigger_price") or sig["price"]),
                        vwap=float(sig["vwap"]),
                        dist_vwap_pct=float(sig["dist_vwap_pct"]),
                        confidence_score=float(sig["confidence_score"]),
                        entry_zone=sig["entry_zone"],
                        stop_loss_price=sig.get("stop_loss_price"),
                        stop_rule=sig["stop_rule"],
                        reasons_json=json.dumps(sig.get("reasons") or [], ensure_ascii=False),
                        updated_at=datetime.now(UTC),
                    )
                    sess.add(row)
                    forecast = sig.get("lhb_next_day_forecast") or {}
                    sess.add(intraday_decision(row, {
                        **(context or {}),
                        "lhb_p_dump": forecast.get("sell_pressure_prob"),
                        "lhb_p_lock": forecast.get("hold_support_prob"),
                    }))
                    count += 1
        return count

    async def backfill_signal_realizations(self) -> int:
        """回填真实次一交易日已收盘的信号收益；严禁在持有 SQLite 连接期间等待 DuckDB 查询。"""
        lock = getattr(self, "_backfill_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._backfill_lock = lock
        async with lock:
            completed = trading_calendar.latest_completed_trading_day()
            async with self._db.read_session() as sess:
                pending = (
                    await sess.execute(
                        select(IntradaySignalLog).where(
                            IntradaySignalLog.t1_calculation_version < 1,
                            IntradaySignalLog.trade_date < completed.isoformat(),
                        )
                    )
                ).scalars().all()

            due: list[tuple[int, str, str, float, str]] = []
            sessions: list[tuple[str, str]] = []
            for row in pending:
                try:
                    session = date.fromisoformat(row.trade_date) + timedelta(days=1)
                except ValueError:
                    continue
                for _ in range(30):
                    if trading_calendar.is_trading_day(session):
                        break
                    session += timedelta(days=1)
                else:
                    continue
                if session > completed or not positive_price(row.trigger_price):
                    continue
                target = session.isoformat()
                due.append((row.id, row.symbol, row.trade_date, float(row.trigger_price), target))
                sessions.extend(((row.symbol, row.trade_date), (row.symbol, target)))

            if not due:
                return 0

            # 在释放数据库会话后再执行 DuckDB 批量行情读取，避免慢分析队列拖垮 SQLite 连接池
            bars = await self._lake.run_async(self._lake.get_session_prices, sessions)
            updates: dict[int, tuple[float | None, float | None, float]] = {}
            for row_id, sym, td_s, trig_px, target in due:
                signal_bar = bars.get((sym, td_s))
                next_bar = bars.get((sym, target))
                if signal_bar is None or next_bar is None:
                    continue
                t1_o, t1_h, t1_c = (
                    adjusted_return_pct(trig_px, signal_bar[3], px, next_bar[3]) for px in next_bar[:3]
                )
                if t1_c is not None:
                    updates[row_id] = (t1_o, t1_h, t1_c)

            if not updates:
                return 0

            now_utc = datetime.now(UTC)
            updated = 0
            async with self._db.session() as sess:
                rows_to_update = (
                    await sess.execute(
                        select(IntradaySignalLog).where(
                            IntradaySignalLog.id.in_(list(updates.keys()))
                        )
                    )
                ).scalars().all()
                for row in rows_to_update:
                    vals = updates.get(row.id)
                    if vals is None:
                        continue
                    row.t1_open_ret_pct, row.t1_high_ret_pct, row.t1_close_ret_pct = vals
                    row.t1_calculation_version = 1
                    row.updated_at = now_utc
                    updated += 1
            return updated

    async def get_signal_history(
        self, strategy_id: str | None = None, days: int = 20
    ) -> dict[str, Any]:
        """查询盘中策略历史信号归档与 T+1 冲高/收盘胜率统计。"""
        if not observing.get():
            await self.backfill_signal_realizations()
        cutoff = (date.today() - timedelta(days=max(days * 2, 14))).isoformat()
        async with self._db.read_session() as sess:
            stmt = (
                select(IntradaySignalLog)
                .where(IntradaySignalLog.trade_date >= cutoff)
                .order_by(desc(IntradaySignalLog.trade_date), desc(IntradaySignalLog.id))
                .limit(200)
            )
            if strategy_id:
                stmt = stmt.where(IntradaySignalLog.strategy_id == strategy_id)
            rows = (await sess.execute(stmt)).scalars().all()

        realized = [r for r in rows if r.t1_calculation_version >= 1 and valid_return(r.t1_close_ret_pct)]
        high_rets = [r.t1_high_ret_pct for r in realized if valid_return(r.t1_high_ret_pct)]
        close_rets = [float(r.t1_close_ret_pct) for r in realized]
        win_cnt = sum(1 for v in close_rets if v > 0)
        high_win_cnt = sum(1 for v in high_rets if v >= 1.5)

        return {
            "strategy_id": strategy_id or "ALL",
            "days": days,
            "stats": {
                "total_signals": len(rows),
                "realized_count": len(realized),
                "t1_close_win_rate": round(win_cnt / len(realized) * 100.0, 1) if realized else 0.0,
                "t1_high_1_5_win_rate": round(high_win_cnt / len(high_rets) * 100.0, 1) if high_rets else 0.0,
                "avg_t1_high_ret_pct": round(sum(high_rets) / len(high_rets), 2) if high_rets else 0.0,
                "avg_t1_close_ret_pct": round(sum(close_rets) / len(realized), 2) if realized else 0.0,
            },
            "items": [
                {
                    "signal_id": r.signal_id,
                    "trade_date": r.trade_date,
                    "strategy_id": r.strategy_id,
                    "strategy_name": r.strategy_name,
                    "sub_tag": r.sub_tag,
                    "triggered_at": r.triggered_at,
                    "symbol": r.symbol,
                    "name": r.name,
                    "theme": r.theme,
                    "trigger_price": r.trigger_price,
                    "vwap": r.vwap,
                    "dist_vwap_pct": r.dist_vwap_pct,
                    "confidence_score": r.confidence_score,
                    "stop_loss_price": r.stop_loss_price,
                    "t1_open_ret_pct": r.t1_open_ret_pct if r.t1_calculation_version >= 1 and valid_return(r.t1_open_ret_pct) else None,
                    "t1_high_ret_pct": r.t1_high_ret_pct if r.t1_calculation_version >= 1 and valid_return(r.t1_high_ret_pct) else None,
                    "t1_close_ret_pct": r.t1_close_ret_pct if r.t1_calculation_version >= 1 and valid_return(r.t1_close_ret_pct) else None,
                    "reasons": json.loads(r.reasons_json or "[]"),
                }
                for r in rows
            ],
        }

    # =========================================================================
    # 七大策略具体量化筛选实现（STRAT-01 ~ STRAT-07）
    # =========================================================================
    async def _load_symbol_concepts_map(self) -> dict[str, list[str]]:
        """读取细粒度概念映射表并二次过滤宽泛噪音标签（OPT-23，带热缓存降频读库）。"""
        from app.engines.universe import is_noise_concept
        from app.storage.models import SecurityConcept

        cached = await self._cache.get("intraday:symbol_concepts_map")
        if cached is not None:
            return cached
        try:
            async with self._db.read_session() as sess:
                rows = (await sess.execute(select(SecurityConcept))).scalars().all()
            cmap: dict[str, list[str]] = {}
            for r in rows:
                cname = str(r.concept_name or "").strip()
                if not cname or is_noise_concept(cname):
                    continue
                bucket = cmap.setdefault(r.symbol, [])
                if cname not in bucket:
                    bucket.append(cname)
            await self._cache.set("intraday:symbol_concepts_map", cmap, ttl_seconds=300.0)
            return cmap
        except Exception:  # noqa: BLE001
            return {}

    def _build_theme_battle_matrix(
        self,
        *,
        limit_up_pool: list[dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        concept_map: dict[str, list[str]],
        daily_ctx: dict[str, dict[str, Any]],
        sector_flow_map: dict[str, float],
        dt: datetime,
        broken_pool: list[dict[str, Any]] | None = None,
        limit_down_pool: list[dict[str, Any]] | None = None,
        stock_flow_map: dict[str, float] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """构建主线题材五维共振矩阵，并识别当日龙头封死的 Top 1~3 最强进攻主线。"""
        theme_lu: dict[str, list[dict[str, Any]]] = {}
        for item in limit_up_pool:
            sym = item["symbol"]
            themes_for_sym = [normalize_theme_name(t) for t in (concept_map.get(sym) or []) if normalize_theme_name(t)]
            base_theme = normalize_theme_name(str(item.get("theme") or ind_map.get(sym) or "").strip())
            if base_theme and base_theme not in ("A股涨停", "A股标的", "活跃标的"):
                if base_theme not in themes_for_sym:
                    themes_for_sym.insert(0, base_theme)
            for th in themes_for_sym[:3]:
                theme_lu.setdefault(th, []).append(item)

        zb_by_theme: dict[str, int] = {}
        for zb_item in broken_pool or []:
            zb_sym = zb_item.get("symbol", "")
            zb_themes = [normalize_theme_name(t) for t in (concept_map.get(zb_sym) or []) if normalize_theme_name(t)]
            zb_base = normalize_theme_name(str(zb_item.get("theme") or ind_map.get(zb_sym) or "").strip())
            if zb_base and zb_base not in zb_themes:
                zb_themes.insert(0, zb_base)
            for th in zb_themes[:3]:
                zb_by_theme[th] = zb_by_theme.get(th, 0) + 1

        dt_by_theme: dict[str, int] = {}
        for dt_item in limit_down_pool or []:
            dt_sym = dt_item.get("symbol", "")
            dt_base = normalize_theme_name(str(dt_item.get("theme") or ind_map.get(dt_sym) or "").strip())
            if dt_base:
                dt_by_theme[dt_base] = dt_by_theme.get(dt_base, 0) + 1

        # 构建题材 -> 全部活跃成分股列表（与 theme_lu 保持同一 normalize_theme_name 归一化口径）
        theme_members: dict[str, list[QuoteSnapshot]] = {}
        seen_member: dict[str, set[str]] = {}
        for sym, q in eligible_quotes.items():
            th_set: list[str] = []
            for raw_t in (concept_map.get(sym) or []):
                nt = normalize_theme_name(raw_t)
                if nt and nt not in th_set:
                    th_set.append(nt)
            raw_ind = ind_map.get(sym)
            if raw_ind:
                n_ind = normalize_theme_name(raw_ind)
                if n_ind and n_ind not in th_set:
                    th_set.append(n_ind)
            for th in th_set:
                if th in theme_lu:
                    bucket_seen = seen_member.setdefault(th, set())
                    if sym not in bucket_seen:
                        bucket_seen.add(sym)
                        theme_members.setdefault(th, []).append(q)
        # 确保每个题材涨停池内标的也在成员集合中，防概念映射延迟导致 20cm 先锋/净流漏统计
        for th, lu_items in theme_lu.items():
            bucket_seen = seen_member.setdefault(th, set())
            for item in lu_items:
                sym = item["symbol"]
                if sym not in bucket_seen and sym in eligible_quotes:
                    bucket_seen.add(sym)
                    theme_members.setdefault(th, []).append(eligible_quotes[sym])

        min_lu_required = 2 if dt.time() < time(9, 40) else 3
        matrix: list[dict[str, Any]] = []
        locked_themes: list[dict[str, Any]] = []

        for th, lu_items in theme_lu.items():
            lu_sorted = sorted(
                lu_items,
                key=lambda x: (
                    int(x.get("continuous_boards") or 1),
                    float(x.get("seal_amount") or 0.0),
                ),
                reverse=True,
            )
            max_board = max((int(x.get("continuous_boards") or 1) for x in lu_sorted), default=1)
            front_leader = lu_sorted[0]
            leader_sym = front_leader["symbol"]
            leader_micro = micro_map.get(leader_sym)
            leader_seal = max(
                float(front_leader.get("seal_amount") or 0.0),
                float(leader_micro.seal_amount) if leader_micro else 0.0,
            )
            leader_amt = max(
                float(front_leader.get("amount") or 0.0),
                float(eligible_quotes[leader_sym].amount) if leader_sym in eligible_quotes else 0.0,
            )
            leader_seal_ratio = (
                (leader_seal / leader_amt * 100.0)
                if leader_amt > 0
                else (leader_micro.seal_to_amount_pct if leader_micro else 0.0)
            )
            fst = str(front_leader.get("first_seal_time") or "09:35:00")
            is_fast_or_locked = (fst <= "09:35:00" and leader_seal >= 1.5e8) or (
                int(front_leader.get("continuous_boards") or 1) >= 2 and leader_seal_ratio >= 35.0
            )

            members = theme_members.get(th) or []
            # DATA-FIX-07：维护角色去重集合，严禁同一标的重复占据「空间高标 / 20cm先锋 / 百亿中军」三槽位
            used_symbols: set[str] = {leader_sym}

            pioneer_20cm = None
            cands_20 = [
                q
                for q in members
                if q.symbol not in used_symbols
                and normalize_symbol(q.symbol).board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            ]
            if cands_20:
                cands_20.sort(key=lambda q: (q.pct_chg, q.amount), reverse=True)
                p20 = cands_20[0]
                used_symbols.add(p20.symbol)
                pioneer_20cm = {
                    "symbol": p20.symbol,
                    "name": p20.name,
                    "pct_chg": round(p20.pct_chg, 2),
                }
            elif normalize_symbol(leader_sym).board in (MarketBoard.CHINEXT, MarketBoard.STAR):
                # 当该题材唯一/最强 20cm 标的本身即空间龙头时（如奇安信-U 20cm涨停），直接展示为 20cm 先锋避免显示「—」
                lq_20 = eligible_quotes.get(leader_sym)
                pioneer_20cm = {
                    "symbol": leader_sym,
                    "name": str(front_leader.get("name") or (lq_20.name if lq_20 else leader_sym)),
                    "pct_chg": round(
                        float(lq_20.pct_chg if lq_20 is not None else (front_leader.get("pct_chg") or 20.0)),
                        2,
                    ),
                }

            cap_core = None
            cands_cap = [
                q
                for q in members
                if q.symbol not in used_symbols
                and _circ_mv_yi(q) >= 150.0
                and (q.amount >= 5e8 or (daily_ctx.get(q.symbol) or {}).get("avg_amt_5d", 0.0) >= 15e8)
            ]
            if cands_cap:
                cands_cap.sort(key=lambda q: (q.amount, q.pct_chg), reverse=True)
                cc = cands_cap[0]
                used_symbols.add(cc.symbol)
                cap_core = {
                    "symbol": cc.symbol,
                    "name": cc.name,
                    "pct_chg": round(cc.pct_chg, 2),
                    "amount_yi": round(cc.amount / 1e8, 2),
                }

            net_flow = sector_flow_map.get(th, 0.0)
            if net_flow == 0.0 and stock_flow_map:
                # 细分概念缺少独立板块净流时，按该题材真实成分股主力净流加总（严禁虚构）
                mem_syms = {q.symbol for q in members} | {it["symbol"] for it in lu_items}
                agg_flow = sum(stock_flow_map[s] for s in mem_syms if s in stock_flow_map)
                if agg_flow != 0.0:
                    net_flow = round(agg_flow, 2)
            # DATA-FIX-07：对数平滑热度曲线（上限 98.0），拉开主线梯度，彻底消除 Top8 全部封顶 100 的饱和失真
            raw_heat = (
                22.0 * math.log1p(len(lu_items))
                + min(20.0, max_board * 3.8)
                + min(14.0, math.log1p(max(0.0, leader_seal) / 2e7) * 3.8)
                + max(-8.0, min(12.0, net_flow / 4e8))
            )
            heat_score = round(max(12.0, min(98.0, raw_heat)), 1)

            # ADVICE-03：题材生命周期五阶段时钟（按该题材真实炸板未回封池家数核算炸板率，严禁用已封板股开板次数替代）
            broken_in_theme = zb_by_theme.get(th, 0)
            dt_in_theme = dt_by_theme.get(th, 0)
            leader_q = eligible_quotes.get(leader_sym)
            lifecycle = classify_theme_lifecycle(
                limit_up_count=len(lu_items),
                max_board=max_board,
                broken_count=broken_in_theme,
                limit_down_count=dt_in_theme,
                heat_score=heat_score,
                main_net_inflow=net_flow,
                leader_locked=is_fast_or_locked,
                leader_pct=float(leader_q.pct_chg) if leader_q else 9.9,
            )

            row = {
                "theme": th,
                "heat_score": heat_score,
                "limit_up_count": len(lu_items),
                "main_net_inflow": round(net_flow, 2),
                "max_board": max_board,
                **lifecycle,
                "space_leader": {
                    "symbol": leader_sym,
                    "name": front_leader["name"],
                    "boards": int(front_leader.get("continuous_boards") or 1),
                    "seal_amount_yi": round(leader_seal / 1e8, 2),
                },
                "fast_leader": {
                    "symbol": leader_sym,
                    "name": front_leader["name"],
                    "first_seal_time": fst,
                    "seal_amount_yi": round(leader_seal / 1e8, 2),
                    "locked": is_fast_or_locked,
                },
                "pioneer_20cm": pioneer_20cm,
                "capacity_core": cap_core,
            }
            matrix.append(row)

            # 满足主线锁定条件：涨停家数 >= 3（早盘 09:40 前 >= 2）且存在一字/强封龙头
            if (len(lu_items) >= min_lu_required or (len(lu_items) >= 2 and is_fast_or_locked)) and is_fast_or_locked:
                locked_themes.append(
                    {
                        "theme": th,
                        "leader_label": f"{front_leader['name']} {front_leader.get('continuous_boards', 1)}板 · 封单{leader_seal / 1e8:.2f}亿",
                        "leader_name": front_leader["name"],
                        "heat_score": heat_score,
                        "lu_count": len(lu_items),
                    }
                )

        matrix.sort(key=lambda x: (x["heat_score"], x["limit_up_count"]), reverse=True)
        locked_themes.sort(key=lambda x: (x["heat_score"], x["lu_count"]), reverse=True)
        return matrix, locked_themes[:3]

    async def _compute_tilt_circuit_breaker(
        self,
        *,
        gate_status: dict[str, Any],
        positions: list[PortfolioPosition],
        quote_map: dict[str, QuoteSnapshot],
    ) -> dict[str, Any]:
        """交易员日内回撤/连亏冷静熔断检测（OPT-26）。"""
        from app.storage.models import TradeJournalEntry

        # 1. 计算当日模拟持仓浮亏回撤
        total_prev_mv = 0.0
        total_day_pnl = 0.0
        for p in positions:
            q = quote_map.get(p.symbol)
            if q and q.prev_close > 0 and q.price > 0 and p.shares > 0:
                total_prev_mv += q.prev_close * p.shares
                total_day_pnl += (q.price - q.prev_close) * p.shares
        intraday_dd_pct = round((total_day_pnl / total_prev_mv * 100.0), 2) if total_prev_mv > 0 else 0.0

        # 2. 检查最近 3 笔已平仓交易日志是否连亏
        consecutive_losses = 0
        try:
            async with self._db.read_session() as sess:
                recent_closed = (
                    await sess.execute(
                        select(TradeJournalEntry)
                        .where(TradeJournalEntry.pnl_pct.is_not(None))
                        .order_by(desc(TradeJournalEntry.id))
                        .limit(5)
                    )
                ).scalars().all()
            for entry in recent_closed:
                if float(entry.pnl_pct or 0.0) < 0:
                    consecutive_losses += 1
                else:
                    break
        except Exception:  # noqa: BLE001
            consecutive_losses = 0

        non_offensive = gate_status["mode"] in ("STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE")
        triggered = non_offensive and (intraday_dd_pct <= -2.0 or consecutive_losses >= 3)
        br = float(gate_status.get("broken_board_rate") or 0.0)
        message = (
            f"风控纪律提醒：当前盘面炸板率 {br:.1f}% 且组合处于回撤保护区"
            f"（当日持仓回撤 {intraday_dd_pct:+.2f}% · 近期连亏 {consecutive_losses} 笔），"
            "严禁盘中临时起意计划外追高补仓！"
            if triggered
            else ""
        )
        return {
            "triggered": triggered,
            "intraday_drawdown_pct": intraday_dd_pct,
            "consecutive_losses": consecutive_losses,
            "broken_board_rate": br,
            "message": message,
        }
