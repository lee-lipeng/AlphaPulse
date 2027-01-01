"""短期保存已投影的查询结果。引用只在同一交互会话和相同操作版本内有效。"""

import json
import re
import secrets
import time
from collections import OrderedDict
from contextvars import ContextVar
from typing import NamedTuple

from app.tools.base import ChronologicalSeries

from . import discover, project
from .actions import current_owner


class _Snapshot(NamedTuple):
    owner: str
    expires: float
    name: str
    version: int
    filters: dict
    encoded: str
    window: str


reference = ContextVar("reference", default="")
_cache: OrderedDict[str, _Snapshot] = OrderedDict()


def _snapshot_window(value, limit):
    """时间序列保留最新观测，排行和嵌套分组保持原有顺序。"""
    if isinstance(value, dict):
        return {k: _snapshot_window(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        window = value[-(limit or 30):] if isinstance(value, ChronologicalSeries) else value[:limit]
        return [_snapshot_window(v, limit) for v in window]
    return value


def capture(spec, args, data):
    owner = current_owner.get()
    if not owner or spec.preview:
        return
    payload = project(data, spec.output.model_json_schema(), columns=spec.columns)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    window = ""
    if len(encoded) > 80000:
        # 先缩短时间序列。若大榜单仍超预算，再逐级收紧每个分组，保留顶层总数与口径。
        for limit in (None, 30, 10, 3, 1):
            encoded = json.dumps(_snapshot_window(payload, limit), ensure_ascii=False, separators=(",", ":"))
            if len(encoded) <= 80000:
                window = (
                    f"时间序列最多保留最近 {limit} 项，其他列表最多保留前 {limit} 项，勿按可见行数推算总数"
                    if limit else "时间序列最多保留最近 30 个观测值"
                )
                break
        else:
            return
    key = secrets.token_urlsafe(24)
    _cache[key] = _Snapshot(
        owner,
        time.monotonic() + 300,
        spec.name,
        spec.version,
        project(args.model_dump(mode="json"), spec.inputs.model_json_schema()),
        encoded,
        window,
    )
    while len(_cache) > 128:
        _cache.popitem(last=False)
    reference.set(key)


def _resolve(ref, specs):
    item = _cache.get(ref) if isinstance(ref, str) else None
    if not item or item.owner != current_owner.get() or item.expires <= time.monotonic():
        return None
    spec = specs.get(item.name)
    if not spec or spec.preview or spec.version != item.version:
        return None
    return item, spec


def describe_refs(refs: list) -> dict[str, str]:
    """只用服务端的操作名和短标识区分同屏面板。自由搜索词、备注和结果正文不进入目录。"""
    if not refs or not current_owner.get():
        return {}
    specs = discover()
    labels = {}
    for ref in refs[:8]:
        if not (resolved := _resolve(ref, specs)):
            continue
        item, spec = resolved
        parts = [item.name, spec.title[:50]]
        for key in (
            "symbol", "focus_symbol", "group_id", "series_id", "trade_date",
            "period", "adjust", "start_date", "end_date",
        ):
            value = item.filters.get(key)
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", value):
                parts.append(f"{key}={value}")
        for key in ("exclude_st", "exclude_bse"):
            value = item.filters.get(key)
            if isinstance(value, bool):
                parts.append(f"{key}={str(value).lower()}")
        labels[ref] = " ".join(parts)
    return labels


def lookup(ref):
    # 目录生成后也可能过期或换版，实际读取时再验证一次。
    if not (resolved := _resolve(ref, discover())):
        return None
    item, spec = resolved
    # JSON 反序列化会丢失时间序列标记，必须按相同版本恢复后再做模型预算压缩。
    data = project(json.loads(item.encoded), spec.output.model_json_schema(), columns=spec.columns)
    result = {"operation": item.name, "filters": item.filters}
    if item.window:
        result["series_window"] = item.window
    result["data"] = data
    return result
