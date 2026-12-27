"""AKShare 开源免费金融数据适配器。

作为综合开源数据源，负责：
- 全市场 A 股证券代码目录同步 (`stock_info_a_code_name`)；
- 日 K 线与指数历史数据获取（自动在异步线程池中执行并施加礼貌限流）；
- 后续 Phase 2/3 将在此扩展涨停四池、盘口异动、宽基 ETF 份额、财联社电报与十大流通股东接口。
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from typing import Any

from app.core.http import Push2CooldownGuard, push2_cooldown_guard
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    ProviderUnsupportedError,
    QuoteSnapshot,
    SecurityInfo,
)
from app.providers.circuit_breaker import AsyncTokenBucket


class AkShareProvider(BaseDataProvider):
    """AKShare 开源数据终极兜底适配器（已移除触发东财 push2 限流的 55 页全市场快照能力）。"""

    provider_id = "akshare"
    short_name = "AKShare"
    has_exchange_time = False
    scan_limit = 0
    display_name = "AKShare 开源兜底源（非 push2）"
    description = "仅作为交易所代码目录与新浪系历史K线的末位低频兜底，彻底禁用易封IP的东财55页快照"
    priority = 55
    requires_api_key = False
    capabilities = {
        DataCapability.SECURITY_LIST,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
    }

    def __init__(self) -> None:
        # 温和限流，降低触发上游东财/新浪风控的概率
        self._bucket = AsyncTokenBucket(rate_per_sec=1.5, capacity=3, jitter_sec=0.15)

    async def fetch_security_list(self) -> list[SecurityInfo]:
        """拉取全市场沪深京 A 股代码与简称目录。"""
        await self._bucket.acquire()

        def _sync_call() -> Any:
            import akshare as ak

            return ak.stock_info_a_code_name()

        df = await asyncio.to_thread(_sync_call)
        items: list[SecurityInfo] = []
        if df is None or df.empty:
            return items

        for row in df.to_dict(orient="records"):
            code = str(row.get("code") or "").strip().zfill(6)
            name = str(row.get("name") or "").strip()
            if not code or not name:
                continue
            try:
                norm = normalize_symbol(code)
            except ValueError:
                continue
            items.append(
                SecurityInfo(
                    symbol=norm.standard,
                    code=norm.code,
                    name=name,
                    exchange=norm.exchange.value,
                    board=norm.board.value,
                    is_st="ST" in name.upper(),
                    is_index=False,
                )
            )
        return items

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        """获取个股/ETF 或指数日 K 线（优先走新浪系非 push2 接口，规避东财 IP 封禁）。"""
        await self._bucket.acquire()
        norm = normalize_symbol(symbol, is_index=is_index)
        start_str = start_date.strftime("%Y%m%d")
        end_str = end_date.strftime("%Y%m%d")
        ak_adjust = "" if adjust == "none" else adjust

        if is_index or norm.standard in CORE_INDICES:
            def _sync_index() -> Any:
                import akshare as ak

                # 若东财 push2 处于冷却期，直接走新浪指数日线免撞墙
                if push2_cooldown_guard.is_cooling():
                    sina_fn = getattr(ak, "stock_zh_index_daily", None)
                    if callable(sina_fn):
                        return sina_fn(symbol=norm.tencent_code)
                fn = getattr(ak, "index_zh_daily_em", None)
                if callable(fn):
                    try:
                        return fn(
                            symbol=norm.tencent_code,
                            start_date=start_str,
                            end_date=end_str,
                        )
                    except Exception as exc:  # noqa: BLE001
                        if Push2CooldownGuard.is_disconnect_error(exc):
                            push2_cooldown_guard.mark_disconnected(f"akshare:{exc}")
                        sina_fn = getattr(ak, "stock_zh_index_daily", None)
                        if callable(sina_fn):
                            return sina_fn(symbol=norm.tencent_code)
                        raise
                return ak.stock_zh_index_daily(symbol=norm.tencent_code)

            df = await asyncio.to_thread(_sync_index)
            bars = self._parse_index_df(norm.standard, df)
            return [b for b in bars if start_date <= b.trade_date <= end_date]

        if norm.board.value == "etf":
            if adjust != "none":
                raise ProviderUnsupportedError("AKShare 非 push2 ETF 仅支持不复权，复权交由扶摇/腾讯/通达信")

            def _sync_etf_sina() -> Any:
                import akshare as ak

                return ak.fund_etf_hist_sina(symbol=norm.tencent_code)

            df = await asyncio.to_thread(_sync_etf_sina)
            bars = self._parse_index_df(norm.standard, df)
            return [b for b in bars if start_date <= b.trade_date <= end_date]

        # A 股日线改走新浪源 `stock_zh_a_daily`（不碰东财 push2his）
        def _sync_equity_sina() -> Any:
            import akshare as ak

            return ak.stock_zh_a_daily(
                symbol=norm.tencent_code,
                start_date=start_str,
                end_date=end_str,
                adjust=ak_adjust,
            )

        df = await asyncio.to_thread(_sync_equity_sina)
        bars = self._parse_index_df(norm.standard, df)
        return [b for b in bars if start_date <= b.trade_date <= end_date]

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """已禁用易触发 40 分钟 IP 封禁的东财 55 页快照爬虫，直接移交稳定直连源。"""
        raise ProviderUnsupportedError("AKShare 实时快照已禁用以防止东财 push2 限流封禁")

    @staticmethod
    def _parse_equity_df(symbol: str, df: Any) -> list[DailyBar]:
        if df is None or df.empty:
            return []
        bars: list[DailyBar] = []
        for row in df.to_dict(orient="records"):
            raw_dt = row.get("日期")
            if raw_dt is None:
                continue
            bar_date = raw_dt if isinstance(raw_dt, date) else date.fromisoformat(str(raw_dt)[:10])
            bars.append(
                DailyBar(
                    symbol=symbol,
                    trade_date=bar_date,
                    open=_safe_float(row.get("开盘")),
                    high=_safe_float(row.get("最高")),
                    low=_safe_float(row.get("最低")),
                    close=_safe_float(row.get("收盘")),
                    volume=_safe_float(row.get("成交量")) * 100.0,
                    amount=_safe_float(row.get("成交额")),
                    pct_chg=_safe_opt_float(row.get("涨跌幅")),
                    turnover_rate=_safe_opt_float(row.get("换手率")),
                    adj_factor=1.0,
                )
            )
        return bars

    @staticmethod
    def _parse_index_df(symbol: str, df: Any) -> list[DailyBar]:
        if df is None or df.empty:
            return []

        def _pick(row: dict[str, Any], *keys: str) -> Any:
            for k in keys:
                if k in row:
                    v = row[k]
                    if v is not None and v == v:
                        return v
            return None

        bars: list[DailyBar] = []
        prev_close: float | None = None
        for row in df.to_dict(orient="records"):
            raw_dt = _pick(row, "date", "日期")
            if raw_dt is None or str(raw_dt).strip() == "":
                continue
            if isinstance(raw_dt, datetime):
                bar_date = raw_dt.date()
            elif isinstance(raw_dt, date):
                bar_date = raw_dt
            else:
                bar_date = date.fromisoformat(str(raw_dt)[:10])
            close_p = _safe_float(_pick(row, "close", "收盘"))
            pct = (
                round((close_p - prev_close) / prev_close * 100.0, 2)
                if prev_close and prev_close > 0
                else None
            )
            prev_close = close_p
            bars.append(
                DailyBar(
                    symbol=symbol,
                    trade_date=bar_date,
                    open=_safe_float(_pick(row, "open", "开盘")),
                    high=_safe_float(_pick(row, "high", "最高")),
                    low=_safe_float(_pick(row, "low", "最低")),
                    close=close_p,
                    volume=_safe_float(_pick(row, "volume", "成交量")),
                    amount=_safe_float(_pick(row, "amount", "成交额")),
                    pct_chg=pct,
                )
            )
        return bars


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return default if f != f else f  # 过滤 NaN
    except (TypeError, ValueError):
        return default


def _safe_opt_float(val: Any, scale: float = 1.0) -> float | None:
    try:
        f = float(val)
        return None if f != f else round(f * scale, 4)
    except (TypeError, ValueError):
        return None
