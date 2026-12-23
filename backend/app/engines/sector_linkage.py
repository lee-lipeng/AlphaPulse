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
import math
import statistics
import time as time_mod
from collections import defaultdict
from datetime import datetime, time
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    MarketBoard,
    calc_limit_prices,
    normalize_symbol,
    normalize_theme_name,
)
from app.engines.universe import (
    MarketUniverseEngine,
    StockMicroMetrics,
    compute_adaptive_vwap,
    is_noise_concept,
)
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import LimitUpDailyRecord, SecurityConcept

# 新浪大类行业名称 -> 东财细粒度行业/概念映射，消除跨源点击「金融行业/陶瓷行业」匹配 0 只股的问题
_SINA_INDUSTRY_ALIAS_MAP: dict[str, tuple[str, ...]] = {
    "金融行业": ("银行", "证券", "保险", "多元金融", "互联网金融"),
    "电子信息": ("软件开发", "计算机设备", "IT服务", "消费电子", "电子元件"),
    "电子器件": ("半导体", "电子元件", "光学光电子", "消费电子"),
    "机械行业": ("通用设备", "专用设备", "工程机械", "自动化设备"),
    "生物制药": ("化学制药", "生物制品", "中药", "医疗器械", "医药商业"),
    "医药制造": ("化学制药", "中药", "生物制品", "医疗服务"),
    "有色金属": ("小金属", "工业金属", "贵金属", "能源金属"),
    "电力行业": ("电力", "绿色电力", "电网设备"),
    "化工行业": ("化学制品", "化学原料", "农化制品", "塑料制品"),
    "建筑建材": ("水泥建材", "装修建材", "工程建设", "基础建设"),
    "陶瓷行业": ("装修建材", "玻璃玻纤", "家居用品", "非金属材料"),
    "石油行业": ("石油行业", "油服工程", "采掘行业", "化学原料"),
    "煤炭行业": ("煤炭行业", "焦炭"),
    "钢铁行业": ("钢铁行业", "特钢"),
    "汽车制造": ("汽车整车", "汽车零部件", "摩托车及其他"),
    "房地产": ("房地产开发", "房地产服务"),
    "食品行业": ("食品饮料", "酿酒行业", "农牧饲渔"),
    "酿酒行业": ("酿酒行业", "白酒", "食品饮料"),
    "家电行业": ("家电行业", "白色家电", "小家电", "黑色家电"),
    "纺织服装": ("纺织服装", "服装家纺"),
    "交通运输": ("航运港口", "物流行业", "铁路公路", "航空机场"),
    "传媒娱乐": ("文化传媒", "游戏", "影视院线", "出版"),
    "农林牧渔": ("农牧饲渔", "种植业与林业", "养殖业", "渔业"),
    "商业百货": ("商业百货", "零售", "旅游酒店"),
    "综合行业": ("综合行业", "贸易行业"),
}


def _circ_mv_yi(q: QuoteSnapshot) -> float:
    raw = float(getattr(q, "circ_mv", 0.0) or getattr(q, "total_mv", 0.0) or 0.0)
    if raw <= 0:
        return 0.0
    return round(raw / 1e8, 2) if raw > 1e6 else round(raw, 2)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = min(len(xs), len(ys))
    if n < 5:
        return None
    ax = sum(xs[:n]) / n
    ay = sum(ys[:n]) / n
    num = sum((xs[i] - ax) * (ys[i] - ay) for i in range(n))
    dx = math.sqrt(sum((xs[i] - ax) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - ay) ** 2 for i in range(n)))
    if dx <= 1e-9 or dy <= 1e-9:
        return None
    return round(num / (dx * dy), 3)


def _order_book_pressure(q: QuoteSnapshot) -> tuple[float, float, float]:
    """返回（买五档金额、卖五档金额、卖买比）。无五档数据时返回 0。"""
    bids = getattr(q, "bids", None) or []
    asks = getattr(q, "asks", None) or []
    bid_amt = sum(float(lv.price) * float(lv.volume_lots) * 100.0 for lv in bids if lv.price > 0)
    ask_amt = sum(float(lv.price) * float(lv.volume_lots) * 100.0 for lv in asks if lv.price > 0)
    ratio = round(ask_amt / bid_amt, 2) if bid_amt > 1e4 else 0.0
    return round(bid_amt, 2), round(ask_amt, 2), ratio


def _extract_hhmm(raw_time: str) -> str:
    txt = str(raw_time or "").strip().replace("T", " ")
    if len(txt) >= 16:
        return txt[11:16]
    if len(txt) == 5 and txt[2] == ":":
        return txt
    return ""


def _bar_field(bar: Any, key: str, default: Any = None) -> Any:
    """兼容 dict 与 dataclass/BaseModel 两种 K 线条目读取（同时兼容 time/timestamp 字段）。"""
    if isinstance(bar, dict):
        val = bar.get(key)
        if val is None and key == "time":
            val = bar.get("timestamp")
        return default if val is None else val
    val = getattr(bar, key, None)
    if val is None and key == "time":
        val = getattr(bar, "timestamp", None)
    return default if val is None else val


