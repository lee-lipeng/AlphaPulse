"""自选股与分组监控池管理接口（/api/v1/watchlist）。"""

from __future__ import annotations

import base64
import csv
import io
import re
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.container import get_container
from app.core.symbol import CORE_INDICES, Exchange, normalize_symbol
from app.engines.dynamic_watchlist import (
    create_or_update_dynamic_group,
    delete_dynamic_group,
    get_dynamic_group_items,
    list_dynamic_groups,
    update_dynamic_group,
)
from app.engines.market_sync import MAINSTREAM_ETFS
from app.engines.short_term import UNIVERSE_NAME_MAP
from app.schemas import watchlist as responses
from app.storage.db import to_pinyin_abbr
from app.storage.models import Security, WatchlistItem
from app.tools.facade import (
    DEFAULT_WATCHLIST_GROUP,
    compose_watchlist_groups,
    load_custom_watchlist_groups,
    query_watchlist,
    save_custom_watchlist_groups,
)

_ETF_NAME_MAP: dict[str, str] = {sym: name for sym, name, _ in MAINSTREAM_ETFS}

router = APIRouter(prefix="/watchlist", tags=["自选监控池"])


class WatchlistAddRequest(BaseModel):
    """新增自选股请求体。"""

    symbol: str = Field(..., description="证券代码（支持 600519 / sh600519 / 600519.SH）")
    name: str = ""
    group_name: str = DEFAULT_WATCHLIST_GROUP
    note: str = ""
    alert_above: float | None = None
    alert_below: float | None = None


class WatchlistGroupCreateRequest(BaseModel):
    """创建自定义静态自选分组请求体。"""

    name: str = Field(..., min_length=1, max_length=24, description="新分组名称")


class WatchlistGroupRenameRequest(BaseModel):
    """重命名自定义静态自选分组请求体。"""

    new_name: str = Field(..., min_length=1, max_length=24, description="重命名后的分组名称")


async def _ensure_custom_group_persisted(sess: Any, group_name: str) -> None:
    clean = group_name.strip()[:24]
    if not clean or clean in (DEFAULT_WATCHLIST_GROUP, "ALL", "全部"):
        return
    existing = await load_custom_watchlist_groups(sess)
    if clean not in existing:
        await save_custom_watchlist_groups(sess, [*existing, clean])


async def _all_watchlist_groups(sess: Any) -> list[str]:
    custom_groups = await load_custom_watchlist_groups(sess)
    item_groups = [
        str(g)
        for g in (await sess.execute(select(WatchlistItem.group_name).distinct())).scalars().all()
        if g
    ]
    return compose_watchlist_groups(custom_groups, item_groups)


@router.get("/groups", response_model=responses.WatchlistGroupsResponse, response_model_exclude_unset=True)
async def list_watchlist_groups() -> dict[str, Any]:
    """获取当前全部静态自选分组列表（始终以默认「自选股」打头）。"""
    c = get_container()
    async with c.db.read_session() as sess:
        groups = await _all_watchlist_groups(sess)
    return {"default_group": DEFAULT_WATCHLIST_GROUP, "groups": groups}


@router.post("/groups", response_model=responses.CreateWatchlistGroupResponse, response_model_exclude_unset=True)
async def create_watchlist_group(req: WatchlistGroupCreateRequest) -> dict[str, Any]:
    """新建自定义静态自选分组（允许空分组持久化保存）。"""
    clean = req.name.strip()[:24]
    if not clean or clean in ("ALL", "全部"):
        raise HTTPException(status_code=400, detail="分组名称不能为空或使用保留词「全部」")
    if clean == DEFAULT_WATCHLIST_GROUP:
        raise HTTPException(status_code=409, detail=f"默认分组「{DEFAULT_WATCHLIST_GROUP}」已存在")

    c = get_container()
    async with c.db.session() as sess:
        all_groups = await _all_watchlist_groups(sess)
        if clean in all_groups:
            raise HTTPException(status_code=409, detail=f"分组「{clean}」已存在")
        custom_groups = await load_custom_watchlist_groups(sess)
        await save_custom_watchlist_groups(sess, [*custom_groups, clean])
        groups = await _all_watchlist_groups(sess)
    return {"created": True, "name": clean, "groups": groups}


