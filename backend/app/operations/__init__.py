"""业务操作的装配和执行。只有领域显式声明的契约才能发布。"""

import importlib
import inspect
import json
import pkgutil
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, get_type_hints

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from app.domains.fields import LOCAL_ONLY_COLUMNS
from app.tools.base import ChronologicalSeries, ToolDefinition

from .scope import public_only


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_max_length=1024)


def parse_input(model: type[BaseModel], raw: Any) -> BaseModel:
    """内置操作和外部工具共享输入约束，拒绝额外字段及嵌套的非有限数值。"""
    try:
        args = model.model_validate(raw, extra="forbid")
        json.dumps(args.model_dump(mode="python"), allow_nan=False, default=str)
        return args
    except (ValidationError, ValueError, TypeError) as exc:
        raise HTTPException(422, "参数不符合操作契约") from exc


@dataclass(frozen=True)
class OperationSpec:
    name: str
    title: str
    inputs: type[BaseModel]
    output: type[BaseModel]
    handler: Callable[..., Awaitable[Any]]
    preview: Callable[..., Awaitable[dict]] | None = None
    invalidates: tuple[str, ...] = ()
    # external 同时发布原始业务路由。publish_tool 只发布经字段投影的 REST/MCP 工具。
    external: bool = False
    publish_tool: bool = False
    description: str = ""
    version: int = 1
    bound: bool = False
    followup: Callable | None = None
    job: bool = False
    timeout: int = 600
    compute: bool = False
    columns: frozenset[str] = frozenset()
    budget: Callable[[BaseModel], bool] | None = None

    def __post_init__(self):
        if self.compute and (self.external or self.publish_tool):
            raise ValueError("计算操作仅限交互会话")
        if self.job and (self.timeout <= 0 or not self.preview):
            raise ValueError("作业必须声明超时和预览")
        if self.preview and (not self.invalidates or self.compute or self.external or self.publish_tool):
            raise ValueError("变更必须声明刷新范围且禁止作为只读能力发布")
        if self.version < 1 or self.name in {
            "search",
            "invoke",
            "batch",
            "view_result",
            "suggest_view",
        }:
            raise ValueError("非法操作标识或版本")

    def http_metadata(self) -> dict:
        if self.preview:
            effect = "job" if self.job else "command"
        else:
            effect = "compute" if self.compute else "query"
        return {"x-effect": effect, "x-external": self.external}

    def parse(self, raw):
        return parse_input(self.inputs, raw)

    def check_budget(self, args):
        if self.budget and not self.budget(args):
            raise HTTPException(422, "计算超出助手预算，请在页面运行")

    async def observe(self, context, args):
        from .scope import observing

        token = observing.set(True)
        try:
            return await self.execute(context, args)
        finally:
            observing.reset(token)

    async def execute(self, context, args):
        data = await self.handler(context, args)
        return self.output.model_validate(data).model_dump(mode="json", exclude_unset=True)

    def tool(self):
        projection = self.output.model_json_schema()
        signature = self.inputs.model_json_schema()
        published = self.external or self.publish_tool
        public_columns = self.columns - LOCAL_ONLY_COLUMNS
        # 刷新开关只属于页面。目录和执行共用相同约束，即使手写参数也不能绕过。
        omitted = set()
        if published:
            props = signature.get("properties", {})
            omitted = props.keys() & {"force_refresh", "refresh", "persist", "auto_sync"}
            for key in omitted:
                if props[key].get("default") is not False:
                    raise ValueError(f"{self.name} 的 {key} 必须默认关闭")
                del props[key]
        for prop in signature.get("properties", {}).values():
            if prop.pop("assistant_default_only", False):
                prop["enum"] = [prop["default"]]

        async def invoke(container, raw):
            if omitted.intersection(raw):
                raise HTTPException(422, "参数不符合操作契约")
            args = self.parse(raw)
            self.check_budget(args)
            if self.preview:
                from .actions import propose

                return await propose(container.db, self, args)
            data = await self.observe(container, args)
            return project(data, projection, columns=public_columns if public_only.get() else self.columns)

        return ToolDefinition(
            name=self.name,
            label=self.title,
            category=self.name.split("_", 1)[0],
            description=self.title
            + "。"
            + self.description
            + ("。只生成待确认草案" if self.preview else ""),
            input_schema=signature,
            tags=tuple(sorted(set(searchable_fields(projection)) | set(searchable_fields(signature)))),
            version=str(self.version),
            handler=invoke,
            read_only=self.preview is None,
            external=published,
            access_level="propose_mutation"
            if self.preview
            else "sandbox_simulate"
            if self.compute
            else "read_only",
        )


