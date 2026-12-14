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
from typing import Any, TypeVar

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import normalize_symbol
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    ProviderUnsupportedError,
    QuoteSnapshot,
    SecurityInfo,
)
from app.providers.circuit_breaker import CircuitBreaker, CircuitState

T = TypeVar("T")


class AllProvidersFailedError(RuntimeError):
    """当某能力对应的全部候选免费数据源均调用失败时抛出。"""


class DataRouter:
    """具备对冲竞速、细粒度熔断与跨源字段富化的多源数据路由器。"""

    def __init__(self, plugin_mgr: PluginManager) -> None:
        self._plugin_mgr = plugin_mgr
        self._breakers: dict[str, CircuitBreaker] = {}
        self._cap_breakers: dict[tuple[str, DataCapability], CircuitBreaker] = {}
        # symbol -> (monotonic_ts, QuoteSnapshot) 用于跨源估值字段富化与瞬断兜底
        self._last_quotes: dict[str, tuple[float, QuoteSnapshot]] = {}
        self._spot_inflight: dict[str, asyncio.Task[tuple[list[QuoteSnapshot], str]]] = {}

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
        if enabled_only and (not desc.enabled or not desc.instance.is_available()):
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
            if not inst.is_available():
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
        self._get_breaker(provider_id).reset()
        for (pid, _cap), cb in self._cap_breakers.items():
            if pid == provider_id:
                cb.reset()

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
    ) -> tuple[T, str]:
        cb = self._get_cap_breaker(provider.provider_id, capability)
        was_half_open = cb.state == CircuitState.HALF_OPEN
        if was_half_open and not cb.allow_request():
            raise ProviderUnsupportedError(f"{provider.provider_id} 半开探测进行中，暂让渡次选源")
        start = time.perf_counter()
        try:
            result = await asyncio.wait_for(call(provider), timeout=timeout_sec)
            if validator is not None and not validator(result):
                raise ValueError("上游返回结果为空或未通过完整性校验")
            latency_ms = (time.perf_counter() - start) * 1000.0
            self._record_provider_success(provider.provider_id, capability, latency_ms)
            return result, provider.provider_id
        except ProviderUnsupportedError:
            if was_half_open:
                cb.release_half_open_probe()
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
    ) -> tuple[T, str]:
        """沿优先级链路执行故障转移；当启用对冲阈值且首选源慢响应时自动并发唤醒次选异构源竞速。"""
        candidates = [
            p
            for p in self.get_candidates(capability)
            if not exclude_ids or p.provider_id not in exclude_ids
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
        idx = 0
        n = len(active_chain)

        while idx < n:
            primary = active_chain[idx]
            # 若存在次选健康源且配置了对冲延迟阈值，采用 Hedged Speculative Execution（含取消清理防孤儿任务）
            if hedge_after_sec is not None and hedge_after_sec > 0 and (idx + 1) < n:
                t_primary = asyncio.create_task(
                    self._invoke_single(primary, capability, call, validator, timeout_sec)
                )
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
                        except Exception as exc:  # noqa: BLE001
                            errors.append(f"{primary.provider_id}({type(exc).__name__}: {exc})")
                            idx += 1
                            continue

                    # 首选源超过 hedge_after_sec 仍未返回，立即并发唤醒下一顺位异构备源竞速
                    secondary = active_chain[idx + 1]
                    t_secondary = asyncio.create_task(
                        self._invoke_single(secondary, capability, call, validator, timeout_sec)
                    )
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
                return await self._invoke_single(primary, capability, call, validator, timeout_sec)
            except ProviderUnsupportedError:
                idx += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{primary.provider_id}({type(exc).__name__}: {exc})")
                idx += 1

        raise AllProvidersFailedError(
            f"能力 [{capability.value}] 全部免费数据源均失败: {'; '.join(errors)}"
        )

    def _enrich_and_cache_quotes(self, quotes: list[QuoteSnapshot]) -> list[QuoteSnapshot]:
        """跨源字段富化并刷新最近有效盘口字典（补全 TDX/新浪不含的动态 PE/PB/市值/换手率与中文简称）。"""
        now = time.monotonic()
        today_cn = trading_calendar.today_cn()
        tdx_prov = self.get_provider("tdx", enabled_only=False)
        new_names: dict[str, str] = {}

        for q in quotes:
            if q.name and q.name != q.symbol and not q.name.isdigit():
                new_names[q.symbol] = q.name

            prev_entry = self._last_quotes.get(q.symbol)
            if prev_entry is not None and (now - prev_entry[0]) < 1800.0:
                prev_q = prev_entry[1]
                prev_dt = prev_q.updated_at
                prev_date = prev_dt.astimezone(CN_TZ).date() if prev_dt.tzinfo else prev_dt.date()
                # W1-20：跨源字段补全严格限定同交易日，杜绝将昨日换手率/量比嫁接到今日开盘快照
                if prev_date == today_cn:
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

    async def fetch_spot_quotes(self, symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
        """批量获取实时行情快照（含并发单飞合并、1.1s 对冲竞速与瞬断最近有效快照兜底）。"""
        if not symbols:
            return [], "none"
        if len(symbols) > 200:
            return await self.fetch_full_market_snapshot(symbols)

        # 规范化排序去重键，确保不同调用方传入乱序/重复代码列表时真正合并单飞请求
        canonical_syms = list(dict.fromkeys(symbols))
        dedup_key = ",".join(sorted(canonical_syms))
        inflight = self._spot_inflight.get(dedup_key)
        if inflight is not None and not inflight.done():
            return await asyncio.shield(inflight)

        async def _do_fetch() -> tuple[list[QuoteSnapshot], str]:
            try:
                quotes, src = await self._execute_with_failover(
                    DataCapability.SPOT_QUOTE,
                    lambda p: p.fetch_spot_quotes(canonical_syms),
                    validator=lambda res: len(res) > 0,
                    timeout_sec=4.5,
                    hedge_after_sec=1.1,
                )
                return self._enrich_and_cache_quotes(quotes), src
            except AllProvidersFailedError:
                now = time.monotonic()
                cached_hits = [
                    self._last_quotes[s][1]
                    for s in symbols
                    if s in self._last_quotes and (now - self._last_quotes[s][0]) < 900.0
                ]
                if cached_hits:
                    logger.warning("全部外部实时源瞬时受限，回退内存最近有效盘口快照")
                    return cached_hits, "memory_last_good"
                raise
            finally:
                self._spot_inflight.pop(dedup_key, None)

        task = asyncio.create_task(_do_fetch())
        self._spot_inflight[dedup_key] = task
        return await asyncio.shield(task)

    async def fetch_verified_spot_quotes(
        self, symbols: list[str], *, accept: Callable[[QuoteSnapshot], bool]
    ) -> tuple[list[QuoteSnapshot], str]:
        """告警专用行情：验证交易所时刻后才采用，绝不回退未验证的普通盘口缓存。"""
        requested = set(symbols)
        if not requested:
            return [], "none"

        async def load(provider: BaseDataProvider) -> list[QuoteSnapshot]:
            verified = {
                q.symbol: q for q in await provider.fetch_spot_quotes(symbols)
                if q.symbol in requested and accept(q)
            }
            if not verified:
                # 停牌或缺乏权威时间并不代表普通行情能力故障。
                raise ProviderUnsupportedError("没有符合告警时效要求的行情")
            return list(verified.values())

        return await self._execute_with_failover(
            DataCapability.SPOT_QUOTE,
            load,
            timeout_sec=4.5,
            hedge_after_sec=1.1,
            exclude_ids={"fuyao", "tdx", "akshare"},  # 这些现价接口没有可靠交易所时刻
        )

    async def fetch_full_market_snapshot(
        self, symbols: list[str], *, required_session: date | None = None
    ) -> tuple[list[QuoteSnapshot], str]:
        """只有满足所请求证券的最低覆盖要求才采用，收盘落库另要求可核实日期与时刻。"""
        if not symbols:
            return [], "none"
        requested: set[str] = set()
        for symbol in symbols:
            try:
                requested.add(normalize_symbol(symbol).standard)
            except ValueError:
                continue
        if not requested:
            return [], "none"
        min_coverage = math.ceil(len(requested) * 0.90)

        async def _load(provider: BaseDataProvider) -> list[QuoteSnapshot]:
            result = await provider.fetch_spot_quotes(symbols)
            return list({
                q.symbol: q for q in result
                if q.symbol in requested
                and (required_session is None or q.is_final_for(required_session))
            }.values())

        quotes, src = await self._execute_with_failover(
            DataCapability.SPOT_QUOTE,
            _load,
            validator=lambda res: len(res) >= min_coverage,
            timeout_sec=12.0,
            hedge_after_sec=3.2,
            exclude_ids={"fuyao", "akshare", "tdx"} if required_session else {"fuyao", "akshare"},
        )
        return self._enrich_and_cache_quotes(quotes), src

    async def fetch_daily_bars(
        self,
        symbol: str,
        start_date: date,
        end_date: date,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[list[DailyBar], str]:
        """获取个股/ETF 或指数的历史日 K 线（1.8s 对冲竞速 + 自动降级；指数优先选择含真实成交额数据源）。"""
        cap = DataCapability.INDEX_DAILY_BAR if is_index else DataCapability.DAILY_BAR
        if is_index:
            try:
                return await self._execute_with_failover(
                    cap,
                    lambda p: p.fetch_daily_bars(
                        symbol, start_date, end_date, is_index=is_index, adjust=adjust
                    ),
                    validator=lambda res: len(res) > 0 and any(b.amount is not None and b.amount > 0 for b in res[-5:]),
                    timeout_sec=6.5,
                    hedge_after_sec=1.8,
                )
            except AllProvidersFailedError:
                pass
        return await self._execute_with_failover(
            cap,
            lambda p: p.fetch_daily_bars(
                symbol, start_date, end_date, is_index=is_index, adjust=adjust
            ),
            validator=lambda res: len(res) > 0,
            timeout_sec=6.5,
            hedge_after_sec=1.8,
        )

    async def fetch_period_bars(
        self,
        symbol: str,
        period: str = "5m",
        count: int = 240,
        is_index: bool = False,
        adjust: str = "qfq",
    ) -> tuple[list[dict[str, Any]], str]:
        """获取分时(1m含VWAP)或分钟/周/月多周期 K 线（DATA-FIX-06：分时单点残缺自动降级完整241帧源）。"""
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
                return await self._execute_with_failover(
                    DataCapability.PERIOD_BAR,
                    lambda p: p.fetch_period_bars(
                        symbol, period=period, count=count, is_index=is_index, adjust=adjust
                    ),
                    validator=lambda res: len(res) >= min_len,
                    timeout_sec=6.0,
                    hedge_after_sec=1.5,
                )
            except AllProvidersFailedError:
                pass

        return await self._execute_with_failover(
            DataCapability.PERIOD_BAR,
            lambda p: p.fetch_period_bars(
                symbol, period=period, count=count, is_index=is_index, adjust=adjust
            ),
            validator=lambda res: len(res) > 0,
            timeout_sec=6.0,
            hedge_after_sec=1.5,
        )

    async def fetch_security_list(self) -> tuple[list[SecurityInfo], str]:
        """获取全市场 A 股证券列表（优先东财 1 秒含真实行业通道，备源 TDX / AKShare）。"""
        items, src = await self._execute_with_failover(
            DataCapability.SECURITY_LIST,
            lambda p: p.fetch_security_list(),
            validator=lambda res: len(res) > 100,
            timeout_sec=10.0,
            hedge_after_sec=2.8,
        )
        tdx_prov = self.get_provider("tdx", enabled_only=False)
        if items and tdx_prov is not None and hasattr(tdx_prov, "register_names"):
            tdx_prov.register_names({it.symbol: it.name for it in items if it.name})
        return items, src

    def get_health_snapshot(self) -> list[dict[str, Any]]:
        """返回全部已注册数据源的健康监控与细粒度能力熔断状态。"""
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
            if cap_states:
                if all(st == CircuitState.OPEN.value for st in cap_states.values()):
                    agg_status["state"] = CircuitState.OPEN.value
                elif any(st == CircuitState.OPEN.value for st in cap_states.values()) and len(inst.capabilities) == 1:
                    agg_status["state"] = CircuitState.OPEN.value
                elif all(st == CircuitState.CLOSED.value for st in cap_states.values()):
                    agg_status["state"] = CircuitState.CLOSED.value
            agg_status["capability_states"] = cap_states

            items.append(
                {
                    "provider_id": inst.provider_id,
                    "name": inst.display_name,
                    "description": inst.description,
                    "priority": inst.priority,
                    "enabled": desc.enabled,
                    "available": inst.is_available(),
                    "requires_api_key": inst.requires_api_key,
                    "capabilities": sorted(c.value for c in inst.capabilities),
                    "health": agg_status,
                }
            )
        items.sort(key=lambda x: x["priority"])
        return items

    async def close_all(self) -> None:
        """优雅关闭所有数据源底层连接。"""
        for desc in self._plugin_mgr.list_by_category(PluginCategory.PROVIDER):
            if isinstance(desc.instance, BaseDataProvider):
                await desc.instance.close()
