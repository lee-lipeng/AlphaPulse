"""对话只能提议。确认从服务端读取参数，校验目标与版本后在同一事务内提交。"""

import hashlib
import hmac
import json
import secrets
import time
from contextvars import ContextVar
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.core.net_guard import check_ui_key
from app.storage.models import ActionDraft, OperationEvent

from . import Input, discover
from .previews import describe_editors

router = APIRouter(prefix="/actions")
current_owner = ContextVar("current_owner", default="")


def interactive_owner(request: Request) -> str:
    settings = get_settings()
    origin = request.headers.get("origin", "")
    client = request.headers.get("x-ap-session", "")
    if len(client) < 32 or len(client) > 128:
        raise HTTPException(403, "缺少页面会话")
    local = request.client and request.client.host in {"127.0.0.1", "::1"}
    if (
        origin
        and origin not in settings.cors_origins
        and origin != str(request.base_url).rstrip("/")
    ):
        raise HTTPException(403, "页面来源不受信任")
    if settings.ui_key or settings.external_api_key or not local:
        if not check_ui_key(settings.ui_key, settings.external_api_key, request.headers.get("x-ap-ui-key")):
            raise HTTPException(403, "请设置独立的 ALPHAPULSE_UI_KEY 并在页面输入交互密钥")
    elif not origin and request.headers.get("sec-fetch-site") != "same-origin":
        raise HTTPException(403, "请在本机应用中操作")
    return hashlib.sha256(client.encode()).hexdigest()


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


_approval_key = secrets.token_bytes(32)


def proof(owner, ident, revision):
    return hmac.digest(_approval_key, dump([owner, ident, revision]).encode(), "sha256").hex()


def card(row):
    return {
        "card_id": row.id,
        "revision": row.revision,
        "status": row.status,
        "expires": row.expires,
        **json.loads(row.preview),
        "result": json.loads(row.result) if row.result else None,
    }


async def prepare(session, spec, args):
    preview = await spec.preview(session, args)
    describe_editors(args, preview)
    if len(dump(preview)) > 64000:
        raise HTTPException(413, "预览内容过大，请缩小范围")
    return dump(
        {
            "title": spec.title,
            "operation": spec.name,
            "version": spec.version,
            "invalidates": spec.invalidates,
            "changes": preview,
        }
    )


async def propose(db, spec, args):
    owner = current_owner.get()
    if not owner:
        raise HTTPException(403, "仅交互会话可以创建草案")
    async with db.session() as session:
        # 业务预览可将名称解析为稳定的目标标识。草案必须保存解析后的入参。
        preview = await prepare(session, spec, args)
        row = ActionDraft(
            id=secrets.token_urlsafe(24),
            owner=owner,
            operation=spec.name,
            expires=int(time.time()) + 600,
            arguments=dump(args.model_dump(mode="json", exclude_unset=True)),
            preview=preview,
        )
        session.add(row)
        await session.flush()
        from .jobs import event

        event(session, owner, spec, row.id, "pending")
        return {"action_card": card(row)}


class Decision(Input):
    revision: int


class Revision(Decision):
    changes: dict[str, Any]


async def commit_operation(session, database, owner, spec, args, ref, container=None):
    from .jobs import enqueue, event
    from .scope import unit_of_work

    submission = ref if container is not None else "ai-" + ref
    if spec.job:
        return await enqueue(session, owner, spec, args, submission)
    token = unit_of_work.set((database, session))
    try:
        result = await spec.execute(container if spec.bound else session, args)
        await session.flush()
        if spec.followup and (next_job := spec.followup(args, result)):
            name, raw = next_job
            target = discover()[name]
            if not target.job:
                raise RuntimeError("后续操作必须是后台任务")
            result["pending_job"] = await enqueue(
                session, owner, target, target.parse(raw), submission
            )
        event(session, owner, spec, ref, "committed")
        return result
    finally:
        unit_of_work.reset(token)


async def submit_http(request, container, spec, args):
    from sqlalchemy.exc import IntegrityError

    owner = interactive_owner(request)
    ref = "ui-" + secrets.token_urlsafe(18)
    if spec.job:
        ref = "ui-" + (request.headers.get("X-AP-Submission") or secrets.token_urlsafe(18))
    try:
        async with container.db.session() as session:
            await prepare(session, spec, args)
            return await commit_operation(session, container.db, owner, spec, args, ref, container)
    except IntegrityError as exc:
        if spec.job:
            from .jobs import enqueue

            async with container.db.session() as session:
                return await enqueue(session, owner, spec, args, ref)
        raise HTTPException(409, "目标已变更，请刷新") from exc


