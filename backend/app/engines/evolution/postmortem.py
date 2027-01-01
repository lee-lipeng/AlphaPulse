"""推荐买卖点统一复盘台账、深度错因归因与反滞后进化时机门控引擎（v4.1）。

核心设计原则（克制、因果、反滞后、零伪造）：
1. **统一决策台账 (`DecisionSignalRecord`)**：同步盘中七大策略、交易作战卡、四维卖点教练、
   左右侧买卖点、盘前作战计划与 AI 多空辩论的全部可行动买卖点及其「触发理由+盘面上下文快照」；
2. **真实路径复盘（Zero-Fake）**：基于 DuckDB `daily_bars` 回填 T+1/T+3/T+5 收益、
   最大有利偏移（MFE）、最大不利偏移（MAE）、止损/目标命中、洗盘打损后反包及同期大盘超额 Alpha；
3. **7 类深度错因归因**：明确区分「大盘突杀/贝塔冲击」「顺指数周期错配」「龙虎榜席位核砸陷阱」
   「买点追高乖离」「止损过窄洗盘打损」「冲高未兑现/卖飞」「偶发个股噪点」，绝不见错就乱改策略；
4. **反滞后性评估（Lag-Risk Check）**：综合周期拐点斜率反转、策略近 5 日自然自愈度与样本时效性，
   定量识别「按过去退潮期修改即将转牛的策略」这类后视镜滞后风险；
5. **进化时机与必要度门控 (`EvolutionTimingGate`)**：五维硬门控（统计显著性、结构性错因主导度、
   反滞后性校验、防震荡冷却锁、靶向可修复性），明确裁决本次复盘是「静默观察」「滞后暂缓」
   「大盘外因暂缓」「冷却期等待」还是「满足时机启动定向进化」。
"""
from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_registry import REGIME_LABELS, PolicyRegistry
from app.operations.scope import observing
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    DecisionSignalRecord,
    PolicyVersion,
)

from .postmortem_backfill import DecisionPostMortemEngineBackfillMixin
from .postmortem_common import _CHASE_STRATEGIES as _CHASE_STRATEGIES
from .postmortem_common import OUTCOME_LABELS as OUTCOME_LABELS
from .postmortem_common import ROOT_CAUSE_META as ROOT_CAUSE_META
from .postmortem_common import SOURCE_LABELS as SOURCE_LABELS
from .postmortem_common import TIMING_VERDICT_META as TIMING_VERDICT_META
from .postmortem_common import _benchmark_index_for_symbol as _benchmark_index_for_symbol
from .postmortem_common import _fmt_cn_dt as _fmt_cn_dt
from .postmortem_common import (
    classify_decision_outcome_and_cause as classify_decision_outcome_and_cause,
)
from .postmortem_common import compute_lag_risk_assessment as compute_lag_risk_assessment
from .postmortem_common import (
    evaluate_timing_gate_deterministic as evaluate_timing_gate_deterministic,
)


