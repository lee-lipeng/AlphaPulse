from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.storage.models import (
    AiResearchReport,
    DailyBattlePlanItem,
    DecisionSignalRecord,
    IntradaySignalLog,
)

from .postmortem_common import (
    _benchmark_index_for_symbol,
    classify_decision_outcome_and_cause,
)


class DecisionPostMortemEngineBackfillMixin:
    async def sync_and_backfill_decisions(
        self, *, days: int = 45, force: bool = False
    ) -> dict[str, Any]:
        """增量同步全站既有买卖点源（盘中信号/作战计划/AI研报）并从 DuckDB 回填走势与 7 类深度错因（含并发单飞与冷却保护）。"""
        now_mono = time.monotonic()
        if not force and self._last_sync_mono > 0 and (now_mono - self._last_sync_mono) < 120.0:
            return dict(self._last_sync_res)

        async with self._sync_lock:
            now_mono = time.monotonic()
            if not force and self._last_sync_mono > 0 and (now_mono - self._last_sync_mono) < 120.0:
                return dict(self._last_sync_res)
            res = await self._sync_and_backfill_decisions_unlocked(days=days)
            self._last_sync_mono = time.monotonic()
            self._last_sync_res = dict(res)
            return res

    async def _sync_and_backfill_decisions_unlocked(self, *, days: int = 45) -> dict[str, Any]:
        """无锁内部实现：增量同步买卖点台账并仅对实际变化记录回写 SQLite。"""
        cutoff = (datetime.now(CN_TZ).date() - timedelta(days=max(10, int(days)) * 2)).isoformat()
        synced_new = 0

        # 1) 同步 IntradaySignalLog / DailyBattlePlanItem / AiResearchReport 历史与当日决策
        async with self._db.read_session() as sess:
            existing_ids = set(
                (
                    await sess.execute(
                        select(DecisionSignalRecord.decision_id).where(
                            DecisionSignalRecord.trade_date >= cutoff
                        )
                    )
                ).scalars().all()
            )
            sig_rows = (
                await sess.execute(
                    select(IntradaySignalLog)
                    .where(IntradaySignalLog.trade_date >= cutoff)
                    .order_by(desc(IntradaySignalLog.trade_date), desc(IntradaySignalLog.id))
                    .limit(500)
                )
            ).scalars().all()
            bp_rows = (
                await sess.execute(
                    select(DailyBattlePlanItem)
                    .where(DailyBattlePlanItem.trade_date >= cutoff)
                    .order_by(desc(DailyBattlePlanItem.trade_date))
                    .limit(150)
                )
            ).scalars().all()
            rep_rows = (
                await sess.execute(
                    select(AiResearchReport)
                    .where(AiResearchReport.trade_date >= cutoff)
                    .order_by(desc(AiResearchReport.id))
                    .limit(120)
                )
            ).scalars().all()

        # 读取 DuckDB 历史大盘周期映射，准确回填历史信号当日对应的顺指数周期
        regime_by_date: dict[str, str] = {}
        try:
            def _load_regimes() -> dict[str, str]:
                with self._lake.read_cursor() as conn:
                    rows = conn.execute(
                        "SELECT CAST(trade_date AS VARCHAR), regime FROM regime_history_daily WHERE trade_date >= CAST(? AS DATE)",
                        [cutoff],
                    ).fetchall()
                return {str(r[0])[:10]: str(r[1]) for r in rows}

            regime_by_date = await self._lake.run_async(_load_regimes)
        except Exception:  # noqa: BLE001
            regime_by_date = {}

        # 读取 DuckDB intraday_candidate_features 附加盘中上下文（lhb_p_dump / gate_score）
        feat_ctx_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        try:
            def _load_feat_ctx() -> dict[tuple[str, str, str], dict[str, Any]]:
                with self._lake.read_cursor() as conn:
                    rows = conn.execute(
                        """
                        SELECT CAST(trade_date AS VARCHAR), strategy_id, symbol,
                               gate_score, dist_vwap_pct, above_vwap_ratio, lhb_p_dump, lhb_p_lock, regime
                        FROM intraday_candidate_features
                        WHERE trade_date >= CAST(? AS DATE)
                        """,
                        [cutoff],
                    ).fetchall()
                out: dict[tuple[str, str, str], dict[str, Any]] = {}
                for r in rows:
                    out[(str(r[0])[:10], str(r[1]), str(r[2]))] = {
                        "gate_score": r[3],
                        "dist_vwap_pct": r[4],
                        "above_vwap_ratio": r[5],
                        "lhb_p_dump": r[6],
                        "lhb_p_lock": r[7],
                        "regime": str(r[8] or "ALL"),
                    }
                return out

            feat_ctx_map = await self._lake.run_async(_load_feat_ctx)
        except Exception:  # noqa: BLE001
            feat_ctx_map = {}

        to_insert: list[DecisionSignalRecord] = []
        now_utc = datetime.now(UTC)

        for s in sig_rows:
            did = f"intraday:{s.signal_id}"
            if did in existing_ids or float(s.trigger_price or 0.0) <= 0:
                continue
            existing_ids.add(did)
            td = str(s.trade_date)[:10]
            fctx = feat_ctx_map.get((td, str(s.strategy_id), str(s.symbol))) or {}
            reg_val = fctx.get("regime") or regime_by_date.get(td) or self._policy.current_regime
            direction = "t0" if s.strategy_id == "strat_07_holding_t0" else "buy"
            ctx = {
                "dist_vwap_pct": round(float(s.dist_vwap_pct or 0.0), 2),
                "vwap": round(float(s.vwap or 0.0), 3),
                "entry_zone": s.entry_zone,
                "stop_rule": s.stop_rule,
                "gate_score": fctx.get("gate_score"),
                "lhb_p_dump": fctx.get("lhb_p_dump"),
                "lhb_p_lock": fctx.get("lhb_p_lock"),
            }
            to_insert.append(
                DecisionSignalRecord(
                    decision_id=did,
                    trade_date=td,
                    triggered_at=str(s.triggered_at or ""),
                    source_engine="intraday_strategy",
                    strategy_code=str(s.strategy_id),
                    strategy_name=str(s.strategy_name or s.strategy_id),
                    symbol=str(s.symbol),
                    name=str(s.name or s.symbol),
                    theme=str(s.theme or ""),
                    direction=direction,
                    verdict_label=f"{s.strategy_name}{(' · ' + s.sub_tag) if s.sub_tag else ''}"[:120],
                    confidence_score=round(float(s.confidence_score or 60.0), 1),
                    ref_price=round(float(s.trigger_price), 3),
                    stop_loss_price=float(s.stop_loss_price) if s.stop_loss_price else None,
                    regime_at_trigger=str(reg_val),
                    reasons_json=s.reasons_json or "[]",
                    context_snapshot_json=json.dumps(ctx, ensure_ascii=False),
                    ret_t1_open=s.t1_open_ret_pct,
                    ret_t1_high=s.t1_high_ret_pct,
                    ret_t1_close=s.t1_close_ret_pct,
                    outcome_status="pending",
                    created_at=s.created_at or now_utc,
                    updated_at=now_utc,
                )
            )

        for b in bp_rows:
            if b.entry_price is None or float(b.entry_price) <= 0:
                continue
            did = f"battle_plan:{b.trade_date}:{b.symbol}"
            if did in existing_ids:
                continue
            existing_ids.add(did)
            td = str(b.trade_date)[:10]
            reasons_bp = [x for x in (b.entry_trigger, b.invalidation_rule, b.notes[:100] if b.notes else "") if x]
            to_insert.append(
                DecisionSignalRecord(
                    decision_id=did,
                    trade_date=td,
                    triggered_at="09:15:00",
                    source_engine="battle_plan",
                    strategy_code="pre_market_plan",
                    strategy_name=f"盘前作战计划·{b.role or '核心前排'}",
                    symbol=str(b.symbol),
                    name=str(b.name or b.symbol),
                    theme=str(b.theme or ""),
                    direction="buy",
                    verdict_label=f"{b.role or '核心'} · {b.entry_trigger[:48] or '计划低吸/接力'}",
                    confidence_score=70.0,
                    ref_price=round(float(b.entry_price), 3),
                    entry_low=round(float(b.entry_price), 3),
                    stop_loss_price=float(b.stop_loss) if b.stop_loss else None,
                    target_price=float(b.target_price) if b.target_price else None,
                    regime_at_trigger=regime_by_date.get(td) or self._policy.current_regime,
                    reasons_json=json.dumps(reasons_bp[:4], ensure_ascii=False),
                    context_snapshot_json=json.dumps({"role": b.role, "status": b.status}, ensure_ascii=False),
                    outcome_status="pending",
                    created_at=b.created_at or now_utc,
                    updated_at=now_utc,
                )
            )

        self._append_report_decisions(existing_ids, now_utc, regime_by_date, rep_rows, to_insert)

        if to_insert:
            async with self._db.session() as sess:
                sess.add_all(to_insert)
            synced_new = len(to_insert)

        # 2) 从 DuckDB daily_bars（含复权因子）与 index_daily_bars 批量回填未完成 T+5 评估、pending 或缺指数基准的记录
        completed_td = trading_calendar.latest_completed_trading_day().isoformat()
        async with self._db.read_session() as sess:
            pending_rows = (
                await sess.execute(
                    select(DecisionSignalRecord)
                    .where(
                        DecisionSignalRecord.trade_date >= cutoff,
                        DecisionSignalRecord.trade_date < completed_td,
                        (DecisionSignalRecord.outcome_status == "pending")
                        | (DecisionSignalRecord.eval_horizon_days < 5)
                        | (DecisionSignalRecord.index_ret_t1.is_(None)),
                    )
                    .order_by(desc(DecisionSignalRecord.trade_date))
                    .limit(600)
                )
            ).scalars().all()

        if not pending_rows:
            return {"synced_new": synced_new, "backfilled": 0}

        stock_syms = sorted({r.symbol for r in pending_rows})
        idx_syms = ["000001.SH", "399006.SZ", "000852.SH"]
        min_td = min(r.trade_date for r in pending_rows)

        def _load_bars() -> tuple[
            dict[str, list[tuple[str, float, float, float, float, float]]],
            dict[str, list[tuple[str, float]]],
        ]:
            with self._lake.read_cursor() as conn:
                ph_s = ", ".join(["?"] * len(stock_syms))
                s_rows = conn.execute(
                    f"""
                    SELECT symbol, CAST(trade_date AS VARCHAR), open, high, low, close,
                           COALESCE(NULLIF(adj_factor, 0), 1.0) AS adj_f
                    FROM daily_bars
                    WHERE symbol IN ({ph_s}) AND trade_date >= CAST(? AS DATE) - INTERVAL 10 DAY
                    ORDER BY symbol, trade_date ASC
                    """,
                    [*stock_syms, min_td],
                ).fetchall()
                ph_i = ", ".join(["?"] * len(idx_syms))
                i_rows = conn.execute(
                    f"""
                    SELECT symbol, CAST(trade_date AS VARCHAR), close
                    FROM index_daily_bars
                    WHERE symbol IN ({ph_i}) AND trade_date >= CAST(? AS DATE) - INTERVAL 10 DAY
                    ORDER BY symbol, trade_date ASC
                    """,
                    [*idx_syms, min_td],
                ).fetchall()
            stock_mp: dict[str, list[tuple[str, float, float, float, float, float]]] = defaultdict(list)
            for sym_s, td_s, op, hi, lo, cl, adj_f in s_rows:
                stock_mp[str(sym_s)].append(
                    (
                        str(td_s)[:10],
                        float(op or 0.0),
                        float(hi or 0.0),
                        float(lo or 0.0),
                        float(cl or 0.0),
                        float(adj_f or 1.0),
                    )
                )
            idx_mp: dict[str, list[tuple[str, float]]] = defaultdict(list)
            for sym_i, td_i, cl_i in i_rows:
                if cl_i and float(cl_i) > 0:
                    idx_mp[str(sym_i)].append((str(td_i)[:10], float(cl_i)))
            return stock_mp, idx_mp

        bars_map, idx_bars_map = await self._lake.run_async(_load_bars)

        updated_cnt = 0
        async with self._db.session() as sess:
            for item in pending_rows:
                rec = await sess.get(DecisionSignalRecord, item.id)
                if rec is None or rec.ref_price <= 0:
                    continue
                blist = bars_map.get(rec.symbol) or []
                future_raw = [b for b in blist if b[0] > rec.trade_date][:5]
                if not future_raw and rec.ret_t1_close is None:
                    continue

                ref_px = float(rec.ref_price)
                if future_raw:
                    # 按触发日与未来交易日复权因子比值换算，杜绝分红除息把正常除息误判为大跌/打止损
                    base_adj = next((b[5] for b in reversed(blist) if b[0] <= rec.trade_date and b[5] > 0), 1.0)
                    future: list[tuple[str, float, float, float, float]] = []
                    for td_f, op_f, hi_f, lo_f, cl_f, adj_f in future_raw:
                        ratio = (adj_f / base_adj) if (base_adj > 0 and adj_f > 0) else 1.0
                        future.append((td_f, op_f * ratio, hi_f * ratio, lo_f * ratio, cl_f * ratio))

                    _, o1, h1, l1, c1 = future[0]
                    ret_t1_open = round((o1 / ref_px - 1.0) * 100.0, 2) if o1 > 0 else rec.ret_t1_open
                    ret_t1_high = round((h1 / ref_px - 1.0) * 100.0, 2) if h1 > 0 else rec.ret_t1_high
                    ret_t1_low = round((l1 / ref_px - 1.0) * 100.0, 2) if l1 > 0 else rec.ret_t1_low
                    ret_t1_close = round((c1 / ref_px - 1.0) * 100.0, 2) if c1 > 0 else rec.ret_t1_close
                    ret_t3_close = (
                        round((future[2][4] / ref_px - 1.0) * 100.0, 2)
                        if len(future) >= 3 and future[2][4] > 0
                        else rec.ret_t3_close
                    )
                    ret_t5_close = (
                        round((future[4][4] / ref_px - 1.0) * 100.0, 2)
                        if len(future) >= 5 and future[4][4] > 0
                        else rec.ret_t5_close
                    )
                    highs_w = [b[2] for b in future if b[2] > 0]
                    lows_w = [b[3] for b in future if b[3] > 0]
                    mfe_pct = round((max(highs_w) / ref_px - 1.0) * 100.0, 2) if highs_w else ret_t1_high
                    mae_pct = round((min(lows_w) / ref_px - 1.0) * 100.0, 2) if lows_w else ret_t1_low
                    hit_stop = bool(rec.stop_loss_price and lows_w and min(lows_w) <= float(rec.stop_loss_price))
                    hit_target = bool(rec.target_price and highs_w and max(highs_w) >= float(rec.target_price))
                    horizon_days = len(future)
                else:
                    # 仅保留 IntradaySignalLog 已有 T+1 收益的兜底回填
                    ret_t1_open = rec.ret_t1_open
                    ret_t1_high = rec.ret_t1_high
                    ret_t1_low = rec.ret_t1_low
                    ret_t1_close = rec.ret_t1_close
                    ret_t3_close = rec.ret_t3_close
                    ret_t5_close = rec.ret_t5_close
                    mfe_pct = rec.ret_t1_high if rec.ret_t1_high is not None else rec.ret_t1_close
                    mae_pct = rec.ret_t1_close
                    hit_stop = False
                    hit_target = False
                    horizon_days = max(1, rec.eval_horizon_days)

                # 计算同期基准宽基指数收益（从 index_daily_bars 精确读取，真实剥离大盘贝塔）
                idx_sym = _benchmark_index_for_symbol(rec.symbol)
                idx_bars = idx_bars_map.get(idx_sym) or idx_bars_map.get("000001.SH") or []
                idx_base = next((b[1] for b in reversed(idx_bars) if b[0] <= rec.trade_date and b[1] > 0), None)
                idx_fut = [b for b in idx_bars if b[0] > rec.trade_date][:5]
                idx_t1 = round((idx_fut[0][1] / idx_base - 1.0) * 100.0, 2) if (idx_base and idx_fut and idx_fut[0][1] > 0) else None
                idx_t3 = round((idx_fut[2][1] / idx_base - 1.0) * 100.0, 2) if (idx_base and len(idx_fut) >= 3 and idx_fut[2][1] > 0) else None

                try:
                    reasons_l = json.loads(rec.reasons_json or "[]")
                    if not isinstance(reasons_l, list):
                        reasons_l = []
                except json.JSONDecodeError:
                    reasons_l = []
                try:
                    ctx_d = json.loads(rec.context_snapshot_json or "{}")
                    if not isinstance(ctx_d, dict):
                        ctx_d = {}
                except json.JSONDecodeError:
                    ctx_d = {}

                diag = classify_decision_outcome_and_cause(
                    direction=rec.direction,
                    strategy_code=rec.strategy_code,
                    strategy_name=rec.strategy_name,
                    regime=rec.regime_at_trigger,
                    ref_price=ref_px,
                    stop_loss_price=rec.stop_loss_price,
                    target_price=rec.target_price,
                    reasons=[str(x) for x in reasons_l],
                    context=ctx_d,
                    ret_t1_open=ret_t1_open,
                    ret_t1_high=ret_t1_high,
                    ret_t1_low=ret_t1_low,
                    ret_t1_close=ret_t1_close,
                    ret_t3_close=ret_t3_close,
                    ret_t5_close=ret_t5_close,
                    mfe_pct=mfe_pct,
                    mae_pct=mae_pct,
                    hit_stop_loss=hit_stop,
                    hit_target=hit_target,
                    index_ret_t1=idx_t1,
                    index_ret_t3=idx_t3,
                )

                new_status = str(diag["outcome_status"])
                new_cause = diag["root_cause_code"]
                # 仅当评估周期推进、结论/错因/收益发生变化时才回写，避免未满 T+5 的记录在每次查询时被反复重复 UPDATE
                changed = (
                    rec.outcome_status != new_status
                    or rec.eval_horizon_days != horizon_days
                    or rec.root_cause_code != new_cause
                    or rec.ret_t1_close != ret_t1_close
                    or rec.ret_t3_close != ret_t3_close
                    or rec.ret_t5_close != ret_t5_close
                    or rec.index_ret_t1 != idx_t1
                    or rec.index_ret_t3 != idx_t3
                )
                if not changed:
                    continue

                rec.ret_t1_open = ret_t1_open
                rec.ret_t1_high = ret_t1_high
                rec.ret_t1_low = ret_t1_low
                rec.ret_t1_close = ret_t1_close
                rec.ret_t3_close = ret_t3_close
                rec.ret_t5_close = ret_t5_close
                rec.mfe_pct = mfe_pct
                rec.mae_pct = mae_pct
                rec.hit_stop_loss = hit_stop
                rec.hit_target = hit_target
                rec.stop_then_rebound = bool(diag["stop_then_rebound"])
                rec.index_ret_t1 = idx_t1
                rec.index_ret_t3 = idx_t3
                rec.excess_alpha_t1 = diag["excess_alpha_t1"]
                rec.excess_alpha_t3 = diag["excess_alpha_t3"]
                rec.outcome_status = new_status
                rec.root_cause_code = new_cause
                rec.root_cause_label = str(diag["root_cause_label"])
                rec.is_structural_flaw = bool(diag["is_structural_flaw"])
                rec.postmortem_md = str(diag["postmortem_md"])
                rec.eval_horizon_days = horizon_days
                rec.updated_at = now_utc
                updated_cnt += 1

        if synced_new or updated_cnt:
            logger.debug(
                f"决策复盘台账同步完成: 新增 {synced_new} 条 · 回填走势与深度归因 {updated_cnt} 条"
            )
        return {"synced_new": synced_new, "backfilled": updated_cnt}

    def _append_report_decisions(
        self,
        existing_ids,
        now_utc,
        regime_by_date: dict[str, str],
        rep_rows,
        to_insert: list[DecisionSignalRecord],
    ) -> None:
        for r in rep_rows:
            if float(r.base_price or 0.0) <= 0:
                continue
            stance = "neutral"
            try:
                dj = json.loads(r.dossier_json or "{}")
                if isinstance(dj, dict):
                    stance = str(dj.get("stance") or "neutral")
            except json.JSONDecodeError:
                pass
            if stance not in ("bullish", "bearish", "avoid"):
                continue
            did = f"ai_debate:{r.id}"
            if did in existing_ids:
                continue
            existing_ids.add(did)
            td = str(r.trade_date)[:10]
            to_insert.append(
                DecisionSignalRecord(
                    decision_id=did,
                    trade_date=td,
                    triggered_at="15:30:00",
                    source_engine="ai_debate",
                    strategy_code=f"debate_{stance}",
                    strategy_name="AI 多空辩论·看多"
                    if stance == "bullish"
                    else "AI 多空辩论·看空预警",
                    symbol=str(r.symbol),
                    name=str(r.name or r.symbol),
                    direction="buy" if stance == "bullish" else "sell",
                    verdict_label=str(r.verdict or stance)[:120],
                    confidence_score=74.0,
                    ref_price=round(float(r.base_price), 3),
                    regime_at_trigger=regime_by_date.get(td) or self._policy.current_regime,
                    reasons_json=json.dumps([f"多智能体辩论裁决：{r.verdict}"], ensure_ascii=False),
                    context_snapshot_json=json.dumps(
                        {"stance": stance, "engine_mode": r.engine_mode}, ensure_ascii=False
                    ),
                    ret_t3_close=r.ret_t3,
                    ret_t5_close=r.ret_t5,
                    outcome_status="pending",
                    created_at=r.created_at or now_utc,
                    updated_at=now_utc,
                )
            )
