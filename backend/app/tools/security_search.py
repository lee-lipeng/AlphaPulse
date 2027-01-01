
"""共享业务数据查询门面（Data Facade）。

将原本散落在 `api/v1/market.py`、`api/v1/watchlist.py`、`api/v1/research.py` 路由函数内的
聚合查询逻辑抽离为可复用的纯异步服务函数，实现：
1. Web 页面接口、内部 AI Function Calling、外部 MCP Server 与 Open REST Tool API 100% 共享同一套数据口径与热缓存；
2. 统一支持中文证券简称/拼音首字母/任意格式代码到标准证券代码 (`000001.SZ`) 的智能解析。
"""

from __future__ import annotations

import asyncio
import re
from datetime import date
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select

from app.core.calendar import trading_calendar
from app.core.symbol import (
    CORE_INDICES,
    normalize_symbol,
)
from app.engines.market_sync import MAINSTREAM_ETFS
from app.providers.router import AllProvidersFailedError
from app.storage.listings import INACTIVE_STATES, eligible_clause, listing_state, load_periods
from app.storage.models import Security

if TYPE_CHECKING:
    from app.container import AppContainer

_ETF_NAME_TO_SYM: dict[str, str] = {name: sym for sym, name, _ in MAINSTREAM_ETFS}
_INDEX_NAME_TO_SYM: dict[str, str] = {name: sym for sym, name in CORE_INDICES.items()}


def _get_universe_maps() -> tuple[dict[str, str], dict[str, str]]:
    """延迟加载短线核心池映射，彻底避免与 `engines.short_term` 发生循环导入。"""
    from app.engines.short_term import UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP

    return UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP
_INDEX_ALIASES: dict[str, str] = {
    "大盘": "000001.SH",
    "沪指": "000001.SH",
    "上证": "000001.SH",
    "深指": "399001.SZ",
    "深成指": "399001.SZ",
    "创业板": "399006.SZ",
    "科创50": "000688.SH",
    "沪深300": "000300.SH",
    "中证500": "000905.SH",
    "中证1000": "000852.SH",
    "中证2000": "563300.SH",
    "北证50": "899050.BJ",
    "微盘股": "399303.SZ",
}
_CODE_HINT_RE = re.compile(r"^(?:SH|SZ|BJ)?\d{6}(?:\.(?:SH|SZ|BJ))?$", re.IGNORECASE)


