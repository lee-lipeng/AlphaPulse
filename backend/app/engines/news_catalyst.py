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

import asyncio
import hashlib
import json
import re
from datetime import datetime
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import shared_http_pool
from app.core.symbol import normalize_symbol
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_THEME_MAP
from app.mcp.fuyao_client import FuyaoMcpClient
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.models import NewsArticle, Security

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


class NewsCatalystEngine:
    """消息面、上市公司正式公告与舆情催化剂四源聚合引擎（财联社 + 金十 + 上市公司公告 + 扶摇热度）。"""

    def __init__(
        self,
        router: DataRouter,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        fuyao_mcp: FuyaoMcpClient | None = None,
    ) -> None:
        self._router = router
        self._db = db
        self._cache = cache
        self._fuyao_mcp = fuyao_mcp
        self._sync_lock = asyncio.Lock()

    async def get_news_feed(
        self,
        importance: str = "ALL",
        sentiment: str = "ALL",
        source_filter: str = "ALL",
        category: str = "ALL",
        hide_noise: bool = True,
        keyword: str = "",
        symbol: str = "",
        limit: int = 50,
        force_refresh: bool = False,
        local_only: bool = False,
    ) -> dict[str, Any]:
        """获取四源去重消息面流：全窗口先去重统计、再过滤分页，保证切换数据源时各来源计数恒定准确。"""
        if not local_only:
            if force_refresh:
                await self.sync_latest_news()
            elif (await self._cache.get("phase3:news_synced")) is None:
                async with self._db.read_session() as check_sess:
                    latest_pub = await check_sess.scalar(
                        select(NewsArticle.published_at)
                        .order_by(desc(NewsArticle.published_at), desc(NewsArticle.id))
                        .limit(1)
                    )
                latest_dt = _parse_pub_dt(latest_pub) if latest_pub else None
                now_cn_naive = datetime.now(CN_TZ).replace(tzinfo=None)
                is_stale = (
                    latest_dt is None
                    or (now_cn_naive - latest_dt).total_seconds() > 600.0
                )
                if is_stale:
                    try:
                        await asyncio.wait_for(self.sync_latest_news(), timeout=4.0)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"首屏同步最新快讯超时或降级回退本地库: {exc}")
                else:
                    await self._cache.set("phase3:news_synced", True, ttl_seconds=90.0)
                    asyncio.create_task(self._safe_bg_sync())

        std_sym = ""
        if symbol.strip():
            try:
                std_sym = normalize_symbol(symbol.strip()).standard
            except ValueError:
                std_sym = symbol.strip().upper()

        async with self._db.read_session() as sess:
            stmt = (
                select(NewsArticle)
                .order_by(desc(NewsArticle.published_at), desc(NewsArticle.id))
                .limit(360)
            )
            rows = (await sess.execute(stmt)).scalars().all()

        # Pass 1：全窗口 360 条完整重分类 + 2 小时跨源语义去重（绝不中途 break，确保各来源计数恒定！）
        dedup_entries: list[tuple[datetime | None, set[str], dict[str, Any], list[str]]] = []
        all_dedup_items: list[dict[str, Any]] = []

        for r in rows:
            imp_eval, sent_eval, score_eval, _, themes_eval = self.classify_article(
                r.title, r.content
            )
            cat_eval, noise_flag = classify_news_category(r.title, r.content, r.source, themes_eval)
            syms = json.loads(r.symbols_json or "[]")
            themes = themes_eval[:4]

            pub_dt = _parse_pub_dt(r.published_at)
            clean_title = _CN_CLEAN_RE.sub("", _strip_source_prefixes(r.title).lower())
            grams = _chinese_trigrams(
                f"{_strip_source_prefixes(r.title)} {_strip_source_prefixes(r.content[:140])}"
            )
            merged = False
            for prev_dt, prev_grams, prev_item, prev_sources in dedup_entries:
                if pub_dt is not None and prev_dt is not None:
                    if abs((prev_dt - pub_dt).total_seconds()) > 7200.0:
                        continue
                prev_clean_title = _CN_CLEAN_RE.sub(
                    "", _strip_source_prefixes(prev_item["title"]).lower()
                )
                title_overlap = (
                    len(clean_title) >= 8
                    and len(prev_clean_title) >= 8
                    and (clean_title in prev_clean_title or prev_clean_title in clean_title)
                )
                sim_thresh = 0.50 if r.source not in prev_sources else 0.68
                if title_overlap or _jaccard_sim(grams, prev_grams) >= sim_thresh:
                    if r.source not in prev_sources:
                        prev_sources.append(r.source)
                        prev_item["sources"] = list(prev_sources)
                        prev_item["source"] = " · ".join(prev_sources) + " 共振"
                    merged = True
                    break
            if merged:
                continue

            item_dict: dict[str, Any] = {
                "id": r.id,
                "source": r.source,
                "primary_source": r.source,
                "sources": [r.source],
                "category": cat_eval,
                "is_noise": noise_flag,
                "impact_hint": derive_market_impact_hint(r.title, r.content, imp_eval, sent_eval),
                "title": r.title,
                "content": r.content,
                "importance": imp_eval,
                "sentiment": sent_eval,
                "sentiment_score": score_eval,
                "symbols": syms,
                "themes": themes,
                "published_at": r.published_at,
            }
            dedup_entries.append((pub_dt, grams, item_dict, [r.source]))
            all_dedup_items.append(item_dict)

        # Pass 2：统计恒定不变的来源计数与分类计数（不随当前点击的 tab 跳变！）
        known_sources = ("财联社电报", "金十数据", "上市公司公告", "同花顺扶摇")
        source_counts: dict[str, int] = {s: 0 for s in known_sources}
        category_counts: dict[str, int] = {}
        hidden_noise_total = 0

        for it in all_dedup_items:
            if it["is_noise"]:
                hidden_noise_total += 1
            for src_name in it["sources"]:
                source_counts[src_name] = source_counts.get(src_name, 0) + 1
            cat_k = it["category"]
            category_counts[cat_k] = category_counts.get(cat_k, 0) + 1

        # 若用户显式选择「同花顺扶摇」或「盘面热度」分类，或库内仅有离线兜底快讯时，自动放开噪音屏蔽以免空屏
        has_non_noise = any(not it["is_noise"] for it in all_dedup_items)
        effective_hide_noise = (
            hide_noise
            and has_non_noise
            and source_filter != "同花顺扶摇"
            and category != "盘面热度"
        )

        # Pass 3：按来源 + 分类 + 噪音屏蔽 + 个股 + 关键词构建当前作用域（用于顶部 KPI 卡精确核算）
        kw = keyword.strip().lower()
        scoped_items: list[dict[str, Any]] = []
        for it in all_dedup_items:
            if effective_hide_noise and it["is_noise"]:
                continue
            if source_filter != "ALL" and source_filter not in it["sources"]:
                continue
            if category != "ALL" and it["category"] != category:
                continue
            if std_sym and std_sym not in it["symbols"]:
                continue
            if kw and (
                kw not in it["title"].lower()
                and kw not in it["content"].lower()
                and not any(kw in t.lower() for t in it["themes"])
            ):
                continue
            scoped_items.append(it)

        # 顶部 5 项 KPI 严格基于当前完整作用域核算（S/A/利好/利空/中性 100% 自洽，不受 limit=50 截断扭曲）
        stats: dict[str, int] = {
            "total": len(scoped_items),
            "S": sum(1 for x in scoped_items if x["importance"] == "S"),
            "A": sum(1 for x in scoped_items if x["importance"] == "A"),
            "B": sum(1 for x in scoped_items if x["importance"] == "B"),
            "C": sum(1 for x in scoped_items if x["importance"] == "C"),
            "bullish": sum(1 for x in scoped_items if x["sentiment"] == "bullish"),
            "bearish": sum(1 for x in scoped_items if x["sentiment"] == "bearish"),
            "neutral": sum(1 for x in scoped_items if x["sentiment"] == "neutral"),
            "hidden_noise": hidden_noise_total if effective_hide_noise else 0,
            "all_dedup_total": len(all_dedup_items),
        }

        # Pass 4：应用重要度与情绪子筛选，并分页返回前 limit 条
        matched_items = [
            it
            for it in scoped_items
            if (importance == "ALL" or it["importance"] == importance)
            and (sentiment == "ALL" or it["sentiment"] == sentiment)
        ]
        stats["matched"] = len(matched_items)

        out_items = [
            {
                "id": it["id"],
                "source": it["source"],
                "category": it["category"],
                "is_noise": it["is_noise"],
                "impact_hint": it.get("impact_hint") or "",
                "title": it["title"],
                "content": it["content"],
                "importance": it["importance"],
                "sentiment": it["sentiment"],
                "sentiment_score": it["sentiment_score"],
                "symbols": it["symbols"],
                "themes": it["themes"],
                "published_at": it["published_at"],
            }
            for it in matched_items[:limit]
        ]

        return {
            "stats": stats,
            "source_counts": source_counts,
            "category_counts": category_counts,
            "available_sources": ["ALL", "财联社电报", "金十数据", "上市公司公告", "同花顺扶摇"],
            "available_categories": ["ALL", "宏观政策", "公司公告", "产业题材", "外盘映射", "市场快讯", "盘面热度"],
            "items": out_items,
            "updated_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def sync_latest_news(self) -> int:
        """并发拉取财联社、金十数据、上市公司正式重大公告与同花顺扶摇四路资讯并去重落库（单飞+批量判重）。"""
        async with self._sync_lock:
            cls_items, jin10_items, ann_items, fuyao_items = await asyncio.gather(
                self._fetch_cls_telegraph(),
                self._fetch_jin10_flash(),
                self._fetch_official_announcements(),
                self._fetch_fuyao_intelligence(),
            )
            raw_items = cls_items + jin10_items + ann_items + fuyao_items
            if not raw_items:
                raw_items = await self._build_market_derived_dispatches()

            sec_directory = await self._load_full_security_index()

            prepared: list[tuple[str, str, str, dict[str, Any]]] = []
            seen_hashes: set[str] = set()
            for item in raw_items:
                title = str(item.get("title") or "").strip()
                content = str(item.get("content") or title).strip()
                if not content:
                    continue
                if not title:
                    title = content[:46] + ("..." if len(content) > 46 else "")
                dedup_salt = str(item.get("dedup_key") or f"{item.get('source','')}|{title}|{content[:120]}")
                c_hash = hashlib.sha1(dedup_salt.encode()).hexdigest()[:32]
                if c_hash in seen_hashes:
                    continue
                seen_hashes.add(c_hash)
                prepared.append((c_hash, title, content, item))

            inserted = 0
            if prepared:
                async with self._db.session() as sess:
                    existing_hashes = set(
                        (
                            await sess.execute(
                                select(NewsArticle.content_hash).where(
                                    NewsArticle.content_hash.in_([p[0] for p in prepared])
                                )
                            )
                        ).scalars().all()
                    )
                    for c_hash, title, content, item in prepared:
                        if c_hash in existing_hashes:
                            continue
                        importance, sentiment, score, symbols, themes = self.classify_article(
                            title,
                            content,
                            hint_importance=item.get("hint_importance"),
                            sec_directory=sec_directory,
                        )
                        extra_syms = item.get("extra_symbols") or []
                        for sym in extra_syms:
                            if sym not in symbols:
                                symbols.insert(0, sym)

                        pub_at = str(item.get("published_at") or datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"))
                        sess.add(
                            NewsArticle(
                                content_hash=c_hash,
                                source=str(item.get("source") or "财联社电报"),
                                title=title[:240],
                                content=content[:2000],
                                importance=importance,
                                sentiment=sentiment,
                                sentiment_score=score,
                                symbols_json=json.dumps(symbols[:6], ensure_ascii=False),
                                themes_json=json.dumps(themes[:4], ensure_ascii=False),
                                published_at=pub_at,
                            )
                        )
                        inserted += 1

            await self._cache.set("phase3:news_synced", True, ttl_seconds=90.0)
            return inserted

    async def _safe_bg_sync(self) -> None:
        try:
            await self.sync_latest_news()
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"后台静默同步快讯流跳过: {exc}")

    async def _load_full_security_index(self) -> tuple[dict[str, tuple[str, str]], list[tuple[str, str, str]]]:
        """加载并缓存全市场 5300+ A 股代码映射与名称列表，实现全量个股电报实体精准链接（OPT-22）。"""
        cached = await self._cache.get("news:sec_entity_index")
        if cached is not None:
            return cached

        code_map: dict[str, tuple[str, str]] = {}
        name_list: list[tuple[str, str, str]] = []
        try:
            async with self._db.session() as sess:
                rows = (
                    await sess.execute(select(Security).where(Security.is_index.is_(False)))
                ).scalars().all()
            for r in rows:
                clean_name = r.name.replace(" ", "").replace("*ST", "").replace("ST", "").strip()
                code_map[r.code] = (r.symbol, r.industry or "")
                if len(clean_name) >= 3:
                    name_list.append((r.symbol, clean_name, r.industry or ""))
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"加载全市场证券实体索引回退代表池: {exc}")

        res = (code_map, name_list)
        await self._cache.set("news:sec_entity_index", res, ttl_seconds=600.0)
        return res

    @staticmethod
    def classify_article(
        title: str,
        content: str,
        hint_importance: str | None = None,
        sec_directory: tuple[dict[str, tuple[str, str]], list[tuple[str, str, str]]] | None = None,
    ) -> tuple[str, str, float, list[str], list[str]]:
        """对单条快讯执行贴合实盘的 S/A/B/C 分级、金融语义情绪打分与全市场个股/题材实体抽取。"""
        text = f"{title} {content}"
        is_noise = is_popularity_noise(title, content)
        is_digest = any(d_kw in title for d_kw in _DIGEST_MARKERS)
        is_foreign_non_fed = any(w in text for w in _FOREIGN_CB_OR_NON_FIN_WORDS) and not any(
            w in text for w in _DOMESTIC_FIN_ANCHORS
        )
        is_diplomatic = (
            any(w in text for w in _DIPLOMATIC_CHATTER_WORDS)
            and not any(w in text for w in _ECONOMIC_CONFLICT_ANCHORS)
        )

        # 提取量化涨跌幅冲击幅度（例如“SOX指数跌7%”“英伟达跌幅扩大至8.1%”）
        bear_moves = [float(m.group(1)) for m in _BEAR_MOVE_RE.finditer(text)]
        bull_moves = [float(m.group(1)) for m in _BULL_MOVE_RE.finditer(text)]
        max_bear_move = max(bear_moves, default=0.0)
        max_bull_move = max(bull_moves, default=0.0)
        max_move = max(max_bear_move, max_bull_move)
        has_benchmark_idx = any(k in text for k in _BENCHMARK_INDEX_ANCHORS)
        has_benchmark_mega = any(k in text for k in _BENCHMARK_MEGA_ANCHORS)
        is_systemic_market_shock = (
            (has_benchmark_idx and (max_move >= 2.2 or any(k in text for k in ("集体重挫", "暴跌", "暴涨", "崩盘"))))
            or (has_benchmark_mega and (max_move >= 5.0 or any(k in text for k in ("集体重挫", "暴跌", "暴涨"))))
        )

        # 1. 重要度评级（严格按对 A 股实盘的影响层级划定，杜绝人气播报与新闻汇总虚标 S/A 级）
        if is_noise:
            importance = "C"
        elif is_digest:
            importance = "B"
        elif is_diplomatic:
            importance = "C"
        elif is_systemic_market_shock:
            importance = "S"
        elif (not is_foreign_non_fed) and any(k in text for k in S_LEVEL_MACRO_KEYWORDS):
            importance = "S"
        elif hint_importance == "S" and not is_foreign_non_fed:
            importance = "S"
        elif any(k in text for k in A_LEVEL_HARD_CATALYSTS):
            importance = "A"
        elif (
            any(k in text for k in A_LEVEL_INDUSTRY_TOPICS)
            and (any(v in text for v in A_LEVEL_CATALYST_VERBS) or max_move >= 3.0)
        ):
            importance = "A"
        elif hint_importance == "A" and not is_foreign_non_fed and len(content) >= 35:
            importance = "A"
        elif len(content) >= 55 or max_move >= 2.5 or any(k in text for k in ("异常波动", "夜盘", "期市")):
            importance = "B"
        else:
            importance = "C"

        # 2. 金融语义多空情绪打分
        if is_noise or is_diplomatic:
            # 盘面人气榜与纯政治/外交寒暄不具备实质多空消息面意义，严格定性为中性
            sentiment = "neutral"
            score = 0.0
        else:
            # 2.1 跨资产宏观反向指标校验（站在 A 股整体权益视角：国际原油 / 美债收益率 / 美元指数下跌 = 利好股市，上涨 = 利空股市）
            is_crude_macro = (
                any(k in text for k in _CRUDE_OIL_ANCHORS)
                and not any(s in text for s in _OIL_PRODUCER_STOCKS)
            )
            is_usd_yield_macro = any(k in text for k in _USD_YIELD_ANCHORS)
            if (is_crude_macro or is_usd_yield_macro) and not is_digest:
                macro_drop = max_bear_move > 0.0 or any(w in text for w in _MACRO_DROP_WORDS)
                macro_rise = max_bull_move > 0.0 or any(w in text for w in _MACRO_RISE_WORDS)
                if macro_drop and not macro_rise:
                    mag = 0.70 if max_bear_move >= 3.0 else (0.56 if max_bear_move >= 1.5 else 0.42)
                    score = round(mag, 2)
                    sentiment = "bullish"
                elif macro_rise and not macro_drop:
                    mag = 0.70 if max_bull_move >= 3.0 else (0.56 if max_bull_move >= 1.5 else 0.42)
                    score = round(-mag, 2)
                    sentiment = "bearish"
                else:
                    score = 0.0
                    sentiment = "neutral"
            else:
                sanitized = text
                reversal_delta = 0.0

                # 风险利差/违约/恐慌指标上升 = 明确利空（如“甲骨文 CDS 扩大至新高，上涨21基点”）
                if any(rm in sanitized for rm in _RISK_METRIC_WORDS) and any(
                    rw in sanitized for rw in _RISK_RISE_WORDS
                ):
                    reversal_delta -= 2.2
                    for rw in _RISK_RISE_WORDS:
                        sanitized = sanitized.replace(rw, " ")

                for phrase in BULLISH_REVERSAL_PHRASES:
                    if phrase in sanitized:
                        reversal_delta += 2.0
                        sanitized = sanitized.replace(phrase, " ")

                # 处理『准备金率/利率/LPR/印花税/关税/存量房贷...下调』跨词宽松利好表达
                if "下调" in sanitized and any(
                    ease_kw in sanitized
                    for ease_kw in ("准备金率", "准备率", "LPR", "存款利率", "贷款利率", "印花税", "关税", "首付比例")
                ):
                    reversal_delta += 2.0
                    sanitized = sanitized.replace("下调", " ")

                for phrase in BEARISH_REVERSAL_PHRASES:
                    if phrase in sanitized:
                        reversal_delta -= 2.2
                        sanitized = sanitized.replace(phrase, " ")

                # 量化价格涨跌冲击加权（修复“英伟达跌8.1%”“纳指跌2.5%”“稀土跌8%”判中性的严重漏判）
                if max_bear_move >= 5.0:
                    reversal_delta -= 2.5
                elif max_bear_move >= 2.0:
                    reversal_delta -= 1.5
                elif max_bear_move > 0.0:
                    reversal_delta -= 1.0

                if max_bull_move >= 5.0:
                    reversal_delta += 2.5
                elif max_bull_move >= 2.0:
                    reversal_delta += 1.5
                elif max_bull_move > 0.0:
                    reversal_delta += 1.0

                eval_target = title if is_digest else sanitized
                bull_hits = sum(1 for w in BULLISH_WORDS if w in eval_target)
                bear_hits = sum(1 for w in BEARISH_WORDS if w in eval_target)
                raw_score = (bull_hits - bear_hits + reversal_delta) * 0.28
                score = round(max(-1.0, min(1.0, raw_score)), 2)
                if score >= 0.22:
                    sentiment = "bullish"
                elif score <= -0.22:
                    sentiment = "bearish"
                else:
                    sentiment = "neutral"

        # 3. 实体关联（FIX-06）：先剥离渠道归属前缀，再执行平台同名证券消歧守卫
        clean_title = _strip_source_prefixes(title)
        clean_content = _strip_source_prefixes(content)
        entity_text = f"{clean_title} {clean_content}".strip()

        matched_symbols: list[str] = []
        matched_themes: list[str] = []
        for sym, name, theme in ACTIVE_UNIVERSE:
            code = sym.split(".")[0]
            has_code = bool(re.search(rf"(?<!\d){re.escape(code)}(?!\d)", entity_text))
            has_name = name in entity_text
            if (has_code or has_name) and _allow_platform_homonym_link(sym, entity_text, entity_text):
                if sym not in matched_symbols:
                    matched_symbols.append(sym)
                if theme and theme not in matched_themes:
                    matched_themes.append(theme)

        if sec_directory is not None:
            code_map, name_list = sec_directory
            for code_hit in _SIX_DIGIT_RE.findall(entity_text):
                if code_hit in code_map:
                    sym, ind = code_map[code_hit]
                    if sym not in matched_symbols:
                        matched_symbols.append(sym)
                    if ind and ind not in matched_themes:
                        matched_themes.append(ind)
            if len(matched_symbols) < 6:
                for sym, clean_name, ind in name_list:
                    if clean_name in entity_text and _allow_platform_homonym_link(
                        sym, entity_text, entity_text
                    ):
                        if sym not in matched_symbols:
                            matched_symbols.append(sym)
                        if ind and ind not in matched_themes:
                            matched_themes.append(ind)
                        if len(matched_symbols) >= 6:
                            break

        is_geo_military = any(w in entity_text for w in _GEO_MILITARY_WORDS)
        is_foreign_or_non_fin = any(w in entity_text for w in _FOREIGN_CB_OR_NON_FIN_WORDS)
        has_domestic_fin = any(w in entity_text for w in _DOMESTIC_FIN_ANCHORS)

        for theme, kws in THEME_KEYWORDS.items():
            if theme == "低空经济" and is_geo_military:
                continue
            if theme == "银行/大金融" and is_foreign_or_non_fin and not has_domestic_fin:
                continue
            if any(k in entity_text for k in kws) and theme not in matched_themes:
                matched_themes.append(theme)

        if matched_symbols and not matched_themes:
            code_map_ref = sec_directory[0] if sec_directory is not None else {}
            for sym in matched_symbols:
                fallback_theme = UNIVERSE_THEME_MAP.get(sym)
                if not fallback_theme:
                    c6 = sym.split(".")[0]
                    fallback_theme = code_map_ref.get(c6, ("", ""))[1]
                if fallback_theme and fallback_theme not in matched_themes:
                    matched_themes.append(fallback_theme)

        return importance, sentiment, score, matched_symbols[:6], matched_themes[:4]

    # =========================================================================
    # 四路实时免费资讯与官方公告拉取器
    # =========================================================================
    async def _fetch_cls_telegraph(self) -> list[dict[str, Any]]:
        """直连财联社 7×24 官方滚屏接口（SHA1+MD5 签名，毫秒级响应）。"""
        qs = "app=CailianpressWeb&category=&lastTime=&os=web&refresh_type=1&rn=25&sv=8.4.6"
        sign = hashlib.md5(hashlib.sha1(qs.encode()).hexdigest().encode()).hexdigest()
        url = f"https://www.cls.cn/v1/roll/get_roll_list?{qs}&sign={sign}"
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(url, timeout=httpx.Timeout(3.5, connect=1.8))
            resp.raise_for_status()
            payload = resp.json()
            roll = ((payload.get("data") or {}).get("roll_data")) or []
            out: list[dict[str, Any]] = []
            for row in roll[:25]:
                raw_content = str(row.get("content") or row.get("brief") or "").strip()
                if not raw_content:
                    continue
                title = str(row.get("title") or "").strip()
                if not title and raw_content.startswith("【") and "】" in raw_content:
                    end_i = raw_content.find("】")
                    title = raw_content[1:end_i].strip()
                ctime = row.get("ctime")
                pub_at = (
                    datetime.fromtimestamp(int(ctime), tz=CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
                    if ctime
                    else datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
                )
                cls_level = str(row.get("level") or "").upper()
                hint_imp = "S" if cls_level == "A" else ("A" if cls_level == "B" else None)
                out.append(
                    {
                        "source": "财联社电报",
                        "title": title,
                        "content": raw_content,
                        "published_at": pub_at,
                        "hint_importance": hint_imp,
                    }
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"财联社直连电报拉取跳过: {exc}")
            return []

    async def _fetch_jin10_flash(self) -> list[dict[str, Any]]:
        """直连金十数据 7×24 全球财经快讯流（覆盖宏观央行/汇率/大宗/外盘突发）。"""
        url = "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1"
        headers = {
            "x-app-id": "bVBF4FyRTn5NJF5n",
            "x-version": "1.0.0",
        }
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                url, headers=headers, timeout=httpx.Timeout(3.5, connect=1.8)
            )
            resp.raise_for_status()
            rows = (resp.json().get("data")) or []
            out: list[dict[str, Any]] = []
            for row in rows[:25]:
                d = row.get("data") or {}
                raw_html = str(d.get("content") or d.get("title") or "").strip()
                if not raw_html:
                    continue
                text = _HTML_TAG_RE.sub("", raw_html).strip()
                if not text or len(text) < 8:
                    continue
                title = str(d.get("title") or "").strip()
                if not title and "【" in text and "】" in text:
                    s_i = text.find("【")
                    e_i = text.find("】", s_i)
                    if e_i > s_i:
                        title = text[s_i + 1 : e_i].strip()
                pub_at = str(row.get("time") or datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"))
                important = int(row.get("important") or 0)
                out.append(
                    {
                        "source": "金十数据",
                        "title": title,
                        "content": text,
                        "published_at": pub_at,
                        "hint_importance": "A" if important >= 1 else None,
                    }
                )
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"金十数据快讯拉取跳过: {exc}")
            return []

    async def _fetch_official_announcements(self) -> list[dict[str, Any]]:
        """直连沪深北上市公司正式公告通道，仅精选增减持/回购/业绩/重组/问询/异常波动等高价值公告。"""
        url = "https://np-anotice-stock.eastmoney.com/api/security/ann"
        params = {
            "sr": "-1",
            "page_size": "50",
            "page_index": "1",
            "ann_type": "A",
            "client_source": "web",
            "f_node": "0",
            "s_node": "0",
        }
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Referer": "https://data.eastmoney.com/notices/",
        }
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(
                url, params=params, headers=headers, timeout=httpx.Timeout(4.0, connect=2.0)
            )
            resp.raise_for_status()
            rows = ((resp.json().get("data") or {}).get("list")) or []
            now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
            out: list[dict[str, Any]] = []
            seen_codes: dict[str, int] = {}
            for row in rows:
                raw_title = str(row.get("title") or "").strip()
                if not raw_title:
                    continue
                if any(skip in raw_title for skip in _ANN_ROUTINE_SKIP_KEYWORDS):
                    continue
                col_name = str(((row.get("columns") or [{}])[0]).get("column_name") or "").strip()
                check_text = f"{col_name} {raw_title}"
                if not any(kw in check_text for kw in _ANN_HIGH_VALUE_KEYWORDS):
                    continue

                codes_arr = row.get("codes") or []
                std_syms: list[str] = []
                lead_name = ""
                for c_obj in codes_arr[:4]:
                    sc = str(c_obj.get("stock_code") or "").strip()
                    sn = str(c_obj.get("short_name") or "").strip()
                    if sn and not lead_name:
                        lead_name = sn
                    # 跳过可转债代码(11/12开头)，优先挂载正股代码
                    if sc and not sc.startswith(("11", "12")):
                        try:
                            std = normalize_symbol(sc).standard
                            if std not in std_syms:
                                std_syms.append(std)
                        except ValueError:
                            pass
                # 同一只股票单次同步最多收录 2 条最核心公告，避免单公司刷屏
                lead_key = std_syms[0] if std_syms else raw_title[:8]
                if seen_codes.get(lead_key, 0) >= 2:
                    continue
                seen_codes[lead_key] = seen_codes.get(lead_key, 0) + 1

                # 发布时间优先取精确披露时间戳；若上游仅给日期（或 00:00:00），保留真实公告日期而非伪造当前时分秒
                disp_dt = str(row.get("display_time") or row.get("notice_date") or "").strip()
                if len(disp_dt) >= 19 and not disp_dt.endswith("00:00:00"):
                    pub_at = disp_dt[:19]
                elif len(disp_dt) >= 10:
                    pub_at = min(disp_dt[:10], now_str[:10])
                else:
                    pub_at = trading_calendar.effective_data_trading_day().isoformat()

                art_code = str(row.get("art_code") or "")
                prefix = f"[{col_name}] " if col_name and col_name != "其他" else ""
                content = f"{prefix}{raw_title}（来源：交易所正式披露公告，公告日 {str(row.get('notice_date') or '')[:10]}）"
                out.append(
                    {
                        "source": "上市公司公告",
                        "title": raw_title,
                        "content": content,
                        "published_at": pub_at,
                        "extra_symbols": std_syms,
                        "dedup_key": f"ann|{art_code or raw_title}",
                    }
                )
                if len(out) >= 16:
                    break
            return out
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"上市公司正式公告拉取跳过: {exc}")
            return []

    async def _fetch_fuyao_intelligence(self) -> list[dict[str, Any]]:
        """当已配置同花顺扶摇免费 Key 时，按小时汇总为 1 条精炼盘面热度速报（C级中性，杜绝人气榜刷屏）。"""
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured:
            return []

        now_dt = datetime.now(CN_TZ)
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        hour_bucket = now_dt.strftime("%Y%m%d%H")

        async def _safe_call(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
            try:
                return await self._fuyao_mcp.call_tool("a-share", tool_name, args, timeout=5.0)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"扶摇情报工具 {tool_name} 跳过: {exc}")
                return {}

        hot_res, sky_res = await asyncio.gather(
            _safe_call("get_a_share_special_data_hot_stock_list", {"limit": 6}),
            _safe_call("get_a_share_special_data_skyrocket_list", {"limit": 4}),
        )

        hot_items = ((hot_res.get("data") or {}).get("item")) or []
        sky_items = ((sky_res.get("data") or {}).get("item")) or []
        if not hot_items and not sky_items:
            return []

        hot_names = [str(x.get("name") or "") for x in hot_items[:5] if x.get("name")]
        sky_names = [str(x.get("name") or "") for x in sky_items[:4] if x.get("name")]
        extra_syms = [
            str(x.get("thscode"))
            for x in (hot_items[:4] + sky_items[:2])
            if x.get("thscode")
        ]
        parts: list[str] = []
        if hot_names:
            parts.append(f"热股前五：{'、'.join(hot_names)}")
        if sky_names:
            parts.append(f"飙升关注：{'、'.join(sky_names)}")

        return [
            {
                "source": "同花顺扶摇",
                "title": f"同花顺热股与飙升焦点（{now_dt.strftime('%H:00')}）：{'、'.join((hot_names or sky_names)[:4])}",
                "content": f"盘面人气观察（非实质消息面催化，仅供参考）：{'；'.join(parts)}。",
                "published_at": now_str,
                "hint_importance": "C",
                "extra_symbols": extra_syms,
                "dedup_key": f"fuyao_heat_hourly|{hour_bucket}",
            }
        ]

    async def _build_market_derived_dispatches(self) -> list[dict[str, Any]]:
        """当外部资讯源全部离线或限流时，基于实时指数与核心主线异动生成客观市场速报。"""
        now_dt = datetime.now(CN_TZ)
        if trading_calendar.is_market_live(now_dt):
            now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            eff_td = trading_calendar.effective_data_trading_day(now_dt).isoformat()
            now_str = f"{eff_td} 15:00:00"
        syms = ["000001.SH", "399006.SZ", "510300.SH"] + [s for s, _, _ in ACTIVE_UNIVERSE[:10]]
        try:
            quotes, _ = await self._router.fetch_spot_quotes(syms)
        except Exception:  # noqa: BLE001
            quotes = []

        qmap = {q.symbol: q for q in quotes}
        dispatches: list[dict[str, Any]] = []
        sh = qmap.get("000001.SH")
        cyb = qmap.get("399006.SZ")
        if sh and cyb:
            dispatches.append(
                {
                    "source": "AlphaPulse 盘面速报",
                    "title": f"指数观察：上证指数报 {sh.price:.2f}（{sh.pct_chg:+.2f}%），创业板指 {cyb.pct_chg:+.2f}%",
                    "content": f"截至最新行情切片，上证指数最新报 {sh.price:.2f} 点，涨跌幅 {sh.pct_chg:+.2f}%；创业板指报 {cyb.price:.2f} 点，涨跌幅 {cyb.pct_chg:+.2f}%。",
                    "published_at": now_str,
                }
            )
        movers = sorted(
            [q for q in quotes if q.symbol in UNIVERSE_THEME_MAP],
            key=lambda x: abs(x.pct_chg),
            reverse=True,
        )[:5]
        for q in movers:
            theme = UNIVERSE_THEME_MAP.get(q.symbol, "核心主线")
            verb = "拉升走强" if q.pct_chg >= 0 else "震荡回调"
            dispatches.append(
                {
                    "source": "AlphaPulse 异动快报",
                    "title": f"【{theme}】{q.name}({q.symbol.split('.')[0]}) {verb} {q.pct_chg:+.2f}%",
                    "content": f"{theme}板块代表标的 {q.name} 最新报 {q.price:.2f} 元，涨跌幅 {q.pct_chg:+.2f}%，成交额 {q.amount / 1e8:.2f} 亿元。",
                    "published_at": now_str,
                }
            )
        return dispatches
