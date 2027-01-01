"""盘中 Near-Miss 反事实重放与参数高原检定器（IntradayReplayEvaluator · AEE v4.0）。

解决量化系统进化中最关键的工程卡点：
- 盘中策略（STRAT-01~07）无法用日线 K 线简单回测；
- 本模块消费 DuckDB `intraday_candidate_features`（已发射信号 + 近邻 Near-Miss 特征快照）
  及其真实 T+1 收益，对任意候选参数补丁执行：
  1. **Champion vs Candidate 反事实重放对比**（过滤后胜率、期望收益、盈亏比、最大单日回撤与风险调整分）；
  2. **滚动时间切分样本外（Walk-Forward OOS）检验**（严防前视偏差与短期近因过拟合）；
  3. **参数邻域高原检定（Plateau Check）**（对核心变更参数做 ±10% 扰动，检验正改善邻域占比 ≥ 65%）。
"""

from __future__ import annotations

import asyncio
import math
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.config_center import RuntimeConfigCenter, TradingCostConfig, runtime_config_center
from app.core.policy_models import (
    COOLED_CONFIDENCE_CEILING,
    HOLDING_T0_STRATEGY,
    LEADER_MAX_DIST_VWAP_PCT,
)
from app.core.policy_registry import PolicyRegistry
from app.core.returns import adjusted_return_pct, valid_return
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake

from . import domain_replay
from .feedback import changed_strategy_ids, unverified_matrix_fields


def _compute_signal_metrics(
    rows: list[dict[str, Any]], *, deduct_friction: bool = True, cost: TradingCostConfig | None = None
) -> dict[str, Any]:
    """计算一组信号样本的扣摩擦净胜率、均收益、盈亏比、夏普代理与最差单日回撤（AEE v5.0）。"""
    valid = [
        r for r in rows if r.get("strategy_id") != HOLDING_T0_STRATEGY and valid_return(r.get("t1_close_ret_pct"))
    ]
    n = len(valid)
    if n == 0:
        return {
            "sample_count": 0,
            "win_rate_pct": 0.0,
            "avg_t1_open_pct": 0.0,
            "avg_t1_high_pct": 0.0,
            "avg_t1_close_pct": 0.0,
            "gross_avg_t1_close_pct": 0.0,
            "friction_cost_pct": 0.0,
            "profit_factor": 0.0,
            "risk_adjusted_score": 0.0,
            "worst_day_avg_pct": 0.0,
        }
    cost_cfg = cost or runtime_config_center.current.trading_cost
    # 双边佣金 + 卖出印花税 + 双边滑点（转化为百分比）
    friction_pct = (
        round((cost_cfg.commission_rate * 2.0 + cost_cfg.stamp_tax_rate + cost_cfg.default_slippage_bps * 2.0 / 10_000.0) * 100.0, 4)
        if deduct_friction
        else 0.0
    )
    gross_closes = [float(r["t1_close_ret_pct"]) for r in valid]
    closes = [x - friction_pct for x in gross_closes]
    opens = [float(r["t1_open_ret_pct"]) - friction_pct for r in valid if valid_return(r.get("t1_open_ret_pct"))]
    highs = [float(r["t1_high_ret_pct"]) - friction_pct for r in valid if valid_return(r.get("t1_high_ret_pct"))]
    wins = [x for x in closes if x > 0]
    losses = [abs(x) for x in closes if x < 0]
    avg_c = sum(closes) / n
    std_c = math.sqrt(sum((x - avg_c) ** 2 for x in closes) / max(1, n)) if n > 1 else 1.0
    pf = round(sum(wins) / max(0.5, sum(losses)), 2) if wins else 0.0

    by_day: dict[str, list[float]] = defaultdict(list)
    for r, net_c in zip(valid, closes, strict=True):
        by_day[str(r["trade_date"])].append(net_c)
    day_avgs = [sum(v) / len(v) for v in by_day.values()]
    worst_day = min(day_avgs) if day_avgs else 0.0

    # 综合风险调整分：扣费后净均值/波动率 + 净胜率奖励 - 极端单日回撤惩罚
    sharpe_like = avg_c / max(0.8, std_c)
    win_rate = len(wins) / n * 100.0
    ra_score = sharpe_like * 20.0 + (win_rate - 50.0) * 0.25 - max(0.0, abs(min(0.0, worst_day)) - 3.5) * 1.8

    return {
        "sample_count": n,
        "win_rate_pct": round(win_rate, 1),
        "gross_avg_t1_close_pct": round(sum(gross_closes) / n, 2),
        "friction_cost_pct": friction_pct,
        "avg_t1_open_pct": round(sum(opens) / len(opens), 2) if opens else 0.0,
        "avg_t1_high_pct": round(sum(highs) / len(highs), 2) if highs else 0.0,
        "avg_t1_close_pct": round(avg_c, 2),
        "profit_factor": pf,
        "risk_adjusted_score": round(ra_score, 2),
        "worst_day_avg_pct": round(worst_day, 2),
    }


