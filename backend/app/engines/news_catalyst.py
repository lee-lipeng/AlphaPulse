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

from app.core.calendar import CN_TZ
from app.core.http import shared_http_pool
from app.core.policy_bindings import typed_policy
from app.core.policy_models import NewsScoringPolicy
from app.core.symbol import normalize_symbol
from app.engines.short_term import ACTIVE_UNIVERSE, UNIVERSE_THEME_MAP
from app.mcp.fuyao_client import FuyaoMcpClient
from app.operations.scope import observing
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.models import NewsArticle, Security

from .news_catalyst_common import _ANN_HIGH_VALUE_KEYWORDS as _ANN_HIGH_VALUE_KEYWORDS
from .news_catalyst_common import _ANN_ROUTINE_SKIP_KEYWORDS as _ANN_ROUTINE_SKIP_KEYWORDS
from .news_catalyst_common import _BEAR_MOVE_RE as _BEAR_MOVE_RE
from .news_catalyst_common import _BENCHMARK_INDEX_ANCHORS as _BENCHMARK_INDEX_ANCHORS
from .news_catalyst_common import _BENCHMARK_MEGA_ANCHORS as _BENCHMARK_MEGA_ANCHORS
from .news_catalyst_common import _BULL_MOVE_RE as _BULL_MOVE_RE
from .news_catalyst_common import _CN_CLEAN_RE as _CN_CLEAN_RE
from .news_catalyst_common import _COMPANY_SUBJECT_SUFFIXES as _COMPANY_SUBJECT_SUFFIXES
from .news_catalyst_common import _CRUDE_OIL_ANCHORS as _CRUDE_OIL_ANCHORS
from .news_catalyst_common import _DIGEST_MARKERS as _DIGEST_MARKERS
from .news_catalyst_common import _DIPLOMATIC_CHATTER_WORDS as _DIPLOMATIC_CHATTER_WORDS
from .news_catalyst_common import _DOMESTIC_FIN_ANCHORS as _DOMESTIC_FIN_ANCHORS
from .news_catalyst_common import _ECONOMIC_CONFLICT_ANCHORS as _ECONOMIC_CONFLICT_ANCHORS
from .news_catalyst_common import _FOREIGN_CB_OR_NON_FIN_WORDS as _FOREIGN_CB_OR_NON_FIN_WORDS
from .news_catalyst_common import _GEO_MILITARY_WORDS as _GEO_MILITARY_WORDS
from .news_catalyst_common import _HTML_TAG_RE as _HTML_TAG_RE
from .news_catalyst_common import _MACRO_DROP_WORDS as _MACRO_DROP_WORDS
from .news_catalyst_common import _MACRO_RISE_WORDS as _MACRO_RISE_WORDS
from .news_catalyst_common import _OIL_PRODUCER_STOCKS as _OIL_PRODUCER_STOCKS
from .news_catalyst_common import _OVERSEAS_MARKERS as _OVERSEAS_MARKERS
from .news_catalyst_common import _PLATFORM_HOMONYM_STOCKS as _PLATFORM_HOMONYM_STOCKS
from .news_catalyst_common import _POPULARITY_NOISE_MARKERS as _POPULARITY_NOISE_MARKERS
from .news_catalyst_common import _RISK_METRIC_WORDS as _RISK_METRIC_WORDS
from .news_catalyst_common import _RISK_RISE_WORDS as _RISK_RISE_WORDS
from .news_catalyst_common import _SIX_DIGIT_RE as _SIX_DIGIT_RE
from .news_catalyst_common import _SOURCE_BRACKET_PREFIX_RE as _SOURCE_BRACKET_PREFIX_RE
from .news_catalyst_common import _SOURCE_INLINE_PREFIX_RE as _SOURCE_INLINE_PREFIX_RE
from .news_catalyst_common import _USD_YIELD_ANCHORS as _USD_YIELD_ANCHORS
from .news_catalyst_common import A_LEVEL_CATALYST_VERBS as A_LEVEL_CATALYST_VERBS
from .news_catalyst_common import A_LEVEL_HARD_CATALYSTS as A_LEVEL_HARD_CATALYSTS
from .news_catalyst_common import A_LEVEL_INDUSTRY_TOPICS as A_LEVEL_INDUSTRY_TOPICS
from .news_catalyst_common import BEARISH_REVERSAL_PHRASES as BEARISH_REVERSAL_PHRASES
from .news_catalyst_common import BEARISH_WORDS as BEARISH_WORDS
from .news_catalyst_common import BULLISH_REVERSAL_PHRASES as BULLISH_REVERSAL_PHRASES
from .news_catalyst_common import BULLISH_WORDS as BULLISH_WORDS
from .news_catalyst_common import S_LEVEL_MACRO_KEYWORDS as S_LEVEL_MACRO_KEYWORDS
from .news_catalyst_common import THEME_KEYWORDS as THEME_KEYWORDS
from .news_catalyst_common import _allow_platform_homonym_link as _allow_platform_homonym_link
from .news_catalyst_common import _chinese_trigrams as _chinese_trigrams
from .news_catalyst_common import _jaccard_sim as _jaccard_sim
from .news_catalyst_common import _parse_pub_dt as _parse_pub_dt
from .news_catalyst_common import _strip_source_prefixes as _strip_source_prefixes
from .news_catalyst_common import classify_news_category as classify_news_category
from .news_catalyst_common import derive_market_impact_hint as derive_market_impact_hint
from .news_catalyst_common import is_popularity_noise as is_popularity_noise
from .news_catalyst_feeds import NewsCatalystEngineFeedsMixin


