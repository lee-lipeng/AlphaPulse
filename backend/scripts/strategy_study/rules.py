"""固定的日线假设和邻近阈值。每个版本只使用系统支持的 AND 条件。"""

from __future__ import annotations

Rule = tuple[str, str, float]
BASE: list[Rule] = [
    ("is_main_board", "==", 1),
    ("bar_count", ">=", 61),
    ("amount_ma20_yi", ">=", 0.5),
]


def candidates() -> dict[str, list[Rule]]:
    rules: dict[str, list[Rule]] = {}

    def add(name: str, *conditions: Rule):
        if name in rules:
            raise ValueError(name)
        rules[name] = [*BASE, *conditions]

    def yes(key: str) -> Rule:
        return key, "==", 1

    quiet = ("vol_ratio_5_20", "<=", 0.85)
    rising = ("ma20_slope_5d", ">", 0)
    low_vol = ("volatility_20d", "<=", 2)
    oversold = ("ret_5d", "<=", -4)
    soft = ("pct_chg", ">=", -1)
    for field in (
        "boll_v2_screen",
        "boll_v2_buy",
        "boll_v2_sell",
        "boll_reclaim_lower",
        "boll_touch_lower",
        "boll_break_upper",
        "boll_cross_mid",
        "boll_reject_upper",
        "macd_cross_up",
        "kdj_cross_up",
        "bbi_cross_up",
        "ma5_cross_ma10",
        "break_high20",
        "psy_cross_up",
        "dma_cross_up",
        "trix_cross_up",
        "sar_cross_up",
    ):
        for tag, filters in (
            ("原型", []),
            ("缩量", [quiet]),
            ("顺势", [yes("above_ma60"), rising]),
            ("低波", [low_vol]),
            ("低位", [("ret_20d", "<=", 0)]),
            ("放量", [("volume_ratio", ">=", 1.5)]),
        ):
            add(f"{field}.{tag}", yes(field), *filters)

    # 反转、低波、缩量与日内波动，区分市场集体下跌和个股事件。
    for field, levels in {
        "ret_3d": (-3, -5, -8),
        "ret_5d": (-3, -5, -8),
        "ret_20d": (-5, -10, -15),
        "bias20": (-3, -5, -8),
        "rsi6": (15, 25, 35),
        "kdj_j": (-10, 0, 10),
        "cci14": (-200, -150, -100),
        "boll_pct_b": (-0.1, 0, 0.15),
        "intraday_ret": (-2, -3, -5),
        "psy12": (17, 25, 34),
        "ar26": (50, 65, 80),
        "br26": (40, 60, 80),
        "vr26": (40, 60, 80),
        "cr20": (40, 60, 80),
    }.items():
        for level in levels:
            for tag, filters in (
                ("超跌", []),
                ("缩量", [quiet]),
                ("低波", [low_vol]),
                ("止跌", [soft]),
                ("下影", [("lower_shadow_pct", ">=", 35)]),
                ("绿柱缩短", [yes("macd_green_shrinking")]),
                ("指数急跌", [("market_ret_5d", "<=", -3)]),
                ("指数回暖", [("market_ret_5d", ">=", 0)]),
            ):
                add(f"{field}.{level}.{tag}", (field, "<=", level), *filters)

    for field, levels in {
        "vol_ratio_5_20": (0.55, 0.7, 0.85),
        "vol_ratio_20_60": (0.55, 0.7, 0.85),
        "amount_ratio_5_20": (0.5, 0.65, 0.8),
        "volatility_20d": (1.2, 1.6, 2),
        "volatility_60d": (1.5, 2, 2.5),
        "turnover_ma20": (0.75, 1.5, 2.5),
        "boll_width_pct": (6, 9, 12),
    }.items():
        for level in levels:
            for tag, filters in (
                ("原型", []),
                ("回调", [("ret_5d", "<=", -2)]),
                ("超跌", [oversold]),
                ("温和回撤", [("ret_5d", "<=", 0), ("ret_5d", ">=", -4)]),
                ("低位", [("ret_20d", "<=", -5)]),
                ("强势", [("ret_20d", ">=", 4)]),
                ("回踩", [yes("above_ma60"), ("bias20", "<=", 0)]),
                ("中期缩量", [("vol_ratio_20_60", "<=", 0.8)]),
                ("大盘超跌", [("market_bias20", "<=", -3)]),
            ):
                if any(f == field for f, _, _ in filters):
                    continue
                add(f"{field}.{level}.{tag}", (field, "<=", level), *filters)

    for field, levels in {
        "ret_60d": (10, 20, 30),
        "ret_20d": (5, 10, 20),
        "rps20": (75, 85, 95),
        "cmf20": (0.05, 0.1, 0.2),
        "obv_change_5d": (20, 40, 60),
    }.items():
        for level in levels:
            for tag, filters in (
                ("动量", [yes("above_ma60")]),
                ("低波", [low_vol]),
                ("缩量", [quiet]),
                ("回调", [oversold]),
                ("回踩", [("bias20", "<=", 1)]),
                ("突破", [yes("break_high20")]),
                ("蓄势", [("boll_width_pct", "<=", 12)]),
                ("承接", [("close_position", ">=", 70), ("pct_chg", ">=", 0)]),
            ):
                add(f"{field}.{level}.{tag}", (field, ">=", level), *filters)

    for name, trigger in (
        ("首板", yes("limit_up_first")),
        ("二板", ("limit_up_streak", "==", 2)),
        ("三板及以上", ("limit_up_streak", ">=", 3)),
        ("炸板", yes("limit_up_opened")),
        ("首板后", ("after_streak", "==", 1)),
        ("连板后", ("after_streak", ">=", 2)),
    ):
        for tag, filters in (
            ("原型", []),
            ("非一字", [("limit_up_one_price", "==", 0)]),
            ("温和放量", [("volume_ratio", ">=", 1.1), ("volume_ratio", "<=", 2.5)]),
            ("倍量", [("volume_ratio", ">=", 2)]),
            ("缩量", [("vol_ratio_prev", "<=", 0.9)]),
            ("低位", [("ret_20d", "<=", 15)]),
            ("趋势", [rising]),
            ("放量分歧", [("amplitude_pct", ">=", 6)]),
            ("容量", [("amount_yi", ">=", 5)]),
            ("活跃", [("limit_up_count_20", ">=", 2)]),
            ("弱转强", [("gap_open_pct", "<=", 0), ("intraday_ret", ">=", 3)]),
        ):
            add(f"{name}.{tag}", trigger, *filters)

    # 第一轮开发期发现弱市反弹集中于少数交易日。分离大盘择时和个股选择，
    # 用相邻阈值对照流动性、波动、回撤三类条件，并保留无个股择时的参照组。
    for field, levels in (("market_ret_5d", (-2, -3, -4)), ("market_bias20", (-2, -3, -4))):
        for value in levels:
            shock = (field, "<=", value)
            add(f"环境.{field}.{value}", shock)
            for key, cuts in (
                ("ret_3d", (-4, -6, -8)),
                ("ret_5d", (-5, -7, -9)),
                ("bias20", (-6, -8, -10)),
                ("ret_20d", (-10, -15, -20)),
                ("boll_pct_b", (-0.2, -0.1, 0)),
                ("intraday_ret", (-3, -4, -5)),
            ):
                for cut in cuts:
                    for tag, filters in (
                        ("跌幅", []),
                        ("低波", [("volatility_60d", "<=", 2.5)]),
                        ("承接", [("close_position", ">=", 30)]),
                        ("缩量", [("volume_ratio", "<=", 1)]),
                    ):
                        add(
                            f"反弹.{field}.{value}.{key}.{cut}.{tag}",
                            shock,
                            (key, "<=", cut),
                            *filters,
                        )

    # 密集信号先在收盘时限制近端波动或成交放大幅度，避免组合被不易买入的涨停股占据。
    for field in (
        "boll_v2_screen",
        "boll_v2_buy",
        "boll_reclaim_lower",
        "boll_reject_upper",
        "macd_cross_up",
        "kdj_cross_up",
        "dma_cross_up",
        "trix_cross_up",
    ):
        for level in (1.2, 1.5, 1.8):
            add(f"{field}.放量{level}", yes(field), ("volume_ratio", ">=", level))
        for level in (1.5, 2, 2.5):
            add(f"{field}.低波缩量{level}", yes(field), ("volatility_20d", "<=", level), quiet)
            add(
                f"{field}.低波回撤{level}",
                yes(field),
                ("volatility_20d", "<=", level),
                ("ret_5d", "<=", 0),
            )

    for level in (1.5, 2, 2.5):
        for field, cuts in (
            ("ret_20d", (5, 10, 15)),
            ("rps20", (75, 85, 95)),
            ("ret_60d", (10, 20, 30)),
        ):
            for cut in cuts:
                for tag, filters in (
                    ("回调", [("ret_3d", "<=", -2)]),
                    ("缩量", [quiet]),
                    ("缩量回踩", [("bias20", "<=", 2), quiet]),
                    ("低换手", [("turnover_ma20", "<=", 2)]),
                ):
                    add(
                        f"趋势.{level}.{field}.{cut}.{tag}",
                        ("volatility_20d", "<=", level),
                        (field, ">=", cut),
                        *filters,
                    )

    for boards in (1, 2, 3):
        for drop in (-2, -4, -6):
            for tag, filters in (
                ("分歧", []),
                ("收回", [("close_position", ">=", 50)]),
                ("缩量", [("vol_ratio_prev", "<=", 0.8)]),
                ("低位", [("ret_20d", "<=", 20)]),
            ):
                add(
                    f"断板.{boards}.{drop}.{tag}",
                    ("after_streak", ">=" if boards == 3 else "==", boards),
                    ("pct_chg", "<=", drop),
                    *filters,
                )

    # 开发和验证段最后一轮，检查绿柱、断板、趋势回踩及震荡急跌的邻域。
    for drop in (5, 6, 7, 8, 9, 10, 11, 12):
        for tag, filters in (
            ("原型", []),
            ("缩量", [("volume_ratio", "<=", 1)]),
            ("温和量", [("volume_ratio", "<=", 1.5)]),
            ("量能恢复", [("volume_ratio", ">=", 1)]),
            ("收复", [("pct_chg", ">=", 0)]),
            ("非跌停", [("limit_down", "==", 0)]),
            ("均线下方", [("bias20", "<=", -5)]),
            ("低波", [("volatility_60d", "<=", 3)]),
            ("轻换手", [("turnover_ma20", "<=", 3)]),
        ):
            add(
                f"绿柱.{drop}.{tag}", ("ret_3d", "<=", -drop), yes("macd_green_shrinking"), *filters
            )
    for ceiling in (5, 10, 12, 15, 18, 20, 25):
        for tag, filters in (
            ("原型", []),
            ("断板", [("limit_up", "==", 0)]),
            ("非跌停", [("limit_down", "==", 0)]),
            ("缩量", [("vol_ratio_prev", "<=", 1)]),
            ("放量", [("vol_ratio_prev", ">=", 1)]),
            ("下跌", [("pct_chg", "<=", 0)]),
            ("未大跌", [("pct_chg", ">=", -5)]),
            ("放量分歧", [("amplitude_pct", ">=", 6)]),
        ):
            add(
                f"昨日连板.{ceiling}.{tag}",
                ("after_streak", ">=", 2),
                ("ret_20d", "<=", ceiling),
                *filters,
            )
    for sigma in (1.8, 2, 2.2, 2.5, 2.8):
        for advance in (10, 12, 15, 18, 20):
            for dip in (1, 2, 3, 4):
                add(
                    f"回踩.{sigma}.{advance}.{dip}",
                    ("volatility_20d", "<=", sigma),
                    ("ret_20d", ">=", advance),
                    ("ret_3d", "<=", -dip),
                )
    for market in (1, 1.5, 2, 2.5):
        for dip in (5, 6, 7, 8, 9, 10):
            for vol in (0.8, 1, 1.2):
                add(
                    f"偏离.{market}.{dip}.{vol}",
                    ("market_bias20", "<=", -market),
                    ("bias20", "<=", -dip),
                    ("volume_ratio", "<=", vol),
                )

    # 同一条件组合只算一次，避免重复表示增大试验数量。
    seen = set()
    result = {}
    for name, spec in rules.items():
        signature = tuple(sorted(spec))
        if signature not in seen:
            seen.add(signature)
            result[name] = spec
    return result


def as_dsl(rules: list[Rule], regime: int | None) -> dict:
    extra = [] if regime is None else [("market_regime", "==", regime)]
    return {
        "logic": "AND",
        "rules": [{"field": k, "op": op, "value": v} for k, op, v in rules + extra],
    }