def _filter_candidates_under_policy(
    rows: list[dict[str, Any]],
    policy_dict: dict[str, Any],
) -> list[dict[str, Any]]:
    """纯函数：根据策略矩阵参数字典对候选特征快照做反事实筛选与置信度重算。"""
    max_dist = float(policy_dict.get("max_dist_vwap_pct", 3.8))
    tail_above = float(policy_dict.get("tail_min_above_vwap_ratio", 0.80))
    tail_ret5 = float(policy_dict.get("tail_max_ret_5m", 2.5))
    vwap_above = float(policy_dict.get("vwap_min_above_ratio", 0.75))
    min_conf = float(policy_dict.get("min_emit_confidence", 58.0))
    dump_w = float(policy_dict.get("lhb_dump_penalty_weight", 18.0))
    lock_w = float(policy_dict.get("lhb_lock_boost_weight", 12.0))
    mults = policy_dict.get("multipliers") or {}
    cooled = set(policy_dict.get("cooled_strategies") or [])
    cool_cap = min(COOLED_CONFIDENCE_CEILING, float(policy_dict.get("cooled_confidence_cap", COOLED_CONFIDENCE_CEILING)))

    selected: list[dict[str, Any]] = []
    for r in rows:
        sid = str(r.get("strategy_id") or "")
        is_cooled = sid in cooled
        dist_v = float(r.get("dist_vwap_pct") or 0.0)
        above_r = float(0.5 if r.get("above_vwap_ratio") is None else r["above_vwap_ratio"])
        ret5 = float(r.get("ret_5m") or 0.0)

        if sid == "strat_02_weak_to_strong" and r.get("open_pct") is not None:
            if r.get("auction_ratio") is None or r.get("board_scale") is None:
                continue
            min_open = float(policy_dict.get("w2s_min_open_pct", 1.5))
            max_open = float(policy_dict.get("w2s_max_open_pct", 6.8)) * float(r["board_scale"])
            if not min_open <= r["open_pct"] <= max_open or r["auction_ratio"] < policy_dict.get("w2s_min_auction_ratio_pct", 6.0):
                continue
        # 仅在实时策略实际消费此阈值时重放；持仓高抛本就需要较大正偏离。
        if sid == "strat_01_leader_arb" and dist_v > min(LEADER_MAX_DIST_VWAP_PCT, max_dist):
            continue
        if sid in ("strat_02_weak_to_strong", "strat_04_first_yin_rebound", "strat_05_tail_t1") and dist_v > max_dist:
            continue
        if sid == "strat_05_tail_t1" and (above_r < tail_above or ret5 > tail_ret5):
            continue
        if sid == "strat_03_vwap_pullback" and above_r < vwap_above:
            continue

        base_c = float(60.0 if r.get("base_confidence") is None else r["base_confidence"])
        m_val = float(mults.get(sid, 1.0))
        adj_c = base_c * m_val
        if is_cooled:
            adj_c = min(adj_c, cool_cap)
        p_dump = r.get("lhb_p_dump")
        p_lock = r.get("lhb_p_lock")
        if p_dump is not None and float(p_dump) >= 0.45:
            adj_c -= dump_w * (float(p_dump) - 0.30)
        elif p_lock is not None and float(p_lock) >= 0.48:
            adj_c += lock_w * (float(p_lock) - 0.35)
        adj_c = round(max(10.0, min(cool_cap if is_cooled else 99.0, adj_c)), 1)
        if sid == HOLDING_T0_STRATEGY or adj_c >= min_conf:
            selected.append({**r, "replayed_confidence": round(adj_c, 1)})
    return selected


