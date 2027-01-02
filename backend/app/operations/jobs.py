"""单主服务持久队列。排队可恢复，已启动的任务绝不自动重放。"""

import asyncio
import json
import secrets
import time
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from loguru import logger
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import defer

from app.storage.models import OperationEvent, OperationJob

from . import discover
from .actions import db, dump, interactive_owner
from .scope import assistant_job

router = APIRouter(prefix="/jobs")
JobId = Annotated[str, StringConstraints(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_-]+$")]


class Ticket(BaseModel):
    job_id: str
    operation: str
    title: str
    status: str
    created: int
    started: int | None
    finished: int | None
    error: str
    invalidates: list[str]


def event(session, owner, spec, ref, transition):
    session.add(
        OperationEvent(
            owner=owner,
            operation=spec.name,
            ref=ref,
            transition=transition,
            invalidates=dump(spec.invalidates),
            created=int(time.time()),
        )
    )


def ticket(row, specs, *, details=False):
    spec = specs.get(row.operation)
    data = Ticket(
        job_id=row.id,
        operation=row.operation,
        title=spec.title if spec else row.title,
        status=row.status,
        created=row.created,
        started=row.started,
        finished=row.finished,
        error=row.error,
        invalidates=list(spec.invalidates) if spec else [],
    ).model_dump()
    if details and row.status == "succeeded":
        data["result"] = json.loads(row.result)
    return data


async def enqueue(session, owner, spec, args, submission):
    if not owner or not submission or len(submission) > 96:
        raise HTTPException(422, "无效任务提交标识")
    encoded = dump(args.model_dump(mode="json", exclude_unset=True))
    if len(encoded) > 64000:
        raise HTTPException(413, "任务参数过大")
    # 同一业务库内串行分配队列位置，避免并发提交同时通过容量检查。
    # SQLite 的延迟事务直到首次 DML 才获得写锁，零行更新不会更改业务数据。
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(text("UPDATE ap_instance SET epoch=epoch WHERE 0"))
    else:
        await session.execute(text("SELECT epoch FROM ap_instance WHERE product='AlphaPulse' FOR UPDATE"))
    previous = await session.scalar(
        select(OperationJob).where(
            OperationJob.owner == owner, OperationJob.submission == submission
        )
    )
    if previous:
        if (
            previous.operation != spec.name
            or previous.arguments != encoded
            or previous.version != spec.version
        ):
            raise HTTPException(409, "同一提交标识不能用于不同参数")
        return ticket(previous, {spec.name: spec})
    count = await session.scalar(
        select(func.count())
        .select_from(OperationJob)
        .where(OperationJob.status.in_(("queued", "running")))
    )
    if count >= 32:
        raise HTTPException(429, "后台队列已满，请稍后提交")
    # Windows 时钟粒度可能使多笔提交同刻，系统校时也可能回拨，随机 ID 不能用于排序。
    last = await session.scalar(select(func.max(OperationJob.submitted_ns)))
    job = OperationJob(
        id=secrets.token_urlsafe(20),
        owner=owner,
        submission=submission,
        submitted_ns=max(time.time_ns(), (last or 0) + 1),
        evidence=(await spec.preview(session, args))["fingerprint"],
        operation=spec.name,
        title=spec.title[:256],
        version=spec.version,
        arguments=encoded,
        created=int(time.time()),
        status="queued",
        error="",
    )
    session.add(job)
    await session.flush()
    event(session, owner, spec, job.id, "queued")
    return ticket(job, {spec.name: spec})


class Worker:
    def __init__(self, container):
        self.container = container
        self.db = container.db
        self.task = None

    async def recover(self):
        async with self.db.session() as session:
            interrupted = (
                await session.scalars(
                    select(OperationJob).where(OperationJob.status == "running").with_for_update()
                )
            ).all()
            if not interrupted:
                return
            specs = discover()
            for row in interrupted:
                if row.operation in specs:
                    event(session, row.owner, specs[row.operation], row.id, "unknown")
            await session.execute(
                update(OperationJob)
                .where(OperationJob.status == "running")
                .values(
                    status="unknown",
                    finished=int(time.time()),
                    error="主服务中断，结果待核实，请勿重复提交",
                )
            )

    async def start(self):
        await self.recover()
        self.task = asyncio.create_task(self.loop(), name="operation-queue")

    async def stop(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
            await self.recover()

    async def loop(self):
        while True:
            try:
                if await self.step():
                    continue
            except Exception:
                logger.exception("后台队列轮询异常")
                # 唯一消费协程已退出本轮执行，持久化结果失败时不能继续显示为运行中。
                try:
                    await self.recover()
                except Exception:
                    logger.exception("后台队列状态核对失败")
            await asyncio.sleep(0.8)

    async def step(self):
        async with self.db.session() as session:
            ident = await session.scalar(
                select(OperationJob.id)
                .where(OperationJob.status == "queued")
                .order_by(OperationJob.submitted_ns, OperationJob.id)
                .limit(1)
            )
            if not ident:
                return False
            claim = await session.execute(
                update(OperationJob)
                .where(OperationJob.id == ident, OperationJob.status == "queued")
                .values(status="running", started=int(time.time()))
            )
            if not claim.rowcount:
                return False
            row = await session.get(OperationJob, ident)
        spec = discover().get(row.operation)
        status, error, encoded = "failed", "操作已变更，需重新提交", ""
        if spec and spec.job and spec.version == row.version:
            try:
                args = spec.parse(json.loads(row.arguments))
                if not row.submission.startswith("ui-"):
                    spec.check_budget(args)
                async with self.db.read_session() as session:
                    if (await spec.preview(session, args))["fingerprint"] != row.evidence:
                        raise HTTPException(409, "任务目标已变更，请核对后重新提交")
                async with asyncio.timeout(spec.timeout):
                    token = assistant_job.set(not row.submission.startswith("ui-"))
                    try:
                        result = await spec.execute(self.container, args)
                    finally:
                        assistant_job.reset(token)
                    encoded = dump(result)
                    if len(encoded) > 8_000_000:
                        raise ValueError("后台结果过大")
                status, error = "succeeded", ""
            except (TimeoutError, asyncio.CancelledError) as exc:
                status, error = "unknown", "运行中断或超时，结果待核实"
                if isinstance(exc, asyncio.CancelledError):
                    raise
            except Exception as exc:
                logger.warning("任务 {} 失败 ({})", ident, type(exc).__name__)
                status, error = "failed", "执行未完成，请核对业务结果和数据源"
                if (
                    isinstance(exc, HTTPException)
                    and exc.status_code < 500
                    and isinstance(exc.detail, str)
                ):
                    error = exc.detail[:200]
        async with self.db.session() as session:
            updated = await session.execute(
                update(OperationJob)
                .where(OperationJob.id == ident, OperationJob.status == "running")
                .values(
                    status=status,
                    finished=int(time.time()),
                    error=error,
                    result=encoded if status == "succeeded" else "",
                )
            )
            if updated.rowcount and spec:
                event(session, row.owner, spec, ident, status)
        return True


@router.get("")
async def list_jobs(
    request: Request,
    tracked: Annotated[list[JobId] | None, Query(max_length=64)] = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int | None, Query(ge=1, le=50)] = None,
):
    owner = interactive_owner(request)
    newest = (OperationJob.submitted_ns.desc(), OperationJob.id.desc())
    size = page_size or 50
    owned = OperationJob.owner == owner
    page_ids = select(OperationJob.id).where(owned).order_by(*newest).offset((page - 1) * size).limit(size)
    on_page = OperationJob.id.in_(page_ids)
    # 翻页不应中断长任务或重载前回执的核对。列表仅取摘要，不读取参数和大结果。
    include = [on_page, OperationJob.status.in_(("queued", "running"))]
    if tracked:
        include.append(OperationJob.id.in_(tracked))
    async with db().read_session() as session:
        rows = (
            await session.execute(
                select(OperationJob, on_page)
                .options(defer(OperationJob.result), defer(OperationJob.arguments))
                .where(owned, or_(*include))
                .order_by(*newest)
            )
        ).all()
        specs = discover() if rows else {}
        if page_size is None:
            # 保留未指定分页的旧客户端合并回执行为。
            return {"items": [ticket(row, specs) for row, _ in rows]}
        return {
            "total": await session.scalar(select(func.count(OperationJob.id)).where(owned)),
            "items": [ticket(row, specs) for row, visible in rows if visible],
            "tracking": [ticket(row, specs) for row, visible in rows if not visible],
        }


@router.get("/{ident}")
async def read_job(ident: str, request: Request):
    owner = interactive_owner(request)
    async with db().read_session() as session:
        row = await session.get(OperationJob, ident)
        if not row or row.owner != owner:
            raise HTTPException(404, "任务不存在")
        return ticket(row, discover(), details=True)


@router.post("/{ident}/cancel")
async def cancel_job(ident: str, request: Request):
    owner = interactive_owner(request)
    async with db().session() as session:
        result = await session.execute(
            update(OperationJob)
            .where(
                OperationJob.owner == owner,
                OperationJob.id == ident,
                OperationJob.status == "queued",
            )
            .values(status="cancelled", finished=int(time.time()))
        )
        row = await session.get(OperationJob, ident)
        if not row or row.owner != owner:
            raise HTTPException(404, "任务不存在")
        if row.status != "cancelled":
            raise HTTPException(409, "任务已启动或已结束，不能取消")
        specs = discover()
        if result.rowcount and row.operation in specs:
            event(session, owner, specs[row.operation], ident, "cancelled")
        return ticket(row, specs)