async def decide(db, owner, ident, choice="", decision=None):
    async with db.session() as session:
        if choice:
            # 条件写抢占本次审批，SQLite 和 PostgreSQL 均由同事务串行化重复提交。
            claim = await session.execute(
                update(ActionDraft)
                .where(
                    ActionDraft.id == ident,
                    ActionDraft.owner == owner,
                    ActionDraft.revision == decision.revision,
                    ActionDraft.status == "pending",
                )
                .values(status="processing")
            )
        row = await session.get(ActionDraft, ident)
        if not row or row.owner != owner:
            raise HTTPException(404, "草案不存在")
        if not choice:
            return card(row)
        if not claim.rowcount:
            if (
                row.revision == decision.revision
                and row.status == "committed"
                and choice == "confirm"
            ):
                return card(row)
            raise HTTPException(409, "草案已变更或已处理")
        if time.time() >= row.expires:
            raise HTTPException(410, "草案已过期，请重新提议")
        spec = discover().get(row.operation)
        if not spec or not spec.preview:
            raise HTTPException(409, "操作已下线")
        raw = json.loads(row.arguments)
        if json.loads(row.preview)["version"] != spec.version:
            raise HTTPException(409, "操作已升级，请重新提议")
        if choice == "reject":
            row.status = "rejected"
        elif choice == "revise":
            fields = json.loads(row.preview)["changes"]["fields"]
            if not decision.changes or not decision.changes.keys() <= {
                k for k, v in fields.items() if v.get("editable", False)
            }:
                raise HTTPException(422, "只允许修改预览中的字段")
            args = spec.parse(raw | decision.changes)
            spec.check_budget(args)
            row.preview = await prepare(session, spec, args)
            revised = args.model_dump(mode="json", exclude_unset=True)
            # 即使原目标已删除，又出现名称恰好等于其 ID 的对象，也不能借修改备注改绑。
            if any(revised.get(k) != value for k, value in raw.items() if k not in decision.changes):
                raise HTTPException(409, "原审批目标已变化，请重新提议")
            row.arguments = dump(revised)
            row.revision += 1
            row.status = "pending"
        elif choice == "confirm":
            args = spec.parse(raw)
            spec.check_budget(args)
            if await prepare(session, spec, args) != row.preview:
                raise HTTPException(409, "目标或业务规则已变化，请重新预览")
            row.result = dump(await commit_operation(session, db, owner, spec, args, ident))
            row.status = "committed"
        else:
            raise HTTPException(400, "无效操作")
        from .jobs import event

        if choice != "confirm" or spec.job:
            event(session, owner, spec, ident, row.status if choice != "revise" else "revised")
        return card(row)


def db():
    from app.container import get_container

    return get_container().db


@router.get("")
async def recent(
    request: Request,
    approval_page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    approval_size: Annotated[int, Query(ge=1, le=50)] = 50,
    event_page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    event_size: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """待审批与操作记录独立翻页，计数和数据使用相同的会话及有效期条件。"""
    owner = interactive_owner(request)
    pending = (
        ActionDraft.owner == owner,
        ActionDraft.status == "pending",
        ActionDraft.expires > time.time(),
    )
    own_events = OperationEvent.owner == owner
    async with db().read_session() as session:
        approval_total = await session.scalar(select(func.count(ActionDraft.id)).where(*pending))
        event_total = await session.scalar(select(func.count(OperationEvent.id)).where(own_events))
        rows = (
            await session.scalars(
                select(ActionDraft)
                .where(*pending)
                .order_by(ActionDraft.updated_at.desc(), ActionDraft.id.desc())
                .offset((approval_page - 1) * approval_size)
                .limit(approval_size)
            )
        ).all()
        events = (
            await session.scalars(
                select(OperationEvent)
                .where(own_events)
                .order_by(OperationEvent.id.desc())
                .offset((event_page - 1) * event_size)
                .limit(event_size)
            )
        ).all()
        specs = discover() if events else {}
        return {
            "approval_total": approval_total,
            "event_total": event_total,
            "items": [card(row) for row in rows],
            "events": [
                {
                    "id": e.id,
                    "operation": e.operation,
                    "title": specs[e.operation].title if e.operation in specs else None,
                    "ref": e.ref,
                    "status": e.transition,
                    "created": e.created,
                    "invalidates": json.loads(e.invalidates),
                }
                for e in events
            ],
        }


@router.get("/{ident}")
async def status(ident: str, request: Request):
    owner = interactive_owner(request)
    data = await decide(db(), owner, ident)
    return {**data, "approval": proof(owner, ident, data["revision"])}


@router.post("/{ident}/revise")
async def revise(ident: str, request: Request, body: Revision):
    owner = interactive_owner(request)
    data = await decide(db(), owner, ident, "revise", body)
    return {**data, "approval": proof(owner, ident, data["revision"])}


@router.post("/{ident}/confirm")
async def confirm(ident: str, request: Request, body: Decision):
    owner = interactive_owner(request)
    if not secrets.compare_digest(
        request.headers.get("X-AP-Approval", ""), proof(owner, ident, body.revision)
    ):
        raise HTTPException(403, "请重新读取当前版本的差异再确认")
    return await decide(db(), owner, ident, "confirm", body)


@router.post("/{ident}/reject")
async def reject(ident: str, request: Request, body: Decision):
    return await decide(db(), interactive_owner(request), ident, "reject", body)
