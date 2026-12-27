"""消息面、上市公司正式公告与舆情催化剂聚合引擎（FR-08 · v5.3 高信噪比版）。

核心重构要点：
1. **四源真实聚合**：财联社 7×24 电报 + 金十数据 7×24 快讯 + 东方财富/巨潮上市公司正式重大公告（`上市公司公告`）
   + 同花顺扶摇盘面热度（默认降噪隔离，不混充重要消息面）；
2. **计数 100% 一致**：先对完整时间窗口做全量去重与分类统计，再执行来源/级别/情绪筛选与分页截断，
   彻底消除切换数据源时各标签数量跳变的 Bug；
3. **贴合实盘的 S/A/B/C 分级与金融语义情绪引擎**：
   - S 级严控为重磅宏观政策与全球基准指数/龙头极端冲击（如费城半导体/英伟达暴跌 ≥5%）；新闻汇总/早晚报封顶 B 级；
   - 识别量化涨跌幅表达（`跌幅扩大至`/`现跌`/`多数下跌`/`集体重挫`）、信用违约利差反向指标（`CDS 扩大/新高` 判利空）、
     非市场外交政治寒暄（强制中性）与盘面人气播报噪音（强制 `C级 · 中性 · 盘面热度`）。
"""

from __future__ import annotations

import re
from datetime import datetime

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SIX_DIGIT_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")

# FIX-06：渠道归属前缀剥离正则与财经平台同名证券消歧守卫
_SOURCE_BRACKET_PREFIX_RE = re.compile(
    r"^\s*(?:【[^】]*(?:同花顺|扶摇|财联社|东方财富|金十|新浪|证券时报|证券日报|上证报|界面|第一财经)[^】]*】\s*)+"
)
_SOURCE_INLINE_PREFIX_RE = re.compile(
    r"^\s*(?:同花顺|东方财富|财联社|新浪财经|金十数据)(?:扶摇)?(?:实时人气监测|飙升监测|飙升异动|电报|快讯|涨停生态实时快照|热股榜前五|涨停池焦点)[：:\s\-—]*"
)
_PLATFORM_HOMONYM_STOCKS: dict[str, tuple[str, str]] = {
    "300033.SZ": ("300033", "同花顺"),
    "300059.SZ": ("300059", "东方财富"),
    "601519.SH": ("601519", "大智慧"),
    "300803.SZ": ("300803", "指南针"),
    "688318.SH": ("688318", "财富趋势"),
    # 常见泛化汉语名词同名股：避免快讯泛谈「农产品/机器人/新世界/金融街」时误链至个股
    "000061.SZ": ("000061", "农产品"),
    "300024.SZ": ("300024", "机器人"),
    "600628.SH": ("600628", "新世界"),
    "000402.SZ": ("000402", "金融街"),
}
_COMPANY_SUBJECT_SUFFIXES = (
    "公告", "涨停", "跌停", "发布", "披露", "年报", "季报", "中报", "业绩",
    "回购", "减持", "增持", "分红", "股东", "董事会", "停牌", "复牌", "问询", "立案",
)

# 盘面人气/热度榜单噪音特征（绝不当作 A 级利好消息面）
_POPULARITY_NOISE_MARKERS = (
    "人气快速攀升",
    "人气急速飙升",
    "扶摇飙升异动",
    "同花顺热股榜前五",
    "同花顺热股与飙升焦点",
    "同花顺涨停池焦点",
    "AlphaPulse 盘面速报",
    "AlphaPulse 异动快报",
)

# 汇总型早晚报（不升格 S 级，避免长文里提一句“美联储”就误标重磅 S 级）
_DIGEST_MARKERS = ("要闻一览", "新闻汇总", "重要新闻汇总", "早报", "晚报", "盘前要闻", "盘后要闻", "环球市场汇总")

# 中文金融双重否定与反转语境窗口（OPT-22 & DATA-FIX-08）
BULLISH_REVERSAL_PHRASES = (
    "承诺不减持",
    "不减持",
    "终止减持",
    "未减持",
    "提前终止减持",
    "撤销退市风险",
    "撤销其他风险",
    "扭亏为盈",
    "摘帽",
    "下调存款准备金率",
    "下调现金准备率",
    "下调现金准备金率",
    "下调准备金率",
    "降准",
    "宽货币",
    "通胀预期降温",
    "通胀降温",
    "通胀回落",
)

