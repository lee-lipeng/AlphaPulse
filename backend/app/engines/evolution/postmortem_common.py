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

from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.symbol import CHINEXT_PREFIX, STAR_PREFIXES

SOURCE_LABELS: dict[str, str] = {
    "intraday_strategy": "盘中策略雷达",
    "trade_advisor_plan": "交易作战卡",
    "trade_advisor_exit": "四维卖点教练",
    "trend_sides": "左右侧买卖点",
    "ai_debate": "AI 多空辩论",
    "battle_plan": "盘前作战计划",
}

OUTCOME_LABELS: dict[str, str] = {
    "pending": "走势待确认",
    "t0_observation": "做 T 仅观察",
    "win": "顺势兑现盈利",
    "faded_win": "冲高回落未兑现",
    "stopped_rebound": "洗盘打损后反包",
    "loss": "走势逆风亏损",
    "flat": "横盘小幅震荡",
    "saved_drawdown": "卖点成功避险",
    "sold_early": "过早卖出卖飞",
    "neutral_exit": "卖出后震荡中性",
}

ROOT_CAUSE_META: dict[str, dict[str, Any]] = {
    "MARKET_BETA_SHOCK": {
        "label": "大盘突杀/系统性贝塔冲击",
        "is_structural_flaw": False,
        "target_domains": ["intraday.regime_gate"],
        "advice": "个股相对大盘并未显著跑输，主因为系统性贝塔突杀；优先核验总闸门与仓位上限，切忌盲目修改选股/买点核心规则。",
    },
    "REGIME_MISMATCH": {
        "label": "顺指数周期错配/逆周期开仓",
        "is_structural_flaw": True,
        "target_domains": ["intraday.regime_gate", "intraday.strategy_matrix"],
        "advice": "在退潮/电风扇周期或总闸门偏弱环境下触发进攻信号；应针对该周期槽隔离收紧门槛，绝不污染全局基准。",
    },
    "LHB_SEAT_TRAP": {
        "label": "龙虎榜席位核砸/量化陷阱",
        "is_structural_flaw": True,
        "target_domains": ["lhb.seat_dynamics", "intraday.strategy_matrix"],
        "advice": "上榜高砸盘/高频做T席位次日早盘集中兑现导致低开大面；应靶向提高席位防砸扣分权重。",
    },
    "ENTRY_TIMING_CHASE": {
        "label": "买点追高/短线乖离过大",
        "is_structural_flaw": True,
        "target_domains": ["intraday.strategy_matrix", "trend.left_right"],
        "advice": "触发时远离 VWAP 均价线或乖离偏高、次日缺乏冲高承接；应靶向收紧追高偏离上限或最低置信度。",
    },
    "STOP_LOSS_WHIPSAW": {
        "label": "止损过窄/洗盘打损后反包",
        "is_structural_flaw": True,
        "target_domains": ["advisor.trade_plan"],
        "advice": "买点方向本身有效但硬止损过窄导致先洗盘出局后大涨；应定向优化止损缓冲或 ATR 倍数，严禁误杀买点策略。",
    },
    "EXIT_OR_FADE_MISS": {
        "label": "冲高未兑现/卖点择时滞后",
        "is_structural_flaw": True,
        "target_domains": ["advisor.trade_plan", "ai.debate_policy"],
        "advice": "买点曾走出显著浮盈却回落转亏（或卖点在主升期过早卖飞）；应优化追踪止盈与次日兑现铁律，切忌降权优质买点。",
    },
    "IDIOSYNCRATIC_NOISE": {
        "label": "个股偶发波动/正常概率回撤",
        "is_structural_flaw": False,
        "target_domains": [],
        "advice": "未呈现系统性共性特征，属策略正常概率分布内的个股噪点；保持现行方案观察，严禁见错就调参。",
    },
}

TIMING_VERDICT_META: dict[str, dict[str, str]] = {
    "TRIGGER_EVOLVE": {
        "label": "满足必要时机 · 建议定向进化",
        "tone": "accent",
    },
    "HOLD_OBSERVE": {
        "label": "静默观察 · 暂无需进化",
        "tone": "ok",
    },
    "DEFER_LAG_RISK": {
        "label": "暂缓进化 · 存在方案滞后风险",
        "tone": "warn",
    },
    "DEFER_EXTERNAL_BETA": {
        "label": "暂缓改策略 · 主因为大盘突杀",
        "tone": "warn",
    },
    "HOLD_COOLDOWN": {
        "label": "进化冷却期 · 防高频调参震荡",
        "tone": "muted",
    },
}

