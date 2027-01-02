"""在 SQLite 或独立 PostgreSQL schema 中真实执行队列、事务及审批。"""

import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, update

from app.main import create_app
from app.operations import discover, project
from app.operations.actions import current_owner
from app.operations.discovery import RunTools
from app.operations.jobs import Worker
from app.operations.scope import observing, public_only
from app.storage.db import DatabaseManager
from app.storage.models import ActionDraft, OperationJob, Security, SystemSetting, TradeJournalEntry

HYDRATE = "/api/v1/system/lake-hydrate"
USER = "a" * 48
OTHER = {"X-AP-Session": "b" * 48}


@pytest.fixture
async def runtime(operation_database_url, monkeypatch):
    db = DatabaseManager(operation_database_url)
    await db.initialize()
    c = SimpleNamespace(
        db=db,
        market_sync=SimpleNamespace(hydrate_lake_batch=AsyncMock(return_value=3)),
        lake=SimpleNamespace(
            run_async=AsyncMock(return_value={"token": "secret"}), get_health_dashboard=object()
        ),
    )
    monkeypatch.setattr("app.container._container", c)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()),
            base_url="http://test",
            headers={"Origin": "http://test", "X-AP-Session": USER},
        ) as client:
            yield client, c
    finally:
        await db.close()


async def draft(c, op, **data):
    token = current_owner.set(hashlib.sha256(USER.encode()).hexdigest())
    try:
        res = await discover()[op].tool().handler(c, data)
        return "/api/v1/actions/" + res["action_card"]["card_id"]
    finally:
        current_owner.reset(token)


async def test_submission_reuse_worker_and_read_projection(runtime):
    client, c = runtime
    h = {"X-AP-Submission": "retry"}
    req = HYDRATE + "?batch_size=20"
    a, b = await asyncio.gather(client.post(req, headers=h), client.post(req, headers=h))
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    assert (await client.post(HYDRATE, headers=h)).status_code == 409
    ident = a.json()["job_id"]
    path = "/api/v1/jobs/" + ident
    assert (await client.get(path, headers=OTHER)).status_code == 404
    assert (await client.post(path + "/cancel", headers=OTHER)).status_code == 404
    assert (await client.get("/api/v1/jobs", headers=OTHER)).json()["items"] == []
    assert (await client.get(path)).json()["status"] == "queued"
    assert await Worker(c).step()
    c.market_sync.hydrate_lake_batch.assert_awaited_once_with(batch_size=20)
    assert not await Worker(c).step()
    assert (await client.post(path + "/cancel")).status_code == 409
    assert (await client.get(path)).json()["result"]["result"]["hydrated_count"] == 3
    status = "/api/v1/operations/work_jobs"
    assert (await client.post(status, headers=OTHER, json={"job_id": ident})).json() == {
        "items": []
    }
    result = await client.post(status, json={"job_id": ident})
    assert "secret" not in result.text
    assert json.loads(result.json()["items"][0]["result_excerpt"])["result"]["hydrated_count"] == 3


async def test_large_job_summary_preserves_totals_and_valid_json(runtime):
    client, c = runtime
    spec = discover()["research_run_screener"]
    payload = {
        "matched_count": 88,
        "scanned_count": 5000,
        "matches": [
            {"symbol": f"{i:06d}.SZ", "name": f"样本{i}", "token": "secret"} for i in range(88)
        ],
    }
    async with c.db.session() as session:
        session.add(OperationJob(
            id="scan", submission="scan", owner=hashlib.sha256(USER.encode()).hexdigest(),
            submitted_ns=1, created=1, evidence="", operation=spec.name, title=spec.title,
            version=spec.version, status="succeeded", arguments="{}", result=json.dumps(payload),
        ))
    status = "/api/v1/operations/work_jobs"
    assert (await client.post(status, json={})).json()["items"][0]["result_excerpt"] is None
    row = (await client.post(status, json={"job_id": "scan"})).json()["items"][0]
    excerpt = row["result_excerpt"]
    assert len(excerpt) <= 1000 and "secret" not in excerpt
    summary = json.loads(excerpt)
    assert summary["_compacted"] and summary["matched_count"] == 88 and summary["scanned_count"] == 5000
    assert summary["matches"][0]["symbol"] == "000000.SZ"
    assert summary["matches"][-1]["_omitted_count"] == 89 - len(summary["matches"])


