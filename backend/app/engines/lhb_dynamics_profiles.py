from __future__ import annotations

from typing import Any

from .lhb_dynamics_common import (
    ACTION_KEYS,
    ACTION_LABELS,
    CATEGORY_PRIORS,
    _infer_seat_category_prior,
    infer_seat_archetype,
)


class LhbDynamicsEngineProfilesMixin:
    # =========================================================================
    # 查询与单股多席位博弈推演接口（供前端、复盘引擎、盘中策略与 AI Agent 调用）
    # =========================================================================
    async def list_dynamic_seat_profiles(
        self,
        *,
        regime: str = "ALL",
        only_drifted: bool = False,
        keyword: str = "",
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        """返回最新全市场动态席位五态画像排行（附样本置信度、预期溢价与风格漂移告警）。"""
        policy = self._get_policy("ALL")
        m0 = float(policy.bayes_prior_strength)
        kw = keyword.strip()

        def _query() -> list[dict[str, Any]]:
            with self._lake.read_cursor() as conn:
                latest_row = conn.execute(
                    "SELECT MAX(as_of) FROM lhb_seat_profiles_dynamic WHERE regime_scope = ?",
                    [regime],
                ).fetchone()
                if not latest_row or latest_row[0] is None:
                    if regime != "ALL":
                        latest_row = conn.execute(
                            "SELECT MAX(as_of) FROM lhb_seat_profiles_dynamic WHERE regime_scope = 'ALL'"
                        ).fetchone()
                        use_scope = "ALL"
                    else:
                        return []
                else:
                    use_scope = regime
                if not latest_row or latest_row[0] is None:
                    return []
                as_of_d = latest_row[0]
                sql = """
                    SELECT branch_name, CAST(as_of AS VARCHAR), regime_scope, effective_samples,
                           observed_samples, avg_buy_wan, pref_20cm_ratio, pref_cap_mv_yi,
                           p_dump_open, p_sell_on_strength, p_lock_hold, p_add_position, p_intraday_t0,
                           exp_t1_open_pct, exp_t1_high_pct, exp_t1_fade_pct, exp_t1_seal_rate, exp_t3_ret_pct,
                           drift_js_divergence, drift_alert_flag, inferred_archetype
                    FROM lhb_seat_profiles_dynamic
                    WHERE as_of = ? AND regime_scope = ?
                """
                params: list[Any] = [as_of_d, use_scope]
                if only_drifted:
                    sql += " AND drift_alert_flag = TRUE"
                if kw:
                    sql += " AND branch_name LIKE ?"
                    params.append(f"%{kw}%")
                sql += " ORDER BY effective_samples DESC LIMIT ?"
                params.append(max(1, min(limit, 300)))
                rows = conn.execute(sql, params).fetchall()

            out: list[dict[str, Any]] = []
            for r in rows:
                obs_n = float(r[4] or 0.0)
                conf = round(obs_n / (obs_n + m0), 3) if (obs_n + m0) > 0 else 0.0
                probs = {
                    "dump_open": round(float(r[8]), 4),
                    "sell_on_strength": round(float(r[9]), 4),
                    "lock_hold": round(float(r[10]), 4),
                    "add_position": round(float(r[11]), 4),
                    "intraday_t0": round(float(r[12]), 4),
                }
                dom_k = max(probs, key=lambda k: probs[k])
                out.append(
                    {
                        "branch_name": str(r[0]),
                        "as_of": str(r[1]),
                        "regime_scope": str(r[2]),
                        "effective_samples": round(float(r[3] or 0.0), 1),
                        "observed_samples": round(obs_n, 1),
                        "confidence": conf,
                        "avg_buy_wan": round(float(r[5] or 0.0), 1),
                        "pref_20cm_ratio": round(float(r[6] or 0.0), 1),
                        "pref_cap_mv_yi": round(float(r[7] or 0.0), 1),
                        "action_probs": probs,
                        "dominant_action": dom_k,
                        "dominant_label": ACTION_LABELS[dom_k],
                        "exp_t1_open_pct": r[13],
                        "exp_t1_high_pct": r[14],
                        "exp_t1_fade_pct": r[15],
                        "exp_t1_seal_rate": r[16],
                        "exp_t3_ret_pct": r[17],
                        "drift_js_divergence": round(float(r[18] or 0.0), 3),
                        "drift_alert_flag": bool(r[19]),
                        "inferred_archetype": str(r[20] or ""),
                    }
                )
            return out

        return await self._lake.run_async(_query)

    async def get_branch_deep_profile(self, branch_name: str, limit: int = 30) -> dict[str, Any]:
        """查询单个营业部的全维度动力学画像、分周期对比、协同军团关系与近期真实跨日战役。"""
        target = branch_name.strip()
        if not target:
            raise ValueError("营业部名称不能为空")
        policy = self._get_policy("ALL")
        m0 = float(policy.bayes_prior_strength)

        def _query() -> dict[str, Any]:
            with self._lake.read_cursor() as conn:
                # 支持精确或模糊命中最新画像
                exact = conn.execute(
                    """
                    SELECT branch_name FROM lhb_seat_profiles_dynamic
                    WHERE branch_name = ? LIMIT 1
                    """,
                    [target],
                ).fetchone()
                resolved_name = str(exact[0]) if exact else ""
                if not resolved_name:
                    fuzzy = conn.execute(
                        """
                        SELECT branch_name FROM lhb_seat_profiles_dynamic
                        WHERE branch_name LIKE ?
                        ORDER BY effective_samples DESC LIMIT 1
                        """,
                        [f"%{target}%"],
                    ).fetchone()
                    resolved_name = str(fuzzy[0]) if fuzzy else target

                prof_rows = conn.execute(
                    """
                    SELECT CAST(as_of AS VARCHAR), regime_scope, effective_samples, observed_samples,
                           avg_buy_wan, pref_20cm_ratio, pref_cap_mv_yi,
                           p_dump_open, p_sell_on_strength, p_lock_hold, p_add_position, p_intraday_t0,
                           exp_t1_open_pct, exp_t1_high_pct, exp_t1_fade_pct, exp_t1_seal_rate, exp_t3_ret_pct,
                           drift_js_divergence, drift_alert_flag, inferred_archetype
                    FROM lhb_seat_profiles_dynamic
                    WHERE branch_name = ?
                    QUALIFY ROW_NUMBER() OVER (PARTITION BY regime_scope ORDER BY as_of DESC) = 1
                    """,
                    [resolved_name],
                ).fetchall()

                traj_rows = conn.execute(
                    """
                    SELECT CAST(entry_date AS VARCHAR), symbol, entry_buy_amount, entry_net_amount,
                           entry_board_type, entry_regime, t1_listed, t1_buy_amount, t1_sell_amount,
                           t1_open_ret_pct, t1_high_ret_pct, t1_close_ret_pct, t1_intraday_fade,
                           t3_close_ret_pct, observed_action
                    FROM lhb_seat_trajectories
                    WHERE branch_name = ?
                    ORDER BY entry_date DESC
                    LIMIT ?
                    """,
                    [resolved_name, max(5, min(limit, 80))],
                ).fetchall()

                co_rows = conn.execute(
                    """
                    SELECT branch_a, branch_b, co_buy_count, pmi_score, same_exit_ratio,
                           co_t1_open_avg, co_t1_close_avg, synergy_alpha_pct, relation_tag
                    FROM lhb_seat_cooccurrence
                    WHERE (branch_a = ? OR branch_b = ?)
                      AND as_of = (SELECT MAX(as_of) FROM lhb_seat_cooccurrence)
                    ORDER BY co_buy_count DESC, pmi_score DESC
                    LIMIT 15
                    """,
                    [resolved_name, resolved_name],
                ).fetchall()

            by_regime: dict[str, dict[str, Any]] = {}
            for r in prof_rows:
                obs_n = float(r[3] or 0.0)
                probs = {
                    "dump_open": round(float(r[7]), 4),
                    "sell_on_strength": round(float(r[8]), 4),
                    "lock_hold": round(float(r[9]), 4),
                    "add_position": round(float(r[10]), 4),
                    "intraday_t0": round(float(r[11]), 4),
                }
                by_regime[str(r[1])] = {
                    "as_of": str(r[0]),
                    "regime_scope": str(r[1]),
                    "effective_samples": round(float(r[2] or 0.0), 1),
                    "observed_samples": round(obs_n, 1),
                    "confidence": round(obs_n / (obs_n + m0), 3),
                    "avg_buy_wan": round(float(r[4] or 0.0), 1),
                    "pref_20cm_ratio": round(float(r[5] or 0.0), 1),
                    "pref_cap_mv_yi": round(float(r[6] or 0.0), 1),
                    "action_probs": probs,
                    "exp_t1_open_pct": r[12],
                    "exp_t1_high_pct": r[13],
                    "exp_t1_fade_pct": r[14],
                    "exp_t1_seal_rate": r[15],
                    "exp_t3_ret_pct": r[16],
                    "drift_js_divergence": round(float(r[17] or 0.0), 3),
                    "drift_alert_flag": bool(r[18]),
                    "inferred_archetype": str(r[19] or ""),
                }

            all_prof = by_regime.get("ALL")
            if all_prof is None:
                # 尚无本地历史轨迹时，输出基于类别先验的冷启动基线
                cat = _infer_seat_category_prior(resolved_name)
                prior = CATEGORY_PRIORS.get(cat, CATEGORY_PRIORS["normal_branch"])
                probs = {k: round(prior[i], 4) for i, k in enumerate(ACTION_KEYS)}
                all_prof = {
                    "as_of": "",
                    "regime_scope": "ALL",
                    "effective_samples": 0.0,
                    "observed_samples": 0.0,
                    "confidence": 0.0,
                    "avg_buy_wan": 0.0,
                    "pref_20cm_ratio": 0.0,
                    "pref_cap_mv_yi": 0.0,
                    "action_probs": probs,
                    "exp_t1_open_pct": None,
                    "exp_t1_high_pct": None,
                    "exp_t1_fade_pct": None,
                    "exp_t1_seal_rate": None,
                    "exp_t3_ret_pct": None,
                    "drift_js_divergence": 0.0,
                    "drift_alert_flag": False,
                    "inferred_archetype": f"先验基线({infer_seat_archetype(probs)})",
                }

            partners = [
                {
                    "partner_branch": str(r[1]) if str(r[0]) == resolved_name else str(r[0]),
                    "co_buy_count": int(r[2] or 0),
                    "pmi_score": round(float(r[3] or 0.0), 2),
                    "same_exit_ratio": round(float(r[4] or 0.0) * 100.0, 1),
                    "co_t1_open_avg": r[5],
                    "co_t1_close_avg": r[6],
                    "synergy_alpha_pct": r[7],
                    "relation_tag": str(r[8] or "normal_co"),
                }
                for r in co_rows
            ]

            recent_trades = [
                {
                    "entry_date": str(r[0]),
                    "symbol": str(r[1]),
                    "entry_buy_wan": round(float(r[2] or 0.0) / 1e4, 1),
                    "entry_net_wan": round(float(r[3] or 0.0) / 1e4, 1),
                    "board_type": str(r[4] or ""),
                    "regime": str(r[5] or "ALL"),
                    "t1_listed": bool(r[6]),
                    "t1_buy_wan": round(float(r[7] or 0.0) / 1e4, 1),
                    "t1_sell_wan": round(float(r[8] or 0.0) / 1e4, 1),
                    "t1_open_ret_pct": r[9],
                    "t1_high_ret_pct": r[10],
                    "t1_close_ret_pct": r[11],
                    "t1_intraday_fade": r[12],
                    "t3_close_ret_pct": r[13],
                    "observed_action": str(r[14] or "UNOBSERVED_CENSORED"),
                }
                for r in traj_rows
            ]

            return {
                "branch_name": resolved_name,
                "profile": all_prof,
                "by_regime": by_regime,
                "partners": partners,
                "recent_trajectories": recent_trades,
            }

        return await self._lake.run_async(_query)