BEARISH_REVERSAL_PHRASES = (
    "终止重组",
    "终止重大资产重组",
    "终止收购",
    "取消回购",
    "终止实施",
    "不及预期",
    "未达预期",
    "不予核准",
    "不予注册",
    "未能中标",
    "终止上市",
)

# 风险利差/恐慌指标词（当与“上涨/扩大/新高/飙升/攀升”共现时实为利空而非利好，修复甲骨文 CDS 误判）
_RISK_METRIC_WORDS = (
    "信贷违约掉期",
    "信用违约互换",
    "违约掉期",
    "CDS",
    "违约风险",
    "违约率",
    "恐慌指数",
    "VIX",
    "QVIX",
    "失业率",
    "通胀预期升温",
    "坏账",
    "不良率",
    "贴水扩大",
)
_RISK_RISE_WORDS = ("扩大", "新高", "上涨", "上升", "飙升", "攀升", "走高", "跳升", "激增")

# 非金融外交/政局寒暄词（若不含关税/制裁/禁运/能源供给，强制中性，修复冯德莱恩通话/组阁误判）
_DIPLOMATIC_CHATTER_WORDS = (
    "通话", "会谈", "组阁", "少数派政府", "大选", "议会选举", "泽连斯基", "冯德莱恩", "埃森科特",
)
_ECONOMIC_CONFLICT_ANCHORS = (
    "关税", "制裁", "禁运", "出口管制", "实体清单", "停产", "断供", "原油", "天然气", "利率", "通胀", "货币政策",
)

# DATA-FIX-08：地缘军事冲突与海外央行屏蔽词
_GEO_MILITARY_WORDS = (
    "胡塞", "拦截", "导弹", "空袭", "俄乌", "加沙", "以色列", "沙特", "武装", "袭击", "战机", "军演",
)
_FOREIGN_CB_OR_NON_FIN_WORDS = (
    "印度央行", "印度储备银行", "土耳其央行", "菲律宾央行", "日本央行", "欧洲央行",
    "英国央行", "加拿大央行", "澳洲联储", "韩国央行", "西非国家中央银行", "巴西央行",
    "墨西哥央行", "南非央行", "俄罗斯央行", "网信办", "三人行",
)
_DOMESTIC_FIN_ANCHORS = (
    "人民银行", "中国央行", "金融监管总局", "社融", "LPR", "国有大行", "A股", "沪深", "证监会", "银保", "国内银行",
)
_CN_CLEAN_RE = re.compile(r"[^\u4e00-\u9fff0-9a-zA-Z]")

# 量化涨跌幅正则（精准捕获“跌幅扩大至8.1% / 现跌6.6% / 下跌9% / 跌7% / 跌幅均超过8% / 涨幅扩大至5%”）
_BEAR_MOVE_RE = re.compile(
    r"(?:跌幅(?:快速)?扩大至|现跌|大跌|重挫|暴跌|收跌|跌超|下跌|跌幅(?:均)?超过|日内跌幅扩大至)\s*(\d+(?:\.\d+)?)\s*%"
)
_BULL_MOVE_RE = re.compile(
    r"(?:涨幅(?:快速)?扩大至|现涨|大涨|暴涨|飙涨|收涨|涨超|上涨|涨幅(?:均)?超过|日内涨幅扩大至)\s*(\d+(?:\.\d+)?)\s*%"
)

# 跨资产宏观反向指标（站在 A 股整体权益视角：标的下跌 = 缓解通胀/流动性/成本 = 利好股市；上涨 = 利空股市）
_CRUDE_OIL_ANCHORS = ("WTI", "布伦特", "原油", "国际油价", "美油", "布油")
_OIL_PRODUCER_STOCKS = ("中国石油", "中国海油", "中国石化", "中海油服", "海油工程", "油气开采")
_USD_YIELD_ANCHORS = ("美债收益率", "10年期美债", "两年期美债", "美元指数", "DXY")
_MACRO_DROP_WORDS = (
    "下跌", "大跌", "暴跌", "重挫", "走低", "收跌", "回落", "下行", "跳水", "跌幅扩大", "现跌", "跌超", "挫败", "走弱",
)
_MACRO_RISE_WORDS = (
    "上涨", "大涨", "暴涨", "飙升", "飙涨", "攀升", "走高", "收涨", "走强", "上行", "涨幅扩大", "现涨", "涨超", "跳升", "突破",
)