async def resolve_symbol_or_name(container: AppContainer, raw: str) -> tuple[str, str]:
    """将任意证券代码、中文名称或拼音缩写解析为 (标准代码, 证券名称)。

    支持输入示例：
    - 标准/非标准代码：`600519.SH`、`600519`、`sh600519`、`000001.SH`
    - 中文简称：`贵州茅台`、`茅台`、`宁德时代`、`沪深300`、`上证指数`、`沪深300ETF`
    - 拼音缩写：`gzmt`、`ndsd`
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("证券代码或名称不能为空")

    upper = text.upper()
    # 1. 直接命中常见指数别名或标准代码格式
    if upper in CORE_INDICES:
        return upper, CORE_INDICES[upper]
    if text in _INDEX_ALIASES:
        sym = _INDEX_ALIASES[text]
        return sym, CORE_INDICES.get(sym, text)
    if text in _INDEX_NAME_TO_SYM:
        sym = _INDEX_NAME_TO_SYM[text]
        return sym, text

    universe_name_map, _ = _get_universe_maps()
    universe_name_to_sym = {name: sym for sym, name in universe_name_map.items()}

    if _CODE_HINT_RE.match(upper):
        is_index = upper in CORE_INDICES or upper.startswith("399")
        norm = normalize_symbol(text, is_index=is_index)
        return norm.standard, (
            CORE_INDICES.get(norm.standard)
            or universe_name_map.get(norm.standard)
            or norm.standard
        )

    # 2. 精确匹配内置 ETF / 核心池名称
    if text in _ETF_NAME_TO_SYM:
        return _ETF_NAME_TO_SYM[text], text
    if text in universe_name_to_sym:
        return universe_name_to_sym[text], text

    # 3. 查询本地 SQLite 全市场证券目录（精确名称优先，再模糊名称/拼音）
    db = getattr(container, "db", None)
    if db is not None:
        async with db.session() as sess:
            exact = await sess.scalar(select(Security).where(Security.current_filter(), Security.name == text).limit(1))
            if exact is not None:
                return exact.symbol, exact.name

            like_pat = f"%{text}%"
            lower_pat = f"%{text.lower()}%"
            rows = (
                await sess.execute(
                    select(Security)
                    .where(
                        Security.current_filter(),
                        or_(
                            Security.name.ilike(like_pat),
                            Security.pinyin_abbr.ilike(lower_pat),
                            Security.code.ilike(like_pat),
                            Security.symbol.ilike(like_pat),
                        )
                    )
                    .order_by(Security.is_index.desc(), Security.code.asc())
                    .limit(10)
                )
            ).scalars().all()
            if rows:
                # 优先选择名称最短且包含关键词的精确匹配（如“茅台”优先匹配“贵州茅台”）
                best = sorted(
                    rows,
                    key=lambda r: (
                        0 if r.name == text else 1,
                        0 if text in r.name else 1,
                        len(r.name),
                    ),
                )[0]
                return best.symbol, best.name

    # 4. 内存兜底模糊匹配内置池与 ETF 名称
    for name_map in (_INDEX_NAME_TO_SYM, _ETF_NAME_TO_SYM, universe_name_to_sym):
        for name, sym in name_map.items():
            if text in name:
                return sym, name

    # 5. 最后尝试直接按标准代码规则规范化（无效则抛出清晰 ValueError）
    norm = normalize_symbol(text, is_index=upper.startswith("399"))
    return norm.standard, norm.standard


async def query_core_indices(container: AppContainer) -> dict[str, Any]:
    """获取 A 股核心大盘与宽基指数实时快照（SWR 单飞热缓存 + 并发微缩分时曲线）。"""
    is_live = trading_calendar.is_market_live()
    cache_key = f"market:core_indices:{trading_calendar.effective_data_trading_day()}:{trading_calendar.get_session().value}"
    index_symbols = list(CORE_INDICES)
    ttl = 4.0 if is_live else 180.0

    async def _compute() -> dict[str, Any]:
        quotes, source = await container.data_router.fetch_spot_quotes(index_symbols)
        quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}
        missing = [sym for sym in index_symbols if sym not in quote_map]
        if missing and quote_map:
            # 批量报价可能缺少部分指数，仅向盘口源补查缺口，不覆盖已有记录。
            try:
                extra, _ = await asyncio.wait_for(
                    container.data_router.fetch_spot_quotes(missing, require_orderbook=True),
                    timeout=2.0,
                )
                for q in extra:
                    if q.symbol in missing and q.price > 0 and q.prev_close > 0:
                        quote_map[q.symbol] = q.model_dump(mode="json")
            except (TimeoutError, AllProvidersFailedError):
                pass
        ordered: list[dict[str, Any]] = []
        for sym in index_symbols:
            if sym in quote_map:
                row = dict(quote_map[sym])
                ordered.append(row)
        return {
            "session": trading_calendar.get_session().value,
            "is_live": trading_calendar.is_market_live(),
            "source": source,
            "items": ordered,
        }

    snapshot = await container.cache.get_or_swr(
        cache_key,
        _compute,
        ttl_seconds=ttl,
        stale_ttl_seconds=1800.0,
        validator=lambda d: len(d["items"]) == len(index_symbols),
    )

    spark_cache_key = f"{cache_key}:sparklines"

    async def _compute_sparks() -> dict[str, list[float]]:
        async def _pull_spark(sym: str) -> tuple[str, list[float]]:
            try:
                bars, _ = await asyncio.wait_for(
                    container.data_router.fetch_period_bars(
                        sym, period="1m", count=240, is_index=True
                    ),
                    timeout=2.8,
                )
                if not bars:
                    return sym, []
                step = max(1, len(bars) // 40)
                pts = [
                    round(float(b["close"]), 2)
                    for b in bars[::step]
                    if float(b.get("close") or 0) > 0
                ]
                last_c = round(float(bars[-1]["close"]), 2)
                if pts and pts[-1] != last_c:
                    pts.append(last_c)
                return sym, pts
            except Exception:  # noqa: BLE001
                return sym, []

        try:
            spark_pairs = await asyncio.wait_for(
                asyncio.gather(*[_pull_spark(sym) for sym in index_symbols]),
                timeout=3.5,
            )
            return {sym: pts for sym, pts in spark_pairs if len(pts) >= 3}
        except Exception:  # noqa: BLE001
            return {}

    # 微缩曲线不阻塞指数。超时后缓存的单飞任务继续执行，页面稍后补齐。
    pending = False
    try:
        sparks = await asyncio.wait_for(
            container.cache.get_or_swr(
                spark_cache_key, _compute_sparks, ttl_seconds=45.0 if is_live else 600.0,
                stale_ttl_seconds=3600.0, validator=bool,
            ), timeout=0.12,
        )
    except TimeoutError:
        pending, sparks = True, {}
    return {
        **snapshot, "sparklines_pending": pending,
        "quotes_pending": len(snapshot["items"]) < len(index_symbols),
        "items": [dict(row, sparkline=sparks.get(row["symbol"], [])) for row in snapshot["items"]],
    }


@lru_cache(maxsize=8192)
def _security_full_pinyin(name: str) -> str:
    from pypinyin import Style, lazy_pinyin

    return "".join(ch for ch in "".join(lazy_pinyin(name, style=Style.NORMAL)).lower() if ch.isalnum())


def _match_full_pinyin(candidates: list[Security], query: str) -> list[Security]:
    # 精确全拼优先，其次是前缀和包含匹配；同级保留目录原有顺序。
    matches: list[tuple[int, Security]] = []
    for row in candidates:
        pinyin = _security_full_pinyin(row.name)
        if query in pinyin:
            matches.append((0 if pinyin == query else 1 if pinyin.startswith(query) else 2, row))
    return [row for _, row in sorted(matches, key=lambda hit: hit[0])]


async def query_search_securities(
    container: AppContainer, q: str = "", limit: int = 20, *,
    as_of: date | None = None, include_inactive: bool = False,
) -> dict[str, Any]:
    """全局证券检索：代码、中文简称、拼音首字母和全拼。"""
    day = as_of or trading_calendar.today_cn()
    keyword = q.strip()
    lim = max(1, min(int(limit), 50))
    pinyin_query = re.sub(r"[\s'-]+", "", keyword.lower())
    use_full = re.fullmatch(r"[a-z]{2,40}", pinyin_query) is not None
    candidates: list[Security] = []
    async with container.db.read_session() as sess:
        ordered = select(Security).order_by(Security.is_index.desc(), Security.code.asc())
        if not include_inactive:
            ordered = ordered.where(Security.current_filter() if as_of is None else eligible_clause(Security.symbol, day))
        stmt = ordered
        if keyword:
            stmt = stmt.where(
                or_(
                    Security.symbol.icontains(keyword, autoescape=True),
                    Security.code.icontains(keyword, autoescape=True),
                    Security.name.icontains(keyword, autoescape=True),
                    Security.pinyin_abbr.icontains(pinyin_query, autoescape=True) if use_full
                    else Security.pinyin_abbr.icontains(keyword, autoescape=True),
                )
            )
        rows = list((await sess.execute(stmt.limit(lim))).scalars().all())
        if use_full:
            # 全拼的首字母一定出现在简称首字母中，先缩小需要转拼音的范围。
            candidates = list((await sess.execute(
                ordered.where(Security.pinyin_abbr.icontains(pinyin_query[0], autoescape=True))
            )).scalars().all())

    if candidates:
        full_matches = await asyncio.to_thread(_match_full_pinyin, candidates, pinyin_query)
        rows = list({row.symbol: row for row in [*rows, *full_matches]}.values())[:lim]
    async with container.db.read_session() as sess:
        periods = await load_periods(sess, [r.symbol for r in rows])
    states = {r.symbol: listing_state(periods.get(r.symbol, ()), day) for r in rows}

    return {
        "query": keyword,
        "items": [
            {
                "symbol": r.symbol,
                "code": r.code,
                "name": r.name,
                "pinyin_abbr": r.pinyin_abbr,
                "listing_status": states[r.symbol],
                "exchange": r.exchange,
                "board": r.board,
                "industry": r.industry,
                "is_index": r.is_index,
            }
            for r in rows if include_inactive or states[r.symbol] not in INACTIVE_STATES
        ],
    }