async def test_job_list_includes_running_and_requested_receipts_beyond_latest_page(runtime):
    """滚屏或重载后仍可核对先前提交的作业，不能顺带读取其他会话或大结果。"""
    client, c = runtime
    owner = hashlib.sha256(USER.encode()).hexdigest()
    async with c.db.session() as session:
        for i in range(53):
            session.add(OperationJob(
                id=f"j{i}", submission=f"s{i}", owner=owner, submitted_ns=i, created=i,
                evidence="", operation="example", title="样例", version=1,
                status="running" if i == 0 else "succeeded", arguments="{}", result='"大结果"',
            ))
    path = "/api/v1/jobs"
    recent = (await client.get(path)).json()["items"]
    assert len(recent) == 51
    assert [row["job_id"] for row in recent[-2:]] == ["j3", "j0"]
    params = {"tracked": ["j1", "j52", "j1", "absent"]}
    response = await client.get(path, params=params)
    rows = response.json()["items"]
    assert len(rows) == 52 and [row["job_id"] for row in rows[-2:]] == ["j1", "j0"]
    assert all("result" not in row and "arguments" not in row for row in rows)
    assert (await client.get(path, params=params, headers=OTHER)).json() == {"items": []}
    page = (await client.get(path, params={**params, "page": 11, "page_size": 5})).json()
    assert page["total"] == 53
    assert [row["job_id"] for row in page["items"]] == ["j2", "j1", "j0"]
    assert [row["job_id"] for row in page["tracking"]] == ["j52"]
    other = await client.get(path, params={**params, "page_size": 5}, headers=OTHER)
    assert other.json() == {"items": [], "tracking": [], "total": 0}
    assert (await client.get(path, params={"page_size": 51})).status_code == 422
    for invalid in [["x" * 49], ["j1"] * 65, [""]]:
        assert (await client.get(path, params={"tracked": invalid})).status_code == 422


async def test_history_pages_are_independent_localized_and_scoped(runtime):
    client, c = runtime
    spec = discover()["system_trigger_lake_hydrate"]
    for _ in range(4):
        await draft(c, spec.name, batch_size=20)
    path = "/api/v1/actions"
    first = (await client.get(path, params={"approval_size": 2, "event_size": 3})).json()
    second = (await client.get(path, params={
        "approval_size": 2, "approval_page": 2, "event_size": 3, "event_page": 2,
    })).json()
    assert first["approval_total"] == first["event_total"] == 4
    assert len(second["items"]) == 2 and len(second["events"]) == 1
    assert len({r["card_id"] for r in first["items"] + second["items"]}) == 4
    assert len({r["id"] for r in first["events"] + second["events"]}) == 4
    assert second["events"][0]["title"] == spec.title
    assert (await client.get(path, headers=OTHER)).json()["event_total"] == 0
    assert (await client.get(path, params={"event_page": 0})).status_code == 422


async def test_concurrent_enqueue_respects_capacity_and_unique_position(runtime):
    from collections import Counter

    client, container = runtime
    results = await asyncio.gather(*(
        client.post(HYDRATE, params={"batch_size": 20}, headers={"X-AP-Submission": f"batch-{i}"})
        for i in range(34)
    ))
    assert Counter(r.status_code for r in results) == {202: 32, 429: 2}
    async with container.db.read_session() as session:
        positions = (await session.scalars(select(OperationJob.submitted_ns))).all()
        assert len(positions) == len(set(positions)) == 32
    # 队列已满后重放获准提交的原回执不额外占位。
    first = next(r for r in results if r.status_code == 202)
    headers = {"X-AP-Submission": first.request.headers["X-AP-Submission"]}
    retry = await client.post(HYDRATE, params={"batch_size": 20}, headers=headers)
    assert retry.status_code == 202 and retry.json() == first.json()


