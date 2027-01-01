"""自进化治理参数。实时修正和学习力度只允许人工配置，不参加慢环寻优。"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

MIN_PAIRED_DAYS = 12
# 独立观察从激活次日开始，最后一日的 T+1 需再等一个交易日。
PAIRED_CANARY_DAYS = MIN_PAIRED_DAYS + 1


class EvolutionAdaptationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)

    live_enabled: bool = Field(True, description="启用盘中大盘修正")
    max_quote_age_seconds: int = Field(90, ge=15, le=180, description="报价最长时延（秒）")
    min_live_indices: int = Field(3, ge=3, le=4, description="最少有效指数（只）")
    neutral_move_pct: float = Field(0.25, ge=0, le=1, description="忽略涨跌幅（%）")
    full_move_pct: float = Field(2.0, ge=1, le=5, description="达到修正上限的涨跌幅（%）")
    max_gate_adjustment: float = Field(
        3.0, ge=0, le=5, multiple_of=0.1, description="总闸门最多加减（分）"
    )
    max_risk_shift_pct: float = Field(2.0, ge=0, le=4, description="风控审计权重最多调整（百分点）")

    lookback_days: int = Field(30, ge=10, le=90, description="反馈窗口（交易日）")
    min_samples: int = Field(5, ge=5, le=30, description="单策略最少兑现样本（笔）")
    learning_rate: float = Field(0.12, ge=0.02, le=0.18, description="快环学习率")
    mean_reversion: float = Field(0.03, ge=0, le=0.08, description="向基准倍率回归的比例")
    max_multiplier_step: float = Field(0.12, ge=0.03, le=0.18, description="单次倍率最大变化")
    market_return_weight: float = Field(0.35, ge=0, le=0.6, description="同期指数收益扣除比例")
    bull_miss_pct: float = Field(-3.0, ge=-10, le=-1, description="看多研报 T+5 误判线（%）")
    ai_min_samples: int = Field(5, ge=5, le=50, description="调整辩论权重最少配对研报（份）")
    ai_mean_floor_pct: float = Field(
        -2.0, ge=-8, le=-0.5, description="提议提高风控权重的均收上限（%）"
    )
    ai_risk_step_pct: float = Field(3.0, ge=0, le=4, description="风控权重提案步长（百分点）")

    @model_validator(mode="after")
    def check_range(self) -> "EvolutionAdaptationConfig":
        if self.full_move_pct - self.neutral_move_pct < 0.5 - 1e-9:
            raise ValueError("达到上限的涨跌幅需比忽略区间至少高 0.5 个百分点")
        return self

    @classmethod
    def fields_catalog(cls) -> list[dict[str, Any]]:
        """界面直接使用与后端一致的默认值和边界。"""
        return [
            {
                "name": name,
                **{
                    key: field.get(key)
                    for key in ("type", "description", "minimum", "maximum", "default")
                },
            }
            for name, field in cls.model_json_schema()["properties"].items()
        ]
