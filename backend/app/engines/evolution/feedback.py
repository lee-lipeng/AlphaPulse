"""将已兑现信号和研报与同期宽基配对，保留原始结果供审计。"""

from __future__ import annotations

import json
import math
from datetime import date
from statistics import fmean
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import load_only

from app.core.calendar import trading_calendar
from app.core.evolution_config import EvolutionAdaptationConfig
from app.core.policy_models import HOLDING_T0_STRATEGY, LEADER_MAX_DIST_VWAP_PCT
from app.core.returns import valid_return
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport, DecisionSignalRecord, IntradaySignalLog

from .engine_common import STRATEGY_DISPLAY_NAMES
from .postmortem_common import _benchmark_index_for_symbol

BenchmarkCloses = dict[tuple[str, str], float]


def mature_signals(start: str, end: date, regime: str, *, only_version_regime: bool = False):
    """健康统计与观察期回滚共用已兑现、经复权校验的同周期信号。"""
    signal = IntradaySignalLog
    query = select(signal).where(
        signal.trade_date.between(start, trading_calendar.previous_trading_day(end).isoformat()),
        signal.strategy_id != HOLDING_T0_STRATEGY,
        signal.t1_calculation_version >= 1,
        signal.t1_close_ret_pct > -100,
        signal.t1_close_ret_pct < float("inf"),
    )
    if regime != "ALL" or only_version_regime:
        query = query.outerjoin(
            DecisionSignalRecord,
            DecisionSignalRecord.decision_id == "intraday:" + signal.signal_id,
        ).where(func.coalesce(DecisionSignalRecord.regime_at_trigger, "ALL") == regime)
    return query


def changed_strategy_ids(
    diff: dict[str, Any], *, cooled: list[str] | None = None,
) -> set[str] | None:
    """返回能为本次变更提供开仓证据的策略。None 表示全矩阵，空集表示没有适用策略。"""
    changed = set()
    for key, values in diff.items():
        if key.startswith("multipliers."):
            changed.add(key.split(".", 1)[1])
        elif key == "cooled_strategies":
            changed.update(set(values["before"]) ^ set(values["after"]))
        elif key == "cooled_confidence_cap":
            changed.update(cooled or ())
        elif key == "max_dist_vwap_pct":
            changed.update(("strat_02_weak_to_strong", "strat_04_first_yin_rebound", "strat_05_tail_t1"))
            if min(values["before"], values["after"]) < LEADER_MAX_DIST_VWAP_PCT:
                changed.add("strat_01_leader_arb")
        elif key.startswith("tail_"):
            changed.add("strat_05_tail_t1")
        elif key.startswith("w2s_"):
            changed.add("strat_02_weak_to_strong")
        elif key == "vwap_min_above_ratio":
            changed.add("strat_03_vwap_pullback")
        elif key in {"t0_min_net_spread_pct", "seal_decay_alert_pct"}:
            # 持仓做 T 和仅产生撤单提醒的雷达都不能用开仓 T+1 归因。
            continue
        else:
            return None
    return changed - {HOLDING_T0_STRATEGY}


def unverified_matrix_fields(diff: dict[str, Any]) -> list[str]:
    """对混合补丁也披露开仓 T+1 未覆盖的持仓操作和撤单提醒。"""
    fields = {"t0_min_net_spread_pct", "seal_decay_alert_pct", f"multipliers.{HOLDING_T0_STRATEGY}"}
    excluded = sorted(fields.intersection(diff))
    cooled = diff.get("cooled_strategies")
    if cooled and HOLDING_T0_STRATEGY in (set(cooled["before"]) ^ set(cooled["after"])):
        excluded.append(f"cooled_strategies.{HOLDING_T0_STRATEGY}")
    return excluded


def mature_reports(start: str, end: date):
    """同一交易日、标的及引擎由最后一份成熟研报代表。"""
    last_t5 = trading_calendar.add_trading_days(end, -5).isoformat()
    return (
        select(AiResearchReport)
        .options(
            load_only(
                AiResearchReport.trade_date,
                AiResearchReport.symbol,
                AiResearchReport.name,
                AiResearchReport.verdict,
                AiResearchReport.dossier_json,
                AiResearchReport.engine_mode,
                AiResearchReport.ret_t5,
            )
        )
        .where(
            AiResearchReport.ret_t5.is_not(None),
            AiResearchReport.trade_date.between(start, last_t5),
        )
        .order_by(AiResearchReport.trade_date.desc(), AiResearchReport.id.desc())
    )