_CHASE_STRATEGIES = {
    "strat_01_leader_arb",
    "strat_02_weak_to_strong",
    "strat_06_seal_quality",
    "core_focus",
    "aggressive_core",
    "right_trend",
}


def _fmt_cn_dt(dt: datetime | None) -> str:
    if dt is None:
        return ""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _benchmark_index_for_symbol(symbol: str) -> str:
    """根据个股板块自动匹配对应基准宽基指数，避免用上证50衡量创业板/科创板超额收益。"""
    s = str(symbol or "").upper()
    if s.startswith(CHINEXT_PREFIX):
        return "399006.SZ"
    if s.startswith((*STAR_PREFIXES, "002", "003")):
        return "000852.SH"
    return "000001.SH"


def classify_decision_outcome_and_cause(
    *,
    direction: str,
    strategy_code: str,
    strategy_name: str,
    regime: str,
    ref_price: float,
    stop_loss_price: float | None,
    target_price: float | None,
    reasons: list[str],
    context: dict[str, Any],
    ret_t1_open: float | None,
    ret_t1_high: float | None,
    ret_t1_low: float | None,
    ret_t1_close: float | None,
    ret_t3_close: float | None,
    ret_t5_close: float | None,
    mfe_pct: float | None,
    mae_pct: float | None,
    hit_stop_loss: bool,
    hit_target: bool,
    index_ret_t1: float | None,
    index_ret_t3: float | None,
) -> dict[str, Any]:
    """纯函数：基于真实走势路径、MFE/MAE 与大盘超额 Alpha 执行深度因果错因归因。"""
    if ret_t1_close is None:
        return {
            "outcome_status": "pending",
            "stop_then_rebound": False,
            "excess_alpha_t1": None,
            "excess_alpha_t3": None,
            "root_cause_code": None,
            "root_cause_label": "",
            "is_structural_flaw": False,
            "postmortem_md": "交易日尚未走完，待次日及后续 K 线收盘后自动回填真实走势并执行深度因果复盘。",
        }

    if direction == "t0":
        return {
            "outcome_status": "t0_observation",
            "stop_then_rebound": False,
            "excess_alpha_t1": None,
            "excess_alpha_t3": None,
            "root_cause_code": None,
            "root_cause_label": "",
            "is_structural_flaw": False,
            "postmortem_md": "缺少同日反向成交和费用证据，仅记录后续价格变化，不按次日收盘价判断做 T 盈亏。",
        }

    alpha_t1 = round(ret_t1_close - index_ret_t1, 2) if index_ret_t1 is not None else None
    alpha_t3 = (
        round(ret_t3_close - index_ret_t3, 2)
        if (ret_t3_close is not None and index_ret_t3 is not None)
        else None
    )
    mfe = float(mfe_pct if mfe_pct is not None else (ret_t1_high or ret_t1_close))
    mae = float(mae_pct if mae_pct is not None else (ret_t1_low or ret_t1_close))

    stop_then_rebound = bool(
        direction != "sell"
        and hit_stop_loss
        and (
            (ret_t3_close is not None and ret_t3_close >= 2.5)
            or (ret_t5_close is not None and ret_t5_close >= 3.5)
        )
    )

    reason_head = "；".join(r for r in reasons[:2] if r) or f"策略 {strategy_name or strategy_code} 触发"
    root_cause_code: str | None = None

    # --- A. 卖点 / 止盈预警复盘（评估避险价值 vs 卖飞偏差） ---
    if direction == "sell":
        fwd = ret_t3_close if ret_t3_close is not None else ret_t1_close
        idx_fwd = index_ret_t3 if index_ret_t3 is not None else index_ret_t1
        if fwd <= -1.5:
            outcome = "saved_drawdown"
            md = (
                f"**提示依据**：{reason_head}\n"
                f"**走势验证**：卖出预警后走势转弱（T+1 {ret_t1_close:+.2f}%"
                + (f"，T+3 {ret_t3_close:+.2f}%" if ret_t3_close is not None else "")
                + "），成功规避后续回撤。"
            )
        elif fwd >= 4.5 or ret_t1_close >= 4.0:
            outcome = "sold_early"
            if idx_fwd is not None and idx_fwd >= 2.2:
                root_cause_code = "MARKET_BETA_SHOCK"
            else:
                root_cause_code = "EXIT_OR_FADE_MISS"
            rc = ROOT_CAUSE_META[root_cause_code]
            md = (
                f"**提示依据**：{reason_head}\n"
                f"**走势偏差**：卖出后标的反而走强（T+1 {ret_t1_close:+.2f}%"
                + (f"，T+3 {ret_t3_close:+.2f}%" if ret_t3_close is not None else "")
                + "），出现卖飞偏差。\n"
                f"**深度归因（{rc['label']}）**：{rc['advice']}"
            )
        else:
            outcome = "neutral_exit"
            md = (
                f"**提示依据**：{reason_head}\n"
                f"**走势验证**：卖出后窄幅震荡（T+1 {ret_t1_close:+.2f}%），整体符合纪律兑现预期。"
            )
        meta = ROOT_CAUSE_META.get(root_cause_code or "")
        return {
            "outcome_status": outcome,
            "stop_then_rebound": False,
            "excess_alpha_t1": alpha_t1,
            "excess_alpha_t3": alpha_t3,
            "root_cause_code": root_cause_code,
            "root_cause_label": meta["label"] if meta else "",
            "is_structural_flaw": bool(meta["is_structural_flaw"]) if meta else False,
            "postmortem_md": md,
        }

    # --- B. 买点 / 做T 信号复盘 ---
    if stop_then_rebound:
        outcome = "stopped_rebound"
    elif ret_t1_close >= 0.8 or (hit_target and ret_t1_close >= 0.0):
        outcome = "win"
    elif (mfe >= 3.5 or (ret_t1_high is not None and ret_t1_high >= 3.5)) and ret_t1_close <= -0.8:
        outcome = "faded_win"
    elif ret_t1_close <= -1.0 or (ret_t3_close is not None and ret_t3_close <= -2.5):
        outcome = "loss"
    else:
        outcome = "win" if ret_t1_close >= 0.0 else "flat"

    # 仅对显著偏差单做 7 类深度错因归因
    if outcome in ("loss", "faded_win", "stopped_rebound"):
        dist_vwap = float(context.get("dist_vwap_pct") or 0.0)
        bias_val = float(context.get("bias5") or context.get("bias20") or 0.0)
        gate_score = context.get("gate_score")
        gate_f = float(gate_score) if gate_score is not None else 55.0
        lhb_dump = float(context.get("lhb_p_dump") or 0.0)
        lhb_t0 = float(context.get("lhb_p_t0") or 0.0)
        lhb_pressure = lhb_dump + lhb_t0

        if stop_then_rebound:
            root_cause_code = "STOP_LOSS_WHIPSAW"
        elif outcome == "faded_win":
            root_cause_code = "EXIT_OR_FADE_MISS"
        elif lhb_pressure >= 0.50 and (ret_t1_open is not None and ret_t1_open <= -2.0):
            root_cause_code = "LHB_SEAT_TRAP"
        elif (
            (index_ret_t1 is not None and index_ret_t1 <= -1.2)
            or (index_ret_t3 is not None and index_ret_t3 <= -2.5)
        ) and (alpha_t1 is None or alpha_t1 >= -1.2):
            root_cause_code = "MARKET_BETA_SHOCK"
        elif regime in ("BEAR_DEFENSIVE", "ROTATION_FAN") and (
            gate_f < 45.0 or strategy_code in _CHASE_STRATEGIES
        ):
            root_cause_code = "REGIME_MISMATCH"
        elif (dist_vwap >= 2.2 or bias_val >= 7.5) and mfe < 2.2 and ret_t1_close <= -1.5:
            root_cause_code = "ENTRY_TIMING_CHASE"
        else:
            root_cause_code = "IDIOSYNCRATIC_NOISE"

    path_parts = [f"T+1收 {ret_t1_close:+.2f}%"]
    if ret_t1_open is not None:
        path_parts.insert(0, f"T+1开 {ret_t1_open:+.2f}%")
    if ret_t3_close is not None:
        path_parts.append(f"T+3收 {ret_t3_close:+.2f}%")
    path_parts.append(f"最大浮盈 {mfe:+.1f}% / 最大浮亏 {mae:+.1f}%")
    if alpha_t1 is not None and index_ret_t1 is not None:
        path_parts.append(f"同期指数 {index_ret_t1:+.2f}%（超额 {alpha_t1:+.2f}%）")

    meta = ROOT_CAUSE_META.get(root_cause_code or "")
    if meta:
        md = (
            f"**提示依据**：{reason_head}\n"
            f"**实际走势**：{' · '.join(path_parts)}\n"
            f"**深度归因（{meta['label']}）**：{meta['advice']}"
        )
    else:
        md = (
            f"**提示依据**：{reason_head}\n"
            f"**实际走势**：{' · '.join(path_parts)}\n"
            f"**复盘结论**：买点走势符合预期（{OUTCOME_LABELS.get(outcome, outcome)}），无需修改对应规则。"
        )

    return {
        "outcome_status": outcome,
        "stop_then_rebound": stop_then_rebound,
        "excess_alpha_t1": alpha_t1,
        "excess_alpha_t3": alpha_t3,
        "root_cause_code": root_cause_code,
        "root_cause_label": meta["label"] if meta else "",
        "is_structural_flaw": bool(meta["is_structural_flaw"]) if meta else False,
        "postmortem_md": md,
    }