@router.patch(
    "/groups/{group_name}",
    response_model=responses.RenameWatchlistGroupResponse,
    response_model_exclude_unset=True,
)
async def rename_watchlist_group(group_name: str, req: WatchlistGroupRenameRequest) -> dict[str, Any]:
    """重命名自定义静态自选分组，并同步更新组内标的归属。"""
    old_clean = group_name.strip()
    new_clean = req.new_name.strip()[:24]
    if old_clean == DEFAULT_WATCHLIST_GROUP:
        raise HTTPException(status_code=400, detail=f"默认分组「{DEFAULT_WATCHLIST_GROUP}」不可重命名")
    if not new_clean or new_clean in ("ALL", "全部"):
        raise HTTPException(status_code=400, detail="新分组名称不能为空或使用保留词「全部」")
    if new_clean == old_clean:
        c = get_container()
        async with c.db.read_session() as sess:
            groups = await _all_watchlist_groups(sess)
        return {"renamed": True, "old_name": old_clean, "new_name": new_clean, "groups": groups}

    c = get_container()
    async with c.db.session() as sess:
        all_groups = await _all_watchlist_groups(sess)
        if old_clean not in all_groups:
            raise HTTPException(status_code=404, detail=f"未找到分组「{old_clean}」")
        if new_clean in all_groups:
            raise HTTPException(status_code=409, detail=f"分组「{new_clean}」已存在")

        existing_target_syms = {
            str(s)
            for s in (
                await sess.execute(
                    select(WatchlistItem.symbol).where(WatchlistItem.group_name == new_clean)
                )
            ).scalars().all()
        }
        old_rows = (
            await sess.execute(select(WatchlistItem).where(WatchlistItem.group_name == old_clean))
        ).scalars().all()
        for row in old_rows:
            if row.symbol in existing_target_syms:
                await sess.execute(delete(WatchlistItem).where(WatchlistItem.id == row.id))
            else:
                row.group_name = new_clean
                existing_target_syms.add(row.symbol)

        custom_groups = await load_custom_watchlist_groups(sess)
        updated_custom = [new_clean if g == old_clean else g for g in custom_groups]
        if new_clean not in updated_custom and new_clean != DEFAULT_WATCHLIST_GROUP:
            updated_custom.append(new_clean)
        await save_custom_watchlist_groups(sess, updated_custom)
        groups = await _all_watchlist_groups(sess)
    return {"renamed": True, "old_name": old_clean, "new_name": new_clean, "groups": groups}


@router.delete(
    "/groups/{group_name}",
    response_model=responses.DeleteWatchlistGroupResponse,
    response_model_exclude_unset=True,
)
async def delete_watchlist_group(
    group_name: str,
    mode: Literal["move_to_default", "delete_items"] = Query(
        default="move_to_default",
        description="删除分组时组内标的的处理方式：move_to_default(默认，归入自选股) / delete_items(一并移除)",
    ),
) -> dict[str, Any]:
    """删除自定义静态自选分组（禁止删除默认「自选股」分组）。"""
    target = group_name.strip()
    if not target or target == DEFAULT_WATCHLIST_GROUP:
        raise HTTPException(status_code=400, detail=f"默认分组「{DEFAULT_WATCHLIST_GROUP}」不可删除")

    c = get_container()
    moved_count = 0
    deleted_items_count = 0
    async with c.db.session() as sess:
        all_groups = await _all_watchlist_groups(sess)
        if target not in all_groups:
            raise HTTPException(status_code=404, detail=f"未找到分组「{target}」")

        rows = (
            await sess.execute(select(WatchlistItem).where(WatchlistItem.group_name == target))
        ).scalars().all()
        if mode == "delete_items":
            if rows:
                res = await sess.execute(delete(WatchlistItem).where(WatchlistItem.group_name == target))
                deleted_items_count = int(res.rowcount or 0)
        else:
            default_syms = {
                str(s)
                for s in (
                    await sess.execute(
                        select(WatchlistItem.symbol).where(
                            WatchlistItem.group_name == DEFAULT_WATCHLIST_GROUP
                        )
                    )
                ).scalars().all()
            }
            for row in rows:
                if row.symbol in default_syms:
                    await sess.execute(delete(WatchlistItem).where(WatchlistItem.id == row.id))
                    deleted_items_count += 1
                else:
                    row.group_name = DEFAULT_WATCHLIST_GROUP
                    default_syms.add(row.symbol)
                    moved_count += 1

        custom_groups = await load_custom_watchlist_groups(sess)
        await save_custom_watchlist_groups(sess, [g for g in custom_groups if g != target])
        groups = await _all_watchlist_groups(sess)

    return {
        "deleted": True,
        "group_name": target,
        "moved_count": moved_count,
        "deleted_items_count": deleted_items_count,
        "groups": groups,
    }


