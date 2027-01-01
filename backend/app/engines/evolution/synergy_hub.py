"""AEE v5.0 全域跨模块协同自进化中枢（CrossModuleEvolutionHub）。

彻底终结旧版仅局限于 `intraday.strategy_matrix` 单域微调的“孤岛进化”局面，
将全系统核心业务模块的真实运行反馈接入统一观测与跨模块复合假设生成闭环：
1. 真实交割单行为绩效（R-Multiple / 洗盘打损 / 止损宽度）→ 反哺 `advisor.trade_plan` & `trend.left_right`；
2. 本地数据湖横截面滚动因子 RankIC → 反哺 `screener.factor_weights`（第 9 策略域）；
3. 龙虎榜五态席位漂移与协同图谱 → 反哺 `lhb.seat_dynamics`；
4. 同周期看多研报的 T+5 均收与配对宽基差值用于提议调整技术和风控角色权重。
5. 资讯 S/A 级催化与自动化预警噪声比 → 输出全域精确率遥测与降噪建议；
6. 跨市场六层融合与全源决策台账 → 汇总全域多引擎超额贡献图谱。
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_registry import (
    AiDebateTextPolicy,
    LhbSeatDynamicsPolicy,
    PolicyRegistry,
    ScreenerFactorWeightsPolicy,
    TradeAdvisorPolicy,
)
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    DailyBattlePlanItem,
    DecisionSignalRecord,
    NewsArticle,
    NotifyLog,
    TradeExecution,
)

from .feedback import calibrate_reports, load_benchmark_closes, mature_reports


def _spearman_corr(xs: list[float], ys: list[float]) -> float | None:
    """轻量纯 Python Spearman 秩相关系数（无外部重依赖，支持横截面因子 RankIC 计算）。"""
    n = len(xs)
    if n < 8 or n != len(ys):
        return None

    def _ranks(vals: list[float]) -> list[float]:
        indexed = sorted(enumerate(vals), key=lambda p: p[1])
        ranks = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
                j += 1
            avg_r = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                ranks[indexed[k][0]] = avg_r
            i = j + 1
        return ranks

    rx = _ranks(xs)
    ry = _ranks(ys)
    mx = sum(rx) / n
    my = sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    dx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    dy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if dx <= 1e-9 or dy <= 1e-9:
        return None
    return round(num / (dx * dy), 4)


class CrossModuleEvolutionHub:
    """AEE v5.0 全域多模块协同观测与复合进化假设生成中枢。"""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        lake: MarketDataLake,
        policy_registry: PolicyRegistry,
    ) -> None:
        self._db = db
        self._lake = lake
        self._policy = policy_registry

    async def collect_portfolio_behavior_signals(self, *, days: int = 60) -> dict[str, Any]:
        """模块 1：从真实交割单与作战计划合规记录提取个性化风控行为信号。"""
        cutoff = (datetime.now(CN_TZ).date() - timedelta(days=days)).isoformat()
        async with self._db.read_session() as sess:
            exec_rows = (
                await sess.execute(
                    select(TradeExecution)
                    .where(TradeExecution.trade_date >= cutoff)
                    .order_by(desc(TradeExecution.trade_date))
                    .limit(200)
                )
            ).scalars().all()
            plan_rows = (
                await sess.execute(
                    select(DailyBattlePlanItem)
                    .where(DailyBattlePlanItem.trade_date >= cutoff)
                    .limit(200)
                )
            ).scalars().all()

        sells = [e for e in exec_rows if e.side == "sell" and e.realized_pnl_pct is not None]
        pnl_vals = [float(e.realized_pnl_pct or 0.0) for e in sells]
        wins = [x for x in pnl_vals if x > 0]
        losses = [x for x in pnl_vals if x < 0]
        avg_win = round(sum(wins) / len(wins), 2) if wins else 0.0
        avg_loss = round(sum(losses) / len(losses), 2) if losses else 0.0
        win_rate = round(len(wins) / len(pnl_vals) * 100.0, 1) if pnl_vals else None
        rr_ratio = round(avg_win / abs(avg_loss), 2) if (wins and losses and abs(avg_loss) > 0.1) else None

        # 计划合规统计：进入持仓或严守放弃/止损的比例
        total_plans = len(plan_rows)
        followed = sum(1 for p in plan_rows if p.status in ("entered", "stopped", "auction_fail", "abandoned"))
        compliance_pct = round(followed / total_plans * 100.0, 1) if total_plans > 0 else None

        return {
            "module": "portfolio_analytics",
            "label": "真实交割单与作战计划行为",
            "sample_count": len(pnl_vals),
            "win_rate_pct": win_rate,
            "avg_win_pct": avg_win,
            "avg_loss_pct": avg_loss,
            "payoff_ratio": rr_ratio,
            "battle_plan_count": total_plans,
            "plan_compliance_pct": compliance_pct,
            "connected": True,
        }

    async def collect_factor_ic_signals(self, *, lookback_days: int = 35) -> dict[str, Any]:
        """模块 2：从本地 DuckDB 数据湖滚动计算全市场横截面核心因子 RankIC，驱动选股权重演化。"""

        def _calc_sync() -> dict[str, Any]:
            cur = self._lake.read_cursor()
            try:
                cutoff = (datetime.now(CN_TZ).date() - timedelta(days=lookback_days + 25)).isoformat()
                rows = cur.execute(
                    """
                    SELECT symbol, CAST(trade_date AS VARCHAR) AS td, close, volume, turnover_rate
                    FROM daily_bars
                    WHERE trade_date >= ? AND close > 0
                    ORDER BY symbol, trade_date ASC
                    """,
                    [cutoff],
                ).fetchall()
            except Exception:  # noqa: BLE001
                return {"factor_ics": {}, "sample_pairs": 0}
            finally:
                cur.close()

            by_sym: dict[str, list[tuple[str, float, float, float]]] = defaultdict(list)
            for sym, td, close, vol, turn in rows:
                by_sym[str(sym)].append((str(td), float(close), float(vol or 0.0), float(turn or 0.0)))

            # 计算 4 大核心横截面因子（20日动量 / 5日换手活跃度 / 低波动 / 短期量比）对未来 5 日收益的 RankIC
            mom_x: list[float] = []
            turn_x: list[float] = []
            lowvol_x: list[float] = []
            vol_x: list[float] = []
            fwd5_y: list[float] = []

            for _sym, series in by_sym.items():
                if len(series) < 26:
                    continue
                idx = len(series) - 6  # 预留未来 5 日真实收益
                c_now = series[idx][1]
                c_prev20 = series[idx - 20][1]
                c_fwd5 = series[idx + 5][1]
                if c_now <= 0 or c_prev20 <= 0 or c_fwd5 <= 0:
                    continue
                mom20 = (c_now / c_prev20 - 1.0) * 100.0
                avg_turn5 = sum(s[3] for s in series[idx - 4 : idx + 1]) / 5.0
                rets10 = [
                    (series[k][1] / series[k - 1][1] - 1.0) * 100.0
                    for k in range(idx - 9, idx + 1)
                    if series[k - 1][1] > 0
                ]
                vol_std = math.sqrt(sum(r * r for r in rets10) / max(1, len(rets10))) if rets10 else 3.0
                avg_vol20 = sum(s[2] for s in series[idx - 19 : idx + 1]) / 20.0
                vol_ratio = (series[idx][2] / avg_vol20) if avg_vol20 > 0 else 1.0
                fwd5 = (c_fwd5 / c_now - 1.0) * 100.0

                mom_x.append(mom20)
                turn_x.append(avg_turn5)
                lowvol_x.append(-vol_std)
                vol_x.append(vol_ratio)
                fwd5_y.append(fwd5)

            ics = {
                "momentum_rps": _spearman_corr(mom_x, fwd5_y),
                "capital_flow": _spearman_corr(vol_x, fwd5_y),
                "turnover_activity": _spearman_corr(turn_x, fwd5_y),
                "low_volatility": _spearman_corr(lowvol_x, fwd5_y),
            }
            return {"factor_ics": ics, "sample_pairs": len(fwd5_y)}

        res = await self._lake.run_read_async(_calc_sync)
        return {
            "module": "factor_ic_lab",
            "label": "横截面因子 RankIC 实验室",
            "sample_pairs": res["sample_pairs"],
            "factor_ics": res["factor_ics"],
            "connected": True,
        }

    async def collect_ai_and_catalyst_signals(
        self, *, days: int = 30, regime: str | None = None, calibration: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """模块 3：汇总 AI 多空研报双向胜率（看多 + 回避）、S/A 级催化密度与自动化预警噪声比。"""
        cutoff_dt = datetime.now(CN_TZ).replace(tzinfo=None) - timedelta(days=days)
        end = trading_calendar.latest_completed_trading_day()
        cutoff_str = trading_calendar.add_trading_days(end, 1 - days).isoformat()
        async with self._db.read_session() as sess:
            if calibration is None:
                ai_rows = (await sess.scalars(mature_reports(cutoff_str, end))).all()
            news_rows = (
                await sess.execute(
                    select(NewsArticle)
                    .where(NewsArticle.importance.in_(("S", "A")))
                    .order_by(desc(NewsArticle.id))
                    .limit(120)
                )
            ).scalars().all()
            notify_rows = (
                await sess.execute(
                    select(NotifyLog)
                    .where(NotifyLog.created_at >= cutoff_dt)
                    .order_by(desc(NotifyLog.id))
                    .limit(300)
                )
            ).scalars().all()
            dec_rows = (
                await sess.execute(
                    select(DecisionSignalRecord)
                    .where(DecisionSignalRecord.trade_date >= cutoff_str, DecisionSignalRecord.direction != "t0")
                    .order_by(desc(DecisionSignalRecord.trade_date), desc(DecisionSignalRecord.id))
                    .limit(500)
                )
            ).scalars().all()

        if calibration is None:
            benchmarks = await self._lake.run_read_async(
                load_benchmark_closes, self._lake, cutoff_str, end.isoformat(), [r.symbol for r in ai_rows]
            )
            calibration = calibrate_reports(
                ai_rows, benchmarks, regime or self._policy.current_regime, self._policy.adaptation.bull_miss_pct
            )

        # 统计各决策源引擎覆盖与超额表现
        by_src: dict[str, list[float]] = defaultdict(list)
        for d in dec_rows:
            if d.ret_t1_close is not None:
                by_src[str(d.source_engine)].append(float(d.ret_t1_close))
        source_breakdown = {
            src: {
                "count": len(vals),
                "avg_t1_pct": round(sum(vals) / len(vals), 2),
                "win_rate_pct": round(sum(1 for v in vals if v > 0) / len(vals) * 100.0, 1),
            }
            for src, vals in by_src.items()
        }

        total_notifies = len(notify_rows)
        failed_notifies = sum(1 for n in notify_rows if n.status != "ok")
        dup_titles = total_notifies - len({(n.topic, n.title) for n in notify_rows})
        noise_ratio_pct = round(dup_titles / total_notifies * 100.0, 1) if total_notifies > 0 else 0.0

        return {
            "module": "ai_news_automation",
            "label": "AI研报 · 资讯催化 · 预警降噪",
            "ai_bull_samples": calibration["bullish_samples"],
            "ai_bull_avg_t5_pct": calibration["bullish_avg_ret_t5"],
            "ai_avoid_samples": calibration["avoid_samples"],
            "ai_avoid_avg_t5_pct": calibration["avoid_avg_ret_t5"],
            "benchmark_samples": calibration["benchmark_samples"],
            "paired_avg_ret_t5": calibration["paired_avg_ret_t5"],
            "avg_excess_pct": calibration["avg_excess_pct"],
            "sa_catalyst_count": len(news_rows),
            "notify_total_30d": total_notifies,
            "notify_failed_30d": failed_notifies,
            "notify_duplicate_noise_pct": noise_ratio_pct,
            "decision_sources": source_breakdown,
            "connected": True,
        }

    async def build_full_synergy_report(
        self,
        *,
        lhb_drift_count: int = 0,
        regime: str | None = None,
        days: int = 45,
        calibration: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """汇总全站多模块协同观测报告并生成跨模块结构化进化假设（CrossModuleHypotheses）。"""
        active_regime = regime or self._policy.current_regime
        pf_sig = await self.collect_portfolio_behavior_signals(days=days)
        ic_sig = await self.collect_factor_ic_signals(lookback_days=min(45, days))
        ai_sig = await self.collect_ai_and_catalyst_signals(days=days, regime=active_regime, calibration=calibration)

        hypotheses: list[dict[str, Any]] = []

        # 假设 1：真实交割单单笔平均亏损超 -5.5% 且盈亏比偏低 → 建议收紧 advisor.trade_plan 止损与止盈启动线
        if pf_sig["sample_count"] >= 5 and pf_sig["avg_loss_pct"] <= -5.5:
            adv_pol = self._policy.get_policy("advisor.trade_plan", regime=active_regime)
            assert isinstance(adv_pol, TradeAdvisorPolicy)
            tighter_stop = round(min(-3.5, adv_pol.default_stop_loss_pct + 0.8), 1)
            if tighter_stop != adv_pol.default_stop_loss_pct:
                hypotheses.append(
                    {
                        "source_module": "portfolio_analytics",
                        "domain": "advisor.trade_plan",
                        "regime": active_regime,
                        "title": f"[交割行为校准] 真实平仓均亏 {pf_sig['avg_loss_pct']:.1f}%，建议收紧默认止损上限",
                        "patch": {"default_stop_loss_pct": tighter_stop},
                        "rationale": (
                            f"近 {days} 日真实交割 {pf_sig['sample_count']} 笔平仓均亏 {pf_sig['avg_loss_pct']:.2f}%"
                            f"（盈亏比 {pf_sig['payoff_ratio']}），收紧作战卡默认结构止损至 {tighter_stop:.1f}% 控制尾部回撤。"
                        ),
                        "risk_level": "low",
                    }
                )

        # 假设 2：横截面 Factor IC Lab 发现低波因子 RankIC 显著优于动量因子（风格切换）→ 建议重标定 screener.factor_weights
        ics = ic_sig.get("factor_ics") or {}
        mom_ic = ics.get("momentum_rps")
        lv_ic = ics.get("low_volatility")
        if ic_sig["sample_pairs"] >= 30 and mom_ic is not None and lv_ic is not None:
            sc_pol = self._policy.get_policy("screener.factor_weights", regime=active_regime)
            assert isinstance(sc_pol, ScreenerFactorWeightsPolicy)
            if lv_ic - mom_ic >= 0.06 and sc_pol.w_momentum_rps >= 0.14 and sc_pol.w_low_volatility <= 0.30:
                delta = 0.04
                hypotheses.append(
                    {
                        "source_module": "factor_ic_lab",
                        "domain": "screener.factor_weights",
                        "regime": active_regime,
                        "title": f"[因子IC演化] 低波因子 IC({lv_ic:+.3f}) 跑赢动量 IC({mom_ic:+.3f})，重标定选股权重",
                        "patch": {
                            "w_momentum_rps": round(sc_pol.w_momentum_rps - delta, 3),
                            "w_low_volatility": round(sc_pol.w_low_volatility + delta, 3),
                        },
                        "rationale": (
                            f"基于 {ic_sig['sample_pairs']} 只横截面样本实测，低波因子 RankIC={lv_ic:+.3f} 显著高于动量 RankIC={mom_ic:+.3f}，"
                            "按 Trust-Region 步长 0.04 向低波防御倾斜。"
                        ),
                        "risk_level": "low",
                    }
                )
            elif mom_ic - lv_ic >= 0.06 and sc_pol.w_low_volatility >= 0.10 and sc_pol.w_momentum_rps <= 0.40:
                delta = 0.04
                hypotheses.append(
                    {
                        "source_module": "factor_ic_lab",
                        "domain": "screener.factor_weights",
                        "regime": active_regime,
                        "title": f"[因子IC演化] 动量因子 IC({mom_ic:+.3f}) 领跑市场，提升多因子动量权重",
                        "patch": {
                            "w_momentum_rps": round(sc_pol.w_momentum_rps + delta, 3),
                            "w_low_volatility": round(sc_pol.w_low_volatility - delta, 3),
                        },
                        "rationale": (
                            f"基于 {ic_sig['sample_pairs']} 只横截面样本实测，动量/RPS RankIC={mom_ic:+.3f} 显著领先低波({lv_ic:+.3f})，"
                            "按 Trust-Region 步长 0.04 增强趋势动量权重。"
                        ),
                        "risk_level": "low",
                    }
                )

        # 假设 3：龙虎榜席位大面积风格漂移 → 缩短衰减半衰期让新特征更快占主导
        if lhb_drift_count >= 3:
            lhb_pol = self._policy.get_policy("lhb.seat_dynamics", regime="ALL")
            assert isinstance(lhb_pol, LhbSeatDynamicsPolicy)
            shorter_hl = round(max(14.0, lhb_pol.decay_half_life_days - 4.0), 1)
            if shorter_hl != lhb_pol.decay_half_life_days:
                hypotheses.append(
                    {
                        "source_module": "lhb_dynamics",
                        "domain": "lhb.seat_dynamics",
                        "regime": "ALL",
                        "title": f"[席位动力学演化] 检出 {lhb_drift_count} 家活跃席位漂移，建议缩短指数衰减半衰期",
                        "patch": {"decay_half_life_days": shorter_hl},
                        "rationale": (
                            f"近期 JS 散度检测到 {lhb_drift_count} 家核心席位操盘风格迁移，将半衰期由 {lhb_pol.decay_half_life_days:.0f} 天"
                            f"下调至 {shorter_hl:.0f} 天，加速遗忘过时历史习惯。"
                        ),
                        "risk_level": "low",
                    }
                )

        # 绝对收益偏低且配对样本也跑输同期宽基，才建议长期上调空头审计权重。
        cfg = self._policy.adaptation
        if (
            ai_sig["benchmark_samples"] >= cfg.ai_min_samples
            and ai_sig["avg_excess_pct"] < 0
            and ai_sig["paired_avg_ret_t5"] is not None
            and ai_sig["paired_avg_ret_t5"] <= cfg.ai_mean_floor_pct
        ):
            deb_pol = self._policy.get_policy("ai.debate_policy", regime=active_regime)
            assert isinstance(deb_pol, AiDebateTextPolicy)
            step = deb_pol.bounded_risk_shift(cfg.ai_risk_step_pct / 100)
            if step >= 0.0001:
                hypotheses.append(
                    {
                        "source_module": "ai_debate_calibration",
                        "domain": "ai.debate_policy",
                        "regime": active_regime,
                        "title": f"[AI辩论权重演化] 配对看多研报 T+5 均收 {ai_sig['paired_avg_ret_t5']:+.2f}%，上调空头风控审计权重",
                        "patch": {
                            "w_bear_risk_audit": round(deb_pol.w_bear_risk_audit + step, 8),
                            "w_technical": round(deb_pol.w_technical - step, 8),
                        },
                        "rationale": (
                            f"近 {days} 个交易日 {ai_sig['ai_bull_samples']} 份看多研报中，"
                            f"{ai_sig['benchmark_samples']} 份大模型终审研报已配对，T+5 均收 {ai_sig['paired_avg_ret_t5']:+.2f}%，"
                            f"较同期宽基平均差 {ai_sig['avg_excess_pct']:+.2f} 个百分点，"
                            f"建议提高空头风控审计权重 {step * 100:g} 个百分点。"
                        ),
                        "risk_level": "low",
                    }
                )

        # 过滤不满足 Gate-1 校验的假设，保证 100% 合法可提案
        valid_hypotheses: list[dict[str, Any]] = []
        for h in hypotheses:
            try:
                chk = self._policy.validate_patch(h["domain"], h["regime"], h["patch"])
                if chk.get("ok"):
                    valid_hypotheses.append({**h, "gate1_diff": chk["diff"]})
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"跳过未通过 L0 校验的跨模块假设 [{h['domain']}]: {exc}")

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "version": "AEE-v5.0",
            "active_regime": active_regime,
            "connected_modules": [
                {"id": "intraday_strategy", "label": "盘中7策略与总闸门", "status": "closed_loop"},
                {"id": "portfolio_analytics", "label": "真实交割与作战计划", "status": "closed_loop", "samples": pf_sig["sample_count"]},
                {"id": "factor_ic_lab", "label": "选股因子 RankIC 实验室", "status": "closed_loop", "samples": ic_sig["sample_pairs"]},
                {"id": "lhb_dynamics", "label": "龙虎榜五态席位动力学", "status": "closed_loop", "drift_count": lhb_drift_count},
                {"id": "ai_debate_memory", "label": "AI多空辩论与反思记忆", "status": "closed_loop", "samples": ai_sig["ai_bull_samples"] + ai_sig["ai_avoid_samples"]},
                {"id": "trade_advisor_trend", "label": "作战卡止损与趋势左右侧", "status": "closed_loop"},
                {"id": "cross_market_fusion", "label": "跨市场六层融合与宏观", "status": "observed"},
                {"id": "news_automation", "label": "资讯催化与自动化降噪", "status": "observed", "noise_pct": ai_sig["notify_duplicate_noise_pct"]},
            ],
            "telemetry": {
                "portfolio_behavior": pf_sig,
                "factor_ic": ic_sig,
                "ai_and_catalyst": ai_sig,
            },
            "hypotheses": valid_hypotheses,
        }
