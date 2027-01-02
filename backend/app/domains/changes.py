"""本地命令按目标取锁并生成变更差异，审批时在同一事务中重新核对。"""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select, text

from app.core.calendar import trading_calendar
from app.core.symbol import normalize_symbol
from app.operations.previews import difference, snapshot
from app.storage.models import (
    COMPARE_GROUPS_KEY,
    AlertRule,
    CustomStrategy,
    DailyBattlePlanItem,
    DailyReviewSnapshot,
    DynamicWatchlistGroup,
    IntradaySignalAction,
    IntradaySignalLog,
    LhbBranchLabel,
    PolicyVersion,
    SymbolBlacklistItem,
    SystemSetting,
    TradeJournalEntry,
    WatchlistItem,
)

LABELS = {
    "symbol": "证券",
    "trade_date": "交易日",
    "name": "名称",
    "category": "分类",
    "description": "说明",
    "direction": "方向",
    "reflection": "反思",
    "next_plan": "后续计划",
    "entry_price": "入场价",
    "stop_loss": "止损价",
    "target_price": "目标价",
    "position_pct": "仓位比例",
    "status": "状态",
    "notes": "备注",
    "days": "屏蔽天数",
    "expires_date": "到期日",
    "reason": "原因",
    "seat_label": "席位标签",
    "seat_category": "席位类别",
    "branch_keyword": "营业部关键词",
    "threshold": "阈值",
    "enabled": "启用",
    "cooldown_minutes": "冷却分钟",
    "note": "备注",
    "user_note": "复盘笔记",
    "ai_summary": "复盘总结",
    "dsl": "策略规则",
    "groups": "联盯分组",
    "new_name": "新名称",
    "members": "涉及证券",
    "theme": "题材",
    "role": "角色",
    "rule_type": "规则类型",
}


def day():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def symbol(text):
    try:
        return normalize_symbol(text).standard
    except ValueError as exc:
        raise HTTPException(422, "无效证券代码") from exc


async def find(session, cls, **conditions):
    stmt = select(cls).filter_by(**conditions).with_for_update()
    return (await session.scalars(stmt)).one_or_none()


def show(target, args, row, values, locked=()):
    return difference(
        target, args, before=snapshot(row), values=values, frozen=locked, labels=LABELS
    )


def dated(text, default):
    try:
        return date.fromisoformat(text or default.isoformat()).isoformat()
    except ValueError as exc:
        raise HTTPException(422, "请指定有效交易日") from exc


def _create_values(args):
    """新增时展示默认值与显式清空的字段，不把未提供的空选项都放进审批卡。"""
    return args.model_dump(exclude_none=True) | args.model_dump(exclude_unset=True)


async def journal(session, args):
    if hasattr(args, "entry_id"):
        row = await find(session, TradeJournalEntry, id=args.entry_id)
        if not row:
            raise HTTPException(404, "未找到交易日志")
        values = args.model_dump(exclude_unset=True, exclude={"entry_id"})
        return show(
            f"{row.trade_date} · {row.symbol} · 日志 {row.id}",
            args,
            row,
            {k: v for k, v in values.items() if v is not None or k == "pnl_pct"},
        )
    td = dated(args.trade_date, trading_calendar.last_trading_day())
    sym = symbol(args.symbol)
    return show(
        f"{td} · {sym} · 新增交易日志",
        args,
        None,
        {**_create_values(args), "symbol": sym, "trade_date": td},
        ("symbol", "trade_date"),
    )


async def review(session, args):
    td = dated(args.trade_date, day())
    row = await find(session, DailyReviewSnapshot, trade_date=td)
    values = args.model_dump(exclude={"trade_date"}, exclude_unset=True)
    return show(td + " · 复盘笔记", args, row, values)


