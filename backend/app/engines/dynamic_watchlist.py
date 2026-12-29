"""动态策略自选分组引擎（Dynamic Strategy Watchlist Groups）。

职责：
1. 将任意「我的自定义策略」或「系统模块策略」订阅为自选观察中的动态分组；
2. 根据绑定策略、股票池范围（core/watchlist/lake）与过滤条件实时重算满足条件的个股池；
3. 叠加最新实时盘口快照与静态自选状态标记，供首页「自选观察」、右侧盯盘窄边栏与 AI 助手统一消费。
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, select

from app.core.calendar import CN_TZ
from app.storage.models import DynamicWatchlistGroup, WatchlistItem

if TYPE_CHECKING:
    from app.container import AppContainer


_SCOPE_LABELS: dict[str, str] = {
    "core": "核心龙头池",
    "watchlist": "自选股池",
    "lake": "全数据湖池",
}


def _now_cn_str() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _parse_cn_time(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    try:
        dt = datetime.strptime(raw.strip()[:19], "%Y-%m-%d %H:%M:%S")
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
        "last_refreshed_at": str(row.last_refreshed_at or ""),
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
    lookup = str(strategy_id or "").strip()
    if not lookup:
        raise ValueError("请指定要订阅的选股策略 strategy_id")

    strat_map = await _load_strategy_map(container)
    strat = strat_map.get(lookup)
    if strat is None:
        strat = next(
            (s for s in strat_map.values() if str(s.get("name") or "").strip() == lookup),
            None,
        )
    if strat is None:
        raise ValueError(f"未找到可用策略: {lookup}（若是临时自然语言策略，请先保存到自定义策略库）")

    resolved_sid = str(strat["strategy_id"])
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
            row.name = clean_name
            row.strategy_name = resolved_strat_name
            row.strategy_source = resolved_source
            row.universe_scope = scope
            row.exclude_st = bool(exclude_st)
            row.exclude_bse = bool(exclude_bse)
            row.max_items = cap
            row.refresh_interval_sec = interval
            row.updated_at = now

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
        row.updated_at = datetime.now(UTC)

    return await get_dynamic_group_items(container, gid, force_refresh=needs_rescan)


async def delete_dynamic_group(container: AppContainer, group_id: str) -> bool:
    """移除指定动态策略自选分组（不会删除底层策略）。"""
    gid = str(group_id or "").strip()
    async with container.db.session() as sess:
        res = await sess.execute(
            delete(DynamicWatchlistGroup).where(DynamicWatchlistGroup.group_id == gid)
        )
        return (res.rowcount or 0) > 0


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

    cached_matches = _parse_cached_matches(row.last_matches_json)
    last_dt = _parse_cn_time(row.last_refreshed_at)
    age_sec = (
        (datetime.now(CN_TZ) - last_dt).total_seconds()
        if last_dt is not None
        else 1e9
    )
    stale = age_sec >= max(15, int(row.refresh_interval_sec or 60))
    should_rescan = strategy_exists and (force_refresh or last_dt is None or stale)

    refreshed = False
    quote_source = "cached"
    matches_raw = cached_matches

    if should_rescan:
        screen_res = await container.screener_engine.run_screen(
            strategy_id=row.strategy_id,
            run_backtest=False,
            universe_scope=row.universe_scope,
            exclude_st=bool(row.exclude_st),
            exclude_bse=bool(row.exclude_bse),
        )
        matches_raw = list(screen_res.get("matches") or [])[:100]
        scanned_cnt = int(screen_res.get("scanned_count") or 0)
        matched_cnt = int(screen_res.get("matched_count") or len(matches_raw))
        quote_source = str(screen_res.get("source") or "live")
        refreshed_at = _now_cn_str()
        refreshed = True

        async with container.db.session() as sess:
            db_row = await sess.get(DynamicWatchlistGroup, gid)
            if db_row is not None:
                db_row.strategy_name = str(
                    (strat_meta or {}).get("name") or db_row.strategy_name
                )
                db_row.strategy_source = str(
                    (strat_meta or {}).get("source") or db_row.strategy_source
                )
                db_row.last_matches_json = json.dumps(matches_raw, ensure_ascii=False)
                db_row.last_matched_count = matched_cnt
                db_row.last_scanned_count = scanned_cnt
                db_row.last_refreshed_at = refreshed_at
                db_row.updated_at = datetime.now(UTC)
                row = db_row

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
                "total_mv": (
                    float(m["total_mv_yi"]) * 1e8
                    if m.get("total_mv_yi") is not None
                    else None
                ),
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
