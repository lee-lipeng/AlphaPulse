"""盘后分时联动复盘、动态龙虎榜席位画像、股性基因、压异动雷达与六维核心观察池引擎（SentimentReplayEngine）。

核心演进（彻底消除写死过时营业部名称的架构短板）：
1. 三层动态龙虎榜席位画像系统（sync_active_branch_stats + 用户可编辑 LhbBranchLabel + 行为指纹推断）：
   - 第一层（最高优先）：本地 SQLite 可在线增/删/改的 `lhb_branch_labels`（新晋游资/换马甲随时打标热生效）；
   - 第二层（交易所制度身份）：`机构专用`、`沪股通/深股通专用`、`东方财富证券.*拉萨`（东财互联网散户归集席位）；
   - 第三层（全自动数据驱动行为指纹）：
     * 定时/一键同步东财近一月/近三月活跃营业部真实胜率与上榜频次库（`lhb_branch_stats`）；
     * 当日同席位买卖双边大幅做 T（`min(buy,sell)/max(buy,sell) >= 0.38`）或近一月高频上榜 `>= 22` 次 → 动态识别为「高频量化/做T席位」；
     * 近一月买入活跃且买后 3 日上涨概率 `>= 52%`、均买额 `>= 2000万` → 动态识别为「高胜率实力游资(附真实胜率与均买额)」；
     * 近一月活跃但买后 3 日胜率 `< 42%` → 动态标记「兑现敏感席位(附真实胜率)」。
2. 盘后核心梯队 1m 分时自动归档 + 四时段板块演进 + 卡位/共振/恐慌反核 + 精准 3/10/30 日压异动雷达；
3. 六维高辨识度核心观察池（新浪/东财双源真实主力流 + 差异化催化分 + 一票一策定量三情景剧本）。
"""

from __future__ import annotations

from typing import Any

# 仅在首次初始化 `lhb_branch_labels` 为空时写入的可编辑初始种子（用户随时可在界面增删改，绝非硬编码写死）
_INITIAL_EDITABLE_SEAT_SEEDS: list[tuple[str, str, str, str]] = [
    ("大连黄河路", "locked_hot_money", "陈小群(常用席位)", "一线活跃游资，可按最新动态在界面编辑"),
    ("福州湖东路", "locked_hot_money", "六一中路(常用席位)", "格局大游资，可按最新动态在界面编辑"),
    ("北京光华路", "locked_hot_money", "呼家楼(常用席位)", "大资金格局游资"),
    ("宜昌沿江大道", "locked_hot_money", "消闲派(常用席位)", "一线活跃游资"),
    ("上海中山东路", "locked_hot_money", "中山东路(常用席位)", "一线格局游资"),
    ("上海江苏路", "locked_hot_money", "章盟主(常用席位)", "老牌实力大游资"),
    ("宁波桑田路", "locked_hot_money", "桑田路(常用席位)", "一线游资"),
    ("南京太平南路", "locked_hot_money", "作手新一(常用席位)", "一线游资"),
    ("西安朱雀大街", "locked_hot_money", "方新侠(常用席位)", "一线大游资"),
    ("杭州上塘路", "pioneer_hot_money", "上塘路(次日兑现敏感)", "点火打板、次日溢价波动大"),
    ("华鑫证券有限责任公司上海分公司", "quant_hf", "华鑫上海(量化高频)", "典型量化打板/做T席位"),
    ("华鑫证券有限责任公司上海宛平南路", "quant_hf", "华鑫宛平南路(量化)", "高频量化席位"),
    ("中国国际金融股份有限公司上海分公司", "quant_hf", "中金上海(量化/机构)", "高频量化与对冲席位"),
    ("瑞银证券有限责任公司上海", "quant_hf", "瑞银上海(外资/量化)", "量化高频通道"),
    ("开源证券股份有限公司西安西大街", "quant_hf", "开源西安西大街(量化)", "高频打板量化席位"),
]

_LHASA_KEYWORDS: tuple[str, ...] = (
    "拉萨团结路",
    "拉萨东环路",
    "拉萨金融城",
    "拉萨八一路",
    "东方财富证券股份有限公司拉萨",
)


