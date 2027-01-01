"""AlphaPulse 全量内置数据工具集注册（覆盖全部 14 个工作台页面、个股/行情/连板/消息/持仓/复盘与远端扶摇 MCP 桥接）。

所有工具注册至 `AlphaPulseToolRegistry` 后，自动同步暴露给：
1. 内部 AI 助手（Function Calling / ReAct 降级）；
2. AlphaPulse MCP Server（Streamable HTTP + stdio）；
3. Open REST Tool Gateway（`/api/v1/extensions/*`）。
"""

from __future__ import annotations

from typing import Any


def _last_non_null(values: Any) -> Any:
    if not isinstance(values, list):
        return values
    for item in reversed(values):
        if item is not None:
            return item
    return None


def _compact_pool_item(item: dict[str, Any]) -> dict[str, Any]:
    """提炼涨停/炸板/跌停/昨日涨停池中单只股票的高价值决策字段。"""
    keys = (
        "symbol",
        "name",
        "price",
        "pct_chg",
        "continuous_boards",
        "theme",
        "industry",
        "seal_amount",
        "amount",
        "turnover_rate",
        "first_seal_time",
        "last_seal_time",
        "open_times",
        "broken_count",
        "board_label",
        "board_type",
        "reg_status",
        "prev_boards",
        "open_pct",
        "high_pct",
        "pullback_pct",
        "open_premium_pct",
        "current_pct",
        "dev_10d_pct",
    )
    return {k: item[k] for k in keys if k in item and item[k] is not None and item[k] != ""}


def _compact_quote(q: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(q, dict):
        return None
    return {
        k: v
        for k, v in q.items()
        if k != "sparkline" and v is not None
    }