# S 级重磅宏观与系统性事件关键词（收严口径，确保 S 级真正稀缺且直击大盘方向）
S_LEVEL_MACRO_KEYWORDS = (
    "政治局", "国务院常务", "国务院印发", "降准", "降息", "特别国债", "印花税",
    "平准基金", "中央汇金", "央行宣布", "人民银行宣布", "证监会发布", "证监会出台",
    "财政部印发", "LPR", "社融", "非农", "美联储降息", "美联储加息", "美联储利率决议",
    "加征关税", "重大关税", "重磅政策",
)
# 全球/科技核心基准锚（出现大跌/暴跌/暴涨 ≥2.5% 或龙头 ≥5% 时自动升格 S 级系统性映射）
_BENCHMARK_INDEX_ANCHORS = ("费城半导体", "SOX", "纳斯达克", "标普500", "道琼斯", "恒生科技", "富时中国A50", "离岸人民币")
_BENCHMARK_MEGA_ANCHORS = ("英伟达", "苹果", "微软", "特斯拉", "台积电", "贵州茅台", "宁德时代")

# A 级实质公司公告与资金事件关键词（单凭即可定 A 级）
A_LEVEL_HARD_CATALYSTS = (
    "业绩预增", "业绩快报", "扭亏为盈", "业绩预亏", "业绩预减",
    "增持计划", "控股股东增持", "回购股份", "拟回购", "减持计划", "拟减持",
    "并购重组", "重大资产重组", "重大合同", "中标", "立案调查", "行政处罚",
    "退市风险", "问询函", "警示函", "国家队", "宽基ETF大幅", "停牌核查",
    "出口管制", "实体清单", "加征关税",
)
# A 级产业主线词：必须同时出现实质催化动词才评 A 级，防止政客闲聊提一句“芯片/英伟达”就虚标 A 级
A_LEVEL_INDUSTRY_TOPICS = (
    "人工智能", "半导体", "芯片", "算力", "人形机器人", "低空经济", "固态电池",
    "光模块", "CPO", "华为", "英伟达", "存储芯片", "创新药", "商业航天", "核电",
)
A_LEVEL_CATALYST_VERBS = (
    "发布", "量产", "突破", "暴跌", "重挫", "大跌", "暴涨", "大涨", "跌幅扩大", "涨幅扩大",
    "涨价", "缺货", "订单", "政策", "补贴", "制裁", "限制", "翻倍", "超预期", "业绩",
    "扩产", "投资", "中标", "获批", "并购", "收购", "重组", "集体重挫", "集体上涨", "崩盘",
)

# 精校多空情绪词典（剔除“攀升/飙升/热股/涨停/支持/提升”等极易误触噪音词）
BULLISH_WORDS = (
    "利好", "增持", "回购", "预增", "降准", "降息", "超预期", "大涨", "暴涨",
    "上涨", "走高", "收涨", "普涨", "回暖", "反弹", "集体上涨", "全线走高",
    "净流入", "创新高", "中标", "景气", "上调评级", "上调目标价", "扭亏",
    "走强", "领涨", "翻红", "放量上攻", "产销两旺", "订单大增", "供不应求", "获批",
)
BEARISH_WORDS = (
    "利空", "减持", "预亏", "预减", "下滑", "问询函", "警示函", "立案", "处罚",
    "暴跌", "重挫", "大跌", "下跌", "收跌", "走低", "多数下跌", "集体重挫", "集体下跌",
    "跌幅居前", "跌幅扩大", "退市", "违约", "制裁", "出口管制", "净流出", "承压",
    "风险提示", "异常波动", "下挫", "翻绿", "跳水", "跌停", "闪崩", "破产", "爆雷",
    "下调评级", "下调目标价", "亏损", "停牌核查",
)

