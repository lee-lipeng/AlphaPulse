"""V3.0 Sprint 4 实战交易建议与风控决策引擎（ADVICE-01 ~ 04）。

职责边界：
- 100% 确定性本地量化规则引擎，绝不伪造数据，绝不接入任何实盘自动下单接口；
- ADVICE-01：个股结构化交易作战卡（四选一定性 + 低吸带/右侧突破位/硬止损&盈亏比 + T+1 隔夜风险）；
- ADVICE-02：本地模拟持仓「四维卖点与移动保本止盈教练」（早盘不及预期 / BIAS5 乖离过热 / +7% 保本锁 & +15% ATR 追踪止盈 / 公告证伪）；
- ADVICE-03：题材生命周期五阶段时钟（启动试错 / 发酵主升 / 高潮拥挤 / 强分歧检验 / 退潮出清）与高低切指引；
- ADVICE-04：组合隐性赛道共振集中度穿透与单日压力测试评估。
"""

from __future__ import annotations

# 隐性宏观风格赛道映射字典（ADVICE-04：穿透不同代码/细分题材底层的共同风格贝塔）
_STYLE_BUCKETS: list[tuple[str, float, tuple[str, ...]]] = [
    (
        "科技成长(AI/半导体/电子)",
        3.6,
        (
            "半导体", "芯片", "算力", "人工智能", "AI", "光模块", "CPO", "信创",
            "鸿蒙", "华为", "软件", "计算机", "通信", "消费电子", "电子", "机器人",
            "低空", "游戏", "传媒", "互联网", "数据要素", "液冷", "服务器", "PCB",
        ),
    ),
    (
        "新能源与高端制造",
        3.1,
        (
            "电池", "锂电", "光伏", "风电", "储能", "新能源", "汽车", "整车",
            "智能驾驶", "电力设备", "特高压", "机械", "自动化", "工业母机", "航运",
        ),
    ),
    (
        "大金融与红利公用",
        1.8,
        (
            "银行", "保险", "证券", "券商", "非银", "电力", "公用", "煤炭",
            "石油", "运营商", "高速", "水电", "红利", "央企", "建筑", "基建",
        ),
    ),
    (
        "大消费与医药医疗",
        2.3,
        (
            "白酒", "食品", "饮料", "家电", "零售", "旅游", "免税", "医药",
            "医疗", "生物", "创新药", "中药", "农业", "养殖", "纺织", "美容",
        ),
    ),
    (
        "周期资源与国防军工",
        3.0,
        (
            "有色", "黄金", "铜", "稀土", "化工", "钢铁", "地产", "房地产",
            "建材", "军工", "国防", "航天", "卫星", "航空", "船舶",
        ),
    ),
]


def classify_theme_lifecycle(
    *,
    limit_up_count: int,
    max_board: int,
    broken_count: int = 0,
    limit_down_count: int = 0,
    heat_score: float = 50.0,
    main_net_inflow: float = 0.0,
    leader_locked: bool = True,
    leader_pct: float = 9.9,
) -> dict[str, str]:
    """ADVICE-03：题材生命周期五阶段时钟与标准高低切战术指引。"""
    total_touch = max(1, limit_up_count + broken_count)
    broken_rate = broken_count / total_touch * 100.0

    # ⑤ 退潮出清期：空间龙断板大跌或题材出现跌停+高炸板
    if (limit_down_count >= 1 and broken_rate >= 45.0) or (leader_pct <= -5.0 and limit_up_count <= 2):
        return {
            "lifecycle_code": "recede",
            "lifecycle_stage": "⑤ 退潮出清期",
            "lifecycle_tone": "danger",
            "lifecycle_action": "全面回避该题材抄底反抽，防 A 字杀跌接飞刀",
        }

    # ④ 强分歧检验期：炸板率飙升或主力明显流出但前排活口尚存
    if broken_rate >= 38.0 or (main_net_inflow <= -3e8 and not leader_locked):
        return {
            "lifecycle_code": "divergence",
            "lifecycle_stage": "④ 强分歧检验期",
            "lifecycle_tone": "warn",
            "lifecycle_action": "去弱留强，观察核心前排能否分歧转一致或切入低位新支线（高低切）",
        }

    # ③ 高潮拥挤期：单日涨停 ≥15 家或热度逼近饱和（后排杂毛普涨）
    if limit_up_count >= 15 or (limit_up_count >= 10 and heat_score >= 88.0):
        return {
            "lifecycle_code": "climax",
            "lifecycle_stage": "③ 高潮拥挤期",
            "lifecycle_tone": "warn",
            "lifecycle_action": "严禁次日早盘接力缩量加速后排，持仓准备次日冲高分批兑现",
        }

    # ② 发酵主升期：晋级顺畅（≥3连板或涨停 ≥5 家且龙头封死/资金流入）
    if max_board >= 3 or (limit_up_count >= 5 and (leader_locked or main_net_inflow >= 0)):
        return {
            "lifecycle_code": "main_rise",
            "lifecycle_stage": "② 发酵主升期",
            "lifecycle_tone": "up",
            "lifecycle_action": "重仓聚焦换手卡位龙与百亿容量中军分时均线低吸",
        }

    # ① 启动试错期：首日/次日涨停 2~6 家、空间 1~2 板
    return {
        "lifecycle_code": "ignition",
        "lifecycle_stage": "① 启动试错期",
        "lifecycle_tone": "accent",
        "lifecycle_action": "聚焦首板早封先锋与逻辑最正宗的 20cm 弹性票",
    }


def resolve_macro_style(theme: str, industry: str = "", concepts: list[str] | None = None) -> tuple[str, float]:
    """将标的行业与细分概念映射至宏观风格贝塔赛道（用于隐性集中度穿透）。"""
    blob = " ".join([theme or "", industry or "", *(concepts or [])]).upper()
    for style_name, daily_vol, keywords in _STYLE_BUCKETS:
        for kw in keywords:
            if kw.upper() in blob:
                return style_name, daily_vol
    return "独立逻辑/其他", 2.4