_SENSITIVE = re.compile(
    r"password|secret|token|webhook|api_key|markdown_body|action_url|raw_error|last_error|db_path|log_path|file_path", re.I
)


def searchable_fields(schema):
    """只索引公开结果树中可达的字段名和说明，避免把完整模型塞入提示词。"""
    words, visited = set(), set()

    def walk(node):
        if node.get("private") or node.get("local_only"):
            return
        if "$ref" in node:
            ref = node["$ref"].split("/")[-1]
            if ref not in visited:
                visited.add(ref)
                walk(schema["$defs"][ref])
            return
        for name, child in node.get("properties", {}).items():
            if not child.get("private") and not child.get("local_only") and not _SENSITIVE.search(name):
                words.add(name)
                if child.get("description"):
                    words.add(child["description"])
                walk(child)
        if "items" in node:
            walk(node["items"])
        for child in node.get("patternProperties", {}).values():
            walk(child)
        for child in node.get("anyOf", []) + node.get("oneOf", []):
            walk(child)

    walk(schema)
    return tuple(sorted(words))


def _window(data, chronological, limit):
    # 外部数据客户端需要完整交易日分时和按请求数量返回的 K 线。助手保留原来的上下文预算。
    size = 5000 if public_only.get() else limit
    return data[-size:] if chronological else data[:size]


def selected(data, columns, depth=0, *, chronological=False):
    """开放字典每层都需显式选择列，列表和嵌套深度都有上限。"""
    if depth > 5:
        return None
    if isinstance(data, dict):
        out = {}
        for k, v in data.items():
            if k in columns and not _SENSITIVE.search(k):
                value = selected(v, columns, depth + 1, chronological=chronological)
                if value is not None or (v is None and public_only.get()):
                    out[k] = value
        return out
    if isinstance(data, list):
        if chronological:
            # 技术指标预热期和停牌日可为空。不能跳过空值，否则会错配 K 线和指标日期。
            return ChronologicalSeries(selected(item, columns, depth + 1) for item in _window(data, True, 150))
        return [v for item in _window(data, False, 100) if (v := selected(item, columns, depth + 1)) is not None]
    if type(data) in (float, int, bool) or (isinstance(data, str) and len(data) <= 96):
        return data
    return None


def project(data, schema, root=None, *, columns=frozenset(), chronological=False):
    """只输出声明过的字段。开放字典、未知嵌套项及标记私密的数据不外发。"""
    root = root or schema
    chronological = chronological or schema.get("chronological", False)
    if schema.get("private"):
        return None
    if "$ref" in schema:
        schema = root["$defs"][schema["$ref"].split("/")[-1]]
    if schema.get("private"):
        return None
    if data is None:
        return None
    variants = schema.get("anyOf") or schema.get("oneOf")
    if variants:
        for variant in variants:
            value = project(data, variant, root, columns=columns, chronological=chronological)
            if value is not None:
                return value
        return None
    if isinstance(data, (dict, list)) and schema.get("type") != (
        "object" if isinstance(data, dict) else "array"
    ):
        return None
    if isinstance(data, dict):
        # 仅发布声明了键格式和成员结构的动态映射。自由字典仍须逐列审核。
        if patterns := schema.get("patternProperties"):
            projected = {}
            for key, item in data.items():
                if not isinstance(key, str) or len(key) > 96 or _SENSITIVE.search(key):
                    continue
                if public_only.get() and key.startswith("ext_"):
                    continue
                for pattern, child in patterns.items():
                    if not child.get("private") and re.fullmatch(pattern, key):
                        projected[key] = project(
                            item, child, root, columns=columns, chronological=chronological
                        )
                        break
                if len(projected) >= 100:
                    break
            return projected
        if schema.get("additionalProperties") and not schema.get("properties"):
            return selected(data, columns, chronological=chronological)
        return {
            k: project(data[k], v, root, columns=columns)
            for k, v in schema.get("properties", {}).items()
            if k in data and not v.get("private") and not _SENSITIVE.search(k)
            and not (v.get("local_only") and public_only.get())
        }
    if isinstance(data, list):
        window = _window(data, chronological, 150)
        values = (project(i, schema.get("items", {}), root, columns=columns) for i in window)
        return ChronologicalSeries(values) if chronological else list(values)
    if schema.get("type") in {"integer", "number", "boolean", "string"} or "enum" in schema:
        return data[:1000] if isinstance(data, str) else data
    return None