class SectorLinkageEngine:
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

        self._last_capture_ts: float = 0.0
        self._last_hot_ts: float = 0.0
        self._prev_hot_ranks: dict[str, int] = {}
        self._capture_lock = asyncio.Lock()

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

        # 1. 新浪大类行业别名映射（如 金融行业 -> 银行+证券+保险+多元金融）
        aliases = _SINA_INDUSTRY_ALIAS_MAP.get(concept_name)
        if aliases:
            merged: list[str] = []
            seen: set[str] = set()
            for al in aliases:
                for s in concept_syms.get(al) or []:
                    if s not in seen:
                        seen.add(s)
                        merged.append(s)
            if merged:
                return concept_name, merged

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

    async def _fetch_dual_sector_flows(
        self, ind_map: dict[str, str]
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], str]:
        """并发拉取概念 + 行业双口径真实主力资金流（东财优先，冷却时无缝切新浪概念+行业+个股双通道）。"""
        cached = await self._cache.get("linkage:dual_sector_flows")
        if cached is not None:
            return cached

        em = self._router.get_provider("eastmoney")
        sina = self._router.get_provider("sina")
        sectors: list[dict[str, Any]] = []
        stock_flow_map: dict[str, dict[str, Any]] = {}
        seen_name: set[str] = set()
        sources_used: list[str] = []

        # 1. 优先尝试东财概念 + 行业 + 个股高速通道
        if em is not None:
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

        # 2. 东财冷却或数据缺失时，无缝降级新浪官方 MoneyFlow（概念 fenlei=1 + 行业 fenlei=0 + 个股）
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
        await self._cache.set("linkage:dual_sector_flows", res, ttl_seconds=ttl, stale_ttl_seconds=600.0)
        return res

    async def _ensure_quote_map(self) -> dict[str, QuoteSnapshot]:
        """获取全市场实时/收盘行情字典（修复 force_refresh 传参，零空字典退化）。"""
        quote_map = dict(self._universe.get_latest_quotes_map())
        if len(quote_map) >= 100:
            return quote_map
        try:
            snaps, _ = await self._universe.get_market_snapshot(force_refresh=False)
            if snaps:
                return {q.symbol: q for q in snaps if q.price > 0}
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"全市场快照加载异常: {exc}")
        return quote_map

    async def sync_hot_rank(self, now: datetime | None = None, *, force: bool = False) -> list[dict[str, Any]]:
        """同步东方财富全网个股人气榜与排名跃升，并批量关联真实最新价与涨跌幅（绝不留 0.00%）。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td_str = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        now_ts = time_mod.monotonic()

        if not force and (now_ts - self._last_hot_ts) < 120.0:
            cached = await self._cache.get("linkage:hot_rank_live")
            if cached is not None:
                return cached

        em = self._router.get_provider("eastmoney")
        rows: list[dict[str, Any]] = []
        if em is not None and hasattr(em, "fetch_hot_rank_fast"):
            try:
                rows = await em.fetch_hot_rank_fast(limit=100)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"拉取东财全网人气榜失败: {exc}")

        if rows:
            quote_map = await self._ensure_quote_map()
            name_map, ind_map = await self._universe.get_name_and_industry_maps()

            # 对行情缺失或 price<=0 的人气榜标的执行一次批量快照补齐（~120ms），彻底根治 0.00% 涨幅
            need_spot = [
                r["symbol"]
                for r in rows
                if r["symbol"] not in quote_map or quote_map[r["symbol"]].price <= 0
            ][:100]
            if need_spot:
                try:
                    fetched, _ = await self._router.fetch_spot_quotes(need_spot)
                    for q in fetched:
                        if q.price > 0:
                            quote_map[q.symbol] = q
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
            self._prev_hot_ranks = {x["symbol"]: x["rank"] for x in enriched}
            self._last_hot_ts = now_ts
            await self._cache.set(
                "linkage:hot_rank_live", enriched, ttl_seconds=180.0, stale_ttl_seconds=3600.0
            )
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
            now_ts = time_mod.monotonic()
            if not force and (now_ts - self._last_capture_ts) < 55.0:
                return {"captured": False, "reason": "throttled"}

            td_str = trading_calendar.effective_data_trading_day(dt_now).isoformat()
            # 盘后手动采样统一记为 15:00 收盘帧，不污染盘中分钟坐标
            hhmm = dt_now.strftime("%H:%M") if is_live else "15:00"

            quote_map = await self._ensure_quote_map()
            if not quote_map:
                return {"captured": False, "reason": "snapshot_failed"}

            micro_map = self._universe.get_microstructure_map()
            _, concept_syms, _, ind_map = await self._load_concept_members_and_map()
            dual_sectors, _, _ = await self._fetch_dual_sector_flows(ind_map)
            flow_by_theme = {s["theme"]: s for s in dual_sectors}
            total_market_amt = sum(q.amount for q in quote_map.values() if q.amount > 0)

            sector_rows: list[dict[str, Any]] = []
            candidate_themes = list(flow_by_theme.keys())[:45]
            for th in list(concept_syms.keys()):
                if len(candidate_themes) >= 60:
                    break
                if th not in flow_by_theme and len(concept_syms[th]) >= 6:
                    candidate_themes.append(th)

            for th in candidate_themes:
                _, peer_s = self._resolve_peer_symbols(th, concept_syms)
                members = [quote_map[s] for s in peer_s if s in quote_map]
                flow_item = flow_by_theme.get(th)
                if len(members) < 3 and flow_item is None:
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
                up_ratio = round(up_cnt / len(members) * 100.0, 1) if members else (
                    65.0 if avg_pct > 0.5 else (35.0 if avg_pct < -0.5 else 50.0)
                )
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

            sector_rows.sort(
                key=lambda r: (
                    r["limit_up_count"] * 3.0 + abs(r["main_net_inflow"]) / 2e8 + abs(r["avg_pct"])
                ),
                reverse=True,
            )
            sector_rows = sector_rows[:35]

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
            score = 50.0
            stage = "混沌震荡"
            try:
                breadth = await self._universe.get_market_breadth_distribution()
                yw_diff = float(breadth.get("yellow_white_diff") or 0.0)
            except Exception:  # noqa: BLE001
                pass
            if self._short_term is not None:
                try:
                    sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                    sent = sl.get("sentiment") or {}
                    score = float(sent.get("score") or score)
                    stage = str(sent.get("stage") or stage)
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
                "score": round(score, 1),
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

            try:
                await self._lake.run_async(self._lake.upsert_intraday_sector_timeline, sector_rows)
                await self._lake.run_async(self._lake.upsert_intraday_sentiment_timeline, [sent_row])
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"写入盘中板块/情绪分时轨迹失败: {exc}")

            self._last_capture_ts = now_ts
            await self._cache.delete(f"linkage:radar:{td_str}")
            try:
                await self.sync_hot_rank(now=dt_now, force=False)
            except Exception:  # noqa: BLE001
                pass

            return {
                "captured": True,
                "trade_date": td_str,
                "tick_time": hhmm,
                "sectors_written": len(sector_rows),
            }

    # =========================================================================
    # 2. 板块联动与五类角色同屏分时对比舱（看整体带动性 · 防拉高出货诱多）
    # =========================================================================
    async def _load_historical_quote_map(
        self, target_td: str, symbols: list[str], name_map: dict[str, str]
    ) -> dict[str, QuoteSnapshot]:
        """历史复盘日：从 DuckDB daily_bars 还原该交易日真实收盘快照（严禁拿今日现价串位）。"""
        if not symbols:
            return {}

        def _query_hist() -> dict[str, QuoteSnapshot]:
            bars_batch = self._lake.get_daily_bars_batch(symbols[:120], limit_per_symbol=15)
            out: dict[str, QuoteSnapshot] = {}
            for sym, df_b in bars_batch.items():
                if df_b is None or df_b.is_empty():
                    continue
                recs = df_b.to_dicts()
                idx = next((i for i, r in enumerate(recs) if str(r.get("trade_date"))[:10] == target_td), None)
                if idx is None:
                    continue
                row = recs[idx]
                prev_close = float(recs[idx - 1]["close"]) if idx > 0 and float(recs[idx - 1]["close"] or 0) > 0 else float(row["open"] or row["close"])
                close_px = float(row["close"] or 0.0)
                if close_px <= 0:
                    continue
                pct = float(row.get("pct_chg") or 0.0)
                if pct == 0.0 and prev_close > 0:
                    pct = round((close_px - prev_close) / prev_close * 100.0, 2)
                out[sym] = QuoteSnapshot(
                    symbol=sym,
                    name=name_map.get(sym, sym),
                    price=close_px,
                    prev_close=prev_close,
                    open=float(row.get("open") or close_px),
                    high=float(row.get("high") or close_px),
                    low=float(row.get("low") or close_px),
                    volume=float(row.get("volume") or 0.0),
                    amount=float(row.get("amount") or 0.0),
                    pct_chg=round(pct, 2),
                    turnover_rate=float(row.get("turnover_rate") or 0.0),
                )
            return out

        return await self._lake.run_async(_query_hist)

    async def get_sector_compare_cockpit(
        self,
        *,
        concept: str = "",
        symbol: str = "",
        trade_date: str | None = None,
        include_bars: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """返回同板块五类核心角色（前排/中军/20cm/低位补涨/拖累锚）的同步分时叠加、带动性评分与诱多诊断。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_historical = target_td != effective_td

        sym_concepts, concept_syms, name_map, ind_map = await self._load_concept_members_and_map()

        focus_sym = ""
        if symbol and symbol.strip():
            raw = symbol.strip()
            try:
                focus_sym = normalize_symbol(raw).standard
            except ValueError:
                for s_code, s_name in name_map.items():
                    if s_name == raw or raw in s_name:
                        focus_sym = s_code
                        break

        related_concepts = list(sym_concepts.get(focus_sym) or []) if focus_sym else []
        clean_concept = normalize_theme_name(concept.strip()) if concept else ""

        # 若用户通过统一搜索框同时传入了个股简称（concept == symbol）且命中的是真实股票而非板块名，自动回退到该股所属最强板块
        if clean_concept and focus_sym and related_concepts:
            _, probe_peers = self._resolve_peer_symbols(clean_concept, concept_syms)
            if not probe_peers:
                clean_concept = ""

        quote_map = await self._ensure_quote_map() if not is_historical else {}
        micro_map = self._universe.get_microstructure_map() if not is_historical else {}
        dual_sectors, stock_flow_map, flow_src = (
            await self._fetch_dual_sector_flows(ind_map)
            if not is_historical
            else ([], {}, "historical_archive")
        )
        sector_flow_by_name = {s["theme"]: s for s in dual_sectors}

        if not clean_concept and related_concepts:
            def _concept_rank(c_name: str) -> tuple[float, int]:
                sf = sector_flow_by_name.get(c_name)
                mems = [quote_map[s] for s in concept_syms.get(c_name, []) if s in quote_map]
                lu = sum(
                    1
                    for q in mems
                    if q.prev_close > 0
                    and calc_limit_prices(q.prev_close, q.symbol, q.name)[0] > 0
                    and q.price >= calc_limit_prices(q.prev_close, q.symbol, q.name)[0] - 0.01
                )
                net = float(sf["main_net_inflow"]) / 1e8 if sf else 0.0
                return (lu * 3.0 + net, len(mems))

            clean_concept = max(related_concepts, key=_concept_rank)

        if not clean_concept and dual_sectors:
            clean_concept = dual_sectors[0]["theme"]
        if not clean_concept and concept_syms:
            clean_concept = next(iter(concept_syms.keys()))

        resolved_concept, peer_syms = self._resolve_peer_symbols(clean_concept, concept_syms)
        clean_concept = resolved_concept or clean_concept

        if focus_sym and focus_sym not in peer_syms:
            peer_syms.insert(0, focus_sym)
        peer_syms = list(dict.fromkeys(peer_syms))[:140]

        if is_historical:
            quote_map = await self._load_historical_quote_map(target_td, peer_syms, name_map)
        else:
            missing_q = [s for s in peer_syms if s not in quote_map][:30]
            if missing_q:
                try:
                    fetched, _ = await self._router.fetch_spot_quotes(missing_q)
                    for q in fetched:
                        if q.price > 0:
                            quote_map[q.symbol] = q
                except Exception:  # noqa: BLE001
                    pass

        lu_info: dict[str, dict[str, Any]] = {}
        zb_info: dict[str, dict[str, Any]] = {}
        dt_info: dict[str, dict[str, Any]] = {}
        if is_historical:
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
                        "name": r.name,
                        "continuous_boards": r.continuous_boards,
                        "first_seal_time": r.first_seal_time,
                        "seal_amount": r.seal_amount,
                        "broken_count": 0,
                    }
                    if r.pool_type == "limit_up":
                        lu_info[r.symbol] = row_d
                    elif r.pool_type == "broken":
                        zb_info[r.symbol] = row_d
                    elif r.pool_type == "limit_down":
                        dt_info[r.symbol] = row_d
            except Exception:  # noqa: BLE001
                pass
        elif self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                pools = sl.get("pools") or {}
                for it in pools.get("limit_up") or []:
                    lu_info[it["symbol"]] = it
                for it in pools.get("broken") or []:
                    zb_info[it["symbol"]] = it
                for it in pools.get("limit_down") or []:
                    dt_info[it["symbol"]] = it
            except Exception:  # noqa: BLE001
                pass

        hot_rows = (
            await self.sync_hot_rank(now=dt_now, force=False)
            if not is_historical
            else await self._lake.run_async(self._lake.get_hot_rank_daily, target_td, 100)
        )
        hot_map = {r["symbol"]: r for r in hot_rows}
        gene_map: dict[str, dict[str, Any]] = {}
        ret20_map: dict[str, float] = {}
        ret20_cache_key = f"linkage:ret20:{target_td}:{clean_concept}"
        cached_ret20 = await self._cache.get(ret20_cache_key)
        try:
            gene_map = await self._lake.run_async(self._lake.get_stock_gene_map, peer_syms)
            if cached_ret20 is not None:
                ret20_map = cached_ret20
            elif peer_syms:
                bars_batch = await self._lake.run_async(
                    self._lake.get_daily_bars_batch, peer_syms[:100], 25
                )
                for s, df_b in bars_batch.items():
                    if df_b is not None and not df_b.is_empty() and df_b.height >= 5:
                        closes = df_b["close"].to_list()
                        c0 = float(closes[0] or 0.0)
                        c1 = float(closes[-1] or 0.0)
                        if c0 > 0 and c1 > 0:
                            ret20_map[s] = round((c1 - c0) / c0 * 100.0, 2)
                await self._cache.set(ret20_cache_key, ret20_map, ttl_seconds=300.0)
        except Exception:  # noqa: BLE001
            pass

        members: list[dict[str, Any]] = []
        up_cnt = 0
        gt3_cnt = 0
        sync_pulse_cnt = 0
        lu_cnt = 0
        zb_cnt = 0
        dt_cnt = 0
        ret3_list: list[float] = []

        for sym in peer_syms:
            q = quote_map.get(sym)
            if q is None or q.price <= 0:
                continue
            name = str(q.name or name_map.get(sym) or sym)
            if ("ST" in name.upper() or "退市" in name or name.endswith("退")) and sym != focus_sym:
                continue
            pct = round(float(q.pct_chg or 0.0), 2)
            amt = float(q.amount or 0.0)
            mv_yi = _circ_mv_yi(q)
            norm = normalize_symbol(sym)
            is_20cm = norm.board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            up_lim, dn_lim = calc_limit_prices(q.prev_close, sym, name)
            is_lu = sym in lu_info or (up_lim > 0 and q.price >= up_lim - 0.01 and pct > 0)
            is_zb = sym in zb_info or (
                not is_lu and up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03
            )
            is_dt = sym in dt_info or (dn_lim > 0 and q.price <= dn_lim + 0.01 and pct < 0)

            m = micro_map.get(sym)
            vwap = (
                m.vwap
                if m is not None
                else compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high)
            )
            dist_vwap = (
                m.dist_vwap_pct
                if m is not None
                else (round((q.price - vwap) / vwap * 100.0, 2) if vwap > 0 else 0.0)
            )
            ret_3m = m.ret_3m if m is not None else 0.0
            vol_burst = m.vol_burst_3m if m is not None else 1.0
            dd_high = m.drawdown_from_high_pct if m is not None else (
                round((q.price - q.high) / q.high * 100.0, 2) if q.high > 0 else 0.0
            )
            above_vwap_ratio = m.above_vwap_ratio if m is not None else (1.0 if dist_vwap >= 0 else 0.0)

            lu_row = lu_info.get(sym) or {}
            boards = int(lu_row.get("continuous_boards") or (1 if is_lu else 0))
            first_seal = str(lu_row.get("first_seal_time") or (m.first_seal_time if m else ""))
            seal_amt = max(
                float(lu_row.get("seal_amount") or 0.0),
                float(m.seal_amount) if m else 0.0,
            )
            seal_delta_1m = float(m.seal_delta_1m_pct) if m else 0.0
            broken_cnt = int(
                lu_row.get("broken_count")
                or (zb_info.get(sym) or {}).get("broken_count")
                or (m.broken_count if m else 0)
            )

            sf = stock_flow_map.get(sym) or {}
            main_net = float(sf.get("main_net_inflow") or 0.0)
            main_ratio = float(sf.get("main_net_ratio") or 0.0)
            super_net = float(sf.get("super_large_net") or 0.0)
            _, _, ask_bid_ratio = _order_book_pressure(q)
            hot = hot_map.get(sym)
            gene = gene_map.get(sym)
            ret_20d = ret20_map.get(sym)

            if pct > 0:
                up_cnt += 1
            if pct >= 3.0:
                gt3_cnt += 1
            if ret_3m >= 0.6 or (is_lu and pct > 0):
                sync_pulse_cnt += 1
            if is_lu:
                lu_cnt += 1
            if is_zb:
                zb_cnt += 1
            if is_dt:
                dt_cnt += 1
            if m is not None:
                ret3_list.append(ret_3m)

            members.append(
                {
                    "symbol": sym,
                    "name": name,
                    "board": norm.board.value,
                    "is_20cm": is_20cm,
                    "price": round(float(q.price), 2),
                    "prev_close": round(float(q.prev_close), 2),
                    "pct_chg": pct,
                    "amount": round(amt, 2),
                    "circ_mv_yi": mv_yi,
                    "turnover_rate": round(float(q.turnover_rate or 0.0), 2),
                    "vwap": round(vwap, 3),
                    "dist_vwap_pct": round(dist_vwap, 2),
                    "above_vwap_ratio": round(above_vwap_ratio, 2),
                    "ret_3m": round(ret_3m, 2),
                    "vol_burst_3m": round(vol_burst, 2),
                    "drawdown_from_high_pct": round(dd_high, 2),
                    "is_limit_up": is_lu,
                    "is_broken": is_zb,
                    "is_limit_down": is_dt,
                    "continuous_boards": boards,
                    "first_seal_time": first_seal,
                    "seal_amount_yi": round(seal_amt / 1e8, 2),
                    "seal_delta_1m_pct": round(seal_delta_1m, 1),
                    "broken_count": broken_cnt,
                    "main_net_inflow": round(main_net, 2),
                    "main_net_ratio": round(main_ratio, 2),
                    "super_large_net": round(super_net, 2),
                    "ask_bid_ratio": ask_bid_ratio,
                    "hot_rank": int(hot["rank"]) if hot else None,
                    "hot_rank_change": int(hot["rank_change"]) if hot else None,
                    "ret_20d": ret_20d,
                    "gene_tag": str(gene.get("gene_tag") or "") if gene else "",
                    "lu_count_60d": int(gene.get("lu_count_60d") or 0) if gene else 0,
                    "is_focus": sym == focus_sym,
                    "role_key": "follower",
                    "role_label": "板块跟随",
                }
            )

        roles: dict[str, list[dict[str, Any]]] = {
            "front_leader": [],
            "capacity_core": [],
            "pioneer_20cm": [],
            "low_catchup": [],
            "drag_anchor": [],
        }

        # Zero-Fake 守卫：当该板块无任何有效成分股时如实返回空态，绝不伪造 15.0 分「失血退潮」
        if not members:
            return {
                "as_of": dt_now.isoformat(timespec="seconds"),
                "trade_date": target_td,
                "session": trading_calendar.get_session(dt_now).value,
                "is_historical": is_historical,
                "flow_source": flow_src,
                "concept": clean_concept,
                "focus_symbol": focus_sym,
                "related_concepts": related_concepts[:8],
                "sector_summary": {
                    "total_peers": 0,
                    "up_ratio_pct": 0.0,
                    "gt3_ratio_pct": 0.0,
                    "avg_pct_chg": 0.0,
                    "avg_ret_3m": 0.0,
                    "limit_up_count": 0,
                    "broken_count": 0,
                    "limit_down_count": 0,
                    "main_net_inflow": 0.0,
                },
                "drive_assessment": {
                    "score": None,
                    "grade": "暂无成分股映射",
                    "sub_scores": {
                        "diffusion": 0.0,
                        "sync_pulse": 0.0,
                        "echelon": 0.0,
                        "seal_stability": 0.0,
                        "capital_resonance": 0.0,
                    },
                },
                "trap_diagnosis": {
                    "target_symbol": focus_sym,
                    "target_name": name_map.get(focus_sym, ""),
                    "risk_level": "caution",
                    "verdict": "暂缺板块成分股映射",
                    "flags": [],
                    "action_guidance": f"当前本地概念库未匹配到「{clean_concept}」成分股，可切换上方细粒度概念或在收盘后同步细分概念映射。",
                },
                "roles": roles,
                "overlay_series": [],
                "sector_composite_curve": [],
                "sector_timeline": [],
                "members": [],
            }

        # 五类核心角色严格去重分配
        used: set[str] = set()

        cands_front = sorted(
            [m for m in members if m["is_limit_up"]],
            key=lambda m: (
                m["continuous_boards"],
                1 if (m["first_seal_time"] and m["first_seal_time"] <= "09:40:00") else 0,
                m["seal_amount_yi"],
                m["pct_chg"],
            ),
            reverse=True,
        )
        if not cands_front:
            cands_front = sorted(
                [m for m in members if not m["is_20cm"]],
                key=lambda m: (m["pct_chg"], m["ret_3m"], m["amount"]),
                reverse=True,
            )
        for item in cands_front[:2]:
            item["role_key"] = "front_leader"
            item["role_label"] = (
                f"前排情绪龙({item['continuous_boards']}板)"
                if item["continuous_boards"] >= 2
                else "前排情绪龙"
            )
            roles["front_leader"].append(item)
            used.add(item["symbol"])

        mv_sorted = sorted([m["circ_mv_yi"] for m in members if m["circ_mv_yi"] > 0], reverse=True)
        mv_threshold = min(150.0, mv_sorted[max(0, len(mv_sorted) // 5)] if mv_sorted else 100.0)
        cands_cap = [
            m
            for m in members
            if m["symbol"] not in used
            and (m["circ_mv_yi"] >= max(80.0, mv_threshold) or m["amount"] >= 10e8)
        ]
        cands_cap.sort(key=lambda m: (m["amount"], m["circ_mv_yi"], m["pct_chg"]), reverse=True)
        for item in cands_cap[:2]:
            item["role_key"] = "capacity_core"
            item["role_label"] = "容量中军"
            roles["capacity_core"].append(item)
            used.add(item["symbol"])

        cands_20 = [m for m in members if m["symbol"] not in used and m["is_20cm"]]
        cands_20.sort(key=lambda m: (m["pct_chg"], m["ret_3m"], m["amount"]), reverse=True)
        for item in cands_20[:2]:
            item["role_key"] = "pioneer_20cm"
            item["role_label"] = "20cm 弹性套利"
            roles["pioneer_20cm"].append(item)
            used.add(item["symbol"])

        cands_low = [
            m
            for m in members
            if m["symbol"] not in used
            and not m["is_limit_up"]
            and not m["is_broken"]
            and not m["is_limit_down"]
            and 0.3 <= m["pct_chg"] <= 7.8
            and (m["ret_20d"] is None or m["ret_20d"] <= 18.0)
        ]
        cands_low.sort(
            key=lambda m: (
                1 if m["dist_vwap_pct"] >= -0.3 else 0,
                m["ret_3m"],
                -(m["ret_20d"] if m["ret_20d"] is not None else 5.0),
                m["amount"],
            ),
            reverse=True,
        )
        for item in cands_low[:2]:
            item["role_key"] = "low_catchup"
            item["role_label"] = "低位补涨"
            roles["low_catchup"].append(item)
            used.add(item["symbol"])

        cands_drag = [
            m
            for m in members
            if m["symbol"] not in used
            and (m["is_broken"] or m["is_limit_down"] or m["drawdown_from_high_pct"] <= -4.5 or m["pct_chg"] <= -3.0)
        ]
        cands_drag.sort(
            key=lambda m: (
                2 if m["is_limit_down"] else (1 if m["is_broken"] else 0),
                abs(m["drawdown_from_high_pct"]),
                -m["pct_chg"],
            ),
            reverse=True,
        )
        for item in cands_drag[:2]:
            item["role_key"] = "drag_anchor"
            item["role_label"] = "炸板/负反馈锚" if (item["is_broken"] or item["is_limit_down"]) else "走弱拖累"
            roles["drag_anchor"].append(item)
            used.add(item["symbol"])

        for m in members:
            if m["symbol"] not in used:
                if m["is_limit_up"]:
                    m["role_key"] = "front_leader"
                    m["role_label"] = "涨停助攻"
                elif m["pct_chg"] >= 2.0:
                    m["role_key"] = "follower"
                    m["role_label"] = "前排跟随"
                elif m["pct_chg"] >= 0:
                    m["role_key"] = "low_catchup"
                    m["role_label"] = "后排跟涨"
                else:
                    m["role_key"] = "drag_anchor"
                    m["role_label"] = "弱势掉队"

        total_m = max(1, len(members))
        up_ratio = round(up_cnt / total_m * 100.0, 1)
        gt3_ratio = round(gt3_cnt / total_m * 100.0, 1)
        sync_ratio = round(sync_pulse_cnt / total_m * 100.0, 1)
        avg_ret3 = round(sum(ret3_list) / len(ret3_list), 2) if ret3_list else 0.0
        sector_flow = sector_flow_by_name.get(clean_concept) or {}
        sec_net_inflow = float(sector_flow.get("main_net_inflow") or 0.0)
        sec_avg_pct = (
            float(sector_flow["avg_pct_chg"])
            if sector_flow.get("avg_pct_chg") is not None
            else round(sum(m["pct_chg"] for m in members) / total_m, 2)
        )

        diffusion_score = round(min(100.0, up_ratio * 0.65 + min(35.0, gt3_ratio * 1.4)), 1)
        sync_pulse_score = round(
            min(100.0, max(0.0, sync_ratio * 1.2 + max(-15.0, min(25.0, avg_ret3 * 12.0)))), 1
        )
        has_locked_front = any(m["is_limit_up"] for m in roles["front_leader"])
        has_strong_cap = any(
            m["pct_chg"] >= 1.5 and m["dist_vwap_pct"] >= -0.4 for m in roles["capacity_core"]
        )
        has_strong_20 = any(m["pct_chg"] >= 4.0 for m in roles["pioneer_20cm"])
        has_low_follow = any(m["pct_chg"] >= 1.5 for m in roles["low_catchup"])
        echelon_score = round(
            (35.0 if has_locked_front else (15.0 if roles["front_leader"] and roles["front_leader"][0]["pct_chg"] >= 4 else 0.0))
            + (25.0 if has_strong_cap else 0.0)
            + (22.0 if has_strong_20 else 0.0)
            + (18.0 if has_low_follow else 0.0),
            1,
        )
        sec_broken_rate = zb_cnt / max(1, lu_cnt + zb_cnt) * 100.0
        seal_stability_score = round(
            max(
                0.0,
                min(
                    100.0,
                    (60.0 + min(40.0, lu_cnt * 7.0) - sec_broken_rate * 0.85 - dt_cnt * 18.0)
                    if (lu_cnt + zb_cnt) > 0
                    else (50.0 + sec_avg_pct * 8.0 - dt_cnt * 15.0),
                ),
            ),
            1,
        )
        core_nets = [
            m["main_net_inflow"]
            for grp in ("front_leader", "capacity_core", "pioneer_20cm")
            for m in roles[grp]
            if m["main_net_inflow"] != 0
        ]
        core_net_pos_ratio = (
            sum(1 for x in core_nets if x > 0) / len(core_nets) if core_nets else 0.5
        )
        capital_resonance_score = round(
            max(
                0.0,
                min(
                    100.0,
                    50.0
                    + max(-30.0, min(30.0, sec_net_inflow / 3e8 * 15.0))
                    + (core_net_pos_ratio - 0.5) * 40.0,
                ),
            ),
            1,
        )

        drive_score = round(
            diffusion_score * 0.25
            + sync_pulse_score * 0.20
            + echelon_score * 0.25
            + seal_stability_score * 0.15
            + capital_resonance_score * 0.15,
            1,
        )
        drive_grade = (
            "强共振主攻"
            if drive_score >= 72
            else ("结构联动" if drive_score >= 52 else ("孤军弱联动" if drive_score >= 35 else "失血退潮"))
        )

        # 5 大防拉高诱多 / 主力出货红灯诊断
        target_member = next((m for m in members if m["is_focus"]), None) or (
            roles["front_leader"][0] if roles["front_leader"] else members[0]
        )
        trap_flags: list[dict[str, Any]] = []
        if target_member is not None:
            if (
                (target_member["ret_3m"] >= 2.8 or (target_member["pct_chg"] >= 4.0 and target_member["vol_burst_3m"] >= 2.2))
                and avg_ret3 < 0.35
                and up_ratio < 38.0
                and lu_cnt <= 1
            ):
                trap_flags.append(
                    {
                        "code": "lone_wolf_spike",
                        "severity": "danger",
                        "title": "独狼脉冲·板块无响应",
                        "detail": f"{target_member['name']} 快速拉升(3m {target_member['ret_3m']:+.2f}%)，但板块红盘仅 {up_ratio:.0f}%、均速 {avg_ret3:+.2f}%，谨防借板块名义独立诱多。",
                    }
                )
            if (
                target_member["pct_chg"] >= 2.5
                and (target_member["main_net_inflow"] < -1.5e7 or target_member["main_net_ratio"] <= -4.0)
            ):
                trap_flags.append(
                    {
                        "code": "price_flow_divergence",
                        "severity": "danger",
                        "title": "拉高出货·主力资金顶背离",
                        "detail": f"{target_member['name']} 涨 {target_member['pct_chg']:+.2f}%，但主力净流出 {target_member['main_net_inflow'] / 1e8:+.2f} 亿({target_member['main_net_ratio']:+.1f}%)，典型拉高派发特征。",
                    }
                )
            weak_cap = next(
                (
                    c
                    for c in roles["capacity_core"]
                    if c["symbol"] != target_member["symbol"]
                    and (c["dist_vwap_pct"] <= -1.0 or c["ret_3m"] <= -1.2 or c["pct_chg"] <= -2.0)
                ),
                None,
            )
            if weak_cap is not None and target_member["pct_chg"] >= 2.0:
                # 精准区分「跌破均价线」与「承压走弱」，消除 +0.75% 却说跌破均价线的自相矛盾
                cap_state = (
                    "跌破均价线"
                    if weak_cap["dist_vwap_pct"] <= -0.8
                    else ("急跌跳水" if weak_cap["ret_3m"] <= -1.2 else "大幅走弱承压")
                )
                trap_flags.append(
                    {
                        "code": "capacity_core_betrayal",
                        "severity": "warn",
                        "title": "中军背刺·大资金未配合",
                        "detail": f"容量中军 {weak_cap['name']} {cap_state}(现 {weak_cap['pct_chg']:+.2f}%, 偏离VWAP {weak_cap['dist_vwap_pct']:+.2f}%)，缺乏大资金护盘承接。",
                    }
                )
            front_warn = next(
                (
                    f
                    for f in roles["front_leader"]
                    if f["symbol"] != target_member["symbol"]
                    and (f["is_broken"] or f["seal_delta_1m_pct"] <= -40.0 or f["drawdown_from_high_pct"] <= -3.5)
                ),
                None,
            )
            if front_warn is not None and target_member["pct_chg"] >= 1.5:
                trap_flags.append(
                    {
                        "code": "leader_seal_retreat",
                        "severity": "danger",
                        "title": "前排松动/炸板·警惕后排接飞刀",
                        "detail": f"锚定前排 {front_warn['name']} 出现炸板或封单衰减({front_warn['seal_delta_1m_pct']:+.0f}%)，后排切勿借余温追高。",
                    }
                )
            if target_member["dist_vwap_pct"] >= 4.2 and not target_member["is_limit_up"]:
                extra_wall = (
                    f"且卖五/买五挂单比达 {target_member['ask_bid_ratio']:.1f}x"
                    if target_member["ask_bid_ratio"] >= 2.0
                    else "乖离过大"
                )
                trap_flags.append(
                    {
                        "code": "vwap_overstretch",
                        "severity": "warn",
                        "title": "分时偏离均价线过冲",
                        "detail": f"{target_member['name']} 偏离 VWAP 达 {target_member['dist_vwap_pct']:+.2f}%，{extra_wall}，追高盈亏比极差。",
                    }
                )

        danger_cnt = sum(1 for f in trap_flags if f["severity"] == "danger")
        if danger_cnt >= 2 or (danger_cnt >= 1 and len(trap_flags) >= 2):
            trap_level = "danger"
            trap_verdict = "高危诱多/出货嫌疑"
            action_guidance = "严禁追高接力；若已持仓且无法快速放量封板，趁脉冲反抽果断减仓兑现。"
        elif len(trap_flags) >= 1 or drive_score < 45:
            trap_level = "caution"
            trap_verdict = "结构分歧·防独狼拉高回落"
            action_guidance = "板块协同不充分，只观察回踩 VWAP 缩量承接或等前排重新加强，绝不半路追高。"
        else:
            trap_level = "safe"
            trap_verdict = "板块真共振进攻"
            action_guidance = (
                "前排、中军与 20cm 形成良性联动；前排买不到时优先看 20cm 弹性先锋或容量中军回踩 VWAP 承接点。"
                if has_locked_front
                else "板块多角色同步走强，围绕前排核心与放量低位补涨顺势博弈，以 VWAP 为日内风控锚。"
            )

        compare_targets: list[dict[str, Any]] = []
        picked_syms: set[str] = set()

        def _pick(item: dict[str, Any] | None) -> None:
            if item is None or item["symbol"] in picked_syms or len(compare_targets) >= 6:
                return
            picked_syms.add(item["symbol"])
            compare_targets.append(item)

        if target_member is not None and target_member["is_focus"]:
            _pick(target_member)
        for grp in ("front_leader", "capacity_core", "pioneer_20cm", "low_catchup", "drag_anchor"):
            if roles[grp]:
                _pick(roles[grp][0])
        if len(compare_targets) < 6 and len(roles["front_leader"]) > 1:
            _pick(roles["front_leader"][1])

        overlay_series: list[dict[str, Any]] = []
        sector_composite_points: list[dict[str, Any]] = []
        if include_bars and compare_targets:
            overlay_series, sector_composite_points = await self._build_synced_intraday_overlay(
                compare_targets, target_td=target_td, is_historical=is_historical
            )

        sector_timeline: list[dict[str, Any]] = []
        try:
            sector_timeline = await self._lake.run_async(
                self._lake.get_intraday_sector_timeline, target_td, [clean_concept]
            )
        except Exception:  # noqa: BLE001
            pass

        role_order = {
            "front_leader": 0,
            "pioneer_20cm": 1,
            "capacity_core": 2,
            "low_catchup": 3,
            "follower": 4,
            "drag_anchor": 5,
        }
        members.sort(key=lambda m: (role_order.get(m["role_key"], 9), -m["pct_chg"], -m["amount"]))

        return {
            "as_of": dt_now.isoformat(timespec="seconds"),
            "trade_date": target_td,
            "session": trading_calendar.get_session(dt_now).value,
            "is_historical": is_historical,
            "flow_source": flow_src,
            "concept": clean_concept,
            "focus_symbol": focus_sym,
            "related_concepts": related_concepts[:8],
            "sector_summary": {
                "total_peers": len(members),
                "up_ratio_pct": up_ratio,
                "gt3_ratio_pct": gt3_ratio,
                "avg_pct_chg": round(sec_avg_pct, 2),
                "avg_ret_3m": avg_ret3,
                "limit_up_count": lu_cnt,
                "broken_count": zb_cnt,
                "limit_down_count": dt_cnt,
                "main_net_inflow": round(sec_net_inflow, 2),
            },
            "drive_assessment": {
                "score": drive_score,
                "grade": drive_grade,
                "sub_scores": {
                    "diffusion": diffusion_score,
                    "sync_pulse": sync_pulse_score,
                    "echelon": echelon_score,
                    "seal_stability": seal_stability_score,
                    "capital_resonance": capital_resonance_score,
                },
            },
            "trap_diagnosis": {
                "target_symbol": target_member["symbol"] if target_member else "",
                "target_name": target_member["name"] if target_member else "",
                "risk_level": trap_level,
                "verdict": trap_verdict,
                "flags": trap_flags,
                "action_guidance": action_guidance,
            },
            "roles": roles,
            "overlay_series": overlay_series,
            "sector_composite_curve": sector_composite_points,
            "sector_timeline": sector_timeline,
            "members": members[:40],
        }

    async def _build_synced_intraday_overlay(
        self,
        targets: list[dict[str, Any]],
        *,
        target_td: str,
        is_historical: bool,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """并发拉取或读取归档 1m 分时（修复 count=260 与 dict 字段解析 + 12s 单票缓存）。"""
        syms = [t["symbol"] for t in targets]
        archived: dict[str, list[dict[str, Any]]] = {}
        try:
            archived = await self._lake.run_async(
                self._lake.get_intraday_focus_bars, target_td, syms
            )
        except Exception:  # noqa: BLE001
            archived = {}

        sem = asyncio.Semaphore(6)

        async def _load_one(item: dict[str, Any]) -> dict[str, Any]:
            sym = item["symbol"]
            prev_close = float(item.get("prev_close") or 0.0)
            up_lim, _ = calc_limit_prices(prev_close, sym, item.get("name") or sym)
            pts: list[dict[str, Any]] = []

            if archived.get(sym):
                for b in archived[sym]:
                    close_px = float(b["close"])
                    pct_v = float(b.get("pct_chg") or 0.0)
                    if pct_v == 0.0 and prev_close > 0:
                        pct_v = round((close_px - prev_close) / prev_close * 100.0, 2)
                    vw = b.get("vwap")
                    vw_pct = (
                        round((float(vw) - prev_close) / prev_close * 100.0, 2)
                        if (vw and prev_close > 0)
                        else None
                    )
                    pts.append(
                        {
                            "hhmm": b["hhmm"],
                            "price": round(close_px, 3),
                            "pct": pct_v,
                            "vwap": round(float(vw), 3) if vw else None,
                            "vwap_pct": vw_pct,
                            "volume": float(b.get("volume") or 0.0),
                            "amount": float(b.get("amount") or 0.0),
                        }
                    )
            elif not is_historical:
                bar_cache_key = f"linkage:1m_pts:{target_td}:{sym}"
                cached_pts = await self._cache.get(bar_cache_key)
                if cached_pts is not None:
                    pts = cached_pts
                else:
                    async with sem:
                        try:
                            bars, _ = await asyncio.wait_for(
                                self._router.fetch_period_bars(sym, period="1m", count=260),
                                timeout=6.5,
                            )
                        except Exception:  # noqa: BLE001
                            bars = []
                    if bars:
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
                        ref_prev = prev_close
                        if ref_prev <= 0 and filtered:
                            ref_prev = float(_bar_field(filtered[0], "open", 0.0) or _bar_field(filtered[0], "close", 0.0))
                        cum_vol = 0.0
                        cum_amt = 0.0
                        by_hhmm_pt: dict[str, dict[str, Any]] = {}
                        for b in filtered:
                            hhmm = _extract_hhmm(str(_bar_field(b, "time", "")))
                            if not hhmm or hhmm < "09:30" or hhmm > "15:00" or ("11:30" < hhmm < "13:00"):
                                continue
                            if hhmm == "13:00":
                                hhmm = "13:01"
                            c_px = float(_bar_field(b, "close", 0.0) or 0.0)
                            vol = max(0.0, float(_bar_field(b, "volume", 0.0) or 0.0))
                            raw_amt = _bar_field(b, "amount")
                            amt = float(raw_amt) if (raw_amt is not None and float(raw_amt) > 0) else vol * c_px
                            raw_vwap = _bar_field(b, "vwap")
                            if raw_vwap is not None and float(raw_vwap) > 0:
                                vwap_px = float(raw_vwap)
                            else:
                                cum_vol += vol
                                cum_amt += amt
                                vwap_px = (cum_amt / cum_vol) if cum_vol > 0 else c_px
                            if vwap_px < c_px * 0.7 or vwap_px > c_px * 1.3:
                                vwap_px = c_px
                            pct_v = round((c_px - ref_prev) / ref_prev * 100.0, 2) if ref_prev > 0 else 0.0
                            vw_pct = round((vwap_px - ref_prev) / ref_prev * 100.0, 2) if ref_prev > 0 else 0.0
                            by_hhmm_pt[hhmm] = {
                                "hhmm": hhmm,
                                "price": round(c_px, 3),
                                "pct": pct_v,
                                "vwap": round(vwap_px, 3),
                                "vwap_pct": vw_pct,
                                "volume": round(vol, 2),
                                "amount": round(amt, 2),
                            }
                        pts = [by_hhmm_pt[k] for k in sorted(by_hhmm_pt.keys())]
                        if pts:
                            ttl_1m = 15.0 if trading_calendar.is_market_live() else 300.0
                            await self._cache.set(bar_cache_key, pts, ttl_seconds=ttl_1m)

            events: list[dict[str, Any]] = []
            sealed_once = False
            broken_once = False
            ignited_once = False
            broke_vwap_once = False
            for idx, p in enumerate(pts):
                px = p["price"]
                if up_lim > 0 and not sealed_once and px >= up_lim - 0.015:
                    sealed_once = True
                    events.append({"hhmm": p["hhmm"], "type": "first_seal", "label": "首封", "pct": p["pct"]})
                elif sealed_once and not broken_once and up_lim > 0 and px < up_lim - 0.03:
                    broken_once = True
                    events.append({"hhmm": p["hhmm"], "type": "broken", "label": "炸板", "pct": p["pct"]})
                if idx >= 3 and not ignited_once:
                    jump3 = p["pct"] - pts[idx - 3]["pct"]
                    if jump3 >= 2.8:
                        ignited_once = True
                        events.append({"hhmm": p["hhmm"], "type": "ignition", "label": "点火", "pct": p["pct"]})
                if (
                    idx >= 10
                    and not broke_vwap_once
                    and p["vwap_pct"] is not None
                    and p["pct"] < p["vwap_pct"] - 1.2
                    and pts[idx - 1]["pct"] >= (pts[idx - 1]["vwap_pct"] or -99) - 0.5
                ):
                    broke_vwap_once = True
                    events.append({"hhmm": p["hhmm"], "type": "break_vwap", "label": "破均线", "pct": p["pct"]})

            return {
                "symbol": sym,
                "name": item["name"],
                "role_key": item["role_key"],
                "role_label": item["role_label"],
                "is_focus": bool(item.get("is_focus")),
                "pct_chg": item["pct_chg"],
                "dist_vwap_pct": item["dist_vwap_pct"],
                "points": pts,
                "events": events[:4],
            }

        series_list = await asyncio.gather(*[_load_one(t) for t in targets])

        by_hhmm: dict[str, list[float]] = defaultdict(list)
        for s in series_list:
            for p in s["points"]:
                by_hhmm[p["hhmm"]].append(p["pct"])
        composite = [
            {"hhmm": hh, "pct": round(sum(vals) / len(vals), 2)}
            for hh, vals in sorted(by_hhmm.items())
            if vals
        ]
        return list(series_list), composite

    # =========================================================================
    # 3. 盘中资金进攻 vs 退潮双翼雷达 & 盘中决策指引（带 6s 缓存防高频重复遍历）
    # =========================================================================
    async def get_intraday_radar(
        self, trade_date: str | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        """聚合全天板块强度赛跑、进攻/退潮双翼、跷跷板、电风扇轮动、情绪轨、对齐官方四池的负反馈墙与决策指引。"""
        dt_now = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        effective_td = trading_calendar.effective_data_trading_day(dt_now).isoformat()
        target_td = (trade_date or effective_td).strip()[:10]
        is_live = trading_calendar.is_market_live(dt_now) and target_td == effective_td

        radar_cache_key = f"linkage:radar:{target_td}"
        cached_radar = await self._cache.get(radar_cache_key)
        if cached_radar is not None:
            return cached_radar

        if is_live:
            await self.capture_intraday_timeline_frame(now=dt_now, force=False)

        _, concept_syms, name_map, ind_map = await self._load_concept_members_and_map()
        dual_sectors, _, flow_src = await self._fetch_dual_sector_flows(ind_map)
        quote_map = await self._ensure_quote_map()
        micro_map = self._universe.get_microstructure_map()

        sec_timeline_raw, sent_timeline, hot_rows = await asyncio.gather(
            self._lake.run_async(self._lake.get_intraday_sector_timeline, target_td, None),
            self._lake.run_async(self._lake.get_intraday_sentiment_timeline, target_td),
            self.sync_hot_rank(now=dt_now, force=False),
        )

        tl_by_sector: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in sec_timeline_raw:
            tl_by_sector[row["sector_name"]].append(row)

        total_mkt_amt = sum(q.amount for q in quote_map.values() if q.amount > 0) or 1.0
        sector_cards: list[dict[str, Any]] = []
        for sf in dual_sectors:
            th = sf["theme"]
            if is_noise_concept(th):
                continue
            _, peer_s = self._resolve_peer_symbols(th, concept_syms)
            mems = [quote_map[s] for s in peer_s if s in quote_map and quote_map[s].price > 0]
            lu_cnt = 0
            zb_cnt = 0
            dt_cnt = 0
            up_cnt = 0
            ret3_vals: list[float] = []
            sec_amt = 0.0
            cap_below_vwap = 0
            cap_total = 0
            leader_q: QuoteSnapshot | None = None
            for q in mems:
                if "退市" in (q.name or "") or (q.name or "").endswith("退"):
                    continue
                if q.pct_chg > 0:
                    up_cnt += 1
                sec_amt += max(0.0, q.amount)
                up_lim, dn_lim = calc_limit_prices(q.prev_close, q.symbol, q.name)
                if up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0:
                    lu_cnt += 1
                elif up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03:
                    zb_cnt += 1
                if dn_lim > 0 and q.price <= dn_lim + 0.01 and q.pct_chg < 0:
                    dt_cnt += 1
                m = micro_map.get(q.symbol)
                if m is not None:
                    ret3_vals.append(m.ret_3m)
                if _circ_mv_yi(q) >= 120.0 or q.amount >= 10e8:
                    cap_total += 1
                    if m is not None and m.dist_vwap_pct < -0.5:
                        cap_below_vwap += 1
                if leader_q is None or (q.pct_chg, q.amount) > (leader_q.pct_chg, leader_q.amount):
                    leader_q = q

            hist = tl_by_sector.get(th) or []
            net_now = float(sf.get("main_net_inflow") or 0.0)
            net_delta_15m = (
                round(net_now - float(hist[max(0, len(hist) - 10)]["main_net_inflow"]), 2)
                if len(hist) >= 2
                else 0.0
            )
            pct_now = (
                float(sf["avg_pct_chg"])
                if sf.get("avg_pct_chg") is not None
                else (round(sum(q.pct_chg for q in mems) / len(mems), 2) if mems else 0.0)
            )
            pct_delta_15m = (
                round(pct_now - float(hist[max(0, len(hist) - 10)]["avg_pct"]), 2)
                if len(hist) >= 2
                else 0.0
            )
            up_ratio = round(up_cnt / len(mems) * 100.0, 1) if mems else (
                65.0 if pct_now > 0.5 else (35.0 if pct_now < -0.5 else 50.0)
            )
            avg_ret3 = round(sum(ret3_vals) / len(ret3_vals), 2) if ret3_vals else 0.0
            amt_share = round(sec_amt / total_mkt_amt * 100.0, 2) if sec_amt > 0 else 0.0

            attack_score = round(
                max(0.0, net_now / 1e8) * 3.5
                + max(0.0, net_delta_15m / 1e8) * 5.0
                + lu_cnt * 4.2
                + max(0.0, pct_now) * 4.5
                + max(0.0, avg_ret3) * 6.0
                + max(0.0, up_ratio - 50.0) * 0.25
                - zb_cnt * 2.5
                - dt_cnt * 6.0,
                1,
            )
            retreat_score = round(
                max(0.0, -net_now / 1e8) * 3.5
                + max(0.0, -net_delta_15m / 1e8) * 5.0
                + zb_cnt * 5.5
                + dt_cnt * 9.0
                + max(0.0, -pct_now) * 5.0
                + max(0.0, -pct_delta_15m) * 4.5
                + (cap_below_vwap / max(1, cap_total)) * 12.0,
                1,
            )

            if lu_cnt >= 3 and net_now > 0 and zb_cnt <= max(1, lu_cnt // 3):
                phase_tag = "主线强攻"
            elif pct_delta_15m >= 0.8 and net_delta_15m > 0:
                phase_tag = "资金抢筹回流"
            elif pct_now >= 1.0 and net_now < -1e8:
                phase_tag = "拉高分歧/兑现"
            elif zb_cnt >= 2 or dt_cnt >= 1 or (net_now < -3e8 and pct_now < 0):
                phase_tag = "退潮失血"
            elif pct_now > 0.3:
                phase_tag = "温和轮动"
            else:
                phase_tag = "弱势承压"

            sector_cards.append(
                {
                    "theme": th,
                    "sector_type": sf.get("sector_type", "concept"),
                    "avg_pct_chg": round(pct_now, 2),
                    "ret_3m": avg_ret3,
                    "pct_delta_15m": pct_delta_15m,
                    "main_net_inflow": round(net_now, 2),
                    "main_net_ratio": round(float(sf.get("main_net_ratio") or 0.0), 2),
                    "net_delta_15m": net_delta_15m,
                    "amount_share_pct": amt_share,
                    "limit_up_count": lu_cnt,
                    "broken_count": zb_cnt,
                    "limit_down_count": dt_cnt,
                    "up_ratio_pct": up_ratio,
                    "leader_symbol": leader_q.symbol if leader_q else "",
                    "leader_name": leader_q.name if leader_q else str(sf.get("leader_name") or "—"),
                    "leader_pct": round(leader_q.pct_chg, 2) if leader_q else round(float(sf.get("leader_pct") or 0.0), 2),
                    "attack_score": attack_score,
                    "retreat_score": retreat_score,
                    "phase_tag": phase_tag,
                }
            )

        attack_sectors = sorted(
            [c for c in sector_cards if c["main_net_inflow"] > 0 or c["avg_pct_chg"] > 0.5 or c["limit_up_count"] >= 2],
            key=lambda c: (1 if c["up_ratio_pct"] > 0 and c["leader_symbol"] else 0, c["attack_score"]),
            reverse=True,
        )[:12]
        retreat_sectors = sorted(
            [c for c in sector_cards if c["main_net_inflow"] < 0 or c["avg_pct_chg"] < -0.3 or c["broken_count"] >= 2 or c["limit_down_count"] >= 1],
            key=lambda c: c["retreat_score"],
            reverse=True,
        )[:10]

        race_names = list(
            dict.fromkeys(
                [c["theme"] for c in attack_sectors[:5]] + [c["theme"] for c in retreat_sectors[:3]]
            )
        )
        race_series: list[dict[str, Any]] = []
        for rname in race_names:
            hist = tl_by_sector.get(rname) or []
            card = next((c for c in sector_cards if c["theme"] == rname), None)
            side = "attack" if any(c["theme"] == rname for c in attack_sectors[:5]) else "retreat"
            pts = [
                {
                    "tick_time": h["tick_time"],
                    "avg_pct": h["avg_pct"],
                    "main_net_yi": round(h["main_net_inflow"] / 1e8, 2),
                    "limit_up_count": h["limit_up_count"],
                }
                for h in hist
            ]
            if not pts and card is not None:
                pts = [
                    {
                        "tick_time": dt_now.strftime("%H:%M") if is_live else "15:00",
                        "avg_pct": card["avg_pct_chg"],
                        "main_net_yi": round(card["main_net_inflow"] / 1e8, 2),
                        "limit_up_count": card["limit_up_count"],
                    }
                ]
            race_series.append(
                {
                    "theme": rname,
                    "side": side,
                    "latest_pct": card["avg_pct_chg"] if card else (pts[-1]["avg_pct"] if pts else 0.0),
                    "latest_net_yi": round((card["main_net_inflow"] if card else 0.0) / 1e8, 2),
                    "points": pts,
                }
            )

        seesaw_pairs = self._detect_seesaw_pairs(tl_by_sector, attack_sectors[:8], retreat_sectors[:8])
        fan_rotation = self._compute_fan_rotation(sec_timeline_raw, attack_sectors)
        negative_wall = await self._build_negative_feedback_wall(quote_map, micro_map, ind_map)

        hot_top = hot_rows[:25]
        hot_surges = sorted(
            [r for r in hot_rows if int(r.get("rank_change") or 0) > 0],
            key=lambda r: (int(r.get("rank_change") or 0), -int(r.get("rank") or 999)),
            reverse=True,
        )[:15]
        if not hot_surges:
            hot_surges = hot_rows[:12]

        auction_sector_matrix = await self._build_auction_sector_matrix(target_td, concept_syms, name_map)

        gate_info: dict[str, Any] | None = None
        if self._intraday is not None:
            try:
                gate_info = await self._intraday.evaluate_live_gate()
            except Exception:  # noqa: BLE001
                pass
        playbook = self._build_intraday_decision_playbook(
            dt_now=dt_now,
            gate=gate_info,
            attack_sectors=attack_sectors,
            retreat_sectors=retreat_sectors,
            seesaw_pairs=seesaw_pairs,
            fan_rotation=fan_rotation,
            negative_wall=negative_wall,
        )

        result = {
            "as_of": dt_now.isoformat(timespec="seconds"),
            "trade_date": target_td,
            "session": trading_calendar.get_session(dt_now).value,
            "flow_source": flow_src,
            "timeline_points_count": len(sent_timeline),
            "gate": gate_info,
            "decision_playbook": playbook,
            "fan_rotation": fan_rotation,
            "seesaw_pairs": seesaw_pairs,
            "sector_race_series": race_series,
            "attack_sectors": attack_sectors,
            "retreat_sectors": retreat_sectors,
            "sentiment_intraday_curve": sent_timeline,
            "negative_feedback_wall": negative_wall,
            "hot_rank_top": hot_top,
            "hot_rank_surges": hot_surges,
            "auction_sector_matrix": auction_sector_matrix,
        }
        await self._cache.set(radar_cache_key, result, ttl_seconds=6.0 if is_live else 30.0)
        return result

    def _detect_seesaw_pairs(
        self,
        tl_by_sector: dict[str, list[dict[str, Any]]],
        attacks: list[dict[str, Any]],
        retreats: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        pairs: list[dict[str, Any]] = []
        for a in attacks[:6]:
            hist_a = {h["tick_time"]: h["avg_pct"] for h in (tl_by_sector.get(a["theme"]) or [])}
            for r in retreats[:6]:
                if a["theme"] == r["theme"]:
                    continue
                hist_r = {h["tick_time"]: h["avg_pct"] for h in (tl_by_sector.get(r["theme"]) or [])}
                common_ts = sorted(set(hist_a.keys()) & set(hist_r.keys()))[-20:]
                if len(common_ts) >= 6:
                    xs = [hist_a[t] for t in common_ts]
                    ys = [hist_r[t] for t in common_ts]
                    corr = _pearson(xs, ys)
                    if corr is not None and corr <= -0.55:
                        pairs.append(
                            {
                                "from_sector": r["theme"],
                                "to_sector": a["theme"],
                                "correlation": corr,
                                "from_pct": r["avg_pct_chg"],
                                "to_pct": a["avg_pct_chg"],
                                "from_net_yi": round(r["main_net_inflow"] / 1e8, 2),
                                "to_net_yi": round(a["main_net_inflow"] / 1e8, 2),
                                "note": f"近{len(common_ts)}帧负相关({corr:.2f})：资金从【{r['theme']}】流向【{a['theme']}】",
                            }
                        )
        if not pairs and attacks and retreats:
            top_a = attacks[0]
            top_r = retreats[0]
            if (
                top_a["theme"] != top_r["theme"]
                and top_a["main_net_inflow"] >= 3e8
                and top_r["main_net_inflow"] <= -3e8
                and top_a["avg_pct_chg"] >= 0.8
                and top_r["avg_pct_chg"] <= -0.5
            ):
                pairs.append(
                    {
                        "from_sector": top_r["theme"],
                        "to_sector": top_a["theme"],
                        "correlation": None,
                        "from_pct": top_r["avg_pct_chg"],
                        "to_pct": top_a["avg_pct_chg"],
                        "from_net_yi": round(top_r["main_net_inflow"] / 1e8, 2),
                        "to_net_yi": round(top_a["main_net_inflow"] / 1e8, 2),
                        "note": f"资金流显著对冲：【{top_r['theme']}】流出 {top_r['main_net_inflow']/1e8:.1f}亿，【{top_a['theme']}】流入 +{top_a['main_net_inflow']/1e8:.1f}亿",
                    }
                )
        pairs.sort(key=lambda p: (p["correlation"] if p["correlation"] is not None else -0.5))
        return pairs[:4]

    def _compute_fan_rotation(
        self,
        sec_timeline_raw: list[dict[str, Any]],
        attack_sectors: list[dict[str, Any]],
    ) -> dict[str, Any]:
        by_tick: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sec_timeline_raw:
            by_tick[r["tick_time"]].append(r)

        ticks = sorted(by_tick.keys())
        switches = 0
        prev_leader = ""
        unique_leaders: list[str] = []
        for tk in ticks:
            rows = by_tick[tk]
            best = max(rows, key=lambda x: (x["avg_pct"], x["main_net_inflow"]))
            if prev_leader and best["sector_name"] != prev_leader:
                switches += 1
            prev_leader = best["sector_name"]
            if prev_leader not in unique_leaders:
                unique_leaders.append(prev_leader)

        top3_share = round(sum(c["amount_share_pct"] for c in attack_sectors[:3]), 1)
        top_lu = attack_sectors[0]["limit_up_count"] if attack_sectors else 0

        if switches >= 5 or (len(unique_leaders) >= 4 and top_lu <= 2):
            regime = "电风扇高速轮动"
            level = "danger"
            advice = "主线无持续性、盘中频繁换领涨板块，严禁追高打板，仅适合潜伏低吸或减仓观望。"
        elif switches >= 3 or (top_lu <= 3 and len(unique_leaders) >= 3):
            regime = "多线轮动分化"
            level = "warn"
            advice = "题材轮动偏快，严控追涨仓位，仅聚焦有涨停梯队与中军配合的前 2 条核心主线。"
        else:
            regime = "主线聚焦共振"
            level = "ok"
            advice = "资金聚焦度良好，围绕主线前排核心、20cm 弹性先锋与容量中军顺势做多。"

        return {
            "regime": regime,
            "level": level,
            "leader_switches": switches,
            "unique_leaders_count": len(unique_leaders),
            "unique_leaders": unique_leaders[:6],
            "sampled_ticks": len(ticks),
            "top3_amount_share_pct": top3_share,
            "advice": advice,
        }

    async def _build_negative_feedback_wall(
        self,
        quote_map: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
    ) -> dict[str, Any]:
        """构建与官方四池严格口径对齐的负反馈监控墙（杜绝跌停 24 家却报 0 家安全的严重错位）。"""
        items_by_sym: dict[str, dict[str, Any]] = {}
        limit_down_seal_yi = 0.0
        big_drawdown_cnt = 0
        limit_down_cnt = 0
        broken_cnt = 0
        prev_high_board_avg: float | None = None
        prev_lu_syms: dict[str, int] = {}

        # 1. 优先对接官方四池真实统计作为底盘（保证与 /sentiment 与总闸门 100% 一致）
        if self._short_term is not None:
            try:
                sl = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
                sent = sl.get("sentiment") or {}
                pools = sl.get("pools") or {}
                prev_high_board_avg = sent.get("prev_multi_board_premium")
                limit_down_cnt = int(sent.get("limit_down_count") or len(pools.get("limit_down") or []))
                big_drawdown_cnt = int(sent.get("big_drawdown_count") or 0)
                broken_cnt = len(pools.get("broken") or [])
                if sent.get("limit_down_seal_amount_yi"):
                    limit_down_seal_yi = float(sent["limit_down_seal_amount_yi"])

                for p in pools.get("prev_limit_up") or []:
                    sym = p["symbol"]
                    pb = int(p.get("prev_boards") or 1)
                    prev_lu_syms[sym] = pb
                    cur_pct = float(p.get("current_pct") or 0.0)
                    if pb >= 2 and cur_pct <= -4.5:
                        items_by_sym[sym] = {
                            "symbol": sym,
                            "name": p.get("name") or sym,
                            "theme": normalize_theme_name(p.get("theme") or ind_map.get(sym, "A股")),
                            "price": round(float(p.get("price") or 0.0), 2),
                            "pct_chg": round(cur_pct, 2),
                            "drawdown_pct": round(min(0.0, cur_pct), 2),
                            "amount": round(float(p.get("amount") or 0.0), 2),
                            "prev_boards": pb,
                            "tag": f"昨{pb}板高标核按钮",
                            "severity": 4,
                        }

                for dt_it in (pools.get("limit_down") or [])[:12]:
                    sym = dt_it["symbol"]
                    if sym not in items_by_sym:
                        items_by_sym[sym] = {
                            "symbol": sym,
                            "name": dt_it.get("name") or sym,
                            "theme": normalize_theme_name(dt_it.get("theme") or ind_map.get(sym, "A股")),
                            "price": round(float(dt_it.get("price") or 0.0), 2),
                            "pct_chg": round(float(dt_it.get("pct_chg") or -10.0), 2),
                            "drawdown_pct": round(-float(dt_it.get("pullback_pct") or 0.0) or round(float(dt_it.get("pct_chg") or -10.0), 2), 2),
                            "amount": round(float(dt_it.get("amount") or 0.0), 2),
                            "prev_boards": prev_lu_syms.get(sym, 0),
                            "tag": "跌停按死",
                            "severity": 3,
                        }

                for zb_it in (pools.get("broken") or [])[:12]:
                    sym = zb_it["symbol"]
                    pb_val = float(zb_it.get("pullback_pct") or 0.0)
                    if sym not in items_by_sym and pb_val >= 6.0:
                        items_by_sym[sym] = {
                            "symbol": sym,
                            "name": zb_it.get("name") or sym,
                            "theme": normalize_theme_name(zb_it.get("theme") or ind_map.get(sym, "A股")),
                            "price": round(float(zb_it.get("price") or 0.0), 2),
                            "pct_chg": round(float(zb_it.get("pct_chg") or 0.0), 2),
                            "drawdown_pct": round(-pb_val, 2),
                            "amount": round(float(zb_it.get("amount") or 0.0), 2),
                            "prev_boards": prev_lu_syms.get(sym, 0),
                            "tag": "炸板大回撤",
                            "severity": 2 if pb_val < 10.0 else 3,
                        }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"负反馈墙融合官方四池跳过: {exc}")

        # 2. 用全市场快照交叉补充盘中大面与跌停封单
        snap_dt = 0
        snap_zb = 0
        snap_dd = 0
        for sym, q in quote_map.items():
            if q.price <= 0 or q.prev_close <= 0 or "ST" in (q.name or "").upper():
                continue
            up_lim, dn_lim = calc_limit_prices(q.prev_close, sym, q.name)
            dd_pct = round((q.price - q.high) / q.high * 100.0, 2) if q.high > 0 else 0.0
            is_dt = dn_lim > 0 and q.price <= dn_lim + 0.01 and q.pct_chg < 0
            is_zb = up_lim > 0 and q.high >= up_lim - 0.01 and q.price < up_lim - 0.03
            prev_b = prev_lu_syms.get(sym, 0)

            if dd_pct <= -10.0:
                snap_dd += 1
            if is_zb:
                snap_zb += 1
            if is_dt:
                snap_dt += 1
                if limit_down_seal_yi <= 0 and q.asks:
                    limit_down_seal_yi += (q.asks[0].price * q.asks[0].volume_lots * 100.0) / 1e8

            if sym in items_by_sym:
                if dd_pct < items_by_sym[sym]["drawdown_pct"]:
                    items_by_sym[sym]["drawdown_pct"] = dd_pct
                continue

            tag = ""
            severity = 0
            if prev_b >= 2 and q.pct_chg <= -5.0:
                tag = f"昨{prev_b}板高标核按钮"
                severity = 4
            elif is_dt and q.amount >= 1e8:
                tag = "放量跌停按死"
                severity = 3
            elif dd_pct <= -10.0 and q.amount >= 1.5e8:
                tag = f"日内大面({dd_pct:.1f}%)"
                severity = 3
            elif is_zb and dd_pct <= -6.0 and q.amount >= 2e8:
                tag = "天地板/深水炸板"
                severity = 2

            if severity > 0:
                items_by_sym[sym] = {
                    "symbol": sym,
                    "name": q.name or sym,
                    "theme": normalize_theme_name(ind_map.get(sym, "A股")),
                    "price": round(q.price, 2),
                    "pct_chg": round(q.pct_chg, 2),
                    "drawdown_pct": dd_pct,
                    "amount": round(q.amount, 2),
                    "prev_boards": prev_b,
                    "tag": tag,
                    "severity": severity,
                }

        limit_down_cnt = max(limit_down_cnt, snap_dt)
        broken_cnt = max(broken_cnt, snap_zb)
        big_drawdown_cnt = max(big_drawdown_cnt, snap_dd)

        items = sorted(
            items_by_sym.values(),
            key=lambda x: (x["severity"], abs(x["drawdown_pct"]), x["amount"]),
            reverse=True,
        )
        high_risk_cnt = sum(1 for x in items if x["severity"] >= 3)
        alert_level = (
            "danger"
            if (limit_down_cnt >= 15 or big_drawdown_cnt >= 20 or high_risk_cnt >= 8)
            else ("warn" if (limit_down_cnt >= 6 or big_drawdown_cnt >= 8 or high_risk_cnt >= 3) else "ok")
        )
        summary = (
            f"跌停 {limit_down_cnt} 家 · 日内大面(≥10%回撤) {big_drawdown_cnt} 家 · 炸板 {broken_cnt} 家"
            + (f" · 昨连板均溢价 {prev_high_board_avg:+.2f}%" if prev_high_board_avg is not None else "")
        )
        return {
            "alert_level": alert_level,
            "summary": summary,
            "limit_down_count": limit_down_cnt,
            "limit_down_seal_yi": round(limit_down_seal_yi, 2),
            "big_drawdown_count": big_drawdown_cnt,
            "broken_count": broken_cnt,
            "prev_multi_board_premium": prev_high_board_avg,
            "items": items[:16],
        }

    async def _build_auction_sector_matrix(
        self,
        target_td: str,
        concept_syms: dict[str, list[str]],
        name_map: dict[str, str],
    ) -> list[dict[str, Any]]:
        try:
            t_0919, t_0920, t_0925 = await asyncio.gather(
                self._lake.run_async(self._lake.get_auction_ticks, target_td, "0919_trial"),
                self._lake.run_async(self._lake.get_auction_ticks, target_td, "0920_locked"),
                self._lake.run_async(self._lake.get_auction_ticks, target_td, "0925_final"),
            )
        except Exception:  # noqa: BLE001
            return []

        final_map = t_0925 or t_0920 or t_0919
        if not final_map:
            return []

        matrix: list[dict[str, Any]] = []
        for th, syms in concept_syms.items():
            if len(syms) < 4:
                continue
            high_open_cnt = 0
            limit_lock_cnt = 0
            nuke_cnt = 0
            cancel_trap_cnt = 0
            total_matched_yi = 0.0
            open_pcts: list[float] = []
            best_sym = ""
            best_open = -99.0

            for s in syms:
                r_fin = final_map.get(s)
                if not r_fin:
                    continue
                op = float(r_fin.get("open_pct") or 0.0)
                open_pcts.append(op)
                total_matched_yi += float(r_fin.get("matched_amount") or 0.0) / 1e8
                if op >= 2.0:
                    high_open_cnt += 1
                if op >= 8.5:
                    limit_lock_cnt += 1
                if op <= -4.5:
                    nuke_cnt += 1
                r19 = t_0919.get(s)
                r20 = t_0920.get(s)
                if r19 and r20 and float(r19.get("open_pct") or 0.0) >= 5.0 and (
                    float(r20.get("open_pct") or 0.0) - float(r19.get("open_pct") or 0.0) <= -3.0
                ):
                    cancel_trap_cnt += 1
                if op > best_open:
                    best_open = op
                    best_sym = s

            if not open_pcts:
                continue
            avg_open = round(sum(open_pcts) / len(open_pcts), 2)
            if high_open_cnt == 0 and nuke_cnt == 0 and total_matched_yi < 0.5:
                continue
            stance = (
                "竞价强攻定调"
                if (limit_lock_cnt >= 1 and high_open_cnt >= 3)
                else ("核按钮避雷" if nuke_cnt >= 2 else ("撤单诱多警示" if cancel_trap_cnt >= 2 else "温和开盘"))
            )
            matrix.append(
                {
                    "theme": th,
                    "avg_open_pct": avg_open,
                    "high_open_count": high_open_cnt,
                    "limit_lock_count": limit_lock_cnt,
                    "nuke_count": nuke_cnt,
                    "cancel_trap_count": cancel_trap_cnt,
                    "matched_amount_yi": round(total_matched_yi, 2),
                    "leader_symbol": best_sym,
                    "leader_name": name_map.get(best_sym, best_sym),
                    "leader_open_pct": round(best_open, 2) if best_open > -90 else 0.0,
                    "stance": stance,
                }
            )

        matrix.sort(
            key=lambda x: (x["limit_lock_count"] * 5 + x["high_open_count"] * 2 + x["matched_amount_yi"]),
            reverse=True,
        )
        return matrix[:10]

    def _build_intraday_decision_playbook(
        self,
        *,
        dt_now: datetime,
        gate: dict[str, Any] | None,
        attack_sectors: list[dict[str, Any]],
        retreat_sectors: list[dict[str, Any]],
        seesaw_pairs: list[dict[str, Any]],
        fan_rotation: dict[str, Any],
        negative_wall: dict[str, Any],
    ) -> dict[str, Any]:
        t_cur = dt_now.time()
        if time(9, 15) <= t_cur < time(9, 30):
            window_label = "集合竞价定调窗口"
        elif time(9, 30) <= t_cur < time(10, 0):
            window_label = "早盘黄金 30 分钟·主线确认与去弱留强"
        elif time(10, 0) <= t_cur < time(11, 30):
            window_label = "盘中分歧检验窗口·防冲高诱多"
        elif time(13, 0) <= t_cur < time(14, 25):
            window_label = "午后资金回流与切换博弈窗口"
        elif time(14, 25) <= t_cur <= time(15, 0):
            window_label = "尾盘先手窗口·聚焦全天强承接"
        else:
            window_label = "盘后复盘与次日预案窗口"

        mode = str((gate or {}).get("mode") or "STRUCTURAL_DIVERGENCE")
        pos_cap = int((gate or {}).get("position_cap_pct") or 50)
        actions: list[dict[str, str]] = []

        if negative_wall["alert_level"] == "danger" or mode == "DEFENSIVE_FREEZE":
            stance = "防守优先·严格控仓"
            stance_level = "danger"
            actions.append(
                {
                    "tag": "风控底线",
                    "level": "danger",
                    "text": f"负反馈扩散（{negative_wall['summary']}），冻结普通追高与后排补涨，优先处理破位弱势持仓。",
                }
            )
        elif fan_rotation["level"] == "danger":
            stance = "电风扇行情·只低吸不追涨"
            stance_level = "warn"
            actions.append(
                {
                    "tag": "轮动纪律",
                    "level": "warn",
                    "text": fan_rotation["advice"],
                }
            )
        elif attack_sectors and attack_sectors[0]["limit_up_count"] >= 3:
            stance = "主线聚焦·顺势联动"
            stance_level = "ok"
            top = attack_sectors[0]
            actions.append(
                {
                    "tag": "主攻方向",
                    "level": "ok",
                    "text": f"主线【{top['theme']}】涨停 {top['limit_up_count']} 家、净流 {top['main_net_inflow']/1e8:+.1f}亿；前排买不到优先看同主线 20cm 弹性或中军回踩 VWAP 低吸。",
                }
            )
        else:
            stance = "结构博弈·精选前排"
            stance_level = "warn"
            if attack_sectors:
                top = attack_sectors[0]
                actions.append(
                    {
                        "tag": "观察主线",
                        "level": "info",
                        "text": f"当前领涨【{top['theme']}】({top['avg_pct_chg']:+.2f}%)，需验证中军与 20cm 联动后再介入，严防独狼脉冲诱多。",
                    }
                )

        if retreat_sectors:
            r0 = retreat_sectors[0]
            actions.append(
                {
                    "tag": "退潮规避",
                    "level": "danger" if r0["broken_count"] >= 2 or r0["limit_down_count"] >= 1 else "warn",
                    "text": f"【{r0['theme']}】主力流出 {r0['main_net_inflow']/1e8:.1f}亿（炸板 {r0['broken_count']} / 跌停 {r0['limit_down_count']}），严禁逆势抄底该方向后排。",
                }
            )

        if seesaw_pairs:
            sp = seesaw_pairs[0]
            actions.append(
                {
                    "tag": "资金跷跷板",
                    "level": "info",
                    "text": sp["note"],
                }
            )

        return {
            "window_label": window_label,
            "stance": stance,
            "stance_level": stance_level,
            "position_cap_pct": pos_cap,
            "actions": actions[:4],
        }