def load_benchmark_closes(
    lake: MarketDataLake, start: str, end: str, symbols: list[str]
) -> BenchmarkCloses:
    indices = sorted({_benchmark_index_for_symbol(symbol) for symbol in symbols})
    if not indices:
        return {}
    with lake.read_cursor() as conn:
        rows = conn.execute(
            """SELECT symbol, trade_date, close FROM index_daily_bars
               WHERE symbol IN (SELECT unnest(?)) AND trade_date BETWEEN ? AND ?
               AND isfinite(close) AND close > 0""",
            [indices, start, end],
        ).fetchall()
    return {(symbol, str(day)): close for symbol, day, close in rows}


def benchmark_return(closes: BenchmarkCloses, symbol: str, day: str, horizon: int) -> float | None:
    """按板块匹配触发日收盘到目标交易日收盘的涨跌，缺任一端就不做校正。"""
    index = _benchmark_index_for_symbol(symbol)
    start = closes.get((index, day))
    if not start:
        return None
    target = trading_calendar.add_trading_days(date.fromisoformat(day), horizon)
    end = closes.get((index, target.isoformat()))
    return round((end / start - 1) * 100, 4) if end else None


def strategy_card(
    sid: str,
    rows: list[IntradaySignalLog],
    multiplier: float,
    cooled: bool,
    benchmarks: BenchmarkCloses,
    config: EvolutionAdaptationConfig,
) -> dict[str, Any]:
    """真实胜率始终按原始结果计算。只在学习收益中扣除有同期证据的市场涨跌。"""
    closes = [s.t1_close_ret_pct for s in rows]
    opens = [s.t1_open_ret_pct for s in rows if valid_return(s.t1_open_ret_pct)]
    highs = [s.t1_high_ret_pct for s in rows if valid_return(s.t1_high_ret_pct)]
    n = len(rows)
    wins = sum(c > 0 for c in closes)
    rate = wins / n * 100 if n else None
    mean = fmean(closes) if n else None
    pairs = [
        (s.t1_close_ret_pct, ret)
        for s in rows
        if (ret := benchmark_return(benchmarks, s.symbol, s.trade_date, 1)) is not None
    ]
    learning = (
        (mean - config.market_return_weight * sum(ret for _, ret in pairs) / n) if n else None
    )
    losses = next((i for i, value in enumerate(closes) if value >= 0), n)
    if sid == HOLDING_T0_STRATEGY:
        status = "insufficient_data"
        diagnosis = "持仓做 T 含高抛和低吸，不按买入后次日收盘收益调权。"
    elif n < config.min_samples:
        status = "insufficient_data"
        diagnosis = f"已兑现 {n}/{config.min_samples} 笔，沿用当前周期倍率 {multiplier:.2f}x"
    else:
        if ((n >= 6 and rate < 36 and mean <= -1) or (losses >= 4 and mean < 0)) and learning < 0:
            status = "degraded"
        elif rate < 48 and mean < 0:
            status = "warning"
        elif rate >= 58 and mean >= 0.8 and learning > 0:
            status = "strong"
        else:
            status = "healthy"
        diagnosis = (
            f"{n} 笔胜率 {rate:.1f}%，均收 {mean:+.2f}%，连续亏损 {losses} 笔。"
            f"同期宽基匹配 {len(pairs)}/{n} 笔，学习收益 {learning:+.2f}%"
        )
    return {
        "strategy_id": sid,
        "strategy_name": STRATEGY_DISPLAY_NAMES.get(sid, sid),
        "sample_count": n,
        "latest_trade_date": rows[0].trade_date if rows else None,
        "win_count": wins,
        "win_rate_pct": round(rate, 1) if n else None,
        "avg_t1_open_pct": round(fmean(opens), 2) if opens else None,
        "avg_t1_high_pct": round(fmean(highs), 2) if highs else None,
        "avg_t1_close_pct": round(mean, 2) if n else None,
        "benchmark_samples": len(pairs),
        "avg_excess_pct": round(fmean(c - ret for c, ret in pairs), 2) if pairs else None,
        "learning_return_pct": round(learning, 4) if n else None,
        "consecutive_losses": losses,
        "current_multiplier": multiplier,
        "is_cooled": cooled,
        "health_status": status,
        "diagnosis": diagnosis,
    }