async def test_fifo_cancellation_restart_and_failure(runtime, monkeypatch):
    from app.operations import jobs

    # 同刻提交及系统校时回拨时，取消、恢复和领任务仍须遵循入队顺序。
    clock = iter([110, 110, 100, 100])
    monkeypatch.setattr(jobs, "time", SimpleNamespace(time=lambda: 1700000000, time_ns=clock.__next__))
    client, c = runtime
    ids = [
        (await client.post(HYDRATE, params={"batch_size": size})).json()["job_id"]
        for size in range(20, 24)
    ]
    async with c.db.read_session() as session:
        rows = (await session.execute(
            select(OperationJob.id, OperationJob.submitted_ns).order_by(OperationJob.submitted_ns)
        )).all()
        assert rows == list(zip(ids, range(110, 114), strict=True))
    paths = ["/api/v1/jobs/" + i for i in ids]
    assert (await client.post(paths[1] + "/cancel")).json()["status"] == "cancelled"
    async with c.db.session() as session:
        await session.execute(
            update(OperationJob).where(OperationJob.id == ids[0]).values(status="running")
        )
    worker = Worker(c)
    await worker.recover()
    assert (await client.get(paths[0])).json()["status"] == "unknown"
    assert (await client.get(paths[2])).json()["status"] == "queued"
    c.market_sync.hydrate_lake_batch.side_effect = RuntimeError("secret trace")
    assert await worker.step()
    c.market_sync.hydrate_lake_batch.assert_awaited_once_with(batch_size=22)
    fail = await client.get(paths[2])
    assert fail.json()["status"] == "failed" and "secret" not in fail.text
    async with c.db.session() as session:
        row = await session.get(OperationJob, ids[3])
        row.version += 1
    assert await worker.step()
    assert (await client.get(paths[3])).json()["status"] == "failed"
    assert not await worker.step()
    assert {e["status"] for e in (await client.get("/api/v1/actions")).json()["events"]} == {
        "queued",
        "unknown",
        "cancelled",
        "failed",
    }


async def test_job_revision_receipt_and_repeated_confirmation(runtime):
    client, c = runtime
    path = await draft(c, "system_trigger_lake_hydrate", batch_size=20)
    a = (await client.get(path)).json()
    assert (await client.get(path, headers=OTHER)).status_code == 404
    assert (
        await client.post(path + "/confirm", json={"revision": a["revision"]})
    ).status_code == 403
    b = (
        await client.post(
            path + "/revise", json={"revision": a["revision"], "changes": {"batch_size": 40}}
        )
    ).json()
    payload = {"revision": b["revision"]}
    assert (
        await client.post(path + "/confirm", json=payload, headers={"X-AP-Approval": a["approval"]})
    ).status_code == 403
    results = await asyncio.gather(
        *(
            client.post(path + "/confirm", json=payload, headers={"X-AP-Approval": b["approval"]})
            for _ in range(2)
        )
    )
    assert all(r.status_code == 200 and r.json()["status"] == "committed" for r in results)
    assert results[0].json()["result"] == results[1].json()["result"]
    assert len((await client.get("/api/v1/jobs")).json()["items"]) == 1
    assert not (await client.get("/api/v1/actions")).json()["items"]
    assert await Worker(c).step()
    c.market_sync.hydrate_lake_batch.assert_awaited_once_with(batch_size=40)


async def test_revision_clear_reenter_and_confirm_preserves_types(runtime):
    from app.storage.models import WatchlistItem

    client, c = runtime
    path = await draft(
        c, "watchlist_add_watchlist_item", symbol="600519.SH", group_name="编辑测试",
        note="需清空", alert_above=12.5,
    )
    for change in ({"symbol": "600000.SH"}, {"note": None}):
        assert (await client.post(path + "/revise", json={"revision": 1, "changes": change})).status_code == 422
    response = await client.post(
        path + "/revise", json={"revision": 1, "changes": {"alert_above": None, "note": ""}}
    )
    assert response.status_code == 200
    fields = response.json()["changes"]["fields"]
    assert fields["note"]["after"] == "" and not fields["note"]["nullable"]
    upper = fields["alert_above"]
    assert upper["editable"] and upper["nullable"] and upper["kind"] == "number" and upper["after"] is None
    response = await client.post(path + "/revise", json={"revision": 2, "changes": {"alert_above": 13}})
    assert response.status_code == 200
    confirmed = await client.post(
        path + "/confirm", json={"revision": 3}, headers={"X-AP-Approval": response.json()["approval"]}
    )
    assert confirmed.status_code == 200
    async with c.db.read_session() as session:
        row = await session.scalar(select(WatchlistItem).where(WatchlistItem.group_name == "编辑测试"))
        assert row.note == "" and row.alert_above == 13
        item_id = row.id
    path = await draft(c, "watchlist_alerts", item_id=item_id, alert_above=None)
    fields = (await client.get(path)).json()["changes"]["fields"]
    assert fields["alert_below"]["kind"] == "number" and fields["alert_below"]["nullable"]
    assert fields["alert_above"]["editable"] and fields["alert_above"]["after"] is None