class Domain:
    def __init__(self, name: str, *, columns=frozenset()):
        self.columns = frozenset(columns)
        self.name = name
        self.specs: list[OperationSpec] = []

    def query(self, key, title, *, external=False, publish_tool=False, description=""):
        return self._operation(
            key, title, external=external, publish_tool=publish_tool, description=description
        )

    def compute(self, key, title, *, budget, description=""):
        if not callable(budget):
            raise TypeError("计算操作需要预算校验函数")
        return self._operation(key, title, compute=True, budget=budget, description=description)

    def job(self, key, title, *, invalidates, timeout=600, version=1, preview=None, budget=None):
        from .previews import job_preview

        return self._operation(
            key,
            title,
            job=True,
            preview=preview or job_preview,
            budget=budget,
            invalidates=tuple(invalidates),
            timeout=timeout,
            version=version,
        )

    def command(self, key, title, *, preview, invalidates, version=1):
        if not preview or not invalidates:
            raise ValueError("命令必须声明预览和刷新范围")
        return self._operation(
            key, title, preview=preview, invalidates=tuple(invalidates), version=version
        )

    def _operation(self, key, title, **kwargs):
        def decorate(fn):
            hints = get_type_hints(fn)
            if not issubclass(hints["args"], Input) or not issubclass(hints["return"], BaseModel):
                raise TypeError("操作必须使用类型化输入输出")
            self.specs.append(
                OperationSpec(
                    f"{self.name}_{key}",
                    title,
                    hints["args"],
                    hints["return"],
                    fn,
                    columns=self.columns,
                    **kwargs,
                )
            )
            return fn

        return decorate


def discover():
    from app import domains

    specs = {}
    for item in pkgutil.iter_modules(domains.__path__, domains.__name__ + "."):
        domain = getattr(importlib.import_module(item.name), "domain", None)
        if not isinstance(domain, Domain):
            continue
        for spec in domain.specs:
            if spec.name in specs or not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", spec.name):
                raise ValueError(f"重复或非法操作名 {spec.name}")
            specs[spec.name] = spec
    from app.api import v1

    for module in pkgutil.iter_modules(v1.__path__, v1.__name__ + "."):
        router = getattr(importlib.import_module(module.name), "router", None)
        if isinstance(router, QueryRouter):
            for spec in router.queries:
                if spec.name in specs:
                    raise ValueError(f"重复操作 {spec.name}")
                specs[spec.name] = spec
    return specs


def bind(router, spec):
    from .jobs import Ticket

    async def endpoint(args: spec.inputs, request: Request):
        from app.container import get_container

        from .actions import submit_http

        container = get_container()
        if spec.preview:
            return await submit_http(request, container, spec, args)
        from .results import capture

        data = await spec.observe(container, args)
        capture(spec, args, data)
        return data

    router.add_api_route(
        "/operations/" + spec.name,
        endpoint,
        methods=["POST"],
        operation_id=spec.name,
        summary=spec.title,
        response_model=Ticket if spec.job else spec.output,
        status_code=202 if spec.job else 200,
        response_model_exclude_unset=True,
        openapi_extra=spec.http_metadata(),
    )


def routes():
    from .actions import router as actions

    router = APIRouter()
    from .jobs import router as jobs

    router.include_router(actions)
    router.include_router(jobs)
    for spec in discover().values():
        if not spec.bound:
            bind(router, spec)
    return router


