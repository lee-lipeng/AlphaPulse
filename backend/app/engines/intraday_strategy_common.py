"""盘中大盘环境「红绿灯总闸门（GATE-01）」与七大 A 股 T+1 盘中实战策略独立引擎（STRAT-01 ~ STRAT-07）。

严格遵守 ROADMAP_V2_2_INTRADAY.md 第 0 节工程红线：
1. 独立拆分模块，严禁向 `short_term.py` 堆砌新策略；
2. 零付费数据源与防封禁：全市场扫描 100% 复用 `MarketUniverseEngine` 的 24 帧内存环形队列与实时 `VWAP`，仅对初筛入围的小样本候选标的（<= 30 只）按需拉取 `1m` 分时 K 线确认；
3. 合规与本地辅助边界：所有买点、做 T、封单衰减与止损提示均为本地研究与风控辅助决策，绝不接入任何实盘自动交易通道。
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Any, Literal

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_bindings import typed_policy
from app.core.policy_models import IntradayRegimeGatePolicy
from app.providers.base import QuoteSnapshot

IntradayRegimeMode = Literal["OFFENSIVE", "STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE"]


def gate_cache_lifetime(gate: dict[str, Any], now: datetime | None = None) -> float | None:
    """闸门和派生作战卡的有效期不得超过最早一只指数报价的有效期。"""
    deadline = gate.get("index_expires_at")
    if deadline is None:
        return None
    return max(0.0, deadline - (now or datetime.now(CN_TZ)).timestamp())

ALL_INTRADAY_STRATEGIES: tuple[str, ...] = (
    "strat_01_leader_arb",
    "strat_02_weak_to_strong",
    "strat_03_vwap_pullback",
    "strat_04_first_yin_rebound",
    "strat_05_tail_t1",
    "strat_06_seal_quality",
    "strat_07_holding_t0",
)

DIVERGENCE_ALLOWED_STRATEGIES: tuple[str, ...] = (
    "strat_01_leader_arb",
    "strat_03_vwap_pullback",
    "strat_05_tail_t1",
    "strat_07_holding_t0",
)

DEFENSIVE_ALLOWED_STRATEGIES: tuple[str, ...] = ("strat_07_holding_t0",)

STRATEGY_META: dict[str, dict[str, str]] = {
    "strat_01_leader_arb": {
        "name": "主线一字联动套利",
        "window": "09:25–11:30 · 13:00–14:15",
        "summary": "前排龙头锁死时，自动分层切入同主线换手卡位、20cm 双创弹性与百亿容量中军",
    },
    "strat_02_weak_to_strong": {
        "name": "早盘真·弱转强确认",
        "window": "09:25–09:50",
        "summary": "严格核验昨日炸板/烂板/首阴分歧基因 + 09:25 真实竞价放量 + 开盘承接不破低",
    },
    "strat_03_vwap_pullback": {
        "name": "分时 VWAP 首踩低吸",
        "window": "09:50–14:00",
        "summary": "上升趋势高 RPS 股早盘确立强势后，首次缩量回踩分时黄线（VWAP）企稳拐头",
    },
    "strat_04_first_yin_rebound": {
        "name": "人气股首阴反包点火",
        "window": "09:35–14:20",
        "summary": "近6日连板/20cm 人气股昨日健康首阴洗盘，今日放量点火同步穿越 VWAP 与昨阴半分位",
    },
    "strat_05_tail_t1": {
        "name": "尾盘 14:30 T+1 先手",
        "window": "14:25–14:55",
        "summary": "全天 80% 时长站稳 VWAP 且防尾盘偷袭（5m 涨速 ≤ 2.5%），压缩 T+1 隔夜风险",
    },
    "strat_06_seal_quality": {
        "name": "打板封单与防炸雷达",
        "window": "09:30–14:55",
        "summary": "量化封成比/封流比/梯队共振并一票否决严重异动红线，实时监测封单骤减防炸板",
    },
    "strat_07_holding_t0": {
        "name": "本地持仓做 T 降本",
        "window": "09:35–14:45",
        "summary": "针对本地模拟持仓监测 VWAP 脉冲过冲倒 T 高抛与急杀支撑正 T 低吸（实扣摩擦成本）",
    },
}


def _circ_mv_yi(q: QuoteSnapshot) -> float:
    raw = float(q.circ_mv or 0.0)
    if raw <= 0:
        return 0.0
    return raw / 1e8 if raw > 1e7 else raw


def _total_mv_yi(q: QuoteSnapshot) -> float:
    raw = float(q.total_mv or 0.0)
    if raw <= 0:
        return _circ_mv_yi(q)
    return raw / 1e8 if raw > 1e7 else raw


class IntradayRegimeGate:
    """盘中大盘环境红绿灯总闸门（GATE-01）：基于五维实时盘面指标输出策略许可与总仓位上限。"""

    def __init__(self) -> None:
        self._morning_basis_baseline: dict[tuple[str, str], float] = {}

    def evaluate(
        self,
        *,
        sentiment_score: float,
        broken_board_rate: float,
        limit_down_count: int,
        up_ratio: float,
        median_pct: float,
        yellow_white_diff: float,
        im_basis_annualized_pct: float | None,
        if_basis_annualized_pct: float | None = None,
        volume_vs_ma5_pct: float = 0.0,
        option_oi_pcr: float | None = None,
        option_net_gex_yi: float | None = None,
        cffex_im_net_chg: float | None = None,
        touch_count: int | None = None,
        prev_zt_premium: float | None = None,
        index_adjustment: float = 0.0,
        now: datetime | None = None,
        gate_policy: Any | None = None,
    ) -> dict[str, Any]:
        """根据五维客观实时指标计算总闸门得分 (0~100) 与三档许可状态机（GATE-01，支持 PolicyRegistry 动态参数）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td_str = dt.date().isoformat()
        session_val = trading_calendar.get_session(dt).value

        # 动态权重与切换边界（未注入时 100% 回退经过验证的默认基线）
        gate_policy_cfg = typed_policy(gate_policy, IntradayRegimeGatePolicy)
        w_sent = float(gate_policy_cfg.w_sentiment)
        w_broken = float(gate_policy_cfg.w_broken)
        w_breadth = float(gate_policy_cfg.w_breadth)
        w_basis = float(gate_policy_cfg.w_basis)
        w_vol = float(gate_policy_cfg.w_volume)
        w_sum = (w_sent + w_broken + w_breadth + w_basis + w_vol) or 1.0
        w_sent, w_broken, w_breadth, w_basis, w_vol = (
            w_sent / w_sum,
            w_broken / w_sum,
            w_breadth / w_sum,
            w_basis / w_sum,
            w_vol / w_sum,
        )
        off_score_min = float(gate_policy_cfg.offensive_score_min)
        off_broken_max = float(gate_policy_cfg.offensive_broken_max)
        def_score_max = float(gate_policy_cfg.defensive_score_max)
        def_broken_min = float(gate_policy_cfg.defensive_broken_min)
        def_ld_min = int(gate_policy_cfg.defensive_limit_down_min)
        off_cap_cfg = int(gate_policy_cfg.offensive_position_cap_pct)
        div_cap_cfg = int(gate_policy_cfg.divergence_position_cap_pct)
        def_cap_cfg = min(20, int(gate_policy_cfg.defensive_position_cap_pct))

        # 1. 短线情绪得分
        s_sent = max(0.0, min(100.0, float(sentiment_score)))

        # 2. 实时炸板率惩罚（早盘 09:30–09:45 触板样本 <12 时启用贝叶斯小样本平滑，防止 3 只换手板误杀早盘黄金窗口）
        br_raw = max(0.0, float(broken_board_rate))
        br = br_raw
        early_small_sample = (
            touch_count is not None
            and touch_count < 12
            and time(9, 30) <= dt.time() <= time(9, 45)
        )
        if early_small_sample and touch_count is not None:
            br = (br_raw * touch_count + 22.0 * (12 - touch_count)) / 12.0
        if br <= 15.0:
            s_broken = 100.0
        elif br <= 22.0:
            s_broken = 85.0 + (22.0 - br) / 7.0 * 15.0
        elif br <= 35.0:
            s_broken = 45.0 + (35.0 - br) / 13.0 * 40.0
        elif br <= 48.0:
            s_broken = 10.0 + (48.0 - br) / 13.0 * 35.0
        else:
            s_broken = max(0.0, 10.0 - (br - 48.0) * 0.5)

        # 3. 赚钱效应广度：上涨家数占比 + 全市场涨跌幅中位数（权重 20%）
        med_score = max(0.0, min(100.0, 50.0 + float(median_pct) * 18.0))
        s_breadth = max(0.0, min(100.0, float(up_ratio) * 0.65 + med_score * 0.35))

        # 4. 期指盘中基差风向：IM / IF 年化贴水水平与较早盘急扩惩罚（权重 15%）
        im_shift = 0.0
        if im_basis_annualized_pct is not None:
            b_key = (td_str, "IM0")
            if b_key not in self._morning_basis_baseline:
                self._morning_basis_baseline[b_key] = float(im_basis_annualized_pct)
            im_shift = float(im_basis_annualized_pct) - self._morning_basis_baseline[b_key]
            base_im = max(0.0, min(100.0, 68.0 + float(im_basis_annualized_pct) * 2.2))
            if if_basis_annualized_pct is not None:
                base_if = max(0.0, min(100.0, 68.0 + float(if_basis_annualized_pct) * 2.5))
                s_basis = base_im * 0.65 + base_if * 0.35
            else:
                s_basis = base_im
            if im_shift <= -4.0:
                s_basis = max(0.0, s_basis - min(25.0, abs(im_shift) * 3.0))
        else:
            s_basis = 55.0

        # 5. 动态量能预期比 vs 近5日均量（权重 10%）
        s_vol = max(0.0, min(100.0, 55.0 + float(volume_vs_ma5_pct) * 1.1))

        # 6. V4 衍生品微调项（期权 Net GEX / 持仓 PCR + 中金所 IM 机构净变，上限 ±6 分，温和防踩踏）
        deriv_adj = 0.0
        deriv_notes: list[str] = []
        if option_net_gex_yi is not None:
            if option_net_gex_yi <= -0.8:
                deriv_adj -= 3.0
                deriv_notes.append(f"期权负Gamma ({option_net_gex_yi:+.2f}亿)：日内波动易放大，忌盲目左侧重仓抄底")
            elif option_net_gex_yi >= 0.8:
                deriv_notes.append(f"期权正Gamma ({option_net_gex_yi:+.2f}亿)：做市商高抛低吸有助于收敛振幅")
        if cffex_im_net_chg is not None:
            if cffex_im_net_chg <= -3000.0:
                deriv_adj -= 3.0
                deriv_notes.append(f"中金所IM机构单日净增空 {cffex_im_net_chg:.0f}手：中小盘对冲压力偏大")
            elif cffex_im_net_chg >= 3000.0:
                deriv_adj += 2.5
                deriv_notes.append(f"中金所IM机构单日净加多/平空 +{cffex_im_net_chg:.0f}手：中小盘风偏改善")
        if option_oi_pcr is not None and option_oi_pcr >= 95.0:
            deriv_notes.append(f"股票期权持仓PCR {option_oi_pcr:.1f}% 偏高：恐慌接近极值，警惕情绪反抽")

        # 跌停梯度扣分（消除 1~19 家零扣分、20 家悬崖一刀切问题）+ 昨涨停溢价联动微调
        ld_cnt_i = int(limit_down_count)
        ld_grad_penalty = min(12.0, max(0.0, (ld_cnt_i - 4) * 0.8)) if ld_cnt_i >= 5 else 0.0
        prev_zt_adj = 0.0
        if prev_zt_premium is not None:
            if prev_zt_premium <= -2.0:
                prev_zt_adj = -min(5.0, abs(prev_zt_premium + 1.0) * 1.5)
            elif prev_zt_premium >= 2.5:
                prev_zt_adj = min(4.0, (prev_zt_premium - 1.5) * 1.2)

        gate_score = round(
            max(
                0.0,
                min(
                    100.0,
                    s_sent * w_sent
                    + s_broken * w_broken
                    + s_breadth * w_breadth
                    + s_basis * w_basis
                    + s_vol * w_vol
                    + deriv_adj
                    - ld_grad_penalty
                    + prev_zt_adj,
                ),
            ),
            1,
        )

        # 盘口修正不得解除原有防守信号。回放只使用触发时冻结的分值。
        raw_score = gate_score
        hard_defense = ld_cnt_i >= def_ld_min or (br >= def_broken_min and not early_small_sample)
        if raw_score < def_score_max or hard_defense:
            index_adjustment = min(0.0, index_adjustment)
        gate_score = round(max(0.0, min(100.0, raw_score + max(-5.0, min(5.0, index_adjustment)))), 1)
        mode: IntradayRegimeMode
        if gate_score < def_score_max or hard_defense:
            mode = "DEFENSIVE_FREEZE"
            position_cap_pct = def_cap_cfg if int(limit_down_count) < 35 else 0
            allowed = list(DEFENSIVE_ALLOWED_STRATEGIES)
            action_headline = (
                f"退潮防守局（总闸门 {gate_score:.1f} 分 · 炸板率 {br:.1f}% · 跌停 {int(limit_down_count)} 家）："
                "自动禁用全部开新仓策略，仅保留持仓倒 T 减仓与破位防守预警，建议空仓或极轻仓观望。"
            )
        elif gate_score >= off_score_min and br < off_broken_max:
            mode = "OFFENSIVE"
            position_cap_pct = off_cap_cfg
            allowed = list(ALL_INTRADAY_STRATEGIES)
            action_headline = (
                f"主升进攻局（总闸门 {gate_score:.1f} 分 · 炸板率 {br:.1f}% · 涨家占比 {up_ratio:.1f}%）："
                "开放全部 7 套盘中策略，围绕主线核心进攻，单笔建议仓位上限 20%~25%。"
            )
        else:
            mode = "STRUCTURAL_DIVERGENCE"
            position_cap_pct = div_cap_cfg
            allowed = list(DIVERGENCE_ALLOWED_STRATEGIES)
            action_headline = (
                f"结构分歧局（总闸门 {gate_score:.1f} 分 · 炸板率 {br:.1f}%）："
                f"屏蔽普通后排追涨并警示打板风险，主推主线 20cm/中军套利、分时 VWAP 首踩低吸、14:30 尾盘先手与持仓做 T（总仓位 ≤ {div_cap_cfg}%）。"
            )

        return {
            "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "session": session_val,
            "mode": mode,
            "gate_score": gate_score,
            "unadjusted_gate_score": raw_score,
            "index_adjustment": round(gate_score - raw_score, 1),
            "broken_board_rate": round(br, 1),
            "up_ratio": round(float(up_ratio), 1),
            "median_pct": round(float(median_pct), 2),
            "yellow_white_diff": round(float(yellow_white_diff), 2),
            "im_basis_annualized_pct": (
                round(float(im_basis_annualized_pct), 2)
                if im_basis_annualized_pct is not None
                else None
            ),
            "im_basis_intraday_shift": round(im_shift, 2),
            "volume_vs_ma5_pct": round(float(volume_vs_ma5_pct), 2),
            "position_cap_pct": position_cap_pct,
            "allowed_strategies": allowed,
            "action_headline": action_headline,
            "factors": {
                "sentiment_score": round(s_sent, 1),
                "broken_score": round(s_broken, 1),
                "breadth_score": round(s_breadth, 1),
                "basis_score": round(s_basis, 1),
                "volume_score": round(s_vol, 1),
                "derivatives_adj": round(deriv_adj, 1),
            },
            "derivatives_context": {
                "option_oi_pcr": option_oi_pcr,
                "option_net_gex_yi": option_net_gex_yi,
                "cffex_im_net_chg": cffex_im_net_chg,
                "notes": deriv_notes,
            },
        }