async def test_dynamic_subscription_uses_same_resolved_id_and_preview(runtime):
    client, c = runtime
    catalog = [
        {"strategy_id": "mod_a", "name": "回踩模型", "source": "builtin"},
        {"strategy_id": "mod_b", "name": "二号模型", "source": "builtin"},
    ]
    c.screener_engine = SimpleNamespace(list_strategies=AsyncMock(return_value={"strategies": catalog}))
    api = "/api/v1/watchlist/dynamic-groups"
    op = "watchlist_create_dynamic_watchlist_group"
    created = await client.post(api, json={"strategy_id": "mod_a", "name": "先前分组", "run_immediately": False})
    assert created.status_code == 200, created.text
    group_id = created.json()["group"]["group_id"]
    path = await draft(c, op, strategy_id="回踩模型", name="准备修改", run_immediately=False)
    approval = (await client.get(path)).json()
    fields = approval["changes"]["fields"]
    assert fields["strategy_id"]["after"] == "mod_a" and not fields["strategy_id"]["editable"]
    assert fields["name"]["before"] == "先前分组"
    # 草案创建后同名策略指向另一 ID，不得被编辑预览重定向。
    catalog[0]["name"] = "原目标更名"
    catalog[1]["name"] = "回踩模型"
    revised = await client.post(path + "/revise", json={"revision": 1, "changes": {"name": "新组名"}})
    assert revised.status_code == 200, revised.text
    assert revised.json()["changes"]["fields"]["strategy_id"]["after"] == "mod_a"
    changed = await client.post(api, json={"strategy_id": "mod_a", "name": "外部变更", "run_immediately": False})
    assert changed.status_code == 200
    response = await client.post(
        path + "/confirm", json={"revision": 2}, headers={"X-AP-Approval": revised.json()["approval"]},
    )
    assert response.status_code == 409
    catalog[0]["name"] = "回踩模型"
    for key, status in (("回踩模型", 409), ("无此策略", 404)):
        response = await client.post(api, json={"strategy_id": key, "run_immediately": False})
        assert response.status_code == status, response.text
    group = (await client.get(api)).json()["items"]
    assert len(group) == 1 and group[0]["group_id"] == group_id and group[0]["name"] == "外部变更"
    catalog[:] = [{"strategy_id": "replacement", "name": "mod_a", "source": "builtin"}]
    redirected = await client.post(path + "/revise", json={"revision": 2, "changes": {"name": "不能改绑"}})
    assert redirected.status_code == 409


async def test_dynamic_subscription_one_group_per_strategy_on_simultaneous_creation(runtime):
    from sqlalchemy.exc import IntegrityError

    from app.storage.models import DynamicWatchlistGroup

    client, c = runtime
    catalog = [{"strategy_id": "mod_a", "name": "订阅测试", "source": "builtin"}]
    c.screener_engine = SimpleNamespace(list_strategies=AsyncMock(return_value={"strategies": catalog}))
    api = "/api/v1/watchlist/dynamic-groups"
    calls = await asyncio.gather(*(
        client.post(api, json={"strategy_id": key, "run_immediately": False})
        for key in ("mod_a", "订阅测试", "mod_a", "订阅测试")
    ))
    assert {r.status_code for r in calls} <= {200, 409} and any(r.status_code == 200 for r in calls)
    rows = (await client.get(api)).json()["items"]
    assert len(rows) == 1 and rows[0]["strategy_id"] == "mod_a"
    assert (await client.post(api, json={"strategy_id": "mod_a", "run_immediately": False})).status_code == 200
    with pytest.raises(IntegrityError):
        async with c.db.session() as session:
            session.add(DynamicWatchlistGroup(group_id="dup", strategy_id="mod_a", name="违规重复写"))


