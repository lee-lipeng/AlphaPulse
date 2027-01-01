"""多策略选股工厂、扩展因子库与 A 股 T+1 真实摩擦回测引擎（OPT-16 & OPT-17）。

核心升级（v2.1）：
1. OPT-16 可视化因子与多条件选股：
   - 新增横截面欧奈尔 RPS(20/60)、换手率、总市值、动态市盈率 PE-TTM、市净率 PB、口袋支点(Pocket Pivot)、筹码90%集中度、获利盘比例；
   - 新增标准选股前置过滤开关（剔除 ST/*ST、剔除北交所、剔除低流动性股、剔除红灯排雷股），全数据湖扫描放开至 5500+ 容量。
2. OPT-17 A 股真实交易规则回测验证：
   - 采用 T+1 开盘价入场（自动识别并剔除 T+1 一字涨停无法买入信号）；
   - 严格执行 T+1 锁定期，出场日若一字跌停封死无法卖出则顺延至首个开板日收盘成交；
   - 按运行配置扣除佣金、滑点、卖出印花税（ETF 免印花税）；
   - 输出扣费净收益、毛收益、相对沪深300超额 Alpha、盈亏比及大盘行情环境三切片表现。
"""

from __future__ import annotations

from typing import Any

from .screener_factors import EXTRA_CATALOG


def selection_order(row: dict[str, Any], score: float | None = None) -> tuple[float, float, float, str]:
    """扫描与组合统一按展示分、相对强度、涨幅降序，同分同涨幅按代码稳定排序。"""
    value = row["score"] if score is None else score
    return (-round(value, 1), -(row["rps20"] or 0), -(row["ret_20d"] or 0), row["symbol"])


# 可视化条件、自然语言选股与多因子打分共用白名单。
DSL_FIELD_CATALOG: list[dict[str, Any]] = [
    {"field": "pct_chg", "label": "当日涨跌幅 (%)", "unit": "%"},
    {"field": "ret_5d", "label": "5日累计涨跌幅 (%)", "unit": "%"},
    {"field": "ret_20d", "label": "20日累计涨跌幅 (%)", "unit": "%"},
    {"field": "rps20", "label": "欧奈尔 RPS20 相对强弱 (0-100)", "unit": ""},
    {"field": "rps60", "label": "欧奈尔 RPS60 相对强弱 (0-100)", "unit": ""},
    {"field": "drawdown_60d", "label": "60日最高回撤 (%)", "unit": "%"},
    {"field": "volume_ratio", "label": "今日量比 (vs 20日均量)", "unit": "x"},
    {"field": "turnover_rate", "label": "换手率 (%)", "unit": "%"},
    {"field": "pocket_pivot", "label": "口袋支点放量信号 (1=是, 0=否)", "unit": ""},
    {"field": "rsi14", "label": "RSI(14)", "unit": ""},
    {"field": "bias20", "label": "20日乖离率 BIAS20 (%)", "unit": "%"},
    {"field": "macd_hist", "label": "MACD 柱状值", "unit": ""},
    {"field": "above_ma20", "label": "站上20日线 (1=是, 0=否)", "unit": ""},
    {"field": "above_ma60", "label": "站上60日线 (1=是, 0=否)", "unit": ""},
    {"field": "ma_bullish", "label": "MA5>MA10>MA20多头 (1=是, 0=否)", "unit": ""},
    {"field": "dist_high20_pct", "label": "距20日高点距离 (%)", "unit": "%"},
    {"field": "chip_conc90", "label": "90%筹码集中度 (%)", "unit": "%"},
    {"field": "profit_ratio", "label": "当前获利盘比例 (%)", "unit": "%"},
    {"field": "overhead_supply_pct", "label": "上方套牢盘占比 (+3%~15%)", "unit": "%"},
    {"field": "vcp_score", "label": "VCP 波动收缩评分 (0-100)", "unit": ""},
    {"field": "squeeze_on", "label": "TTM Squeeze 波动挤压 (1=是, 0=否)", "unit": ""},
    {"field": "rs_excess_20d", "label": "相对沪深300的20日超额收益 (%)", "unit": "%"},
    {"field": "main_net_5d_wan", "label": "近5日主力净流入 (万元)", "unit": "万"},
    {"field": "main_net_ratio", "label": "最新主力净流占比 (%)", "unit": "%"},
    {"field": "amount_yi", "label": "当日成交额 (亿元)", "unit": "亿"},
    {"field": "total_mv_yi", "label": "总市值 (亿元)", "unit": "亿"},
    {"field": "pe_ttm", "label": "市盈率 PE-TTM", "unit": "x"},
    {"field": "pb", "label": "市净率 PB", "unit": "x"},
    *EXTRA_CATALOG,
]
for _item in DSL_FIELD_CATALOG:
    _item.setdefault("group", "基础因子")
    _item["binary"] = _item["label"].endswith(("1/0)", "1=是, 0=否)"))