@router.get("", response_model=responses.ListWatchlistResponse, response_model_exclude_unset=True)
async def list_watchlist() -> dict[str, Any]:
    """获取全部自选股并自动聚合最新实时盘口快照。"""
    return await query_watchlist(get_container())


@router.post("", response_model=responses.AddWatchlistItemResponse, response_model_exclude_unset=True)
async def add_watchlist_item(req: WatchlistAddRequest) -> dict[str, Any]:
    """添加标的至指定自选分组。"""
    c = get_container()
    try:
        norm = normalize_symbol(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clean_group = req.group_name.strip() or DEFAULT_WATCHLIST_GROUP
    sec_name = req.name.strip()
    async with c.db.read_session() as sess:
        exists = await sess.scalar(
            select(WatchlistItem).where(
                WatchlistItem.symbol == norm.standard,
                WatchlistItem.group_name == clean_group,
            )
        )
        if exists:
            raise HTTPException(status_code=409, detail=f"{norm.standard} 已在分组 [{clean_group}] 中")

        if not sec_name or sec_name.upper() == norm.standard.upper() or sec_name.isdigit():
            sec = await sess.scalar(select(Security).where(Security.symbol == norm.standard))
            sec_name = (
                (sec.name if sec and sec.name and sec.name.upper() != norm.standard.upper() else "")
                or _ETF_NAME_MAP.get(norm.standard, "")
                or UNIVERSE_NAME_MAP.get(norm.standard, "")
                or CORE_INDICES.get(norm.standard, "")
            )

    # FIX-08：若本地证券目录仍未命中真实中文名（例如冷门 ETF），在无 DB 会话状态下调用外网行情回填名称
    fetched_sec_name = ""
    if not sec_name or sec_name.upper() == norm.standard.upper() or sec_name.isdigit():
        try:
            quotes, _ = await c.data_router.fetch_spot_quotes([norm.standard])
            if quotes:
                q_nm = (quotes[0].name or "").strip()
                if q_nm and q_nm.upper() != norm.standard.upper() and not q_nm.isdigit():
                    sec_name = q_nm
                    fetched_sec_name = q_nm
        except Exception:  # noqa: BLE001
            pass
    if not sec_name:
        sec_name = norm.standard

    async with c.db.session() as sess:
        exists = await sess.scalar(
            select(WatchlistItem).where(
                WatchlistItem.symbol == norm.standard,
                WatchlistItem.group_name == clean_group,
            )
        )
        if exists:
            raise HTTPException(status_code=409, detail=f"{norm.standard} 已在分组 [{clean_group}] 中")

        if fetched_sec_name:
            sec_row = await sess.scalar(
                select(Security).where(Security.symbol == norm.standard)
            )
            if sec_row is None:
                sess.add(
                    Security(
                        symbol=norm.standard,
                        code=norm.code,
                        name=fetched_sec_name,
                        pinyin_abbr=to_pinyin_abbr(fetched_sec_name),
                        exchange=norm.exchange.value,
                        board=norm.board.value,
                        industry="场内ETF" if norm.board.value == "etf" else "",
                        is_st="ST" in fetched_sec_name.upper(),
                        is_index=norm.is_index,
                    )
                )
            else:
                sec_row.name = fetched_sec_name
                sec_row.pinyin_abbr = to_pinyin_abbr(fetched_sec_name)

        item = WatchlistItem(
            symbol=norm.standard,
            name=sec_name,
            group_name=clean_group,
            note=req.note.strip(),
            alert_above=req.alert_above,
            alert_below=req.alert_below,
        )
        sess.add(item)
        await _ensure_custom_group_persisted(sess, clean_group)
        await sess.flush()
        return {"id": item.id, "symbol": item.symbol, "name": item.name, "group_name": item.group_name}


class DynamicWatchlistGroupCreateRequest(BaseModel):
    """订阅选股策略为自选动态分组请求体。"""

    strategy_id: str = Field(..., min_length=1, max_length=100, description="绑定的选股策略 ID 或名称")
    name: str = Field(default="", max_length=64, description="动态分组标题（留空默认沿用策略名）")
    universe_scope: str = Field(default="core", pattern="^(core|watchlist|lake)$")
    exclude_st: bool = Field(default=True)
    exclude_bse: bool = Field(default=False)
    max_items: int = Field(default=30, ge=5, le=100)
    refresh_interval_sec: int = Field(default=60, ge=15, le=600)
    run_immediately: bool = Field(default=True)


class DynamicWatchlistGroupPatchRequest(BaseModel):
    """更新动态策略自选分组配置请求体。"""

    name: str | None = Field(default=None, max_length=64)
    universe_scope: str | None = Field(default=None, pattern="^(core|watchlist|lake)$")
    exclude_st: bool | None = Field(default=None)
    exclude_bse: bool | None = Field(default=None)
    max_items: int | None = Field(default=None, ge=5, le=100)
    refresh_interval_sec: int | None = Field(default=None, ge=15, le=600)


@router.get(
    "/dynamic-groups",
    response_model=responses.DynamicWatchlistGroupListResponse,
    response_model_exclude_unset=True,
)
async def list_dynamic_watchlist_groups() -> dict[str, Any]:
    """获取全部已订阅的策略动态自选分组清单。"""
    return await list_dynamic_groups(get_container())


@router.post(
    "/dynamic-groups",
    response_model=responses.DynamicWatchlistGroupDetailResponse,
    response_model_exclude_unset=True,
)
async def create_dynamic_watchlist_group(
    req: DynamicWatchlistGroupCreateRequest,
) -> dict[str, Any]:
    """将指定自定义/系统选股策略订阅为自选动态分组，并按需立即扫描出实时命中标的。"""
    try:
        return await create_or_update_dynamic_group(get_container(), **req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/dynamic-groups/{group_id}/items",
    response_model=responses.DynamicWatchlistGroupDetailResponse,
    response_model_exclude_unset=True,
)
async def get_dynamic_watchlist_group_items(
    group_id: str,
    refresh: bool = Query(False, description="是否忽略缓存立即重跑绑定策略刷新命中标的"),
) -> dict[str, Any]:
    """获取指定动态策略自选分组的最新命中个股与实时盘口快照。"""
    try:
        return await get_dynamic_group_items(
            get_container(), group_id, force_refresh=refresh
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch(
    "/dynamic-groups/{group_id}",
    response_model=responses.DynamicWatchlistGroupDetailResponse,
    response_model_exclude_unset=True,
)
async def patch_dynamic_watchlist_group(
    group_id: str, req: DynamicWatchlistGroupPatchRequest
) -> dict[str, Any]:
    """更新动态策略自选分组名称、股票池范围或过滤开关。"""
    try:
        return await update_dynamic_group(
            get_container(), group_id, **req.model_dump(exclude_unset=True)
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete(
    "/dynamic-groups/{group_id}",
    response_model=responses.DeleteDynamicWatchlistGroupResponse,
    response_model_exclude_unset=True,
)
async def remove_dynamic_watchlist_group(group_id: str) -> dict[str, Any]:
    """解除动态策略自选分组订阅（不删除底层策略）。"""
    deleted = await delete_dynamic_group(get_container(), group_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="未找到该动态策略分组")
    return {"deleted": True, "group_id": group_id}


class WatchlistAlertsPatch(BaseModel):
    """更新自选股盘中上下界价格预警阈值（传 null 清除预警）。"""

    alert_above: float | None = None
    alert_below: float | None = None


class WatchlistItemPatch(BaseModel):
    """原地修改自选股分组、备注、排序权重或上下预警价（超短线实时盯盘改组/记计划）。"""

    group_name: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=255)
    sort_order: int | None = None
    alert_above: float | None = None
    alert_below: float | None = None
    clear_alert_above: bool = False
    clear_alert_below: bool = False


@router.patch("/{item_id}", response_model=responses.UpdateWatchlistItemResponse, response_model_exclude_unset=True)
async def update_watchlist_item(item_id: int, req: WatchlistItemPatch) -> dict[str, Any]:
    """原地修改自选股分组、备注、排序与价格预警线（无需删了重加）。"""
    c = get_container()
    async with c.db.session() as sess:
        item = await sess.scalar(select(WatchlistItem).where(WatchlistItem.id == item_id))
        if item is None:
            raise HTTPException(status_code=404, detail="未找到该自选记录")
        if req.group_name is not None:
            new_grp = req.group_name.strip() or DEFAULT_WATCHLIST_GROUP
            if new_grp != item.group_name:
                dup = await sess.scalar(
                    select(WatchlistItem).where(
                        WatchlistItem.symbol == item.symbol,
                        WatchlistItem.group_name == new_grp,
                        WatchlistItem.id != item.id,
                    )
                )
                if dup is not None:
                    raise HTTPException(status_code=409, detail=f"{item.symbol} 已在分组 [{new_grp}] 中")
                item.group_name = new_grp
                await _ensure_custom_group_persisted(sess, new_grp)
        if req.note is not None:
            item.note = req.note.strip()[:255]
        if req.sort_order is not None:
            item.sort_order = int(req.sort_order)
        if req.clear_alert_above:
            item.alert_above = None
        elif req.alert_above is not None:
            item.alert_above = float(req.alert_above) if req.alert_above > 0 else None
        if req.clear_alert_below:
            item.alert_below = None
        elif req.alert_below is not None:
            item.alert_below = float(req.alert_below) if req.alert_below > 0 else None
        return {
            "updated": True,
            "id": item.id,
            "symbol": item.symbol,
            "group_name": item.group_name,
            "note": item.note,
            "sort_order": item.sort_order,
            "alert_above": item.alert_above,
            "alert_below": item.alert_below,
        }


@router.patch("/{item_id}/alerts", response_model=responses.UpdateWatchlistAlertsResponse, response_model_exclude_unset=True)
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


class WatchlistImportRequest(BaseModel):
    """自选股批量导入请求体（支持通达信 .ebk / 同花顺文本 / CSV / 自由粘贴代码）。"""

    raw_text: str | None = Field(default=None, description="待导入文本内容")
    content_base64: str | None = Field(default=None, description="上传文件 Base64 内容")
    group_name: str = Field(default=DEFAULT_WATCHLIST_GROUP, max_length=32)


def parse_watchlist_import_text(raw_text: str) -> list[str]:
    """智能解析通达信 .ebk（7位前缀码）、同花顺文本、标准代码与自由粘贴的 A 股/ETF/可转债列表。"""
    if not raw_text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(sym: str) -> None:
        if sym not in seen:
            seen.add(sym)
            found.append(sym)

    for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = line.strip()
        if not s:
            continue
        # 1. 优先识别通达信 .ebk 单行 7 位编码：1+6位=沪市，0+6位=深市，2+6位=北交所
        if re.fullmatch(r"[012]\d{6}", s):
            mkt_digit, code6 = s[0], s[1:]
            exch = "SH" if mkt_digit == "1" else ("SZ" if mkt_digit == "0" else "BJ")
            try:
                _add(normalize_symbol(f"{code6}.{exch}").standard)
                continue
            except ValueError:
                pass

        # 2. 按从左到右出现顺序提取标准代码（600519.SH / sh600519）与独立 6 位数字代码
        token_re = re.compile(
            r"(?<![A-Za-z0-9])(\d{6}\.(?:SH|SZ|BJ)|(?:sh|sz|bj)\.?\d{6})(?![A-Za-z0-9])|(?<!\d)(\d{6})(?!\d)",
            re.IGNORECASE,
        )
        for m in token_re.finditer(s):
            explicit_sym, plain6 = m.group(1), m.group(2)
            raw_tok = explicit_sym or plain6
            if not raw_tok:
                continue
            if plain6 and plain6.startswith(("201", "202", "199")):
                continue
            try:
                _add(normalize_symbol(raw_tok).standard)
            except ValueError:
                continue

    return found


def format_watchlist_export(items: list[WatchlistItem], fmt: str) -> tuple[str, str, str]:
    """将自选股列表格式化为通达信 .ebk / 同花顺 .txt / 标准 .csv。"""
    clean_fmt = (fmt or "ebk").strip().lower()
    if clean_fmt == "ebk":
        # 通达信自选板块文件：首行空行，随后每行 1(SH)/0(SZ)/2(BJ) + 6 位代码
        lines = [""]
        for it in items:
            try:
                norm = normalize_symbol(it.symbol)
            except ValueError:
                continue
            prefix = "1" if norm.exchange == Exchange.SH else ("0" if norm.exchange == Exchange.SZ else "2")
            lines.append(f"{prefix}{norm.code}")
        return "\r\n".join(lines) + "\r\n", "text/plain; charset=utf-8", "alphapulse_watchlist.ebk"

    if clean_fmt in ("ths", "txt"):
        codes = []
        for it in items:
            try:
                codes.append(normalize_symbol(it.symbol).code)
            except ValueError:
                continue
        return "\r\n".join(codes) + ("\r\n" if codes else ""), "text/plain; charset=utf-8", "alphapulse_watchlist.txt"

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["代码", "名称", "分组", "备注", "上破预警", "下破预警"])
    for it in items:
        writer.writerow(
            [
                it.symbol,
                it.name,
                it.group_name,
                it.note,
                it.alert_above if it.alert_above is not None else "",
                it.alert_below if it.alert_below is not None else "",
            ]
        )
    return "\ufeff" + buf.getvalue(), "text/csv; charset=utf-8", "alphapulse_watchlist.csv"


@router.post("/import", response_model=responses.ImportWatchlistBatchResponse, response_model_exclude_unset=True)
async def import_watchlist_batch(req: WatchlistImportRequest) -> dict[str, Any]:
    """批量导入通达信 .ebk / 同花顺文本 / 自由粘贴代码到指定自选分组。"""
    text = (req.raw_text or "").strip()
    if not text and req.content_base64:
        raw_bytes = base64.b64decode(req.content_base64)
        for enc in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    symbols = parse_watchlist_import_text(text)
    if not symbols:
        raise HTTPException(status_code=400, detail="未能从导入内容中识别出有效 A 股/ETF/可转债代码")

    group_name = req.group_name.strip() or DEFAULT_WATCHLIST_GROUP
    c = get_container()
    added: list[dict[str, str]] = []
    skipped = 0

    async with c.db.session() as sess:
        await _ensure_custom_group_persisted(sess, group_name)
        existing_syms = set(
            (
                await sess.execute(
                    select(WatchlistItem.symbol).where(WatchlistItem.group_name == group_name)
                )
            )
            .scalars()
            .all()
        )
        sec_rows = (
            await sess.execute(select(Security).where(Security.symbol.in_(symbols)))
        ).scalars().all()
        sec_map = {s.symbol: s.name for s in sec_rows if s.name}

        for idx, sym in enumerate(symbols):
            if sym in existing_syms:
                skipped += 1
                continue
            sec_name = (
                sec_map.get(sym)
                or _ETF_NAME_MAP.get(sym)
                or UNIVERSE_NAME_MAP.get(sym)
                or CORE_INDICES.get(sym)
                or sym
            )
            sess.add(
                WatchlistItem(
                    symbol=sym,
                    name=sec_name,
                    group_name=group_name,
                    sort_order=idx,
                )
            )
            existing_syms.add(sym)
            added.append({"symbol": sym, "name": sec_name})

    return {
        "group_name": group_name,
        "parsed_count": len(symbols),
        "added_count": len(added),
        "skipped_count": skipped,
        "added": added[:50],
    }


@router.get("/export")
async def export_watchlist_file(
    fmt: str = Query("ebk", pattern="^(ebk|ths|txt|csv)$", description="导出格式: ebk(通达信) / ths / csv"),
    group_name: str | None = Query(default=None, description="可选仅导出指定分组"),
) -> PlainTextResponse:
    """导出自选股为通达信 .ebk、同花顺 .txt 或 .csv 文件。"""
    c = get_container()
    async with c.db.session() as sess:
        stmt = select(WatchlistItem).order_by(WatchlistItem.group_name.asc(), WatchlistItem.sort_order.asc())
        if group_name and group_name.strip() and group_name.strip() != "ALL":
            stmt = stmt.where(WatchlistItem.group_name == group_name.strip())
        items = list((await sess.execute(stmt)).scalars().all())
    content, media_type, filename = format_watchlist_export(items, fmt)
    return PlainTextResponse(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/{item_id}", response_model=responses.RemoveWatchlistItemResponse, response_model_exclude_unset=True)
async def remove_watchlist_item(item_id: int) -> dict[str, Any]:
    """从自选池移除指定记录。"""
    c = get_container()
    async with c.db.session() as sess:
        res = await sess.execute(delete(WatchlistItem).where(WatchlistItem.id == item_id))
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="未找到该自选记录")
    return {"deleted": True, "id": item_id}
