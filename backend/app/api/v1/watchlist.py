"""自选股与分组监控池管理接口（/api/v1/watchlist）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.container import get_container
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.engines.market_sync import MAINSTREAM_ETFS
from app.engines.short_term import UNIVERSE_NAME_MAP
from app.providers.router import AllProvidersFailedError
from app.storage.db import to_pinyin_abbr
from app.storage.models import Security, WatchlistItem

_ETF_NAME_MAP: dict[str, str] = {sym: name for sym, name, _ in MAINSTREAM_ETFS}

router = APIRouter(prefix="/watchlist", tags=["自选监控池"])


class WatchlistAddRequest(BaseModel):
    """新增自选股请求体。"""

    symbol: str = Field(..., description="证券代码（支持 600519 / sh600519 / 600519.SH）")
    name: str = ""
    group_name: str = "核心观察"
    note: str = ""
    alert_above: float | None = None
    alert_below: float | None = None


@router.get("")
async def list_watchlist() -> dict[str, Any]:
    """获取全部自选股并自动聚合最新实时盘口快照。"""
    c = get_container()
    async with c.db.session() as sess:
        rows = (
            await sess.execute(
                select(WatchlistItem).order_by(WatchlistItem.group_name, WatchlistItem.sort_order, WatchlistItem.id)
            )
        ).scalars().all()

    symbols = list({r.symbol for r in rows})
    quote_map: dict[str, dict[str, Any]] = {}
    quote_source = "none"
    if symbols:
        try:
            quotes, quote_source = await c.data_router.fetch_spot_quotes(symbols)
            quote_map = {q.symbol: q.model_dump(mode="json") for q in quotes}
        except AllProvidersFailedError:
            quote_source = "unavailable"

    items = []
    for r in rows:
        q = quote_map.get(r.symbol)
        q_name = (q.get("name") or "").strip() if q else ""
        if q_name.isdigit():
            q_name = ""
        resolved_name = q_name or (r.name if r.name and not r.name.isdigit() else "") or UNIVERSE_NAME_MAP.get(r.symbol) or CORE_INDICES.get(r.symbol) or r.symbol
        items.append(
            {
                "id": r.id,
                "symbol": r.symbol,
                "name": resolved_name,
                "group_name": r.group_name,
                "note": r.note,
                "alert_above": r.alert_above,
                "alert_below": r.alert_below,
                "quote": q,
            }
        )
    return {"quote_source": quote_source, "items": items}


@router.post("")
async def add_watchlist_item(req: WatchlistAddRequest) -> dict[str, Any]:
    """添加标的至指定自选分组。"""
    c = get_container()
    try:
        norm = normalize_symbol(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    async with c.db.session() as sess:
        exists = await sess.scalar(
            select(WatchlistItem).where(
                WatchlistItem.symbol == norm.standard,
                WatchlistItem.group_name == req.group_name,
            )
        )
        if exists:
            raise HTTPException(status_code=409, detail=f"{norm.standard} 已在分组 [{req.group_name}] 中")

        sec_name = req.name.strip()
        if not sec_name or sec_name.upper() == norm.standard.upper() or sec_name.isdigit():
            sec = await sess.scalar(select(Security).where(Security.symbol == norm.standard))
            sec_name = (
                (sec.name if sec and sec.name and sec.name.upper() != norm.standard.upper() else "")
                or _ETF_NAME_MAP.get(norm.standard, "")
                or UNIVERSE_NAME_MAP.get(norm.standard, "")
                or CORE_INDICES.get(norm.standard, "")
            )

        # FIX-08：若本地证券目录仍未命中真实中文名（例如冷门 ETF），实时调用行情接口回填名称并写入 Security 表
        if not sec_name or sec_name.upper() == norm.standard.upper() or sec_name.isdigit():
            try:
                quotes, _ = await c.data_router.fetch_spot_quotes([norm.standard])
                if quotes:
                    q_nm = (quotes[0].name or "").strip()
                    if q_nm and q_nm.upper() != norm.standard.upper() and not q_nm.isdigit():
                        sec_name = q_nm
                        sec_row = await sess.scalar(
                            select(Security).where(Security.symbol == norm.standard)
                        )
                        if sec_row is None:
                            sess.add(
                                Security(
                                    symbol=norm.standard,
                                    code=norm.code,
                                    name=sec_name,
                                    pinyin_abbr=to_pinyin_abbr(sec_name),
                                    exchange=norm.exchange.value,
                                    board=norm.board.value,
                                    industry="场内ETF" if norm.board.value == "etf" else "",
                                    is_st="ST" in sec_name.upper(),
                                    is_index=norm.is_index,
                                )
                            )
                        else:
                            sec_row.name = sec_name
                            sec_row.pinyin_abbr = to_pinyin_abbr(sec_name)
            except Exception:  # noqa: BLE001
                pass
        if not sec_name:
            sec_name = norm.standard

        item = WatchlistItem(
            symbol=norm.standard,
            name=sec_name,
            group_name=req.group_name.strip() or "核心观察",
            note=req.note.strip(),
            alert_above=req.alert_above,
            alert_below=req.alert_below,
        )
        sess.add(item)
        await sess.flush()
        return {"id": item.id, "symbol": item.symbol, "name": item.name, "group_name": item.group_name}


class WatchlistAlertsPatch(BaseModel):
    """更新自选股盘中上下界价格预警阈值（传 null 清除预警）。"""

    alert_above: float | None = None
    alert_below: float | None = None


@router.patch("/{item_id}/alerts")
async def update_watchlist_alerts(item_id: int, req: WatchlistAlertsPatch) -> dict[str, Any]:
    """设置或清除指定自选股的盘中突破/止损价格预警线。"""
    c = get_container()
    async with c.db.session() as sess:
        item = await sess.scalar(select(WatchlistItem).where(WatchlistItem.id == item_id))
        if item is None:
            raise HTTPException(status_code=404, detail="未找到该自选记录")
        item.alert_above = req.alert_above
        item.alert_below = req.alert_below
        return {
            "updated": True,
            "id": item.id,
            "symbol": item.symbol,
            "alert_above": item.alert_above,
            "alert_below": item.alert_below,
        }


@router.delete("/{item_id}")
async def remove_watchlist_item(item_id: int) -> dict[str, Any]:
    """从自选池移除指定记录。"""
    c = get_container()
    async with c.db.session() as sess:
        res = await sess.execute(delete(WatchlistItem).where(WatchlistItem.id == item_id))
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="未找到该自选记录")
    return {"deleted": True, "id": item_id}
