"""从业务输入类型构造可审核的参数快照。只允许编辑已展示的标量。"""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import inspect


def snapshot(row):
    if row is None:
        return {}
    return {col.key: getattr(row, col.key) for col in inspect(row).mapper.column_attrs}


def describe_editors(args, preview):
    """以输入契约校验所有预览（含自定义预览）的编辑权，清空可选数值后仍保留数值编辑器。"""
    properties = type(args).model_json_schema().get("properties", {})
    for key, field in preview["fields"].items():
        schema = properties.get(key, {})
        choices = schema.get("anyOf") or schema.get("oneOf") or [schema]
        types = {variant.get("type") for variant in choices}
        field["nullable"] = "null" in types
        types.discard("null")
        numeric = bool(types) and types <= {"number", "integer"}
        field["kind"] = "number" if numeric else "text"
        # 枚举沿用契约的候选值。只有可接受空串的纯文本才允许通过空白表示删除内容。
        if types == {"string"}:
            variants = [v for v in choices if v.get("type") == "string"]
            if len(variants) == 1 and variants[0].get("enum"):
                field["choices"] = variants[0]["enum"]
            field["allow_blank"] = any(
                not (v.get("enum") or v.get("const") or v.get("minLength") or v.get("pattern"))
                for v in variants
            )
        field["editable"] = bool(
            field.get("editable", True)
            and (numeric or types == {"string"})
            and not any("const" in v for v in choices)
            and not schema.get("private")
            and not schema.get("assistant_default_only")
        )


def difference(target, args, *, before=None, values=None, frozen=(), labels=None):
    before = before or {}
    values = args.model_dump(mode="json", exclude_unset=True) if values is None else values
    if not values:
        raise HTTPException(422, "未指定变更内容")
    fields = {}
    for key, after in values.items():
        info = type(args).model_fields.get(key)
        fields[key] = {
            "label": (labels or {}).get(key) or (info.description if info else None) or key,
            "before": before.get(key),
            "after": after,
            "changed": key not in before or before.get(key) != after,
            "editable": key not in frozen,
        }
    # 不把未展示的原始记录或私密列传到客户端。
    evidence = json.dumps(before, sort_keys=True, default=str, ensure_ascii=False)
    return {
        "target": target,
        "fingerprint": hashlib.sha256(evidence.encode()).hexdigest(),
        "fields": fields,
    }


async def job_preview(session, args):
    values = args.model_dump(mode="json")
    if not values:
        values = {"scope": "按系统默认范围执行"}
    return difference("提交后台任务", args, values=values)
