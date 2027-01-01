"""仅本人可追踪任务。完成后按原业务输出契约投影，排除请求参数和原始异常。"""

import json

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.operations import Domain, Input, discover, project
from app.operations.actions import current_owner
from app.storage.models import OperationJob
from app.tools.base import serialize_tool_payload_for_llm

domain = Domain("work")


class JobFilter(Input):
    job_id: str | None = Field(default=None, max_length=48)
    limit: int = Field(default=10, ge=1, le=30)


class Job(BaseModel):
    job_id: str
    title: str
    operation: str
    status: str
    created: int
    finished: int | None
    result_excerpt: str | None = None


class Jobs(BaseModel):
    items: list[Job]


@domain.query(
    "jobs", "查看本会话后台任务进度、作业状态和历史。提供 job_id 查看已完成任务的结果摘要"
)
async def jobs(ctx, args: JobFilter) -> Jobs:
    owner = current_owner.get()
    if not owner:
        raise HTTPException(403, "请先登录交互会话")
    stmt = select(OperationJob).where(OperationJob.owner == owner)
    if args.job_id:
        stmt = stmt.where(OperationJob.id == args.job_id)
    else:
        from sqlalchemy.orm import defer

        stmt = stmt.options(defer(OperationJob.result), defer(OperationJob.arguments))
    items = []
    async with ctx.db.read_session() as session:
        for row in await session.scalars(
            stmt.order_by(OperationJob.submitted_ns.desc()).limit(args.limit)
        ):
            excerpt = None
            if args.job_id and row.status == "succeeded":
                spec = discover().get(row.operation)
                if spec and spec.job and spec.version == row.version:
                    data = project(
                        json.loads(row.result),
                        spec.output.model_json_schema(),
                        columns=spec.columns,
                    )
                    # 先按业务契约过滤，再压缩明细并标注省略项，避免在数字或字符串中间截断。
                    excerpt, _ = serialize_tool_payload_for_llm(data, max_chars=1000)
            items.append(
                Job(
                    job_id=row.id,
                    title=row.title,
                    operation=row.operation,
                    status=row.status,
                    created=row.created,
                    finished=row.finished,
                    result_excerpt=excerpt,
                )
            )
    return Jobs(items=items)