async def battle(session, args):
    if hasattr(args, "item_id"):
        row = await find(session, DailyBattlePlanItem, id=args.item_id)
        if not row:
            raise HTTPException(404, "计划单不存在")
        td, sym = row.trade_date, row.symbol
    else:
        td = dated(args.trade_date, day())
        sym = symbol(args.symbol)
        row = await find(session, DailyBattlePlanItem, trade_date=td, symbol=sym)
    values = args.model_dump(
        exclude_unset=True, exclude={"item_id", "symbol", "trade_date"}
    )
    if not row:
        values = {**_create_values(args), "symbol": sym, "trade_date": td}
    if values.get("position_pct") is not None and not 0 <= values["position_pct"] <= 100:
        raise HTTPException(422, "仓位须在 0 到 100 之间")
    return show(f"{td} · {sym} · 作战计划", args, row, values, ("symbol", "trade_date"))


async def strategy(session, args):
    from app.engines.screener import ScreenerEngine

    sid = (args.strategy_id or "").strip()
    if sid.startswith("builtin_") or not args.name.strip():
        raise HTTPException(422, "请使用有效的自定义策略名称和标识")
    try:
        ScreenerEngine._validate_dsl(args.dsl)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    sid = (sid if sid.startswith("custom_") else "custom_" + sid)[:64] if sid else ""
    row = await find(session, CustomStrategy, strategy_id=sid) if sid else None
    old = snapshot(row)
    if row:
        old["dsl"] = json.loads(row.dsl_json)
        old["backtest_summary"] = json.loads(row.backtest_summary_json or "null")
    values = args.model_dump(exclude_none=True, exclude={"strategy_id"})
    if row and old["dsl"] != args.dsl and not args.backtest_summary:
        values["backtest_summary"] = None
    return difference(
        (sid or "新策略") + " · " + args.name, args, before=old, values=values, labels=LABELS
    )


async def seat(session, args):
    key = args.branch_keyword.strip()
    if not key or not args.seat_label.strip():
        raise HTTPException(422, "请填写席位名称和标签")
    row = await find(session, LhbBranchLabel, branch_keyword=key)
    return show(key + " · 龙虎榜标签", args, row, args.model_dump(), ("branch_keyword",))


async def blacklist(session, args):
    sym = symbol(args.symbol)
    row = await find(session, SymbolBlacklistItem, symbol=sym)
    values = args.model_dump(exclude={"symbol"})
    values["expires_date"] = (day() + timedelta(days=args.days)).isoformat() if args.days else None
    values["name"] = args.name.strip() or (row.name if row else sym)
    if row and "reason" not in args.model_fields_set:
        values.pop("reason")
    else:
        values["reason"] = args.reason.strip()
    return show(sym + " · 盘中屏蔽", args, row, values)


async def compare(session, args):
    row = await find(session, SystemSetting, key=COMPARE_GROUPS_KEY)
    if not 1 <= len(args.groups) <= 12 or any(
        not 1 <= len(g.get("symbols", [])) <= 12 for g in args.groups
    ):
        raise HTTPException(422, "需提供 1 至 12 组，每组 1 至 12 只证券")
    for g in args.groups:
        for sym in g["symbols"]:
            symbol(sym)
    return difference(
        "替换分时联盯分组",
        args,
        before={"groups": json.loads(row.value) if row else []},
        values={"groups": args.groups},
        labels=LABELS,
    )


async def alert_rule(session, args):
    raw = args.symbol.strip().upper() or "*"
    key = raw if raw in {"*", "GLOBAL", "MARKET"} else symbol(raw)
    rule_type = args.rule_type.strip()
    if not rule_type:
        raise HTTPException(422, "请指定有效的预警类型")
    row = await find(session, AlertRule, symbol=key, rule_type=rule_type)
    values = args.model_dump(exclude={"symbol"})
    values["rule_type"] = rule_type
    if row and "note" not in args.model_fields_set:
        values.pop("note")
    else:
        values["note"] = args.note.strip()
    return show(f"{key} · 预警规则", args, row, values, ("rule_type",))


