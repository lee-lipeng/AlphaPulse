"""盘中板块联动分时对比、带动性/防诱多诊断与资金进攻退潮雷达引擎（SectorLinkageEngine）。

核心职责（严守零付费公开数据源 & Zero-Fake 零伪造数据红线）：
1. 盘中时间轴采集（capture_intraday_timeline_frame）：
   - 复用全市场 5,300+ 快照与东财/新浪双源行业+概念资金流，每分钟落盘板块强弱轨迹与盘中情绪微观曲线；
   - 同步东财全网人气榜并批量补齐真实行情涨跌幅（hot_rank_daily）。
2. 板块联动与五类角色分时对比舱（get_sector_compare_cockpit）：
   - 自动拆分同主线五类角色（前排情绪龙 / 百亿容量中军 / 20cm 弹性套利 / 低位补涨 / 负反馈拖累锚）；
   - 并发拉取核心角色 1m 分时（TDX TCP / 东财 / 腾讯故障切换 + 12s 内存缓存，盘后/历史日优先 DuckDB 归档）；
   - 支持历史交易日真实收盘截面还原，绝不拿今日实时价串位历史复盘；
   - 输出板块整体带动性 5 维评分（0~100，无成分股时如实返回 null）与 5 大拉高诱多/主力出货红灯诊断。
3. 盘中资金进攻 vs 退潮双翼雷达（get_intraday_radar）：
   - 全天板块强度分时赛跑、进攻/退潮双翼、实时跷跷板检测、电风扇轮动强度、
     盘中情绪微观分时曲线、与官方四池严格对齐的负反馈监控墙、全网人气飙升榜、竞价板块矩阵及场景化决策指引。
"""
from __future__ import annotations

import asyncio
import statistics
import time as time_mod
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import push2_cooldown_guard
from app.core.symbol import (
    calc_limit_prices,
    normalize_theme_name,
)
from app.engines.universe import (
    MarketUniverseEngine,
    is_noise_concept,
)
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import SecurityConcept

from .sector_linkage_auction import SectorLinkageEngineAuctionMixin
from .sector_linkage_common import _SINA_INDUSTRY_ALIAS_MAP as _SINA_INDUSTRY_ALIAS_MAP
from .sector_linkage_common import _bar_field as _bar_field
from .sector_linkage_common import _circ_mv_yi as _circ_mv_yi
from .sector_linkage_common import _extract_hhmm as _extract_hhmm
from .sector_linkage_common import _order_book_pressure as _order_book_pressure
from .sector_linkage_common import _pearson as _pearson
from .sector_linkage_common import sector_flow_cache_key
from .sector_linkage_compare import SectorLinkageEngineCompareMixin
from .sector_linkage_history import SectorLinkageEngineHistoryMixin
from .sector_linkage_radar import SectorLinkageEngineRadarMixin
from .sector_linkage_timeline import SectorLinkageEngineTimelineMixin