FIELD_LABELS = {f["field"]: f["label"] for f in DSL_FIELD_CATALOG}

BUILTIN_STRATEGIES: list[dict[str, Any]] = [
    {
        "strategy_id": "builtin_right_ma_bull",
        "name": "均线多头 + MACD零轴强势",
        "category": "右侧趋势",
        "description": "MA5>MA10>MA20 多头排列、价格站稳 60 日生命线且 MACD 红柱扩张，适合右侧波段主升跟踪。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "ma_bullish", "op": "==", "value": 1},
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "macd_hist", "op": ">", "value": 0},
            ],
        },
    },
    {
        "strategy_id": "builtin_rps_pocket_pivot",
        "name": "欧奈尔高 RPS + 口袋支点突破",
        "category": "右侧趋势",
        "description": "RPS20 >= 80 领跑横截面且触发口袋支点（当日阳线成交量超越过去10日最大阴线量），捕捉主升起爆点。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "rps20", "op": ">=", "value": 80},
                {"field": "pocket_pivot", "op": "==", "value": 1},
                {"field": "above_ma20", "op": "==", "value": 1},
            ],
        },
    },
    {
        "strategy_id": "builtin_right_breakout20",
        "name": "放量逼近/突破20日新高",
        "category": "右侧趋势",
        "description": "价格位于 20 日高点 3.5% 范围内、量比 >= 1.1 且 20 日动量为正，捕捉平台突破启动点。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "dist_high20_pct", "op": ">=", "value": -3.5},
                {"field": "volume_ratio", "op": ">=", "value": 1.1},
                {"field": "ret_20d", "op": ">", "value": 0},
            ],
        },
    },
    {
        "strategy_id": "builtin_short_pullback_ma20",
        "name": "多头趋势缩量回踩承接",
        "category": "短线波段",
        "description": "站稳 60 日线上升通道中，乖离率回到 -2.5% ~ +4% 合理区且 RSI 保持强势，买在分歧低吸点。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "bias20", "op": ">=", "value": -2.5},
                {"field": "bias20", "op": "<=", "value": 4.0},
                {"field": "rsi14", "op": ">=", "value": 42},
            ],
        },
    },
    {
        "strategy_id": "builtin_short_momentum_burst",
        "name": "放量脉冲强势领涨",
        "category": "短线波段",
        "description": "单日涨幅 >= 1.5%、量比放大且成交额超过 15 亿元的高流动性容量先锋。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "pct_chg", "op": ">=", "value": 1.5},
                {"field": "volume_ratio", "op": ">=", "value": 1.15},
                {"field": "amount_yi", "op": ">=", "value": 15.0},
            ],
        },
    },
    {
        "strategy_id": "builtin_left_oversold_shrink",
        "name": "左侧深跌缩量企稳 (防飞刀)",
        "category": "左侧潜伏",
        "description": "60日回撤超过 12%、RSI 偏低且量能萎缩、当日止跌回稳，剔除放量杀跌飞刀股。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "drawdown_60d", "op": "<=", "value": -12.0},
                {"field": "rsi14", "op": "<=", "value": 45.0},
                {"field": "volume_ratio", "op": "<=", "value": 1.05},
                {"field": "pct_chg", "op": ">=", "value": -1.5},
            ],
        },
    },
    {
        "strategy_id": "builtin_value_low_pe",
        "name": "低估值高安全边际蓝筹",
        "category": "左侧潜伏",
        "description": "0 < PE-TTM <= 22、PB <= 2.5 且站上 20 日均线企稳，兼顾估值保护垫与右侧止跌确认。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "pe_ttm", "op": ">", "value": 0},
                {"field": "pe_ttm", "op": "<=", "value": 22.0},
                {"field": "pb", "op": "<=", "value": 2.5},
                {"field": "above_ma20", "op": "==", "value": 1},
            ],
        },
    },
    {
        "strategy_id": "builtin_capital_capacity_core",
        "name": "大资金容量核心趋势",
        "category": "资金动量",
        "description": "日成交额 >= 25 亿元、筹码集中且站上 20 日均线的大容量机构主升标的。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "amount_yi", "op": ">=", "value": 25.0},
                {"field": "above_ma20", "op": "==", "value": 1},
                {"field": "ret_20d", "op": ">=", "value": 2.0},
            ],
        },
    },
    {
        "strategy_id": "builtin_vcp_squeeze_breakout",
        "name": "VCP 波动收缩 + 挤压蓄势",
        "category": "右侧趋势",
        "description": "捕捉振幅逐级收敛（VCP>=60）且站在 60 日线上方的低抛压蓄势临界点，适合潜伏起爆。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "vcp_score", "op": ">=", "value": 60.0},
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "overhead_supply_pct", "op": "<=", "value": 20.0},
            ],
        },
    },
    {
        "strategy_id": "builtin_low_overhead_rs_leader",
        "name": "低套牢阻力 + RS 领跑主升",
        "category": "右侧趋势",
        "description": "相对沪深300 20日超额收益 >= 6%、RPS20 >= 80 且上方套牢筹码 <= 15%，轻装上阵。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "rs_excess_20d", "op": ">=", "value": 6.0},
                {"field": "rps20", "op": ">=", "value": 80.0},
                {"field": "overhead_supply_pct", "op": "<=", "value": 15.0},
                {"field": "above_ma20", "op": "==", "value": 1},
            ],
        },
    },
    {
        "strategy_id": "builtin_main_accumulation_pullback",
        "name": "主力吸筹 + 均线缩量回踩",
        "category": "资金动量",
        "description": "近5日主力净流入为正、站稳60日线且乖离率回到 -3%~+4% 的机构承接低吸区。",
        "dsl": {
            "logic": "AND",
            "rules": [
                {"field": "main_net_5d_wan", "op": ">", "value": 500.0},
                {"field": "above_ma60", "op": "==", "value": 1},
                {"field": "bias20", "op": ">=", "value": -3.0},
                {"field": "bias20", "op": "<=", "value": 4.0},
            ],
        },
    },
]

