"""同一目标解析和事务规则用于手动编辑及已确认的助手提议。"""

from fastapi import HTTPException
from pydantic import BaseModel, Field, PositiveFloat, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.symbol import normalize_symbol
from app.operations import Domain, Input
from app.storage.models import Security, SystemSetting, WatchlistItem
from app.tools.facade import (
    DEFAULT_WATCHLIST_GROUP,
    WATCHLIST_GROUPS_SETTING_KEY,
    compose_watchlist_groups,
    load_custom_watchlist_groups,
    save_custom_watchlist_groups,
)

domain = Domain("watchlist")


class Target(Input):
    item_id: int | None = Field(None, gt=0)
    symbol: str = Field("", max_length=16)
    group_name: str = Field("", max_length=32)


class Alerts(Target):
    alert_above: PositiveFloat | None = Field(None, description="上限，明确传空清除，省略不修改")
    alert_below: PositiveFloat | None = Field(None, description="下限，明确传空清除，省略不修改")

    new_group_name: str | None = Field(
        None, max_length=24, description="移动至新分组，group_name 仅指定原分组"
    )
    note: str | None = Field(None, max_length=255, description="自选备注，传空清除")
    sort_order: int | None = Field(None, ge=0, le=1000000)

    @model_validator(mode="after")
    def check(self):
        if not self.item_id and not self.symbol.strip():
            raise ValueError("请指定记录或证券")
        if not self.model_fields_set.intersection(LABELS):
            raise ValueError("至少指定一项变更")
        return self


LABELS = {
    "alert_above": "预警上限",
    "alert_below": "预警下限",
    "new_group_name": "移入分组",
    "note": "备注",
    "sort_order": "排序",
}
ATTRS = {key: "group_name" if key == "new_group_name" else key for key in LABELS}


def normalized_changes(args):
    changes = args.model_dump(exclude_unset=True, include=set(LABELS))
    if "new_group_name" in changes:
        name = (args.new_group_name or "").strip()
        if not name or name in {"全部", "ALL"}:
            raise HTTPException(422, "请指定有效目标分组")
        changes["new_group_name"] = name
    if "note" in changes:
        changes["note"] = (args.note or "").strip()
    if "sort_order" in changes and args.sort_order is None:
        raise HTTPException(422, "请指定排序值")
    return changes


class Item(BaseModel):
    id: int
    symbol: str
    group_name: str
    alert_above: float | None
    alert_below: float | None


class Updated(Item):
    updated: bool = True


def criteria(args):
    statement = select(WatchlistItem)
    if args.item_id:
        statement = statement.where(WatchlistItem.id == args.item_id)
    if args.group_name:
        statement = statement.where(WatchlistItem.group_name == args.group_name)
    if args.symbol:
        symbol = args.symbol.strip().upper()
        statement = statement.where(
            WatchlistItem.symbol == symbol
            if "." in symbol
            else WatchlistItem.symbol.startswith(symbol + ".", autoescape=True)
        )
    return statement


async def resolve(session, args):
    rows = (await session.scalars(criteria(args).limit(2).with_for_update())).all()
    if len(rows) != 1:
        raise HTTPException(409, "未找到唯一记录，请核对证券和自选分组")
    return rows[0]


async def preview(session, args):
    row = await resolve(session, args)
    changes = normalized_changes(args)
    values = {k: changes.get(k, getattr(row, ATTRS[k])) for k in LABELS}
    group = values["new_group_name"]
    if group != row.group_name and await session.scalar(
        select(WatchlistItem.id).where(
            WatchlistItem.group_name == group, WatchlistItem.symbol == row.symbol
        )
    ):
        raise HTTPException(409, f"{row.symbol} 已在分组 [{group}] 中")
    if (
        values["alert_above"] is not None
        and values["alert_below"] is not None
        and values["alert_above"] <= values["alert_below"]
    ):
        raise HTTPException(422, "预警上限必须大于下限")
    return {
        "target": f"{row.group_name} · {row.symbol}",
        "id": row.id,
        "created": row.created_at.isoformat(),
        "fields": {
            k: {
                "label": label,
                "before": getattr(row, ATTRS[k]),
                "after": values[k],
                "changed": k in changes,
            }
            for k, label in LABELS.items()
            if k in changes or k in {"alert_above", "alert_below"}
        },
    }


