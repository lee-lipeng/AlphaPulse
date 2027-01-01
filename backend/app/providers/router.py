"""多源零付费高可用智能数据路由器（DataRouter v2.2 · 对冲竞速 + 细粒度熔断 + 实时字段富化）。

核心升级：
1. 细粒度 `(provider_id, capability)` 独立熔断：某数据源的分钟线/日线偶发受限绝不连坐其毫秒级实时盘口通道；
2. 对冲并发竞速（Hedged Failover / Speculative Execution）：
   - 主源正常毫秒级响应时零额外开销；
   - 一旦主源因网络抖动挂起超过阈值（如盘口 1.1s / K线 1.8s），无需苦等超时，立即并发唤醒异构备源竞速，谁先返回采纳谁，将 P99 长尾延迟压制在 ~1 秒级；
3. 字段跨源无感富化与最近有效盘口兜底（L2 Quote Cache）：
   - 自动缓存腾讯/东财返回的中文简称与估值字段（PE/PB/市值/换手率），当由 TDX 7709 二进制源或新浪源极速响应时自动补齐中文名与估值指标；
   - 极端断网时回退短窗口内最后已知真实盘口快照，杜绝前端长时间转圈报错。
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, TypeVar

from loguru import logger

from app.core.calendar import CN_TZ, latest_closed_trading_day, trading_calendar
from app.core.crypto import SecretCipher
from app.core.http import push2_cooldown_guard
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import CORE_INDICES, normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    IntradayTape,
    ProviderUnsupportedError,
    QuoteSnapshot,
    SecurityInfo,
    TurnoverRecord,
)
from app.providers.circuit_breaker import CircuitBreaker, CircuitState
from app.providers.lhb import checked_lhb_detail
from app.providers.market_scan import (
    LISTING_MARKETS,
    MarketScan,
    is_session_quote,
    valid_listing_group,
)
from app.providers.turnover import merge_turnovers
from app.storage.cache import MemoryTTLCache

T = TypeVar("T")


def _index_prices_match(a: DailyBar | QuoteSnapshot, b: DailyBar | QuoteSnapshot) -> bool:
    """收盘对齐容许不同终端最后一位的舍入差，不得掩盖错标的或价格冲突。"""
    fields = ("open", "high", "low", "close") if isinstance(a, DailyBar) else (
        "open", "high", "low", "price", "prev_close",
    )
    return a.symbol == b.symbol and all(
        getattr(a, key) > 0 and getattr(b, key) > 0
        and abs(getattr(a, key) - getattr(b, key)) <= 0.01 + 1e-9 for key in fields
    )


def _index_totals_differ(
    a: DailyBar | QuoteSnapshot, b: DailyBar | QuoteSnapshot, publisher: BaseDataProvider,
) -> bool:
    """同价不同统计范围时保留交易所整行，不把交易所金额拼接到第三方成交量上。"""
    return abs(a.volume - b.volume) > publisher.index_volume_step or (
        (a.amount or 0) > 0 and abs((a.amount or 0) - (b.amount or 0)) > publisher.index_amount_step
    )


def _full_index_window(symbol: str, bars: list[DailyBar], start: date, end: date) -> bool:
    """首尾命中不代表中间没有丢失交易日。仅在整个请求窗口齐备时跳过补采。"""
    return bool(bars) and (
        bars[-1].trade_date == trading_calendar.last_trading_day(end)
        and trading_calendar.previous_trading_day(bars[0].trade_date) < start <= bars[0].trade_date
        and all(bar.symbol == symbol and bar.volume > 0 and (bar.amount or 0) > 0 for bar in bars)
        and all(
            trading_calendar.previous_trading_day(b.trade_date) == a.trade_date
            for a, b in zip(bars, bars[1:], strict=False)
        )
    )


def _index_totals_agree(
    proof: DailyBar, ref: DailyBar, source: BaseDataProvider, backup: BaseDataProvider,
) -> bool:
    """按原始披露步长和单精度舍入核对，不以指数点位推算成交额。"""
    if proof.symbol != ref.symbol or proof.trade_date != ref.trade_date or proof.volume <= 0:
        return False
    volume_margin = max(source.index_volume_step, backup.index_volume_step) + ref.volume * 2**-23
    if abs(proof.volume - ref.volume) > volume_margin:
        return False
    if not proof.amount:
        return _index_prices_match(proof, ref)
    amount_margin = max(source.index_amount_step, backup.index_amount_step) + (ref.amount or 0) * 2**-23
    return abs(proof.amount - (ref.amount or 0)) <= amount_margin


class AllProvidersFailedError(RuntimeError):
    """当某能力对应的全部候选免费数据源均调用失败时抛出。"""


class _EmptyResultError(ValueError):
    """上游正常返回（无网络/协议故障），但针对当前请求标的返回空结果（如停牌/退市/无效代码）。"""


class DataRouter:
    """具备对冲竞速、细粒度熔断、并发单飞与跨源字段富化的多源数据路由器。"""

    def configure_network_limit(self, limit: int) -> None:
        # 已提交任务在原队列结束，新的并发上限只作用于后续请求。
        if limit != self._network_limit:
            self._network_slots = asyncio.Semaphore(limit)
            self._network_limit = limit

    def __init__(self, plugin_mgr: PluginManager) -> None:
        self._plugin_mgr = plugin_mgr
        self._network_slots = asyncio.Semaphore(12)
        self._settled_closes = MemoryTTLCache(max_items=32)
        self._network_limit = 12
        self._breakers: dict[str, CircuitBreaker] = {}
        self._cap_breakers: dict[tuple[str, DataCapability], CircuitBreaker] = {}
        # symbol -> (monotonic_ts, QuoteSnapshot) 用于跨源估值字段富化与瞬断兜底
        self._last_quotes: dict[str, tuple[float, QuoteSnapshot]] = {}
        self._spot_inflight: dict[str, asyncio.Task[tuple[list[QuoteSnapshot], str]]] = {}
        self._period_inflight: dict[str, asyncio.Task[tuple[list[dict[str, Any]], str]]] = {}
        self._daily_inflight: dict[str, asyncio.Task[tuple[list[DailyBar], str]]] = {}
        # 多周期 K 线热点短缓存: key -> (expires_at_mono, rows, source)
        self._period_cache: dict[str, tuple[float, list[dict[str, Any]], str]] = {}

    def _get_breaker(self, provider_id: str) -> CircuitBreaker:
        if provider_id not in self._breakers:
            self._breakers[provider_id] = CircuitBreaker()
        return self._breakers[provider_id]

    def _get_cap_breaker(self, provider_id: str, capability: DataCapability) -> CircuitBreaker:
        key = (provider_id, capability)
        if key not in self._cap_breakers:
            self._cap_breakers[key] = CircuitBreaker()
        return self._cap_breakers[key]

    def get_provider(self, provider_id: str, enabled_only: bool = True) -> BaseDataProvider | None:
        """获取指定 ID 的数据源实例（若被禁用或不可用则返回 None）。"""
        desc = self._plugin_mgr.get(PluginCategory.PROVIDER, provider_id)
        if desc is None or not isinstance(desc.instance, BaseDataProvider):
            return None
        if enabled_only and (
            not desc.enabled or desc.instance.access_denied_reason or not desc.instance.is_available()
        ):
            return None
        return desc.instance

    def get_candidates(self, capability: DataCapability) -> list[BaseDataProvider]:
        """按优先级与实时健康度获取支持指定能力的数据源列表。"""
        descriptors = self._plugin_mgr.list_by_category(
            PluginCategory.PROVIDER, enabled_only=True
        )
        providers: list[BaseDataProvider] = []
        for desc in descriptors:
            inst = desc.instance
            if not isinstance(inst, BaseDataProvider):
                continue
            if capability not in inst.capabilities:
                continue
            if inst.access_denied_reason or not inst.is_available():
                continue
            providers.append(inst)
        providers.sort(key=lambda p: p.priority)
        return providers

    def configure_provider(self, provider_id: str, config: dict[str, Any]) -> bool:
        """动态热更新某适配器配置并重置其全部熔断器。"""
        desc = self._plugin_mgr.get(PluginCategory.PROVIDER, provider_id)
        if not desc or not isinstance(desc.instance, BaseDataProvider):
            return False
        desc.instance.configure(config)
        self.reset_breaker(provider_id)
        return True

    def reset_breaker(self, provider_id: str) -> None:
        """手动重置指定数据源的全局与全部能力级熔断器。"""
        provider = self.get_provider(provider_id, enabled_only=False)
        if provider is not None:
            provider.access_denied_reason = ""
        self._get_breaker(provider_id).reset()
        for (pid, _cap), cb in self._cap_breakers.items():
            if pid == provider_id:
                cb.reset()
        if provider_id == "eastmoney":
            push2_cooldown_guard.reset()

    def _record_provider_success(
        self, provider_id: str, capability: DataCapability, latency_ms: float
    ) -> None:
        self._get_cap_breaker(provider_id, capability).record_success(latency_ms)
        self._get_breaker(provider_id).record_success(latency_ms)

    def _record_provider_failure(
        self, provider_id: str, capability: DataCapability, err_msg: str
    ) -> None:
        self._get_cap_breaker(provider_id, capability).record_failure(err_msg)
        self._get_breaker(provider_id).record_failure(err_msg)

    async def _invoke_single(
        self,
        provider: BaseDataProvider,
        capability: DataCapability,
        call: Callable[[BaseDataProvider], Awaitable[T]],
        validator: Callable[[T], bool] | None,
        timeout_sec: float,
        *,
        penalize_empty: bool = True,
    ) -> tuple[T, str]:
        cb = self._get_cap_breaker(provider.provider_id, capability)
        was_half_open = cb.state == CircuitState.HALF_OPEN
        if was_half_open and not cb.allow_request():
            raise ProviderUnsupportedError(f"{provider.provider_id} 半开探测进行中，暂让渡次选源")
        start = time.perf_counter()
        try:
            async with self._network_slots:
                result = await asyncio.wait_for(call(provider), timeout=timeout_sec)
            if validator is not None and not validator(result):
                if isinstance(result, list) and len(result) == 0 and not penalize_empty:
                    if was_half_open:
                        cb.release_half_open_probe()
                    raise _EmptyResultError("上游正常响应但返回空结果（标的可能停牌/退市或暂无数据）")
                raise ValueError("上游返回结果为空或未通过完整性校验")
            latency_ms = (time.perf_counter() - start) * 1000.0
            self._record_provider_success(provider.provider_id, capability, latency_ms)
            return result, provider.provider_id
        except ProviderUnsupportedError:
            if was_half_open:
                cb.release_half_open_probe()
            raise
        except _EmptyResultError as exc:
            logger.debug(
                f"数据源空结果移交 [{capability.value}] {provider.provider_id}: {exc}"
            )
            raise
        except asyncio.CancelledError:
            if was_half_open:
                cb.release_half_open_probe()
            raise
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            self._record_provider_failure(provider.provider_id, capability, err_msg)
            logger.warning(
                f"数据源降级 [{capability.value}] {provider.provider_id} 失败: {err_msg}"
            )
            raise

    async def _execute_with_failover(
        self,
        capability: DataCapability,
        call: Callable[[BaseDataProvider], Awaitable[T]],
        validator: Callable[[T], bool] | None = None,
        timeout_sec: float = 6.0,
        hedge_after_sec: float | None = None,
        exclude_ids: set[str] | None = None,
        *,
        penalize_empty: bool = True,
        empty_consensus_limit: int = 0,
        eligible: Callable[[BaseDataProvider], bool] | None = None,
        prefer: Callable[[T, BaseDataProvider], bool] | None = None,
    ) -> tuple[T, str]:
        """沿优先级链路执行故障转移；当启用对冲阈值且首选源慢响应时自动并发唤醒次选异构源竞速。"""
        candidates = [
            p
            for p in self.get_candidates(capability)
            if (not exclude_ids or p.provider_id not in exclude_ids)
            and (eligible is None or eligible(p))
        ]
        if not candidates:
            raise AllProvidersFailedError(f"没有可用于能力 [{capability.value}] 的数据源")

        active_chain = [
            p
            for p in candidates
            if self._get_cap_breaker(p.provider_id, capability).can_attempt()
        ]
        if not active_chain:
            active_chain = candidates

        errors: list[str] = []
        empty_hits = 0
        idx = 0
        n = len(active_chain)

        async def attempt(provider: BaseDataProvider) -> tuple[T, str]:
            result, source = await self._invoke_single(
                provider, capability, call, validator, timeout_sec, penalize_empty=penalize_empty,
            )
            # 命中有效但字段不齐的备选结果时继续搜索，不能把成功响应记作源故障。
            if prefer is not None and not prefer(result, provider):
                raise ProviderUnsupportedError("保留备选结果，继续匹配更完整的数据源")
            return result, source

        while idx < n:
            if empty_consensus_limit > 0 and empty_hits >= empty_consensus_limit:
                raise _EmptyResultError(
                    f"连续 {empty_hits} 个独立数据源均正常返回空结果，判定当前标的暂无活跃行情"
                )
            primary = active_chain[idx]
            # 若存在次选健康源且配置了对冲延迟阈值，采用 Hedged Speculative Execution（含取消清理防孤儿任务）
            if hedge_after_sec is not None and hedge_after_sec > 0 and (idx + 1) < n:
                t_primary = asyncio.create_task(attempt(primary))
                race_pending: set[asyncio.Task[tuple[T, str]]] = {t_primary}
                try:
                    done, _ = await asyncio.wait({t_primary}, timeout=hedge_after_sec)
                    if done:
                        race_pending.discard(t_primary)
                        try:
                            return t_primary.result()
                        except ProviderUnsupportedError:
                            idx += 1
                            continue
                        except _EmptyResultError:
                            empty_hits += 1
                            errors.append(f"{primary.provider_id}(empty)")
                            idx += 1
                            continue
                        except Exception as exc:  # noqa: BLE001
                            errors.append(f"{primary.provider_id}({type(exc).__name__}: {exc})")
                            idx += 1
                            continue

                    # 首选源超过 hedge_after_sec 仍未返回，立即并发唤醒下一顺位异构备源竞速
                    secondary = active_chain[idx + 1]
                    t_secondary = asyncio.create_task(attempt(secondary))
                    race_pending.add(t_secondary)
                    winner_res: tuple[T, str] | None = None

                    while race_pending and winner_res is None:
                        finished, race_pending = await asyncio.wait(
                            race_pending, return_when=asyncio.FIRST_COMPLETED
                        )
                        for fut in finished:
                            try:
                                res_item = fut.result()
                                if winner_res is None:
                                    winner_res = res_item
                            except ProviderUnsupportedError:
                                pass
                            except _EmptyResultError:
                                empty_hits += 1
                                pid = (
                                    primary.provider_id
                                    if fut is t_primary
                                    else secondary.provider_id
                                )
                                errors.append(f"{pid}(empty)")
                            except Exception as exc:  # noqa: BLE001
                                pid = (
                                    primary.provider_id
                                    if fut is t_primary
                                    else secondary.provider_id
                                )
                                errors.append(f"{pid}({type(exc).__name__}: {exc})")

                    if winner_res is not None:
                        return winner_res
                finally:
                    for leftover in race_pending:
                        if not leftover.done():
                            leftover.cancel()
                    if race_pending:
                        await asyncio.gather(*race_pending, return_exceptions=True)

                idx += 2
                continue

            # 单源常规尝试
            try:
                return await attempt(primary)
            except ProviderUnsupportedError:
                idx += 1
            except _EmptyResultError:
                empty_hits += 1
                errors.append(f"{primary.provider_id}(empty)")
                idx += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{primary.provider_id}({type(exc).__name__}: {exc})")
                idx += 1

        if empty_consensus_limit > 0 and empty_hits >= empty_consensus_limit:
            raise _EmptyResultError(
                f"连续 {empty_hits} 个独立数据源均正常返回空结果，判定当前标的暂无活跃行情"
            )
        raise AllProvidersFailedError(
            f"能力 [{capability.value}] 全部免费数据源均失败: {'; '.join(errors)}"
        )

    async def fetch_lhb_list(self, trade_date: date, limit: int | None = None) -> tuple[list[dict], str]:
        """按指定交易日取榜。无数据的休市日不应触发故障熔断。"""
        td = trade_date.isoformat()

        async def load(provider):
            rows = await provider.fetch_lhb_list_by_date_fast(td, limit=limit)
            return [row for row in rows if row.get("trade_date") == td and row.get("symbol")]

        return await self._execute_with_failover(
            DataCapability.DRAGON_TIGER, load, validator=bool, penalize_empty=False,
            eligible=lambda p: hasattr(p, "fetch_lhb_list_by_date_fast"),
        )

    async def fetch_lhb_batch(self, symbols: list[str], trade_date: date, provider_id: str) -> dict[str, dict]:
        """优先按交易日整榜取数，未返回或未通过校验的证券由调用方逐只补采。"""
        provider = self.get_provider(provider_id)
        cap = DataCapability.DRAGON_TIGER
        if not symbols or not hasattr(provider, "fetch_lhb_seat_batch_fast"):
            return {}
        if not self._get_cap_breaker(provider_id, cap).can_attempt():
            return {}

        async def load(p):
            reports = await p.fetch_lhb_seat_batch_fast(symbols, trade_date.isoformat())
            verified = {}
            for symbol in symbols:
                try:
                    verified[symbol] = checked_lhb_detail(reports.get(symbol) or {})
                except (KeyError, TypeError, ValueError, ProviderUnsupportedError):
                    continue
            return verified

        try:
            batch, _ = await self._invoke_single(provider, cap, load, bool, timeout_sec=9.0)
            return batch
        except Exception:  # 整榜接口失败不影响各源单只补采，熔断状态由 _invoke_single 记录。
            return {}

    async def fetch_lhb_details(self, symbol: str, trade_date: date) -> tuple[dict, str]:
        """买卖榜必须来自同一数据源、同一披露周期。单侧中断时整组降级。"""
        async def load(provider):
            detail = await provider.fetch_lhb_seat_details_fast(symbol, trade_date.isoformat())
            return checked_lhb_detail(detail)

        return await self._execute_with_failover(
            DataCapability.DRAGON_TIGER, load, timeout_sec=6.5,
            eligible=lambda p: hasattr(p, "fetch_lhb_seat_details_fast"),
        )

    def _enrich_and_cache_quotes(self, quotes: list[QuoteSnapshot]) -> list[QuoteSnapshot]:
        """跨源字段富化并刷新最近有效盘口字典（补全 TDX/新浪不含的动态 PE/PB/市值/换手率与中文简称）。"""
        now = time.monotonic()
        today_cn = trading_calendar.today_cn()
        tdx_prov = self.get_provider("tdx", enabled_only=False)
        new_names: dict[str, str] = {}

        effective = trading_calendar.effective_quote_datetime()
        for q in quotes:
            # 核心指数按展示精度统一昨收、现价与涨跌口径。保留股票、基金等原始报价精度。
            if (q.symbol in CORE_INDICES and q.price > 0 and q.prev_close > 0
                    and math.isfinite(q.price) and math.isfinite(q.prev_close)):
                tick = Decimal("0.01")
                price = Decimal(str(q.price)).quantize(tick, rounding=ROUND_HALF_UP)
                previous = Decimal(str(q.prev_close)).quantize(tick, rounding=ROUND_HALF_UP)
                if previous > 0 and price > 0:
                    q.price, q.prev_close = float(price), float(previous)
                    q.change = float(price - previous)
                    q.pct_chg = float(((price - previous) * 100 / previous).quantize(tick, rounding=ROUND_HALF_UP))
            if q.symbol in CORE_INDICES and q.updated_at.tzinfo is not None:
                # 保留供应商原始成交凭据，接收时间不可覆盖休市时段的最后有效报价。
                q.updated_at = min(q.updated_at, effective)
            if q.name and q.name != q.symbol and not q.name.isdigit():
                new_names[q.symbol] = q.name

            prev_entry = self._last_quotes.get(q.symbol)
            if prev_entry is not None and (now - prev_entry[0]) < 1800.0:
                prev_q = prev_entry[1]
                prev_dt = prev_q.updated_at
                prev_date = prev_dt.astimezone(CN_TZ).date() if prev_dt.tzinfo else prev_dt.date()
                # W1-20：跨源字段补全严格限定同交易日，杜绝将昨日换手率/量比嫁接到今日开盘快照
                quote_date = q.updated_at.astimezone(CN_TZ).date() if q.updated_at.tzinfo else q.updated_at.date()
                if prev_date == quote_date == today_cn:
                    if (not q.name or q.name == q.symbol) and prev_q.name and prev_q.name != q.symbol:
                        q.name = prev_q.name
                    if q.pe_ttm is None and prev_q.pe_ttm is not None:
                        q.pe_ttm = prev_q.pe_ttm
                    if q.pb is None and prev_q.pb is not None:
                        q.pb = prev_q.pb
                    if q.total_mv is None and prev_q.total_mv is not None:
                        q.total_mv = prev_q.total_mv
                    if q.circ_mv is None and prev_q.circ_mv is not None:
                        q.circ_mv = prev_q.circ_mv
                    if q.turnover_rate is None and prev_q.turnover_rate is not None:
                        q.turnover_rate = prev_q.turnover_rate
                    if q.volume_ratio is None and prev_q.volume_ratio is not None:
                        q.volume_ratio = prev_q.volume_ratio
                    if (
                        not q.has_orderbook
                        and prev_q.has_orderbook
                        and (now - prev_entry[0]) < 30.0
                    ):
                        q.bids = prev_q.bids
                        q.asks = prev_q.asks
                        q.bid1_price = prev_q.bid1_price
                        q.ask1_price = prev_q.ask1_price
                        q.committee_ratio = prev_q.committee_ratio
                        q.outer_vol = prev_q.outer_vol
                        q.inner_vol = prev_q.inner_vol
                        if q.auction_unmatched_bid_lots is None and q.auction_unmatched_ask_lots is None:
                            q.auction_unmatched_bid_lots = prev_q.auction_unmatched_bid_lots
                            q.auction_unmatched_ask_lots = prev_q.auction_unmatched_ask_lots
                        q.has_orderbook = True

            self._last_quotes[q.symbol] = (now, q)

        if new_names and tdx_prov is not None and hasattr(tdx_prov, "register_names"):
            tdx_prov.register_names(new_names)

        # 控制内存字典规模上限
        if len(self._last_quotes) > 7000:
            cutoff = now - 1800.0
            stale_keys = [k for k, (ts, _) in self._last_quotes.items() if ts < cutoff]
            for k in stale_keys:
                self._last_quotes.pop(k, None)

        return quotes

    async def fetch_turnovers(self, quotes: list[QuoteSnapshot], day: date) -> list[TurnoverRecord]:
        """仅盘后作业拉取第二来源和整板披露。单项失败时不阻塞其余交易所或改写行情。"""
        markets = {q.symbol[-2:] for q in quotes}
        public = DataCapability.CLOSE_DISCLOSURE
        spot = DataCapability.SPOT_QUOTE

        async def load(provider: BaseDataProvider, cap: DataCapability):
            pid = provider.provider_id
            if not self._get_cap_breaker(pid, cap).can_attempt():
                return []
            if cap == public:
                codes = []

                async def fetch(p):
                    rows = await p.fetch_close_disclosure(day)
                    if len({(r.symbol, r.segment) for r in rows}) != len(rows) or any(
                        r.source != pid or r.trade_date != day or r.segment not in ("daily_total", "block")
                        or not r.symbol.endswith("." + p.disclosure_market) for r in rows
                    ):
                        raise ValueError("盘后披露重复或与日期、来源、交易所不符")
                    return rows
            else:
                codes = sorted(
                    q.symbol for q in quotes if q.symbol[-2:] in provider.precise_turnover_markets
                    and q.turnover_scope and ((q.volume_step or 1) > 1 or (q.amount_step or 0.01) > 0.01)
                )
                if not codes:
                    return []

                async def fetch(p):
                    if p.settled_turnover_markets:
                        rows = await p.fetch_settled_turnovers(codes, day)
                    else:
                        rows = await p.fetch_spot_quotes(codes)
                    if len({r.symbol for r in rows}) != len(rows) or any(r.source != pid for r in rows):
                        raise ValueError("盘后行情来源不符或重复")
                    return rows

            async def request():
                rows, _ = await self._invoke_single(provider, cap, fetch, None, timeout_sec=12.0)
                return rows

            try:
                return await self._settled_closes.get_or_swr(
                    f"disclosed:{cap}:{pid}:{day}:{','.join(codes)}", request,
                    ttl_seconds=120, stale_ttl_seconds=0,
                )
            except Exception as exc:
                logger.warning("盘后辅助核验暂不可用 {} {} {}", pid, cap, type(exc).__name__)
                return []

        sources = [load(p, public) for p in self.get_candidates(public) if p.disclosure_market in markets]
        precision = [load(p, spot) for p in self.get_candidates(spot) if p.precise_turnover_markets]
        groups = await asyncio.gather(*sources, *precision)
        disclosures = [r for group in groups[:len(sources)] for r in group]
        precise = [q for group in groups[len(sources):] for q in group]
        return await asyncio.to_thread(merge_turnovers, quotes, day, precise, disclosures)

    async def _align_daily_turnovers(
        self, quotes: list[QuoteSnapshot], source: str, target: date | None = None,
    ) -> tuple[list[QuoteSnapshot], str]:
        """只接受同日同价的交易所收盘行情。沪市保留竞价口径，北交所核实含大宗的总额。"""
        if not any(q.turnover_scope == "auction_only" for q in quotes):
            return quotes, source
        closed = latest_closed_trading_day()
        if target is not None and target != closed:
            return quotes, source
        target = closed
        pending = {q.symbol: q for q in quotes if q.needs_turnover_check(target)}
        if not pending:
            return quotes, source

        cap = DataCapability.SPOT_QUOTE
        resolved = {}
        sources = source.split("+")
        for provider in self.get_candidates(cap):
            markets = provider.settled_turnover_markets
            if not markets or not self._get_cap_breaker(provider.provider_id, cap).can_attempt():
                continue
            codes = sorted(s for s in pending if s not in resolved and s.split(".")[-1] in markets)
            if not codes:
                continue

            async def load(p=provider, batch=codes):
                rows, _ = await self._invoke_single(
                    p, cap, lambda pub: pub.fetch_settled_turnovers(batch, target), bool,
                    timeout_sec=9.0 if len(batch) > 3 else 3.0, penalize_empty=False,
                )
                if len({q.symbol for q in rows}) != len(rows):
                    raise ValueError("交易所收盘行情重复")
                return {q.symbol: q for q in rows}

            try:
                refs = await self._settled_closes.get_or_swr(
                    f"turnover:{provider.provider_id}:{target}:{','.join(codes)}", load,
                    ttl_seconds=120, stale_ttl_seconds=0,
                )
            except Exception as exc:
                logger.debug(f"收盘量额暂未核实 {provider.provider_id}: {exc}")
                continue
            for symbol in codes:
                current, ref = pending[symbol], refs.get(symbol)
                scope = "daily_total" if symbol.endswith(".BJ") else "auction_only"
                if (
                    not ref or ref.source != provider.provider_id or ref.turnover_scope != scope
                    or ref.turnover_published_at is None
                    or ref.updated_at.tzinfo is None or ref.updated_at.astimezone(CN_TZ).date() != target
                    or not all(getattr(ref, field) == getattr(current, field) for field in (
                        "price", "prev_close", "open", "high", "low",
                    ))
                    or not (ref.volume >= current.volume >= 0 and ref.amount >= current.amount >= 0)
                    or not (math.isfinite(ref.volume) and math.isfinite(ref.amount))
                    or (ref.volume == 0) != (ref.amount == 0)
                ):
                    continue
                combined = current.model_copy(update={
                    "volume": ref.volume, "amount": ref.amount, "turnover_scope": scope,
                    "volume_step": ref.volume_step, "amount_step": ref.amount_step,
                    "source": f"{current.source}+{provider.provider_id}",
                    "turnover_published_at": ref.turnover_published_at,
                })
                if not combined.is_final_for(target):
                    continue
                resolved[symbol] = combined
                if provider.provider_id not in sources:
                    sources.append(provider.provider_id)
        return [resolved.get(q.symbol, q) for q in quotes], "+".join(sources)

    async def _align_closing_quotes(
        self, quotes: list[QuoteSnapshot], source: str, accept: Callable[[QuoteSnapshot], bool] | None = None,
    ) -> tuple[list[QuoteSnapshot], str]:
        """单标的和批量报价共享量额口径，另对核心指数核对交易所整行。"""
        quotes, source = await self._align_daily_turnovers(quotes, source)
        if not any(q.symbol in CORE_INDICES for q in quotes) or trading_calendar.is_market_live():
            return quotes, source
        target = trading_calendar.latest_completed_trading_day()
        cap = DataCapability.SPOT_QUOTE
        publishers = [
            p for p in self.get_candidates(cap)
            if p.published_indices and p.has_exchange_time and self._get_cap_breaker(p.provider_id, cap).can_attempt()
        ]
        if not publishers:
            return quotes, source

        async def resolve(q: QuoteSnapshot) -> QuoteSnapshot:
            publisher = next((p for p in publishers if q.symbol in p.published_indices), None)
            if not publisher or q.source == publisher.provider_id or not q.is_final_for(target):
                return q

            async def load() -> QuoteSnapshot:
                rows, _ = await self._invoke_single(
                    publisher, cap, lambda p: p.fetch_spot_quotes([q.symbol]), bool, 2.5,
                )
                for row in rows:
                    if (
                        row.symbol == q.symbol and row.source == publisher.provider_id and row.is_final_for(target)
                        and row.volume > 0 and row.amount > 0
                    ):
                        return row
                raise ProviderUnsupportedError("交易所指数尚无完整终盘记录")

            try:
                ref = await self._settled_closes.get_or_swr(
                    f"{publisher.provider_id}:{q.symbol}:{target}", load, ttl_seconds=120, stale_ttl_seconds=0,
                )
            except Exception as exc:
                logger.debug(f"指数终盘核对跳过 {q.symbol}: {exc}")
                return q
            if accept and not accept(ref):
                return q
            if _index_prices_match(q, ref) and _index_totals_differ(q, ref, publisher):
                return ref.model_copy(deep=True)
            return q

        resolved = await asyncio.gather(*(resolve(q) for q in quotes))
        if any(a is not b for a, b in zip(quotes, resolved, strict=True)):
            source = "+".join(dict.fromkeys(q.source or source for q in resolved))
        return resolved, source

    async def _mixed_exchange_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        """仅在跨市场主链全部失败时分市场补取，避免单个交易所抢先截断混合报价。"""
        if len(symbols) > 23:
            return []
        requested = [normalize_symbol(s) for s in symbols]
        if len({s.exchange for s in requested}) < 2:
            return []

        async def load(provider_id: str, market: str) -> list[QuoteSnapshot]:
            subset = [s.standard for s in requested if s.exchange.value == market]
            provider = self.get_provider(provider_id)
            cap = DataCapability.SPOT_QUOTE
            if not subset or not provider or not self._get_cap_breaker(provider_id, cap).can_attempt():
                return []
            try:
                quotes, _ = await self._invoke_single(
                    provider, cap, lambda p: p.fetch_spot_quotes(subset), bool, 3.0,
                )
                return quotes
            except Exception as exc:
                logger.debug(f"交易所分市场补取跳过 {provider_id}: {exc}")
                return []

        sh, sz = await asyncio.gather(load("sse", "SH"), load("szse", "SZ"))
        by_symbol = {q.symbol: q for q in sh + sz}
        return [by_symbol[s.standard] for s in requested if s.standard in by_symbol]

    async def fetch_spot_quotes(
        self, symbols: list[str], *, require_orderbook: bool = False
    ) -> tuple[list[QuoteSnapshot], str]:
        """批量获取实时行情快照（含并发单飞合并、1.1s 对冲竞速与瞬断最近有效快照兜底；可选强制要求五档盘口源）。"""
        if not symbols:
            return [], "none"
        # 重复代码不应触发大批量扫描或使五档请求走错路由。
        canonical_syms = list(dict.fromkeys(symbols))
        if len(canonical_syms) > 200:
            return await self.fetch_full_market_snapshot(canonical_syms)
        dedup_key = f"{','.join(sorted(canonical_syms))}{':ob' if require_orderbook else ''}"
        inflight = self._spot_inflight.get(dedup_key)
        if inflight is not None and not inflight.done():
            return await asyncio.shield(inflight)

        async def _do_fetch() -> tuple[list[QuoteSnapshot], str]:
            try:
                if require_orderbook:
                    try:
                        quotes, src = await self._execute_with_failover(
                            DataCapability.SPOT_QUOTE,
                            lambda p: p.fetch_spot_quotes(canonical_syms),
                            validator=lambda res: len(res) > 0,
                            timeout_sec=4.5,
                            hedge_after_sec=1.2,
                            exclude_ids={"fuyao", "akshare", "sse", "bse"},
                            penalize_empty=False,
                            empty_consensus_limit=2,
                        )
                        quotes, src = await self._align_closing_quotes(quotes, src)
                        return self._enrich_and_cache_quotes(quotes), src
                    except _EmptyResultError:
                        return [], "empty_verified"
                    except AllProvidersFailedError:
                        # 全部五档源瞬时不可用时回退全源链路，确保至少拿到现价
                        pass
                quotes, src = await self._execute_with_failover(
                    DataCapability.SPOT_QUOTE,
                    lambda p: p.fetch_spot_quotes(canonical_syms),
                    validator=lambda res: len(res) > 0,
                    timeout_sec=4.5,
                    hedge_after_sec=1.2,
                    penalize_empty=False,
                    empty_consensus_limit=2,
                )
                quotes, src = await self._align_closing_quotes(quotes, src)
                return self._enrich_and_cache_quotes(quotes), src
            except _EmptyResultError:
                # 连续双源均正常响应为空（标的停牌/退市/无效代码），直接返回空不误杀熔断器
                return [], "empty_verified"
            except AllProvidersFailedError:
                exchange_quotes = await self._mixed_exchange_quotes(canonical_syms)
                now = time.monotonic()
                cached_hits = [
                    self._last_quotes[s][1]
                    for s in symbols
                    if s in self._last_quotes and (now - self._last_quotes[s][0]) < 900.0
                ]
                if exchange_quotes:
                    fresh = self._enrich_and_cache_quotes(exchange_quotes)
                    seen = {q.symbol for q in fresh}
                    return fresh + [q for q in cached_hits if q.symbol not in seen], "exchange_fallback"
                if cached_hits:
                    logger.warning("全部外部实时源瞬时受限，回退内存最近有效盘口快照")
                    return cached_hits, "memory_last_good"
                raise
            finally:
                self._spot_inflight.pop(dedup_key, None)

        task = asyncio.create_task(_do_fetch())
        # 自选首屏可以先结束等待，仍需接收共享行情任务随后可能产生的异常。
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        self._spot_inflight[dedup_key] = task
        return await asyncio.shield(task)

    async def fetch_verified_spot_quotes(
        self, symbols: list[str], *, accept: Callable[[QuoteSnapshot], bool], min_verified: int = 1,
    ) -> tuple[list[QuoteSnapshot], str]:
        """优先选满足覆盖要求的单一来源。全不达标时返回覆盖最多的真实样本供业务降级。"""
        requested = set(symbols)
        if not requested:
            return [], "none"

        pending: dict[str, QuoteSnapshot] = {}
        day = latest_closed_trading_day()
        best: tuple[list[QuoteSnapshot], str] = ([], "")

        def enough(rows: list[QuoteSnapshot], provider: BaseDataProvider) -> bool:
            nonlocal best
            if len(rows) >= min_verified:
                return True
            if len(rows) > len(best[0]):
                best = rows, provider.provider_id
            return False

        async def load(provider: BaseDataProvider) -> list[QuoteSnapshot]:
            verified = {}
            for q in await provider.fetch_spot_quotes(symbols):
                if q.symbol not in requested:
                    continue
                if accept(q):
                    previous = verified.get(q.symbol)
                    if previous is None or previous.exchange_timestamp is None or (
                        q.exchange_timestamp and q.exchange_timestamp > previous.exchange_timestamp
                    ):
                        verified[q.symbol] = q
                elif q.needs_turnover_check(day):
                    pending.setdefault(q.symbol, q)
            if not verified:
                # 未核实的记录不能阻止后续来源提供完整报价。
                raise ProviderUnsupportedError("没有符合时效要求的行情")
            return list(verified.values())

        try:
            quotes, source = await self._execute_with_failover(
                DataCapability.SPOT_QUOTE,
                load,
                timeout_sec=4.5,
                hedge_after_sec=1.1,
                eligible=lambda p: p.has_exchange_time is not False,
                prefer=enough,
            )
        except AllProvidersFailedError:
            if not pending and not best[0]:
                raise
            quotes, source = best
        known = {q.symbol for q in quotes}
        quotes.extend(q for s, q in pending.items() if s not in known)
        if pending:
            source = "+".join(dict.fromkeys(q.source for q in quotes))
        quotes, source = await self._align_closing_quotes(quotes, source, accept)
        verified = [q for q in quotes if accept(q)]
        if not verified:
            raise AllProvidersFailedError("未取得符合要求的行情")
        if pending:
            source = "+".join(dict.fromkeys(s for q in verified for s in q.source.split("+")))
        return verified, source

    async def fetch_full_market_snapshot(
        self, symbols: list[str], *, required_session: date | None = None
    ) -> tuple[list[QuoteSnapshot], str]:
        """只有满足所请求证券的最低覆盖要求才采用，收盘落库另要求可核实日期与时刻。"""
        scan = MarketScan(symbols, required_session)
        if not scan.requested:
            return [], "none"
        codes = list(scan.requested)
        try:
            quotes, src = await self._execute_with_failover(
                DataCapability.SPOT_QUOTE,
                lambda provider: scan.load(provider, codes),
                validator=scan.covered,
                timeout_sec=12.0 if required_session else 10.0,
                hedge_after_sec=1.8,
                eligible=scan.supports_request,
            )
        except AllProvidersFailedError:
            if required_session or len(scan.groups) < 2:
                raise
            await self._recover_markets(scan)
            quotes = [q for rows in scan.complete.values() for q in rows]
            src = "+".join(sorted({q.source for q in quotes}))
        quotes, src = await self._align_daily_turnovers(quotes, src, required_session)
        if required_session:
            quotes = [q for q in quotes if q.is_final_for(required_session)]
            if not scan.covered(quotes):
                raise AllProvidersFailedError("已核实的收盘行情未达到分市场归档覆盖要求")
        return self._enrich_and_cache_quotes(quotes), src

    async def _recover_markets(self, scan: MarketScan) -> None:
        """只向覆盖缺失市场的局部源补取，跳过已经尝试过的全市场源。"""
        cap = DataCapability.SPOT_QUOTE
        providers = [p for p in self.get_candidates(cap) if not scan.supports_request(p)]
        missing = {
            market: [
                p for p in providers
                if market in p.scan_markets
                and (p.scan_limit is None or len(codes) <= p.scan_limit)
                and self._get_cap_breaker(p.provider_id, cap).can_attempt()
            ]
            for market, codes in scan.groups.items() if market not in scan.complete
        }
        for market, candidates in missing.items():
            if not candidates:
                raise AllProvidersFailedError(f"{market} 市场缺少可用补偿源")
        for market, candidates in missing.items():
            for provider in candidates:
                try:
                    rows, _ = await self._invoke_single(
                        provider, cap,
                        lambda p, batch=scan.groups[market]: scan.load(p, batch),
                        lambda result, n=scan.minimum[market]: len(result) >= n,
                        timeout_sec=10.0,
                    )
                except Exception as exc:
                    logger.debug(f"{market} 补偿源 {provider.provider_id} 未通过: {exc}")
                    continue
                scan.complete[market] = rows
                break
            else:
                raise AllProvidersFailedError(f"{market} 市场补偿未达到覆盖要求")

    @staticmethod
    def _select_index_bars(
        candidates: list[tuple[list[DailyBar], BaseDataProvider]],
    ) -> tuple[list[DailyBar], str]:
        """优先同日精确量价。仅在同一标的同日、量价相符时补齐缺失的真实成交额。"""
        symbol = candidates[0][0][0].symbol
        supplements = [(rows, p) for rows, p in candidates if symbol in p.supplemental_indices]
        ordinary = [(rows, p) for rows, p in candidates if symbol not in p.supplemental_indices]
        if not ordinary:
            ordinary, supplements = supplements, []
        candidates = sorted(
            ordinary, key=lambda item: (item[0][-1].trade_date, -item[1].index_volume_step, len(item[0])),
            reverse=True,
        )
        bars, primary = candidates[0]
        result = list(bars)
        sources = [primary.provider_id]
        # 交易所窗口可能短于行情源。按日期补缺，冲突时整行替换，窗口外保留原序列。
        for other, provider in candidates[1:]:
            if symbol not in provider.published_indices:
                continue
            by_date = {b.trade_date: b for b in result}
            used = False
            for ref in other:
                if ref.symbol != symbol or ref.volume <= 0 or (ref.amount or 0) <= 0:
                    continue
                bar = by_date.get(ref.trade_date)
                if bar is None or (_index_prices_match(bar, ref) and _index_totals_differ(bar, ref, provider)):
                    by_date[ref.trade_date] = ref
                    used = True
            if used:
                result = [by_date[d] for d in sorted(by_date)]
                sources.append(provider.provider_id)
        # 成交量精确的日线可能不含成交额，补值时按金额披露精度独立选源。
        for other, provider in sorted(candidates[1:], key=lambda pair: pair[1].index_amount_step):
            by_date = {b.trade_date: b for b in other if (b.amount or 0) > 0}
            tolerance = max(primary.index_volume_step, provider.index_volume_step)
            used = False
            for i, bar in enumerate(result):
                if (bar.amount or 0) > 0 or bar.volume <= 0:
                    continue
                ref = by_date.get(bar.trade_date)
                if (
                    ref and ref.volume > 0 and abs(bar.volume - ref.volume) <= tolerance
                    and _index_prices_match(bar, ref)
                ):
                    result[i] = bar.model_copy(update={"amount": ref.amount})
                    used = True
            if used and provider.provider_id not in sources:
                sources.append(provider.provider_id)
        # 低精度历史备源仅在更优来源缺日或缺额时参与，不覆盖已核验的整行。
        if supplements:
            records = {b.trade_date: b for b in result}
            witnesses = [({b.trade_date: b for b in series}, p) for series, p in candidates]
            for series, provider in supplements:
                used = False
                for ref in series:
                    if ref.symbol != symbol or ref.volume <= 0 or (ref.amount or 0) <= 0:
                        continue
                    current = records.get(ref.trade_date)
                    if current is not None:
                        if (current.amount or 0) > 0 or not _index_prices_match(current, ref):
                            continue
                        # 优先用原序列核实股数。统计范围有差异时额外要求另一来源当日量、额同时吻合。
                        if not any(
                            _index_totals_agree(proof, ref, other, provider)
                            for mapping, other in witnesses
                            if (proof := mapping.get(ref.trade_date)) is not None
                            and (other is primary or (proof.amount or 0) > 0)
                        ):
                            continue
                    records[ref.trade_date] = ref
                    used = True
                if used:
                    sources.append(provider.provider_id)
            result = [records[d] for d in sorted(records)]
        return result, "+".join(sources)

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[list[DailyBar], str]:
        """获取个股/ETF 或指数的历史日 K 线（并发单飞去重 + 1.8s 对冲竞速 + 自动降级；指数优先含真实成交额源）。"""
        dedup_key = f"{symbol}:{start_date.isoformat()}:{end_date.isoformat()}:{int(is_index)}:{adjust}"
        inflight = self._daily_inflight.get(dedup_key)
        if inflight is not None and not inflight.done():
            return await asyncio.shield(inflight)

        cap = DataCapability.INDEX_DAILY_BAR if is_index else DataCapability.DAILY_BAR

        alternates: list[tuple[list[DailyBar], BaseDataProvider]] = []

        publishers = {
            p.provider_id for p in self.get_candidates(cap)
            if symbol in p.published_indices and self._get_cap_breaker(p.provider_id, cap).can_attempt()
        } if is_index else set()
        complete = False

        def prefer_index(bars: list[DailyBar], provider: BaseDataProvider) -> bool:
            nonlocal complete
            alternates.append((bars, provider))
            publishers.discard(provider.provider_id)
            if (
                (symbol in provider.published_indices or (
                    provider.index_volume_step == 1 and provider.index_amount_step == 1
                ))
                and _full_index_window(symbol, bars, start_date, end_date)
            ):
                complete = True
            return complete and not publishers

        async def _do_daily() -> tuple[list[DailyBar], str]:
            try:
                result = await self._execute_with_failover(
                    cap,
                    lambda p: p.fetch_daily_bars(
                        symbol, start_date, end_date, is_index=is_index, adjust=adjust
                    ),
                    validator=bool,
                    timeout_sec=6.5,
                    hedge_after_sec=1.8,
                    penalize_empty=not is_index,
                    prefer=prefer_index if is_index else None,
                )
                return self._select_index_bars(alternates) if alternates else result
            except AllProvidersFailedError:
                if not alternates:
                    raise
                return self._select_index_bars(alternates)
            finally:
                self._daily_inflight.pop(dedup_key, None)

        task = asyncio.create_task(_do_daily())
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        self._daily_inflight[dedup_key] = task
        return await asyncio.shield(task)

    async def _align_batch_indices(
        self, batch: dict[str, list[DailyBar]], primary: BaseDataProvider, start: date, end: date,
    ) -> tuple[dict[str, list[DailyBar]], str]:
        """原生批量历史接口同样遵守单标的指数核对规则。"""
        cap = DataCapability.INDEX_DAILY_BAR
        checks = [
            p for p in self.get_candidates(cap)
            if p is not primary and (p.published_indices or p.supplemental_indices)
            and self._get_cap_breaker(p.provider_id, cap).can_attempt()
        ]
        if not checks:
            return batch, primary.provider_id

        async def align(symbol: str) -> tuple[str, list[DailyBar], str]:
            candidates = [(batch[symbol], primary)]
            rows, used = batch[symbol], primary.provider_id
            for provider in checks:
                if symbol not in provider.published_indices:
                    if symbol not in provider.supplemental_indices or _full_index_window(symbol, rows, start, end):
                        continue
                try:
                    refs, _ = await self._invoke_single(
                        provider, cap,
                        lambda p: p.fetch_daily_bars(symbol, start, end, is_index=True, adjust="none"),
                        bool, 5.0, penalize_empty=False,
                    )
                except Exception as exc:
                    logger.debug(f"批量指数核对跳过 {symbol} {provider.provider_id}: {exc}")
                    continue
                candidates.append((refs, provider))
                rows, used = self._select_index_bars(candidates)
            return symbol, rows, used

        symbols = [
            sym for sym, rows in batch.items() if rows and any(
                sym in p.published_indices or sym in p.supplemental_indices for p in checks
            )
        ]
        result = dict(batch)
        sources = [primary.provider_id]
        for symbol, rows, used in await asyncio.gather(*(align(s) for s in symbols)):
            result[symbol] = rows
            sources.extend(used.split("+"))
        return result, "+".join(dict.fromkeys(sources))

    async def fetch_daily_bars_batch(
        self,
        symbols: list[str],
        start_date: date,
        end_date: date,
        *,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[dict[str, list[DailyBar]], str]:
        """优先通过原生支持批量历史 K 线的数据源（如扶摇 `historical-batch`）一次拉取多只标的日线。"""
        if not symbols:
            return {}, "none"
        cap = DataCapability.INDEX_DAILY_BAR if is_index else DataCapability.DAILY_BAR
        candidates = [
            p
            for p in self.get_candidates(cap)
            if type(p).fetch_daily_bars_batch is not BaseDataProvider.fetch_daily_bars_batch
            and self._get_cap_breaker(p.provider_id, cap).can_attempt()
        ]
        if not candidates:
            return {}, "none"

        for provider in candidates:
            start = time.perf_counter()
            try:
                batch_map = await asyncio.wait_for(
                    provider.fetch_daily_bars_batch(
                        symbols,
                        start_date,
                        end_date,
                        is_index=is_index,
                        adjust=adjust,
                    ),
                    timeout=max(8.0, min(20.0, 2.5 + len(symbols) * 0.25)),
                )
                if batch_map:
                    latency_ms = (time.perf_counter() - start) * 1000.0
                    self._record_provider_success(provider.provider_id, cap, latency_ms)
                    if is_index:
                        return await self._align_batch_indices(batch_map, provider, start_date, end_date)
                    return batch_map, provider.provider_id
            except ProviderUnsupportedError:
                continue
            except Exception as exc:  # noqa: BLE001
                err_msg = f"{type(exc).__name__}: {exc}"
                self._record_provider_failure(provider.provider_id, cap, err_msg)
                logger.debug(
                    f"批量历史日线 [{cap.value}] {provider.provider_id} 降级至单票通道: {err_msg}"
                )
        return {}, "none"

    async def fetch_historical_minutes(
        self, symbol: str, trade_date: date, *, is_index: bool = False
    ) -> tuple[list[dict[str, Any]], str]:
        """历史归档与当日分时使用独立能力，禁止用最新行情填补缺失日。"""
        prefix = trade_date.isoformat()
        return await self._execute_with_failover(
            DataCapability.HISTORICAL_MINUTES,
            lambda p: p.fetch_historical_minutes(symbol, trade_date, is_index=is_index),
            validator=lambda rows: bool(rows) and all(str(r["time"])[:10] == prefix for r in rows),
            penalize_empty=False,
        )

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[list[dict[str, Any]], str]:
        """获取分时(1m含VWAP)或分钟/周/月多周期 K 线（并发单飞合并 + 热点短缓存 + 分时单点残缺自动降级）。"""
        eff_day = trading_calendar.effective_data_trading_day().isoformat()
        # 午休与连续竞价的缓存时长不同，不能让静态午休数据跨进午盘。
        session = trading_calendar.get_session().value if period == "1m" else ""
        cache_key = f"{eff_day}:{session}:{symbol}:{period}:{count}:{int(is_index)}:{adjust}"
        now_mono = time.monotonic()
        cached = self._period_cache.get(cache_key)
        if cached is not None:
            exp_ts, c_rows, c_src = cached
            if now_mono < exp_ts:
                return list(c_rows), c_src
            self._period_cache.pop(cache_key, None)

        inflight = self._period_inflight.get(cache_key)
        if inflight is not None and not inflight.done():
            rows_sf, src_sf = await asyncio.shield(inflight)
            return list(rows_sf), src_sf

        async def _do_period() -> tuple[list[dict[str, Any]], str]:
            try:
                res_rows: list[dict[str, Any]]
                res_src: str
                if period == "1m":
                    from datetime import datetime
                    from datetime import time as dt_time

                    now_t = datetime.now(CN_TZ).time()
                    # W1-20：仅交易日开盘前 15 分钟内允许 <15 根分时，其余时段（含盘后与非交易日）要求至少 15 根防止残缺孤点异常
                    min_len = (
                        1
                        if (trading_calendar.is_trading_day() and dt_time(9, 25) <= now_t <= dt_time(9, 46))
                        else 15
                    )
                    try:
                        res_rows, res_src = await self._execute_with_failover(
                            DataCapability.PERIOD_BAR,
                            lambda p: p.fetch_period_bars(
                                symbol, period=period, count=count, is_index=is_index, adjust=adjust
                            ),
                            validator=lambda res: len(res) >= min_len,
                            timeout_sec=6.0,
                            hedge_after_sec=2.0,
                        )
                    except AllProvidersFailedError:
                        res_rows, res_src = await self._execute_with_failover(
                            DataCapability.PERIOD_BAR,
                            lambda p: p.fetch_period_bars(
                                symbol, period=period, count=count, is_index=is_index, adjust=adjust
                            ),
                            validator=lambda res: len(res) > 0,
                            timeout_sec=6.0,
                            hedge_after_sec=2.0,
                        )
                else:
                    res_rows, res_src = await self._execute_with_failover(
                        DataCapability.PERIOD_BAR,
                        lambda p: p.fetch_period_bars(
                            symbol, period=period, count=count, is_index=is_index, adjust=adjust
                        ),
                        validator=lambda res: len(res) > 0,
                        timeout_sec=6.0,
                        hedge_after_sec=2.0,
                    )

                if res_rows:
                    is_live = trading_calendar.is_market_live()
                    if period == "1m":
                        ttl = 8.0 if is_live else 180.0
                    elif period in ("5m", "15m", "30m", "60m"):
                        ttl = 25.0 if is_live else 180.0
                    else:
                        ttl = 300.0
                    ts_now = time.monotonic()
                    self._period_cache[cache_key] = (ts_now + ttl, list(res_rows), res_src)
                    if len(self._period_cache) > 1200:
                        expired = [k for k, (e, _, _) in self._period_cache.items() if e <= ts_now]
                        for k in expired:
                            self._period_cache.pop(k, None)
                        if len(self._period_cache) > 1200:
                            for k in list(self._period_cache.keys())[:200]:
                                self._period_cache.pop(k, None)
                return res_rows, res_src
            finally:
                self._period_inflight.pop(cache_key, None)

        task = asyncio.create_task(_do_period())
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        self._period_inflight[cache_key] = task
        rows_out, src_out = await asyncio.shield(task)
        return list(rows_out), src_out

    async def fetch_intraday_ticks(self, symbol: str, limit: int, day: date) -> tuple[IntradayTape, str]:
        """同一批分笔必须倒序。不将无日期、无金额的参考价量当成正式成交。"""
        def valid(tape: IntradayTape) -> bool:
            if tape.symbol != symbol or len(tape.items) > limit:
                return False
            if any(a.time < b.time for a, b in zip(tape.items, tape.items[1:], strict=False)):
                return False
            if tape.trade_date is None:
                return bool(tape.items) and all(t.amount is None for t in tape.items)
            return tape.trade_date == day and all(t.amount is not None for t in tape.items)

        return await self._execute_with_failover(
            DataCapability.INTRADAY_TICKS, lambda p: p.fetch_intraday_ticks(symbol, limit),
            validator=valid, timeout_sec=3.5,
        )

    async def fetch_security_list(self) -> tuple[list[SecurityInfo], str]:
        """并行核验交易所在市名单。按市场补缺，不用含已退市证券的历史字典充当全市场。"""
        cap = DataCapability.SECURITY_LIST

        async def venue(market: str):
            try:
                rows, source = await self._execute_with_failover(
                    cap, lambda p: p.fetch_security_list(),
                    validator=lambda group: valid_listing_group(market, group),
                    eligible=lambda p: p.listing_market == market, timeout_sec=15.0,
                )
            except AllProvidersFailedError:
                return [], ""
            return [r.model_copy(update={"listing_source": source}) for r in rows], source

        groups = await asyncio.gather(*(venue(m) for m in LISTING_MARKETS))
        items = [r for group, _ in groups for r in group]
        sources = [src for _, src in groups if src]
        missing = set(LISTING_MARKETS).difference(r.exchange for r in items)
        if missing:
            fallback, source = await self._supplement_listings(missing)
            items.extend(fallback)
            sources.append(source)
        tdx_prov = self.get_provider("tdx", enabled_only=False)
        if tdx_prov is not None and hasattr(tdx_prov, "register_names"):
            tdx_prov.register_names({it.symbol: it.name for it in items if it.name})
        return items, "+".join(sources)

    async def _supplement_listings(self, missing: set[str]) -> tuple[list[SecurityInfo], str]:
        """名称字典只有取得当日交易时段的独立报价后才可参与补缺，绝不以成交量过滤停牌股。"""
        cap = DataCapability.SECURITY_LIST

        def complete(group: list[SecurityInfo]) -> bool:
            return all(valid_listing_group(m, [r for r in group if r.exchange == m]) for m in missing)

        async def subset(provider: BaseDataProvider):
            rows = await provider.fetch_security_list()
            return [
                r.model_copy(update={"listing_source": None}) for r in rows
                if r.exchange in missing and normalize_symbol(r.symbol).is_a_share
            ]

        def timed(p: BaseDataProvider) -> bool:
            return p.has_exchange_time is True and missing.issubset(p.scan_markets)

        if any(timed(p) for p in self.get_candidates(DataCapability.SPOT_QUOTE)):
            try:
                raw, dictionary = await self._execute_with_failover(
                    cap, subset, validator=complete, timeout_sec=9.0,
                    eligible=lambda p: p.includes_inactive_securities,
                )
                day = trading_calendar.effective_quote_datetime().date()
                codes = [r.symbol for r in raw]

                async def correlate(p: BaseDataProvider):
                    quotes = await p.fetch_spot_quotes(codes)
                    current = {q.symbol for q in quotes if is_session_quote(q, day)}
                    return [r for r in raw if r.symbol in current]

                rows, provider = await self._execute_with_failover(
                    DataCapability.SPOT_QUOTE, correlate, validator=complete, eligible=timed, timeout_sec=12.0,
                )
                return rows, f"{dictionary}+{provider}"
            except AllProvidersFailedError:
                pass

        return await self._execute_with_failover(
            cap, subset, validator=complete, timeout_sec=12, hedge_after_sec=2.8,
            eligible=lambda p: not p.listing_market and not p.includes_inactive_securities,
        )

    def get_health_snapshot(self, *, include_key_meta: bool = False) -> list[dict[str, Any]]:
        """返回全部已注册数据源的健康监控与细粒度能力熔断状态。

        include_key_meta=True 仅用于已鉴权的 /system/providers 接口，避免公开健康探针泄露脱敏掩码。
        """
        items: list[dict[str, Any]] = []
        descriptors = self._plugin_mgr.list_by_category(PluginCategory.PROVIDER, enabled_only=False)
        for desc in descriptors:
            inst = desc.instance
            if not isinstance(inst, BaseDataProvider):
                continue
            agg_status = dict(self._get_breaker(inst.provider_id).to_status_dict())
            cap_states = {
                c.value: self._get_cap_breaker(inst.provider_id, c).state.value
                for c in inst.capabilities
                if (inst.provider_id, c) in self._cap_breakers
            }
            # 若存在多个能力且部分能力仍为 closed 正常态，避免单一边缘能力失败把整体标记为全死，同时保留单能力精确状态
            if inst.access_denied_reason:
                agg_status["state"] = CircuitState.OPEN.value
                agg_status["last_error"] = inst.access_denied_reason
                cap_states = {c.value: CircuitState.OPEN.value for c in inst.capabilities}
            elif cap_states:
                if all(st == CircuitState.OPEN.value for st in cap_states.values()):
                    agg_status["state"] = CircuitState.OPEN.value
                elif any(st == CircuitState.OPEN.value for st in cap_states.values()) and len(inst.capabilities) == 1:
                    agg_status["state"] = CircuitState.OPEN.value
                elif all(st == CircuitState.CLOSED.value for st in cap_states.values()):
                    agg_status["state"] = CircuitState.CLOSED.value
            agg_status["capability_states"] = cap_states

            raw_key = inst.get_api_key() if inst.requires_api_key else ""
            entry: dict[str, Any] = {
                "provider_id": inst.provider_id,
                "name": inst.display_name,
                "short_name": inst.short_name or inst.display_name,
                "description": inst.description,
                "scan_markets": list(inst.scan_markets),
                "priority": inst.priority,
                "enabled": desc.enabled,
                "available": inst.is_available(),
                "requires_api_key": inst.requires_api_key,
                "has_api_key": bool(raw_key),
                "daily_limited": bool(getattr(inst, "is_daily_limited", False)),
                "api_key_placeholder": inst.api_key_placeholder,
                "api_key_hint": inst.api_key_hint,
                "capabilities": sorted(c.value for c in inst.capabilities),
                "health": agg_status,
            }
            if include_key_meta and inst.requires_api_key:
                entry["api_key_masked"] = SecretCipher.mask(raw_key) if raw_key else ""
            items.append(entry)
        items.sort(key=lambda x: x["priority"])
        return items

    async def close_all(self) -> None:
        """先收回共享查询，再关闭底层连接，防止取消预热后仍有数据源发起请求。"""
        # 单个请求取消时 shield 需要保护共享查询，服务关闭时则由路由器统一收尾。
        pending = set()
        for inflight in (self._spot_inflight, self._period_inflight, self._daily_inflight):
            pending.update(inflight.values())
            inflight.clear()
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await self._settled_closes.clear()
        for desc in self._plugin_mgr.list_by_category(PluginCategory.PROVIDER):
            if isinstance(desc.instance, BaseDataProvider):
                await desc.instance.close()
