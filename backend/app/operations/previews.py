"""从业务输入类型构造可审核的参数快照。只允许编辑已展示的标量。"""

import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import inspect

# 普通命令、后台作业和策略预览共用未标注描述的参数名，业务专用标签优先。
FIELD_LABELS = {
    "scope": "执行范围",
    "universe_scope": "股票池范围",
    "universe_limit": "股票池上限",
    "exclude_st": "排除 ST 股票",
    "exclude_bse": "排除北交所股票",
    "max_items": "最多保留数量",
    "refresh_interval_sec": "刷新间隔（秒）",
    "run_immediately": "立即执行",
    "group_id": "分组编号",
    "group_name": "分组名称",
    "mistake_tag": "失误标签",
    "pnl_pct": "盈亏比例（%）",
    "strategy_id": "选股策略",
    "custom_dsl": "自定义规则",
    "custom_name": "自定义名称",
    "domain": "策略领域",
    "regime": "市场环境",
    "patch": "参数调整",
    "allow_large_step": "允许大幅调整",
    "symbols": "证券列表",
    "trade_date": "交易日",
    "batch_size": "每批数量",
    "days": "天数",
    "hydrate_history_days": "补齐历史天数",
    "limit": "数量上限",
    "top_n": "前几名",
    "period": "周期",
    "action": "操作",
    "entry_id": "记录编号",
    "item_id": "项目编号",
    "signal_id": "信号编号",
    "alert_above": "价格上限",
    "alert_below": "价格下限",
    "blacklist_days": "屏蔽天数",
    "auction_min_amount_wan": "最低竞价成交额（万元）",
    "auction_open_min_pct": "最低开盘涨幅（%）",
    "auction_open_max_pct": "最高开盘涨幅（%）",
    "min_amount_yi": "最低成交额（亿元）",
    "title": "标题",
    "diagnosis_md": "诊断内容",
    "entry_pattern": "入场形态",
    "entry_trigger": "入场条件",
    "exit_indicator_rule": "离场指标",
    "invalidation_rule": "失效条件",
    "market_stage": "市场阶段",
    "risk_level": "风险等级",
    "sort_order": "排序",
    "factors": "因子列表",
    "folds": "滚动折数",
    "hold_days_values": "候选持有天数",
    "initial_capital": "初始资金",
    "lookback_years": "回看年数",
    "max_hold_days": "最长持有天数",
    "max_positions": "持仓数量上限",
    "preset_name": "预设名称",
    "slippage_bps": "滑点（基点）",
    "standardize": "标准化方式",
    "stop_loss_pct": "止损比例（%）",
    "stop_loss_values": "候选止损比例",
    "trailing_drawdown_pct": "移动止盈回撤（%）",
    "trailing_trigger_pct": "移动止盈触发涨幅（%）",
    "use_macro_vix_gate": "启用宏观波动率过滤",
    "use_market_gate": "启用大盘过滤",
}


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
            "label": (labels or {}).get(key)
            or (info.description if info else None)
            or FIELD_LABELS.get(key, key),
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
