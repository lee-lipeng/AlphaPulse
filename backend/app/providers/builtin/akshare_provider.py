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

from app.core.calendar import CN_TZ
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    QuoteSnapshot,
    SecurityInfo,
)
from app.providers.circuit_breaker import AsyncTokenBucket


class AkShareProvider(BaseDataProvider):
    """AKShare 综合免费开源数据适配器。"""

    provider_id = "akshare"
    display_name = "AKShare 免费开源库"
    description = "覆盖全市场代码表、历史K线、涨停池、ETF份额与财经资讯的核心开源数据源"
    priority = 35
    requires_api_key = False
    capabilities = {
        DataCapability.SECURITY_LIST,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
        DataCapability.SPOT_QUOTE,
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
        """获取个股/ETF 或指数日 K 线（支持 qfq / hfq / none）。"""
        await self._bucket.acquire()
        norm = normalize_symbol(symbol, is_index=is_index)
        start_str = start_date.strftime("%Y%m%d")
        end_str = end_date.strftime("%Y%m%d")
        ak_adjust = "" if adjust == "none" else adjust

        if is_index or norm.standard in CORE_INDICES:
            def _sync_index() -> Any:
                import akshare as ak

                fn = getattr(ak, "index_zh_daily_em", None)
                if callable(fn):
                    return fn(
                        symbol=norm.code,
                        period="daily",
                        start_date=start_str,
                        end_date=end_str,
                    )
                return ak.stock_zh_index_daily_em(
                    symbol=norm.tencent_code,
                    start_date=start_str,
                    end_date=end_str,
                )

            df = await asyncio.to_thread(_sync_index)
            return self._parse_index_df(norm.standard, df)

        if norm.board.value == "etf":
            def _sync_etf() -> Any:
                import akshare as ak

                return ak.fund_etf_hist_em(
                    symbol=norm.code,
                    period="daily",
                    start_date=start_str,
                    end_date=end_str,
                    adjust=ak_adjust,
                )

            df = await asyncio.to_thread(_sync_etf)
        else:
            def _sync_equity() -> Any:
                import akshare as ak

                return ak.stock_zh_a_hist(
                    symbol=norm.code,
                    period="daily",
                    start_date=start_str,
                    end_date=end_str,
                    adjust=ak_adjust,
                )

            df = await asyncio.to_thread(_sync_equity)
        return self._parse_equity_df(norm.standard, df)

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """作为腾讯/扶摇之外的实时快照兜底（东财全市场快照过滤目标代码）。"""
        await self._bucket.acquire()
        # stock_zh_a_spot_em 仅返回 A 股个股，显式过滤指数标的防止 000001.SH(上证指数) 与 000001.SZ(平安银行) 撞码
        target_codes: dict[str, Any] = {}
        for s in symbols:
            n = normalize_symbol(s)
            if n.is_index or n.board.value == "index":
                continue
            target_codes[n.code] = n
        if not target_codes:
            return []

        def _sync_spot() -> Any:
            import akshare as ak

            return ak.stock_zh_a_spot_em()

        df = await asyncio.to_thread(_sync_spot)
        if df is None or df.empty:
            return []

        subset = df[df["代码"].isin(target_codes.keys())]
        results: list[QuoteSnapshot] = []
        for row in subset.to_dict(orient="records"):
            code = str(row.get("代码", ""))
            norm = target_codes.get(code)
            if norm is None:
                continue
            price = _safe_float(row.get("最新价"))
            if price <= 0:
                continue
            results.append(
                QuoteSnapshot(
                    symbol=norm.standard,
                    name=str(row.get("名称") or norm.standard),
                    price=price,
                    prev_close=_safe_float(row.get("昨收"), default=price),
                    open=_safe_float(row.get("今开")),
                    high=_safe_float(row.get("最高")),
                    low=_safe_float(row.get("最低")),
                    change=_safe_float(row.get("涨跌额")),
                    pct_chg=_safe_float(row.get("涨跌幅")),
                    volume=_safe_float(row.get("成交量")) * 100.0,
                    amount=_safe_float(row.get("成交额")),
                    turnover_rate=_safe_opt_float(row.get("换手率")),
                    volume_ratio=_safe_opt_float(row.get("量比")),
                    pe_ttm=_safe_opt_float(row.get("市盈率-动态")),
                    pb=_safe_opt_float(row.get("市净率")),
                    total_mv=_safe_opt_float(row.get("总市值"), scale=1e-8),
                    circ_mv=_safe_opt_float(row.get("流通市值"), scale=1e-8),
                    source=self.provider_id,
                    updated_at=datetime.now(CN_TZ),
                )
            )
        return results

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
