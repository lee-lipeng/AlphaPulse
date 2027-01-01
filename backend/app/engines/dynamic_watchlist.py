"""动态策略自选分组引擎（Dynamic Strategy Watchlist Groups）。

职责：
1. 将任意「我的自定义策略」或「系统模块策略」订阅为自选观察中的动态分组；
2. 根据绑定策略、股票池范围（core/watchlist/lake）与过滤条件实时重算满足条件的个股池；
3. 叠加最新实时盘口快照与静态自选状态标记，供首页「自选观察」、右侧盯盘窄边栏与 AI 助手统一消费。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import delete, select, update
from sqlalchemy.orm.attributes import flag_modified

from app.core.calendar import CN_TZ
from app.operations.scope import observing
from app.storage.models import DynamicWatchlistGroup, WatchlistItem

if TYPE_CHECKING:
    from app.container import AppContainer


_SCOPE_LABELS: dict[str, str] = {
    "core": "核心龙头池",
    "watchlist": "自选股池",
    "lake": "全数据湖池",
}


# 同一库、分组和配置下的手动/定时刷新共用一次计算。跨进程写回仍由数据库条件保护。
_scans: dict[tuple[int, str, datetime], asyncio.Task] = {}


def _changed_at(row: DynamicWatchlistGroup) -> datetime:
    """同一时钟刻度内连续修改也要使前一版本的扫描失效。"""
    previous = row.updated_at.replace(tzinfo=UTC)
    return max(datetime.now(UTC), previous + timedelta(microseconds=1))


def clear_group_matches(row: DynamicWatchlistGroup) -> None:
    """条件变更必须清除旧命中，即使读配置时为空，在途扫描也可能已写入。"""
    row.last_matches_json = "[]"
    row.last_matched_count = row.last_scanned_count = 0
    row.last_refreshed_at = ""
    for key in ("last_matches_json", "last_matched_count", "last_scanned_count", "last_refreshed_at"):
        flag_modified(row, key)
    row.updated_at = _changed_at(row)


def _parse_cn_time(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
        return dt.replace(tzinfo=CN_TZ)
    except ValueError:
        return None


def _parse_cached_matches(raw_json: str | None) -> list[dict[str, Any]]:
    if not raw_json or not raw_json.strip():
        return []
    try:
        parsed = json.loads(raw_json)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def _serialize_group(
    row: DynamicWatchlistGroup,
    strategy_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    src = str((strategy_meta or {}).get("source") or row.strategy_source or "builtin")
    origin = (strategy_meta or {}).get("origin")
    origin_label = (strategy_meta or {}).get("origin_label")
    return {
        "group_id": row.group_id,
        "name": row.name,
        "is_dynamic": True,
        "strategy_id": row.strategy_id,
        "strategy_name": str((strategy_meta or {}).get("name") or row.strategy_name or row.strategy_id),
        "strategy_source": src,
        "library_type": "custom" if src == "custom" else "module",
        "origin": origin,
        "origin_label": origin_label,
        "strategy_exists": strategy_meta is not None,
        "universe_scope": row.universe_scope,
        "universe_scope_label": _SCOPE_LABELS.get(row.universe_scope, row.universe_scope),
        "exclude_st": bool(row.exclude_st),
        "exclude_bse": bool(row.exclude_bse),
        "max_items": int(row.max_items or 30),
        "refresh_interval_sec": int(row.refresh_interval_sec or 60),
        "last_matched_count": int(row.last_matched_count or 0),
        "last_scanned_count": int(row.last_scanned_count or 0),
        "last_refreshed_at": str(row.last_refreshed_at or "")[:19],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def _load_strategy_map(container: AppContainer) -> dict[str, dict[str, Any]]:
    listed = await container.screener_engine.list_strategies()
    out: dict[str, dict[str, Any]] = {}
    for s in listed.get("strategies") or []:
        sid = str(s.get("strategy_id") or "")
        if sid:
            out[sid] = s
    return out


class AmbiguousStrategy(ValueError):
    """多个策略使用同一名称，调用方须提供准确 ID。"""


async def resolve_dynamic_strategy(container: AppContainer, lookup: str) -> dict[str, Any]:
    """在预览阶段统一解析订阅目标，优先精确 ID，只有在名称唯一时才允许简写。"""
    key = lookup.strip()
    strategies = await _load_strategy_map(container)
    if key in strategies:
        return strategies[key]
    matches = [s for s in strategies.values() if key and str(s.get("name") or "").strip() == key]
    if not matches:
        raise ValueError("未找到可用策略，请检查策略 ID 或先保存到自定义策略库")
    if len(matches) != 1:
        raise AmbiguousStrategy("存在同名选股策略，请按策略 ID 指定订阅目标")
    return matches[0]


async def list_dynamic_groups(container: AppContainer) -> dict[str, Any]:
    """列出全部已订阅的动态策略自选分组。"""
    strat_map = await _load_strategy_map(container)
    async with container.db.read_session() as sess:
        rows = (
            await sess.execute(
                select(DynamicWatchlistGroup).order_by(DynamicWatchlistGroup.created_at.desc())
            )
        ).scalars().all()
    items = [_serialize_group(r, strat_map.get(r.strategy_id)) for r in rows]
    return {"items": items, "count": len(items)}


async def create_or_update_dynamic_group(
    container: AppContainer,
    *,
    strategy_id: str,
    name: str = "",
    universe_scope: str = "core",
    exclude_st: bool = True,
    exclude_bse: bool = False,
    max_items: int = 30,
    refresh_interval_sec: int = 60,
    run_immediately: bool = True,
) -> dict[str, Any]:
    """订阅（或更新）指定选股策略为自选观察动态分组，并可选立即执行一次实时扫描。"""
    resolved_sid = strategy_id.strip()
    strat = (await _load_strategy_map(container)).get(resolved_sid)
    if strat is None:
        raise ValueError("订阅策略已失效，请重新选择")
    resolved_strat_name = str(strat.get("name") or resolved_sid)
    resolved_source = str(strat.get("source") or "builtin")
    clean_name = (name or "").strip()[:64] or resolved_strat_name[:64]
    scope = universe_scope if universe_scope in ("core", "watchlist", "lake") else "core"
    cap = max(5, min(int(max_items or 30), 100))
    interval = max(15, min(int(refresh_interval_sec or 60), 600))
    now = datetime.now(UTC)

    async with container.db.session() as sess:
        row = await sess.scalar(
            select(DynamicWatchlistGroup).where(DynamicWatchlistGroup.strategy_id == resolved_sid)
        )
        if row is None:
            gid = f"dyn_{uuid.uuid4().hex[:8]}"
            row = DynamicWatchlistGroup(
                group_id=gid,
                name=clean_name,
                strategy_id=resolved_sid,
                strategy_name=resolved_strat_name,
                strategy_source=resolved_source,
                universe_scope=scope,
                exclude_st=bool(exclude_st),
                exclude_bse=bool(exclude_bse),
                max_items=cap,
                refresh_interval_sec=interval,
                created_at=now,
                updated_at=now,
            )
            sess.add(row)
        else:
            gid = row.group_id
            if (row.universe_scope, row.exclude_st, row.exclude_bse) != (scope, exclude_st, exclude_bse):
                clear_group_matches(row)
            else:
                row.updated_at = _changed_at(row)
            row.name = clean_name
            row.strategy_name = resolved_strat_name
            row.strategy_source = resolved_source
            row.universe_scope = scope
            row.exclude_st = bool(exclude_st)
            row.exclude_bse = bool(exclude_bse)
            row.max_items = cap
            row.refresh_interval_sec = interval

    if run_immediately:
        return await get_dynamic_group_items(container, gid, force_refresh=True)

    return {
        "group": _serialize_group(row, strat),
        "quote_source": "cached",
        "refreshed": False,
        "strategy_exists": True,
        "items": [],
    }


async def update_dynamic_group(
    container: AppContainer,
    group_id: str,
    *,
    name: str | None = None,
    universe_scope: str | None = None,
    exclude_st: bool | None = None,
    exclude_bse: bool | None = None,
    max_items: int | None = None,
    refresh_interval_sec: int | None = None,
    defer_scan: bool = False,
) -> dict[str, Any]:
    """修改动态策略自选分组名称、扫描范围或过滤条件（范围/过滤变动时自动触发重算）。"""
    gid = str(group_id or "").strip()
    needs_rescan = False
    async with container.db.session() as sess:
        row = await sess.get(DynamicWatchlistGroup, gid)
        if row is None:
            raise ValueError("未找到该动态策略分组")
        if name is not None and name.strip():
            row.name = name.strip()[:64]
        if universe_scope is not None and universe_scope in ("core", "watchlist", "lake"):
            if universe_scope != row.universe_scope:
                row.universe_scope = universe_scope
                needs_rescan = True
        if exclude_st is not None and bool(exclude_st) != bool(row.exclude_st):
            row.exclude_st = bool(exclude_st)
            needs_rescan = True
        if exclude_bse is not None and bool(exclude_bse) != bool(row.exclude_bse):
            row.exclude_bse = bool(exclude_bse)
            needs_rescan = True
        if max_items is not None:
            row.max_items = max(5, min(int(max_items), 100))
        if refresh_interval_sec is not None:
            row.refresh_interval_sec = max(15, min(int(refresh_interval_sec), 600))
        if needs_rescan:
            clear_group_matches(row)
        else:
            row.updated_at = _changed_at(row)

    if defer_scan:
        strategy = (await _load_strategy_map(container)).get(row.strategy_id)
        return {
            "group": _serialize_group(row, strategy),
            "quote_source": "cached",
            "refreshed": False,
            "strategy_exists": strategy is not None,
            "items": [],
        }
    return await get_dynamic_group_items(container, gid, force_refresh=needs_rescan)


async def delete_dynamic_group(container: AppContainer, group_id: str) -> bool:
    """移除指定动态策略自选分组（不会删除底层策略）。"""
    gid = str(group_id or "").strip()
    async with container.db.session() as sess:
        res = await sess.execute(
            delete(DynamicWatchlistGroup).where(DynamicWatchlistGroup.group_id == gid)
        )
        return (res.rowcount or 0) > 0


def _due(row: DynamicWatchlistGroup, now: datetime) -> bool:
    last = _parse_cn_time(row.last_refreshed_at)
    return last is None or (now - last).total_seconds() >= max(15, row.refresh_interval_sec or 60)


async def _scan(container: AppContainer, row: DynamicWatchlistGroup, strategy: dict[str, Any]):
    # 记录开始采样时间，避免较早的慢请求覆盖晚发先至的新快照。对外仍显示到秒。
    started = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S.%f")
    result = await container.screener_engine.run_screen(
        strategy_id=row.strategy_id,
        run_backtest=False,
        universe_scope=row.universe_scope,
        exclude_st=bool(row.exclude_st),
        exclude_bse=bool(row.exclude_bse),
    )
    matches = list(result.get("matches") or [])[:100]
    group = DynamicWatchlistGroup
    async with container.db.session() as sess:
        # updated_at 只表示配置版本。筛选条件或绑定 DSL 变化会在同一事务清快照并更新版本。
        saved = await sess.scalar(
            update(group)
            .where(
                group.group_id == row.group_id,
                group.updated_at == row.updated_at,
                group.last_refreshed_at < started,
            )
            .values(
                strategy_name=str(strategy.get("name") or row.strategy_name),
                strategy_source=str(strategy.get("source") or row.strategy_source),
                last_matches_json=json.dumps(matches, ensure_ascii=False),
                last_matched_count=int(result.get("matched_count") or len(matches)),
                last_scanned_count=int(result.get("scanned_count") or 0),
                last_refreshed_at=started,
            )
            .returning(group)
        )
        if saved:
            return saved, str(result.get("source") or "live"), True
        current = await sess.get(group, row.group_id)
        if current is None or current.updated_at != row.updated_at:
            raise ValueError("动态分组已变更，请核实当前条件后刷新")
        return current, "cached", False


async def _refresh(container: AppContainer, row: DynamicWatchlistGroup, strategy: dict[str, Any]):
    key = (id(container.db), row.group_id, row.updated_at)
    if running := _scans.get(key):
        return await asyncio.shield(running)
    task = _scans[key] = asyncio.create_task(_scan(container, row, strategy))
    try:
        return await task
    finally:
        _scans.pop(key, None)


async def refresh_due_groups(container: AppContainer) -> None:
    """按订阅间隔逐组重算。调度不加载展示用盘口，单组失败不能阻断其他订阅。"""
    if observing.get():
        return
    async with container.db.read_session() as sess:
        rows = (await sess.scalars(select(DynamicWatchlistGroup))).all()
    now = datetime.now(CN_TZ)
    due = [row for row in rows if _due(row, now)]
    if not due:
        return
    strategies = await _load_strategy_map(container)
    for row in due:
        strategy = strategies.get(row.strategy_id)
        if not strategy:
            continue
        try:
            await _refresh(container, row, strategy)
        except Exception as exc:
            logger.warning("动态分组 {} 本轮未刷新 ({})", row.group_id, type(exc).__name__)


async def get_dynamic_group_items(
    container: AppContainer,
    group_id: str,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """获取动态策略自选分组当前命中的实时标的列表（过期或强刷时重跑策略并叠加最新实时盘口）。"""
    gid = str(group_id or "").strip()
    async with container.db.read_session() as sess:
        row = await sess.get(DynamicWatchlistGroup, gid)
        if row is None:
            raise ValueError("未找到该动态策略分组")
        static_syms = set(
            (await sess.execute(select(WatchlistItem.symbol))).scalars().all()
        )

    strat_map = await _load_strategy_map(container)
    strat_meta = strat_map.get(row.strategy_id)
    strategy_exists = strat_meta is not None

    refreshed = False
    quote_source = "cached"
    if not observing.get() and (force_refresh or _due(row, datetime.now(CN_TZ))):
        if strat_meta:
            row, quote_source, refreshed = await _refresh(container, row, strat_meta)
        elif force_refresh:
            raise ValueError("绑定策略已删除或不可用，请检查策略设置")

    matches_raw = _parse_cached_matches(row.last_matches_json)
    cap = max(5, min(int(row.max_items or 30), 100))
    top_matches = matches_raw[:cap]
    syms = [str(m.get("symbol") or "") for m in top_matches if m.get("symbol")]

    # 零延迟优先叠加全市场实时快照，缺失标的补拉实时报价
    q_map: dict[str, Any] = {}
    if getattr(container, "universe_engine", None) is not None:
        try:
            q_map = dict(container.universe_engine.get_latest_quotes_map())
        except Exception:  # noqa: BLE001
            q_map = {}

    missing_syms = [s for s in syms if s not in q_map][:40]
    if missing_syms:
        try:
            fetched_quotes, src = await container.data_router.fetch_spot_quotes(missing_syms)
            for fq in fetched_quotes:
                q_map[fq.symbol] = fq
            if src:
                quote_source = src
        except Exception:  # noqa: BLE001
            pass

    enriched_items: list[dict[str, Any]] = []
    for idx, m in enumerate(top_matches):
        sym = str(m.get("symbol") or "")
        if not sym:
            continue
        live_q = q_map.get(sym)
        if live_q is not None and float(getattr(live_q, "price", 0.0) or 0.0) > 0:
            quote_dict: dict[str, Any] = {
                "symbol": sym,
                "name": str(getattr(live_q, "name", "") or m.get("name") or sym),
                "price": round(float(live_q.price), 3),
                "prev_close": round(float(getattr(live_q, "prev_close", 0.0) or 0.0), 3),
                "open": round(float(getattr(live_q, "open", 0.0) or 0.0), 3),
                "high": round(float(getattr(live_q, "high", 0.0) or 0.0), 3),
                "low": round(float(getattr(live_q, "low", 0.0) or 0.0), 3),
                "pct_chg": round(float(getattr(live_q, "pct_chg", 0.0) or 0.0), 2),
                "volume": float(getattr(live_q, "volume", 0.0) or 0.0),
                "amount": float(getattr(live_q, "amount", 0.0) or 0.0),
                "turnover_rate": (
                    round(float(live_q.turnover_rate), 2)
                    if getattr(live_q, "turnover_rate", None) is not None
                    else m.get("turnover_rate")
                ),
                "total_mv": getattr(live_q, "total_mv", None),
                "circ_mv": getattr(live_q, "circ_mv", None),
                "pe_ttm": getattr(live_q, "pe_ttm", None),
                "pb": getattr(live_q, "pb", None),
                "source": str(getattr(live_q, "source", "") or quote_source),
            }
        else:
            amt_yuan = round(float(m.get("amount_yi") or 0.0) * 1e8, 2)
            quote_dict = {
                "symbol": sym,
                "name": str(m.get("name") or sym),
                "price": float(m.get("price") or 0.0),
                "pct_chg": float(m.get("pct_chg") or 0.0),
                "amount": amt_yuan,
                "turnover_rate": m.get("turnover_rate"),
                # 与 QuoteSnapshot 保持一致，市值按亿元展示，成交额按元展示。
                "total_mv": float(m["total_mv_yi"]) if m.get("total_mv_yi") is not None else None,
                "pe_ttm": m.get("pe_ttm"),
                "pb": m.get("pb"),
                "source": quote_source,
            }

        enriched_items.append(
            {
                "id": -(idx + 1),
                "symbol": sym,
                "name": str(quote_dict["name"] or m.get("name") or sym),
                "group_name": row.name,
                "is_dynamic": True,
                "in_static_watchlist": sym in static_syms,
                "theme": str(m.get("theme") or ""),
                "score": m.get("score"),
                "reasons": list(m.get("reasons") or []),
                "ret_5d": m.get("ret_5d"),
                "ret_20d": m.get("ret_20d"),
                "rps20": m.get("rps20"),
                "volume_ratio": m.get("volume_ratio"),
                "rsi14": m.get("rsi14"),
                "bias20": m.get("bias20"),
                "note": " · ".join(list(m.get("reasons") or [])[:2]),
                "alert_above": None,
                "alert_below": None,
                "quote": quote_dict,
            }
        )

    return {
        "group": _serialize_group(row, strat_meta),
        "quote_source": quote_source,
        "refreshed": refreshed,
        "strategy_exists": strategy_exists,
        "items": enriched_items,
    }