async def test_review_preview_preserves_omitted_text_and_clears_only_explicit_text(runtime):
    from app.engines.short_term_journal import ShortTermEngineJournalMixin
    from app.storage.models import DailyReviewSnapshot

    client, c = runtime
    c.short_term_engine = ShortTermEngineJournalMixin()
    c.short_term_engine._db = c.db
    c.short_term_engine._review_write_lock = asyncio.Lock()
    day = "2026-12-31"
    await c.short_term_engine.save_review_note(day, "保留笔记", "清除这段总结")
    path = await draft(c, "short_term_save_daily_review_note", trade_date=day, ai_summary="临时文本")
    revision = await client.post(path + "/revise", json={"revision": 1, "changes": {"ai_summary": ""}})
    assert revision.status_code == 200
    fields = revision.json()["changes"]["fields"]
    assert fields["ai_summary"]["after"] == "" and fields["ai_summary"]["allow_blank"]
    assert "user_note" not in fields
    committed = await client.post(
        path + "/confirm", json={"revision": 2}, headers={"X-AP-Approval": revision.json()["approval"]},
    )
    assert committed.status_code == 200, committed.text
    async with c.db.read_session() as session:
        row = await session.scalar(select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == day))
        assert row.ai_summary == "" and row.user_note == "保留笔记"
    # 数据契约不再允许客户端借 null 暗示不明确的保留或清空。
    refused = await client.put("/api/v1/short-term/review/note", json={"trade_date": day, "ai_summary": None})
    assert refused.status_code == 422


def test_approval_editor_recognizes_nullable_choices_and_restricted_strings():
    from typing import Literal

    from pydantic import BaseModel, Field

    from app.operations.previews import describe_editors

    class Fields(BaseModel):
        status: Literal["open", "closed"] | None = None
        scope: str | None = Field(None, pattern="^(core|lake)$")
        name: str = Field(min_length=1)

    fields = {key: {} for key in Fields.model_fields}
    describe_editors(Fields(name="新名称"), {"fields": fields})
    assert fields["status"]["choices"] == ["open", "closed"]
    assert fields["status"]["nullable"] and fields["status"]["editable"]
    assert not any(f["allow_blank"] for f in fields.values())


@pytest.mark.parametrize("patch", [True, False])
async def test_battle_plan_explicit_null_visible_and_omissions_preserved(runtime, patch):
    from app.engines.short_term_journal import ShortTermEngineJournalMixin
    from app.storage.models import DailyBattlePlanItem

    client, c = runtime
    c.short_term_engine = ShortTermEngineJournalMixin()
    c.short_term_engine._db = c.db
    c.short_term_engine._get_name_industry_maps = AsyncMock(return_value=({}, {}))
    identity = {"symbol": "600519.SH", "trade_date": "2026-12-31"}
    async with c.db.session() as session:
        session.add(DailyBattlePlanItem(
            id=75, **identity, entry_price=100, stop_loss=95, position_pct=20, notes="初稿",
        ))
    op = "short_term_patch_daily_battle_plan" if patch else "short_term_upsert_daily_battle_plan"
    path = await draft(c, op, **({"item_id": 75} if patch else identity), entry_price=None, notes="调整")
    card = (await client.get(path)).json()
    fields = card["changes"]["fields"]
    assert fields["entry_price"]["changed"] and fields["entry_price"]["before"] == 100
    assert fields["entry_price"]["after"] is None and "stop_loss" not in fields
    revised = await client.post(path + "/revise", json={"revision": 1, "changes": {"notes": ""}})
    assert revised.status_code == 200
    result = await client.post(
        path + "/confirm", json={"revision": 2}, headers={"X-AP-Approval": revised.json()["approval"]},
    )
    assert result.status_code == 200
    async with c.db.read_session() as session:
        row = await session.get(DailyBattlePlanItem, 75)
        assert row.entry_price is None and row.notes == "" and row.stop_loss == 95 and row.position_pct == 20


async def test_stale_or_expired_journal_cannot_commit(runtime):
    client, c = runtime
    async with c.db.session() as s:
        s.add(
            TradeJournalEntry(id=1, trade_date="2026-05-12", symbol="600519.SH", reflection="初稿")
        )
    path = await draft(c, "short_term_update_journal_entry", entry_id=1, reflection="新版本")
    card = (await client.get(path)).json()
    assert card["changes"]["fields"]["reflection"]["before"] == "初稿"

    async def confirm():
        return await client.post(
            path + "/confirm",
            headers={"X-AP-Approval": card["approval"]},
            json={"revision": card["revision"]},
        )

    async with c.db.session() as s:
        (await s.get(TradeJournalEntry, 1)).reflection = "人为修改"
    assert (await confirm()).status_code == 409
    async with c.db.session() as s:
        row = await s.get(ActionDraft, card["card_id"])
        assert row.status == "pending"
        row.expires = 0
    assert (await confirm()).status_code == 410
    assert (await client.get("/api/v1/actions")).json()["items"] == []