class DecisionPostMortemEngine(
    DecisionPostMortemEngineBackfillMixin,
):
    """推荐买卖点统一归档、盘后路径回填、深度错因复盘与反滞后进化时机门控引擎。"""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        lake: MarketDataLake,
        policy_registry: PolicyRegistry,
        regime_detector: Any | None = None,
    ) -> None:
        self._db = db
        self._lake = lake
        self._policy = policy_registry
        self._regime = regime_detector
        self._sync_lock = asyncio.Lock()
        self._last_sync_mono: float = 0.0
        self._last_sync_res: dict[str, int] = {"synced_new": 0, "backfilled": 0}

    async def record_decision(
        self,
        *,
        trade_date: str,
        triggered_at: str,
        source_engine: str,
        strategy_code: str,
        strategy_name: str,
        symbol: str,
        name: str,
        theme: str = "",
        direction: str = "buy",
        verdict_label: str = "",
        confidence_score: float = 60.0,
        ref_price: float = 0.0,
        entry_low: float | None = None,
        entry_high: float | None = None,
        stop_loss_price: float | None = None,
        target_price: float | None = None,
        reasons: list[str] | None = None,
        context_snapshot: dict[str, Any] | None = None,
        decision_id: str | None = None,
    ) -> str:
        """幂等写入一条推荐买卖点决策记录（同日同源同策略同标的同方向自动去重合并）。"""
        td = str(trade_date or datetime.now(CN_TZ).date().isoformat())[:10]
        sym = str(symbol or "").strip().upper()
        if not sym or ref_price <= 0:
            return ""
        did = decision_id or f"{td}:{source_engine}:{strategy_code}:{sym}:{direction}"
        cur_regime = self._policy.current_regime
        domain_map = {
            "intraday_strategy": "intraday.strategy_matrix",
            "trade_advisor_plan": "advisor.trade_plan",
            "trade_advisor_exit": "advisor.trade_plan",
            "trend_sides": "trend.left_right",
            "ai_debate": "ai.debate_policy",
        }
        dom = domain_map.get(source_engine)
        ver_id = str(self._policy.get_policy_meta(dom, cur_regime).get("version_id") or "") if dom else ""
        now_utc = datetime.now(UTC)

        async with self._db.session() as sess:
            existing = await sess.scalar(
                select(DecisionSignalRecord).where(DecisionSignalRecord.decision_id == did)
            )
            if existing is not None:
                # 已记录且尚未回填走势时，仅更新最新置信度与理由（保留首次触发价与上下文）
                if existing.outcome_status == "pending":
                    existing.confidence_score = max(float(existing.confidence_score or 0.0), float(confidence_score))
                    if reasons:
                        existing.reasons_json = json.dumps(reasons[:6], ensure_ascii=False)
                    if stop_loss_price is not None and existing.stop_loss_price is None:
                        existing.stop_loss_price = float(stop_loss_price)
                    if target_price is not None and existing.target_price is None:
                        existing.target_price = float(target_price)
                    existing.updated_at = now_utc
                return did

            sess.add(
                DecisionSignalRecord(
                    decision_id=did,
                    trade_date=td,
                    triggered_at=str(triggered_at or "")[:20],
                    source_engine=source_engine,
                    strategy_code=strategy_code[:48],
                    strategy_name=strategy_name[:80],
                    symbol=sym,
                    name=(name or sym)[:64],
                    theme=(theme or "")[:64],
                    direction=direction[:16],
                    verdict_label=(verdict_label or strategy_name)[:120],
                    confidence_score=round(float(confidence_score), 1),
                    ref_price=round(float(ref_price), 3),
                    entry_low=round(float(entry_low), 3) if entry_low is not None else None,
                    entry_high=round(float(entry_high), 3) if entry_high is not None else None,
                    stop_loss_price=round(float(stop_loss_price), 3) if stop_loss_price is not None else None,
                    target_price=round(float(target_price), 3) if target_price is not None else None,
                    regime_at_trigger=cur_regime,
                    policy_version_id=ver_id[:64],
                    reasons_json=json.dumps(reasons[:6] if reasons else [], ensure_ascii=False),
                    context_snapshot_json=json.dumps(context_snapshot or {}, ensure_ascii=False),
                    outcome_status="pending",
                    created_at=now_utc,
                    updated_at=now_utc,
                )
            )
        return did


    @staticmethod
    def _serialize_record(r: DecisionSignalRecord) -> dict[str, Any]:
        try:
            reasons = json.loads(r.reasons_json or "[]")
        except json.JSONDecodeError:
            reasons = []
        try:
            ctx = json.loads(r.context_snapshot_json or "{}")
        except json.JSONDecodeError:
            ctx = {}
        return {
            "id": r.id,
            "decision_id": r.decision_id,
            "trade_date": r.trade_date,
            "triggered_at": r.triggered_at,
            "source_engine": r.source_engine,
            "source_label": SOURCE_LABELS.get(r.source_engine, r.source_engine),
            "strategy_code": r.strategy_code,
            "strategy_name": r.strategy_name,
            "symbol": r.symbol,
            "name": r.name,
            "theme": r.theme,
            "direction": r.direction,
            "verdict_label": r.verdict_label,
            "confidence_score": r.confidence_score,
            "ref_price": r.ref_price,
            "entry_low": r.entry_low,
            "entry_high": r.entry_high,
            "stop_loss_price": r.stop_loss_price,
            "target_price": r.target_price,
            "regime_at_trigger": r.regime_at_trigger,
            "regime_label": REGIME_LABELS.get(r.regime_at_trigger, r.regime_at_trigger),
            "policy_version_id": r.policy_version_id,
            "reasons": reasons if isinstance(reasons, list) else [],
            "context_snapshot": ctx if isinstance(ctx, dict) else {},
            "ret_t1_open": r.ret_t1_open,
            "ret_t1_high": r.ret_t1_high,
            "ret_t1_low": r.ret_t1_low,
            "ret_t1_close": r.ret_t1_close,
            "ret_t3_close": r.ret_t3_close,
            "ret_t5_close": r.ret_t5_close,
            "mfe_pct": r.mfe_pct,
            "mae_pct": r.mae_pct,
            "hit_stop_loss": bool(r.hit_stop_loss),
            "hit_target": bool(r.hit_target),
            "stop_then_rebound": bool(r.stop_then_rebound),
            "index_ret_t1": r.index_ret_t1,
            "index_ret_t3": r.index_ret_t3,
            "excess_alpha_t1": r.excess_alpha_t1,
            "excess_alpha_t3": r.excess_alpha_t3,
            "outcome_status": r.outcome_status,
            "outcome_label": OUTCOME_LABELS.get(r.outcome_status, r.outcome_status),
            "root_cause_code": r.root_cause_code,
            "root_cause_label": r.root_cause_label,
            "is_structural_flaw": bool(r.is_structural_flaw),
            "postmortem_md": r.postmortem_md,
            "eval_horizon_days": r.eval_horizon_days,
            "created_at": _fmt_cn_dt(r.created_at),
        }

    async def list_decisions_replay(
        self,
        *,
        trade_date: str | None = None,
        days: int = 21,
        source_engine: str | None = None,
        outcome_status: str | None = None,
        root_cause: str | None = None,
        limit: int = 80,
        auto_sync: bool = True,
    ) -> dict[str, Any]:
        """查询买卖点复盘台账（含统计摘要与错因分布），支持按复盘单日或近 N 日查看。"""
        if auto_sync and not observing.get():
            try:
                await self.sync_and_backfill_decisions(days=max(days, 30))
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"自动同步决策复盘跳过: {exc}")

        cutoff = trading_calendar.add_trading_days(
            trading_calendar.effective_data_trading_day(), 1 - max(7, int(days))
        ).isoformat()
        async with self._db.read_session() as sess:
            stmt = select(DecisionSignalRecord).order_by(
                desc(DecisionSignalRecord.trade_date),
                desc(DecisionSignalRecord.id),
            )
            if trade_date:
                stmt = stmt.where(DecisionSignalRecord.trade_date == str(trade_date)[:10])
            else:
                stmt = stmt.where(DecisionSignalRecord.trade_date >= cutoff)
            if source_engine and source_engine != "all":
                stmt = stmt.where(DecisionSignalRecord.source_engine == source_engine)
            if outcome_status and outcome_status != "all":
                stmt = stmt.where(DecisionSignalRecord.outcome_status == outcome_status)
            if root_cause and root_cause != "all":
                stmt = stmt.where(DecisionSignalRecord.root_cause_code == root_cause)
            rows = (await sess.execute(stmt.limit(max(10, min(limit, 200))))).scalars().all()

        items = [self._serialize_record(r) for r in rows]
        closed_count = sum(x["outcome_status"] != "pending" for x in items)
        closed = [x for x in items if x["outcome_status"] != "pending" and x["direction"] != "t0"]
        wins = [x for x in closed if x["outcome_status"] in ("win", "saved_drawdown")]
        deviations = [
            x for x in closed if x["outcome_status"] in ("loss", "faded_win", "stopped_rebound", "sold_early")
        ]
        t1_rets = [float(x["ret_t1_close"]) for x in closed if x["ret_t1_close"] is not None and x["direction"] != "sell"]
        alphas = [float(x["excess_alpha_t1"]) for x in closed if x["excess_alpha_t1"] is not None and x["direction"] != "sell"]

        cause_cnt = Counter(str(x["root_cause_code"] or "IDIOSYNCRATIC_NOISE") for x in deviations)
        by_source: dict[str, dict[str, Any]] = {}
        for x in items:
            se = x["source_engine"]
            slot = by_source.setdefault(
                se,
                {"source_engine": se, "source_label": x["source_label"], "total": 0, "closed": 0, "wins": 0},
            )
            slot["total"] += 1
            if x["outcome_status"] != "pending" and x["direction"] != "t0":
                slot["closed"] += 1
                if x["outcome_status"] in ("win", "saved_drawdown"):
                    slot["wins"] += 1
        for slot in by_source.values():
            slot["win_rate_pct"] = round(slot["wins"] / slot["closed"] * 100.0, 1) if slot["closed"] > 0 else None

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "filter_trade_date": trade_date,
            "summary": {
                "total_records": len(items),
                "closed_records": closed_count,
                "pending_records": len(items) - closed_count,
                "win_count": len(wins),
                "deviation_count": len(deviations),
                "win_rate_pct": round(len(wins) / len(closed) * 100.0, 1) if closed else None,
                "avg_t1_ret_pct": round(sum(t1_rets) / len(t1_rets), 2) if t1_rets else None,
                "avg_excess_alpha_t1": round(sum(alphas) / len(alphas), 2) if alphas else None,
                "washout_stop_count": sum(1 for x in closed if x["stop_then_rebound"]),
                "faded_win_count": sum(1 for x in closed if x["outcome_status"] == "faded_win"),
            },
            "by_source": list(by_source.values()),
            "root_cause_counts": [
                {
                    "code": code,
                    "label": ROOT_CAUSE_META.get(code, {}).get("label", code),
                    "count": cnt,
                    "is_structural_flaw": bool(ROOT_CAUSE_META.get(code, {}).get("is_structural_flaw", False)),
                }
                for code, cnt in cause_cnt.most_common()
            ],
            "items": items,
        }

    async def evaluate_evolution_timing_gate(
        self,
        *,
        days: int = 30,
        regime_info: dict[str, Any] | None = None,
        auto_sync: bool = True,
    ) -> dict[str, Any]:
        """执行全系统「深度错因复盘 + 反滞后性检验 + 5 维进化必要度时机门控」诊断。"""
        if auto_sync and not observing.get():
            try:
                await self.sync_and_backfill_decisions(days=days)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"时机门控同步决策跳过: {exc}")

        if regime_info is None and self._regime is not None:
            regime_info = await self._regime.detect_and_sync(persist=False)
        if regime_info is None:
            cur_reg = self._policy.current_regime
            regime_info = {
                "regime": cur_reg,
                "regime_label": REGIME_LABELS.get(cur_reg, cur_reg),
                "confidence": 0.65,
                "index_trend_score": 50.0,
                "volume_ratio_ma5": 1.0,
                "recent_history": [],
            }

        completed = trading_calendar.latest_completed_trading_day()
        cutoff = trading_calendar.add_trading_days(completed, 1 - max(7, int(days))).isoformat()
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(DecisionSignalRecord)
                    .where(
                        DecisionSignalRecord.trade_date >= cutoff,
                        DecisionSignalRecord.trade_date < completed.isoformat(),
                        DecisionSignalRecord.outcome_status != "pending",
                        DecisionSignalRecord.direction != "t0",
                    )
                    .order_by(desc(DecisionSignalRecord.trade_date), desc(DecisionSignalRecord.triggered_at),
                              desc(DecisionSignalRecord.id))
                    .limit(400)
                )
            ).scalars().all()
            ver_rows = (
                await sess.execute(
                    select(PolicyVersion)
                    .where(PolicyVersion.status.in_(("active", "canary")))
                    .order_by(desc(PolicyVersion.created_at))
                    .limit(20)
                )
            ).scalars().all()

        closed = [self._serialize_record(r) for r in rows]
        recent_vers = [
            {
                "version_id": v.version_id,
                "domain": v.domain,
                "regime": v.regime,
                "status": v.status,
                "activated_at": _fmt_cn_dt(v.activated_at),
                "created_at": _fmt_cn_dt(v.created_at),
            }
            for v in ver_rows
        ]
        reg_hist = list(regime_info.get("recent_history") or [])
        today_str = datetime.now(CN_TZ).date().isoformat()

        lag = compute_lag_risk_assessment(
            regime_history=reg_hist,
            current_regime_info=regime_info,
            closed_decisions=closed,
            today_date=today_str,
        )
        gate = evaluate_timing_gate_deterministic(
            closed_decisions=closed,
            lag_assessment=lag,
            recent_versions=recent_vers,
            current_regime=str(regime_info.get("regime") or "ALL"),
            current_regime_label=str(regime_info.get("regime_label") or "全局基准"),
            today_date=today_str,
        )
        # 按策略维度的局部错因汇总（供快环防御降权前做因果校验：如「冲高未兑现」或「洗盘打损」不误杀买点）
        by_strategy_causes: dict[str, dict[str, Any]] = {}
        by_sid: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for d in closed:
            if d["source_engine"] == "intraday_strategy" and d["ret_t1_close"] is not None and (
                regime_info.get("regime") == "ALL" or d["regime_at_trigger"] == regime_info.get("regime")
            ):
                by_sid[d["strategy_code"]].append(d)
        for sid, srows in by_sid.items():
            s_devs = [x for x in srows if x["outcome_status"] in ("loss", "faded_win", "stopped_rebound")]
            fade_or_stop = sum(
                1 for x in s_devs if x.get("root_cause_code") in ("EXIT_OR_FADE_MISS", "STOP_LOSS_WHIPSAW")
            )
            beta_shock = sum(1 for x in s_devs if x.get("root_cause_code") == "MARKET_BETA_SHOCK")
            # 检查该策略近 5 条是否已自然回暖
            recent5 = srows[:5]
            rec5_wr = (
                round(sum(1 for x in recent5 if float(x.get("ret_t1_close") or 0.0) > 0) / len(recent5) * 100.0, 1)
                if len(recent5) >= 3
                else None
            )
            rec5_avg = (
                round(sum(float(x.get("ret_t1_close") or 0.0) for x in recent5) / len(recent5), 2)
                if len(recent5) >= 3
                else None
            )
            by_strategy_causes[sid] = {
                "samples": len(srows),
                "deviations": len(s_devs),
                "exit_or_stop_ratio_pct": round(fade_or_stop / len(s_devs) * 100.0, 1) if s_devs else 0.0,
                "beta_shock_ratio_pct": round(beta_shock / len(s_devs) * 100.0, 1) if s_devs else 0.0,
                "recent5_win_rate_pct": rec5_wr,
                "recent5_avg_ret_pct": rec5_avg,
                "is_self_healing": bool(rec5_wr is not None and rec5_wr >= 55.0 and rec5_avg is not None and rec5_avg >= 0.4),
            }

        gate["as_of"] = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        gate["strategy_causal_guards"] = by_strategy_causes
        return gate
