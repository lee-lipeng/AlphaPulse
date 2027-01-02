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
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import delete, select

from app.engines.lhb_dynamics_common import distinct_seat_trades
from app.engines.sector_linkage import SectorLinkageEngine
from app.engines.universe import MarketUniverseEngine
from app.operations.scope import observing
from app.providers.router import AllProvidersFailedError, DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    LhbBranchLabel,
    LhbBranchStat,
    LhbSeatDetail,
)

if TYPE_CHECKING:
    from app.core.policy_registry import PolicyRegistry
    from app.engines.lhb_dynamics import LhbDynamicsEngine

from .sentiment_replay_common import _INITIAL_EDITABLE_SEAT_SEEDS as _INITIAL_EDITABLE_SEAT_SEEDS
from .sentiment_replay_common import _LHASA_KEYWORDS as _LHASA_KEYWORDS
from .sentiment_replay_common import classify_lhb_branch as classify_lhb_branch
from .sentiment_replay_genes import SentimentReplayEngineGenesMixin
from .sentiment_replay_sectors import SentimentReplayEngineSectorsMixin
from .sentiment_replay_watch import SentimentReplayEngineWatchMixin


class SentimentReplayEngine(
    SentimentReplayEngineGenesMixin,
    SentimentReplayEngineSectorsMixin,
    SentimentReplayEngineWatchMixin,
):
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
        policy_registry: PolicyRegistry | None = None,
        lhb_dynamics_engine: LhbDynamicsEngine | None = None,
    ) -> None:
        self._policy = policy_registry
        self._lhb_dynamics = lhb_dynamics_engine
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
        """仅查询标签。清空标签后不应由读取操作重新写入。"""
        cached = await self._cache.get("replay:branch_labels")
        if cached is not None:
            return cached

        async with self._db.read_session() as sess:
            rows = (await sess.scalars(select(LhbBranchLabel).order_by(LhbBranchLabel.id.asc()))).all()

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
        await self._cache.delete("lhb:custom_labels")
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
        await self._cache.delete("lhb:custom_labels")
        await self._cache.invalidate_prefix("replay:lhb_profiles:")
        await self._cache.invalidate_prefix("replay:post_market:")
        return True

    async def _fetch_branch_stats(self, period: str, limit: int) -> list[dict[str, Any]]:
        """仅读取数据源，不叠加个人标签或写入统计库。"""
        em = self._router.get_provider("eastmoney")
        rows: list[dict[str, Any]] = []
        if em is not None and hasattr(em, "fetch_active_branch_stats_fast"):
            try:
                rows = await em.fetch_active_branch_stats_fast(period=period, limit=limit)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取东财活跃营业部统计失败: {exc}")
        return rows

    async def sync_active_branch_stats(self, period: str = "近一月", limit: int = 300) -> dict[str, Any]:
        """同步东财活跃营业部胜率与上榜统计，并关联本机标签。"""
        rows = await self._fetch_branch_stats(period, limit)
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

        if not rows and auto_sync_if_empty and not observing.get():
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
        values = list(stat_map.values())
        if not values and observing.get():
            values = await self._cache.get_or_swr(
                "replay:branch_stats:read", lambda: self._fetch_branch_stats("近一月", 300),
                ttl_seconds=600.0, stale_ttl_seconds=3600.0,
            )
        rows = sorted(
            values,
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
        # 复盘只取前 12 只，席位页取前 15 只。只读结果也不能短路后续作业的落库。
        cache_key = f"replay:lhb_profiles:{td}:{observing.get()}:{','.join(target_syms)}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached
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
        if missing:
            sem = asyncio.Semaphore(4)
            day = date.fromisoformat(td)

            async def _fetch_one(it: dict[str, Any]) -> tuple[dict, dict, str]:
                async with sem:
                    try:
                        res, source = await self._router.fetch_lhb_details(it["symbol"], day)
                        return it, res, source
                    except AllProvidersFailedError:
                        return it, {}, ""

            fetched = await asyncio.gather(*[_fetch_one(it) for it in missing])
            to_save: list[LhbSeatDetail] = []
            now_utc = datetime.now(UTC)
            for it, detail, source in fetched:
                sym = it["symbol"]
                nm = str(it.get("name") or sym)
                for side in ("buy", "sell"):
                    rank_idx = 0
                    for row in detail.get(side) or []:
                        bname = str(row.get("branch_name") or "").strip()
                        if not bname:
                            continue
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
                            source=source,
                            explanation=str(row.get("explanation") or it.get("reason") or "")[:512],
                            is_3day_list=bool(row.get("is_3day_list", it.get("is_3day_list", False))),
                            seat_category=cat,
                            seat_label=lbl[:64],
                            buy_amount=float(row["buy_amount"]),
                            sell_amount=float(row["sell_amount"]),
                            net_amount=float(row["net_amount"]),
                            updated_at=now_utc,
                        )
                        to_save.append(obj)
                        existing_rows[sym].append(obj)

            if to_save and not observing.get():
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
        await self._profile_daily_seats(
            dedup_items, branch_stats, custom_labels, existing_rows, profiles, td
        )

        if profiles and len(profiles) == len(target_syms):
            await self._cache.set(cache_key, profiles, ttl_seconds=600.0, stale_ttl_seconds=3600.0)
        return profiles

    async def _profile_daily_seats(
        self,
        dedup_items: list[dict[str, Any]],
        branch_stats,
        custom_labels,
        existing_rows: dict[str, list[LhbSeatDetail]],
        profiles: dict[str, dict[str, Any]],
        td,
    ) -> None:
        for it in dedup_items:
            sym = it["symbol"]
            raw_seats = existing_rows.get(sym) or []
            if not raw_seats:
                continue

            # 严禁按名称去重吞掉同股多个「机构专用/沪深股通专用」席位，仅对普通营业部按名称防重
            dedup_side: dict[str, list[dict[str, Any]]] = {"buy": [], "sell": []}
            for side in ("buy", "sell"):
                seen_b: set[str] = set()
                side_rows = sorted(
                    [s for s in raw_seats if s.side == side],
                    key=lambda x: (x.rank, -(x.buy_amount if side == "buy" else x.sell_amount)),
                )
                for s in side_rows:
                    bname = str(s.branch_name or "").strip()
                    if not bname:
                        continue
                    is_multi_seat = any(
                        k in bname for k in ("机构专用", "沪股通专用", "深股通专用")
                    )
                    if not is_multi_seat:
                        if bname in seen_b:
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
            all_seats = list(distinct_seat_trades(
                (side, (r["branch_name"], r["buy_amount"], r["sell_amount"]), r)
                for side, seats in dedup_side.items() for r in seats
            ))

            buy_total = sum(max(0.0, s["buy_amount"]) for s in buy_seats) or 1.0
            inst_net = sum(
                s["net_amount"] for s in all_seats if s["seat_category"] == "institution"
            )
            hot_net = sum(
                s["net_amount"]
                for s in all_seats
                if s["seat_category"] in ("locked_hot_money", "pioneer_hot_money")
            )
            locked_buy = sum(
                s["buy_amount"] for s in buy_seats if s["seat_category"] == "locked_hot_money"
            )
            pioneer_buy = sum(
                s["buy_amount"] for s in buy_seats if s["seat_category"] == "pioneer_hot_money"
            )
            quant_buy = sum(s["buy_amount"] for s in buy_seats if s["seat_category"] == "quant_hf")
            quant_net = sum(s["net_amount"] for s in all_seats if s["seat_category"] == "quant_hf")
            lhasa_buy = sum(
                s["buy_amount"] for s in buy_seats if s["seat_category"] == "lhasa_retail"
            )
            lhasa_cnt = sum(1 for s in buy_seats if s["seat_category"] == "lhasa_retail")
            north_net = sum(
                s["net_amount"] for s in all_seats if s["seat_category"] == "northbound"
            )

            quant_ratio = round(quant_buy / buy_total * 100.0, 1)
            lhasa_ratio = round(lhasa_buy / buy_total * 100.0, 1)
            inst_buy = sum(
                s["buy_amount"] for s in buy_seats if s["seat_category"] == "institution"
            )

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
                risk_flags.append(
                    f"买五中拉萨席位占 {lhasa_ratio:.0f}%({lhasa_cnt}席)，筹码偏散谨防次日核按钮"
                )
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
                risk_flags.append(
                    f"含高频量化/做T席位({quant_ratio:.0f}%)，盘中脉冲易伴随做 T 砸盘"
                )
            if inst_buy >= 2e7 and inst_net < 0:
                risk_flags.append("机构席位多空分歧明显（有买有卖）")

            highlight_seats = [
                f"{s['seat_label']}({s['buy_wan']:.0f}万)"
                for s in buy_seats
                if s["seat_category"] != "normal_branch"
            ][:4]

            disclosure = raw_seats[0]
            source = disclosure.source
            provider = self._router.get_provider(source)
            profiles[sym] = {
                "symbol": sym,
                "name": str(it.get("name") or sym),
                "trade_date": td,
                "source": source,
                "source_name": getattr(provider, "short_name", "") or source,
                "is_3day_list": disclosure.is_3day_list,
                "reason": disclosure.explanation,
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
                    {
                        k: v
                        for k, v in s.items()
                        if k not in ("buy_amount", "sell_amount", "net_amount")
                    }
                    for s in buy_seats
                ],
                "sell_seats": [
                    {
                        k: v
                        for k, v in s.items()
                        if k not in ("buy_amount", "sell_amount", "net_amount")
                    }
                    for s in sell_seats
                ],
            }

            # v4.0 注入动态席位五态行为概率预测与协同/毒药图谱修正
            lhb_dyn = getattr(self, "_lhb_dynamics", None)
            if lhb_dyn is not None:
                try:
                    fc = await lhb_dyn.forecast_stock_next_day(
                        sym,
                        trade_date=td,
                        buy_seats=buy_seats,
                        sell_seats=sell_seats,
                    )
                    if fc.get("has_lhb_data"):
                        profiles[sym]["next_day_forecast"] = fc
                        dyn_adj = float(fc.get("dynamics_score_adj") or 0.0)
                        profiles[sym]["score_adj"] = round(score_adj * 0.55 + dyn_adj * 0.45, 1)
                        if fc.get("risk_level") == "danger" and fc.get("tactical_counterplay"):
                            profiles[sym]["risk_flags"].append(
                                str(fc["tactical_counterplay"])[:120]
                            )
                except Exception:  # noqa: BLE001
                    pass