async def test_failed_nested_command_rolls_back_and_query_cannot_write(runtime):
    client, c = runtime

    async def edit(*args):
        async with c.db.session() as s:
            s.add(SystemSetting(key="rollback", value="pending"))
        raise HTTPException(409, "操作中断")

    async with c.db.session() as s:
        s.add(TradeJournalEntry(id=1, trade_date="2026-05-12"))
    c.short_term_engine = SimpleNamespace(update_journal_entry=edit)
    assert (
        await client.put("/api/v1/short-term/journal/1", json={"reflection": "更正"})
    ).status_code == 409
    token = observing.set(True)
    try:
        with pytest.raises(RuntimeError):
            async with c.db.session() as s:
                await s.execute(update(TradeJournalEntry).values(reflection="禁止写入"))
    finally:
        observing.reset(token)
    async with c.db.read_session() as s:
        assert await s.get(SystemSetting, "rollback") is None
        assert (await s.get(TradeJournalEntry, 1)).reflection == ""
        assert not (await s.scalars(select(OperationJob))).all()
    assert not (await client.get("/api/v1/actions")).json()["events"]


async def test_compute_budget_and_public_tool_visibility(runtime):
    _, c = runtime
    specs = discover()
    for name, args in (
        ("research_run_strategy_portfolio_backtest", {"days": 500}),
        (
            "evolution_create_evolution_proposal",
            {"title": "越过限制", "domain": "test", "allow_large_step": True},
        ),
    ):
        with pytest.raises(HTTPException) as err:
            await specs[name].tool().handler(c, args)
        assert err.value.status_code == 422 and "预算" in err.value.detail
    with pytest.raises(HTTPException):
        specs["short_term_update_journal_entry"].parse({"entry_id": 1, "pnl_pct": float("inf")})
    token = public_only.set(True)
    try:
        catalog = SimpleNamespace(list_definitions=lambda: [s.tool() for s in specs.values()])
        run = RunTools(catalog, "个人", "首页")
        assert run.options and all(t.read_only and t.external for t in run.options.values())
    finally:
        public_only.reset(token)
    filtered = project(
        {"items": [{"name": "demo", "token": "bad", "memo": "bad"}]},
        {"type": "object", "additionalProperties": True},
        columns={"items", "name", "token"},
    )
    assert filtered == {"items": [{"name": "demo"}]}


async def test_registered_views_and_lake_thread_isolation(tmp_path):
    from app.storage.lake import MarketDataLake

    catalog = SimpleNamespace(list_definitions=lambda: [])
    token = current_owner.set("demo")
    try:
        run = RunTools(catalog, "查看审批", "demo", views=["review", "https://example.com"])
        assert (await run.execute("suggest_view", {"view": "review"})).ok
        assert not (await run.execute("suggest_view", {"view": "https://example.com"})).ok
        assert not (await run.execute("suggest_view", {"view": "review", "url": "other"})).ok
    finally:
        current_owner.reset(token)

    lake = MarketDataLake(tmp_path / "verify.duckdb", tmp_path / "pq")
    lake.initialize()
    try:
        guard = observing.set(True)
        try:
            for executor in (lake.run_async, lake.run_read_async):
                with pytest.raises(RuntimeError, match="不能写入数据湖"):
                    await executor(lambda: lake.upsert_capital_flows([]))
        finally:
            observing.reset(guard)
        assert not await lake.run_async(observing.get)
    finally:
        lake.close()