def next_multiplier(card: dict[str, Any], config: EvolutionAdaptationConfig) -> float:
    """从原倍率计算一次更新，所有分支（含强制冷却）最后统一限幅。"""
    old = card["current_multiplier"]
    if card["sample_count"] < config.min_samples or card["learning_return_pct"] is None:
        return old
    reward = max(-1.0, min(1.0, card["learning_return_pct"] / 3 + (card["win_rate_pct"] - 50) / 80))
    target = old * math.exp(config.learning_rate * reward)
    target += (1.0 - target) * config.mean_reversion
    if card["health_status"] == "degraded":
        target = min(old, target, 0.55)
    elif card["avg_t1_close_pct"] <= 0 or card["learning_return_pct"] <= 0:
        target = min(old, target)
    # 工作区间较策略物理边界更窄，不因自动回归而把人工设置的低倍率抬高。
    target = max(min(old, 0.35), min(max(old, 1.30), target))
    step = math.floor(config.max_multiplier_step * 1000) / 1000
    return round(max(old - step, min(old + step, target)), 3)


def calibrate_reports(
    reports: list[AiResearchReport],
    benchmarks: BenchmarkCloses,
    regime: str,
    miss_pct: float,
) -> dict[str, Any]:
    """保留绝对命中率，区分同期市场普跌与落后基准的看多误判。"""
    from app.ai.agents import classify_verdict_stance

    seen = set()
    misses = []
    total = hits = market_misses = untagged = 0
    excess = []
    paired_returns = []
    bullish = []
    avoided = []
    for report in reports:
        if not valid_return(report.ret_t5):
            continue
        try:
            dossier = json.loads(report.dossier_json or "{}")
        except json.JSONDecodeError:
            dossier = {}
        if not isinstance(dossier, dict):
            dossier = {}
        context = dossier.get("debate_context")
        key = (report.trade_date, report.symbol, report.engine_mode)
        if key in seen:
            continue
        seen.add(key)
        tagged_regime = context.get("regime") if isinstance(context, dict) else None
        if regime != "ALL" and tagged_regime != regime:
            # 旧研报缺少触发时周期时仅用于全局统计，不能套用今天的周期。
            untagged += int(not tagged_regime)
            continue
        stance = dossier.get("stance")
        if stance not in ("bullish", "avoid", "neutral", "bearish"):
            stance = classify_verdict_stance(report.verdict or "")
        if stance in ("avoid", "bearish"):
            avoided.append(report.ret_t5)
        if stance != "bullish":
            continue
        total += 1
        ret = report.ret_t5
        bullish.append(ret)
        hits += int(ret > 0)
        ref = benchmark_return(benchmarks, report.symbol, report.trade_date, 5)
        # 量化兜底没有按五角色权重生成终审，保留在整体胜率和错题中，不作为权重提案证据。
        if ref is not None and report.engine_mode == "llm":
            excess.append(ret - ref)
            paired_returns.append(ret)
        if ret <= miss_pct:
            if ref is not None and ret >= ref:
                market_misses += 1
                continue
            misses.append(
                {
                    "trade_date": report.trade_date,
                    "symbol": report.symbol,
                    "name": report.name,
                    "verdict": report.verdict,
                    "ret_t5": round(ret, 2),
                    "benchmark_ret_pct": round(ref, 2) if ref is not None else None,
                }
            )
    return {
        "bullish_samples": total,
        "bullish_avg_ret_t5": round(fmean(bullish), 2) if bullish else None,
        "avoid_samples": len(avoided),
        "avoid_avg_ret_t5": round(fmean(avoided), 2) if avoided else None,
        "bullish_t5_hit_rate_pct": round(hits / total * 100, 1) if total else None,
        "benchmark_samples": len(excess),
        "paired_avg_ret_t5": round(fmean(paired_returns), 2) if paired_returns else None,
        "untagged_samples": untagged,
        "avg_excess_pct": round(fmean(excess), 2) if excess else None,
        "market_misses": market_misses,
        "bull_miss_count": len(misses),
        "recent_bull_misses": misses[:6],
    }
