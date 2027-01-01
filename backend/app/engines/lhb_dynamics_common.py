"""龙虎榜席位动力学、跨日操作轨迹、五态次日行为预测与协同图谱引擎（LhbDynamicsEngine · AEE v4.0）。

核心算法设计：
1. **全量历史沉淀与零付费水合**：每日 18:30 全量采集当日全部上榜个股买卖前五至 DuckDB `lhb_seat_history`，
   并支持后台渐进水合近 90 交易日与自动回灌已有 SQLite `lhb_seat_details`；
2. **跨日轨迹配对与 Censoring Bias（未上榜审查偏误）双轨处理**：
   - 仅在 T+1 再次上榜（或 T+1/T+2 出三日榜）时打上可观测 5 态行为标签：
     `DUMP_OPEN`（核按钮/早盘砸盘）、`SELL_ON_STRENGTH`（冲高顺势兑现）、`LOCK_HOLD`（锁仓格局）、
     `ADD_POSITION`（分歧继续加仓）、`INTRADAY_T0`（高频双向做 T）；
   - 对 T+1 未上榜样本标记 `UNOBSERVED_CENSORED`，绝不污染行动转移概率，但 100% 参与全样本次日竞价/冲高/回撤/3日溢价期望统计；
3. **时间指数衰减 + Dirichlet-Multinomial 经验贝叶斯收缩**：
   - 半衰期与先验强度均由 `PolicyRegistry("lhb.seat_dynamics")` 实时控制，样本少时向类别先验平滑收缩，杜绝小样本极端误判；
4. **风格漂移侦测（JS 散度）+ 轻量 PMI 协同/马甲/毒药同车图谱**：
   - 自动识别老游资近期由格局变砸盘、新晋高胜率马甲席位、疑似分仓协同军团与毒药同车风险；
5. **单股多席位博弈聚合与反向联动**：
   - 输出单股次日五态概率向量、协同修正与具名反制剧本，直接反哺复盘观察池、盘中策略置信度与买前风控体检。
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Hashable, Iterable, Iterator
from typing import Any


def distinct_seat_trades[T](entries: Iterable[tuple[str, Hashable, T]]) -> Iterator[T]:
    """同一组买卖金额的席位可同时登上两榜。两侧取最大重数，保留单侧同名多席。"""
    counts = {"buy": Counter(), "sell": Counter()}
    for side, key, row in entries:
        other = "sell" if side == "buy" else "buy"
        counts[side][key] += 1
        if counts[side][key] > counts[other][key]:
            yield row


ACTION_KEYS: tuple[str, ...] = (
    "dump_open",
    "sell_on_strength",
    "lock_hold",
    "add_position",
    "intraday_t0",
)

ACTION_LABELS: dict[str, str] = {
    "dump_open": "核砸/早盘砸盘",
    "sell_on_strength": "冲高顺势兑现",
    "lock_hold": "锁仓格局持有",
    "add_position": "分歧继续加仓",
    "intraday_t0": "高频双向做T",
}

OBSERVED_ACTION_TO_KEY: dict[str, str] = {
    "DUMP_OPEN": "dump_open",
    "SELL_ON_STRENGTH": "sell_on_strength",
    "LOCK_HOLD": "lock_hold",
    "ADD_POSITION": "add_position",
    "INTRADAY_T0": "intraday_t0",
}

# 按制度/大类设定的先验五态概率分布（经验贝叶斯收缩锚点，和为 1.0）
CATEGORY_PRIORS: dict[str, tuple[float, float, float, float, float]] = {
    # (dump_open, sell_on_strength, lock_hold, add_position, intraday_t0)
    "institution": (0.10, 0.22, 0.38, 0.24, 0.06),
    "northbound": (0.12, 0.24, 0.34, 0.20, 0.10),
    "locked_hot_money": (0.14, 0.28, 0.34, 0.16, 0.08),
    "pioneer_hot_money": (0.34, 0.38, 0.12, 0.06, 0.10),
    "quant_hf": (0.24, 0.26, 0.08, 0.06, 0.36),
    "lhasa_retail": (0.32, 0.26, 0.16, 0.08, 0.18),
    "normal_branch": (0.20, 0.30, 0.24, 0.12, 0.14),
}


def _js_divergence(p: list[float], q: list[float]) -> float:
    """计算两个离散概率分布的 Jensen-Shannon 散度（以 2 为底，值域 [0, 1]）。"""
    eps = 1e-9
    p_s = sum(p) or 1.0
    q_s = sum(q) or 1.0
    pn = [max(eps, x / p_s) for x in p]
    qn = [max(eps, x / q_s) for x in q]
    m = [(a + b) * 0.5 for a, b in zip(pn, qn, strict=True)]
    kl_pm = sum(a * math.log2(a / c) for a, c in zip(pn, m, strict=True))
    kl_qm = sum(b * math.log2(b / c) for b, c in zip(qn, m, strict=True))
    return round(max(0.0, min(1.0, 0.5 * (kl_pm + kl_qm))), 4)


def _infer_seat_category_prior(branch_name: str, custom_labels: list[dict[str, Any]] | None = None) -> str:
    """快速确定营业部所属先验大类（用于 Dirichlet 贝叶斯先验收缩）。"""
    name = str(branch_name or "").strip()
    if custom_labels:
        for lbl in sorted(custom_labels, key=lambda x: -len(str(x.get("branch_keyword") or ""))):
            kw = str(lbl.get("branch_keyword") or "").strip()
            if kw and kw in name:
                cat = str(lbl.get("seat_category") or "normal_branch")
                if cat in CATEGORY_PRIORS:
                    return cat
    if "机构专用" in name:
        return "institution"
    if "沪股通专用" in name or "深股通专用" in name:
        return "northbound"
    if "东方财富证券" in name and "拉萨" in name:
        return "lhasa_retail"
    if any(k in name for k in ("华鑫证券有限责任公司上海", "中国国际金融股份有限公司上海", "瑞银证券", "开源证券股份有限公司西安西大街", "量化")):
        return "quant_hf"
    return "normal_branch"


def classify_trajectory_action(
    *,
    entry_buy: float,
    entry_sell: float,
    t1_listed: bool,
    t1_buy: float,
    t1_sell: float,
    t1_open_ret: float | None,
    t1_high_ret: float | None,
    t1_close_ret: float | None,
    t1_fade: float | None,
) -> tuple[str, float]:
    """纯函数：根据 T 日与 T+1 日买卖明细及真实量价表现归类席位跨日操作动作。"""
    max_e = max(entry_buy, entry_sell)
    min_e = min(entry_buy, entry_sell)
    is_entry_t0 = max_e >= 8e6 and min_e >= 4e6 and (min_e / max(1.0, max_e)) >= 0.35

    max_t1 = max(t1_buy, t1_sell)
    min_t1 = min(t1_buy, t1_sell)
    is_t1_t0 = t1_listed and max_t1 >= 6e6 and min_t1 >= 3e6 and (min_t1 / max(1.0, max_t1)) >= 0.35

    if is_entry_t0 or is_t1_t0:
        return "INTRADAY_T0", 0.95

    if not t1_listed:
        return "UNOBSERVED_CENSORED", 0.0

    # T+1 该股再次上榜，可直接观测该席位的真实抉择
    net_t1 = t1_buy - t1_sell
    if t1_buy >= max(5e6, entry_buy * 0.25) and net_t1 > 0:
        return "ADD_POSITION", 1.0

    if t1_sell >= max(4e6, entry_buy * 0.45) and net_t1 < 0:
        open_r = float(t1_open_ret) if t1_open_ret is not None else 0.0
        high_r = float(t1_high_ret) if t1_high_ret is not None else 0.0
        close_r = float(t1_close_ret) if t1_close_ret is not None else 0.0
        fade_r = float(t1_fade) if t1_fade is not None else (close_r - high_r)

        if open_r <= -1.5 or (fade_r <= -6.0 and close_r <= -2.0) or (high_r < 1.5 and close_r <= -3.0):
            return "DUMP_OPEN", 1.0
        if high_r >= 3.0:
            return "SELL_ON_STRENGTH", 1.0
        return "DUMP_OPEN", 0.85

    # T+1 股票上榜但该席位既未大卖也未对倒，属于锁仓格局
    return "LOCK_HOLD", 0.9


def infer_seat_archetype(probs: dict[str, float], exp_open: float | None = None) -> str:
    """根据五态后验概率分布推断人类可读的席位操盘原型标签。"""
    p_dump = probs["dump_open"]
    p_sell = probs["sell_on_strength"]
    p_lock = probs["lock_hold"]
    p_add = probs["add_position"]
    p_t0 = probs["intraday_t0"]

    if p_t0 >= 0.30:
        return "高频量化做T型"
    if p_lock + p_add >= 0.52:
        return "分歧加仓主攻型" if p_add >= 0.24 else "锁仓格局大资金"
    if p_dump >= 0.34:
        return "核按钮/次日砸盘型"
    if p_dump + p_sell >= 0.62:
        return "冲高顺势兑现型" if (exp_open is None or exp_open >= 0.5) else "短线兑现敏感型"
    return "市场均衡博弈席位"