THEME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "半导体/芯片": ("半导体", "芯片", "晶圆", "光刻机", "封装", "存储", "中芯", "华创", "SOX", "费城半导体"),
    "AI算力/芯片": ("算力", "英伟达", "GPU", "服务器", "大模型", "AI", "人工智能", "寒武纪", "曙光", "Anthropic"),
    "CPO/光模块": ("光模块", "CPO", "800G", "1.6T", "旭创", "新易盛"),
    "人形机器人": ("机器人", "人形", "减速器", "丝杠", "具身智能", "三花"),
    "低空经济": ("低空经济", "eVTOL", "飞行汽车", "民用无人机", "通航"),
    "固态电池/锂电": ("固态电池", "锂电", "新能源车", "宁德", "储能"),
    "银行/大金融": ("银行", "证券", "券商", "保险", "降准", "降息", "央行", "社融"),
    "白酒/酿酒": ("白酒", "茅台", "五粮液", "泸州老窖", "汾酒", "古井", "酒企"),
    "大消费/零售": ("促消费", "社零", "内需", "免税", "家电", "以旧换新", "商超", "百货"),
    "原油/能源化工": ("原油", "WTI", "布伦特", "天然气", "能源品", "煤炭", "石油", "石化", "化工"),
    "有色金属/黄金": ("黄金", "白银", "铜", "有色", "稀土", "铝业", "锂矿"),
    "高股息/红利": ("高股息", "红利", "分红", "电力", "航运", "央企", "国企"),
}

# 上市公司正式公告过滤：仅保留对二级市场有实质影响的重大公告，剔除纯程序性公告
_ANN_HIGH_VALUE_KEYWORDS = (
    "增持", "减持", "回购", "业绩预", "业绩快报", "扭亏", "重大合同", "中标",
    "战略合作", "收购", "出售", "股权", "并购", "重大资产重组", "终止重组",
    "异常波动", "问询函", "警示函", "立案", "处罚", "退市", "风险提示",
    "停牌", "复牌", "获批", "临床", "新药", "定增", "发行股份", "股权激励", "分红",
)
_ANN_ROUTINE_SKIP_KEYWORDS = (
    "董事会决议", "监事会决议", "独立董事", "股东大会决议", "召开股东大会", "法律意见书",
    "审计报告", "财务报表", "公司章程", "内幕信息知情人", "募集资金", "闲置资金",
    "现金管理", "理财", "续聘会计师", "证券事务代表", "投资者关系活动", "担保的进展",
    "担保进展", "核查意见", "持续督导", "管理办法", "议事规则", "工作细则",
)

_OVERSEAS_MARKERS = (
    "美股", "纳斯达克", "标普500", "道琼斯", "费城半导体", "SOX", "英伟达", "美联储",
    "欧盘", "美盘", "美国", "WTI", "布伦特", "离岸人民币", "华尔街", "富时中国", "SpaceX", "Anthropic",
)


def _strip_source_prefixes(raw: str) -> str:
    """剥离标题或正文开头的财经渠道归属头，防止数据源名误匹配为个股简称（FIX-06）。"""
    s = raw.strip()
    prev = None
    while s != prev:
        prev = s
        s = _SOURCE_BRACKET_PREFIX_RE.sub("", s)
        s = _SOURCE_INLINE_PREFIX_RE.sub("", s)
    return s.strip()


def _allow_platform_homonym_link(symbol: str, raw_text: str, clean_text: str) -> bool:
    """对与媒体/行情终端重名的标的执行代码或公司主体语境消歧（FIX-06）。"""
    spec = _PLATFORM_HOMONYM_STOCKS.get(symbol)
    if spec is None:
        return True
    code, name = spec
    if re.search(rf"(?<!\d){re.escape(code)}(?!\d)", raw_text):
        return True
    if any(f"{name}{sfx}" in clean_text for sfx in _COMPANY_SUBJECT_SUFFIXES):
        return True
    if f"{name}(" in clean_text or f"{name}（" in clean_text:
        return True
    return False


def _chinese_trigrams(text: str) -> set[str]:
    """提取去标点后的中文/数字 3-gram 集合，用于跨源 2 小时语义去重（DATA-FIX-08）。"""
    clean = _CN_CLEAN_RE.sub("", text.lower())
    if len(clean) < 3:
        return {clean} if clean else set()
    return {clean[i : i + 3] for i in range(len(clean) - 2)}