class SectorLinkageEngine(
    SectorLinkageEngineHistoryMixin,
    SectorLinkageEngineCompareMixin,
    SectorLinkageEngineTimelineMixin,
    SectorLinkageEngineRadarMixin,
    SectorLinkageEngineAuctionMixin,
):
    """盘中板块联动分时对比、防诱多诊断与资金进攻退潮雷达引擎。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        universe_engine: MarketUniverseEngine,
        short_term_engine: Any = None,
        intraday_strategy_engine: Any = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._universe = universe_engine
        self._short_term = short_term_engine
        self._intraday = intraday_strategy_engine

        self._last_capture_slot: tuple[str, str] | None = None
        self._prev_hot_ranks: dict[str, int] = {}
        self._capture_lock = asyncio.Lock()
        # 停牌/退市/无活跃快照标的的负面短缓存：symbol -> expires_at_mono，防止重复打穿全部实时源
        self._empty_spot_until: dict[str, float] = {}

    # =========================================================================
    # 基础上下文与多源资金流容灾读取
    # =========================================================================
    async def _load_concept_members_and_map(
        self,
    ) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, str], dict[str, str]]:
        """返回 (symbol->concepts, concept->symbols, symbol->name, symbol->industry)。"""
        cached = await self._cache.get("linkage:concept_graph")
        if cached is not None:
            return cached

        sym_concepts: dict[str, list[str]] = defaultdict(list)
        concept_syms: dict[str, list[str]] = defaultdict(list)
        name_map, ind_map = await self._universe.get_name_and_industry_maps()

        try:
            async with self._db.read_session() as sess:
                rows = (await sess.execute(select(SecurityConcept))).scalars().all()
            for r in rows:
                cname = normalize_theme_name(str(r.concept_name or "").strip())
                if not cname or is_noise_concept(cname):
                    continue
                if cname not in sym_concepts[r.symbol]:
                    sym_concepts[r.symbol].append(cname)
                if r.symbol not in concept_syms[cname]:
                    concept_syms[cname].append(r.symbol)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"加载 SecurityConcept 概念图谱跳过: {exc}")

        for sym, raw_ind in ind_map.items():
            ind = normalize_theme_name(str(raw_ind or "").strip())
            if not ind or ind in ("A股", "活跃标的", "未分类"):
                continue
            if sym not in concept_syms[ind]:
                concept_syms[ind].append(sym)
            if ind not in sym_concepts[sym]:
                sym_concepts[sym].append(ind)

        res = (dict(sym_concepts), dict(concept_syms), name_map, ind_map)
        await self._cache.set("linkage:concept_graph", res, ttl_seconds=180.0)
        return res

    def _resolve_peer_symbols(
        self, concept_name: str, concept_syms: dict[str, list[str]]
    ) -> tuple[str, list[str]]:
        """解析板块/概念成分股（内置新浪大类行业→东财细行业智能映射与后缀归一化）。"""
        if not concept_name:
            return "", []
        direct = concept_syms.get(concept_name)
        if direct:
            return concept_name, list(direct)

        # 1. 新浪大类行业与新闻催化复合标签别名映射（支持精确+包含匹配）
        aliases = _SINA_INDUSTRY_ALIAS_MAP.get(concept_name)
        if aliases:
            merged = _alias_members(aliases, concept_syms)
            if merged:
                return concept_name, merged

        # 1.5 复合斜杠/顿号标签拆词回退（如 "AI算力/芯片" -> 分别尝试 "AI算力" / "算力" / "芯片"）
        if any(sep in concept_name for sep in ("/", "·", "、")):
            tokens: list[str] = []
            for raw_tok in concept_name.replace("·", "/").replace("、", "/").split("/"):
                tok = raw_tok.strip()
                if len(tok) >= 2:
                    tokens.append(tok)
                    if tok.upper().startswith("AI") and len(tok) > 2:
                        tokens.append(tok[2:])
            merged_tok = _matching_members(tokens, concept_syms, min_name_length=2)
            if merged_tok:
                return concept_name, merged_tok

        # 2. 剥离“行业/板块/概念”后缀精确或包含匹配
        stripped = concept_name
        for suf in ("行业", "板块", "概念", "制造"):
            if stripped.endswith(suf) and len(stripped) > len(suf) + 1:
                stripped = stripped[: -len(suf)]
                break

        if stripped in concept_syms:
            return stripped, list(concept_syms[stripped])

        merged_fuzzy: list[str] = []
        seen_f: set[str] = set()
        matched_name = concept_name
        for cname, syms in concept_syms.items():
            if stripped and (stripped in cname or cname in stripped):
                if len(merged_fuzzy) == 0:
                    matched_name = cname
                for s in syms:
                    if s not in seen_f:
                        seen_f.add(s)
                        merged_fuzzy.append(s)
                if len(merged_fuzzy) >= 120:
                    break
        if merged_fuzzy:
            return (concept_name if len(merged_fuzzy) > len(concept_syms.get(matched_name, [])) else matched_name), merged_fuzzy
        return concept_name, []

    def _leading_sector_members(
        self, flows: list[dict[str, Any]], concept_syms: dict[str, list[str]]
    ) -> tuple[str, list[str]]:
        """仅用于未指定标的的对比查询。有的来源先列概念再列行业，首行未必可比。"""
        for row in sorted(flows, key=lambda item: float(item.get("main_net_inflow") or 0), reverse=True):
            theme = row["theme"]
            _, members = self._resolve_peer_symbols(theme, concept_syms)
            if len(members) >= 2:
                return theme, members
        return "", []

    async def get_leading_sector_members(self) -> tuple[str, list[str]]:
        """与板块联动共用当前资金榜及成分股映射，不依赖个人关注列表。"""
        _, concept_syms, _, ind_map = await self._load_concept_members_and_map()
        flows, _, _ = await self._fetch_dual_sector_flows(ind_map)
        return self._leading_sector_members(flows, concept_syms)

    async def _fetch_dual_sector_flows(
        self, ind_map: dict[str, str], *, now: datetime | None = None
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
        """并发拉取概念 + 行业双口径真实主力资金流（东财优先，冷却时无缝切新浪概念+行业+个股双通道）。"""
        key = sector_flow_cache_key(now or datetime.now(CN_TZ))
        cached = await self._cache.get(key)
        if cached is not None:
            return cached

        em = self._router.get_provider("eastmoney")
        sina = self._router.get_provider("sina")
        sectors: list[dict[str, Any]] = []
        stock_flow_map: dict[str, dict[str, Any]] = {}
        seen_name: set[str] = set()
        sources_used: list[str] = []

        # 1. 若东财 push2 未处于限流冷却期，可尝试东财概念 + 行业 + 个股高速通道；冷却期直接 0ms 跳过切新浪
        if em is not None and not push2_cooldown_guard.is_cooling():
            c_res, i_res = await asyncio.gather(
                em.fetch_concept_capital_flows_fast(limit=80)
                if hasattr(em, "fetch_concept_capital_flows_fast")
                else asyncio.sleep(0, result=[]),
                em.fetch_capital_flows_fast(ind_map)
                if hasattr(em, "fetch_capital_flows_fast")
                else asyncio.sleep(0, result=([], [])),
                return_exceptions=True,
            )
            if isinstance(c_res, list) and c_res:
                sources_used.append("eastmoney_concept")
                for row in c_res:
                    th = normalize_theme_name(str(row.get("theme") or ""))
                    if not th or th in seen_name or is_noise_concept(th):
                        continue
                    seen_name.add(th)
                    sectors.append({**row, "theme": th, "sector_type": "concept"})
            if isinstance(i_res, tuple) and len(i_res) == 2:
                ind_flows, stk_flows = i_res
                if ind_flows:
                    sources_used.append("eastmoney_industry")
                    for row in ind_flows:
                        th = normalize_theme_name(str(row.get("theme") or ""))
                        if not th or th in seen_name:
                            continue
                        seen_name.add(th)
                        sectors.append({**row, "theme": th, "sector_type": "industry"})
                for sf in stk_flows:
                    sym = str(sf.get("symbol") or "")
                    if sym:
                        stock_flow_map[sym] = sf

        # 2. 若东财仅瞬时抖动未返回板块，优先复用 120 秒内最近一次有效东财板块快照，避免跨源切新浪导致分时赛跑命名断层
        if not sectors:
            em_sticky = await self._cache.get(f"{key}:em_sticky")
            if em_sticky is not None:
                sticky_sectors, sticky_stk, sticky_src = em_sticky
                if sticky_sectors:
                    sectors = list(sticky_sectors)
                    if not stock_flow_map and sticky_stk:
                        stock_flow_map = dict(sticky_stk)
                    sources_used.append(sticky_src)

        # 3. 东财持续冷却或无历史有效缓存时，无缝降级新浪官方 MoneyFlow（概念 fenlei=1 + 行业 fenlei=0 + 个股）
        if (not sectors or not stock_flow_map) and sina is not None:
            s_tasks = [
                sina.fetch_concept_capital_flows_fast(limit=80)
                if (not sectors and hasattr(sina, "fetch_concept_capital_flows_fast"))
                else asyncio.sleep(0, result=[]),
                sina.fetch_capital_flows_fast(ind_map)
                if hasattr(sina, "fetch_capital_flows_fast")
                else asyncio.sleep(0, result=([], [])),
            ]
            sc_res, si_res = await asyncio.gather(*s_tasks, return_exceptions=True)
            if isinstance(sc_res, list) and sc_res:
                sources_used.append("sina_concept")
                for row in sc_res:
                    th = normalize_theme_name(str(row.get("theme") or ""))
                    if not th or th in seen_name or is_noise_concept(th):
                        continue
                    seen_name.add(th)
                    sectors.append({**row, "theme": th, "sector_type": "concept"})
            if isinstance(si_res, tuple) and len(si_res) == 2:
                s_ind, s_stk = si_res
                if s_ind:
                    sources_used.append("sina_industry")
                    for row in s_ind:
                        th = normalize_theme_name(str(row.get("theme") or ""))
                        if not th or th in seen_name:
                            continue
                        seen_name.add(th)
                        sectors.append({**row, "theme": th, "sector_type": "industry"})
                if s_stk and not stock_flow_map:
                    sources_used.append("sina_individual")
                    for sf in s_stk:
                        sym = str(sf.get("symbol") or "")
                        if sym:
                            stock_flow_map[sym] = sf

        src = "+".join(dict.fromkeys(sources_used)) if sources_used else "unavailable"
        res = (sectors, stock_flow_map, src)
        ttl = 25.0 if sectors else 10.0
        await self._cache.set(key, res, ttl_seconds=ttl, stale_ttl_seconds=600.0)
        if sectors and any(s.startswith("eastmoney") for s in sources_used):
            await self._cache.set(
                f"{key}:em_sticky", res, ttl_seconds=120.0, stale_ttl_seconds=300.0
            )
        return res

    async def _ensure_quote_map(self, *, sampling: bool = False) -> dict[str, QuoteSnapshot]:
        """获取全市场实时/收盘行情字典（修复 force_refresh 传参，零空字典退化）。"""
        quote_map = dict(self._universe.get_latest_quotes_map())
        # 定时采样必须走有时效控制的行情缓存，常驻内存的上一帧可能早已过时。
        if not sampling and len(quote_map) >= 100:
            return quote_map
        try:
            snaps, _ = await self._universe.get_market_snapshot(force_refresh=False)
            if snaps:
                return {q.symbol: q for q in snaps if q.price > 0}
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"全市场快照加载异常: {exc}")
        return {} if sampling else quote_map

    async def sync_hot_rank(self, now: datetime | None = None, *, force: bool = False) -> list[dict[str, Any]]:
        """同步东方财富全网个股人气榜与排名跃升，并批量关联真实最新价与涨跌幅（绝不留 0.00%）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td_str = trading_calendar.effective_data_trading_day(dt_now).isoformat()

        # 查询可以复用采样快照，但不能重置定时采样间隔或改变下一次排名比较的基准。
        cache_key = f"linkage:hot_rank_live:{td_str}"
        if not force:
            cached = await self._cache.get(cache_key)
            if cached is None and observing.get():
                cached = await self._cache.get(f"{cache_key}:read")
            if cached is not None:
                return cached

        rows: list[dict[str, Any]] = []
        # 优先采用同花顺扶摇官方热股榜（limit=100，~120ms 高速 JSON），未配置或失败时回退东财人气榜
        fuyao_prov = self._router.get_provider("fuyao")
        if (
            fuyao_prov is not None
            and fuyao_prov.is_available()
            and hasattr(fuyao_prov, "fetch_hot_stock_list")
        ):
            try:
                f_items = await asyncio.wait_for(
                    fuyao_prov.fetch_hot_stock_list(period="day", limit=100), timeout=3.5
                )
                for idx_i, it in enumerate(f_items or [], start=1):
                    sym = str(it.get("thscode") or "").strip().upper()
                    if not sym:
                        continue
                    rows.append(
                        {
                            "symbol": sym,
                            "name": str(it.get("name") or "").strip(),
                            "rank": int(it.get("rank") or idx_i),
                            "rank_change": int(it.get("rank_change") or 0),
                            "price": 0.0,
                            "pct_chg": 0.0,
                            "source": "fuyao_hot",
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取扶摇同花顺热股榜回落东财: {exc}")

        if not rows:
            em = self._router.get_provider("eastmoney")
            if em is not None and hasattr(em, "fetch_hot_rank_fast"):
                try:
                    rows = await em.fetch_hot_rank_fast(limit=100)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"拉取东财全网人气榜失败: {exc}")

        if rows:
            quote_map = await self._ensure_quote_map()
            name_map, ind_map = await self._universe.get_name_and_industry_maps()

            # 对行情缺失或 price<=0 的合法 A 股人气榜标的执行一次批量快照补齐，并过滤近期已确认停牌/退市的负面缓存标的
            mono_now = time_mod.monotonic()
            if len(self._empty_spot_until) > 500:
                self._empty_spot_until = {
                    k: v for k, v in self._empty_spot_until.items() if v > mono_now
                }
            need_spot: list[str] = []
            for r in rows:
                sym_cand = str(r["symbol"] or "").strip().upper()
                if not sym_cand.endswith((".SH", ".SZ", ".BJ")):
                    continue
                if self._empty_spot_until.get(sym_cand, 0.0) > mono_now:
                    continue
                if sym_cand not in quote_map or quote_map[sym_cand].price <= 0:
                    need_spot.append(sym_cand)
            need_spot = list(dict.fromkeys(need_spot))[:100]
            if need_spot:
                try:
                    fetched, _ = await self._router.fetch_spot_quotes(need_spot)
                    hit_syms: set[str] = set()
                    for q in fetched:
                        if q.price > 0:
                            quote_map[q.symbol] = q
                            hit_syms.add(q.symbol)
                    for miss_s in need_spot:
                        if miss_s not in hit_syms:
                            self._empty_spot_until[miss_s] = mono_now + 1800.0
                except Exception:  # noqa: BLE001
                    pass

            enriched: list[dict[str, Any]] = []
            for r in rows:
                sym = r["symbol"]
                q = quote_map.get(sym)
                rk = int(r["rank"])
                prev_rk = self._prev_hot_ranks.get(sym)
                rc = int(r.get("rank_change") or 0)
                if rc == 0 and prev_rk is not None:
                    rc = prev_rk - rk
                price = float(q.price) if (q and q.price > 0) else float(r.get("price") or 0.0)
                pct = float(q.pct_chg) if (q and q.price > 0) else float(r.get("pct_chg") or 0.0)
                name = str((q.name if q and q.name else "") or r.get("name") or name_map.get(sym) or sym)
                enriched.append(
                    {
                        "trade_date": td_str,
                        "symbol": sym,
                        "name": name,
                        "theme": normalize_theme_name(ind_map.get(sym, "")),
                        "rank": rk,
                        "prev_rank": prev_rk,
                        "rank_change": rc,
                        "price": round(price, 2),
                        "pct_chg": round(pct, 2),
                        "source": str(r.get("source") or "eastmoney_hot"),
                    }
                )
            if observing.get():
                await self._cache.set(f"{cache_key}:read", enriched, ttl_seconds=120.0)
                return enriched
            self._prev_hot_ranks = {x["symbol"]: x["rank"] for x in enriched}
            await self._cache.set(cache_key, enriched, ttl_seconds=120.0)
            try:
                await self._lake.run_async(self._lake.upsert_hot_rank_daily, enriched)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"持久化 hot_rank_daily 跳过: {exc}")
            return enriched

        try:
            saved = await self._lake.run_async(self._lake.get_hot_rank_daily, td_str, 100)
            if not saved:
                saved = await self._lake.run_async(self._lake.get_hot_rank_daily, None, 100)
            return saved
        except Exception:  # noqa: BLE001
            return []

    # =========================================================================
    # 1. 盘中/收盘时间轴采样落湖（板块强度分时轨 + 情绪微观分时轨）
    # =========================================================================
    async def capture_intraday_timeline_frame(
        self, now: datetime | None = None, *, force: bool = False
    ) -> dict[str, Any]:
        """记录当前板块强弱轨迹与盘中情绪微观轨迹（盘中每分钟自动触发；盘后手动触发写入 15:00 收盘定格帧）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        is_live = trading_calendar.is_market_live(dt_now)
        if not force and not is_live:
            return {"captured": False, "reason": "not_live_session"}

        async with self._capture_lock:
            # 竞价阶段的交易日和分钟必须来自同一时刻，不能把今天的竞价写到昨天。
            quote_time = trading_calendar.effective_quote_datetime(dt_now)
            td_str = quote_time.date().isoformat()
            if quote_time.date() != trading_calendar.effective_data_trading_day(dt_now):
                return {"captured": False, "reason": "awaiting_opening_match"}
            hhmm = quote_time.strftime("%H:%M")
            if not force and self._last_capture_slot == (td_str, hhmm):
                return {"captured": False, "reason": "throttled"}

            quote_map = await self._ensure_quote_map(sampling=True)
            if not quote_map:
                return {"captured": False, "reason": "snapshot_failed"}

            micro_map = self._universe.get_microstructure_map()
            _, concept_syms, _, ind_map = await self._load_concept_members_and_map()
            dual_sectors, _, _ = await self._fetch_dual_sector_flows(ind_map, now=dt_now)
            flow_by_theme = {s["theme"]: s for s in dual_sectors}
            total_market_amt = sum(q.amount for q in quote_map.values() if q.amount > 0)

            sector_rows: list[dict[str, Any]] = []
            # 全量保留资金榜覆盖的板块。只存流入靠前的板块会使退潮线和轮换上榜的板块断档。
            candidate_themes = list(flow_by_theme)
            for th in concept_syms:
                if len(candidate_themes) >= 60:
                    break
                if th not in flow_by_theme and len(concept_syms[th]) >= 6:
                    candidate_themes.append(th)

            for th in candidate_themes:
                _, peer_s = self._resolve_peer_symbols(th, concept_syms)
                members = [quote_map[s] for s in peer_s if s in quote_map]
                flow_item = flow_by_theme.get(th)
                if len(members) < 3 and (flow_item is None or flow_item.get("avg_pct_chg") is None):
                    continue

                lu_cnt = 0
                zb_cnt = 0
                up_cnt = 0
                ret3_vals: list[float] = []
                sec_amt = 0.0
                best_q: QuoteSnapshot | None = None

                for q in members:
                    if q.pct_chg > 0:
                        up_cnt += 1
                    sec_amt += max(0.0, q.amount)
                    up_lim, _ = calc_limit_prices(q.prev_close, q.symbol, q.name)
                    if up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0:
                        lu_cnt += 1
                    elif up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03:
                        zb_cnt += 1
                    m = micro_map.get(q.symbol)
                    if m is not None:
                        ret3_vals.append(m.ret_3m)
                    if best_q is None or (q.pct_chg, q.amount) > (best_q.pct_chg, best_q.amount):
                        best_q = q

                avg_pct = (
                    float(flow_item["avg_pct_chg"])
                    if flow_item is not None and flow_item.get("avg_pct_chg") is not None
                    else (sum(q.pct_chg for q in members) / len(members) if members else 0.0)
                )
                up_ratio = round(up_cnt / len(members) * 100.0, 1) if members else None
                ret_3m = round(sum(ret3_vals) / len(ret3_vals), 2) if ret3_vals else 0.0
                main_net = float(flow_item["main_net_inflow"]) if flow_item else 0.0
                amt_share = (
                    round(sec_amt / total_market_amt * 100.0, 2)
                    if total_market_amt > 0 and sec_amt > 0
                    else 0.0
                )
                sector_rows.append(
                    {
                        "trade_date": td_str,
                        "tick_time": hhmm,
                        "sector_name": th,
                        "sector_type": str(flow_item.get("sector_type", "concept")) if flow_item else "concept",
                        "avg_pct": round(avg_pct, 2),
                        "ret_3m": ret_3m,
                        "main_net_inflow": round(main_net, 2),
                        "amount_share_pct": amt_share,
                        "limit_up_count": lu_cnt,
                        "broken_count": zb_cnt,
                        "up_ratio": up_ratio,
                        "leader_symbol": best_q.symbol if best_q else "",
                        "leader_name": (
                            best_q.name
                            if best_q
                            else str((flow_item or {}).get("leader_name") or "")
                        ),
                        "leader_pct": round(best_q.pct_chg, 2) if best_q else round(
                            float((flow_item or {}).get("leader_pct") or 0.0), 2
                        ),
                    }
                )

            non_st = [q for q in quote_map.values() if "ST" not in (q.name or "").upper()]
            zt_cnt = 0
            zb_cnt = 0
            dt_cnt = 0
            up_all = 0
            big_dd_cnt = 0
            pcts_all: list[float] = []
            for q in non_st:
                pcts_all.append(q.pct_chg)
                if q.pct_chg > 0:
                    up_all += 1
                up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
                if up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0:
                    zt_cnt += 1
                elif up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03:
                    zb_cnt += 1
                if dn_lim > 0 and q.price <= dn_lim + 0.01 and q.pct_chg < 0:
                    dt_cnt += 1
                if q.high > 0 and (q.price - q.high) / q.high * 100.0 <= -10.0:
                    big_dd_cnt += 1

            total_n = max(1, len(non_st))
            up_ratio_all = round(up_all / total_n * 100.0, 1)
            median_pct = round(statistics.median(pcts_all), 2) if pcts_all else 0.0
            broken_rate = round(zb_cnt / max(1, zt_cnt + zb_cnt) * 100.0, 1)

            prev_zt_prem = 0.0
            yw_diff = 0.0
            score = None
            stage = "暂缺情绪评分"
            try:
                breadth = await self._universe.get_market_breadth_distribution()
                yw_diff = float(breadth.get("yellow_white_diff") or 0.0)
            except Exception:  # noqa: BLE001
                pass
            if self._short_term is not None:
                try:
                    sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                    sent = sl.get("sentiment") or {}
                    if str(sl.get("trade_date") or td_str)[:10] != td_str or sl.get("data_status") == "unavailable":
                        sent = {}
                    if sent.get("score") is not None:
                        score = float(sent["score"])
                        stage = str(sent.get("stage") or "阶段未知")
                    prev_zt_prem = float(sent.get("prev_zt_premium") or 0.0)
                    zt_cnt = max(zt_cnt, int(sent.get("limit_up_count") or 0))
                    dt_cnt = max(dt_cnt, int(sent.get("limit_down_count") or 0))
                    big_dd_cnt = max(big_dd_cnt, int(sent.get("big_drawdown_count") or 0))
                    if sent.get("broken_board_rate") is not None:
                        broken_rate = float(sent["broken_board_rate"])
                except Exception:  # noqa: BLE001
                    pass

            sent_row = {
                "trade_date": td_str,
                "tick_time": hhmm,
                "score": round(score, 1) if score is not None else None,
                "stage": stage,
                "limit_up_count": zt_cnt,
                "broken_count": zb_cnt,
                "limit_down_count": dt_cnt,
                "broken_rate": round(broken_rate, 1),
                "up_ratio": up_ratio_all,
                "median_pct": median_pct,
                "prev_zt_premium": round(prev_zt_prem, 2),
                "big_drawdown_count": big_dd_cnt,
                "yellow_white_diff": round(yw_diff, 2),
                "total_amount_yi": round(total_market_amt / 1e8, 1),
            }

            # 数据湖写入失败必须回传作业层，不能标记已成功采样或占用限流窗口。
            await self._lake.run_async(self._lake.upsert_intraday_sector_timeline, sector_rows)
            # 情绪依赖未就绪时保留已有记录，不能把缺测写成固定的 50 分。
            if score is not None:
                await self._lake.run_async(self._lake.upsert_intraday_sentiment_timeline, [sent_row])
            self._last_capture_slot = (td_str, hhmm)
            await self._cache.invalidate_prefix(f"linkage:radar:{td_str}:")
            await self._cache.invalidate_prefix(f"linkage:samples:{td_str}:")
            recorded = 0
            if is_live and self._intraday is not None:
                recorded = await self._intraday.capture_live_signals(dt_now)

            try:
                await self.sync_hot_rank(now=dt_now, force=False)
            except Exception:  # noqa: BLE001
                pass

            return {
                "captured": True,
                "trade_date": td_str,
                "tick_time": hhmm,
                "sectors_written": len(sector_rows),
                "signals_recorded": recorded,
            }


_MAX_COMBINED_PEERS = 120


def _alias_members(aliases: tuple[str, ...], concept_syms: dict[str, list[str]]) -> list[str]:
    """有精确别名时不混入包含匹配的其他板块。"""
    direct = dict.fromkeys(symbol for alias in aliases for symbol in concept_syms.get(alias) or [])
    if direct:
        return list(direct)[:_MAX_COMBINED_PEERS]
    return _matching_members(aliases, concept_syms)


def _matching_members(
    terms: Iterable[str],
    concept_syms: dict[str, list[str]],
    *,
    min_name_length: int = 0,
) -> list[str]:
    """按输入顺序去重。拆词回退时不让单字板块名反向命中整段标签。"""
    members: dict[str, None] = {}
    for term in terms:
        for name, symbols in concept_syms.items():
            if term in name or (len(name) >= min_name_length and name in term):
                for symbol in symbols:
                    members[symbol] = None
                    if len(members) >= _MAX_COMBINED_PEERS:
                        return list(members)
    return list(members)
