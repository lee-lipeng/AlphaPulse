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

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    MarketBoard,
    get_limit_pct,
    normalize_symbol,
    normalize_theme_name,
)
from app.engines.sector_linkage import SectorLinkageEngine, _bar_field, _extract_hhmm
from app.engines.universe import MarketUniverseEngine, is_noise_concept
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    CorporateAnnouncement,
    LhbBranchLabel,
    LhbBranchStat,
    LhbSeatDetail,
    LimitUpDailyRecord,
)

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


class SentimentReplayEngine:
    """盘后分时复盘、动态龙虎榜席位画像、股性基因、压异动雷达与六维核心观察池引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        universe_engine: MarketUniverseEngine,
        sector_linkage_engine: SectorLinkageEngine,
        short_term_engine: Any = None,
        news_engine: Any = None,
        risk_engine: Any = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._universe = universe_engine
        self._linkage = sector_linkage_engine
        self._short_term = short_term_engine
        self._news = news_engine
        self._risk = risk_engine

    # =========================================================================
    # 1. 动态营业部统计库 & 可在线编辑标签库管理（告别硬编码）
    # =========================================================================
    async def _ensure_seed_labels(self) -> list[dict[str, Any]]:
        """确保可编辑标签库存在初始参考条目，并始终返回数据库最新列表。"""
        cached = await self._cache.get("replay:branch_labels")
        if cached is not None:
            return cached

        async with self._db.session() as sess:
            rows = (await sess.execute(select(LhbBranchLabel).order_by(LhbBranchLabel.id.asc()))).scalars().all()
            if not rows:
                now_utc = datetime.now(UTC)
                for kw, cat, lbl, note in _INITIAL_EDITABLE_SEAT_SEEDS:
                    sess.add(
                        LhbBranchLabel(
                            branch_keyword=kw,
                            seat_category=cat,
                            seat_label=lbl,
                            note=note,
                            source="seed",
                            updated_at=now_utc,
                        )
                    )
                await sess.flush()
                rows = (await sess.execute(select(LhbBranchLabel).order_by(LhbBranchLabel.id.asc()))).scalars().all()

        out = [
            {
                "id": r.id,
                "branch_keyword": r.branch_keyword,
                "seat_category": r.seat_category,
                "seat_label": r.seat_label,
                "note": r.note,
                "source": r.source,
                "updated_at": r.updated_at.isoformat() if r.updated_at else "",
            }
            for r in rows
        ]
        await self._cache.set("replay:branch_labels", out, ttl_seconds=300.0)
        return out

    async def list_branch_labels(self) -> list[dict[str, Any]]:
        return await self._ensure_seed_labels()

    async def upsert_branch_label(
        self,
        *,
        branch_keyword: str,
        seat_category: str,
        seat_label: str,
        note: str = "",
    ) -> dict[str, Any]:
        """用户在线新增或修改任意新晋游资/量化营业部标签，实时生效并刷新画像缓存。"""
        kw = branch_keyword.strip()
        lbl = seat_label.strip() or kw
        valid_cats = {"locked_hot_money", "pioneer_hot_money", "quant_hf", "lhasa_retail", "institution", "normal_branch"}
        cat = seat_category.strip() if seat_category.strip() in valid_cats else "locked_hot_money"
        if not kw:
            raise ValueError("营业部关键词不能为空")

        now_utc = datetime.now(UTC)
        async with self._db.session() as sess:
            existing = await sess.scalar(
                select(LhbBranchLabel).where(LhbBranchLabel.branch_keyword == kw)
            )
            if existing is None:
                existing = LhbBranchLabel(
                    branch_keyword=kw,
                    seat_category=cat,
                    seat_label=lbl,
                    note=note.strip(),
                    source="user",
                    updated_at=now_utc,
                )
                sess.add(existing)
                await sess.flush()
            else:
                existing.seat_category = cat
                existing.seat_label = lbl
                existing.note = note.strip()
                existing.source = "user"
                existing.updated_at = now_utc
            res = {
                "id": existing.id,
                "branch_keyword": existing.branch_keyword,
                "seat_category": existing.seat_category,
                "seat_label": existing.seat_label,
                "note": existing.note,
                "source": existing.source,
            }

        await self._cache.delete("replay:branch_labels")
        await self._cache.invalidate_prefix("replay:lhb_profiles:")
        await self._cache.invalidate_prefix("replay:post_market:")
        return res

    async def delete_branch_label(self, label_id: int) -> bool:
        async with self._db.session() as sess:
            row = await sess.get(LhbBranchLabel, label_id)
            if row is None:
                return False
            await sess.delete(row)
        await self._cache.delete("replay:branch_labels")
        await self._cache.invalidate_prefix("replay:lhb_profiles:")
        await self._cache.invalidate_prefix("replay:post_market:")
        return True

    async def sync_active_branch_stats(self, period: str = "近一月", limit: int = 300) -> dict[str, Any]:
        """同步东财近一月/近三月活跃营业部真实胜率与上榜统计至 SQLite `lhb_branch_stats`。"""
        em = self._router.get_provider("eastmoney")
        rows: list[dict[str, Any]] = []
        if em is not None and hasattr(em, "fetch_active_branch_stats_fast"):
            try:
                rows = await em.fetch_active_branch_stats_fast(period=period, limit=limit)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取东财活跃营业部统计失败: {exc}")

        if not rows:
            return {"synced": 0, "period": period, "source": "unavailable"}

        now_utc = datetime.now(UTC)
        labels = await self._ensure_seed_labels()
        async with self._db.session() as sess:
            for r in rows:
                bname = r["branch_name"]
                _, style_lbl, _ = classify_lhb_branch(
                    bname, branch_stat=r, custom_labels=labels
                )
                existing = await sess.get(LhbBranchStat, bname)
                if existing is None:
                    sess.add(
                        LhbBranchStat(
                            branch_name=bname,
                            stat_period=period,
                            buy_count=int(r.get("buy_count") or 0),
                            sell_count=int(r.get("sell_count") or 0),
                            total_buy_yi=float(r.get("total_buy_yi") or 0.0),
                            total_sell_yi=float(r.get("total_sell_yi") or 0.0),
                            avg_buy_wan=float(r.get("avg_buy_wan") or 0.0),
                            win_rate_1d=r.get("win_rate_1d"),
                            win_rate_3d=r.get("win_rate_3d"),
                            avg_ret_3d=r.get("avg_ret_3d"),
                            style_inferred=style_lbl[:48],
                            source=str(r.get("source") or "eastmoney"),
                            updated_at=now_utc,
                        )
                    )
                else:
                    existing.stat_period = period
                    existing.buy_count = int(r.get("buy_count") or 0)
                    existing.sell_count = int(r.get("sell_count") or 0)
                    existing.total_buy_yi = float(r.get("total_buy_yi") or 0.0)
                    existing.total_sell_yi = float(r.get("total_sell_yi") or 0.0)
                    existing.avg_buy_wan = float(r.get("avg_buy_wan") or 0.0)
                    existing.win_rate_1d = r.get("win_rate_1d")
                    existing.win_rate_3d = r.get("win_rate_3d")
                    existing.avg_ret_3d = r.get("avg_ret_3d")
                    existing.style_inferred = style_lbl[:48]
                    existing.source = str(r.get("source") or "eastmoney")
                    existing.updated_at = now_utc

        await self._cache.delete("replay:branch_stats_map")
        await self._cache.invalidate_prefix("replay:lhb_profiles:")
        return {"synced": len(rows), "period": period, "source": rows[0].get("source", "eastmoney")}

    async def _load_branch_stats_map(self, *, auto_sync_if_empty: bool = True) -> dict[str, dict[str, Any]]:
        """加载全市场活跃营业部真实胜率与频次统计映射（若本地为空则自动静默拉取一次）。"""
        cached = await self._cache.get("replay:branch_stats_map")
        if cached is not None:
            return cached

        async with self._db.read_session() as sess:
            rows = (await sess.execute(select(LhbBranchStat))).scalars().all()

        if not rows and auto_sync_if_empty:
            try:
                await asyncio.wait_for(self.sync_active_branch_stats(period="近一月", limit=250), timeout=5.5)
                async with self._db.read_session() as sess:
                    rows = (await sess.execute(select(LhbBranchStat))).scalars().all()
            except Exception:  # noqa: BLE001
                rows = []

        stat_map = {
            r.branch_name: {
                "branch_name": r.branch_name,
                "stat_period": r.stat_period,
                "buy_count": r.buy_count,
                "sell_count": r.sell_count,
                "total_buy_yi": r.total_buy_yi,
                "avg_buy_wan": r.avg_buy_wan,
                "win_rate_1d": r.win_rate_1d,
                "win_rate_3d": r.win_rate_3d,
                "avg_ret_3d": r.avg_ret_3d,
                "style_inferred": r.style_inferred,
                "updated_at": r.updated_at.isoformat() if r.updated_at else "",
            }
            for r in rows
        }
        await self._cache.set("replay:branch_stats_map", stat_map, ttl_seconds=600.0)
        return stat_map

    async def list_branch_stats(self, limit: int = 80) -> list[dict[str, Any]]:
        stat_map = await self._load_branch_stats_map(auto_sync_if_empty=True)
        rows = sorted(
            stat_map.values(),
            key=lambda x: (int(x.get("buy_count") or 0), float(x.get("total_buy_yi") or 0.0)),
            reverse=True,
        )
        return rows[:limit]

    # =========================================================================
    # 2. 龙虎榜营业部深度穿透与动态席位画像（严格按 symbol & branch 去重）
    # =========================================================================
    async def sync_and_profile_lhb_seats(
        self,
        lhb_items: list[dict[str, Any]],
        lhb_date: str,
        *,
        max_stocks: int = 12,
    ) -> dict[str, dict[str, Any]]:
        """并发拉取龙虎榜前 N 只焦点股买卖前五营业部，结合动态胜率统计与可编辑标签输出席位画像。"""
        td = str(lhb_date or "").strip()[:10]
        if not td or not lhb_items:
            return {}

        cache_key = f"replay:lhb_profiles:{td}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 严格按 symbol 去重（彻底消除同股同日 1日+3日 双榜触发重复入库与翻倍席位 BUG）
        dedup_items: list[dict[str, Any]] = []
        seen_item_syms: set[str] = set()
        for it in lhb_items:
            sym = str(it.get("symbol") or "").strip()
            if not sym or sym in seen_item_syms:
                continue
            seen_item_syms.add(sym)
            dedup_items.append(it)
            if len(dedup_items) >= max_stocks:
                break

        target_syms = [it["symbol"] for it in dedup_items]
        custom_labels, branch_stats = await asyncio.gather(
            self._ensure_seed_labels(),
            self._load_branch_stats_map(auto_sync_if_empty=True),
        )

        # 读取本地已落盘的原始席位行（仅存储营业部买卖金额，每次实时按最新动态统计+用户标签动态重算画像！）
        existing_rows: dict[str, list[LhbSeatDetail]] = defaultdict(list)
        try:
            async with self._db.read_session() as sess:
                rows = (
                    await sess.execute(
                        select(LhbSeatDetail).where(
                            LhbSeatDetail.trade_date == td,
                            LhbSeatDetail.symbol.in_(target_syms),
                        )
                    )
                ).scalars().all()
            for r in rows:
                existing_rows[r.symbol].append(r)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"读取本地 LhbSeatDetail 跳过: {exc}")

        missing = [it for it in dedup_items if it["symbol"] not in existing_rows]
        em = self._router.get_provider("eastmoney")

        if missing and em is not None and hasattr(em, "fetch_lhb_seat_details_fast"):
            sem = asyncio.Semaphore(4)

            async def _fetch_one(it: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
                async with sem:
                    try:
                        res = await asyncio.wait_for(
                            em.fetch_lhb_seat_details_fast(it["symbol"], td), timeout=4.5
                        )
                        return it, res
                    except Exception:  # noqa: BLE001
                        return it, {"buy": [], "sell": []}

            fetched = await asyncio.gather(*[_fetch_one(it) for it in missing])
            to_save: list[LhbSeatDetail] = []
            now_utc = datetime.now(UTC)
            for it, detail in fetched:
                sym = it["symbol"]
                nm = str(it.get("name") or sym)
                for side in ("buy", "sell"):
                    seen_b: set[str] = set()
                    rank_idx = 0
                    for row in detail.get(side) or []:
                        bname = str(row.get("branch_name") or "").strip()
                        if not bname or bname in seen_b:
                            continue
                        seen_b.add(bname)
                        rank_idx += 1
                        cat, lbl, _ = classify_lhb_branch(
                            bname,
                            buy_amount=float(row.get("buy_amount") or 0.0),
                            sell_amount=float(row.get("sell_amount") or 0.0),
                            branch_stat=branch_stats.get(bname),
                            custom_labels=custom_labels,
                        )
                        obj = LhbSeatDetail(
                            trade_date=td,
                            symbol=sym,
                            name=nm,
                            side=side,
                            rank=rank_idx,
                            branch_name=bname,
                            seat_category=cat,
                            seat_label=lbl[:64],
                            buy_amount=float(row["buy_amount"]),
                            sell_amount=float(row["sell_amount"]),
                            net_amount=float(row["net_amount"]),
                            updated_at=now_utc,
                        )
                        to_save.append(obj)
                        existing_rows[sym].append(obj)

            if to_save:
                try:
                    fetched_syms = list({x.symbol for x in to_save})
                    async with self._db.session() as sess:
                        await sess.execute(
                            delete(LhbSeatDetail).where(
                                LhbSeatDetail.trade_date == td,
                                LhbSeatDetail.symbol.in_(fetched_syms),
                            )
                        )
                        sess.add_all(to_save)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"保存 LhbSeatDetail 跳过: {exc}")

        profiles: dict[str, dict[str, Any]] = {}
        for it in dedup_items:
            sym = it["symbol"]
            raw_seats = existing_rows.get(sym) or []
            if not raw_seats:
                continue

            # 按 (side, branch_name) 二次兜底去重，彻底防范历史脏库残留的重复行
            dedup_side: dict[str, list[dict[str, Any]]] = {"buy": [], "sell": []}
            for side in ("buy", "sell"):
                seen_b: set[str] = set()
                side_rows = sorted(
                    [s for s in raw_seats if s.side == side],
                    key=lambda x: (x.rank, -(x.buy_amount if side == "buy" else x.sell_amount)),
                )
                for s in side_rows:
                    bname = str(s.branch_name or "").strip()
                    if not bname or bname in seen_b:
                        continue
                    seen_b.add(bname)
                    b_stat = branch_stats.get(bname)
                    cat, dyn_lbl, cls_src = classify_lhb_branch(
                        bname,
                        buy_amount=float(s.buy_amount),
                        sell_amount=float(s.sell_amount),
                        branch_stat=b_stat,
                        custom_labels=custom_labels,
                    )
                    dedup_side[side].append(
                        {
                            "rank": len(dedup_side[side]) + 1,
                            "branch_name": bname,
                            "seat_category": cat,
                            "seat_label": dyn_lbl,
                            "classify_source": cls_src,
                            "buy_amount": float(s.buy_amount),
                            "sell_amount": float(s.sell_amount),
                            "net_amount": float(s.net_amount),
                            "buy_wan": round(float(s.buy_amount) / 1e4, 1),
                            "sell_wan": round(float(s.sell_amount) / 1e4, 1),
                            "net_wan": round(float(s.net_amount) / 1e4, 1),
                            "month_buy_count": int(b_stat["buy_count"]) if b_stat else None,
                            "win_rate_3d": b_stat.get("win_rate_3d") if b_stat else None,
                        }
                    )
                    if len(dedup_side[side]) >= 5:
                        break

            buy_seats = dedup_side["buy"]
            sell_seats = dedup_side["sell"]
            all_seats = buy_seats + sell_seats

            buy_total = sum(max(0.0, s["buy_amount"]) for s in buy_seats) or 1.0
            inst_net = sum(s["net_amount"] for s in all_seats if s["seat_category"] == "institution")
            hot_net = sum(
                s["net_amount"] for s in all_seats if s["seat_category"] in ("locked_hot_money", "pioneer_hot_money")
            )
            locked_buy = sum(s["buy_amount"] for s in buy_seats if s["seat_category"] == "locked_hot_money")
            pioneer_buy = sum(s["buy_amount"] for s in buy_seats if s["seat_category"] == "pioneer_hot_money")
            quant_buy = sum(s["buy_amount"] for s in buy_seats if s["seat_category"] == "quant_hf")
            quant_net = sum(s["net_amount"] for s in all_seats if s["seat_category"] == "quant_hf")
            lhasa_buy = sum(s["buy_amount"] for s in buy_seats if s["seat_category"] == "lhasa_retail")
            lhasa_cnt = sum(1 for s in buy_seats if s["seat_category"] == "lhasa_retail")
            north_net = sum(s["net_amount"] for s in all_seats if s["seat_category"] == "northbound")

            quant_ratio = round(quant_buy / buy_total * 100.0, 1)
            lhasa_ratio = round(lhasa_buy / buy_total * 100.0, 1)
            inst_buy = sum(s["buy_amount"] for s in buy_seats if s["seat_category"] == "institution")

            score_adj = 0.0
            risk_flags: list[str] = []
            if locked_buy >= 3e7 and inst_net > 1.5e7:
                profile_tag = "实力游资+机构共振"
                profile_level = "bullish"
                score_adj = 18.0
            elif inst_net >= 4e7 and lhasa_ratio < 20.0:
                profile_tag = "机构大买锁仓"
                profile_level = "bullish"
                score_adj = 15.0
            elif locked_buy >= 3e7 and lhasa_ratio < 25.0 and quant_ratio < 35.0:
                profile_tag = "高胜率实力游资主买"
                profile_level = "bullish"
                score_adj = 14.0
            elif lhasa_cnt >= 2 or lhasa_ratio >= 38.0:
                profile_tag = "拉萨散户接盘偏高"
                profile_level = "danger"
                score_adj = -14.0
                risk_flags.append(f"买五中拉萨席位占 {lhasa_ratio:.0f}%({lhasa_cnt}席)，筹码偏散谨防次日核按钮")
            elif quant_ratio >= 40.0:
                profile_tag = "高频量化/做T主导·次日防砸"
                profile_level = "warn"
                score_adj = -8.0
                risk_flags.append(f"量化/做T席位占买五 {quant_ratio:.0f}%，次日早盘冲高兑现概率高")
            elif pioneer_buy >= 2.5e7 and locked_buy == 0:
                profile_tag = "兑现敏感席位主导"
                profile_level = "warn"
                score_adj = -4.0
                risk_flags.append("买榜以次日兑现敏感席位为主，看竞价承接，忌无脑追高")
            elif float(it.get("net_amount") or 0.0) < -3e7:
                profile_tag = "大资金净卖出兑现"
                profile_level = "danger"
                score_adj = -12.0
                risk_flags.append("龙虎榜显著净流出，谨防主力高位派发")
            else:
                profile_tag = "市场合力接力"
                profile_level = "neutral"
                score_adj = 4.0

            if quant_ratio >= 25.0 and not any("量化" in f for f in risk_flags):
                risk_flags.append(f"含高频量化/做T席位({quant_ratio:.0f}%)，盘中脉冲易伴随做 T 砸盘")
            if inst_buy >= 2e7 and inst_net < 0:
                risk_flags.append("机构席位多空分歧明显（有买有卖）")

            highlight_seats = [
                f"{s['seat_label']}({s['buy_wan']:.0f}万)"
                for s in buy_seats
                if s["seat_category"] != "normal_branch"
            ][:4]

            profiles[sym] = {
                "symbol": sym,
                "name": str(it.get("name") or sym),
                "trade_date": td,
                "reason": str(it.get("reason") or ""),
                "profile_tag": profile_tag,
                "profile_level": profile_level,
                "score_adj": score_adj,
                "inst_net_yi": round(inst_net / 1e8, 2),
                "hot_money_net_yi": round(hot_net / 1e8, 2),
                "quant_net_yi": round(quant_net / 1e8, 2),
                "northbound_net_yi": round(north_net / 1e8, 2),
                "quant_buy_ratio_pct": quant_ratio,
                "lhasa_buy_ratio_pct": lhasa_ratio,
                "lhasa_seat_count": lhasa_cnt,
                "highlight_seats": highlight_seats,
                "risk_flags": risk_flags,
                "buy_seats": [
                    {k: v for k, v in s.items() if k not in ("buy_amount", "sell_amount", "net_amount")}
                    for s in buy_seats
                ],
                "sell_seats": [
                    {k: v for k, v in s.items() if k not in ("buy_amount", "sell_amount", "net_amount")}
                    for s in sell_seats
                ],
            }

        if profiles:
            await self._cache.set(cache_key, profiles, ttl_seconds=600.0, stale_ttl_seconds=3600.0)
        return profiles

    # =========================================================================
    # 3. 全市场历史涨停股性基因计算（纯 DuckDB 向量化）
    # =========================================================================
    async def compute_and_persist_stock_genes(self, limit_symbols: int | None = None) -> dict[str, Any]:
        """从 DuckDB daily_bars 计算全市场近 180 个交易日的涨停次数、连板极限、反包率与股性基因分。"""

        def _compute_sync() -> tuple[list[dict[str, Any]], str]:
            with self._lake._lock:
                max_d_row = self._lake.conn.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
                if not max_d_row or max_d_row[0] is None:
                    return [], ""
                as_of_str = str(max_d_row[0])
                sym_limit_sql = f"LIMIT {int(limit_symbols)}" if limit_symbols else ""
                rows = self._lake.conn.execute(
                    f"""
                    WITH recent_days AS (
                        SELECT DISTINCT trade_date
                        FROM daily_bars
                        ORDER BY trade_date DESC
                        LIMIT 185
                    ),
                    cutoff AS (SELECT MIN(trade_date) AS min_d FROM recent_days),
                    target_syms AS (
                        SELECT DISTINCT symbol FROM daily_bars
                        WHERE trade_date >= (SELECT min_d FROM cutoff)
                        {sym_limit_sql}
                    )
                    SELECT b.symbol, b.trade_date, b.close, b.pct_chg
                    FROM daily_bars b
                    INNER JOIN target_syms t ON b.symbol = t.symbol
                    WHERE b.trade_date >= (SELECT min_d FROM cutoff)
                    ORDER BY b.symbol ASC, b.trade_date ASC
                    """
                ).fetchall()

            by_sym: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
            for sym, td, close_v, pct_v in rows:
                by_sym[str(sym)].append((str(td), float(close_v or 0.0), float(pct_v or 0.0)))

            out_rows: list[dict[str, Any]] = []
            for sym, series in by_sym.items():
                if len(series) < 10:
                    continue
                try:
                    lim_pct = get_limit_pct(sym, "") * 100.0
                except ValueError:
                    lim_pct = 10.0
                lu_thresh = lim_pct - 0.35

                lu_indices: list[int] = []
                cur_streak = 0
                max_streak = 0
                lu_60 = 0
                t1_prems: list[float] = []
                rebound_hits = 0
                rebound_total = 0
                n = len(series)
                start_60 = max(0, n - 60)

                for i, (_, c_px, pct) in enumerate(series):
                    if pct == 0.0 and i > 0 and series[i - 1][1] > 0:
                        pct = (c_px - series[i - 1][1]) / series[i - 1][1] * 100.0
                    is_lu = pct >= lu_thresh
                    if is_lu:
                        lu_indices.append(i)
                        cur_streak += 1
                        if cur_streak > max_streak:
                            max_streak = cur_streak
                        if i >= start_60:
                            lu_60 += 1
                        if i + 1 < n:
                            nxt_pct = series[i + 1][2]
                            if nxt_pct == 0.0 and c_px > 0:
                                nxt_pct = (series[i + 1][1] - c_px) / c_px * 100.0
                            t1_prems.append(nxt_pct)
                            if nxt_pct < lu_thresh and i + 3 < n:
                                rebound_total += 1
                                max_after = max(series[i + 2][1], series[i + 3][1])
                                if max_after >= c_px * 1.03:
                                    rebound_hits += 1
                    else:
                        cur_streak = 0

                lu_180 = len(lu_indices)
                if lu_180 == 0:
                    continue
                avg_t1 = round(sum(t1_prems) / len(t1_prems), 2) if t1_prems else 0.0
                reb_rate = round(rebound_hits / rebound_total * 100.0, 1) if rebound_total > 0 else 0.0
                gene_score = round(
                    min(
                        100.0,
                        min(35.0, lu_60 * 7.5)
                        + min(25.0, lu_180 * 2.5)
                        + min(25.0, max_streak * 5.0)
                        + max(0.0, min(15.0, avg_t1 * 2.5 + reb_rate * 0.1)),
                    ),
                    1,
                )
                if max_streak >= 4 or lu_60 >= 5:
                    tag = f"老妖股强基因({max_streak}板/60日{lu_60}停)"
                elif max_streak >= 2 or lu_60 >= 3:
                    tag = f"连板活跃基因(60日{lu_60}停)"
                elif avg_t1 >= 2.5 and lu_180 >= 2:
                    tag = f"高溢价股性(次日均{avg_t1:+.1f}%)"
                else:
                    tag = f"偶发涨停(180日{lu_180}停)"

                out_rows.append(
                    {
                        "symbol": sym,
                        "as_of": as_of_str,
                        "lu_count_60d": lu_60,
                        "lu_count_180d": lu_180,
                        "max_streak_180d": max_streak,
                        "rebound_win_rate": reb_rate,
                        "avg_t1_premium": avg_t1,
                        "gene_score": gene_score,
                        "gene_tag": tag,
                    }
                )
            return out_rows, as_of_str

        gene_rows, as_of = await self._lake.run_async(_compute_sync)
        written = 0
        if gene_rows:
            written = await self._lake.run_async(self._lake.upsert_stock_gene_snapshot, gene_rows)
        return {"as_of": as_of, "computed": len(gene_rows), "written": written}

    # =========================================================================
    # 4. 交易所 3日/10日/30日精准偏离异动 + 主动压异动控盘雷达
    # =========================================================================
    async def compute_abnormal_and_suppress_radar(
        self,
        candidates: list[dict[str, Any]],
        concept_map: dict[str, list[str]],
        *,
        effective_td: str | None = None,
    ) -> list[dict[str, Any]]:
        """精准对齐盘中未落湖 vs 盘后已落湖交易日，核算 3/10/30 日相对基准指数偏离值与压异动控盘。"""
        if not candidates:
            return []

        td_ref = (effective_td or trading_calendar.effective_data_trading_day().isoformat())[:10]
        syms = list(dict.fromkeys(c["symbol"] for c in candidates if c.get("symbol")))[:80]
        if not syms:
            return []

        def _load_bars_sync() -> tuple[dict[str, list[tuple[str, float, float]]], dict[str, dict[str, float]]]:
            bars_batch = self._lake.get_daily_bars_batch(syms, limit_per_symbol=36)
            stk_map: dict[str, list[tuple[str, float, float]]] = {}
            for s, df_b in bars_batch.items():
                if df_b is not None and not df_b.is_empty():
                    stk_map[s] = [
                        (str(r["trade_date"])[:10], float(r["close"]), float(r.get("turnover_rate") or 0.0))
                        for r in df_b.to_dicts()
                        if float(r["close"] or 0.0) > 0
                    ]
            idx_map: dict[str, dict[str, float]] = {}
            with self._lake._lock:
                for b_sym in ("000001.SH", "399001.SZ", "399006.SZ", "000688.SH"):
                    rows = self._lake.conn.execute(
                        """
                        SELECT trade_date, close FROM index_daily_bars
                        WHERE symbol = ? ORDER BY trade_date DESC LIMIT 50
                        """,
                        [b_sym],
                    ).fetchall()
                    idx_map[b_sym] = {str(r[0])[:10]: float(r[1]) for r in rows if float(r[1] or 0.0) > 0}
            return stk_map, idx_map

        stk_bars, idx_closes = await self._lake.run_async(_load_bars_sync)
        quote_map = self._universe.get_latest_quotes_map()

        radar_rows: list[dict[str, Any]] = []
        for c in candidates:
            sym = c["symbol"]
            hist = stk_bars.get(sym) or []
            if len(hist) < 3:
                continue
            norm = normalize_symbol(sym)
            is_20 = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            bench_sym = (
                "399006.SZ"
                if norm.board == MarketBoard.CHINEXT
                else ("000688.SH" if norm.board == MarketBoard.STAR else ("000001.SH" if norm.exchange.value == "SH" else "399001.SZ"))
            )
            b_map = idx_closes.get(bench_sym) or idx_closes.get("000001.SH") or {}
            q = quote_map.get(sym)
            cur_px = float(q.price) if (q and q.price > 0) else float(c.get("price") or hist[-1][1])
            cur_pct = float(q.pct_chg) if q else float(c.get("pct_chg") or 0.0)
            cur_turn = float(q.turnover_rate) if (q and q.turnover_rate) else float(c.get("turnover_rate") or hist[-1][2])
            lim_step = 20.0 if is_20 else 10.0

            # 精确对齐盘中未落库（今日为第 0 天，基准取 -lookback）vs 今日已落库（基准取 -1 - lookback）
            today_in_hist = hist[-1][0] >= td_ref
            b_q = quote_map.get(bench_sym)

            def _calc_dev(
                lookback: int,
                _hist: list[tuple[str, float, float]] = hist,
                _cur_px: float = cur_px,
                _b_map: dict[str, float] = b_map,
                _today_in: bool = today_in_hist,
                _bq: Any = b_q,
            ) -> tuple[float | None, bool]:
                offset = lookback + 1 if _today_in else lookback
                if len(_hist) < offset:
                    return None, False
                base_dt, base_px, _ = _hist[-offset]
                if base_px <= 0:
                    return None, False
                stk_ret = (_cur_px / base_px - 1.0) * 100.0
                b_cur = (
                    float(_bq.price)
                    if (_bq is not None and float(getattr(_bq, "price", 0.0) or 0.0) > 0 and not _today_in)
                    else _b_map.get(_hist[-1][0])
                )
                b_base = _b_map.get(base_dt)
                if b_cur and b_base and b_base > 0:
                    idx_ret = (b_cur / b_base - 1.0) * 100.0
                    return round(stk_ret - idx_ret, 2), True
                return round(stk_ret, 2), False

            dev_3d, aligned_3 = _calc_dev(3)
            dev_10d, aligned_10 = _calc_dev(10)
            dev_30d, _ = _calc_dev(30)
            bench_aligned = aligned_3 or aligned_10

            lim_3d = 30.0 if is_20 else 20.0
            gap_3d = round(lim_3d - dev_3d, 2) if dev_3d is not None else None
            gap_10d = round(100.0 - dev_10d, 2) if dev_10d is not None else None
            gap_30d = round(200.0 - dev_30d, 2) if dev_30d is not None else None

            is_lu_now = cur_pct >= (lim_step - 0.4)
            is_suppressing = False
            status_tag = "安全"
            risk_level = "ok"

            if (dev_10d is not None and dev_10d >= 100.0) or (dev_30d is not None and dev_30d >= 200.0):
                status_tag = "已触发严重异动红线·防停牌核查"
                risk_level = "danger"
            elif (gap_10d is not None and gap_10d <= lim_step * 1.15) or (gap_30d is not None and gap_30d <= lim_step * 1.15):
                if not is_lu_now and cur_pct >= -2.0 and cur_turn >= 8.0:
                    is_suppressing = True
                    status_tag = "主动压严重异动控盘(避监管续命)"
                    risk_level = "warn"
                else:
                    status_tag = "距严重异动不足1板·高危"
                    risk_level = "danger"
            elif dev_3d is not None and dev_3d >= lim_3d:
                status_tag = f"触发3日常规异动({dev_3d:+.1f}%)"
                risk_level = "warn"
            elif gap_3d is not None and 0.5 <= gap_3d <= 5.5 and not is_lu_now and 0.0 <= cur_pct <= (lim_step - 2.0) and cur_turn >= 6.0:
                is_suppressing = True
                status_tag = f"疑似刻意压3日异动(余量{gap_3d:.1f}%)"
                risk_level = "info"

            if risk_level == "ok" and (dev_10d is None or dev_10d < 50.0) and (dev_3d is None or dev_3d < 15.0):
                continue

            radar_rows.append(
                {
                    "symbol": sym,
                    "name": str(c.get("name") or (q.name if q else sym)),
                    "theme": normalize_theme_name(str(c.get("theme") or (concept_map.get(sym) or ["A股"])[0])),
                    "continuous_boards": int(c.get("continuous_boards") or 0),
                    "pct_chg": round(cur_pct, 2),
                    "turnover_rate": round(cur_turn, 2),
                    "dev_3d_pct": dev_3d,
                    "dev_10d_pct": dev_10d,
                    "dev_30d_pct": dev_30d,
                    "bench_aligned": bench_aligned,
                    "gap_to_severe_pct": min(
                        [g for g in (gap_10d, gap_30d) if g is not None], default=None
                    ),
                    "is_suppressing": is_suppressing,
                    "risk_level": risk_level,
                    "status_tag": status_tag,
                }
            )

        prio = {"danger": 0, "warn": 1, "info": 2, "ok": 3}
        radar_rows.sort(
            key=lambda x: (
                prio.get(x["risk_level"], 9),
                0 if x["is_suppressing"] else 1,
                -(x["dev_10d_pct"] or 0.0),
            )
        )
        return radar_rows[:24]

    # =========================================================================
    # 5. 盘后核心梯队 1m 分时自动归档（修复 count=260 与 dict 解析）
    # =========================================================================
    async def archive_eod_focus_1m_bars(
        self, trade_date_str: str | None = None, max_symbols: int = 120
    ) -> dict[str, Any]:
        dt_now = datetime.now(CN_TZ)
        td_str = (trade_date_str or trading_calendar.effective_data_trading_day(dt_now).isoformat())[:10]
        focus_syms: list[str] = ["000001.SH", "399001.SZ", "399006.SZ"]

        if self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                pools = sl.get("pools") or {}
                for key in ("limit_up", "broken", "limit_down"):
                    for it in (pools.get(key) or [])[:35]:
                        if it.get("symbol"):
                            focus_syms.append(it["symbol"])
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"盘后分时归档读取四池跳过: {exc}")

        q_map = await self._linkage._ensure_quote_map()
        if q_map:
            top_amt = sorted(q_map.values(), key=lambda q: q.amount, reverse=True)[:40]
            focus_syms.extend(q.symbol for q in top_amt)

        unique_syms = list(dict.fromkeys(focus_syms))[:max_symbols]
        sem = asyncio.Semaphore(8)
        all_rows: list[dict[str, Any]] = []

        async def _pull_1m(sym: str) -> list[dict[str, Any]]:
            is_idx = sym in ("000001.SH", "399001.SZ", "399006.SZ", "000688.SH")
            async with sem:
                try:
                    bars, _ = await asyncio.wait_for(
                        self._router.fetch_period_bars(sym, period="1m", count=260, is_index=is_idx),
                        timeout=6.0,
                    )
                except Exception:  # noqa: BLE001
                    return []
            if not bars:
                return []
            day_dates = sorted(
                {
                    str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10]
                    for b in bars
                    if _bar_field(b, "time")
                }
            )
            target_d = td_str if td_str in day_dates else (day_dates[-1] if day_dates else td_str)
            q = q_map.get(sym)
            prev_close = float(q.prev_close) if (q and q.prev_close > 0) else 0.0
            filtered = [
                b
                for b in bars
                if str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10] == target_d
                and float(_bar_field(b, "close", 0.0) or 0.0) > 0
            ]
            if not filtered:
                return []
            if prev_close <= 0:
                prev_close = float(_bar_field(filtered[0], "open", 0.0) or _bar_field(filtered[0], "close", 0.0))

            cum_vol = 0.0
            cum_amt = 0.0
            by_hhmm: dict[str, dict[str, Any]] = {}
            for b in filtered:
                hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
                if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                    continue
                if hhmm == "13:00":
                    hhmm = "13:01"
                c_px = float(_bar_field(b, "close", 0.0) or 0.0)
                o_px = float(_bar_field(b, "open", c_px) or c_px)
                h_px = float(_bar_field(b, "high", c_px) or c_px)
                l_px = float(_bar_field(b, "low", c_px) or c_px)
                vol = max(0.0, float(_bar_field(b, "volume", 0.0) or 0.0))
                raw_amt = _bar_field(b, "amount")
                amt = float(raw_amt) if (raw_amt is not None and float(raw_amt) > 0) else vol * c_px
                raw_vw = _bar_field(b, "vwap")
                if raw_vw is not None and float(raw_vw) > 0:
                    vwap_px = float(raw_vw)
                else:
                    cum_vol += vol
                    cum_amt += amt
                    vwap_px = (cum_amt / cum_vol) if cum_vol > 0 else c_px
                if vwap_px < c_px * 0.7 or vwap_px > c_px * 1.3:
                    vwap_px = c_px
                pct = round((c_px - prev_close) / prev_close * 100.0, 2) if prev_close > 0 else 0.0
                by_hhmm[hhmm] = {
                    "trade_date": target_d,
                    "symbol": sym,
                    "hhmm": hhmm,
                    "open": round(o_px, 4),
                    "high": round(h_px, 4),
                    "low": round(l_px, 4),
                    "close": round(c_px, 4),
                    "volume": round(vol, 2),
                    "amount": round(amt, 2),
                    "vwap": round(vwap_px, 4),
                    "pct_chg": pct,
                }
            return [by_hhmm[k] for k in sorted(by_hhmm.keys())]

        batches = await asyncio.gather(*[_pull_1m(s) for s in unique_syms])
        for b in batches:
            all_rows.extend(b)

        written = 0
        if all_rows:
            written = await self._lake.run_async(self._lake.upsert_intraday_focus_bars, all_rows)
        await self._cache.invalidate_prefix("replay:post_market:")
        logger.info(
            f"[盘后分时归档] trade_date={td_str} 扫描 {len(unique_syms)} 标的，归档 {written} 条 1m 分时"
        )
        return {"trade_date": td_str, "symbols": len(unique_syms), "bars_written": written}

    # =========================================================================
    # 6. 盘后分时联动复盘总成 + 六维核心观察池（并发加速 + 30s 缓存）
    # =========================================================================
    async def get_post_market_replay(
        self,
        trade_date: str | None = None,
        concept: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_historical = target_td != effective_td
        clean_req_concept = normalize_theme_name(concept.strip()) if concept else ""

        replay_cache_key = f"replay:post_market:{target_td}:{clean_req_concept}"
        cached = await self._cache.get(replay_cache_key)
        if cached is not None:
            return cached

        sym_concepts, concept_syms, name_map, ind_map = await self._linkage._load_concept_members_and_map()

        limit_up_pool: list[dict[str, Any]] = []
        broken_pool: list[dict[str, Any]] = []
        limit_down_pool: list[dict[str, Any]] = []
        prev_lu_pool: list[dict[str, Any]] = []
        dragon_tiger: list[dict[str, Any]] = []
        lhb_date = target_td
        sentiment_summary: dict[str, Any] = {"score": 50.0, "stage": "混沌震荡"}

        if not is_historical and self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                pools = sl.get("pools") or {}
                limit_up_pool = list(pools.get("limit_up") or [])
                broken_pool = list(pools.get("broken") or [])
                limit_down_pool = list(pools.get("limit_down") or [])
                prev_lu_pool = list(pools.get("prev_limit_up") or [])
                dragon_tiger = list(sl.get("dragon_tiger") or [])
                # 修复字段名：get_sentiment_and_ladder 返回的是 lhb_trade_date
                lhb_date = str(sl.get("lhb_trade_date") or sl.get("lhb_as_of") or target_td)[:10]
                sentiment_summary = dict(sl.get("sentiment") or sentiment_summary)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"复盘引擎读取实时四池跳过: {exc}")
        else:
            try:
                async with self._db.read_session() as sess:
                    recs = (
                        await sess.execute(
                            select(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date == target_td)
                        )
                    ).scalars().all()
                for r in recs:
                    row_d = {
                        "symbol": r.symbol,
                        "name": r.name or name_map.get(r.symbol, r.symbol),
                        "theme": normalize_theme_name(r.theme or ind_map.get(r.symbol, "A股")),
                        "continuous_boards": r.continuous_boards,
                        "first_seal_time": r.first_seal_time,
                        "seal_amount": r.seal_amount,
                        "price": r.price,
                        "pct_chg": r.pct_chg,
                        "turnover_rate": r.turnover_rate,
                        "amount": r.amount,
                        "broken_count": 0,
                    }
                    if r.pool_type == "limit_up":
                        limit_up_pool.append(row_d)
                    elif r.pool_type == "broken":
                        broken_pool.append(row_d)
                    elif r.pool_type == "limit_down":
                        limit_down_pool.append(row_d)
                sent_row = await self._lake.run_async(self._lake.get_sentiment_by_date, target_td)
                if sent_row:
                    sentiment_summary = sent_row
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"读取历史 {target_td} 涨跌停记录失败: {exc}")

        (
            sec_timeline_raw,
            sent_timeline,
            hot_rows,
            lhb_profiles,
            dual_flows_bundle,
            available_replay_dates,
            quote_map,
        ) = await asyncio.gather(
            self._lake.run_async(self._lake.get_intraday_sector_timeline, target_td, None),
            self._lake.run_async(self._lake.get_intraday_sentiment_timeline, target_td),
            self._linkage.sync_hot_rank(now=dt_now, force=False)
            if not is_historical
            else self._lake.run_async(self._lake.get_hot_rank_daily, target_td, 100),
            self.sync_and_profile_lhb_seats(dragon_tiger, lhb_date, max_stocks=12),
            self._linkage._fetch_dual_sector_flows(ind_map),
            self._lake.run_async(self._lake.list_focus_bar_dates, 30),
            self._linkage._ensure_quote_map(),
        )
        dual_sectors, stock_flow_map, _ = dual_flows_bundle

        sector_evolution = self._analyze_sector_intraday_evolution(
            sec_timeline_raw,
            dual_sectors,
            limit_up_pool,
            broken_pool,
            limit_down_pool,
            sym_concepts,
            concept_syms,
            quote_map,
        )

        replay_theme = clean_req_concept
        if not replay_theme and sector_evolution:
            # 优先挑选具备真实成分股映射的最强主线，避免默认分时复盘画布为空
            for ev in sector_evolution:
                _, p_syms = self._linkage._resolve_peer_symbols(ev["theme"], concept_syms)
                if len(p_syms) >= 2:
                    replay_theme = ev["theme"]
                    break
            if not replay_theme:
                replay_theme = sector_evolution[0]["theme"]
        takeover_events = self._detect_takeover_events(
            limit_up_pool, broken_pool, prev_lu_pool, sym_concepts
        )
        panic_reversals = self._detect_panic_reversals(limit_up_pool, sym_concepts, ind_map, quote_map)
        abnormal_cands = limit_up_pool[:35] + broken_pool[:15]

        # 并发执行共振复盘、压异动雷达、联动分时舱与大盘基准曲线，显著降低端到端延迟
        resonance_events, abnormal_radar, cockpit, index_curve = await asyncio.gather(
            self._analyze_resonance_and_propagation(
                target_td, limit_up_pool, sec_timeline_raw, sym_concepts
            ),
            self.compute_abnormal_and_suppress_radar(
                abnormal_cands, sym_concepts, effective_td=target_td
            ),
            self._linkage.get_sector_compare_cockpit(
                concept=replay_theme,
                trade_date=target_td,
                include_bars=True,
                now=dt_now,
            ),
            self._load_index_1m_curve(target_td, is_historical=is_historical),
        )

        watch_pool = await self._build_six_dim_watch_pool(
            target_td=target_td,
            sentiment_summary=sentiment_summary,
            limit_up_pool=limit_up_pool,
            broken_pool=broken_pool,
            dual_sectors=dual_sectors,
            stock_flow_map=stock_flow_map,
            lhb_profiles=lhb_profiles,
            hot_rows=hot_rows,
            takeover_events=takeover_events,
            resonance_events=resonance_events,
            abnormal_radar=abnormal_radar,
            sym_concepts=sym_concepts,
            ind_map=ind_map,
            quote_map=quote_map,
        )

        result = {
            "as_of": dt_now.isoformat(timespec="seconds"),
            "trade_date": target_td,
            "lhb_trade_date": lhb_date,
            "is_historical": is_historical,
            "available_replay_dates": sorted({target_td, *available_replay_dates}, reverse=True)[:30],
            "sentiment": sentiment_summary,
            "sentiment_intraday_curve": sent_timeline,
            "replay_theme": replay_theme,
            "sector_evolution": sector_evolution[:12],
            "takeover_events": takeover_events[:8],
            "resonance_events": resonance_events[:10],
            "panic_reversals": panic_reversals[:8],
            "abnormal_suppress_radar": abnormal_radar[:15],
            "lhb_seat_profiles": list(lhb_profiles.values()),
            "replay_cockpit": cockpit,
            "index_benchmark_curve": index_curve,
            "high_recognition_watch_pool": watch_pool,
        }
        ttl = 30.0 if not trading_calendar.is_market_live(dt_now) else 15.0
        await self._cache.set(replay_cache_key, result, ttl_seconds=ttl)
        return result

    def _analyze_sector_intraday_evolution(
        self,
        sec_timeline_raw: list[dict[str, Any]],
        dual_sectors: list[dict[str, Any]],
        limit_up_pool: list[dict[str, Any]],
        broken_pool: list[dict[str, Any]],
        limit_down_pool: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
        concept_syms: dict[str, list[str]],
        quote_map: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """板块全天四时段强弱演变复盘（无分时采样时使用真实收盘均涨+四池资金定性，绝不显示虚假 0.00%）。"""
        tl_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sec_timeline_raw:
            tl_by_sec[r["sector_name"]].append(r)

        lu_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)
        zb_by_th: dict[str, int] = defaultdict(int)
        dt_by_th: dict[str, int] = defaultdict(int)
        for item in limit_up_pool:
            ths = list(sym_concepts.get(item["symbol"]) or [])
            base = normalize_theme_name(str(item.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:3]:
                lu_by_th[th].append(item)
        for item in broken_pool:
            ths = list(sym_concepts.get(item["symbol"]) or [])
            base = normalize_theme_name(str(item.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:3]:
                zb_by_th[th] += 1
        for item in limit_down_pool:
            base = normalize_theme_name(str(item.get("theme") or ""))
            if base:
                dt_by_th[base] += 1

        flow_map = {s["theme"]: s for s in dual_sectors}
        all_themes = list(dict.fromkeys([*lu_by_th.keys(), *tl_by_sec.keys(), *[s["theme"] for s in dual_sectors[:15]]]))

        def _window_avg(pts: list[dict[str, Any]], t_start: str, t_end: str) -> float | None:
            vals = [p["avg_pct"] for p in pts if t_start <= p["tick_time"] <= t_end]
            return round(vals[-1], 2) if vals else None

        evolution: list[dict[str, Any]] = []
        for th in all_themes:
            if is_noise_concept(th):
                continue
            lu_items = lu_by_th.get(th) or []
            zb_cnt = zb_by_th.get(th, 0)
            dt_cnt = dt_by_th.get(th, 0)
            pts = tl_by_sec.get(th) or []
            sf = flow_map.get(th) or {}
            if len(lu_items) == 0 and zb_cnt == 0 and not pts and abs(float(sf.get("main_net_inflow") or 0.0)) < 2e8:
                continue

            p_open = _window_avg(pts, "09:30", "10:00")
            p_mid = _window_avg(pts, "10:01", "11:30")
            p_pm = _window_avg(pts, "13:00", "14:30")
            p_tail = _window_avg(pts, "14:31", "15:05")

            # 收盘真实均涨：依次取 尾盘帧 -> 板块资金流均涨 -> 板块成分股实时均涨
            if p_tail is not None:
                end_pct = p_tail
            elif sf.get("avg_pct_chg") is not None:
                end_pct = round(float(sf["avg_pct_chg"]), 2)
            else:
                _, peer_s = self._linkage._resolve_peer_symbols(th, concept_syms)
                m_pcts = [float(quote_map[s].pct_chg) for s in peer_s if s in quote_map and quote_map[s].price > 0]
                end_pct = round(sum(m_pcts) / len(m_pcts), 2) if m_pcts else (p_pm if p_pm is not None else 0.0)

            net_yi = round(float(sf.get("main_net_inflow") or (pts[-1]["main_net_inflow"] if pts else 0.0)) / 1e8, 2)
            max_board = max((int(x.get("continuous_boards") or 1) for x in lu_items), default=0)

            if len(lu_items) >= 3 and net_yi >= 0 and zb_cnt <= max(1, len(lu_items) // 3):
                if p_open is not None and p_mid is not None and p_pm is not None and p_mid < p_open - 0.5 and p_pm > p_mid + 0.6:
                    pattern = "分歧转一致回流"
                    cycle_tag = "主升加强"
                else:
                    pattern = "全天主升一致"
                    cycle_tag = "主升/发酵"
            elif p_open is not None and end_pct < p_open - 1.2 and (zb_cnt >= 2 or net_yi < -1.5):
                pattern = "冲高回落一日游"
                cycle_tag = "退潮兑现"
            elif p_pm is not None and p_mid is not None and p_pm - p_mid >= 1.2 and end_pct > 0.5:
                pattern = "午后资金抢筹切换"
                cycle_tag = "新发酵/轮动"
            elif zb_cnt >= 2 or dt_cnt >= 1 or (net_yi <= -3.0 and end_pct < 0):
                pattern = "高位分歧/退潮"
                cycle_tag = "退潮防守"
            elif len(lu_items) >= 2 and end_pct > 0:
                pattern = "温和震荡轮动"
                cycle_tag = "支线试盘"
            elif end_pct > 0.5 and net_yi > 1.0:
                pattern = "资金逆势流入"
                cycle_tag = "防守/轮动"
            else:
                pattern = "弱势随波逐流"
                cycle_tag = "弱势观察"

            leader_item = sorted(
                lu_items,
                key=lambda x: (int(x.get("continuous_boards") or 1), float(x.get("seal_amount") or 0.0)),
                reverse=True,
            )[0] if lu_items else None

            evolution.append(
                {
                    "theme": th,
                    "pattern": pattern,
                    "cycle_tag": cycle_tag,
                    "limit_up_count": len(lu_items),
                    "broken_count": zb_cnt,
                    "limit_down_count": dt_cnt,
                    "max_board": max_board,
                    "main_net_yi": net_yi,
                    "end_pct": round(end_pct, 2),
                    "phase_open_pct": p_open,
                    "phase_mid_pct": p_mid,
                    "phase_pm_pct": p_pm,
                    "phase_tail_pct": p_tail,
                    "leader_symbol": leader_item["symbol"] if leader_item else "",
                    "leader_name": leader_item["name"] if leader_item else str(sf.get("leader_name") or "—"),
                    "leader_boards": int(leader_item.get("continuous_boards") or 0) if leader_item else 0,
                    "points_count": len(pts),
                }
            )

        evolution.sort(
            key=lambda e: (e["limit_up_count"] * 4.0 + e["max_board"] * 2.5 + abs(e["main_net_yi"])),
            reverse=True,
        )
        return evolution

    def _detect_takeover_events(
        self,
        limit_up_pool: list[dict[str, Any]],
        broken_pool: list[dict[str, Any]],
        prev_lu_pool: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
    ) -> list[dict[str, Any]]:
        lu_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)
        weak_old_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for it in limit_up_pool:
            ths = list(sym_concepts.get(it["symbol"]) or [])
            base = normalize_theme_name(str(it.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:2]:
                lu_by_th[th].append(it)

        lu_syms = {it["symbol"] for it in limit_up_pool}
        for zb in broken_pool:
            ths = list(sym_concepts.get(zb["symbol"]) or [])
            base = normalize_theme_name(str(zb.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:2]:
                weak_old_by_th[th].append(
                    {
                        "symbol": zb["symbol"],
                        "name": zb["name"],
                        "status": f"盘中炸板回落({zb.get('pct_chg', 0):+.1f}%)",
                        "prev_boards": int(zb.get("continuous_boards") or 1),
                    }
                )
        for p in prev_lu_pool:
            if p["symbol"] in lu_syms or int(p.get("prev_boards") or 1) < 2:
                continue
            if float(p.get("current_pct") or 0.0) <= 3.0:
                ths = list(sym_concepts.get(p["symbol"]) or [])
                base = normalize_theme_name(str(p.get("theme") or ""))
                if base and base not in ths:
                    ths.insert(0, base)
                for th in ths[:2]:
                    weak_old_by_th[th].append(
                        {
                            "symbol": p["symbol"],
                            "name": p["name"],
                            "status": f"昨{p.get('prev_boards', 2)}板今日断板({p.get('current_pct', 0):+.1f}%)",
                            "prev_boards": int(p.get("prev_boards") or 2),
                        }
                    )

        events: list[dict[str, Any]] = []
        seen_pair: set[tuple[str, str]] = set()
        for th, lu_list in lu_by_th.items():
            lu_sorted = sorted(
                lu_list,
                key=lambda x: (
                    str(x.get("first_seal_time") or "15:00:00"),
                    -int(x.get("continuous_boards") or 1),
                ),
            )
            if not lu_sorted:
                continue
            challenger = lu_sorted[0]

            weak_olds = weak_old_by_th.get(th) or []
            if weak_olds:
                old = sorted(weak_olds, key=lambda x: x["prev_boards"], reverse=True)[0]
                if old["symbol"] != challenger["symbol"] and (th, challenger["symbol"]) not in seen_pair:
                    seen_pair.add((th, challenger["symbol"]))
                    events.append(
                        {
                            "theme": th,
                            "type": "断板/炸板卡位",
                            "challenger_symbol": challenger["symbol"],
                            "challenger_name": challenger["name"],
                            "challenger_boards": int(challenger.get("continuous_boards") or 1),
                            "challenger_seal_time": str(challenger.get("first_seal_time") or ""),
                            "old_leader_symbol": old["symbol"],
                            "old_leader_name": old["name"],
                            "old_leader_status": old["status"],
                            "evidence": f"同主线旧核心 {old['name']} {old['status']}，{challenger['name']}({challenger.get('continuous_boards', 1)}板) 于 {str(challenger.get('first_seal_time') or '')[:5]} 率先封死完成卡位。",
                        }
                    )
                    continue

            if len(lu_list) >= 2:
                by_boards = sorted(
                    lu_list, key=lambda x: int(x.get("continuous_boards") or 1), reverse=True
                )
                top_b = by_boards[0]
                fast_c = lu_sorted[0]
                if (
                    fast_c["symbol"] != top_b["symbol"]
                    and str(fast_c.get("first_seal_time") or "15:00") < str(top_b.get("first_seal_time") or "09:30")
                    and int(top_b.get("broken_count") or 0) >= 1
                    and (th, fast_c["symbol"]) not in seen_pair
                ):
                    seen_pair.add((th, fast_c["symbol"]))
                    events.append(
                        {
                            "theme": th,
                            "type": "早封换手卡位",
                            "challenger_symbol": fast_c["symbol"],
                            "challenger_name": fast_c["name"],
                            "challenger_boards": int(fast_c.get("continuous_boards") or 1),
                            "challenger_seal_time": str(fast_c.get("first_seal_time") or ""),
                            "old_leader_symbol": top_b["symbol"],
                            "old_leader_name": top_b["name"],
                            "old_leader_status": f"{top_b.get('continuous_boards', 1)}板烂板(炸{top_b.get('broken_count', 1)}次)",
                            "evidence": f"{fast_c['name']}({str(fast_c.get('first_seal_time') or '')[:5]}首封) 早于原高标 {top_b['name']}(开板{top_b.get('broken_count', 1)}次) 率先封板夺得盘口主动权。",
                        }
                    )
        return events

    async def _analyze_resonance_and_propagation(
        self,
        target_td: str,
        limit_up_pool: list[dict[str, Any]],
        sec_timeline_raw: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
    ) -> list[dict[str, Any]]:
        tl_by_sec: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sec_timeline_raw:
            tl_by_sec[r["sector_name"]].append(r)

        lu_by_th: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for it in limit_up_pool:
            ths = list(sym_concepts.get(it["symbol"]) or [])
            base = normalize_theme_name(str(it.get("theme") or ""))
            if base and base not in ths:
                ths.insert(0, base)
            for th in ths[:2]:
                lu_by_th[th].append(it)

        events: list[dict[str, Any]] = []
        for th, lu_list in lu_by_th.items():
            if len(lu_list) < 2:
                continue
            lu_sorted = sorted(lu_list, key=lambda x: str(x.get("first_seal_time") or "15:00:00"))
            pioneer = lu_sorted[0]
            seal_hm = str(pioneer.get("first_seal_time") or "09:35:00")[:5]

            def _to_min(hhmm: str) -> int:
                try:
                    return int(hhmm[:2]) * 60 + int(hhmm[3:5])
                except (ValueError, IndexError):
                    return 0

            p_min = _to_min(seal_hm)
            followers_20m = [
                f
                for f in lu_sorted[1:]
                if 0 <= (_to_min(str(f.get("first_seal_time") or "15:00")[:5]) - p_min) <= 25
            ]

            pts = tl_by_sec.get(th) or []
            sec_delta_15m: float | None = None
            if len(pts) >= 3:
                before = [p["avg_pct"] for p in pts if _to_min(p["tick_time"]) <= p_min]
                after = [
                    p["avg_pct"]
                    for p in pts
                    if p_min < _to_min(p["tick_time"]) <= p_min + 20
                ]
                if before and after:
                    sec_delta_15m = round(max(after) - before[-1], 2)

            if len(followers_20m) >= 2 or (sec_delta_15m is not None and sec_delta_15m >= 0.8):
                role_verdict = "真·阵眼带动龙"
            elif len(followers_20m) >= 1:
                role_verdict = "早盘共振先锋"
            else:
                role_verdict = "独立领涨(带动偏弱)"

            events.append(
                {
                    "theme": th,
                    "symbol": pioneer["symbol"],
                    "name": pioneer["name"],
                    "continuous_boards": int(pioneer.get("continuous_boards") or 1),
                    "first_seal_time": seal_hm,
                    "followers_20m_count": len(followers_20m),
                    "followers_names": [f["name"] for f in followers_20m[:4]],
                    "total_theme_lu": len(lu_list),
                    "sector_delta_15m_pct": sec_delta_15m,
                    "verdict": role_verdict,
                    "summary": (
                        f"{pioneer['name']} 于 {seal_hm} 率先封板，25分钟内带动 {len(followers_20m)} 只同主线助攻涨停"
                        + (f"（板块联动推升 {sec_delta_15m:+.2f}%）" if sec_delta_15m is not None else "")
                    ),
                }
            )

        events.sort(
            key=lambda x: (x["followers_20m_count"] * 3 + x["total_theme_lu"]), reverse=True
        )
        return events

    def _detect_panic_reversals(
        self,
        limit_up_pool: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
        ind_map: dict[str, str],
        quote_map: dict[str, Any],
    ) -> list[dict[str, Any]]:
        micro_map = self._universe.get_microstructure_map()
        lu_syms = {it["symbol"]: it for it in limit_up_pool}
        hits: list[dict[str, Any]] = []

        for sym, q in quote_map.items():
            if q.price <= 0 or q.prev_close <= 0 or q.low <= 0 or "ST" in (q.name or "").upper():
                continue
            if q.amount < 2e8:
                continue
            low_pct = (q.low - q.prev_close) / q.prev_close * 100.0
            rebound_pct = (q.price - q.low) / q.low * 100.0
            m = micro_map.get(sym)
            dist_vwap = m.dist_vwap_pct if m else 0.0

            if low_pct <= -5.0 and rebound_pct >= 8.0 and q.pct_chg >= 1.5 and dist_vwap >= -0.3:
                lu_it = lu_syms.get(sym)
                tag = "地天反核封板" if lu_it else "深水反核大长腿"
                th = (sym_concepts.get(sym) or [ind_map.get(sym, "A股")])[0]
                hits.append(
                    {
                        "symbol": sym,
                        "name": q.name or sym,
                        "theme": normalize_theme_name(th),
                        "low_pct": round(low_pct, 2),
                        "pct_chg": round(q.pct_chg, 2),
                        "rebound_amplitude_pct": round(rebound_pct, 2),
                        "amount_yi": round(q.amount / 1e8, 2),
                        "tag": tag,
                        "is_limit_up": lu_it is not None,
                    }
                )
        hits.sort(key=lambda x: (1 if x["is_limit_up"] else 0, x["rebound_amplitude_pct"]), reverse=True)
        return hits

    async def _load_index_1m_curve(
        self, target_td: str, *, is_historical: bool
    ) -> list[dict[str, Any]]:
        """加载上证指数 1m 归一化涨幅曲线（修复 count=260 与 dict 读取）。"""
        try:
            archived = await self._lake.run_async(
                self._lake.get_intraday_focus_bars, target_td, ["000001.SH"]
            )
            if archived.get("000001.SH"):
                return [
                    {"hhmm": b["hhmm"], "pct": b["pct_chg"], "price": b["close"]}
                    for b in archived["000001.SH"]
                ]
        except Exception:  # noqa: BLE001
            pass

        if is_historical:
            return []

        idx_cache_key = f"replay:idx_1m:{target_td}"
        cached = await self._cache.get(idx_cache_key)
        if cached is not None:
            return cached

        try:
            bars, _ = await asyncio.wait_for(
                self._router.fetch_period_bars("000001.SH", period="1m", count=260, is_index=True),
                timeout=5.5,
            )
            if not bars:
                return []
            day_dates = sorted(
                {
                    str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10]
                    for b in bars
                    if _bar_field(b, "time")
                }
            )
            latest_d = day_dates[-1] if day_dates else target_td
            filtered = [
                b
                for b in bars
                if str(_bar_field(b, "time", "")).strip().replace("T", " ")[:10] == latest_d
                and float(_bar_field(b, "close", 0.0) or 0.0) > 0
            ]
            if not filtered:
                return []
            q_idx = self._universe.get_latest_quotes_map().get("000001.SH")
            ref_prev = (
                float(q_idx.prev_close)
                if (q_idx and q_idx.prev_close > 0)
                else float(_bar_field(filtered[0], "open", 0.0) or _bar_field(filtered[0], "close", 0.0))
            )
            by_hh: dict[str, dict[str, Any]] = {}
            for b in filtered:
                hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
                if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                    continue
                if hhmm == "13:00":
                    hhmm = "13:01"
                c_px = float(_bar_field(b, "close", 0.0) or 0.0)
                by_hh[hhmm] = {
                    "hhmm": hhmm,
                    "pct": round((c_px - ref_prev) / ref_prev * 100.0, 2) if ref_prev > 0 else 0.0,
                    "price": round(c_px, 2),
                }
            out = [by_hh[k] for k in sorted(by_hh.keys())]
            if out:
                await self._cache.set(idx_cache_key, out, ttl_seconds=60.0)
            return out
        except Exception:  # noqa: BLE001
            return []

    # =========================================================================
    # 7. 六维高辨识度核心观察股 + 一票一策定量三情景推演剧本
    # =========================================================================
    async def _build_six_dim_watch_pool(
        self,
        *,
        target_td: str,
        sentiment_summary: dict[str, Any],
        limit_up_pool: list[dict[str, Any]],
        broken_pool: list[dict[str, Any]],
        dual_sectors: list[dict[str, Any]],
        stock_flow_map: dict[str, dict[str, Any]],
        lhb_profiles: dict[str, dict[str, Any]],
        hot_rows: list[dict[str, Any]],
        takeover_events: list[dict[str, Any]],
        resonance_events: list[dict[str, Any]],
        abnormal_radar: list[dict[str, Any]],
        sym_concepts: dict[str, list[str]],
        ind_map: dict[str, str],
        quote_map: dict[str, Any],
    ) -> list[dict[str, Any]]:
        micro_map = self._universe.get_microstructure_map()
        hot_map = {r["symbol"]: r for r in hot_rows}
        takeover_syms = {e["challenger_symbol"]: e for e in takeover_events}
        resonance_syms = {e["symbol"]: e for e in resonance_events}
        abnormal_map = {a["symbol"]: a for a in abnormal_radar}
        sector_rank_map = {s["theme"]: idx for idx, s in enumerate(dual_sectors[:25], start=1)}

        cands_map: dict[str, dict[str, Any]] = {}

        def _add_cand(sym: str, base_info: dict[str, Any]) -> None:
            if not sym or sym in cands_map:
                return
            nm = str(base_info.get("name") or sym)
            if "ST" in nm.upper() or "退市" in nm:
                return
            cands_map[sym] = base_info

        for it in limit_up_pool[:20]:
            _add_cand(it["symbol"], {**it, "pool_tag": "limit_up"})
        for e in takeover_events[:5]:
            sym = e["challenger_symbol"]
            if sym not in cands_map:
                q = quote_map.get(sym)
                _add_cand(
                    sym,
                    {
                        "symbol": sym,
                        "name": e["challenger_name"],
                        "theme": e["theme"],
                        "continuous_boards": e["challenger_boards"],
                        "price": q.price if q else 0.0,
                        "pct_chg": q.pct_chg if q else 10.0,
                        "pool_tag": "takeover",
                    },
                )
        for it in broken_pool[:6]:
            if float(it.get("amount") or 0.0) >= 4e8:
                _add_cand(it["symbol"], {**it, "pool_tag": "broken_w2s"})
        top_flows = sorted(
            stock_flow_map.values(), key=lambda x: float(x.get("main_net_inflow") or 0.0), reverse=True
        )[:12]
        for sf in top_flows:
            if float(sf.get("main_net_inflow") or 0.0) >= 1.5e8 and float(sf.get("pct_chg") or 0.0) >= 2.0:
                _add_cand(sf["symbol"], {**sf, "pool_tag": "capacity_flow"})
        for h in hot_rows[:15]:
            if float(h.get("pct_chg") or 0.0) >= 3.0:
                _add_cand(h["symbol"], {**h, "pool_tag": "hot_surge"})

        if not cands_map:
            return []

        cand_syms = list(cands_map.keys())
        gene_map = await self._lake.run_async(self._lake.get_stock_gene_map, cand_syms)

        # 读取个股新闻催化 + 主题新闻催化 + 公告排雷（打破全员固定 58 分的平坦化）
        news_hits: dict[str, list[str]] = defaultdict(list)
        theme_news_cnt: dict[str, int] = defaultdict(int)
        if self._news is not None:
            try:
                feed = await self._news.get_news_feed(limit=80)
                for art in (feed.get("items") or []):
                    if art.get("sentiment") == "bearish":
                        continue
                    imp = art.get("importance") or "C"
                    for s_sym in (art.get("symbols") or []):
                        if s_sym in cands_map and imp in ("S", "A", "B"):
                            news_hits[s_sym].append(str(art.get("title") or "")[:36])
                    if imp in ("S", "A"):
                        for th_n in (art.get("themes") or []):
                            theme_news_cnt[normalize_theme_name(str(th_n))] += 1
            except Exception:  # noqa: BLE001
                pass

        red_risk_syms: set[str] = set()
        yellow_risk_syms: set[str] = set()
        try:
            async with self._db.read_session() as sess:
                ann_rows = (
                    await sess.execute(
                        select(CorporateAnnouncement.symbol, CorporateAnnouncement.risk_level).where(
                            CorporateAnnouncement.symbol.in_(cand_syms),
                            CorporateAnnouncement.risk_level.in_(("red", "yellow")),
                        )
                    )
                ).all()
            for s_sym, r_lvl in ann_rows:
                if r_lvl == "red":
                    red_risk_syms.add(str(s_sym))
                elif r_lvl == "yellow":
                    yellow_risk_syms.add(str(s_sym))
        except Exception:  # noqa: BLE001
            pass

        stage_str = str(sentiment_summary.get("stage") or "混沌震荡")
        sent_score = float(sentiment_summary.get("score") or 50.0)

        scored: list[dict[str, Any]] = []
        for sym, info in cands_map.items():
            if sym in red_risk_syms:
                continue
            q = quote_map.get(sym)
            m = micro_map.get(sym)
            price = float(q.price) if (q and q.price > 0) else float(info.get("price") or 0.0)
            pct = round(float(q.pct_chg) if (q and q.price > 0) else float(info.get("pct_chg") or 0.0), 2)
            amount = float(q.amount) if (q and q.amount > 0) else float(info.get("amount") or 0.0)
            mv_yi = round(float(q.circ_mv) / 1e8, 1) if (q and q.circ_mv and q.circ_mv > 1e6) else 0.0
            norm = normalize_symbol(sym)
            is_20cm = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            theme = normalize_theme_name(
                str(info.get("theme") or (sym_concepts.get(sym) or [ind_map.get(sym, "A股")])[0])
            )
            boards = int(info.get("continuous_boards") or 0)
            sf = stock_flow_map.get(sym) or {}
            main_net = float(sf.get("main_net_inflow") or 0.0)
            main_ratio = float(sf.get("main_net_ratio") or 0.0)
            lhb = lhb_profiles.get(sym)
            hot = hot_map.get(sym)
            gene = gene_map.get(sym)
            abn = abnormal_map.get(sym)
            takeover = takeover_syms.get(sym)
            resonance = resonance_syms.get(sym)

            # 1) 梯队周期（25%）
            d_echelon = 42.0
            if boards >= 3:
                d_echelon += min(36.0, boards * 9.5)
            elif boards == 2:
                d_echelon += 22.0
            elif boards == 1:
                d_echelon += 14.0
            if takeover:
                d_echelon += 15.0
            if resonance and resonance["verdict"] == "真·阵眼带动龙":
                d_echelon += 12.0
            if abn and abn["risk_level"] == "danger":
                d_echelon -= 22.0
            elif abn and abn["is_suppressing"]:
                d_echelon += 8.0
            d_echelon = max(5.0, min(100.0, d_echelon))

            # 2) 资金承接（20%）
            seal_yi = float(info.get("seal_amount") or 0.0) / 1e8
            d_capital = 44.0
            if main_net > 0:
                d_capital += min(32.0, main_net / 1e8 * 9.5)
            elif main_net < -3e7:
                d_capital -= min(30.0, abs(main_net) / 1e8 * 10.0)
            if main_ratio >= 8.0:
                d_capital += 10.0
            if seal_yi >= 0.8:
                d_capital += min(18.0, seal_yi * 6.5)
            if m is not None and m.above_vwap_ratio >= 0.75:
                d_capital += 7.0
            d_capital = max(5.0, min(100.0, d_capital))

            # 3) 龙虎席位（20%）
            d_lhb = 50.0
            if lhb is not None:
                d_lhb = max(10.0, min(100.0, 62.0 + float(lhb["score_adj"]) * 1.8))

            # 4) 人气与股性基因（15%）
            d_pop = 38.0
            if hot is not None:
                rk = int(hot["rank"])
                d_pop += max(6.0, 44.0 - rk * 0.55)
                if int(hot.get("rank_change") or 0) >= 15:
                    d_pop += 14.0
            if gene is not None:
                d_pop += min(24.0, float(gene.get("gene_score") or 0.0) * 0.28)
            d_pop = max(5.0, min(100.0, d_pop))

            # 5) 板块带动（10%）
            sec_rk = sector_rank_map.get(theme)
            d_sector = (94.0 - sec_rk * 2.8) if sec_rk is not None else (74.0 if resonance else (60.0 if takeover else 46.0))
            d_sector = max(20.0, min(100.0, d_sector))

            # 6) 消息催化与排雷（10%，综合个股消息+题材热度+黄灯扣分，消除全员 58）
            c_news = news_hits.get(sym) or []
            th_n_hits = theme_news_cnt.get(theme, 0)
            d_catalyst = 46.0 + min(34.0, len(c_news) * 18.0) + min(18.0, th_n_hits * 6.0)
            if hot is not None and int(hot.get("rank_change") or 0) >= 20:
                d_catalyst += 8.0
            if sym in yellow_risk_syms:
                d_catalyst -= 15.0
            d_catalyst = max(20.0, min(100.0, d_catalyst))

            total_score = round(
                d_echelon * 0.25
                + d_capital * 0.20
                + d_lhb * 0.20
                + d_pop * 0.15
                + d_sector * 0.10
                + d_catalyst * 0.10,
                1,
            )

            if takeover:
                tactical_role = f"卡位新核心({boards}板)"
            elif boards >= 3:
                tactical_role = f"空间总龙({boards}板)"
            elif is_20cm and (boards >= 1 or pct >= 10.0):
                tactical_role = "20cm 辨识度先锋"
            elif info.get("pool_tag") == "broken_w2s":
                tactical_role = "烂板弱转强备选"
            elif mv_yi >= 150.0 or amount >= 18e8 or info.get("pool_tag") == "capacity_flow":
                tactical_role = "容量资金核心中军"
            elif boards == 2:
                tactical_role = "主线换手晋级龙(2板)"
            else:
                tactical_role = "主线人气核心"

            badges: list[str] = []
            if resonance:
                badges.append(resonance["verdict"])
            if takeover:
                badges.append(takeover["type"])
            if lhb:
                badges.append(lhb["profile_tag"])
            if hot and int(hot["rank"]) <= 80:
                rc = int(hot.get("rank_change") or 0)
                badges.append(f"人气#{hot['rank']}" + (f"(↑{rc})" if rc > 0 else ""))
            if gene and gene.get("gene_tag"):
                badges.append(gene["gene_tag"].split("(")[0])
            if abn and abn["risk_level"] in ("danger", "warn"):
                badges.append(abn["status_tag"])
            if c_news:
                badges.append("消息催化命中")

            scenarios = self._build_next_day_scenarios(
                name=str(info.get("name") or (q.name if q else sym)),
                tactical_role=tactical_role,
                theme=theme,
                boards=boards,
                is_20cm=is_20cm,
                price=price,
                amount_yi=round(amount / 1e8, 2),
                main_net_yi=round(main_net / 1e8, 2),
                hot_rank=int(hot["rank"]) if hot else None,
                stage_str=stage_str,
                sent_score=sent_score,
                lhb=lhb,
                abn=abn,
                takeover=takeover,
            )

            scored.append(
                {
                    "symbol": sym,
                    "name": str(info.get("name") or (q.name if q else sym)),
                    "theme": theme,
                    "tactical_role": tactical_role,
                    "recognition_score": total_score,
                    "price": round(price, 2),
                    "pct_chg": pct,
                    "continuous_boards": boards,
                    "amount_yi": round(amount / 1e8, 2),
                    "main_net_yi": round(main_net / 1e8, 2),
                    "hot_rank": int(hot["rank"]) if hot else None,
                    "hot_rank_change": int(hot.get("rank_change") or 0) if hot else None,
                    "lhb_tag": lhb["profile_tag"] if lhb else None,
                    "badges": badges[:5],
                    "dimension_scores": {
                        "echelon_cycle": round(d_echelon, 1),
                        "capital_strength": round(d_capital, 1),
                        "lhb_seat": round(d_lhb, 1),
                        "popularity_gene": round(d_pop, 1),
                        "sector_drive": round(d_sector, 1),
                        "catalyst_risk": round(d_catalyst, 1),
                    },
                    "news_catalysts": c_news[:2],
                    "scenarios": scenarios,
                }
            )

        scored.sort(key=lambda x: x["recognition_score"], reverse=True)
        return scored[:12]

    def _build_next_day_scenarios(
        self,
        *,
        name: str,
        tactical_role: str,
        theme: str,
        boards: int,
        is_20cm: bool,
        price: float,
        amount_yi: float,
        main_net_yi: float,
        hot_rank: int | None,
        stage_str: str,
        sent_score: float,
        lhb: dict[str, Any] | None,
        abn: dict[str, Any] | None,
        takeover: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """一票一策生成次日定量三情景条件推演剧本（融合具体价位、成交体量、龙虎榜、监管与情绪温度）。"""
        stop_ref = round(price * (0.955 if not is_20cm else 0.935), 2) if price > 0 else 0.0
        strong_open_px = round(price * (1.025 if not is_20cm else 1.035), 2) if price > 0 else 0.0
        weak_open_px = round(price * 0.965, 2) if price > 0 else 0.0
        auction_amt_req = round(max(0.15, amount_yi * 0.065), 2) if amount_yi > 0 else 0.3

        notes: list[str] = []
        if lhb:
            notes.append(f"席位:{lhb['profile_tag']}")
        if abn and abn["risk_level"] in ("danger", "warn"):
            notes.append(f"监管:{abn['status_tag']}")
        if hot_rank and hot_rank <= 50:
            notes.append(f"人气#{hot_rank}")
        if main_net_yi >= 1.0:
            notes.append(f"今日主力+{main_net_yi:.1f}亿")
        ctx_suffix = f"（{' · '.join(notes)}）" if notes else ""

        pos_hint = (
            f"单票上限 ≤ 8%（{stage_str} {sent_score:.0f}分·冰点/高危严控仓）"
            if (sent_score < 35 or (abn and abn["risk_level"] == "danger"))
            else (
                f"单票 15%~20%（{stage_str}·顺势聚焦）"
                if sent_score >= 60
                else f"单票 10%~15%（{stage_str}·分批博弈）"
            )
        )

        if "中军" in tactical_role:
            return {
                "position_hint": pos_hint,
                "strong": {
                    "label": "超预期强攻剧本",
                    "trigger": f"竞价站稳 {price:.2f}~{strong_open_px:.2f} 元（0%~+2.5%）、竞价额 ≥{auction_amt_req:.2f}亿，开盘 15m 稳居 VWAP 上方且【{theme}】前排加强",
                    "action": f"沿 VWAP 上方顺势低吸或持有格局，严禁偏离均价线 >+3.5% 脉冲追高{ctx_suffix}",
                },
                "divergence": {
                    "label": "良性分歧低吸剧本",
                    "trigger": f"早盘随板块回踩 {stop_ref:.2f}~{price:.2f} 元区间缩量企稳、10:00 后重新站回 VWAP 且主力未持续砸盘",
                    "action": f"分批承接做趋势波段，硬止损严格锚定 {stop_ref:.2f} 元或日线 MA10",
                },
                "weak": {
                    "label": "走弱证伪规避剧本",
                    "trigger": f"低开破 {weak_open_px:.2f} 元或放量被压制在 VWAP 下方，且【{theme}】主力净流出扩大",
                    "action": "放弃买入；持仓反抽均价线不过果断减仓防退潮补跌",
                },
            }

        if "弱转强" in tactical_role:
            return {
                "position_hint": pos_hint,
                "strong": {
                    "label": "真·弱转强确认剧本",
                    "trigger": f"09:25 竞价高开 ≥{strong_open_px:.2f} 元(+2%以上) 且竞价额 ≥{auction_amt_req:.2f}亿、09:20 无撤单跳水，开盘 5m 放量突破开盘前高",
                    "action": f"确认为分歧转一致弱转强，可半路/回封确认，止损位死守当日开盘最低价{ctx_suffix}",
                },
                "divergence": {
                    "label": "水下洗盘承接剧本",
                    "trigger": f"平开或小低开在 {weak_open_px:.2f}~{price:.2f} 元区间不核按钮，且【{theme}】有前排封板带动回流翻红",
                    "action": "仅在放量站稳 VWAP 翻红时轻仓试错，绝不在水下左侧接飞刀",
                },
                "weak": {
                    "label": "不及预期核按钮规避",
                    "trigger": f"竞价低开破 {weak_open_px:.2f} 元(-3.5%以下) 或开盘直线下杀失守均价线",
                    "action": "坚决放弃接力，防昨日炸板筹码踩踏出逃",
                },
            }

        if takeover:
            old_nm = takeover["old_leader_name"]
            return {
                "position_hint": pos_hint,
                "strong": {
                    "label": f"卡位确立加速剧本（锚定 {old_nm} 反馈）",
                    "trigger": f"竞价高开至 {strong_open_px:.2f} 元上方(+2.5%~+6.5%)、竞价额 ≥{auction_amt_req:.2f}亿，且旧高标 {old_nm} 未出现恶劣核按钮拖累【{theme}】",
                    "action": f"完成换手分歧后回封或沿 VWAP 承接可博弈新周期龙头身位{ctx_suffix}",
                },
                "divergence": {
                    "label": "换手洗盘检验剧本",
                    "trigger": f"高开回踩 {stop_ref:.2f}~{price:.2f} 元区间换手承接，板块中军保持红盘",
                    "action": "等分时首次缩量回踩 VWAP 企稳拐头再介入，严控仓位",
                },
                "weak": {
                    "label": "卡位证伪规避剧本",
                    "trigger": f"低开破 {weak_open_px:.2f} 元或旧高标 {old_nm} 跌停按死带崩【{theme}】",
                    "action": f"卡位逻辑证伪（当前情绪 {stage_str} {sent_score:.0f}分），直接放弃接力",
                },
            }

        open_hi = round(price * (1.065 if not is_20cm else 1.09), 2) if price > 0 else 0.0
        return {
            "position_hint": pos_hint,
            "strong": {
                "label": f"超预期晋级剧本({boards}→{boards + 1}板)" if boards >= 1 else "超预期放量强攻剧本",
                "trigger": f"09:25 竞价落在 {strong_open_px:.2f}~{open_hi:.2f} 元（竞价额 ≥{auction_amt_req:.2f}亿、非缩量顶死一字），【{theme}】有同梯队助攻",
                "action": f"开盘充分换手不破 VWAP 可博弈晋级确认；若缩量一字买不到，切同主线 20cm/中军套利{ctx_suffix}",
            },
            "divergence": {
                "label": "换手分歧承接剧本",
                "trigger": f"平开或冲高回落消化获利盘，但守住 {stop_ref:.2f} 元且【{theme}】无炸板潮扩散",
                "action": "等待盘中首次缩量回踩 VWAP 企稳或放量分歧转一致节点再出手",
            },
            "weak": {
                "label": "退潮/监管证伪规避",
                "trigger": f"竞价低开破 {weak_open_px:.2f} 元、盘中冲高主力大单持续净流出、或【{theme}】前排集体炸板",
                "action": f"果断放弃（当前情绪 {stage_str} {sent_score:.0f}分）；持仓跌破 VWAP 反抽无力及时兑现",
            },
        }
