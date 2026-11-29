"""Phase 3/4 三源消息面与舆情催化剂聚合引擎（FR-08）。

核心数据来源（全部 100% 零付费通道，并发拉取、自动哈希去重、互为冗余）：
1. **财联社 7×24 电报 (`财联社电报`)**：直连财联社官方公开滚屏接口（签名校验，<0.2s），获取 A 股政策/产业/公告电报；
2. **金十数据 7×24 快讯 (`金十数据`)**：直连金十公开快讯流（<0.2s），覆盖宏观央行、汇率、大宗商品与全球突发事件；
3. **同花顺·扶摇情报 (`同花顺扶摇`)**：当用户配置扶摇免费 API Key 后，通过扶摇 MCP 实时聚合热股异动、飙升榜与涨停板催化剂；
4. **离线兜底**：若上述网络源均不可达，自动基于实时盘面异动生成结构化快讯。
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

from app.core.calendar import CN_TZ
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

# 中文金融双重否定与反转语境窗口（OPT-22 & DATA-FIX-08：防止「承诺不减持」「下调准备金率」误判利空、「终止重组」误判利好）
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
)

# DATA-FIX-08：地缘军事冲突屏蔽词（阻断海外战争无人机误贴 A 股民用 #低空经济）
_GEO_MILITARY_WORDS = (
    "胡塞", "拦截", "导弹", "空袭", "俄乌", "加沙", "以色列", "沙特", "武装", "袭击", "战机", "军演",
)
# DATA-FIX-08：海外央行与非金融监管词（避免印度/土耳其央行或网信办误贴 A 股 #银行/大金融）
_FOREIGN_CB_OR_NON_FIN_WORDS = (
    "印度央行", "印度储备银行", "土耳其央行", "菲律宾央行", "日本央行", "欧洲央行",
    "英国央行", "加拿大央行", "澳洲联储", "韩国央行", "网信办", "三人行",
)
_DOMESTIC_FIN_ANCHORS = (
    "人民银行", "中国央行", "金融监管总局", "社融", "LPR", "国有大行", "A股", "沪深", "证监会", "银保", "国内银行",
)
_CN_CLEAN_RE = re.compile(r"[^\u4e00-\u9fff0-9a-zA-Z]")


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

# S/A/B 级宏观与政策催化关键词词典
S_LEVEL_KEYWORDS = (
    "央行", "降准", "降息", "政治局", "国务院", "证监会", "平准", "中央汇金",
    "美联储", "加息", "关税", "财政部", "特别国债", "印花税", "LPR", "重磅",
    "社融", "CPI", "非农", "GDP",
)
A_LEVEL_KEYWORDS = (
    "人工智能", "半导体", "芯片", "算力", "人形机器人", "低空经济", "固态电池",
    "光模块", "CPO", "华为", "英伟达", "回购", "增持", "业绩预增", "中标",
    "并购重组", "ETF", "国家队", "两融", "涨停", "突破", "热股", "飙升",
)
BULLISH_WORDS = (
    "利好", "增持", "回购", "预增", "突破", "降准", "降息", "超预期", "大涨",
    "上涨", "走高", "收涨", "普涨", "回暖", "攀升", "反弹", "新高", "满载", "扩容", "降低成本",
    "净流入", "创新高", "中标", "加速", "支持", "鼓励", "提升", "景气", "上调",
    "走强", "拉升", "领涨", "翻红", "放量上攻", "涨停", "飙升", "热股",
)
BEARISH_WORDS = (
    "利空", "减持", "预亏", "下滑", "问询函", "立案", "处罚", "下调", "暴跌",
    "退市", "违约", "限制", "制裁", "净流出", "承压", "警惕", "风险提示",
    "回调", "走弱", "下挫", "翻绿", "跳水", "跌停",
)
THEME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "半导体/芯片": ("半导体", "芯片", "晶圆", "光刻机", "封装", "存储", "中芯", "华创"),
    "AI算力/芯片": ("算力", "英伟达", "GPU", "服务器", "大模型", "AI", "人工智能", "寒武纪", "曙光"),
    "CPO/光模块": ("光模块", "CPO", "800G", "1.6T", "旭创", "新易盛"),
    "人形机器人": ("机器人", "人形", "减速器", "丝杠", "具身智能", "三花"),
    "低空经济": ("低空经济", "eVTOL", "飞行汽车", "民用无人机", "通航"),
    "固态电池/锂电": ("固态电池", "锂电", "新能源车", "宁德", "储能"),
    "银行/大金融": ("银行", "证券", "券商", "保险", "降准", "降息", "央行", "并购"),
    "白酒/酿酒": ("白酒", "茅台", "五粮液", "泸州老窖", "汾酒", "古井", "酒企"),
    "大消费/零售": ("促消费", "社零", "内需", "免税", "家电", "以旧换新", "商超", "百货"),
    "有色金属/黄金": ("黄金", "铜", "有色", "稀土", "大宗商品", "美联储", "原油"),
    "高股息/红利": ("高股息", "红利", "分红", "电力", "航运", "央企", "国企"),
}


class NewsCatalystEngine:
    """消息面与舆情催化剂三源聚合引擎（财联社 + 金十数据 + 同花顺扶摇）。"""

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

    async def get_news_feed(
        self,
        importance: str = "ALL",
        sentiment: str = "ALL",
        source_filter: str = "ALL",
        keyword: str = "",
        symbol: str = "",
        limit: int = 50,
        force_refresh: bool = False,
        local_only: bool = False,
    ) -> dict[str, Any]:
        """获取经过三源聚合、哈希去重、分级与情绪打分后的消息面列表。"""
        if not local_only:
            if force_refresh:
                await self.sync_latest_news()
            elif (await self._cache.get("phase3:news_synced")) is None:
                async with self._db.session() as check_sess:
                    has_any = await check_sess.scalar(select(NewsArticle.id).limit(1))
                if has_any is None:
                    await self.sync_latest_news()
                else:
                    # 库内已有历史快讯时后台静默同步，不阻塞前端页面或 K 线读取
                    await self._cache.set("phase3:news_synced", True, ttl_seconds=90.0)
                    asyncio.create_task(self._safe_bg_sync())

        std_sym = ""
        if symbol.strip():
            try:
                std_sym = normalize_symbol(symbol.strip()).standard
            except ValueError:
                std_sym = symbol.strip().upper()

        async with self._db.session() as sess:
            stmt = select(NewsArticle).order_by(desc(NewsArticle.published_at), desc(NewsArticle.id)).limit(260)
            rows = (await sess.execute(stmt)).scalars().all()

        kw = keyword.strip().lower()
        filtered: list[dict[str, Any]] = []
        dedup_entries: list[tuple[datetime | None, set[str], dict[str, Any], list[str]]] = []
        source_counts: dict[str, int] = {}
        stats = {"total": 0, "S": 0, "A": 0, "bullish": 0, "bearish": 0, "neutral": 0}

        for r in rows:
            source_counts[r.source] = source_counts.get(r.source, 0) + 1
            # 动态应用最新 NLP 语义消歧规则，自动纠偏历史库中旧版误标记录（零删库成本）
            imp_eval, sent_eval, score_eval, _, themes_eval = self.classify_article(
                r.title, r.content
            )
            if imp_eval == "S":
                stats["S"] += 1
            elif imp_eval == "A":
                stats["A"] += 1
            if sent_eval in stats:
                stats[sent_eval] += 1

            if importance != "ALL" and imp_eval != importance:
                continue
            if sentiment != "ALL" and sent_eval != sentiment:
                continue
            if source_filter != "ALL" and r.source != source_filter:
                continue

            syms = json.loads(r.symbols_json or "[]")
            themes = themes_eval[:4]

            if std_sym and std_sym not in syms:
                continue
            if kw and kw not in r.title.lower() and kw not in r.content.lower() and not any(
                kw in t.lower() for t in themes
            ):
                continue

            # DATA-FIX-08：2 小时窗口内跨源中文 3-gram 语义去重与共振来源合并
            pub_dt = _parse_pub_dt(r.published_at)
            clean_title = _CN_CLEAN_RE.sub("", _strip_source_prefixes(r.title).lower())
            grams = _chinese_trigrams(f"{_strip_source_prefixes(r.title)} {_strip_source_prefixes(r.content[:140])}")
            merged = False
            for prev_dt, prev_grams, prev_item, prev_sources in dedup_entries:
                if pub_dt is not None and prev_dt is not None:
                    if abs((prev_dt - pub_dt).total_seconds()) > 7200.0:
                        continue
                prev_clean_title = _CN_CLEAN_RE.sub("", _strip_source_prefixes(prev_item["title"]).lower())
                title_overlap = (
                    len(clean_title) >= 8
                    and len(prev_clean_title) >= 8
                    and (clean_title in prev_clean_title or prev_clean_title in clean_title)
                )
                sim_thresh = 0.50 if r.source not in prev_sources else 0.68
                if title_overlap or _jaccard_sim(grams, prev_grams) >= sim_thresh:
                    if r.source not in prev_sources:
                        prev_sources.append(r.source)
                        prev_item["source"] = " · ".join(prev_sources) + " 共振"
                    merged = True
                    break
            if merged:
                continue

            item_dict = {
                "id": r.id,
                "source": r.source,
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
            filtered.append(item_dict)
            if len(filtered) >= limit:
                break
        stats["total"] = len(rows)

        return {
            "stats": stats,
            "source_counts": source_counts,
            "available_sources": ["ALL", "财联社电报", "金十数据", "同花顺扶摇"],
            "items": filtered,
            "updated_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def sync_latest_news(self) -> int:
        """并发拉取财联社、金十数据与同花顺扶摇三路资讯流并去重落库。"""
        cls_items, jin10_items, fuyao_items = await asyncio.gather(
            self._fetch_cls_telegraph(),
            self._fetch_jin10_flash(),
            self._fetch_fuyao_intelligence(),
        )
        raw_items = cls_items + jin10_items + fuyao_items
        if not raw_items:
            raw_items = await self._build_market_derived_dispatches()

        sec_directory = await self._load_full_security_index()

        inserted = 0
        async with self._db.session() as sess:
            for item in raw_items:
                title = str(item.get("title") or "").strip()
                content = str(item.get("content") or title).strip()
                if not content:
                    continue
                if not title:
                    title = content[:46] + ("..." if len(content) > 46 else "")

                c_hash = hashlib.sha1(f"{item.get('source','')}|{title}|{content[:120]}".encode()).hexdigest()[:32]
                exists = await sess.scalar(
                    select(NewsArticle.id).where(NewsArticle.content_hash == c_hash)
                )
                if exists is not None:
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
        """对单条快讯执行重要度分级（S/A/B/C）、语义否定修正情感打分与全市场个股/题材实体抽取。"""
        text = f"{title} {content}"

        # 1. 重要度评级（兼顾上游官方级别与宏观关键词升级）
        if any(k in text for k in S_LEVEL_KEYWORDS):
            importance = "S"
        elif hint_importance == "S":
            importance = "S"
        elif hint_importance == "A" or any(k in text for k in A_LEVEL_KEYWORDS):
            importance = "A"
        elif len(content) >= 75:
            importance = "B"
        else:
            importance = "C"

        # 2. 多空情感打分（OPT-22：引入中文金融否定、降准/降息/降税跨词下调与盘前摘要标题优先修正）
        sanitized = text
        reversal_delta = 0
        for phrase in BULLISH_REVERSAL_PHRASES:
            if phrase in sanitized:
                reversal_delta += 2
                sanitized = sanitized.replace(phrase, " ")
        # 处理『准备金率/利率/LPR/印花税/关税/存量房贷...下调』跨词宽松利好表达，防止『下调』误判利空
        if "下调" in sanitized and any(
            ease_kw in sanitized
            for ease_kw in ("准备金率", "准备率", "LPR", "存款利率", "贷款利率", "印花税", "关税", "首付比例")
        ):
            reversal_delta += 2
            sanitized = sanitized.replace("下调", " ")

        for phrase in BEARISH_REVERSAL_PHRASES:
            if phrase in sanitized:
                reversal_delta -= 2
                sanitized = sanitized.replace(phrase, " ")

        is_digest = any(d_kw in title for d_kw in ("要闻一览", "早报", "晚报", "盘前要闻", "环球市场", "汇总"))
        eval_target = title if is_digest else sanitized
        bull_hits = sum(1 for w in BULLISH_WORDS if w in eval_target)
        bear_hits = sum(1 for w in BEARISH_WORDS if w in eval_target)
        raw_score = (bull_hits - bear_hits + reversal_delta) * 0.28
        score = round(max(-1.0, min(1.0, raw_score)), 2)
        if score >= 0.2:
            sentiment = "bullish"
        elif score <= -0.2:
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
            # DATA-FIX-08：海外军事冲突不映射民用 #低空经济；海外央行/非金融通告不泛化挂载 #银行/大金融
            if theme == "低空经济" and is_geo_military:
                continue
            if theme == "银行/大金融" and is_foreign_or_non_fin and not has_domestic_fin:
                continue
            if any(k in entity_text for k in kws) and theme not in matched_themes:
                matched_themes.append(theme)

        # 题材反向补全：若已命中个股但关键词未直接命中 themes，则由个股行业/核心映射反向补全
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
    # 三路实时免费资讯源拉取器
    # =========================================================================
    async def _fetch_cls_telegraph(self) -> list[dict[str, Any]]:
        """直连财联社 7×24 官方滚屏接口（SHA1+MD5 签名，毫秒级响应）。"""
        qs = "app=CailianpressWeb&category=&lastTime=&os=web&refresh_type=1&rn=20&sv=8.4.6"
        sign = hashlib.md5(hashlib.sha1(qs.encode()).hexdigest().encode()).hexdigest()
        url = f"https://www.cls.cn/v1/roll/get_roll_list?{qs}&sign={sign}"
        try:
            client = shared_http_pool.get_client()
            resp = await client.get(url, timeout=httpx.Timeout(3.5, connect=1.8))
            resp.raise_for_status()
            payload = resp.json()
            roll = ((payload.get("data") or {}).get("roll_data")) or []
            out: list[dict[str, Any]] = []
            for row in roll[:20]:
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
        """直连金十数据 7×24 全球财经快讯流（覆盖宏观央行/汇率/大宗/A股突发）。"""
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
            for row in rows[:22]:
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

    async def _fetch_fuyao_intelligence(self) -> list[dict[str, Any]]:
        """当已配置同花顺扶摇免费 Key 时，通过扶摇 MCP 实时聚合热股异动与盘面飙升情报。"""
        if self._fuyao_mcp is None or not self._fuyao_mcp.is_configured:
            return []

        now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        out: list[dict[str, Any]] = []

        async def _safe_call(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
            try:
                return await self._fuyao_mcp.call_tool("a-share", tool_name, args, timeout=5.0)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"扶摇情报工具 {tool_name} 跳过: {exc}")
                return {}

        hot_res, sky_res, zt_res = await asyncio.gather(
            _safe_call("get_a_share_special_data_hot_stock_list", {"limit": 8}),
            _safe_call("get_a_share_special_data_skyrocket_list", {"limit": 6}),
            _safe_call("get_a_share_special_data_limit_up_pool", {"limit": 6}),
        )

        # 1. 同花顺热股异动榜
        hot_items = ((hot_res.get("data") or {}).get("item")) or []
        if hot_items:
            top_names = [f"{x.get('name')}({x.get('thscode')})" for x in hot_items[:5] if x.get("name")]
            extra_syms = [str(x.get("thscode")) for x in hot_items[:5] if x.get("thscode")]
            out.append(
                {
                    "source": "同花顺扶摇",
                    "title": f"同花顺热股榜前五：{'、'.join(x.get('name', '') for x in hot_items[:5])}",
                    "content": (
                        f"同花顺扶摇实时人气监测：当前市场关注度居前标的为 {'、'.join(top_names)}，"
                        f"榜首 {hot_items[0].get('name')} 热度达 {hot_items[0].get('heat', '—')}，"
                        f"反映短线活跃资金核心聚焦方向。"
                    ),
                    "published_at": now_str,
                    "hint_importance": "A",
                    "extra_symbols": extra_syms,
                }
            )

        # 2. 同花顺飙升榜快报
        sky_items = ((sky_res.get("data") or {}).get("item")) or []
        for item in sky_items[:4]:
            name = str(item.get("name") or "").strip()
            code = str(item.get("thscode") or "").strip()
            if not name:
                continue
            rank_chg = item.get("rank_change") or item.get("heat_change") or ""
            reason = str(item.get("reason") or item.get("concept") or "人气急速飙升引发资金关注")
            out.append(
                {
                    "source": "同花顺扶摇",
                    "title": f"【扶摇飙升异动】{name}({code}) 人气快速攀升",
                    "content": f"同花顺扶摇飙升监测：{name}({code}) 排名变动 {rank_chg}，催化焦点：{reason}。",
                    "published_at": now_str,
                    "hint_importance": "A",
                    "extra_symbols": [code] if code else [],
                }
            )

        # 3. 同花顺涨停池首板/高标速递
        zt_items = ((zt_res.get("data") or {}).get("item")) or []
        if zt_items:
            zt_names = [
                f"{x.get('name')}({x.get('continuous_limit_up_days') or x.get('days') or 1}板)"
                for x in zt_items[:5]
                if x.get("name")
            ]
            zt_syms = [str(x.get("thscode")) for x in zt_items[:5] if x.get("thscode")]
            if zt_names:
                out.append(
                    {
                        "source": "同花顺扶摇",
                        "title": f"同花顺涨停池焦点：{'、'.join(zt_names[:4])}",
                        "content": f"同花顺扶摇涨停生态实时快照：前排封板标的包括 {'、'.join(zt_names)}，可结合连板天梯页面观察主线晋级强度。",
                        "published_at": now_str,
                        "hint_importance": "A",
                        "extra_symbols": zt_syms,
                    }
                )

        return out

    async def _build_market_derived_dispatches(self) -> list[dict[str, Any]]:
        """当三路外部资讯源全部离线或限流时，基于实时指数与核心主线异动生成客观市场快讯。"""
        now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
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