# P1-3：多因子加权综合打分预设模型（替代单一硬阈值一票否决，支持 Rank/Z-Score + 行业中性化）
MULTIFACTOR_PRESETS: list[dict[str, Any]] = [
    {
        "preset_id": "mf_trend_balanced",
        "name": "全天候趋势成长均衡",
        "description": "兼顾中线相对强弱(RPS60)、对沪深300超额、VCP 收缩蓄势、主力资金与低套牢阻力。",
        "standardize": "rank",
        "industry_neutral": True,
        "factors": [
            {"field": "rps60", "weight": 30, "direction": "desc"},
            {"field": "rs_excess_20d", "weight": 20, "direction": "desc"},
            {"field": "vcp_score", "weight": 20, "direction": "desc"},
            {"field": "main_net_5d_wan", "weight": 15, "direction": "desc"},
            {"field": "overhead_supply_pct", "weight": 15, "direction": "asc"},
        ],
    },
    {
        "preset_id": "mf_rs_low_resistance",
        "name": "强势动量轻阻力领跑",
        "description": "聚焦短期横截面最强 RPS20、超额收益与低上方套牢筹码，适合主升进攻环境。",
        "standardize": "rank",
        "industry_neutral": False,
        "factors": [
            {"field": "rps20", "weight": 35, "direction": "desc"},
            {"field": "rs_excess_20d", "weight": 25, "direction": "desc"},
            {"field": "overhead_supply_pct", "weight": 20, "direction": "asc"},
            {"field": "profit_ratio", "weight": 10, "direction": "desc"},
            {"field": "volume_ratio", "weight": 10, "direction": "desc"},
        ],
    },
    {
        "preset_id": "mf_left_value_margin",
        "name": "低估安全边际左侧潜伏",
        "description": "筛选低 PE/PB、筹码集中且经历充分回撤缩量的价值修复标的，适合防御/震荡局。",
        "standardize": "rank",
        "industry_neutral": True,
        "factors": [
            {"field": "pe_ttm", "weight": 30, "direction": "asc"},
            {"field": "pb", "weight": 20, "direction": "asc"},
            {"field": "drawdown_60d", "weight": 20, "direction": "asc"},
            {"field": "chip_conc90", "weight": 15, "direction": "asc"},
            {"field": "volume_ratio", "weight": 15, "direction": "asc"},
        ],
    },
]