@domain.command(
    "alerts",
    "设置自选股价格预警上限、下限，调整分组、排序或备注",
    preview=preview,
    invalidates=["watchlist", "notify-personal-brief"],
)
async def alerts(session, args: Alerts) -> Updated:
    row = await resolve(session, args)
    changes = normalized_changes(args)
    group = changes.get("new_group_name")
    if group and group not in {row.group_name, DEFAULT_WATCHLIST_GROUP}:
        await session.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY, with_for_update=True)
        custom = await load_custom_watchlist_groups(session)
        if group not in custom:
            await save_custom_watchlist_groups(session, [*custom, group])
    for key, value in changes.items():
        setattr(row, ATTRS[key], value)
    return Updated.model_validate(row, from_attributes=True)


class BatchAdd(Input):
    group_name: str = Field(min_length=1, max_length=24, pattern=r"^[^\r\n]+$")
    symbols: list[str] = Field(min_length=1, max_length=25)


class Added(BaseModel):
    group_name: str
    inserted: list[str]


async def batch_targets(session, args):
    group = args.group_name.strip()
    if not group or group in {"ALL", "全部"}:
        raise HTTPException(422, "请指定有效分组")
    try:
        symbols = [normalize_symbol(symbol).standard for symbol in args.symbols]
    except ValueError as exc:
        raise HTTPException(422, "请核对证券代码") from exc
    if len(set(symbols)) != len(symbols):
        raise HTTPException(422, "批次中存在重复证券")
    names = dict(
        (
            await session.execute(
                select(Security.symbol, Security.name)
                .where(Security.symbol.in_(symbols))
                .order_by(Security.symbol)
                .with_for_update()
            )
        ).all()
    )
    if len(names) != len(symbols):
        raise HTTPException(422, "存在未收录的证券，请先核对证券目录")
    existing = await session.scalar(
        select(WatchlistItem.id)
        .where(WatchlistItem.group_name == group, WatchlistItem.symbol.in_(symbols))
        .limit(1)
    )
    if existing is not None:
        raise HTTPException(409, "指定分组已有批次内的证券，请更新选择")
    return group, names


async def batch_preview(session, args):
    group, names = await batch_targets(session, args)
    return {
        "target": f"{group} · {len(names)} 项",
        "fields": {
            symbol: {
                "label": f"{symbol} {name}",
                "before": "未加入",
                "after": group,
                "changed": True,
                "editable": False,
            }
            for symbol, name in names.items()
        },
    }


@domain.command(
    "batch_add",
    "批量加入自选分组",
    preview=batch_preview,
    invalidates=["watchlist", "notify-personal-brief"],
)
async def add_batch(session, args: BatchAdd) -> Added:
    group, names = await batch_targets(session, args)
    session.add_all(
        [
            WatchlistItem(symbol=symbol, name=name, group_name=group)
            for symbol, name in names.items()
        ]
    )
    return Added(group_name=group, inserted=list(names))


async def all_watchlist_groups(sess: AsyncSession) -> list[str]:
    custom_groups = await load_custom_watchlist_groups(sess)
    item_groups = [
        str(g)
        for g in (await sess.execute(select(WatchlistItem.group_name).distinct())).scalars().all()
        if g
    ]
    return compose_watchlist_groups(custom_groups, item_groups)


class CreateGroup(Input):
    name: str = Field(min_length=1, max_length=24, pattern=r"^[^\r\n]+$", description="新分组名称")


class GroupCreated(BaseModel):
    created: bool
    name: str
    groups: list[str]


async def group_preview(session, args):
    name = args.name.strip()
    if not name or name in {"全部", "ALL"}:
        raise HTTPException(422, "请指定有效分组名称")
    await session.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY, with_for_update=True)
    if name in await all_watchlist_groups(session):
        raise HTTPException(409, f"分组「{name}」已存在")
    return {
        "target": "自选分组",
        "fields": {"name": {"label": "分组名称", "before": None, "after": name, "changed": True}},
    }


@domain.command(
    "create_group",
    "新建自选分组",
    preview=group_preview,
    invalidates=["watchlist", "notify-personal-brief"],
)
async def create_group(session, args: CreateGroup) -> GroupCreated:
    name = args.name.strip()
    custom = await load_custom_watchlist_groups(session)
    await save_custom_watchlist_groups(session, [*custom, name])
    await session.flush()
    return GroupCreated(created=True, name=name, groups=await all_watchlist_groups(session))
