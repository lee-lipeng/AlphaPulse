from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np

else:
    np = lazy_module("numpy")



class TradeAdvisorEngineRiskMixin:
    @classmethod
    def compute_portfolio_quant_risk_deterministic(
        cls,
        *,
        positions: list[dict[str, Any]],
        total_capital: float,
        bars_map: dict[str, Any] | None = None,
        bench_df: Any = None,
        regime_cap_pct: float = 70.0,
    ) -> dict[str, Any]:
        """纯函数版组合真·风控 2.0 核算（便于直接单测与买前体检复用）。"""
        bars_map = bars_map or {}
        cap = max(1.0, float(total_capital or 0.0))
        total_mv = sum(float(p.get("market_value") or 0.0) for p in positions)
        total_pnl = sum(float(p.get("unrealized_pnl") or 0.0) for p in positions)
        invested_pct = round(total_mv / cap * 100.0, 1)
        profit_cushion_pct = round(total_pnl / cap * 100.0, 2)
        gate_cap = max(0.0, min(100.0, float(regime_cap_pct)))

        # 1. Portfolio Heat（组合总止损在险风险：若全部持仓同时触及止损，总资金最大回撤%）
        per_pos_heat: list[dict[str, Any]] = []
        total_risk_yuan = 0.0
        stop_missing_cnt = 0
        for p in positions:
            sym = str(p.get("symbol") or "")
            name = str(p.get("name") or sym)
            mv = float(p.get("market_value") or 0.0)
            shares = float(p.get("shares") or 0.0)
            mkt_px = float(p.get("market_price") or p.get("avg_cost") or 0.0)
            stop_px = p.get("stop_loss")
            if stop_px is not None and float(stop_px) > 0 and mkt_px > 0 and shares > 0:
                risk_yuan = max(0.0, (mkt_px - float(stop_px)) * shares)
                missing = False
            else:
                # 未设硬止损按默认 7% 波动风险计提，并提示补全止损位
                risk_yuan = max(0.0, mv * 0.07)
                missing = True
                stop_missing_cnt += 1
            total_risk_yuan += risk_yuan
            per_pos_heat.append(
                {
                    "symbol": sym,
                    "name": name,
                    "risk_yuan": round(risk_yuan, 2),
                    "risk_pct_of_capital": round(risk_yuan / cap * 100.0, 2),
                    "stop_missing": missing,
                }
            )

        portfolio_heat_pct = round(total_risk_yuan / cap * 100.0, 2)
        heat_level = (
            "red"
            if portfolio_heat_pct >= 6.0
            else ("yellow" if portfolio_heat_pct >= 4.0 else "green")
        )

        # 2. 基于 DuckDB 实算近 60 日收益率相关性矩阵、组合 Realized Beta 与历史 VaR(95%)
        ret_by_sym: dict[str, dict[str, float]] = {}
        name_by_sym: dict[str, str] = {}
        weight_by_sym: dict[str, float] = {}
        for p in positions:
            sym = str(p.get("symbol") or "")
            if not sym:
                continue
            name_by_sym[sym] = str(p.get("name") or sym)
            weight_by_sym[sym] = weight_by_sym.get(sym, 0.0) + float(p.get("market_value") or 0.0) / cap
            if sym in bars_map and sym not in ret_by_sym:
                rs = cls._extract_return_series(bars_map[sym])
                if len(rs) >= 15:
                    ret_by_sym[sym] = rs

        corr_syms = [sym for sym in weight_by_sym if sym in ret_by_sym]
        total_weight = sum(weight_by_sym.values())
        covered_weight = sum(weight_by_sym[sym] for sym in corr_syms)
        history_coverage_pct = 100.0 * covered_weight / total_weight if total_weight > 0 else 0.0
        corr_names = [name_by_sym[s] for s in corr_syms]
        corr_matrix: list[list[float | None]] = []
        high_corr_pairs: list[dict[str, Any]] = []

        for i, sa in enumerate(corr_syms):
            row_vals: list[float | None] = []
            ra = ret_by_sym[sa]
            for j, sb in enumerate(corr_syms):
                if i == j:
                    row_vals.append(1.0)
                    continue
                rb = ret_by_sym[sb]
                common_d = sorted(set(ra.keys()) & set(rb.keys()))[-60:]
                if len(common_d) < 15:
                    row_vals.append(None)
                    continue
                va = np.asarray([ra[d] for d in common_d], dtype=np.float64)
                vb = np.asarray([rb[d] for d in common_d], dtype=np.float64)
                sa_std = float(np.std(va))
                sb_std = float(np.std(vb))
                if sa_std <= 1e-10 or sb_std <= 1e-10:
                    corr_v = 0.0
                else:
                    corr_v = float(np.corrcoef(va, vb)[0, 1])
                    if np.isnan(corr_v) or np.isinf(corr_v):
                        corr_v = 0.0
                corr_r = round(corr_v, 2)
                row_vals.append(corr_r)
                if j > i and corr_r >= 0.72:
                    high_corr_pairs.append(
                        {
                            "sym_a": sa,
                            "name_a": name_by_sym[sa],
                            "sym_b": sb,
                            "name_b": name_by_sym[sb],
                            "corr": corr_r,
                        }
                    )
            corr_matrix.append(row_vals)
        high_corr_pairs.sort(key=lambda x: x["corr"], reverse=True)

        # 计算真实历史组合收益序列 → 95% 历史单日 VaR & 相对沪深 300 Realized Beta
        method = "insufficient_history"
        var_95_pct: float | None = None
        daily_vol_pct: float | None = None
        portfolio_beta: float | None = None
        if corr_syms:
            all_dates_union = sorted({d for s in corr_syms for d in ret_by_sym[s].keys()})[-60:]
            port_rets_by_date: dict[str, float] = {}
            for d in all_dates_union:
                day_r = 0.0
                covered_w = 0.0
                for s in corr_syms:
                    rv = ret_by_sym[s].get(d)
                    if rv is not None:
                        day_r += weight_by_sym[s] * rv
                        covered_w += weight_by_sym[s]
                # Missing positive-weight histories are not cash; only use coverage-complete days.
                if total_weight > 0 and covered_w >= total_weight - 1e-9:
                    port_rets_by_date[d] = day_r
            if len(port_rets_by_date) >= 15:
                method = "duckdb_realized"
                p_arr = np.asarray(list(port_rets_by_date.values()), dtype=np.float64)
                daily_vol_pct = round(float(np.std(p_arr, ddof=1)) * 100.0, 2)
                p05 = float(np.percentile(p_arr, 5))
                var_95_pct = round(abs(min(0.0, p05)) * 100.0, 2)

                bench_rets = cls._extract_return_series(bench_df)
                if bench_rets:
                    b_common = sorted(set(port_rets_by_date.keys()) & set(bench_rets.keys()))[-60:]
                    if len(b_common) >= 15:
                        pa = np.asarray([port_rets_by_date[d] for d in b_common], dtype=np.float64)
                        ba = np.asarray([bench_rets[d] for d in b_common], dtype=np.float64)
                        b_var = float(np.var(ba, ddof=1))
                        if b_var > 1e-10:
                            cov = float(np.cov(pa, ba, ddof=1)[0, 1])
                            portfolio_beta = round(cov / b_var, 2)

        # 3. 渐进式仓位暴露（Progressive Exposure — Minervini 顺风扩仓 / 逆风缩仓原则）
        if not positions:
            rec_max = round(min(gate_cap, 30.0), 1)
            prog_stage = "空仓试错先锋期"
            prog_tone = "accent"
            prog_guidance = (
                f"当前空仓起步：建议先用 ≤{rec_max:.0f}% 先锋仓验证赚钱效应，切忌一次性打满。"
            )
        elif portfolio_heat_pct >= 6.0:
            rec_max = round(invested_pct, 1)
            prog_stage = "在险风险超载 · 冻结扩仓"
            prog_tone = "danger"
            prog_guidance = (
                f"组合总止损在险风险达 {portfolio_heat_pct:.1f}%（突破 6% 红线），"
                "严禁继续加仓，优先收紧止损或减仓降低总热度。"
            )
        elif profit_cushion_pct < -0.5 and invested_pct >= 25.0:
            rec_max = round(min(gate_cap, max(20.0, invested_pct - 10.0)), 1)
            prog_stage = "逆风浮亏收缩期"
            prog_tone = "warn"
            prog_guidance = (
                f"现有持仓处于浮亏状态（浮盈安全垫 {profit_cushion_pct:+.2f}%），"
                "严禁逆势摊平加仓，先去弱留强待仓位转正后再扩仓。"
            )
        elif profit_cushion_pct >= 2.0 and portfolio_heat_pct < 4.5:
            rec_max = round(gate_cap, 1)
            prog_stage = "顺风浮盈扩仓期"
            prog_tone = "ok"
            prog_guidance = (
                f"已有 {profit_cushion_pct:+.2f}% 浮盈安全垫且在险风险仅 {portfolio_heat_pct:.1f}%，"
                f"允许围绕主线顺势扩仓至大盘闸门上限 {rec_max:.0f}%。"
            )
        else:
            rec_max = round(min(gate_cap, max(invested_pct, 50.0)), 1)
            prog_stage = "底仓稳健观察期"
            prog_tone = "accent"
            prog_guidance = (
                f"当前仓位 {invested_pct:.1f}% / 安全垫 {profit_cushion_pct:+.2f}%，"
                f"建议在 {rec_max:.0f}% 以内精选核心，待底仓拉出利润并上移保本止损后再扩仓。"
            )

        incremental_budget_pct = round(max(0.0, rec_max - invested_pct), 1)
        return {
            "method": method,
            "window_days": 60,
            "history_coverage_pct": round(history_coverage_pct, 1),
            "portfolio_heat_pct": portfolio_heat_pct,
            "total_risk_yuan": round(total_risk_yuan, 2),
            "heat_level": heat_level,
            "stop_missing_count": stop_missing_cnt,
            "per_position_heat": per_pos_heat,
            "daily_vol_pct": daily_vol_pct,
            "var_95_pct": var_95_pct,
            "portfolio_beta": portfolio_beta,
            "correlation_matrix": {
                "symbols": corr_syms,
                "names": corr_names,
                "matrix": corr_matrix,
            },
            "high_corr_pairs": high_corr_pairs,
            "progressive_exposure": {
                "invested_pct": invested_pct,
                "profit_cushion_pct": profit_cushion_pct,
                "gate_cap_pct": round(gate_cap, 1),
                "recommended_max_exposure_pct": rec_max,
                "incremental_budget_pct": incremental_budget_pct,
                "stage_label": prog_stage,
                "tone": prog_tone,
                "guidance": prog_guidance,
            },
        }