def compute_lag_risk_assessment(
    *,
    regime_history: list[dict[str, Any]],
    current_regime_info: dict[str, Any],
    closed_decisions: list[dict[str, Any]],
    today_date: str | None = None,
) -> dict[str, Any]:
    """纯函数：量化评估当前提出新策略方案的「滞后性风险（0~100）」。

    严防经典量化陷阱：按过去 10~15 天退潮期亏损去收紧策略，恰逢大盘放量拐点转强导致踏空，
    或策略近 5 日已自然回暖却仍在针对早期旧亏损盲目降权。
    """
    score = 0.0
    reasons: list[str] = []
    is_inflection_point = False
    is_self_healing = False

    # 1) 大盘周期拐点 & 切换稳态检测
    hist = sorted(regime_history, key=lambda x: str(x.get("trade_date") or ""))
    cur_reg = str(current_regime_info.get("regime") or "ALL")
    cur_conf = float(current_regime_info["confidence"]) if current_regime_info.get("confidence") is not None else 0.65
    cur_vol = float(current_regime_info.get("volume_ratio_ma5") or 1.0)
    cur_idx_score = current_regime_info.get("index_trend_score")

    if len(hist) >= 3:
        last3_regs = [str(h.get("regime") or "") for h in hist[-3:]]
        if len(set(last3_regs)) >= 2:
            score += 28.0
            is_inflection_point = True
            reasons.append(
                f"近 3 个交易日大盘周期发生切换（{' → '.join(last3_regs)}），新周期尚未稳态，此时改方案易追尾滞后"
            )
    if len(hist) >= 6 and all(h.get("index_trend_score") is not None for h in hist[-8:]):
        early_idx = sum(float(h["index_trend_score"]) for h in hist[-8:-3]) / len(hist[-8:-3])
        recent_idx = sum(float(h["index_trend_score"]) for h in hist[-3:]) / 3.0
        slope = recent_idx - early_idx
        if early_idx < 44.0 and slope >= 9.0 and cur_vol >= 1.10:
            score += 26.0
            is_inflection_point = True
            reasons.append(
                f"指数趋势由弱转强拐点初现（指数分 {early_idx:.1f} → {recent_idx:.1f}，量能 {cur_vol:.2f}x），按旧退潮数据收紧买点存在严重踏空滞后风险"
            )
        elif early_idx > 60.0 and slope <= -10.0:
            score += 22.0
            is_inflection_point = True
            reasons.append(
                f"指数由强转弱拐点初现（指数分 {early_idx:.1f} → {recent_idx:.1f}），按前期强势样本放宽参数存在高位接盘滞后风险"
            )
    elif cur_reg == "BEAR_DEFENSIVE" and cur_idx_score is not None and cur_idx_score >= 48.0 and cur_vol >= 1.20:
        score += 20.0
        is_inflection_point = True
        reasons.append("当前处于防守周期边际放量修复临界点，新方案须防范反转滞后")

    if cur_conf < 0.55:
        score += 14.0
        reasons.append(f"当前大盘周期判别置信度偏低（{cur_conf * 100:.0f}%），市场主线混沌期不宜激进调参")

    # 2) 错误新鲜度与策略自然自愈检测（对比近 5 个有效交易日 vs 更早期）
    dated = sorted(
        [d for d in closed_decisions if d.get("ret_t1_close") is not None],
        key=lambda x: str(x.get("trade_date") or ""),
    )
    distinct_dates = sorted({str(d["trade_date"]) for d in dated})
    recent_wr: float | None = None
    early_wr: float | None = None
    recent_avg: float | None = None
    early_avg: float | None = None

    if len(distinct_dates) >= 4:
        split_idx = max(1, len(distinct_dates) - min(5, max(2, len(distinct_dates) // 2)))
        recent_set = set(distinct_dates[split_idx:])
        rec_rows = [d for d in dated if str(d["trade_date"]) in recent_set]
        ear_rows = [d for d in dated if str(d["trade_date"]) not in recent_set]

        def _stats(rows: list[dict[str, Any]]) -> tuple[float, float]:
            if not rows:
                return 50.0, 0.0
            wins = sum(
                1
                for r in rows
                if r.get("outcome_status") in ("win", "saved_drawdown")
                or (r.get("direction") != "sell" and float(r.get("ret_t1_close") or 0.0) > 0)
            )
            rets = [
                (-float(r["ret_t1_close"]) if r.get("direction") == "sell" else float(r["ret_t1_close"]))
                for r in rows
            ]
            return round(wins / len(rows) * 100.0, 1), round(sum(rets) / len(rets), 2)

        recent_wr, recent_avg = _stats(rec_rows)
        early_wr, early_avg = _stats(ear_rows)
        if len(rec_rows) >= 3 and len(ear_rows) >= 3:
            if (early_wr < 45.0 or early_avg < -0.5) and recent_wr >= 52.0 and recent_avg >= 0.3:
                score += 36.0
                is_self_healing = True
                reasons.append(
                    f"策略近 {len(recent_set)} 个交易日已自然回暖（胜率由 {early_wr}% → {recent_wr}%，均收 {early_avg:+.2f}% → {recent_avg:+.2f}%），此时按早期回撤修改方案属典型滞后打断"
                )
    elif len(distinct_dates) < 3 and len(dated) > 0:
        score += 18.0
        reasons.append(f"已闭环复盘样本仅跨越 {len(distinct_dates)} 个交易日，短期情绪脉冲易放大后视镜偏差")

    # 3) 亏损样本陈旧度检查
    loss_rows = [
        d for d in dated if d.get("outcome_status") in ("loss", "faded_win", "stopped_rebound", "sold_early")
    ]
    if loss_rows:
        ref_day = today_date or (distinct_dates[-1] if distinct_dates else datetime.now(CN_TZ).date().isoformat())
        try:
            ref_dt = datetime.fromisoformat(ref_day[:10]).date()
            stale_cnt = sum(
                1
                for r in loss_rows
                if (ref_dt - datetime.fromisoformat(str(r["trade_date"])[:10]).date()).days > 10
            )
            stale_ratio = stale_cnt / len(loss_rows)
            if stale_ratio >= 0.65:
                score += 20.0
                reasons.append(
                    f"{stale_ratio * 100:.0f}% 的亏损偏差集中于 10 天以前，近期未继续复发，修改方案存在滞后性"
                )
        except ValueError:
            pass

    final_score = round(min(100.0, max(0.0, score)), 1)
    level = "high" if final_score >= 55.0 else ("medium" if final_score >= 30.0 else "low")
    if not reasons:
        reasons.append("大盘周期结构稳定且偏差样本集中在近期未自愈，当前定向优化方案的滞后风险较低")

    return {
        "lag_risk_score": final_score,
        "lag_risk_level": level,
        "is_inflection_point": is_inflection_point,
        "is_self_healing": is_self_healing,
        "distinct_eval_days": len(distinct_dates),
        "early_win_rate_pct": early_wr,
        "recent_win_rate_pct": recent_wr,
        "early_avg_ret_pct": early_avg,
        "recent_avg_ret_pct": recent_avg,
        "lag_reasons": reasons,
    }


def evaluate_timing_gate_deterministic(
    *,
    closed_decisions: list[dict[str, Any]],
    lag_assessment: dict[str, Any],
    recent_versions: list[dict[str, Any]],
    current_regime: str,
    current_regime_label: str,
    today_date: str | None = None,
    cooldown_days: int = 4,
) -> dict[str, Any]:
    """纯函数：五维进化必要度与时机门控裁决（决定本次复盘要不要进化、该针对什么进化）。"""
    ref_day_str = today_date or datetime.now(CN_TZ).date().isoformat()
    ref_day = datetime.fromisoformat(ref_day_str[:10]).date()

    n_total = len(closed_decisions)
    distinct_days = len({str(d.get("trade_date") or "")[:10] for d in closed_decisions if d.get("trade_date")})

    wins = sum(
        1
        for d in closed_decisions
        if d.get("outcome_status") in ("win", "saved_drawdown")
    )
    deviations = [
        d
        for d in closed_decisions
        if d.get("outcome_status") in ("loss", "faded_win", "stopped_rebound", "sold_early")
    ]
    n_dev = len(deviations)
    win_rate = round(wins / n_total * 100.0, 1) if n_total > 0 else None
    dev_rate = round(n_dev / n_total * 100.0, 1) if n_total > 0 else 0.0

    signed_rets = [
        (-float(d["ret_t1_close"]) if d.get("direction") == "sell" else float(d["ret_t1_close"]))
        for d in closed_decisions
        if d.get("ret_t1_close") is not None
    ]
    avg_ret = round(sum(signed_rets) / len(signed_rets), 2) if signed_rets else None

    # 1) 单票异常值集中度检查（严防 1 只黑天鹅个股绑架全系统改策略）
    neg_by_sym: dict[str, float] = defaultdict(float)
    total_neg = 0.0
    for d in deviations:
        ret_v = float(d.get("ret_t1_close") or 0.0)
        loss_mag = abs(ret_v) if (d.get("direction") != "sell" and ret_v < 0) else (max(0.0, ret_v) if d.get("direction") == "sell" else 0.5)
        neg_by_sym[str(d.get("symbol") or "")] += loss_mag
        total_neg += loss_mag
    top1_sym_share = (
        round(max(neg_by_sym.values()) / max(1e-6, total_neg) * 100.0, 1)
        if neg_by_sym and total_neg > 0
        else 0.0
    )
    single_outlier_dominated = len(neg_by_sym) <= 2 and top1_sym_share >= 60.0 and n_dev < 6

    # 2) 7 类错因统计与结构性占比
    cause_counter: Counter[str] = Counter()
    structural_cnt = 0
    external_beta_cnt = 0
    for d in deviations:
        code = str(d.get("root_cause_code") or "IDIOSYNCRATIC_NOISE")
        cause_counter[code] += 1
        meta = ROOT_CAUSE_META.get(code, ROOT_CAUSE_META["IDIOSYNCRATIC_NOISE"])
        if meta["is_structural_flaw"]:
            structural_cnt += 1
        if code == "MARKET_BETA_SHOCK":
            external_beta_cnt += 1

    structural_ratio = round(structural_cnt / n_dev * 100.0, 1) if n_dev > 0 else 0.0
    external_beta_ratio = round(external_beta_cnt / n_dev * 100.0, 1) if n_dev > 0 else 0.0

    root_cause_breakdown = [
        {
            "code": code,
            "label": ROOT_CAUSE_META.get(code, {}).get("label", code),
            "count": cnt,
            "share_pct": round(cnt / max(1, n_dev) * 100.0, 1),
            "is_structural_flaw": bool(ROOT_CAUSE_META.get(code, {}).get("is_structural_flaw", False)),
            "target_domains": list(ROOT_CAUSE_META.get(code, {}).get("target_domains") or []),
            "advice": ROOT_CAUSE_META.get(code, {}).get("advice", ""),
        }
        for code, cnt in cause_counter.most_common()
    ]

    structural_causes = [c for c in root_cause_breakdown if c["is_structural_flaw"]]
    dominant_structural = structural_causes[0] if structural_causes else None

    # 3) 进化冷却期检测（最近同周期或全局策略生效版本距今天数）
    days_since_last_evo: int | None = None
    last_evo_version_id: str | None = None
    for v in recent_versions:
        if v.get("status") not in ("active", "canary"):
            continue
        if v.get("regime") not in (current_regime, "ALL"):
            continue
        ts_str = str(v.get("activated_at") or v.get("created_at") or "")[:10]
        if len(ts_str) == 10:
            try:
                v_day = datetime.fromisoformat(ts_str).date()
                diff_d = max(0, (ref_day - v_day).days)
                if days_since_last_evo is None or diff_d < days_since_last_evo:
                    days_since_last_evo = diff_d
                    last_evo_version_id = str(v.get("version_id") or "")
            except ValueError:
                pass

    # 4) 五维硬门控逐项评估
    has_enough_samples = n_total >= 8 and distinct_days >= 3
    # 偏离显著性：偏差率 ≥ 38% 或 期望收益 ≤ -0.6%，且非单票孤立黑天鹅
    statistically_degraded = (
        has_enough_samples
        and not single_outlier_dominated
        and ((dev_rate >= 38.0 and (avg_ret is None or avg_ret <= -0.35)) or (avg_ret is not None and avg_ret <= -1.0))
    )
    is_emergency_drawdown = n_total >= 12 and avg_ret is not None and avg_ret <= -2.8 and dev_rate >= 60.0

    external_beta_dominant = n_dev >= 3 and external_beta_ratio >= 55.0
    structural_dominant = n_dev >= 3 and structural_ratio >= 45.0 and dominant_structural is not None

    lag_score = float(lag_assessment.get("lag_risk_score") or 0.0)
    lag_ok = (
        lag_score < 55.0
        and not bool(lag_assessment.get("is_self_healing"))
        and not bool(lag_assessment.get("is_inflection_point"))
    )
    cooldown_ok = (days_since_last_evo is None) or (days_since_last_evo >= cooldown_days) or is_emergency_drawdown

    checks = [
        {
            "key": "sample_significance",
            "name": "统计显著性与非单票噪点",
            "passed": statistically_degraded,
            "detail": (
                f"近 {distinct_days} 个交易日共 {n_total} 笔闭环决策（偏差率 {dev_rate}%，均收 {avg_ret:+.2f}%，单票最大占比 {top1_sym_share}%）"
                if n_total > 0 and avg_ret is not None
                else f"当前仅 {n_total} 笔闭环样本（需 ≥8 笔且跨越 ≥3 个交易日）"
            ),
        },
        {
            "key": "structural_dominance",
            "name": "内生结构性错因主导度",
            "passed": structural_dominant and not external_beta_dominant,
            "detail": (
                f"可修复结构性错因占比 {structural_ratio}%（主导：{dominant_structural['label']}），大盘突杀外因占比 {external_beta_ratio}%"
                if dominant_structural
                else f"偏差样本 {n_dev} 笔，大盘突杀占比 {external_beta_ratio}%，暂未形成系统性内生错因聚集"
            ),
        },
        {
            "key": "anti_lag_check",
            "name": "新方案反滞后性检验",
            "passed": lag_ok,
            "detail": (
                f"滞后风险分 {lag_score}/100（{lag_assessment['lag_risk_level']}）· "
                + (lag_assessment["lag_reasons"][0] if lag_assessment.get("lag_reasons") else "")
            ),
        },
        {
            "key": "evolution_cooldown",
            "name": "防高频调参冷却期校验",
            "passed": cooldown_ok,
            "detail": (
                "冷却期满足：近期无高频连续改参记录"
                if days_since_last_evo is None
                else (
                    f"距上次生效版本 {last_evo_version_id} 已满 {days_since_last_evo} 天（≥{cooldown_days}天）"
                    if cooldown_ok
                    else f"距上次生效版本 {last_evo_version_id} 仅 {days_since_last_evo} 天（< {cooldown_days} 天冷却锁），需待实盘充分验证"
                )
            ),
        },
        {
            "key": "targeted_actionability",
            "name": "靶向可修复路径明确性",
            "passed": bool(dominant_structural and dominant_structural["target_domains"]),
            "detail": (
                f"已锁定靶向策略域：{', '.join(dominant_structural['target_domains'])}"
                if dominant_structural and dominant_structural["target_domains"]
                else "无明确靶向参数域需要修改，维持现行参数基线"
            ),
        },
    ]

    # 5) 最终时机门控裁决（严格克制：先排健康/样本不足，再排外部贝塔、再排滞后风险、再排冷却期，最后才允许触发）
    if not statistically_degraded:
        verdict = "HOLD_OBSERVE"
        should_evolve = False
        if not has_enough_samples:
            headline = f"样本仍在累积中（{n_total} 笔 / {distinct_days} 日），保持现行方案静默观察"
        elif single_outlier_dominated:
            headline = f"近期回撤主要由个别孤立标的主导（单票占比 {top1_sym_share}%），非策略失效，严禁见错就改"
        else:
            headline = f"近期决策整体在健康波动区间（胜率 {win_rate}% / 均收 {avg_ret:+.2f}%），无需盲目调参"
    elif external_beta_dominant:
        verdict = "DEFER_EXTERNAL_BETA"
        should_evolve = False
        headline = f"{external_beta_ratio:.0f}% 亏损源于大盘系统性突杀（个股超额并未恶化），暂缓修改买点规则"
    elif not structural_dominant:
        verdict = "HOLD_OBSERVE"
        should_evolve = False
        headline = f"结构性错因占比仅 {structural_ratio:.0f}%（多属正常概率波动），暂不触发参数演化"
    elif not lag_ok:
        verdict = "DEFER_LAG_RISK"
        should_evolve = False
        headline = f"检测到较高方案滞后风险（{lag_score:.0f}/100），暂缓修改参数以防后视镜踏空或打断自愈"
    elif not cooldown_ok:
        verdict = "HOLD_COOLDOWN"
        should_evolve = False
        headline = f"距上次版本生效仅 {days_since_last_evo} 天，处于防震荡观察冷却期内，暂不叠加新改动"
    else:
        verdict = "TRIGGER_EVOLVE"
        should_evolve = True
        assert dominant_structural is not None
        headline = (
            f"满足 5 维必要时机：主导错因为「{dominant_structural['label']}」"
            f"（占偏差 {dominant_structural['share_pct']}%），滞后风险低（{lag_score:.0f}/100），建议启动定向进化"
        )

    # 必要度综合评分 (0~100)
    necessity_score = 0.0
    if has_enough_samples:
        necessity_score += min(35.0, max(0.0, (dev_rate - 25.0) * 0.85))
        necessity_score += min(30.0, structural_ratio * 0.35)
        necessity_score += max(0.0, (100.0 - lag_score) * 0.25)
        if cooldown_ok:
            necessity_score += 10.0
    if not should_evolve:
        necessity_score = min(necessity_score, 54.0)
    necessity_score = round(min(100.0, max(5.0, necessity_score)), 1)

    targeted_domains: list[str] = []
    targeted_actions: list[dict[str, Any]] = []
    if dominant_structural:
        for sc in structural_causes[:2]:
            for dom in sc["target_domains"]:
                if dom not in targeted_domains:
                    targeted_domains.append(dom)
            targeted_actions.append(
                {
                    "root_cause_code": sc["code"],
                    "root_cause_label": sc["label"],
                    "share_pct": sc["share_pct"],
                    "target_domains": sc["target_domains"],
                    "action_advice": sc["advice"],
                }
            )

    vmeta = TIMING_VERDICT_META[verdict]
    rationale_lines = [
        f"**门控裁决**：{vmeta['label']}（必要度评分 {necessity_score}/100 · 当前周期：{current_regime_label}）",
        f"**核心结论**：{headline}",
    ]
    if dominant_structural:
        rationale_lines.append(
            f"**主导偏差深因**：{dominant_structural['label']}（{dominant_structural['count']} 笔，占偏差 {dominant_structural['share_pct']}%）—— {dominant_structural['advice']}"
        )
    if lag_assessment.get("lag_reasons"):
        rationale_lines.append(f"**滞后性核验**：{lag_assessment['lag_reasons'][0]}")

    return {
        "verdict": verdict,
        "verdict_label": vmeta["label"],
        "verdict_tone": vmeta["tone"],
        "should_evolve": should_evolve,
        "necessity_score": necessity_score,
        "headline": headline,
        "rationale_md": "\n".join(rationale_lines),
        "current_regime": current_regime,
        "current_regime_label": current_regime_label,
        "sample_stats": {
            "total_closed": n_total,
            "distinct_days": distinct_days,
            "win_count": wins,
            "deviation_count": n_dev,
            "win_rate_pct": win_rate,
            "deviation_rate_pct": dev_rate,
            "avg_t1_ret_pct": avg_ret,
            "top1_loss_symbol_share_pct": top1_sym_share,
            "structural_flaw_ratio_pct": structural_ratio,
            "external_beta_ratio_pct": external_beta_ratio,
            "days_since_last_evolution": days_since_last_evo,
        },
        "lag_assessment": lag_assessment,
        "checks": checks,
        "dominant_root_cause": dominant_structural,
        "root_cause_breakdown": root_cause_breakdown,
        "targeted_domains": targeted_domains,
        "targeted_actions": targeted_actions,
    }
