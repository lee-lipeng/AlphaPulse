"""盘中即时修正。只缓存交易所报价，每次按当前治理参数重新核验并计算，不发布策略版本。"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.calendar import CN_TZ, MarketSession, trading_calendar
from app.core.policy_models import AiDebateTextPolicy
from app.providers.base import QuoteSnapshot

if TYPE_CHECKING:
    from app.core.policy_registry import PolicyRegistry
    from app.providers.router import DataRouter
    from app.storage.cache import MemoryTTLCache

CORE_REGIME_INDICES = (
    ("000001.SH", "上证指数", 0.30),
    ("000300.SH", "沪深300", 0.30),
    ("000852.SH", "中证1000", 0.25),
    ("399006.SZ", "创业板指", 0.15),
)
_SYMBOLS = {symbol for symbol, _, _ in CORE_REGIME_INDICES}
_LIVE_SESSIONS = {MarketSession.MORNING, MarketSession.AFTERNOON, MarketSession.CLOSING_AUCTION}


class IndexMove(BaseModel):
    symbol: str
    name: str
    pct_chg: float
    as_of: str


class MarketPulse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str
    reason: str
    source: str = ""
    as_of: str | None = None
    expires_at: float | None = None
    indices: list[IndexMove] = Field(default_factory=list)
    weighted_change_pct: float | None = None
    gate_adjustment: float = 0.0
    risk_shift_pct: float = 0.0

    def agent_context(self) -> str:
        if self.weighted_change_pct is None:
            return self.reason
        reference = (
            "仅供观察，闸门与角色权重维持原值。"
            if self.status == "advisory"
            else f"空头风控审计权重 {self.risk_shift_pct:+.2f} 个百分点，技术结构反向等量调整。"
        )
        return (
            f"{self.as_of}，{self.source} 核验 {len(self.indices)} 只宽基，加权涨跌"
            f" {self.weighted_change_pct:+.2f}%，{self.reason}。{reference}仅供本次研判，风险红线优先。"
        )


def _valid(quote: QuoteSnapshot, now: datetime, age_limit: int) -> bool:
    timestamp = quote.exchange_timestamp
    if quote.symbol not in _SYMBOLS or timestamp is None or timestamp.utcoffset() is None:
        return False
    ts = timestamp.astimezone(CN_TZ)
    return (
        ts.date() == now.date()
        and 0 <= (now - ts).total_seconds() < age_limit
        and trading_calendar.get_session(ts) in _LIVE_SESSIONS
        and math.isfinite(quote.price)
        and math.isfinite(quote.prev_close)
        and quote.prev_close > 0
        and quote.price > 0
        and abs(quote.price / quote.prev_close - 1) <= 0.20
    )


class MarketPulseService:
    """按容器共享报价，盘面、研报和自进化中心采用相同的时效与方向规则。"""

    def __init__(self, router: DataRouter, cache: MemoryTTLCache, policy: PolicyRegistry) -> None:
        self._router = router
        self._cache = cache
        self._policy = policy
        self._lock = asyncio.Lock()

    async def _quotes(self, now: datetime | None) -> tuple[list[QuoteSnapshot], str]:
        async with self._lock:
            dt = now or datetime.now(CN_TZ)
            suffix = f"{dt.date()}:{trading_calendar.get_session(dt).value}"
            cfg = self._policy.adaptation
            key = f"evolution:indices:{suffix}:{cfg.min_live_indices}"

            def accept(q: QuoteSnapshot) -> bool:
                # 实时请求在返回途中可能跨秒，按收到报价的时刻校验。
                return _valid(q, now or datetime.now(CN_TZ), cfg.max_quote_age_seconds)

            # 优先复用行情带的报价，抓取时间、估算时间和历史兜底不能用于盘中修正。
            snapshot = await self._cache.get(f"market:core_indices:{suffix}")
            if isinstance(snapshot, dict) and isinstance(snapshot.get("items"), list):
                quotes = []
                for item in snapshot["items"]:
                    if (
                        not isinstance(item, dict)
                        or not isinstance(item.get("symbol"), str)
                        or item["symbol"] not in _SYMBOLS
                    ):
                        continue
                    try:
                        q = QuoteSnapshot.model_validate(item)
                    except ValidationError:
                        continue
                    if accept(q):
                        quotes.append(q)
                if len({q.symbol for q in quotes}) >= cfg.min_live_indices:
                    return quotes, str(snapshot.get("source") or "行情缓存")
            cached = await self._cache.get(key)
            if cached is not None:
                return cached
            try:
                async with asyncio.timeout(1.8):
                    result = await self._router.fetch_verified_spot_quotes(
                        [symbol for symbol, _, _ in CORE_REGIME_INDICES],
                        accept=accept,
                        min_verified=cfg.min_live_indices,
                    )
            except Exception as exc:
                logger.debug(f"盘中指数修正暂停：{type(exc).__name__}")
                result = ([], "")
            ttl = 8 if result[0] else 3
            await self._cache.set(key, result, ttl_seconds=ttl, max_ttl_seconds=ttl)
            return result

    async def snapshot(self, now: datetime | None = None) -> MarketPulse:
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not self._policy.adaptation.live_enabled:
            return MarketPulse(status="disabled", reason="已关闭盘中修正")
        if trading_calendar.get_session(dt) not in _LIVE_SESSIONS:
            return MarketPulse(status="closed", reason="非交易时段，沿用基准参数")
        quotes, source = await self._quotes(dt if now else None)
        dt = dt if now else datetime.now(CN_TZ)
        cfg = self._policy.adaptation
        if not cfg.live_enabled or trading_calendar.get_session(dt) not in _LIVE_SESSIONS:
            return MarketPulse(status="inactive", reason="当前暂停盘中修正")
        valid = {}
        for quote in quotes:
            if _valid(quote, dt, cfg.max_quote_age_seconds):
                prev = valid.get(quote.symbol)
                if prev is None or quote.exchange_timestamp > prev.exchange_timestamp:
                    valid[quote.symbol] = quote

        moves: list[IndexMove] = []
        weighted = coverage = 0.0
        for symbol, name, weight in CORE_REGIME_INDICES:
            q = valid.get(symbol)
            if q is None:
                continue
            change = (q.price / q.prev_close - 1) * 100
            weighted += weight * change
            coverage += weight
            moves.append(
                IndexMove(
                    symbol=symbol,
                    name=name,
                    pct_chg=round(change, 4),
                    as_of=q.exchange_timestamp.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
                )
            )
        data = dict(indices=moves, source=source, as_of=min((m.as_of for m in moves), default=None))
        if len(moves) < cfg.min_live_indices:
            return MarketPulse(
                status="insufficient",
                reason=(
                    f"{cfg.max_quote_age_seconds} 秒内有效报价 {len(moves)}/{cfg.min_live_indices} 只，暂停修正"
                ),
                **data,
            )
        change = round(weighted / coverage, 4)
        data["weighted_change_pct"] = change
        if abs(change) <= cfg.neutral_move_pct:
            return MarketPulse(status="neutral", reason="波动处于忽略区间", **data)
        direction = 1 if change > 0 else -1
        agreeing = sum(m.pct_chg * direction > cfg.neutral_move_pct for m in moves)
        if agreeing < 3:
            return MarketPulse(status="divergent", reason="同向突破忽略区间的指数不足 3 只", **data)
        if direction > 0 and self._policy.current_regime == "BEAR_DEFENSIVE":
            return MarketPulse(status="guarded", reason="防守周期不因盘中反弹放宽约束", **data)

        # 缺一只指数或有逆向分歧时按同向覆盖率收缩，所有修正均从原始参数计算。
        strength = (
            direction
            * min(
                1.0,
                (abs(change) - cfg.neutral_move_pct) / (cfg.full_move_pct - cfg.neutral_move_pct),
            )
            * agreeing
            / 4
        )
        policy = self._policy.get_policy("ai.debate_policy")
        assert isinstance(policy, AiDebateTextPolicy)
        shift = policy.bounded_risk_shift(-strength * cfg.max_risk_shift_pct / 100)
        # 最早一只报价到期或交易时段结束时，下游缓存也必须同时失效。
        session_end = (
            dt.replace(hour=11, minute=30, second=0, microsecond=0)
            if dt.hour < 12
            else dt.replace(hour=15, minute=0, second=0, microsecond=0)
        )
        oldest = min(q.exchange_timestamp for q in valid.values())
        expiry = min(session_end, oldest + timedelta(seconds=cfg.max_quote_age_seconds))
        advisory = self._policy.autonomy_level == "lv1_advisory"
        trend = f"{agreeing} 只指数同向{'走强' if direction > 0 else '走弱'}"
        return MarketPulse(
            status="advisory" if advisory else "active",
            reason=f"{trend}，Lv1 仅展示建议" if advisory else trend,
            gate_adjustment=round(strength * cfg.max_gate_adjustment, 1),
            risk_shift_pct=round(shift * 100, 8),
            expires_at=expiry.timestamp(),
            **data,
        )
