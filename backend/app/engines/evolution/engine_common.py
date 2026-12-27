"""AlphaPulse 双环自进化智能体总控引擎（EvolutionEngine · AEE v4.0）。

统筹快慢双环与四关防过拟合安全门禁：
1. **快环在线自适应（run_fast_adaptation_cycle）**：
   - 自动刷新顺指数大周期 Regime，回填盘中信号与反事实候选真实 T+1 收益；
   - 按各策略近 20 日已兑现收益运行在线专家加权（MWU + 均值回归），计算动态可靠度倍率；
   - 对显著逆风策略触发保护性降权与冷却（Lv2/Lv3 防御性降权自动执行并记审计，绝不放宽风险）；
   - 推进所有 Shadow 影子赛马提案的 Champion vs Shadow 记分与到期裁决；
   - 执行 CanaryRollbackWatchdog：若观察期新版本实盘胜率/回撤显著劣化，秒级自动回滚！
2. **慢环深度认知进化（run_slow_evolution_cycle）**：
   - 轨道 A：在反事实重放沙箱内对退化盘中策略执行 Trust-Region 局部寻优，仅放行样本外与参数高原双通过候选；
   - 轨道 B：消费龙虎榜席位动力学引擎发现的风格漂移与新晋黑马，自动沉淀席位生态优化建议；
   - 轨道 C：消费历史 AI 研报 T+5 误判与个人错题本，提炼新的 Text-Policy 审校铁律注入多智能体辩论（支持 LLM 增强与 100% 离线确定性兜底）。
3. **四关门禁与全栈治理（create_proposal / decide_proposal）**：
   - 严守 L0 红线、Walk-Forward 盲测、Shadow 双轨赛马与三档自治权限；
   - 将用户的驳回意见反写进个人错题/治理记忆，防止 Agent 反复提出同类被否决建议。
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.calendar import CN_TZ

STRATEGY_DISPLAY_NAMES: dict[str, str] = {
    "strat_01_leader_arb": "主线龙头联动套利",
    "strat_02_weak_to_strong": "真·竞价弱转强",
    "strat_03_vwap_pullback": "分时 VWAP 首踩低吸",
    "strat_04_first_yin_rebound": "强势首阴反包",
    "strat_05_tail_t1": "14:30 尾盘 T+1 先手",
    "strat_06_seal_quality": "封单质量与打板雷达",
    "strat_07_holding_t0": "持仓正/倒 T 降本",
}


def _fmt_cn_dt(dt: datetime | None) -> str:
    """将数据库 UTC 时间规范化为北京时间（YYYY-MM-DD HH:MM:SS）。"""
    if dt is None:
        return ""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