class QueryRouter(APIRouter):
    """将具有路径参数或多查询参数的业务函数编译为同一个操作和 HTTP 入口。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.queries = []

    def job(self, path, *, invalidates, timeout=600, **options):
        from .previews import job_preview

        return self._write(
            path,
            preview=options.pop("preview", job_preview),
            invalidates=invalidates,
            job=True,
            timeout=timeout,
            **options,
        )

    def command(self, path, *, preview, invalidates, **options):
        return self._write(path, preview=preview, invalidates=invalidates, **options)

    def _write(
        self,
        path,
        *,
        preview,
        invalidates,
        response_model,
        method="POST",
        followup=None,
        budget=None,
        columns=frozenset(),
        job=False,
        timeout=600,
        version=1,
        **options,
    ):
        """HTTP 保留路径和请求体语义。草案、执行器和生成客户端共用展平后的业务参数。"""
        from .actions import submit_http
        from .jobs import Ticket

        def register(fn):
            signature = inspect.signature(fn, eval_str=True)
            fields = {}
            body = None
            for name, param in signature.parameters.items():
                if name == "req":
                    body = param.annotation
                else:
                    fields[name] = (
                        param.annotation,
                        ... if param.default is param.empty else param.default,
                    )
            if body and fields.keys() & body.model_fields.keys():
                raise ValueError(f"{fn.__name__} 路径与请求体字段重名")
            model = create_model(
                fn.__name__.title().replace("_", "") + "Operation", __base__=body or Input, **fields
            )
            prefix = self.prefix.strip("/").replace("-", "_") + "_"
            key = prefix + fn.__name__.removeprefix(prefix)
            title = (inspect.getdoc(fn) or key).split("。")[0]

            async def handle(ctx, args):
                from app.container import operation_context

                kwargs = {k: getattr(args, k) for k in fields}
                if body:
                    kwargs["req"] = body.model_validate(
                        args.model_dump(exclude=set(fields), exclude_unset=True)
                    )
                token = operation_context.set(ctx)
                try:
                    return await fn(**kwargs)
                finally:
                    operation_context.reset(token)

            spec = OperationSpec(
                key,
                title,
                model,
                response_model,
                handle,
                preview=preview,
                invalidates=tuple(invalidates),
                bound=True,
                followup=followup,
                budget=budget,
                columns=frozenset(columns),
                job=job,
                timeout=timeout,
                version=version,
            )
            self.queries.append(spec)

            @wraps(fn)
            async def http(**kwargs):
                from app.container import get_container

                request = kwargs.pop("request")
                if body:
                    kwargs.update(kwargs.pop("req").model_dump(exclude_unset=True))
                return await submit_http(request, get_container(), spec, spec.parse(kwargs))

            http.__signature__ = signature.replace(
                parameters=[
                    *signature.parameters.values(),
                    inspect.Parameter(
                        "request", inspect.Parameter.KEYWORD_ONLY, annotation=Request
                    ),
                ]
            )
            self.add_api_route(
                path,
                http,
                methods=[method],
                operation_id=key,
                status_code=202 if job else 200,
                response_model=Ticket if job else response_model,
                openapi_extra={
                    **spec.http_metadata(),
                    "x-body": bool(body),
                    "x-params": list(fields),
                },
                **options,
            )
            return fn

        return register

    def refreshable(self, path, *, invalidates, publish_tool=False, **options):
        """同一份参数、两种执行上下文。仅显式提交的刷新作业允许持久化。"""

        def register(fn):
            self.query(path, publish_tool=publish_tool, **options)(fn)

            @wraps(fn)
            async def refresh(**kwargs):
                return await fn(**kwargs)

            refresh.__name__ = "refresh_" + fn.__name__.removeprefix("get_")
            refresh.__doc__ = "刷新并保存" + (inspect.getdoc(fn) or path).removeprefix("获取")
            self.job(path + "/refresh", invalidates=invalidates, **options)(refresh)
            return fn

        return register

    def compute(self, path, *, response_model, **options):
        return self.query(path, response_model=response_model, compute=True, **options)

    def query(
        self,
        path,
        *,
        response_model,
        external=False,
        publish_tool=False,
        compute=False,
        columns=frozenset(),
        budget=None,
        **options,
    ):
        def register(fn):
            signature = inspect.signature(fn, eval_str=True)
            fields = {}
            for key, param in signature.parameters.items():
                fields[key] = (
                    param.annotation,
                    ... if param.default is param.empty else param.default,
                )
            model = create_model(
                fn.__name__.title().replace("_", "") + "Input", __base__=Input, **fields
            )
            if compute:
                model = signature.parameters["req"].annotation
            prefix = self.prefix.strip("/").replace("-", "_") + "_"
            key = prefix + fn.__name__.removeprefix("get_").removeprefix(prefix)
            doc = inspect.getdoc(fn) or fn.__name__

            async def handle(ctx, args):
                from app.container import operation_context

                token = operation_context.set(ctx)
                try:
                    if compute:
                        return await fn(args)
                    return await fn(**{k: getattr(args, k) for k in fields})
                finally:
                    operation_context.reset(token)

            spec = OperationSpec(
                key,
                doc.split("。")[0],
                model,
                response_model,
                handle,
                external=external,
                publish_tool=publish_tool,
                bound=True,
                compute=compute,
                columns=frozenset(columns),
                budget=budget,
            )
            self.queries.append(spec)

            @wraps(fn)
            async def http(**kwargs):
                from .results import capture

                args = spec.parse(kwargs["req"] if compute else kwargs)
                data = await spec.observe(None, args)
                capture(spec, args, data)
                return data

            http.__signature__ = signature
            route = self.post if compute else self.get
            route(
                path,
                response_model=response_model,
                operation_id=key,
                openapi_extra=spec.http_metadata(),
                **options,
            )(http)
            return fn

        return register