async def rename(session, args):
    from app.domains.watchlist import all_watchlist_groups
    from app.tools.facade import DEFAULT_WATCHLIST_GROUP, WATCHLIST_GROUPS_SETTING_KEY

    await find(session, SystemSetting, key=WATCHLIST_GROUPS_SETTING_KEY)
    old, new = args.group_name.strip(), args.new_name.strip()
    groups = await all_watchlist_groups(session)
    if (
        old not in groups
        or old == DEFAULT_WATCHLIST_GROUP
        or not new
        or new in {"ALL", "全部"}
        or new in groups
    ):
        raise HTTPException(409, "请核对分组名称，默认分组不可改名，不能合并已有分组")
    items = list(
        await session.scalars(
            select(WatchlistItem.symbol)
            .where(WatchlistItem.group_name == old)
            .order_by(WatchlistItem.symbol)
            .with_for_update()
        )
    )
    return difference(
        old + " · 自选分组改名",
        args,
        before={"new_name": old, "members": items},
        values={"new_name": new, "members": items},
        labels=LABELS,
    )


async def dynamic(session, args):
    if hasattr(args, "group_id"):
        row = await find(session, DynamicWatchlistGroup, group_id=args.group_id)
        if not row:
            raise HTTPException(404, "动态分组不存在")
        values = args.model_dump(exclude={"group_id"}, exclude_unset=True)
        if any(value is None or (isinstance(value, str) and not value.strip()) for value in values.values()):
            raise HTTPException(422, "动态分组设置不能为空，请指定新值或省略该项")
        if "name" in values:
            values["name"] = values["name"].strip()
        sid = row.strategy_id
    else:
        from app.container import get_container
        from app.engines.dynamic_watchlist import AmbiguousStrategy, resolve_dynamic_strategy

        try:
            resolved = await resolve_dynamic_strategy(get_container(), args.strategy_id)
        except AmbiguousStrategy as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        # 名称只能在首次定位时使用，草案、再次预览和实际写入均绑定相同 ID。
        sid = args.strategy_id = resolved["strategy_id"]
        # 首次订阅尚无分组行可锁；先按策略串行确认“新建/更新”，防止预览后误覆写。
        if session.get_bind().dialect.name == "postgresql":
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('dynamic_watchlist'), hashtext(:sid))"),
                {"sid": sid},
            )
        else:
            await session.execute(text("UPDATE dynamic_watchlist_groups SET name=name WHERE 0"))
        row = await find(session, DynamicWatchlistGroup, strategy_id=sid)
        values = args.model_dump(exclude_none=True)
        values["name"] = args.name.strip() or str(resolved.get("name") or sid)[:64]
    before = snapshot(row)
    # 后台刷新只更新快照，不应令未改变配置的待确认审批失效。
    for key in ("last_matches_json", "last_matched_count", "last_scanned_count", "last_refreshed_at"):
        before.pop(key, None)
    strategy = await find(session, CustomStrategy, strategy_id=sid)
    before["strategy_version"] = str(strategy.updated_at) if strategy else None
    return difference(
        sid + " · 动态分组",
        args,
        before=before,
        values=values,
        frozen=("strategy_id",),
        labels=LABELS,
    )


def refresh_group(args, result):
    if getattr(args, "run_immediately", True):
        return "watchlist_refresh_dynamic_group", {"group_id": result["group"]["group_id"]}
    return None


async def watch_item(session, args):
    from app.tools.facade import DEFAULT_WATCHLIST_GROUP, WATCHLIST_GROUPS_SETTING_KEY

    sym = symbol(args.symbol)
    group = args.group_name.strip() or DEFAULT_WATCHLIST_GROUP
    if group in {"ALL", "全部"} or len(group) > 24:
        raise HTTPException(422, "请指定有效的自选分组")
    if any(v is not None and v <= 0 for v in (args.alert_above, args.alert_below)) or (
        args.alert_above is not None
        and args.alert_below is not None
        and args.alert_above <= args.alert_below
    ):
        raise HTTPException(422, "请检查预警价格和上下界")
    settings = await find(session, SystemSetting, key=WATCHLIST_GROUPS_SETTING_KEY)
    existing = await find(session, WatchlistItem, symbol=sym, group_name=group)
    if existing:
        raise HTTPException(409, f"{sym} 已在分组 [{group}] 中")
    values = {
        **_create_values(args),
        "symbol": sym,
        "group_name": group,
        "note": args.note.strip(),
        "name": args.name.strip() or "按证券目录匹配",
    }
    return show(
        f"{group} · 新增自选 {sym}", args, settings, values, ("symbol", "group_name", "name")
    )


