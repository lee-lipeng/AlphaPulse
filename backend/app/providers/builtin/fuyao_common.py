"""同花顺“扶摇”（fuyao.aicubes.cn / Hithink-Tech-Org/Financial-API）官方开发者 REST API 适配器。

架构定位（ADR-003 + 2026-12 Financial-API 全面升级）：
- 作为“可选一等优先源（priority=10）”，当用户填入免费申请的 X-api-key 时自动激活；
- 全资产行情覆盖：并发分流 A 股（`/a-share/prices/*`）、指数与同花顺板块（`/a-share-index/prices/*`）、场内 ETF/LOF（`/fund/market/*`）；
- 性能加速：原生批量历史 K 线（`historical-batch`，单次最多 10 只，5-10x 提速）、100 标的分块并发快照、
  请求单飞去重 + 热点短 TTL 缓存、估值快照并发富化（中文名 + PE/PB/PS/PCF）、`4001 daily_limited` 当日快速短融免重试等待；
- 数据增强：直连扶摇最新公开 REST 能力（涨停晋级统计、严重异动监控、短线风向标竞价基准、18 类竞价机会、
  龙虎榜机构明细、营业部战绩、财务指标五维能力、7x24 快讯增量刷新、热门深度专题、个股公告与结构化解读、
  个股分时新闻、全市场 Parquet Market Dumps 下载），未配置 Key 或额度耗尽时自动无感交由本地免费源接管。
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES, normalize_symbol, safe_float, safe_opt_float
from app.providers.base import (
    DailyBar,
    QuoteSnapshot,
)

# 扶摇 7x24 快讯六大公开栏目 ID（GET /api/news/flash/list & /refresh）
FUYAO_FLASH_TAGS: dict[str, int] = {
    "a_share": 21103,   # A股
    "notice": 34843,    # 公告
    "futures": 33775,   # 期货
    "anomaly": 21111,   # 异动
    "hk_share": 21105,  # 港股
    "us_share": 21107,  # 美股
}

_FINANCIAL_INDICATOR_MAP: dict[str, str] = {
    "index_weighted_avg_roe": "roe",
    "index_deduct_weighted_avg_roe": "roe_deduct",
    "sale_gross_margin": "gross_margin",
    "sale_net_interest_ratio": "net_margin",
    "total_assets_net_ratio": "roa",
    "operating_income_yoy_growth_ratio": "revenue_yoy",
    "net_profit_yoy_growth_ratio": "net_profit_yoy",
    "operating_profit_yoy_growth_ratio": "operating_profit_yoy",
    "total_assets_growth_ratio": "total_assets_yoy",
    "assets_debt_ratio": "debt_to_asset",
    "current_ratio": "current_ratio",
    "quick_ratio": "quick_ratio",
    "cash_operating_index": "cash_operating_index",
    "net_profit_cash_content": "net_profit_cash_content",
}




# =============================================================================
# 辅助解析函数（纯函数，易于单测）
# =============================================================================
def _date_range_to_ms(start_date: date, end_date: date) -> tuple[int, int]:
    start_ms = int(
        datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=CN_TZ).timestamp()
        * 1000
    )
    end_ms = int(
        datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, 999000, tzinfo=CN_TZ
        ).timestamp()
        * 1000
    )
    return start_ms, end_ms


def _parse_ts_ms(ts_ms: Any) -> datetime | None:
    if ts_ms in (None, ""):
        return None
    try:
        val = float(ts_ms)
        if val > 1e11:
            val /= 1000.0
        if val <= 0:
            return None
        return datetime.fromtimestamp(val, tz=CN_TZ)
    except (TypeError, ValueError, OSError):
        return None


def _parse_snapshot_payload(
    data: Any, *, source: str, asset_kind: str
) -> list[QuoteSnapshot]:
    items = (
        data
        if isinstance(data, list)
        else (data.get("item") or data.get("items") or [])
        if isinstance(data, dict)
        else []
    )
    batch_ts = _parse_ts_ms(data.get("timestamp")) if isinstance(data, dict) else None
    updated_at = batch_ts or trading_calendar.effective_quote_datetime()
    results: list[QuoteSnapshot] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_code = str(item.get("thscode") or item.get("symbol") or "").strip().upper()
        if not raw_code:
            continue
        price = _safe_float(
            item.get("last_price") or item.get("latest") or item.get("close") or item.get("price")
        )
        prev_close = _safe_float(
            item.get("prev_price") or item.get("preClose") or item.get("prev_close") or (0 if asset_kind == "index" else price)
        )
        if price <= 0:
            continue
        change = (
            _safe_float(item.get("price_change"))
            if item.get("price_change") is not None
            else round(price - prev_close, 4)
        )
        raw_pct = (
            item.get("price_change_ratio_pct")
            if item.get("price_change_ratio_pct") is not None
            else item.get("changeRatio")
        )
        pct_chg = (
            round(_safe_float(raw_pct), 2)
            if raw_pct is not None
            else (round(change / prev_close * 100.0, 2) if prev_close > 0 else 0.0)
        )
        std_sym = (
            raw_code
            if raw_code.endswith(".TI")
            else normalize_symbol(raw_code, is_index=(asset_kind == "index")).standard
        )
        if std_sym in CORE_INDICES and prev_close <= 0:
            # 缺失昨收时交由其他源补齐，避免把无效基准显示成平盘。
            continue
        raw_name = str(item.get("name") or "").strip()
        raw_vol = _safe_float(item.get("volume"))
        raw_amt = _safe_float(item.get("turnover") or item.get("amount"))
        turn = _safe_opt_float(
            item.get("turnover_ratio_pct")
            if item.get("turnover_ratio_pct") is not None
            else (item.get("turnoverRatio") or item.get("turnover_rate"))
        )
        item_ts = _parse_ts_ms(item.get("timestamp") or item.get("trade_time")) or batch_ts
        # 非交易日批次戳仅表示抓取时间，不能推算成上个交易日已收盘的证明。
        exchange_ts = item_ts if item_ts and trading_calendar.is_trading_day(item_ts.date()) else None
        quote_time = item_ts or updated_at
        if not trading_calendar.is_trading_day(quote_time.date()):
            quote_time = trading_calendar.effective_quote_datetime(quote_time)
        results.append(
            QuoteSnapshot(
                symbol=std_sym,
                name=raw_name,
                price=price,
                prev_close=prev_close,
                open=_safe_float(item.get("open_price") or item.get("open")),
                high=_safe_float(item.get("high_price") or item.get("high")),
                low=_safe_float(item.get("low_price") or item.get("low")),
                change=round(change, 4),
                pct_chg=pct_chg,
                volume=(
                    round(raw_vol, 2)
                    if asset_kind == "index"
                    else _normalize_volume_shares(raw_vol, raw_amt, price)
                ),
                amount=raw_amt,
                turnover_rate=round(turn, 2) if turn is not None else None,
                source=source,
                updated_at=quote_time,
                exchange_timestamp=exchange_ts,
            )
        )
    return results


def _parse_daily_bar_rows(
    std_sym: str,
    rows: list[Any],
    *,
    start_date: date,
    end_date: date,
    adjust: str,
) -> list[DailyBar]:
    parsed_by_date: dict[date, DailyBar] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        bar_date = _parse_fuyao_bar_date(row)
        if bar_date is None or bar_date < start_date or bar_date > end_date:
            continue
        close_p = _safe_float(row.get("close_price") or row.get("close"))
        if close_p <= 0:
            continue
        open_p = _safe_float(row.get("open_price") or row.get("open")) or close_p
        high_p = max(_safe_float(row.get("high_price") or row.get("high")), open_p, close_p)
        raw_low = _safe_float(row.get("low_price") or row.get("low"))
        low_p = min(raw_low, open_p, close_p) if raw_low > 0 else min(open_p, close_p)
        raw_vol = _safe_float(row.get("volume"))
        raw_amt = _safe_float(row.get("turnover") or row.get("amount"))
        parsed_by_date[bar_date] = DailyBar(
            symbol=std_sym,
            trade_date=bar_date,
            open=round(open_p, 4),
            high=round(high_p, 4),
            low=round(low_p, 4),
            close=round(close_p, 4),
            volume=_normalize_volume_shares(raw_vol, raw_amt, close_p, adjust=adjust),
            amount=round(raw_amt, 2),
            pct_chg=_safe_opt_float(row.get("price_change_ratio_pct") or row.get("pct_chg")),
            turnover_rate=_safe_opt_float(
                row.get("turnover_ratio_pct")
                or row.get("turnover_rate")
                or row.get("turnoverRatio")
            ),
            # 已请求前/后复权价格时强制置 adj_factor=1.0，避免下游数据湖二次乘算复权因子
            adj_factor=(
                1.0
                if adjust in ("qfq", "hfq")
                else _safe_float(row.get("adj_factor"), default=1.0)
            ),
        )

    bars = [parsed_by_date[d] for d in sorted(parsed_by_date.keys())]
    prev_close: float | None = None
    for b in bars:
        if b.pct_chg is None and prev_close is not None and prev_close > 0:
            b.pct_chg = round((b.close - prev_close) / prev_close * 100.0, 2)
        prev_close = b.close
    return bars


def parse_fuyao_financial_indicators(
    data: Any, *, report: str = ""
) -> dict[str, Any] | None:
    """解析扶摇 `/a-share/financials/indicators` 官方 `abilities[].indicators[]` 结构（兼容扁平旧结构）。"""
    if not isinstance(data, dict):
        return None
    rep = str(data.get("report") or report or "").strip()
    out: dict[str, Any] = {"report_period": rep}

    abilities = data.get("abilities")
    if isinstance(abilities, list) and abilities:
        for grp in abilities:
            if not isinstance(grp, dict):
                continue
            for ind in grp.get("indicators") or []:
                if not isinstance(ind, dict):
                    continue
                idx_id = str(ind.get("index_id") or "").strip()
                mapped_key = _FINANCIAL_INDICATOR_MAP.get(idx_id)
                if not mapped_key:
                    continue
                val = _safe_opt_float(ind.get("value"))
                if val is not None:
                    out[mapped_key] = round(val, 2)
        if out.get("roe") is None and out.get("roe_deduct") is not None:
            out["roe"] = out["roe_deduct"]
    else:
        # 兼容扁平单测/旧结构
        f_items = data.get("item")
        f0 = f_items[0] if isinstance(f_items, list) and f_items else (f_items if isinstance(f_items, dict) else data)
        if isinstance(f0, dict):
            alias_map = {
                "roe": ("roe", "roe_diluted", "weighted_roe", "index_weighted_avg_roe"),
                "gross_margin": ("gross_profit_margin", "gross_margin", "sale_gross_margin"),
                "net_margin": ("net_profit_margin", "net_margin", "sale_net_interest_ratio"),
                "revenue_yoy": ("revenue_yoy", "operating_revenue_yoy", "operating_income_yoy_growth_ratio"),
                "net_profit_yoy": ("net_profit_yoy", "net_income_yoy", "net_profit_yoy_growth_ratio"),
                "debt_to_asset": ("debt_to_asset_ratio", "asset_liability_ratio", "assets_debt_ratio"),
            }
            for target_k, aliases in alias_map.items():
                for a in aliases:
                    v = _safe_opt_float(f0.get(a))
                    if v is not None:
                        out[target_k] = round(v, 2)
                        break

    if any(v is not None for k, v in out.items() if k != "report_period"):
        return out
    return None


def _parse_fuyao_bar_date(row: dict[str, Any]) -> date | None:
    """解析扶摇历史 K 线交易日（优先使用 `date_ms` 毫秒时间戳按北京时间转换，兼容字符串日期）。"""
    date_ms = row.get("date_ms")
    if date_ms not in (None, ""):
        try:
            ts_val = float(date_ms)
            if ts_val > 1e11:
                ts_val /= 1000.0
            return datetime.fromtimestamp(ts_val, tz=CN_TZ).date()
        except (TypeError, ValueError, OSError):
            pass
    dt_str = str(row.get("trade_date") or row.get("time") or row.get("date") or "").strip()[:10]
    if not dt_str:
        return None
    if len(dt_str) == 8 and dt_str.isdigit():
        dt_str = f"{dt_str[:4]}-{dt_str[4:6]}-{dt_str[6:8]}"
    try:
        return date.fromisoformat(dt_str)
    except ValueError:
        return None


def _normalize_volume_shares(
    vol_raw: float,
    amount: float,
    price: float,
    *,
    adjust: str = "none",
) -> float:
    """将上游可能为『手(100股)』或『股』的成交量统一校准为标准『股』量纲（W1-04 对数距离守卫）。"""
    if vol_raw <= 0:
        return 0.0
    if adjust in ("qfq", "hfq"):
        # 复权历史价与不复权成交额存在复权倍数差，扶摇历史 K 线 volume 本身已为股数，禁止按 est_shares/vol 误乘 100
        return round(vol_raw, 2)
    if amount > 0 and price > 0:
        est_shares = amount / price
        if est_shares > 0:
            log_1 = abs(math.log10(est_shares / vol_raw))
            log_100 = abs(math.log10(est_shares / (vol_raw * 100.0)))
            return round(vol_raw * 100.0, 2) if log_100 < log_1 else round(vol_raw, 2)
    return vol_raw


def _safe_float(val: Any, default: float = 0.0) -> float:
    return safe_float(val, default)


def _safe_opt_float(val: Any) -> float | None:
    return safe_opt_float(val)
