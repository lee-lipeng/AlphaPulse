"""单轮模型能力授权，运行内可检索更多操作，不能越过授权执行。"""

import asyncio
import re
import time
from functools import lru_cache

from app.tools.base import ToolExecutionResult

_CONTROL = {
    "search": ("按中文用途检索可用操作及输入签名", {"query": {"type": "string"}}),
    "invoke": (
        "执行检索到的操作。变更仅创建草案",
        {
            "name": {"type": "string"},
            "arguments": {"type": "object"},
        },
    ),
    "batch": (
        "并行查询最多四个已发现的只读操作",
        {
            "calls": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
                    "required": ["name", "arguments"],
                    "additionalProperties": False,
                },
                "maxItems": 4,
                "minItems": 1,
            }
        },
    ),
}


def terms(value):
    """中文以相邻两字、三字检索，英文保留完整单词和字段名片段。"""
    text = value.lower()
    words = set(re.findall(r"[a-z0-9]+", text))
    words.update(re.findall(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", text))
    for part in re.findall(r"[\u4e00-\u9fff]+", text):
        for size in (2, 3):
            words.update(part[i : i + size] for i in range(len(part) - size + 1))
    return words


@lru_cache(maxsize=512)
def index_terms(text, tags):
    """只缓存业务元数据，用户输入不进共享缓存。"""
    return terms(text), terms(" ".join(tags))


class RunTools:
    def __init__(self, registry, query, page, *, enabled=True, refs=(), views=()):
        from .actions import current_owner
        from .results import describe_refs
        from .scope import public_only

        self.refs = (
            describe_refs(refs) if enabled and not public_only.get() and isinstance(refs, list) else {}
        )
        self.views = (
            {
                key
                for key in list(views)[:40]
                if isinstance(key, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", key)
            }
            if enabled and current_owner.get() and isinstance(views, list)
            else set()
        )
        self.registry = registry
        self.page = page
        self.enabled = enabled
        self.options = {}
        self.granted: set[str] = set()
        self.granted = {t.name for t in self.rank(query)[:9]}
        self.remaining = 16
        self.deadline = time.monotonic() + 180

    def refresh_options(self):
        """热停用或替换同名插件后，旧的授权和旧结果均不再适用。"""
        from .actions import current_owner
        from .scope import public_only

        options = (
            {
                t.name: t
                for t in self.registry.list_definitions()
                if t.eligible
                and (t.data_readable or (not t.read_only and current_owner.get()))
                and (not getattr(t, "private_context", False) or current_owner.get())
                and (not public_only.get() or t.mcp_readable)
            }
            if self.enabled
            else {}
        )
        self.granted = {n for n in self.granted if n in options and options[n] is self.options.get(n)}
        self.options = options

    def rank(self, query):
        self.refresh_options()
        words = terms(query)

        def score(t):
            text = (t.name + " " + t.description).lower()
            description, fields = index_terms(text, tuple(t.tags))
            return (
                query.lower() == t.name,
                len(words & description) * 2
                + len(words & fields)
                + (self.page == t.category)
                + (query.lower() in text),
                t.read_only,
            )

        return sorted(self.options.values(), key=score, reverse=True)

    def schemas(self):
        self.refresh_options()
        refs = (
            [
                {
                    "type": "function",
                    "function": {
                        "name": "view_result",
                        "description": "按目录选择当前页面的已授权快照，失效时请用户刷新。\n"
                        + "\n".join(f"{ref} = {label}" for ref, label in self.refs.items()),
                        "parameters": {
                            "type": "object",
                            "properties": {"ref": {"type": "string", "enum": list(self.refs)}},
                            "required": ["ref"],
                            "additionalProperties": False,
                        },
                    },
                }
            ]
            if self.refs
            else []
        )
        if self.views:
            refs.append(
                {
                    "type": "function",
                    "function": {
                        "name": "suggest_view",
                        "description": "建议前往登记的业务页面，由用户点击进入。资金、删除、外发、审批与系统管理需在相应页面手工处理。",
                        "parameters": {
                            "type": "object",
                            "properties": {"view": {"type": "string", "enum": sorted(self.views)}},
                            "required": ["view"],
                            "additionalProperties": False,
                        },
                    },
                }
            )
        return (
            refs
            + [self.options[n].to_openai_tool() for n in sorted(self.granted)]
            + [
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": title,
                        "parameters": {
                            "type": "object",
                            "properties": props,
                            "required": list(props),
                            "additionalProperties": False,
                        },
                    },
                }
                for name, (title, props) in _CONTROL.items()
            ]
        )

    def targets(self, name, arguments):
        """按实际业务操作限次，避免不同操作共用 invoke 的计数器。检索仅占总调用次数。"""
        if not isinstance(arguments, dict):
            return (name,)
        if name == "search":
            return ()
        if name == "view_result":
            ref = arguments.get("ref")
            if isinstance(ref, str) and ref in self.refs:
                # 每个获授权面板单独限次，仍受本轮总调用预算约束。
                return (f"view_result:{ref}",)
        if name == "batch":
            calls = arguments.get("calls")
            if isinstance(calls, list) and 1 <= len(calls) <= 4:
                return tuple(
                    call["name"] for call in calls
                    if isinstance(call, dict) and isinstance(call.get("name"), str)
                )
        if name == "invoke" and isinstance(arguments.get("name"), str):
            return (arguments["name"],)
        return (name,)

    async def execute(self, name, arguments):
        def reply(data=None, error=""):
            return ToolExecutionResult(
                tool=name,
                label=name,
                ok=not error,
                data=data or {},
                duration_ms=0,
                error=error,
                arguments=arguments,
            )

        if not isinstance(arguments, dict) or time.monotonic() >= self.deadline:
            return reply(error="参数错误或运行已过期")
        if name in _CONTROL and set(arguments) != set(_CONTROL[name][1]):
            return reply(error="参数不符合调用签名")
        if name == "suggest_view":
            view = arguments.get("view")
            if set(arguments) != {"view"} or not isinstance(view, str) or view not in self.views:
                return reply(error="请使用客户端登记的视图")
            return reply({"view": view, "expires": int(time.time()) + 300})
        if name == "view_result":
            from .results import lookup

            ref = arguments.get("ref")
            if set(arguments) != {"ref"} or not isinstance(ref, str) or ref not in self.refs:
                return reply(error="请使用当前页面授权的引用")
            if self.remaining < 1:
                return reply(error="调用预算超限")
            self.remaining -= 1
            result = lookup(ref)
            return reply(result) if result else reply(error="引用已失效，请刷新当前页面")
        if name == "search":
            query = arguments["query"]
            if not isinstance(query, str) or not query.strip() or len(query) > 120:
                return reply(error="请提供简短查询")
            items = self.rank(query)[:6]
            self.granted.update(t.name for t in items)
            return reply({"items": [t.to_openai_tool()["function"] for t in items]})
        calls = (
            arguments["calls"]
            if name == "batch"
            else [arguments if name == "invoke" else {"name": name, "arguments": arguments}]
        )
        if not isinstance(calls, list) or not 1 <= len(calls) <= min(4, self.remaining):
            return reply(error="批次或调用预算超限")
        self.refresh_options()
        pending = []
        for call in calls:
            if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
                return reply(error="调用格式错误")
            key, args = call["name"], call["arguments"]
            if not isinstance(key, str) or key not in self.granted or not isinstance(args, dict):
                return reply(error="请先检索获授权的操作")
            op = self.options[key]
            if name == "batch" and op.access_level != "read_only":
                return reply(error="操作已失效或不允许批量执行")
            if args.get("refresh") or args.get("force_refresh"):
                return reply(error="助手不允许强制刷新")
            pending.append((op, args))
        self.remaining -= len(pending)
        results = await asyncio.gather(*(
            self.registry.execute(op.name, args, expected=op) for op, args in pending
        ))
        if name != "batch":
            return results[0]

        succeeded = sum(r.ok for r in results)
        failed = len(results) - succeeded
        summary = f"批量查询成功 {succeeded} 项，失败 {failed} 项"
        errors = "；".join(f"{r.tool} {r.error}" for r in results if not r.ok)
        result = reply(
            {"results": [r.to_public_dict() for r in results], "succeeded": succeeded, "failed": failed},
            error="" if succeeded else f"{summary}。{errors}",
        )
        result.summary = summary
        result.duration_ms = max(r.duration_ms for r in results)
        return result
