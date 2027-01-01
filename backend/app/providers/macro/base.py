"""全球宏观标准指标目录、领域模型与量纲规范。

所有全球宏观适配器在落湖前必须统一换算至本目录定义的标准量纲（如美联储管道统一为 USD Billions），
避免跨源拼接时出现百万/十亿量级错配，从源头杜绝量化模型畸变。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class MacroSeriesSpec:
    """标准全球宏观时间序列元数据定义。"""

    series_id: str
    name: str
    region: str          # US / CN / EU / JP / GB / GLOBAL / ...
    category: str        # liquidity / rates / policy_rate / credit / cycle / inflation / labor / fx / fiscal
    frequency: str       # daily / weekly / monthly / quarterly
    unit: str            # USD_B / PCT / INDEX / CNY_YI / USD_T / K / ...
    description: str = ""
    domestic_available: bool = False  # True 表示国内无代理底座可直接拉取


MACRO_SERIES_CATALOG: dict[str, MacroSeriesSpec] = {
    # === L1 全球流动性管道（统一规范量纲：美联储与财政部余额统一 USD_B 十亿美元） ===
    "US_FED_ASSETS": MacroSeriesSpec(
        "US_FED_ASSETS", "美联储总资产 (WALCL)", "US", "liquidity", "weekly", "USD_B",
        "H.4.1 周三存量总资产（十亿美元）",
    ),
    "US_TGA_BALANCE": MacroSeriesSpec(
        "US_TGA_BALANCE", "美国财政部 TGA 账户余额", "US", "liquidity", "daily", "USD_B",
        "财政部一般账户现金余额（周三 WDTGAL / 每日 DTS，十亿美元）",
    ),
    "US_ON_RRP": MacroSeriesSpec(
        "US_ON_RRP", "纽约联储隔夜逆回购 (ON RRP)", "US", "liquidity", "daily", "USD_B",
        "货币市场基金停泊在联储的逆回购余额（十亿美元）",
    ),
    "US_BANK_RESERVES": MacroSeriesSpec(
        "US_BANK_RESERVES", "美国商业银行准备金余额", "US", "liquidity", "weekly", "USD_B",
        "H.4.1 周三存款机构准备金存量（WRBWFRBL，十亿美元）",
    ),
    "US_SRF_USAGE": MacroSeriesSpec(
        "US_SRF_USAGE", "常备回购工具用量 (SRF)", "US", "liquidity", "daily", "USD_B",
        "银行体系短期流动性压力探针（RPONTSYD，十亿美元）",
    ),
    "US_DISCOUNT_WINDOW": MacroSeriesSpec(
        "US_DISCOUNT_WINDOW", "美联储贴现窗口借款", "US", "liquidity", "weekly", "USD_B",
        "商业银行紧急流动性救助余额（WLCFLPCL，十亿美元）",
    ),
    "US_M2": MacroSeriesSpec(
        "US_M2", "美国广义货币供应量 M2", "US", "liquidity", "monthly", "USD_B",
        "季调后美国 M2 存量（十亿美元）",
    ),
    "EU_ECB_ASSETS": MacroSeriesSpec(
        "EU_ECB_ASSETS", "欧洲央行总资产 (ECBASSETSW)", "EU", "liquidity", "weekly", "EUR_B",
        "欧元体系周度总资产（十亿欧元）",
    ),
    "JP_BOJ_ASSETS": MacroSeriesSpec(
        "JP_BOJ_ASSETS", "日本央行总资产 (JPNASSETS)", "JP", "liquidity", "monthly", "JPY_T",
        "日本央行月度总资产（万亿日元）",
    ),
    "CN_PBOC_ASSETS": MacroSeriesSpec(
        "CN_PBOC_ASSETS", "中国央行总资产 (BIS)", "CN", "liquidity", "monthly", "USD_B",
        "中国人民银行总资产折美元口径（BIS WS_CBTA，十亿美元）",
    ),
    "GB_BOE_ASSETS": MacroSeriesSpec(
        "GB_BOE_ASSETS", "英国央行总资产 (BIS)", "GB", "liquidity", "monthly", "USD_B",
        "英格兰银行总资产折美元口径（BIS WS_CBTA，十亿美元）",
    ),
    "BIS_GLI_USD_NONUS": MacroSeriesSpec(
        "BIS_GLI_USD_NONUS", "离岸非美美元跨境信贷 (BIS GLI)", "GLOBAL", "liquidity", "quarterly", "USD_B",
        "非美非银借款人美元信贷总额（全球美元金融周期 GFCy 核心探针，十亿美元）",
    ),
    "US_DEBT_TOTAL": MacroSeriesSpec(
        "US_DEBT_TOTAL", "美国联邦公共债务总额", "US", "fiscal", "daily", "USD_T",
        "美国财政部逐日公共债务总额（万亿美元）",
    ),
    "US_DEBT_AVG_RATE": MacroSeriesSpec(
        "US_DEBT_AVG_RATE", "美债平均付息利率", "US", "fiscal", "monthly", "PCT",
        "美国存量国债加权平均利率（反映财政付息压力）",
    ),
    # === 中国货币与信用脉冲（100% 国内无代理直连） ===
    "CN_M2_YOY": MacroSeriesSpec(
        "CN_M2_YOY", "中国 M2 同比增速", "CN", "liquidity", "monthly", "PCT",
        "广义货币供应量同比", domestic_available=True,
    ),
    "CN_M1_YOY": MacroSeriesSpec(
        "CN_M1_YOY", "中国 M1 同比增速", "CN", "liquidity", "monthly", "PCT",
        "狭义货币供应量同比（与 M2 差值构成实体活期化剪刀差）", domestic_available=True,
    ),
    "CN_SOCIAL_FIN_FLOW": MacroSeriesSpec(
        "CN_SOCIAL_FIN_FLOW", "中国社会融资规模增量", "CN", "liquidity", "monthly", "CNY_YI",
        "当月社会融资规模增量（亿元）", domestic_available=True,
    ),
    "CN_LPR_1Y": MacroSeriesSpec(
        "CN_LPR_1Y", "中国 1 年期 LPR", "CN", "policy_rate", "monthly", "PCT",
        "贷款市场报价利率（1 年期）", domestic_available=True,
    ),
    "CN_LPR_5Y": MacroSeriesSpec(
        "CN_LPR_5Y", "中国 5 年期以上 LPR", "CN", "policy_rate", "monthly", "PCT",
        "中长期房贷与企业中长贷定价锚", domestic_available=True,
    ),
    "CN_RRR_LARGE": MacroSeriesSpec(
        "CN_RRR_LARGE", "中国大型金融机构存准率", "CN", "policy_rate", "monthly", "PCT",
        "大型商业银行法定存款准备金率", domestic_available=True,
    ),
    "CN_FX_RESERVES": MacroSeriesSpec(
        "CN_FX_RESERVES", "中国外汇储备", "CN", "liquidity", "monthly", "USD_YI",
        "国家外汇储备余额（亿美元）", domestic_available=True,
    ),
    "CN_GOLD_RESERVES": MacroSeriesSpec(
        "CN_GOLD_RESERVES", "中国央行黄金储备", "CN", "liquidity", "monthly", "WAN_OZ",
        "央行官方黄金储备（万盎司）", domestic_available=True,
    ),
    # === L2 利率曲线、实际利率与期限溢价 ===
    "US_1M": MacroSeriesSpec("US_1M", "美债 1 个月收益率", "US", "rates", "daily", "PCT"),
    "US_2M": MacroSeriesSpec("US_2M", "美债 2 个月收益率", "US", "rates", "daily", "PCT"),
    "US_3M": MacroSeriesSpec("US_3M", "美债 3 个月收益率", "US", "rates", "daily", "PCT"),
    "US_4M": MacroSeriesSpec("US_4M", "美债 4 个月收益率", "US", "rates", "daily", "PCT"),
    "US_6M": MacroSeriesSpec("US_6M", "美债 6 个月收益率", "US", "rates", "daily", "PCT"),
    "US_1Y": MacroSeriesSpec("US_1Y", "美债 1 年期收益率", "US", "rates", "daily", "PCT"),
    "US_2Y": MacroSeriesSpec("US_2Y", "美债 2 年期收益率", "US", "rates", "daily", "PCT", domestic_available=True),
    "US_5Y": MacroSeriesSpec("US_5Y", "美债 5 年期收益率", "US", "rates", "daily", "PCT", domestic_available=True),
    "US_10Y": MacroSeriesSpec("US_10Y", "美债 10 年期收益率", "US", "rates", "daily", "PCT", domestic_available=True),
    "US_30Y": MacroSeriesSpec("US_30Y", "美债 30 年期收益率", "US", "rates", "daily", "PCT", domestic_available=True),
    "EU_10Y": MacroSeriesSpec("EU_10Y", "欧元区 AAA 10Y 收益率", "EU", "rates", "daily", "PCT"),
    "EU_HICP_YOY": MacroSeriesSpec("EU_HICP_YOY", "欧元区调和 CPI (HICP) 同比", "EU", "inflation", "monthly", "PCT"),
    "CN_2Y": MacroSeriesSpec("CN_2Y", "中债 2 年期收益率", "CN", "rates", "daily", "PCT", domestic_available=True),
    "CN_5Y": MacroSeriesSpec("CN_5Y", "中债 5 年期收益率", "CN", "rates", "daily", "PCT", domestic_available=True),
    "CN_10Y": MacroSeriesSpec("CN_10Y", "中债 10 年期收益率", "CN", "rates", "daily", "PCT", domestic_available=True),
    "CN_30Y": MacroSeriesSpec("CN_30Y", "中债 30 年期收益率", "CN", "rates", "daily", "PCT", domestic_available=True),
    "US_10Y_REAL_TIPS": MacroSeriesSpec(
        "US_10Y_REAL_TIPS", "美债 10Y 实际利率 (TIPS)", "US", "rates", "daily", "PCT",
        "全球科技成长股与黄金核心折现率锚 (DFII10)",
    ),
    "US_10Y_BREAKEVEN": MacroSeriesSpec(
        "US_10Y_BREAKEVEN", "美国 10Y 盈亏平衡通胀预期", "US", "rates", "daily", "PCT",
        "市场隐含未来 10 年平均通胀预期 (T10YIE)",
    ),
    "US_5Y5Y_INFLATION": MacroSeriesSpec(
        "US_5Y5Y_INFLATION", "美国 5Y5Y 远期通胀预期", "US", "rates", "daily", "PCT",
        "美联储高度关注的中长期通胀锚定度 (T5YIFR)",
    ),
    "US_10Y_TERM_PREMIUM": MacroSeriesSpec(
        "US_10Y_TERM_PREMIUM", "美债 10Y 期限溢价 (Kim-Wright)", "US", "rates", "daily", "PCT",
        "剥离利率路径后的供给/财政赤字风险溢价 (THREEFYTP10)",
    ),
    "US_EFFR": MacroSeriesSpec("US_EFFR", "有效联邦基金利率 (EFFR)", "US", "rates", "daily", "PCT"),
    "US_SOFR": MacroSeriesSpec("US_SOFR", "担保隔夜融资利率 (SOFR)", "US", "rates", "daily", "PCT"),
    # === 全球央行政策利率矩阵（BIS + 国内东财双源互备） ===
    "CB_RATE_US": MacroSeriesSpec("CB_RATE_US", "美联储联邦基金利率", "US", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_EU": MacroSeriesSpec("CB_RATE_EU", "欧洲央行政策利率", "EU", "policy_rate", "monthly", "PCT"),
    "CB_RATE_CN": MacroSeriesSpec("CB_RATE_CN", "中国央行政策基准 (1Y LPR)", "CN", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_JP": MacroSeriesSpec("CB_RATE_JP", "日本央行政策利率", "JP", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_GB": MacroSeriesSpec("CB_RATE_GB", "英国央行基准利率", "GB", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_CH": MacroSeriesSpec("CB_RATE_CH", "瑞士央行政策利率", "CH", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_AU": MacroSeriesSpec("CB_RATE_AU", "澳洲联储现金利率", "AU", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_CA": MacroSeriesSpec("CB_RATE_CA", "加拿大央行隔夜利率", "CA", "policy_rate", "monthly", "PCT", domestic_available=True),
    "CB_RATE_KR": MacroSeriesSpec("CB_RATE_KR", "韩国央行基准利率", "KR", "policy_rate", "monthly", "PCT"),
    "CB_RATE_IN": MacroSeriesSpec("CB_RATE_IN", "印度央行回购利率", "IN", "policy_rate", "monthly", "PCT"),
    "CB_RATE_BR": MacroSeriesSpec("CB_RATE_BR", "巴西央行 Selic 利率", "BR", "policy_rate", "monthly", "PCT"),
    # === L3 信用利差、金融条件与衰退雷达 ===
    "US_HY_OAS": MacroSeriesSpec(
        "US_HY_OAS", "美国高收益债信用利差 (HY OAS)", "US", "credit", "daily", "PCT",
        "ICE BofA US High Yield OAS (BAMLH0A0HYM2)，华尔街风险偏好核心金丝雀",
    ),
    "US_IG_OAS": MacroSeriesSpec(
        "US_IG_OAS", "美国投资级债信用利差 (IG OAS)", "US", "credit", "daily", "PCT",
        "ICE BofA US Corporate IG OAS (BAMLC0A0CM)",
    ),
    "US_CCC_OAS": MacroSeriesSpec(
        "US_CCC_OAS", "美国 CCC 级垃圾债利差", "US", "credit", "daily", "PCT",
        "最脆弱企业融资压力温度计 (BAMLH0A3HYC)",
    ),
    "US_NFCI": MacroSeriesSpec(
        "US_NFCI", "芝加哥联储金融条件指数 (NFCI)", "US", "credit", "weekly", "INDEX",
        "<0 表示金融条件宽松，>0 表示收紧",
    ),
    "US_STLFSI": MacroSeriesSpec(
        "US_STLFSI", "圣路易斯联储金融压力指数 (STLFSI4)", "US", "credit", "weekly", "INDEX",
        "0 为正常压力基线，>1.0 示警显著金融压力",
    ),
    "GLOBAL_VIX": MacroSeriesSpec(
        "GLOBAL_VIX", "CBOE 恐慌指数 (VIX)", "US", "credit", "daily", "INDEX",
        "标普 500 隐含波动率指数 (VIXCLS)",
    ),
    "USD_BROAD_INDEX": MacroSeriesSpec(
        "USD_BROAD_INDEX", "广义贸易加权美元指数", "US", "fx", "daily", "INDEX",
        "美联储广义名义美元指数 (DTWEXBGS)",
    ),
    "US_SAHM_RULE": MacroSeriesSpec(
        "US_SAHM_RULE", "萨姆规则衰退指标 (Sahm Rule)", "US", "labor", "monthly", "PCT",
        ">=0.50pp 历史上 100% 对应美国经济衰退初期 (SAHMREALTIME)",
    ),
    "US_SLOOS_CI": MacroSeriesSpec(
        "US_SLOOS_CI", "美联储银行收紧贷款标准 (SLOOS)", "US", "credit", "quarterly", "PCT",
        "净收紧大中型企业工商业贷款银行占比 (DRTSCILM)，领先企业盈利衰退 2-4 季度",
    ),
    "US_INITIAL_CLAIMS_4W": MacroSeriesSpec(
        "US_INITIAL_CLAIMS_4W", "美国初请失业金 4 周均值", "US", "labor", "weekly", "K",
        "高频劳动力市场拐点探针 (IC4WSA，千人)",
    ),
    "US_UNRATE": MacroSeriesSpec(
        "US_UNRATE", "美国失业率", "US", "labor", "monthly", "PCT",
    ),
    "US_CPI_YOY": MacroSeriesSpec(
        "US_CPI_YOY", "美国 CPI 同比", "US", "inflation", "monthly", "PCT",
        "美国消费者物价指数年率", domestic_available=True,
    ),
    "US_CORE_PCE_YOY": MacroSeriesSpec(
        "US_CORE_PCE_YOY", "美国核心 PCE 同比", "US", "inflation", "monthly", "PCT",
        "美联储法定 2% 通胀目标锚 (PCEPILFE 同比)",
    ),
    # === 中国及欧日英实体经济周期（国内无代理直连） ===
    "CN_GDP_YOY": MacroSeriesSpec("CN_GDP_YOY", "中国实际 GDP 同比", "CN", "cycle", "quarterly", "PCT", domestic_available=True),
    "CN_CPI_YOY": MacroSeriesSpec("CN_CPI_YOY", "中国 CPI 同比", "CN", "inflation", "monthly", "PCT", domestic_available=True),
    "CN_PPI_YOY": MacroSeriesSpec("CN_PPI_YOY", "中国 PPI 同比", "CN", "inflation", "monthly", "PCT", domestic_available=True),
    "CN_PMI_MFG": MacroSeriesSpec("CN_PMI_MFG", "中国官方制造业 PMI", "CN", "cycle", "monthly", "INDEX", domestic_available=True),
    "CN_PMI_NONMFG": MacroSeriesSpec("CN_PMI_NONMFG", "中国官方非制造业 PMI", "CN", "cycle", "monthly", "INDEX", domestic_available=True),
    "DE_IFO": MacroSeriesSpec("DE_IFO", "德国 IFO 商业景气指数", "EU", "cycle", "monthly", "INDEX", domestic_available=True),
    "DE_CPI_YOY": MacroSeriesSpec("DE_CPI_YOY", "德国 CPI 同比", "EU", "inflation", "monthly", "PCT", domestic_available=True),
    "DE_GDP_YOY": MacroSeriesSpec("DE_GDP_YOY", "德国 GDP 同比", "EU", "cycle", "quarterly", "PCT", domestic_available=True),
    "JP_CPI_YOY": MacroSeriesSpec("JP_CPI_YOY", "日本全国 CPI 同比", "JP", "inflation", "monthly", "PCT", domestic_available=True),
    "JP_CORE_CPI_YOY": MacroSeriesSpec("JP_CORE_CPI_YOY", "日本核心 CPI 同比", "JP", "inflation", "monthly", "PCT", domestic_available=True),
    "JP_UNRATE": MacroSeriesSpec("JP_UNRATE", "日本失业率", "JP", "labor", "monthly", "PCT", domestic_available=True),
    "UK_CPI_YOY": MacroSeriesSpec("UK_CPI_YOY", "英国 CPI 同比", "GB", "inflation", "monthly", "PCT", domestic_available=True),
    "UK_GDP_YOY": MacroSeriesSpec("UK_GDP_YOY", "英国 GDP 同比", "GB", "cycle", "quarterly", "PCT", domestic_available=True),
    # === Phase 2: OECD CLI 综合领先指标（领先 GDP 6-9 个月） ===
    "OECD_CLI_US": MacroSeriesSpec("OECD_CLI_US", "OECD 美国领先指标 CLI", "US", "cycle", "monthly", "INDEX", "100 为长期趋势轴，上升代表扩张加速"),
    "OECD_CLI_CN": MacroSeriesSpec("OECD_CLI_CN", "OECD 中国领先指标 CLI", "CN", "cycle", "monthly", "INDEX", "100 为长期趋势轴，领先实体景气 6-9 个月"),
    "OECD_CLI_DE": MacroSeriesSpec("OECD_CLI_DE", "OECD 德国领先指标 CLI", "EU", "cycle", "monthly", "INDEX", "欧元区制造业周期核心领先指标"),
    "OECD_CLI_JP": MacroSeriesSpec("OECD_CLI_JP", "OECD 日本领先指标 CLI", "JP", "cycle", "monthly", "INDEX", "日本实体景气领先指标"),
    "OECD_CLI_GB": MacroSeriesSpec("OECD_CLI_GB", "OECD 英国领先指标 CLI", "GB", "cycle", "monthly", "INDEX", "英国实体景气领先指标"),
    # === Phase 2: BIS 达利欧债务周期（信贷/GDP 缺口、偿债率、有效汇率） ===
    "BIS_CGAP_US": MacroSeriesSpec("BIS_CGAP_US", "美国私营信贷/GDP缺口", "US", "debt", "quarterly", "PCT", ">10% 示警信用过度扩张泡沫"),
    "BIS_CGAP_CN": MacroSeriesSpec("BIS_CGAP_CN", "中国私营信贷/GDP缺口", "CN", "debt", "quarterly", "PCT", ">10% 示警信用过度扩张"),
    "BIS_CGAP_JP": MacroSeriesSpec("BIS_CGAP_JP", "日本私营信贷/GDP缺口", "JP", "debt", "quarterly", "PCT"),
    "BIS_CGAP_DE": MacroSeriesSpec("BIS_CGAP_DE", "德国私营信贷/GDP缺口", "EU", "debt", "quarterly", "PCT"),
    "BIS_CGAP_GB": MacroSeriesSpec("BIS_CGAP_GB", "英国私营信贷/GDP缺口", "GB", "debt", "quarterly", "PCT"),
    "BIS_DSR_US": MacroSeriesSpec("BIS_DSR_US", "美国私营部门偿债率 (DSR)", "US", "debt", "quarterly", "PCT", "还本付息占收入比例"),
    "BIS_DSR_CN": MacroSeriesSpec("BIS_DSR_CN", "中国私营部门偿债率 (DSR)", "CN", "debt", "quarterly", "PCT"),
    "BIS_DSR_JP": MacroSeriesSpec("BIS_DSR_JP", "日本私营部门偿债率 (DSR)", "JP", "debt", "quarterly", "PCT"),
    "BIS_DSR_DE": MacroSeriesSpec("BIS_DSR_DE", "德国私营部门偿债率 (DSR)", "EU", "debt", "quarterly", "PCT"),
    "BIS_DSR_GB": MacroSeriesSpec("BIS_DSR_GB", "英国私营部门偿债率 (DSR)", "GB", "debt", "quarterly", "PCT"),
    "US_EER_BROAD": MacroSeriesSpec("US_EER_BROAD", "美元广义名义有效汇率 (BIS)", "US", "fx", "daily", "INDEX"),
    "CN_EER_BROAD": MacroSeriesSpec("CN_EER_BROAD", "人民币广义名义有效汇率 (BIS)", "CN", "fx", "daily", "INDEX"),
    "JP_EER_BROAD": MacroSeriesSpec("JP_EER_BROAD", "日元广义名义有效汇率 (BIS)", "JP", "fx", "daily", "INDEX"),
    "EU_EER_BROAD": MacroSeriesSpec("EU_EER_BROAD", "欧元广义名义有效汇率 (BIS)", "EU", "fx", "daily", "INDEX"),
    # === Phase 2: IMF WEO 官方跨国中长期预测（2024-2030） ===
    "IMF_GDP_US": MacroSeriesSpec("IMF_GDP_US", "IMF WEO 美国实际GDP增速预测", "US", "forecast", "annual", "PCT"),
    "IMF_GDP_CN": MacroSeriesSpec("IMF_GDP_CN", "IMF WEO 中国实际GDP增速预测", "CN", "forecast", "annual", "PCT"),
    "IMF_GDP_DE": MacroSeriesSpec("IMF_GDP_DE", "IMF WEO 德国实际GDP增速预测", "EU", "forecast", "annual", "PCT"),
    "IMF_GDP_JP": MacroSeriesSpec("IMF_GDP_JP", "IMF WEO 日本实际GDP增速预测", "JP", "forecast", "annual", "PCT"),
    "IMF_GDP_GB": MacroSeriesSpec("IMF_GDP_GB", "IMF WEO 英国实际GDP增速预测", "GB", "forecast", "annual", "PCT"),
    "IMF_GDP_IN": MacroSeriesSpec("IMF_GDP_IN", "IMF WEO 印度实际GDP增速预测", "IN", "forecast", "annual", "PCT"),
    "IMF_CPI_US": MacroSeriesSpec("IMF_CPI_US", "IMF WEO 美国通胀预测", "US", "forecast", "annual", "PCT"),
    "IMF_CPI_CN": MacroSeriesSpec("IMF_CPI_CN", "IMF WEO 中国通胀预测", "CN", "forecast", "annual", "PCT"),
    "IMF_CPI_DE": MacroSeriesSpec("IMF_CPI_DE", "IMF WEO 德国通胀预测", "EU", "forecast", "annual", "PCT"),
    "IMF_CPI_JP": MacroSeriesSpec("IMF_CPI_JP", "IMF WEO 日本通胀预测", "JP", "forecast", "annual", "PCT"),
    "IMF_CPI_GB": MacroSeriesSpec("IMF_CPI_GB", "IMF WEO 英国通胀预测", "GB", "forecast", "annual", "PCT"),
    "IMF_CPI_IN": MacroSeriesSpec("IMF_CPI_IN", "IMF WEO 印度通胀预测", "IN", "forecast", "annual", "PCT"),
    "IMF_DEBT_US": MacroSeriesSpec("IMF_DEBT_US", "IMF WEO 美国政府债务/GDP预测", "US", "forecast", "annual", "PCT"),
    "IMF_DEBT_CN": MacroSeriesSpec("IMF_DEBT_CN", "IMF WEO 中国政府债务/GDP预测", "CN", "forecast", "annual", "PCT"),
    "IMF_DEBT_DE": MacroSeriesSpec("IMF_DEBT_DE", "IMF WEO 德国政府债务/GDP预测", "EU", "forecast", "annual", "PCT"),
    "IMF_DEBT_JP": MacroSeriesSpec("IMF_DEBT_JP", "IMF WEO 日本政府债务/GDP预测", "JP", "forecast", "annual", "PCT"),
    "IMF_DEBT_GB": MacroSeriesSpec("IMF_DEBT_GB", "IMF WEO 英国政府债务/GDP预测", "GB", "forecast", "annual", "PCT"),
    "IMF_DEBT_IN": MacroSeriesSpec("IMF_DEBT_IN", "IMF WEO 印度政府债务/GDP预测", "IN", "forecast", "annual", "PCT"),
    # === Phase 2: 全球 13 只核心跨资产 ETF 收盘序列（Open-RAI 与跨境相对强弱底座，100% 国内无代理直连） ===
    "ETF_SPY": MacroSeriesSpec("ETF_SPY", "标普500 ETF (SPY)", "US", "etf", "daily", "USD", domestic_available=True),
    "ETF_QQQ": MacroSeriesSpec("ETF_QQQ", "纳斯达克100 ETF (QQQ)", "US", "etf", "daily", "USD", domestic_available=True),
    "ETF_IWM": MacroSeriesSpec("ETF_IWM", "罗素2000小盘 ETF (IWM)", "US", "etf", "daily", "USD", domestic_available=True),
    "ETF_VGK": MacroSeriesSpec("ETF_VGK", "欧洲股市 ETF (VGK)", "EU", "etf", "daily", "USD", domestic_available=True),
    "ETF_EWJ": MacroSeriesSpec("ETF_EWJ", "日本股市 ETF (EWJ)", "JP", "etf", "daily", "USD", domestic_available=True),
    "ETF_EEM": MacroSeriesSpec("ETF_EEM", "新兴市场 ETF (EEM)", "EM", "etf", "daily", "USD", domestic_available=True),
    "ETF_FXI": MacroSeriesSpec("ETF_FXI", "中国大盘 ETF (FXI)", "CN", "etf", "daily", "USD", domestic_available=True),
    "ETF_KWEB": MacroSeriesSpec("ETF_KWEB", "中概互联 ETF (KWEB)", "CN", "etf", "daily", "USD", domestic_available=True),
    "ETF_TLT": MacroSeriesSpec("ETF_TLT", "20Y+美债 ETF (TLT)", "US", "etf", "daily", "USD", domestic_available=True),
    "ETF_HYG": MacroSeriesSpec("ETF_HYG", "美国高收益债 ETF (HYG)", "US", "etf", "daily", "USD", domestic_available=True),
    "ETF_LQD": MacroSeriesSpec("ETF_LQD", "美国投资级债 ETF (LQD)", "US", "etf", "daily", "USD", domestic_available=True),
    "ETF_GLD": MacroSeriesSpec("ETF_GLD", "黄金现货 ETF (GLD)", "GLOBAL", "etf", "daily", "USD", domestic_available=True),
    "ETF_UUP": MacroSeriesSpec("ETF_UUP", "美元多头 ETF (UUP)", "US", "etf", "daily", "USD", domestic_available=True),
}


def make_series_row(
    series_id: str,
    obs_date: str,
    value: float,
    *,
    release_date: str | None = None,
    source: str = "",
) -> dict[str, Any]:
    """根据标准目录构造可直接写入 DuckDB `global_macro_series` 的标准化行。"""
    spec = MACRO_SERIES_CATALOG.get(series_id)
    return {
        "series_id": series_id,
        "obs_date": obs_date[:10],
        "value": float(value),
        "release_date": release_date[:10] if release_date else None,
        "region": spec.region if spec else "GLOBAL",
        "category": spec.category if spec else "macro",
        "frequency": spec.frequency if spec else "daily",
        "unit": spec.unit if spec else "",
        "source": source,
    }