def _jaccard_sim(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


def _parse_pub_dt(raw: str) -> datetime | None:
    try:
        return datetime.strptime(str(raw)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def is_popularity_noise(title: str, content: str = "", source: str = "") -> bool:
    """识别纯盘面人气榜单/热度播报（如“人气快速攀升”“热股榜前五”），避免混充重要消息面。"""
    if source in ("AlphaPulse 异动快报", "AlphaPulse 盘面速报", "AlphaPulse ETF监测"):
        return True
    text = f"{title} {content[:120]}"
    return any(m in text for m in _POPULARITY_NOISE_MARKERS)


def classify_news_category(
    title: str,
    content: str,
    source: str,
    themes: list[str],
) -> tuple[str, bool]:
    """判定快讯所属业务分类（宏观政策 / 公司公告 / 产业题材 / 外盘映射 / 市场快讯 / 盘面热度）与是否属人气噪音。"""
    if is_popularity_noise(title, content, source):
        return "盘面热度", True
    if source == "上市公司公告" or any(k in title for k in ("公告：", "公告:", "的公告", "问询函", "警示函", "异常波动公告")):
        return "公司公告", False
    text = f"{title} {content[:160]}"
    if any(k in text for k in S_LEVEL_MACRO_KEYWORDS) or any(
        k in text for k in ("人民银行", "央行", "财政部", "发改委", "国务院", "证监会", "美联储", "CPI", "GDP", "利率")
    ):
        return "宏观政策", False
    if any(k in text for k in _OVERSEAS_MARKERS):
        return "外盘映射", False
    if themes or any(k in text for k in A_LEVEL_INDUSTRY_TOPICS):
        return "产业题材", False
    return "市场快讯", False


def derive_market_impact_hint(
    title: str, content: str, importance: str, sentiment: str
) -> str:
    """为跨市场宏大事件与大宗/汇率/科技基准冲击生成简洁 A 股结构影响解读（避免字面涨跌误导）。"""
    text = f"{title} {content[:180]}"
    if is_popularity_noise(title, content):
        return ""

    # 1. 国际原油双向结构影响
    if any(k in text for k in _CRUDE_OIL_ANCHORS) and not any(s in text for s in _OIL_PRODUCER_STOCKS):
        has_drop = any(w in text for w in _MACRO_DROP_WORDS) or bool(_BEAR_MOVE_RE.search(text))
        has_rise = any(w in text for w in _MACRO_RISE_WORDS) or bool(_BULL_MOVE_RE.search(text))
        if has_drop and not has_rise:
            return "油价回落缓解通胀并降低中下游成本：对股市整体及航空/物流/化工下游偏利好，仅承压上游油气开采"
        if has_rise and not has_drop:
            return "油价走高推升输入性通胀预期与成本：对股市整体及航空/制造偏利空，结构上仅利好油气开采板块"

    # 2. 美元指数 / 美债收益率双向流动性影响
    if any(k in text for k in _USD_YIELD_ANCHORS):
        has_drop = any(w in text for w in _MACRO_DROP_WORDS) or bool(_BEAR_MOVE_RE.search(text))
        has_rise = any(w in text for w in _MACRO_RISE_WORDS) or bool(_BULL_MOVE_RE.search(text))
        if has_drop and not has_rise:
            return "美元/美债收益率回落缓解全球流动性约束，对 A 股及科技成长估值偏利好"
        if has_rise and not has_drop:
            return "美元/美债收益率走高收紧全球流动性，易对高估值科技与成长板块形成压制"

    # 3. 海外核心科技/半导体基准大跌映射
    if (
        importance == "S"
        and sentiment == "bearish"
        and any(k in text for k in ("费城半导体", "SOX", "英伟达", "纳斯达克"))
    ):
        return "海外科技基准大幅下挫，需防范次日 A 股算力、半导体与 CPO 板块开盘映射承压"

    # 4. 海外信用违约利差飙升
    if any(rm in text for rm in _RISK_METRIC_WORDS) and any(rw in text for rw in _RISK_RISE_WORDS):
        return "信用违约利差走阔反映风险溢价抬升，需警惕科技资本开支与风险偏好收缩外溢"

    return ""
