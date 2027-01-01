
"""统一可演化策略参数注册与版本治理平面（PolicyRegistry · AEE v5.0）。

核心职责：
1. 将分散在各量化与 AI 引擎中的关键参数、权重、阈值与 Text-Policy 抽象为 12 个强类型策略域；
2. 全面支持「顺指数同周期（Regime-Indexed Policy Matrix）」独立参数槽，按大盘周期自动匹配对应策略配置；
3. 内置 L0 不可变安全红线（物理上下界、风控底线不变量、Trust-Region 单次变更步长约束），严防过拟合与风控漂移；
4. 提供 Git-like 不可变版本树持久化（SQLite `policy_versions`）、零 IO 阻塞热读取与一键秒级回滚。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

RegimeCode = Literal[
    "ALL",
    "HOT_SPECULATION",
    "TREND_BULL",
    "ROTATION_FAN",
    "BEAR_DEFENSIVE",
]

VALID_REGIMES: tuple[RegimeCode, ...] = (
    "ALL",
    "HOT_SPECULATION",
    "TREND_BULL",
    "ROTATION_FAN",
    "BEAR_DEFENSIVE",
)

REGIME_LABELS: dict[str, str] = {
    "ALL": "全局基准",
    "HOT_SPECULATION": "情绪主升 · 连板进攻期",
    "TREND_BULL": "顺指数主升 · 趋势中军期",
    "ROTATION_FAN": "缩量电风扇 · 结构轮动期",
    "BEAR_DEFENSIVE": "退潮防守 · 流动性收缩期",
}

AutonomyLevel = Literal["lv1_advisory", "lv2_guarded_semi", "lv3_bounded_auto"]

HOLDING_T0_STRATEGY = "strat_07_holding_t0"
LEADER_MAX_DIST_VWAP_PCT = 3.8

DEFAULT_INTRADAY_STRATEGY_IDS: tuple[str, ...] = (
    "strat_01_leader_arb",
    "strat_02_weak_to_strong",
    "strat_03_vwap_pullback",
    "strat_04_first_yin_rebound",
    "strat_05_tail_t1",
    "strat_06_seal_quality",
    HOLDING_T0_STRATEGY,
)


# =============================================================================
# 1. 可演化策略域强类型 Schema（内嵌 L0 物理边界与不变量守卫）
# =============================================================================
class MarketCycleRegimePolicy(BaseModel):
    """域 1：顺指数同周期识别阈值与周期级顺势风格决策配置。"""

    bull_index_score_min: float = Field(default=62.0, ge=50.0, le=78.0, description="判定趋势主升的最低指数趋势分")
    bear_index_score_max: float = Field(default=38.0, ge=22.0, le=48.0, description="判定退潮防守的最高指数趋势分")
    hot_sentiment_min: float = Field(default=62.0, ge=50.0, le=78.0, description="判定情绪主升的最低情绪温度")
    hot_broken_rate_max: float = Field(default=28.0, ge=18.0, le=38.0, description="判定情绪主升的最大允许炸板率(%)")
    fan_volume_ratio_max: float = Field(default=0.96, ge=0.75, le=1.15, description="判定缩量电风扇轮动的量能比上限")
    bear_breadth_ma20_max: float = Field(default=32.0, ge=15.0, le=45.0, description="判定退潮防守的 MA20 市场宽度上限(%)")
    trend_breadth_ma60_min: float = Field(default=52.0, ge=38.0, le=72.0, description="判定指数趋势牛的 MA60 宽度下限(%)")
    hysteresis_points: float = Field(3.5, ge=0, le=5, description="原周期退出缓冲分，降低日间反复切换")
    bear_sentiment_max: float = Field(34, ge=20, le=45, description="情绪退潮分数上限，须同时满足高炸板率")
    bear_broken_rate_min: float = Field(40, ge=32, le=60, description="情绪退潮触发炸板率下限(%)")
    hot_index_score_min: float = Field(48, ge=40, le=65, description="情绪主升所需指数趋势分")
    hot_min_boards: int = Field(4, ge=2, le=8, description="情绪主升连板高度，满足量能条件时可替代")
    hot_volume_ratio_min: float = Field(1.02, ge=0.9, le=1.5, description="连板高度不足时所需量能比")
    # 顺指数仓位与风格倍率（按周期差异化）
    regime_position_multiplier: float = Field(default=1.0, ge=0.15, le=1.15, description="当前周期顺指数仓位调节系数")
    preferred_style: str = Field(default="balanced", description="当前周期顺势主攻风格标签")
    preferred_strategies: list[str] = Field(
        default_factory=lambda: [
            "strat_01_leader_arb",
            "strat_03_vwap_pullback",
            "strat_05_tail_t1",
        ],
        description="与当前指数周期最契合的优先策略清单",
    )

    @model_validator(mode="after")
    def _check_invariants(self) -> MarketCycleRegimePolicy:
        if self.bull_index_score_min - self.bear_index_score_max < 12.0:
            raise ValueError("L0红线：多空周期判定带间距必须 ≥ 12 分，避免状态频繁抖动")
        if self.bear_broken_rate_min <= self.hot_broken_rate_max:
            raise ValueError("退潮炸板率下限须高于情绪主升炸板率上限")
        return self


# 先用全局阈值识别周期，再读该周期的风格。局部槽无法反向参与自身识别。
REGIME_STYLE_FIELDS = frozenset({"regime_position_multiplier", "preferred_style", "preferred_strategies"})


class IntradayRegimeGatePolicy(BaseModel):
    """域 2：盘中大盘红绿灯总闸门（GATE-01）五维权重与状态机边界。"""

    w_sentiment: float = Field(default=0.30, ge=0.15, le=0.45, description="短线情绪得分权重")
    w_broken: float = Field(default=0.25, ge=0.12, le=0.40, description="实时炸板率惩罚权重")
    w_breadth: float = Field(default=0.20, ge=0.10, le=0.35, description="涨跌家数广度权重")
    w_basis: float = Field(default=0.15, ge=0.05, le=0.28, description="IM/IF期指基差权重")
    w_volume: float = Field(default=0.10, ge=0.04, le=0.22, description="量能预期比权重")
    offensive_score_min: float = Field(default=62.0, ge=55.0, le=74.0, description="进入主升进攻局最低分")
    offensive_broken_max: float = Field(default=28.0, ge=20.0, le=35.0, description="进攻局最大允许炸板率(%)")
    defensive_score_max: float = Field(default=38.0, ge=28.0, le=46.0, description="触发退潮防守局分数线")
    defensive_broken_min: float = Field(default=45.0, ge=36.0, le=55.0, description="触发退潮防守局炸板率线(%)")
    defensive_limit_down_min: int = Field(default=20, ge=12, le=30, description="触发退潮防守局跌停家数线")
    offensive_position_cap_pct: int = Field(default=80, ge=50, le=85, description="进攻局总仓位上限(%)")
    divergence_position_cap_pct: int = Field(default=50, ge=25, le=60, description="分歧局总仓位上限(%)")
    defensive_position_cap_pct: int = Field(default=15, ge=0, le=20, description="防守局总仓位上限(%) · L0≤20%")

    @model_validator(mode="after")
    def _check_invariants(self) -> IntradayRegimeGatePolicy:
        w_sum = self.w_sentiment + self.w_broken + self.w_breadth + self.w_basis + self.w_volume
        if abs(w_sum - 1.0) > 0.03:
            raise ValueError(f"L0红线：总闸门五维权重和必须接近 1.0（当前 {w_sum:.3f}）")
        if self.offensive_score_min - self.defensive_score_max < 14.0:
            raise ValueError("L0红线：进攻局与防守局分数带间距必须 ≥ 14 分")
        if self.defensive_position_cap_pct > 20:
            raise ValueError("L0红线：退潮防守局仓位上限严禁超过 20%")
        return self


COOLED_CONFIDENCE_CEILING = 62.0


class IntradayStrategyMatrixPolicy(BaseModel):
    """域 3：七大盘中实战策略置信度倍率（快环 MWU）、冷却开关与微结构门槛。"""

    multipliers: dict[str, float] = Field(
        default_factory=lambda: {sid: 1.0 for sid in DEFAULT_INTRADAY_STRATEGY_IDS},
        description="各盘中策略动态可靠度倍率 [0.30, 1.35]",
    )
    cooled_strategies: list[str] = Field(
        default_factory=list,
        description="因近期显著逆风进入自动保护性冷却观察的策略 ID 列表",
    )
    cooled_confidence_cap: float = Field(
        COOLED_CONFIDENCE_CEILING, ge=48, le=COOLED_CONFIDENCE_CEILING, multiple_of=0.1,
        description="冷却策略最终置信度上限，低于展示门槛时仅保留候选观察（持仓做 T 除外）",
    )
    max_dist_vwap_pct: float = Field(
        default=3.8, ge=1.8, le=4.8, description="策略 01、02、04、05 最大追高偏离 VWAP (%)，01 最多 3.8%"
    )
    tail_min_above_vwap_ratio: float = Field(default=0.80, ge=0.62, le=0.92, description="尾盘T+1策略全天站稳VWAP时长下限")
    tail_max_ret_5m: float = Field(default=2.5, ge=1.2, le=3.5, description="尾盘防偷袭 5m 最大涨速(%)")
    w2s_min_open_pct: float = Field(default=1.5, ge=0.5, le=3.5, description="真弱转强竞价高开下限(%)")
    w2s_max_open_pct: float = Field(default=6.8, ge=4.5, le=8.0, description="真弱转强竞价高开上限(%)")
    w2s_min_auction_ratio_pct: float = Field(default=6.0, ge=3.5, le=12.0, description="弱转强竞价占昨成交额下限(%)")
    vwap_min_above_ratio: float = Field(default=0.75, ge=0.58, le=0.90, description="VWAP首次回踩低吸日内强势占比下限")
    seal_decay_alert_pct: float = Field(default=-45.0, ge=-60.0, le=-28.0, description="防炸板 1m 买一封单衰减警戒线(%)")
    t0_min_net_spread_pct: float = Field(default=1.2, ge=0.8, le=2.5, description="持仓做T扣除摩擦后最小净降本空间(%)")
    lhb_dump_penalty_weight: float = Field(default=18.0, ge=6.0, le=32.0, description="龙虎榜高砸盘概率置信度扣分系数")
    lhb_lock_boost_weight: float = Field(default=12.0, ge=0.0, le=22.0, description="龙虎榜锁仓/加仓共振置信度加分系数")
    min_emit_confidence: float = Field(default=58.0, ge=48.0, le=78.0, description="策略信号对外展示的最低置信度门槛")

    @model_validator(mode="after")
    def _check_invariants(self) -> IntradayStrategyMatrixPolicy:
        cleaned: dict[str, float] = {}
        for sid in DEFAULT_INTRADAY_STRATEGY_IDS:
            val = float(self.multipliers.get(sid, 1.0))
            if not (0.30 <= val <= 1.35):
                raise ValueError(f"L0红线：策略 {sid} 倍率 {val} 超出 [0.30, 1.35] 安全范围")
            cleaned[sid] = round(val, 3)
        self.multipliers = cleaned
        if self.w2s_max_open_pct <= self.w2s_min_open_pct + 1.0:
            raise ValueError("L0红线：弱转强竞价开盘区间宽度须 > 1%")
        return self


class LhbSeatDynamicsPolicy(BaseModel):
    """域 4：龙虎榜席位动力学、五态行为概率与六维观察池权重配置。"""

    decay_half_life_days: float = Field(default=30.0, ge=15.0, le=60.0, description="席位轨迹时间指数衰减半衰期(交易日)")
    bayes_prior_strength: float = Field(default=6.0, ge=3.0, le=15.0, description="经验贝叶斯先验等效样本强度 M0")
    drift_js_threshold: float = Field(default=0.18, ge=0.10, le=0.35, description="席位近15日vs90日风格漂移 JS 散度阈值")
    alliance_pmi_min: float = Field(default=2.3, ge=1.5, le=4.0, description="识别协同/疑似马甲军团最小 PMI")
    alliance_same_exit_min: float = Field(default=0.60, ge=0.45, le=0.85, description="识别马甲军团最小次日同步卖出率")
    toxic_synergy_alpha_max: float = Field(default=-2.2, ge=-5.0, le=-1.0, description="识别毒药同车组合的超额收益阈值(%)")
    # 五态概率映射为席位博弈加减分系数（L0强制砸盘/对倒系数为负，锁仓/加仓为正）
    score_w_lock_hold: float = Field(default=26.0, ge=10.0, le=42.0, description="锁仓格局概率正向权重")
    score_w_add_position: float = Field(default=32.0, ge=12.0, le=48.0, description="分歧加仓概率正向权重")
    score_w_sell_strength: float = Field(default=-6.0, ge=-18.0, le=4.0, description="冲高顺势兑现微调权重")
    score_w_intraday_t0: float = Field(default=-20.0, ge=-38.0, le=-5.0, description="高频量化做T概率负向权重")
    score_w_dump_open: float = Field(default=-34.0, ge=-52.0, le=-12.0, description="次日核砸概率负向权重")
    # 六维核心观察池评分权重
    w_echelon: float = Field(default=0.25, ge=0.12, le=0.38, description="梯队周期维度权重")
    w_capital: float = Field(default=0.20, ge=0.10, le=0.35, description="资金承接维度权重")
    w_lhb: float = Field(default=0.20, ge=0.10, le=0.35, description="龙虎席位博弈维度权重")
    w_popularity: float = Field(default=0.15, ge=0.05, le=0.28, description="人气与股性基因维度权重")
    w_sector: float = Field(default=0.10, ge=0.05, le=0.25, description="板块带动维度权重")
    w_catalyst: float = Field(default=0.10, ge=0.04, le=0.22, description="消息催化与排雷维度权重")

    @model_validator(mode="after")
    def _check_invariants(self) -> LhbSeatDynamicsPolicy:
        w_sum = (
            self.w_echelon
            + self.w_capital
            + self.w_lhb
            + self.w_popularity
            + self.w_sector
            + self.w_catalyst
        )
        if abs(w_sum - 1.0) > 0.03:
            raise ValueError(f"L0红线：六维核心观察池权重和必须接近 1.0（当前 {w_sum:.3f}）")
        if self.score_w_dump_open >= 0 or self.score_w_intraday_t0 >= 0:
            raise ValueError("L0红线：砸盘与高频量化做T映射系数严禁为正")
        return self


class CrossMarketFusionPolicy(BaseModel):
    """域 5：六层跨市场资金共振权重与四层宏观风控联动折扣配置。"""

    w_global_cross_border: float = Field(default=0.22, ge=0.10, le=0.35, description="L1 全球流动性与跨境资金权重")
    w_national_etf: float = Field(default=0.16, ge=0.08, le=0.28, description="L2 国家队与宽基ETF份额权重")
    w_derivatives_inst: float = Field(default=0.20, ge=0.10, le=0.32, description="L3 期权与中金所机构持仓权重")
    w_domestic_cycle: float = Field(default=0.14, ge=0.06, le=0.26, description="L4 国内五维顶底周期权重")
    w_sector_rrg: float = Field(default=0.13, ge=0.06, le=0.25, description="L5 行业RRG轮动结构权重")
    w_short_term_sentiment: float = Field(default=0.15, ge=0.06, le=0.28, description="L6 短线连板与情绪权重")
    vix_warn_level: float = Field(default=23.0, ge=18.0, le=28.0, description="VIX 波动警示线")
    vix_high_level: float = Field(default=28.0, ge=24.0, le=35.0, description="VIX 高危压缩仓位线")
    macro_cap_penalty_scale: float = Field(default=1.0, ge=0.6, le=1.5, description="宏观风险仓位折扣力度倍率")

    @model_validator(mode="after")
    def _check_invariants(self) -> CrossMarketFusionPolicy:
        w_sum = (
            self.w_global_cross_border
            + self.w_national_etf
            + self.w_derivatives_inst
            + self.w_domestic_cycle
            + self.w_sector_rrg
            + self.w_short_term_sentiment
        )
        if abs(w_sum - 1.0) > 0.03:
            raise ValueError(f"L0红线：六层跨市场融合权重和必须接近 1.0（当前 {w_sum:.3f}）")
        if self.vix_high_level - self.vix_warn_level < 3.0:
            raise ValueError("L0红线：VIX 高危线必须高于警示线至少 3 点")
        return self


class TrendLeftRightPolicy(BaseModel):
    """域 6：个股左右侧趋势评估权重与防接飞刀风控配置。"""

    w_left_drawdown: float = Field(default=0.24, ge=0.12, le=0.36, description="左侧深跌赔率权重")
    w_left_oversold: float = Field(default=0.20, ge=0.10, le=0.32, description="左侧RSI超卖权重")
    w_left_shrink: float = Field(default=0.18, ge=0.08, le=0.30, description="左侧地量缩量权重")
    w_left_support: float = Field(default=0.20, ge=0.10, le=0.32, description="左侧支撑带承接权重")
    w_left_valuation: float = Field(default=0.18, ge=0.08, le=0.32, description="左侧估值安全垫权重")
    knife_ret_5d_trigger: float = Field(default=-8.5, ge=-12.0, le=-5.5, description="防接飞刀 5日急跌触发线(%)")
    knife_ma20_slope_trigger: float = Field(default=-2.2, ge=-4.0, le=-1.2, description="防接飞刀 MA20 空头斜率线(%)")
    right_atr_stop_mult: float = Field(default=1.8, ge=1.2, le=2.6, description="右侧趋势 ATR 止损倍数")

    @model_validator(mode="after")
    def _check_invariants(self) -> TrendLeftRightPolicy:
        w_sum = (
            self.w_left_drawdown
            + self.w_left_oversold
            + self.w_left_shrink
            + self.w_left_support
            + self.w_left_valuation
        )
        if abs(w_sum - 1.0) > 0.03:
            raise ValueError(f"L0红线：左侧五维权重和必须接近 1.0（当前 {w_sum:.3f}）")
        return self


class TradeAdvisorPolicy(BaseModel):
    """域 7：个股作战卡止损止盈、仓位纪律与买前反冲动体检参数。"""

    default_stop_loss_pct: float = Field(default=-6.0, ge=-10.0, le=-3.0, description="默认结构止损上限(%) · L0不得宽于-10%")
    trailing_trigger_pct: float = Field(default=8.0, ge=4.0, le=18.0, description="启动移动止盈的最低浮盈(%)")
    trailing_drawdown_pct: float = Field(default=5.0, ge=2.5, le=9.0, description="浮盈回撤止盈触发幅度(%)")
    lhb_dump_checklist_warn_prob: float = Field(default=0.38, ge=0.25, le=0.55, description="买前体检触发龙虎榜防砸黄灯概率线")
    lhb_dump_checklist_block_prob: float = Field(default=0.55, ge=0.40, le=0.75, description="买前体检触发龙虎榜高危拦截概率线")
    max_single_position_pct: float = Field(default=22.0, ge=8.0, le=25.0, description="单票建议仓位上限(%) · L0≤25%")
    checklist_min_readiness: float = Field(default=62.0, ge=50.0, le=78.0, description="买前体检建议放行最低就绪分")

    @model_validator(mode="after")
    def _check_invariants(self) -> TradeAdvisorPolicy:
        if self.lhb_dump_checklist_block_prob - self.lhb_dump_checklist_warn_prob < 0.10:
            raise ValueError("L0红线：龙虎榜体检红灯拦截概率须比黄灯高至少 0.10")
        return self


_TECH_MIN, _TECH_MAX = 0.10, 0.35
_RISK_MIN, _RISK_MAX = 0.20, 0.40


class AiDebateTextPolicy(BaseModel):
    """域 8：多智能体对抗辩论权重、Text-Policy 反思审校准则与周期协同提示。"""

    w_technical: float = Field(default=0.22, ge=_TECH_MIN, le=_TECH_MAX, description="技术结构分析师权重")
    w_capital_lhb: float = Field(default=0.24, ge=0.10, le=0.38, description="资金流与龙虎榜席位分析师权重")
    w_fundamental: float = Field(default=0.16, ge=0.06, le=0.32, description="基本面与估值分析师权重")
    w_macro_cycle: float = Field(default=0.14, ge=0.06, le=0.30, description="宏观与指数周期分析师权重")
    w_bear_risk_audit: float = Field(default=0.24, ge=_RISK_MIN, le=_RISK_MAX, description="空头风控与证伪审计权重 · L0≥0.20")
    regime_playbook_hint: str = Field(
        default="优先核验当前个股是否与大盘指数周期及主线资金方向一致，严禁逆势无逻辑追高。",
        max_length=500,
        description="注入多智能体辩论与 Copilot 的当前周期行动纲领",
    )
    evolution_guidelines: list[str] = Field(
        default_factory=lambda: [
            "若标的近3日龙虎榜高频量化或高砸盘席位占比偏高，多头结论必须附带次日冲高兑现与开盘承接证伪条件。",
            "在缩量电风扇轮动期，优先评估回踩 VWAP 低吸与高辨识度核心中军，严控后排跟风接力评级。",
        ],
        max_length=12,
        description="由历史研报 T+5 误判与复盘错题自动演化沉淀的结构化审校准则（Text-Policy）",
    )

    def bounded_risk_shift(self, requested: float) -> float:
        """技术和风控同额反向调整，两端始终保留在各自的合法区间。"""
        lower = max(_RISK_MIN - self.w_bear_risk_audit, self.w_technical - _TECH_MAX)
        upper = min(_RISK_MAX - self.w_bear_risk_audit, self.w_technical - _TECH_MIN)
        return max(lower, min(upper, requested))

    @model_validator(mode="after")
    def _check_invariants(self) -> AiDebateTextPolicy:
        w_sum = (
            self.w_technical
            + self.w_capital_lhb
            + self.w_fundamental
            + self.w_macro_cycle
            + self.w_bear_risk_audit
        )
        if abs(w_sum - 1.0) > 0.03:
            raise ValueError(f"L0红线：多智能体辩论五角色权重和必须接近 1.0（当前 {w_sum:.3f}）")
        if self.w_bear_risk_audit < _RISK_MIN:
            raise ValueError("L0红线：空头风控与证伪审计权重不可低于 0.20")
        return self


class ScreenerFactorWeightsPolicy(BaseModel):
    """域 9（AEE v5.0）：多因子选股打分权重（由 Factor IC Lab 滚动 RankIC 动态驱动演化）。"""

    w_momentum_rps: float = Field(default=0.28, ge=0.08, le=0.45, description="动量与 RPS 相对强弱因子权重")
    w_capital_flow: float = Field(default=0.22, ge=0.08, le=0.40, description="主力资金流与量价承接因子权重")
    w_trend_quality: float = Field(default=0.20, ge=0.08, le=0.35, description="多周期趋势结构与均线排列权重")
    w_valuation_quality: float = Field(default=0.16, ge=0.05, le=0.35, description="估值分位与基本面质量权重")
    w_low_volatility: float = Field(default=0.14, ge=0.05, le=0.35, description="低波防御与回撤控制因子权重")

    @model_validator(mode="after")
    def _check_sum(self) -> ScreenerFactorWeightsPolicy:
        w_sum = (
            self.w_momentum_rps
            + self.w_capital_flow
            + self.w_trend_quality
            + self.w_valuation_quality
            + self.w_low_volatility
        )
        if not (0.97 <= w_sum <= 1.03):
            raise ValueError(f"L0红线：多因子选股五维权重和必须接近 1.0（当前 {w_sum:.3f}）")
        return self


class DerivativeSignalPolicy(BaseModel):
    pcr_high: float = Field(95, ge=80, le=130)
    pcr_low: float = Field(55, ge=30, le=75)
    gex_scale: float = Field(10, ge=5, le=15)


class NewsScoringPolicy(BaseModel):
    positive_min: float = Field(0.22, ge=0.10, le=0.65)
    negative_min: float = Field(0.22, ge=0.10, le=0.65)


class AlertThresholdPolicy(BaseModel):
    min_turnover_yuan: float = Field(20_000_000, ge=5_000_000, le=100_000_000)


# 新域默认值与原有阈值相同。
POLICY_SCHEMAS: dict[str, dict[str, Any]] = {
    "derivatives.signal_thresholds": {
        "model": DerivativeSignalPolicy, "tier": "L1", "label": "期权情绪与敞口",
        "description": "持仓 PCR 上下界与净 GEX 贡献系数",
    },
    "news.catalyst_scoring": {
        "model": NewsScoringPolicy, "tier": "L1", "label": "资讯催化方向",
        "description": "普通资讯词典得分的正负向分级界限，保留特殊事件规则",
    },
    "automation.alert_thresholds": {
        "model": AlertThresholdPolicy, "tier": "L1", "label": "盘中异动预警",
        "description": "三分钟异动最小成交额，不覆盖用户的个股涨速规则",
    },
    "market.cycle_regime": {
        "model": MarketCycleRegimePolicy,
        "label": "顺指数周期识别与风格配置",
        "tier": "L1",
        "description": "控制四类顺指数周期（情绪主升/趋势牛/缩量轮动/退潮防守）识别边界、顺周期策略偏好与仓位调节倍率。",
    },
    "intraday.regime_gate": {
        "model": IntradayRegimeGatePolicy,
        "label": "盘中红绿灯总闸门 (GATE-01)",
        "tier": "L1",
        "description": "控制总闸门五维因子权重、进攻/分歧/防守切换阈值与三档仓位上限。",
    },
    "intraday.strategy_matrix": {
        "model": IntradayStrategyMatrixPolicy,
        "label": "七大盘中实战策略矩阵",
        "tier": "L1",
        "description": "控制 STRAT-01~07 实时 MWU 可靠度倍率、冷却开关、微结构门槛与龙虎榜博弈修正权重。",
    },
    "lhb.seat_dynamics": {
        "model": LhbSeatDynamicsPolicy,
        "label": "龙虎榜席位动力学与六维观察池",
        "tier": "L1",
        "description": "控制席位五态概率半衰期、贝叶斯先验、漂移告警线、协同图谱阈值及盘后六维观察池评分权重。",
    },
    "fusion.cross_market": {
        "model": CrossMarketFusionPolicy,
        "label": "跨市场六层融合与四层风控联动",
        "tier": "L1",
        "description": "控制全球宏观/国家队/衍生品/国内周期/行业RRG/情绪六层权重及海外风险仓位折扣力度。",
    },
    "trend.left_right": {
        "model": TrendLeftRightPolicy,
        "label": "趋势左右侧评分与防接飞刀",
        "tier": "L1",
        "description": "控制左侧五维权重、防接飞刀熔断条件及右侧趋势 ATR 止损倍数。",
    },
    "advisor.trade_plan": {
        "model": TradeAdvisorPolicy,
        "label": "个股作战卡与买前风控体检",
        "tier": "L1",
        "description": "控制结构止损上限、移动止盈参数、买前体检龙虎榜防砸门槛及单票仓位上限。",
    },
    "ai.debate_policy": {
        "model": AiDebateTextPolicy,
        "label": "AI 多智能体辩论与 Text-Policy",
        "tier": "L2",
        "description": "控制多空对抗各角色权重、当前周期协同指令与历史误判沉淀的 Text-Policy 审校准则。",
    },
    "screener.factor_weights": {
        "model": ScreenerFactorWeightsPolicy,
        "label": "多因子选股与 RankIC 权重矩阵",
        "tier": "L1",
        "description": "控制多因子选股打分的动量/资金/趋势/估值/低波五维权重，由 Factor IC Lab 滚动 RankIC 驱动演进。",
    },
}

# 按四大顺指数大周期预置的专业默认差异化参数（与 ALL 合并作为初始基线，后续可被进化引擎独立演进）
REGIME_PRESET_OVERRIDES: dict[str, dict[str, dict[str, Any]]] = {
    "HOT_SPECULATION": {
        "market.cycle_regime": {
            "regime_position_multiplier": 1.05,
            "preferred_style": "主线龙头接力与20cm高弹性进攻",
            "preferred_strategies": [
                "strat_01_leader_arb",
                "strat_02_weak_to_strong",
                "strat_04_first_yin_rebound",
                "strat_06_seal_quality",
            ],
        },
        "intraday.strategy_matrix": {
            "multipliers": {
                "strat_01_leader_arb": 1.15,
                "strat_02_weak_to_strong": 1.12,
                "strat_03_vwap_pullback": 1.0,
                "strat_04_first_yin_rebound": 1.10,
                "strat_05_tail_t1": 0.95,
                "strat_06_seal_quality": 1.12,
                "strat_07_holding_t0": 0.95,
            },
            "lhb_lock_boost_weight": 15.0,
        },
        "ai.debate_policy": {
            "regime_playbook_hint": "当前处于【情绪主升·连板进攻期】：顺势聚焦主线核心龙头、20cm先锋与真弱转强换手卡位，重视格局游资锁仓共振，容忍合理高位换手。",
        },
    },
    "TREND_BULL": {
        "market.cycle_regime": {
            "regime_position_multiplier": 1.05,
            "preferred_style": "顺指数核心中军、趋势主升与机构共振",
            "preferred_strategies": [
                "strat_01_leader_arb",
                "strat_03_vwap_pullback",
                "strat_05_tail_t1",
            ],
        },
        "intraday.strategy_matrix": {
            "multipliers": {
                "strat_01_leader_arb": 1.05,
                "strat_02_weak_to_strong": 0.95,
                "strat_03_vwap_pullback": 1.18,
                "strat_04_first_yin_rebound": 1.0,
                "strat_05_tail_t1": 1.12,
                "strat_06_seal_quality": 0.90,
                "strat_07_holding_t0": 1.0,
            },
            "max_dist_vwap_pct": 3.4,
        },
        "ai.debate_policy": {
            "regime_playbook_hint": "当前处于【顺指数主升·趋势中军期】：优先选择站稳 MA20 且获机构/大资金净买的行业趋势中军，顺沿 VWAP 回踩低吸持有，降低纯小盘情绪博弈权重。",
        },
    },
    "ROTATION_FAN": {
        "market.cycle_regime": {
            "regime_position_multiplier": 0.72,
            "preferred_style": "缩量电风扇轮动·去弱留强低吸与高抛做T",
            "preferred_strategies": [
                "strat_03_vwap_pullback",
                "strat_05_tail_t1",
                "strat_07_holding_t0",
            ],
        },
        "intraday.strategy_matrix": {
            "multipliers": {
                "strat_01_leader_arb": 0.92,
                "strat_02_weak_to_strong": 0.78,
                "strat_03_vwap_pullback": 1.12,
                "strat_04_first_yin_rebound": 0.85,
                "strat_05_tail_t1": 1.15,
                "strat_06_seal_quality": 0.72,
                "strat_07_holding_t0": 1.18,
            },
            "max_dist_vwap_pct": 2.9,
            "lhb_dump_penalty_weight": 24.0,
        },
        "advisor.trade_plan": {
            "default_stop_loss_pct": -5.0,
            "trailing_trigger_pct": 6.0,
            "trailing_drawdown_pct": 3.8,
            "max_single_position_pct": 15.0,
        },
        "ai.debate_policy": {
            "regime_playbook_hint": "当前处于【缩量电风扇轮动期】：切忌盘中脉冲追高打板，严防高砸盘与高频量化席位次日兑现，优先执行回踩 VWAP 低吸、14:30 尾盘先手与持仓冲高倒 T。",
        },
    },
    "BEAR_DEFENSIVE": {
        "market.cycle_regime": {
            "regime_position_multiplier": 0.35,
            "preferred_style": "退潮防守·严控回撤与持仓倒T减仓",
            "preferred_strategies": ["strat_07_holding_t0"],
        },
        "intraday.regime_gate": {
            "offensive_score_min": 68.0,
            "defensive_score_max": 42.0,
            "divergence_position_cap_pct": 35,
            "defensive_position_cap_pct": 10,
        },
        "intraday.strategy_matrix": {
            "multipliers": {
                "strat_01_leader_arb": 0.65,
                "strat_02_weak_to_strong": 0.55,
                "strat_03_vwap_pullback": 0.75,
                "strat_04_first_yin_rebound": 0.60,
                "strat_05_tail_t1": 0.70,
                "strat_06_seal_quality": 0.50,
                "strat_07_holding_t0": 1.20,
            },
            "max_dist_vwap_pct": 2.4,
            "lhb_dump_penalty_weight": 28.0,
            "min_emit_confidence": 68.0,
        },
        "advisor.trade_plan": {
            "default_stop_loss_pct": -4.5,
            "trailing_trigger_pct": 5.0,
            "trailing_drawdown_pct": 3.0,
            "max_single_position_pct": 10.0,
            "checklist_min_readiness": 72.0,
        },
        "ai.debate_policy": {
            "regime_playbook_hint": "当前处于【退潮防守期】：现金为王，优先排查持仓破位与公告/席位砸盘风险，禁止左侧接飞刀与逆势接力，仅关注极少数逆势抗跌核心或倒T降本。",
        },
    },
}

# 单次演进的 Trust-Region 相对/绝对步长限制（防元策略震荡）
WEIGHT_MAX_DELTA = 0.08
SCALAR_MAX_REL_STEP = 0.20