class NewsCatalystEngine(
    NewsCatalystEngineFeedsMixin,
):
    """消息面、上市公司正式公告与舆情催化剂四源聚合引擎（财联社 + 金十 + 上市公司公告 + 扶摇热度）。"""

    def __init__(
        self,
        router: DataRouter,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        fuyao_mcp: FuyaoMcpClient | None = None,
        policy_registry: Any = None,
    ) -> None:
        self._router = router
        self._db = db
        self._cache = cache
        self._policy = policy_registry
        self._fuyao_mcp = fuyao_mcp
        self._sync_lock = asyncio.Lock()
        # 扶摇 7x24 快讯各栏目最新已知增量游标：tag_id -> (seq, create_time_ms)
        self._fuyao_flash_cursors: dict[int, tuple[str, int]] = {}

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
        if not local_only and not observing.get():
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
                    self._cache.refresh_in_background("phase3:news_refresh", self.sync_latest_news)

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

        policy = self._policy.get_policy("news.catalyst_scoring") if self._policy else None
        for r in rows:
            imp_eval, sent_eval, score_eval, _, themes_eval = self.classify_article(
                r.title, r.content, policy=policy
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
        known_sources = (
            "财联社电报",
            "金十数据",
            "上市公司公告",
            "同花顺快讯",
            "同花顺专题",
            "同花顺异动解读",
            "同花顺扶摇",
        )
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
            "available_sources": [
                "ALL",
                "财联社电报",
                "金十数据",
                "上市公司公告",
                "同花顺快讯",
                "同花顺专题",
                "同花顺异动解读",
                "同花顺扶摇",
            ],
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

            observations = []
            policy = self._policy.get_policy("news.catalyst_scoring") if self._policy else None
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
                        features = {}
                        importance, sentiment, score, symbols, themes = self.classify_article(

                            title,
                            content,
                            hint_importance=item.get("hint_importance"),
                            sec_directory=sec_directory, policy=policy, features=features,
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
                        if features:
                            observations.extend((sym, c_hash, features) for sym in symbols[:6])
                        inserted += 1

            from app.engines.evolution.ledger import observe
            await observe(self._policy, "news.catalyst_scoring", observations)
            await self._cache.set("phase3:news_synced", True, ttl_seconds=90.0)
            return inserted

    async def _load_full_security_index(self) -> tuple[dict[str, tuple[str, str]], list[tuple[str, str, str]]]:
        """加载并缓存全市场 5300+ A 股代码映射与名称列表，实现全量个股电报实体精准链接（OPT-22）。"""
        cached = await self._cache.get("news:sec_entity_index")
        if cached is not None:
            return cached

        code_map: dict[str, tuple[str, str]] = {}
        name_list: list[tuple[str, str, str]] = []
        try:
            async with self._db.read_session() as sess:
                rows = (
                    await sess.execute(select(Security).where(Security.current_filter(), Security.is_index.is_(False)))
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
        *, policy: Any = None, features: dict[str, Any] | None = None,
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
        importance = _grade_importance(
            content,
            text,
            hint_importance,
            is_digest,
            is_diplomatic,
            is_foreign_non_fed,
            is_noise,
            is_systemic_market_shock,
            max_move,
        )

        # 2. 金融语义多空情绪打分
        policy_cfg = typed_policy(policy, NewsScoringPolicy)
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
                if features is not None and score:
                    features["score"] = score
                if score >= policy_cfg.positive_min:
                    sentiment = "bullish"
                elif score <= -policy_cfg.negative_min:
                    sentiment = "bearish"
                else:
                    sentiment = "neutral"

        # 3. 实体关联（FIX-06）：先剥离渠道归属前缀，再执行平台同名证券消歧守卫
        clean_title = _strip_source_prefixes(title)
        clean_content = _strip_source_prefixes(content)
        entity_text = f"{clean_title} {clean_content}".strip()

        matched_symbols: list[str] = []
        matched_themes: list[str] = []
        _match_article_entities(entity_text, sec_directory, matched_symbols, matched_themes)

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


def _grade_importance(
    content: str,
    text,
    hint_importance: str | None,
    is_digest,
    is_diplomatic,
    is_foreign_non_fed,
    is_noise,
    is_systemic_market_shock,
    max_move,
):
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
    elif any(k in text for k in A_LEVEL_INDUSTRY_TOPICS) and (
        any(v in text for v in A_LEVEL_CATALYST_VERBS) or max_move >= 3.0
    ):
        importance = "A"
    elif hint_importance == "A" and not is_foreign_non_fed and len(content) >= 35:
        importance = "A"
    elif (
        len(content) >= 55
        or max_move >= 2.5
        or any(k in text for k in ("异常波动", "夜盘", "期市"))
    ):
        importance = "B"
    else:
        importance = "C"
    return importance


def _match_article_entities(
    entity_text,
    sec_directory: tuple[dict[str, tuple[str, str]], list[tuple[str, str, str]]] | None,
    matched_symbols: list[str],
    matched_themes: list[str],
) -> None:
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