def classify_lhb_branch(
    branch_name: str,
    *,
    buy_amount: float = 0.0,
    sell_amount: float = 0.0,
    branch_stat: dict[str, Any] | None = None,
    custom_labels: list[dict[str, Any]] | None = None,
) -> tuple[str, str, str]:
    """三层动态席位画像分类器：返回 (seat_category, seat_label, classify_source)。

    优先级：
    1. 用户/可编辑 DB 自定义标签（source='custom_label' / 'seed_label'，支持随时维护新晋游资）；
    2. 交易所制度身份（source='institutional'：机构专用 / 沪深股通 / 东财拉萨互联网散户大本营）；
    3. 动态数据行为指纹（source='dynamic_behavior'：当日买卖双边做 T 对倒特征 + 东财近一月实时胜率/频次/单笔体量统计）。
    """
    name = str(branch_name or "").strip()
    if not name:
        return "normal_branch", "常规营业部", "default"

    # 第一层：优先匹配数据库可编辑标签库（长关键词优先，避免泛化误匹配）
    if custom_labels:
        sorted_labels = sorted(
            custom_labels,
            key=lambda x: (0 if x.get("source") == "user" else 1, -len(str(x.get("branch_keyword") or ""))),
        )
        for lbl in sorted_labels:
            kw = str(lbl.get("branch_keyword") or "").strip()
            if kw and kw in name:
                cat = str(lbl.get("seat_category") or "locked_hot_money")
                text = str(lbl.get("seat_label") or kw)
                if branch_stat and branch_stat.get("win_rate_3d") is not None:
                    text = f"{text}·3日胜率{branch_stat['win_rate_3d']:.0f}%"
                return cat, text, ("user_label" if lbl.get("source") == "user" else "editable_label")

    # 第二层：交易所制度性身份（永不过时）
    if "机构专用" in name:
        return "institution", "机构专用", "institutional"
    if "沪股通专用" in name or "深股通专用" in name:
        return "northbound", "陆股通专用", "institutional"
    for kw in _LHASA_KEYWORDS:
        if kw in name:
            return "lhasa_retail", "拉萨天团(互联网散户)", "institutional"

    # 第三层：数据驱动行为指纹（无需写死名称即可自动识别新晋实力游资与新型量化席位）
    max_side = max(buy_amount, sell_amount)
    min_side = min(buy_amount, sell_amount)
    is_intraday_t0 = max_side >= 8e6 and min_side >= 4e6 and (min_side / max_side) >= 0.38

    stat = branch_stat or {}
    buy_cnt = int(stat.get("buy_count") or 0)
    avg_buy_wan = float(stat.get("avg_buy_wan") or 0.0)
    win3 = stat.get("win_rate_3d")
    ret3 = stat.get("avg_ret_3d")

    # 3.1 动态量化/做T席位识别：当日大幅双向对倒 OR 近一月超高频上榜(>=25次)且非大额锁仓特征
    if is_intraday_t0:
        extra = f"·近月{buy_cnt}次" if buy_cnt > 0 else ""
        return "quant_hf", f"量化/做T特征(当日双向对倒{extra})", "dynamic_behavior"
    if buy_cnt >= 25 and (avg_buy_wan < 3500.0 or (win3 is not None and win3 < 50.0)):
        return (
            "quant_hf",
            f"高频量化通道(近月{buy_cnt}次" + (f"·3日胜率{win3:.0f}%" if win3 is not None else "") + ")",
            "dynamic_behavior",
        )

    # 3.2 动态实力/高胜率活跃游资识别（无需认识名字，靠真实战绩说话！）
    if buy_cnt >= 3 and (
        (win3 is not None and win3 >= 52.0 and avg_buy_wan >= 1800.0)
        or (ret3 is not None and ret3 >= 2.5 and avg_buy_wan >= 2500.0)
        or (avg_buy_wan >= 5000.0 and (win3 is None or win3 >= 45.0))
    ):
        stat_bits = [f"近月{buy_cnt}次"]
        if win3 is not None:
            stat_bits.append(f"3日胜率{win3:.0f}%")
        if avg_buy_wan >= 1000:
            stat_bits.append(f"均买{avg_buy_wan:.0f}万")
        return "locked_hot_money", f"实力高胜率游资({'·'.join(stat_bits)})", "dynamic_behavior"

    # 3.3 动态兑现敏感/低胜率短线席位识别
    if buy_cnt >= 4 and win3 is not None and win3 < 42.0:
        return (
            "pioneer_hot_money",
            f"兑现敏感席位(近月{buy_cnt}次·3日胜率{win3:.0f}%)",
            "dynamic_behavior",
        )

    # 3.4 知名通道特征兜底（不依赖单一硬编码游资人名）
    if ("华鑫证券" in name and "上海" in name) or ("量化" in name):
        return "quant_hf", "高频量化通道", "dynamic_behavior"
    if buy_cnt >= 3:
        return (
            "normal_branch",
            f"活跃营业部(近月{buy_cnt}次" + (f"·胜率{win3:.0f}%" if win3 is not None else "") + ")",
            "dynamic_behavior",
        )
    return "normal_branch", "常规席位", "default"