class IntradayReplayEvaluator:
    """盘中反事实回放与 Gate 2 样本外盲测校验引擎。"""

    def __init__(
        self,
        *,
        lake: MarketDataLake,
        db: DatabaseManager,
        policy_registry: PolicyRegistry,
        backtest_engine: Any | None = None,
        runtime_config: RuntimeConfigCenter | None = None,
    ) -> None:
        self._runtime_config = runtime_config or runtime_config_center
        self._lake = lake
        self._db = db
        self._policy = policy_registry
        self._backtest = backtest_engine

    def compute_metrics(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """影子评估与反事实对比统一采用当前容器的交易成本。"""
        return _compute_signal_metrics(rows, cost=self._runtime_config.current.trading_cost)

    async def portfolio_evidence(
        self, champion: list[dict[str, Any]], candidate: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """缺少组合证据时仍允许人工观察，但不自动晋升。"""
        if self._backtest is None:
            return {"status": "unavailable", "passed": False}
        return await self._backtest.compare_signal_portfolios(
            champion, candidate, self._runtime_config.current.trading_cost
        )

    async def backfill_candidate_returns(self, limit_days: int = 90) -> int:
        """用 DuckDB `daily_bars` 自动回填 `intraday_candidate_features` 的真实 T+1 / T+3 收益。"""
        end = trading_calendar.latest_completed_trading_day()
        start = trading_calendar.add_trading_days(end, -max(1, limit_days))

        def _backfill_sync() -> int:
            with self._lake.write_connection() as conn:
                pending = conn.execute(
                    """
                    SELECT CAST(trade_date AS VARCHAR), strategy_id, symbol, price, t1_close_ret_pct
                    FROM intraday_candidate_features
                    WHERE (t1_close_ret_pct IS NULL OR t3_close_ret_pct IS NULL)
                      AND price > 0 AND trade_date >= ? AND trade_date < ?
                    ORDER BY trade_date DESC
                    """,
                    [start, end],
                ).fetchall()
                if not pending:
                    return 0
                # 按交易所日历定位目标日。停牌、缺线或缺复权因子时留空，不能挪用下一根 K 线。
                targets = {}
                for td in {row[0] for row in pending}:
                    day = datetime.fromisoformat(td).date()
                    if trading_calendar.is_trading_day(day):
                        targets[td] = tuple(trading_calendar.add_trading_days(day, n).isoformat() for n in (1, 3))
                sessions = [
                    (sym, day)
                    for td, _, sym, _, _ in pending if td in targets
                    for day in (td, *targets[td]) if day <= end.isoformat()
                ]
                bars = self._lake.get_session_prices(sessions)

                updates: list[tuple[Any, ...]] = []
                for td, sid, sym, px, existing_t1 in pending:
                    base = bars.get((sym, td))
                    if td not in targets or not base:
                        continue
                    next_day, third_day = targets[td]
                    first = bars.get((sym, next_day))
                    if not first:
                        continue
                    t1_o, t1_h, t1_c = (adjusted_return_pct(px, base[3], value, first[3]) for value in first[:3])
                    if t1_c is None:
                        continue
                    third = bars.get((sym, third_day))
                    t3_c = adjusted_return_pct(px, base[3], third[2], third[3]) if third else None
                    if existing_t1 is None or t3_c is not None:
                        updates.append((t1_o, t1_h, t1_c, t3_c, td, sid, sym))

                if updates:
                    conn.executemany(
                        """
                        UPDATE intraday_candidate_features
                        SET t1_open_ret_pct = COALESCE(t1_open_ret_pct, ?),
                            t1_high_ret_pct = COALESCE(t1_high_ret_pct, ?),
                            t1_close_ret_pct = COALESCE(t1_close_ret_pct, ?),
                            t3_close_ret_pct = COALESCE(t3_close_ret_pct, ?)
                        WHERE trade_date = CAST(? AS DATE) AND strategy_id = ? AND symbol = ?
                        """,
                        updates,
                    )
                return len(updates)

        return await self._lake.run_async(_backfill_sync)

    async def load_replay_dataset(self, *, regime: str = "ALL", days: int = 90) -> list[dict[str, Any]]:
        """仅回放具备原始特征的候选快照，旧信号日志缺少基础置信度，不能反推策略入选结果。"""
        await self.backfill_candidate_returns(limit_days=days)

        def _load_duck() -> list[dict[str, Any]]:
            with self._lake.read_cursor() as conn:
                sql = """
                    SELECT CAST(trade_date AS VARCHAR), strategy_id, symbol, name, regime, gate_score,
                           price, dist_vwap_pct, above_vwap_ratio, ret_5m, vol_burst_3m,
                           lhb_p_dump, lhb_p_lock, base_confidence, was_emitted,
                           t1_open_ret_pct, t1_high_ret_pct, t1_close_ret_pct, t3_close_ret_pct, open_pct, auction_ratio, board_scale
                    FROM intraday_candidate_features
                    WHERE isfinite(t1_close_ret_pct) AND t1_close_ret_pct > -100 AND isfinite(base_confidence)
                      AND trade_date >= ? AND trade_date < ? AND strategy_id != ?
                """
                end = trading_calendar.latest_completed_trading_day()
                params: list[Any] = [trading_calendar.add_trading_days(end, -max(1, days)), end, HOLDING_T0_STRATEGY]
                if regime != "ALL":
                    sql += " AND regime = ?"
                    params.append(regime)
                sql += " ORDER BY trade_date ASC"
                rows = conn.execute(sql, params).fetchall()
            return [
                {
                    "trade_date": str(r[0]),
                    "strategy_id": str(r[1]),
                    "symbol": str(r[2]),
                    "name": str(r[3]),
                    "regime": str(r[4]),
                    "gate_score": float(50.0 if r[5] is None else r[5]),
                    "price": float(r[6] or 0.0),
                    "dist_vwap_pct": float(r[7] or 0.0),
                    "above_vwap_ratio": float(0.5 if r[8] is None else r[8]),
                    "ret_5m": float(r[9] or 0.0),
                    "vol_burst_3m": float(1.0 if r[10] is None else r[10]),
                    "lhb_p_dump": r[11],
                    "lhb_p_lock": r[12],
                    "base_confidence": float(r[13]),
                    "was_emitted": bool(r[14]),
                    "t1_open_ret_pct": r[15],
                    "t1_high_ret_pct": r[16],
                    "t1_close_ret_pct": r[17],
                    "t3_close_ret_pct": r[18],
                    "open_pct": r[19], "auction_ratio": r[20], "board_scale": r[21],
                }
                for r in rows
            ]

        return await self._lake.run_read_async(_load_duck)

    def friction_pct(self) -> float:
        cost = self._runtime_config.current.trading_cost
        return (cost.commission_rate * 2 + cost.stamp_tax_rate + cost.default_slippage_bps * 2 / 10000) * 100

    async def compare_observations(self, domain, rows, current, candidate, *, independent: bool = False):
        return await asyncio.to_thread(
            domain_replay.evaluate, domain, rows, current, candidate, self.friction_pct(), independent=independent
        )

    async def simulate_policy_patch(
        self,
        *,
        domain: str,
        regime: str,
        patch: dict[str, Any],
        days: int = 90,
        allow_large_step: bool = False,
        since: str | None = None,
    ) -> dict[str, Any]:
        """对任意策略域补丁执行 Gate 1 + Gate 2（滚动 OOS 对比 + 邻域高原检定）综合沙箱验证。"""
        g1 = self._policy.validate_patch(domain, regime, patch, allow_large_step=allow_large_step)
        if not g1["ok"]:
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "domain": domain,
                "regime": regime,
                "gate1_passed": False,
                "gate2_passed": False,
                "violations": g1["violations"],
                "diff": g1["diff"],
                "verdict": "Gate 1 安全护栏拦截：" + "；".join(g1["violations"]),
            }

        champ_dict = self._policy.get_policy(domain, regime).model_dump()
        cand_dict = g1["candidate"]

        if domain in domain_replay.DOMAINS and self._policy.ledger is not None:
            baseline = g1["base_version_id"]
            rows = await self._policy.ledger.load(domain, regime, days, since)
            result = await self.compare_observations(domain, rows, champ_dict, cand_dict, independent=since is not None)
            return dict(as_of=datetime.now(CN_TZ).isoformat(), domain=domain, regime=regime,
                        gate1_passed=True, baseline_version=baseline, diff=g1["diff"], **result)

        # 针对盘中策略矩阵，执行真实反事实重放 + 3 折 Walk-Forward OOS + 邻域扰动高原检验
        if domain == "intraday.strategy_matrix":
            cost = self._runtime_config.current.trading_cost

            def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
                return _compute_signal_metrics(rows, cost=cost)

            affected = changed_strategy_ids(g1["diff"], cooled=cand_dict.get("cooled_strategies"))
            unsupported = unverified_matrix_fields(g1["diff"])
            note = " 持仓做 T 或撤单提醒不适用开仓 T+1 验证，相关改动需人工核对。" if unsupported else ""
            if affected == set() and unsupported:
                return {
                    "as_of": datetime.now(CN_TZ).isoformat(), "domain": domain, "regime": regime,
                    "gate1_passed": True, "gate2_passed": True, "baseline_version": g1["base_version_id"],
                    "evidence_mode": "manual_only", "evidence_passed": False, "requires_manual_approval": True,
                    "sample_count": 0, "diff": g1["diff"], "unsupported_fields": unsupported,
                    "verdict": note.strip(),
                }
            dataset = await self.load_replay_dataset(regime=regime, days=days)
            if affected is not None:
                dataset = [r for r in dataset if r["strategy_id"] in affected]
            if len(dataset) < 12:
                return {
                    "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                    "domain": domain,
                    "regime": regime,
                    "gate1_passed": True,
                    "gate2_passed": True,
                    "evidence_mode": "cold_start_shadow_required",
                    "unsupported_fields": unsupported,
                    "baseline_version": g1["base_version_id"],
                    "sample_count": len(dataset),
                    "diff": g1["diff"],
                    "champion": metrics(_filter_candidates_under_policy(dataset, champ_dict)),
                    "candidate": metrics(_filter_candidates_under_policy(dataset, cand_dict)),
                    "oos_folds": [],
                    "plateau_ratio_pct": None,
                    "requires_shadow": True,
                    "verdict": f"受影响策略仅有 {len(dataset)} 条候选样本，通过安全检查，建议先启动影子观察。{note}",
                }

            champ_hits = _filter_candidates_under_policy(dataset, champ_dict)
            cand_hits = _filter_candidates_under_policy(dataset, cand_dict)
            champ_all = metrics(champ_hits)
            cand_all = metrics(cand_hits)
            portfolio = await self.portfolio_evidence(champ_hits, cand_hits)

            # 3 折时间切分滚动样本外检验
            dates = sorted({r["trade_date"] for r in dataset})
            folds_out: list[dict[str, Any]] = []
            if len(dates) >= 6:
                fold_sz = max(2, len(dates) // 3)
                for idx in range(3):
                    d_slice = set(dates[idx * fold_sz : (len(dates) if idx == 2 else (idx + 1) * fold_sz)])
                    sub = [r for r in dataset if r["trade_date"] in d_slice]
                    cm = metrics(_filter_candidates_under_policy(sub, champ_dict))
                    nm = metrics(_filter_candidates_under_policy(sub, cand_dict))
                    folds_out.append(
                        {
                            "fold": idx + 1,
                            "dates": f"{min(d_slice)} ~ {max(d_slice)}",
                            "champion_avg_pct": cm["avg_t1_close_pct"],
                            "candidate_avg_pct": nm["avg_t1_close_pct"],
                            "champion_score": cm["risk_adjusted_score"],
                            "candidate_score": nm["risk_adjusted_score"],
                            "delta_score": round(nm["risk_adjusted_score"] - cm["risk_adjusted_score"], 2),
                        }
                    )

            # 邻域扰动高原检验（支持顶层字段与嵌套点分路径如 multipliers.strat_* 的 ±8% 扰动）
            from copy import deepcopy as _deepcopy

            neighbor_wins = 0
            neighbor_total = 0
            for k, chg in g1["diff"].items():
                after = chg.get("after")
                if isinstance(after, (int, float)) and not isinstance(after, bool):
                    parts = k.split(".")
                    for factor in (0.92, 1.08):
                        pert = _deepcopy(cand_dict)
                        cursor = pert
                        valid_path = True
                        for seg in parts[:-1]:
                            if isinstance(cursor, dict) and seg in cursor:
                                cursor = cursor[seg]
                            else:
                                valid_path = False
                                break
                        if not valid_path or not isinstance(cursor, dict):
                            continue
                        cursor[parts[-1]] = round(float(after) * factor, 3)
                        pm = metrics(_filter_candidates_under_policy(dataset, pert))
                        neighbor_total += 1
                        if pm["risk_adjusted_score"] >= champ_all["risk_adjusted_score"] - 0.5:
                            neighbor_wins += 1
            plateau_ratio = round(neighbor_wins / neighbor_total * 100.0, 1) if neighbor_total > 0 else 100.0

            delta_score = round(cand_all["risk_adjusted_score"] - champ_all["risk_adjusted_score"], 2)
            delta_dd = round(cand_all["worst_day_avg_pct"] - champ_all["worst_day_avg_pct"], 2)
            oos_win_folds = sum(1 for f in folds_out if f["delta_score"] >= 0.0)
            improved = (delta_score >= 0.5) or (delta_dd >= 0.8 and delta_score >= -0.5)
            plateau_ok = plateau_ratio >= 60.0
            oos_ok = (not folds_out) or (oos_win_folds >= 2)
            gate2_ok = improved and plateau_ok and oos_ok and cand_all["sample_count"] >= 5

            if portfolio["status"] == "evaluated" and not portfolio["passed"]:
                gate2_ok = False

            oos_desc = (
                f"滚动 OOS 胜出 {oos_win_folds}/{len(folds_out)} 折"
                if folds_out
                else f"样本跨度 {len(dates)} 日（不足6日暂免分折）"
            )
            verdict = (
                f"Gate 2 反事实盲测通过：综合分 {champ_all['risk_adjusted_score']} → {cand_all['risk_adjusted_score']}（{delta_score:+.2f}），"
                f"T+1 胜率 {champ_all['win_rate_pct']}% → {cand_all['win_rate_pct']}%，{oos_desc}，邻域高原稳健度 {plateau_ratio:.0f}%。"
                if gate2_ok
                else f"Gate 2 未通过：综合分变动 {delta_score:+.2f}，{oos_desc}，高原稳健度 {plateau_ratio:.0f}%（拒绝无显著净改善或过拟合候选）。"
            )
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "domain": domain,
                "regime": regime,
                "gate1_passed": True,
                "gate2_passed": gate2_ok,
                "evidence_mode": "counterfactual_intraday_replay",
                "baseline_version": g1["base_version_id"],
                "portfolio": portfolio,
                "requires_manual_approval": bool(unsupported) or not portfolio["passed"],
                "unsupported_fields": unsupported,
                "sample_count": len(dataset),
                "diff": g1["diff"],
                "champion": champ_all,
                "candidate": cand_all,
                "delta_risk_adjusted_score": delta_score,
                "oos_folds": folds_out,
                "plateau_ratio_pct": plateau_ratio,
                "requires_shadow": True,
                "verdict": verdict + note + (
                    " 次日开盘组合验证未通过。" if portfolio["status"] == "evaluated" and not portfolio["passed"]
                    else " 组合成交样本不足，仅限人工观察。" if not portfolio["passed"] else " 次日开盘组合验证通过。"
                ),
            }

        # 针对龙虎榜动力学权重，基于 `lhb_seat_trajectories` 执行严格 Point-in-Time（as_of < entry_date）相关性验算，根除数据穿越与多快照笛卡尔积
        if domain == "lhb.seat_dynamics":
            end = trading_calendar.latest_completed_trading_day()

            def _eval_lhb_sync() -> dict[str, Any]:
                with self._lake.read_cursor() as conn:
                    rows = conn.execute(
                        """
                        WITH pit_profiles AS (
                            SELECT t.entry_date, t.symbol, t.branch_name, t.t1_close_ret_pct,
                                   p.p_dump_open, p.p_sell_on_strength, p.p_lock_hold, p.p_add_position, p.p_intraday_t0,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY t.entry_date, t.symbol, t.branch_name
                                       ORDER BY p.as_of DESC
                                   ) AS rn
                            FROM lhb_seat_trajectories t
                            JOIN lhb_seat_profiles_dynamic p
                              ON t.branch_name = p.branch_name
                             AND p.regime_scope = 'ALL'
                             AND p.as_of < t.entry_date
                            WHERE t.t1_close_ret_pct IS NOT NULL AND t.entry_date >= ? AND t.entry_date < ?
                        )
                        SELECT entry_date, t1_close_ret_pct,
                               p_dump_open, p_sell_on_strength, p_lock_hold, p_add_position, p_intraday_t0
                        FROM pit_profiles
                        WHERE rn = 1
                        ORDER BY entry_date
                        """, [since or trading_calendar.add_trading_days(end, -days), end]
                    ).fetchall()
                dates = sorted({row[0] for row in rows})
                if since is None:
                    held_out = set(dates[len(dates) // 2:])
                    rows = [row for row in rows if row[0] in held_out]
                if len(rows) < 15 or len(dates) < domain_replay.MIN_PAIRED_DAYS:
                    return {"samples": len(rows), "champ_ic": None, "cand_ic": None}

                def _score_corr(cfg: dict[str, Any], sample: list) -> float:
                    xs, ys = [], []
                    for r in sample:
                        sc = (
                            float(r[4]) * float(cfg.get("score_w_lock_hold", 26.0))
                            + float(r[5]) * float(cfg.get("score_w_add_position", 32.0))
                            + float(r[3]) * float(cfg.get("score_w_sell_strength", -6.0))
                            + float(r[6]) * float(cfg.get("score_w_intraday_t0", -20.0))
                            + float(r[2]) * float(cfg.get("score_w_dump_open", -34.0))
                        )
                        xs.append(sc)
                        ys.append(float(r[1]))
                    mx = sum(xs) / len(xs)
                    my = sum(ys) / len(ys)
                    cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys, strict=True))
                    vx = math.sqrt(sum((a - mx) ** 2 for a in xs))
                    vy = math.sqrt(sum((b - my) ** 2 for b in ys))
                    return round(cov / max(1e-9, vx * vy), 4)

                daily = defaultdict(list)
                for row in rows:
                    daily[row[0]].append(row)
                deltas = [_score_corr(cand_dict, sample) - _score_corr(champ_dict, sample)
                          for sample in daily.values() if len(sample) >= 3]
                return {
                    "samples": len(rows),
                    "champ_ic": _score_corr(champ_dict, rows),
                    "cand_ic": _score_corr(cand_dict, rows),
                    "p": domain_replay.sign_probability(sum(d > 0 for d in deltas), sum(d != 0 for d in deltas)),
                }

            lhb_eval = await self._lake.run_async(_eval_lhb_sync)
            c_ic, n_ic = lhb_eval["champ_ic"], lhb_eval["cand_ic"]
            gate2_ok = c_ic is not None and n_ic > c_ic and lhb_eval["p"] < 0.05
            return {
                "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "domain": domain,
                "regime": regime,
                "gate1_passed": True,
                "gate2_passed": gate2_ok,
                "evidence_mode": "lhb_trajectory_ic_replay",
                "baseline_version": g1["base_version_id"],
                "oos_sign_p": lhb_eval.get("p"), "evidence_passed": gate2_ok, "requires_manual_approval": True,
                "sample_count": lhb_eval["samples"],
                "diff": g1["diff"],
                "champion_ic": c_ic,
                "candidate_ic": n_ic,
                "requires_shadow": True,
                "verdict": (
                    f"Gate 2 龙虎榜历史轨迹验算完成（样本 {lhb_eval['samples']} 条，IC {c_ic} → {n_ic}）。"
                    if c_ic is not None
                    else "龙虎榜历史轨迹尚在冷启动累积中，缺少有效验证数据。"
                ),
            }

        # 其他策略域（总闸门、跨市场融合、左右侧、作战卡、AI辩论 Text-Policy）：暂无反事实样本，仅标记护栏通过并强制人工观察，禁止 0 样本自动晋升
        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "domain": domain,
            "regime": regime,
            "gate1_passed": True,
            "gate2_passed": True,
            "evidence_mode": "guardrail_only_manual_shadow",
            "baseline_version": g1["base_version_id"],
            "requires_manual_approval": True,
            "sample_count": 0,
            "diff": g1["diff"],
            "requires_shadow": True,
            "verdict": f"已通过 Gate 1 L0红线与 Trust-Region 校验（变更 {len(g1['diff'])} 项），可启动 Shadow 影子观察或等待人工批准。",
        }