async def signal(session, args):
    td = trading_calendar.effective_data_trading_day().isoformat()
    sym = symbol(args.symbol)
    if len(args.signal_id) > 80 or not args.signal_id.strip():
        raise HTTPException(422, "无效信号编号")
    row = await find(session, IntradaySignalAction, trade_date=td, signal_id=args.signal_id)
    log = await find(session, IntradaySignalLog, signal_id=args.signal_id)
    if any(r and (r.symbol != sym or r.trade_date != td) for r in (row, log)):
        raise HTTPException(409, "信号与交易日或证券不匹配")
    if row is None and log is None:
        from app.container import get_container

        if not get_container().intraday_strategy_engine.has_live_signal(args.signal_id, td, sym):
            raise HTTPException(409, "未找到当日对应证券的信号，请刷新后重试")
    # 同一信号从实时缓存转入历史表不改变处置目标，不能让待确认草案失效。
    before = snapshot(row)
    values = {"action": args.action, "note": args.note}
    if args.action == "blacklisted":
        blocked = await find(session, SymbolBlacklistItem, symbol=sym)
        before["blocked"] = snapshot(blocked)
        before["expires_date"] = blocked.expires_date if blocked else None
        values.update(
            blacklist_days=args.blacklist_days,
            name=args.name,
            expires_date=(day() + timedelta(days=args.blacklist_days)).isoformat()
            if args.blacklist_days
            else None,
        )
    return difference(
        f"{td} · {sym} · 信号 {args.signal_id}",
        args,
        before=before,
        values=values,
        labels={**LABELS, "action": "处置状态", "blacklist_days": "屏蔽天数"},
        frozen=("action",),
    )


async def strategy_job(session, args):
    sid = args.strategy_id
    row = await find(session, CustomStrategy, strategy_id=sid) if sid else None
    if sid and sid.startswith("custom_") and not row:
        raise HTTPException(404, "自定义策略不存在")
    return difference(
        (sid or "临时策略") + " · 提交计算",
        args,
        before={"definition": row.dsl_json if row else None},
        values=args.model_dump(mode="json"),
        frozen=("strategy_id",),
        labels=LABELS,
    )


async def policy_job(session, args):
    versions = list(
        await session.scalars(
            select(PolicyVersion.version_id)
            .where(
                PolicyVersion.domain == args.domain,
                PolicyVersion.regime.in_(("ALL", args.regime)),
                PolicyVersion.status.in_(("active", "canary")),
            )
            .order_by(PolicyVersion.version_id)
            .with_for_update()
        )
    )
    return difference(
        f"{args.domain} · {args.regime} · 模拟与校验，不能批准上线",
        args,
        before={"versions": versions},
        values=args.model_dump(mode="json"),
        frozen=("domain", "regime", "allow_large_step"),
        labels=LABELS,
    )


async def group_job(session, args):
    row = await find(session, DynamicWatchlistGroup, group_id=args.group_id)
    if not row:
        raise HTTPException(404, "动态分组不存在")
    fields = (
        "name",
        "strategy_id",
        "universe_scope",
        "exclude_st",
        "exclude_bse",
        "enabled",
        "max_items",
    )
    options = {key: value for key, value in snapshot(row).items() if key in fields}
    strategy = await find(session, CustomStrategy, strategy_id=row.strategy_id)
    return difference(
        f"{row.name} · 按当前策略重新扫描",
        args,
        before={"options": options, "definition": strategy.dsl_json if strategy else None},
        values={"group_id": row.group_id, **options},
        frozen=("group_id",),
        labels=LABELS,
    )