async def test_new_domain_job_and_command_share_generated_contract(runtime, tmp_path, monkeypatch):
    import sys

    from app import domains
    from scripts import generate_operations

    _, c = runtime
    module = tmp_path / "test_operation_business.py"
    module.write_text(
        """
from app.operations import Domain,Input
from app.operations.previews import difference
from app.storage.models import SystemSetting
from pydantic import BaseModel,Field
domain=Domain("trial")
class Adjust(Input):
    level:int=Field(ge=1,le=30)
class Result(BaseModel):
    level:int

async def preview(session,args):
    row=await session.get(SystemSetting,"trial")
    return difference("实验阈值",args,before={"level":int(row.value) if row else None})

@domain.command("set_level","设置实验阈值",preview=preview,invalidates=["levels"])
async def set_level(session,args:Adjust)->Result:
    await session.merge(SystemSetting(key="trial",value=str(args.level)))
    return Result(level=args.level)

@domain.job("recalculate","重算试验统计",invalidates=["levels"],budget=lambda args:args.level<=10)
async def recalculate(ctx,args:Adjust)->Result:
    return Result(level=2*args.level)
""",
        encoding="utf8",
    )
    monkeypatch.setattr(domains, "__path__", [*domains.__path__, str(tmp_path)])
    app = create_app()
    monkeypatch.setattr(generate_operations, "app", app)
    try:
        code = generate_operations.generate()
        specs = discover()
        assert "trial_set_level:" in code and "trial_recalculate:" in code
        catalog = SimpleNamespace(list_definitions=lambda: [s.tool() for s in specs.values()])
        token = current_owner.set("tester")
        try:
            assert "trial_set_level" in RunTools(catalog, "设置实验阈值", "").granted
            assert "trial_recalculate" in RunTools(catalog, "重算试验统计", "").granted
        finally:
            current_owner.reset(token)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Origin": "http://test", "X-AP-Session": USER},
        ) as client:

            async def approve(path):
                preview = (await client.get(path)).json()
                res = await client.post(
                    path + "/confirm",
                    json={"revision": preview["revision"]},
                    headers={"X-AP-Approval": preview["approval"]},
                )
                assert res.status_code == 200
                return res.json()["result"]

            path = await draft(c, "trial_set_level", level=7)
            assert (await approve(path))["level"] == 7
            async with c.db.read_session() as s:
                assert (await s.get(SystemSetting, "trial")).value == "7"
            job_path = await draft(c, "trial_recalculate", level=8)
            revision = (await client.get(job_path)).json()["revision"]
            assert (
                await client.post(
                    job_path + "/revise", json={"revision": revision, "changes": {"level": 20}}
                )
            ).status_code == 422
            ticket = await approve(job_path)
            assert await Worker(c).step()
            assert (await client.get("/api/v1/jobs/" + ticket["job_id"])).json()["result"] == {
                "level": 16
            }
    finally:
        sys.modules.pop("app.domains.test_operation_business", None)

async def test_timestamp_and_primary_reopen(operation_database_url):
    db = DatabaseManager(operation_database_url)
    other = DatabaseManager(operation_database_url)
    try:
        await db.initialize()
        moment = datetime(2026, 12, 31, 13, 45, tzinfo=timezone(timedelta(hours=8)))
        async with db.session() as session:
            stock = await session.get(Security, "600519.SH")
            stock.updated_at = moment
            count = await session.scalar(select(func.count()).select_from(Security))
        if operation_database_url.startswith("postgresql"):
            with pytest.raises(RuntimeError, match="已被其他"):
                await other.initialize()
            assert not other.pool_stats()["initialized"]
        await db.close()
        await other.initialize()
        async with other.read_session() as session:
            stock = await session.get(Security, "600519.SH")
            assert stock.updated_at == moment.astimezone(UTC).replace(tzinfo=None)
            assert await session.scalar(select(func.count()).select_from(Security)) == count
    finally:
        await db.close()
        await other.close()


async def test_slow_market_keeps_watchlist_records(runtime):
    client, container = runtime
    cancelled = asyncio.Event()

    async def slow_quotes(symbols):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    container.data_router = SimpleNamespace(fetch_spot_quotes=slow_quotes)
    # 首屏个人总览给各分项 3 秒，慢报价不能把本地自选变成空分组。
    result = await asyncio.wait_for(client.get("/api/v1/watchlist"), timeout=3.0)
    assert result.status_code == 200 and cancelled.is_set()
    payload = result.json()
    assert payload["quote_source"] == "unavailable"
    assert any(row["symbol"] == "600519.SH" for row in payload["items"])
    assert all(row["quote"] is None for row in payload["items"])
