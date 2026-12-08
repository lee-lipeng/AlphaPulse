"""同花顺“扶摇”（fuyao.aicubes.cn）官方免费开发者 API 适配器。

架构定位（ADR-003）：
- 作为“可选一等优先源（priority=10）”，当用户填入免费申请的 X-api-key 时自动激活；
- 未配置 Key、免费额度耗尽或接口策略调整时自动返回不可用/触发降级，由腾讯/AKShare/Baostock 无感接管。
"""

from __future__ import annotations

import asyncio
import math
from datetime import date, datetime
from typing import Any

import httpx

from app.core.calendar import CN_TZ, trading_calendar
from app.core.http import create_direct_async_client
from app.core.symbol import normalize_symbol, safe_float, safe_opt_float
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    ProviderUnsupportedError,
    QuoteSnapshot,
)
from app.providers.circuit_breaker import AsyncTokenBucket


class FuyaoProvider(BaseDataProvider):
    """同花顺扶摇 Financial-API 适配器（https://fuyao.aicubes.cn）。"""

    provider_id = "fuyao"
    display_name = "同花顺·扶摇 (fuyao.aicubes.cn)"
    description = "同花顺官方免费开发者 REST/MCP 数据源，配置免费 API Key 后作为高优先数据源激活"
    priority = 10
    requires_api_key = True
    # 扶摇 REST 行情接口覆盖沪深京 A 股个股快照与历史日 K（指数/ETF 交由全品种免费直连源）
    capabilities = {
        DataCapability.SPOT_QUOTE,
        DataCapability.DAILY_BAR,
    }

    def __init__(self, api_key: str | None = None, base_url: str = "https://fuyao.aicubes.cn/api") -> None:
        self._api_key = (api_key or "").strip()
        self._base_url = base_url.rstrip("/")
        # 平滑令牌桶防后台水合突发触发上游限流
        self._bucket = AsyncTokenBucket(rate_per_sec=3.5, capacity=6, jitter_sec=0.03)
        self._client = create_direct_async_client(
            timeout_sec=5.5,
            connect_timeout_sec=2.0,
            headers={"Accept": "application/json"},
        )

    def is_available(self) -> bool:
        return bool(self._api_key)

    def configure(self, config: dict[str, Any]) -> None:
        if "api_key" in config:
            self._api_key = str(config["api_key"] or "").strip()
        if "base_url" in config and config["base_url"]:
            self._base_url = str(config["base_url"]).rstrip("/")

    async def _request(self, path: str, params: dict[str, Any]) -> Any:
        if not self._api_key:
            raise RuntimeError("未配置同花顺扶摇 API Key")
        url = f"{self._base_url}{path}"
        headers = {"X-api-key": self._api_key}
        last_exc: Exception | None = None

        for attempt in range(2):
            await self._bucket.acquire()
            try:
                resp = await self._client.get(url, params=params, headers=headers)
                status_code = getattr(resp, "status_code", 200)
                if status_code in (429, 502, 503, 504) and attempt == 0:
                    await asyncio.sleep(0.28)
                    continue
                resp.raise_for_status()
                try:
                    payload = resp.json()
                except ValueError as exc:
                    raise RuntimeError(f"扶摇返回非 JSON 响应 (HTTP {status_code})") from exc
                break
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.22)
                    continue
                raise
        else:
            raise last_exc or RuntimeError("扶摇请求重试失败")

        # 扶摇统一信封格式：{"code": 0, "message": "success", "data": ...}
        if isinstance(payload, dict) and payload.get("code", 0) != 0:
            code_val = payload.get("code")
            msg_val = str(payload.get("message") or "")
            low_msg = msg_val.lower()
            # 3001(Target not found) / 1002(Unknown thscode 等不支持标的) / interval 方言不兼容静默移交降级源，不计入熔断
            if (
                code_val == 3001
                or "target not found" in low_msg
                or (code_val == 1002 and "unknown thscode" in low_msg)
                or (code_val == 1001 and "interval" in low_msg)
            ):
                raise ProviderUnsupportedError(
                    f"扶摇不支持当前查询标的/路径 (code={code_val}): {msg_val}"
                )
            raise RuntimeError(f"扶摇接口返回业务错误 code={code_val}: {msg_val}")
        return payload.get("data", payload) if isinstance(payload, dict) else payload

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """调用扶摇 `/a-share/prices/snapshot` 批量获取 A 股实时行情快照（严格匹配实测字段）。"""
        norms = [normalize_symbol(s) for s in symbols]
        # 扶摇 `/a-share/prices/snapshot` 仅覆盖沪深京 A 股个股；指数/ETF 批量请求时静默移交全品种免费源，不计入错误熔断
        if any(n.is_index or n.board.value in ("index", "etf") for n in norms):
            raise ProviderUnsupportedError("请求包含指数或场内ETF，交由全品种行情通道统一批量拉取")

        std_codes = [n.standard for n in norms]
        results: list[QuoteSnapshot] = []
        # 扶摇单次快照查询上限通常为 100 只，按 80 只分批请求
        for idx in range(0, len(std_codes), 80):
            chunk = std_codes[idx : idx + 80]
            data = await self._request(
                "/a-share/prices/snapshot",
                {"thscodes": ",".join(chunk)},
            )
            items = (
                data
                if isinstance(data, list)
                else (data.get("item") or data.get("items") or [])
                if isinstance(data, dict)
                else []
            )
            for item in items:
                raw_code = str(item.get("thscode") or item.get("symbol") or "")
                if not raw_code:
                    continue
                price = _safe_float(
                    item.get("last_price") or item.get("latest") or item.get("close") or item.get("price")
                )
                prev_close = _safe_float(
                    item.get("prev_price") or item.get("preClose") or item.get("prev_close") or price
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
                std_sym = normalize_symbol(raw_code).standard
                raw_name = str(item.get("name") or "").strip()
                raw_vol = _safe_float(item.get("volume"))
                raw_amt = _safe_float(item.get("turnover") or item.get("amount"))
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
                        volume=_normalize_volume_shares(raw_vol, raw_amt, price),
                        amount=raw_amt,
                        turnover_rate=_safe_opt_float(item.get("turnoverRatio") or item.get("turnover_rate")),
                        source=self.provider_id,
                        updated_at=trading_calendar.effective_quote_datetime(),
                    )
                )
        return results

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> list[DailyBar]:
        """调用扶摇历史日 K 接口（`/a-share/prices/historical`），严格采用毫秒 Unix 时间戳协议。"""
        norm = normalize_symbol(symbol, is_index=is_index)
        if is_index or norm.board.value in ("index", "etf"):
            raise ProviderUnsupportedError("指数/ETF 历史 K 线交由全品种直连源获取")
        adj_map = {"qfq": "forward", "hfq": "backward", "none": "none"}
        # 扶摇官方协议要求 start / end 为毫秒级 Unix 时间戳（按北京时间自然日起止计算）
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
        data = await self._request(
            "/a-share/prices/historical",
            {
                "thscode": norm.standard,
                "start": start_ms,
                "end": end_ms,
                "interval": "1d",
                "adjust": adj_map.get(adjust, "forward"),
            },
        )
        rows = (
            data
            if isinstance(data, list)
            else (data.get("item") or data.get("items") or [])
            if isinstance(data, dict)
            else []
        )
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
                symbol=norm.standard,
                trade_date=bar_date,
                open=round(open_p, 4),
                high=round(high_p, 4),
                low=round(low_p, 4),
                close=round(close_p, 4),
                volume=_normalize_volume_shares(raw_vol, raw_amt, close_p, adjust=adjust),
                amount=round(raw_amt, 2),
                pct_chg=_safe_opt_float(row.get("price_change_ratio_pct") or row.get("pct_chg")),
                turnover_rate=_safe_opt_float(row.get("turnover_rate") or row.get("turnoverRatio")),
                # 已请求前/后复权价格时强制置 adj_factor=1.0，避免下游数据湖二次乘算复权因子
                adj_factor=(
                    1.0
                    if adjust in ("qfq", "hfq")
                    else _safe_float(row.get("adj_factor"), default=1.0)
                ),
            )

        bars = [parsed_by_date[d] for d in sorted(parsed_by_date.keys())]
        # 扶摇历史日 K 行默认不返回 pct_chg，按前一日收盘价顺次补全
        prev_close: float | None = None
        for b in bars:
            if b.pct_chg is None and prev_close is not None and prev_close > 0:
                b.pct_chg = round((b.close - prev_close) / prev_close * 100.0, 2)
            prev_close = b.close
        return bars

    async def close(self) -> None:
        await self._client.aclose()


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
