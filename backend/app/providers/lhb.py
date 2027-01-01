"""龙虎榜各来源共用的披露类型与双侧明细校验。"""

from __future__ import annotations

import math
import re

from app.providers.base import ProviderUnsupportedError


def seat_period(reason: str) -> int | None:
    """分类统计和单侧融资融券仅保留披露原因，不构造双侧营业部排名。"""
    if any(tag in reason for tag in ("严重异常", "融资买入", "融券卖出")):
        return None
    if re.search(r"(?:10|30|十|三十)个?交易日", reason):
        return None
    return 3 if re.search(r"[三3]个?(?:交易)?日", reason) else 1


def checked_lhb_detail(detail: dict) -> dict:
    """买卖两侧同源同周期，允许原始披露少于五名，拒绝跳名、单侧和金额错误。"""
    if not detail.get("buy") and not detail.get("sell"):
        raise ProviderUnsupportedError("未披露该证券的席位")
    periods = set()
    for side in ("buy", "sell"):
        if not detail.get(side):
            raise ValueError("席位仅返回单侧榜单")
        for rank, row in enumerate(detail[side], start=1):
            if rank > 5 or row.get("rank") != rank or not str(row.get("branch_name") or "").strip():
                raise ValueError("席位名称或名次无效")
            buy, sell, net = (float(row[k]) for k in ("buy_amount", "sell_amount", "net_amount"))
            if not all(map(math.isfinite, (buy, sell, net))) or min(buy, sell) < 0 or abs(buy - sell - net) > 0.02:
                raise ValueError("席位买卖金额与净额不符")
            if not isinstance(row.get("is_3day_list"), bool):
                raise ValueError("席位未标明披露周期")
            if seat_period(str(row.get("explanation") or "")) is None:
                raise ValueError("非双侧披露不能计入营业部榜单")
            periods.add(row["is_3day_list"])
    if len(periods) != 1:
        raise ValueError("席位披露周期不一致")
    return detail
