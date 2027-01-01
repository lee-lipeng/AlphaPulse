"""实战交易建议与风控决策引擎（ADVICE-01 ~ 04）。

职责边界：
- 100% 确定性本地量化规则引擎，绝不伪造数据，绝不接入任何实盘自动下单接口；
- ADVICE-01：个股结构化交易作战卡（四选一定性 + 低吸带/右侧突破位/硬止损&盈亏比 + T+1 隔夜风险）；
- ADVICE-02：本地模拟持仓「四维卖点与移动保本止盈教练」（早盘不及预期 / BIAS5 乖离过热 / +7% 保本锁 & +15% ATR 追踪止盈 / 公告证伪）；
- ADVICE-03：题材生命周期五阶段时钟（启动试错 / 发酵主升 / 高潮拥挤 / 强分歧检验 / 退潮出清）与高低切指引；
- ADVICE-04：组合隐性赛道共振集中度穿透与单日压力测试评估。
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_bindings import typed_policy
from app.core.policy_models import TradeAdvisorPolicy
from app.operations.scope import observing

if TYPE_CHECKING:

    from app.core.policy_registry import PolicyRegistry
    from app.engines.evolution.postmortem import DecisionPostMortemEngine
    from app.engines.lhb_dynamics import LhbDynamicsEngine
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.engines.technical import TechnicalEngine
from app.providers.base import QuoteSnapshot
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    CorporateAnnouncement,
    LimitUpDailyRecord,
    Security,
    SecurityConcept,
)

from .intraday_strategy_common import gate_cache_lifetime
from .trade_advisor_checklist import TradeAdvisorEngineChecklistMixin
from .trade_advisor_common import _STYLE_BUCKETS as _STYLE_BUCKETS
from .trade_advisor_common import classify_theme_lifecycle as classify_theme_lifecycle
from .trade_advisor_common import resolve_macro_style as resolve_macro_style
from .trade_advisor_exit import TradeAdvisorEngineExitMixin
from .trade_advisor_risk import TradeAdvisorEngineRiskMixin


class TradeAdvisorEngine(
    TradeAdvisorEngineExitMixin,
    TradeAdvisorEngineRiskMixin,
    TradeAdvisorEngineChecklistMixin,
):
    """结构化交易作战卡、四维卖点止盈教练与组合隐性集中度引擎。"""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        lake: MarketDataLake,
        cache: MemoryTTLCache,
        market_sync: Any,
        technical_engine: TechnicalEngine,
        data_router: Any,
        risk_engine: Any,
        short_term_engine: Any,
        intraday_engine: Any,
        options_engine: Any | None = None,
        memory_service: Any | None = None,
        policy_registry: PolicyRegistry | None = None,
        lhb_dynamics_engine: LhbDynamicsEngine | None = None,
        postmortem_engine: DecisionPostMortemEngine | None = None,
    ) -> None:
        self._policy = policy_registry
        self._lhb_dynamics = lhb_dynamics_engine
        self._postmortem = postmortem_engine
        self._db = db
        self._lake = lake
        self._cache = cache
        self._market_sync = market_sync
        self._tech = technical_engine
        self._router = data_router
        self._risk = risk_engine
        self._short_term = short_term_engine
        self._intraday = intraday_engine
        self._options = options_engine
        self._memory = memory_service

    # =========================================================================
    # ADVICE-01：个股结构化交易作战卡（Actionable Trade Plan Card）
    # =========================================================================
    async def build_stock_trade_plan(
        self, raw_symbol: str, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """融合 GATE-01 总闸门、主线身位、多周期均线、筹码阻力、监管异动与公告排雷生成三档量化作战卡。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        upper_sym = raw_symbol.strip().upper()
        is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
        norm = normalize_symbol(raw_symbol, is_index=is_index)
        symbol = norm.standard

        cache_key = f"advisor:trade_plan:{symbol}"
        if now is None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                return cached

        # 并行读取日 K、实时快照、排雷、本地概念及最新缓存的大盘总闸门/连板环境
        df, _ = await self._market_sync.ensure_period_bars(symbol, period="day", limit=180, adjust="qfq")
        quote_obj: QuoteSnapshot | None = None
        try:
            qs, _ = await self._router.fetch_spot_quotes([symbol])
            quote_obj = qs[0] if qs else None
        except Exception:  # noqa: BLE001
            quote_obj = None

        if quote_obj is not None and not df.is_empty():
            df = self._market_sync.fuse_live_quote_into_df(
                df, quote_obj, is_index=norm.is_index, persist_post_market=False
            )

        async with self._db.session() as sess:
            sec = await sess.get(Security, symbol)
            c_rows = (
                await sess.execute(
                    select(SecurityConcept.concept_name)
                    .where(SecurityConcept.symbol == symbol)
                    .limit(6)
                )
            ).scalars().all()
        concepts = [str(x).strip() for x in c_rows if str(x).strip()]
        name = (
            (quote_obj.name if quote_obj and quote_obj.name else "")
            or (sec.name if sec else "")
            or CORE_INDICES.get(symbol, symbol)
        )

        analysis = self._tech.analyze(df, symbol=symbol, name=name)
        risk_radar = None
        if not norm.is_index:
            try:
                risk_radar = await self._risk.scan_stock_risk(symbol, spot=quote_obj)
            except Exception:  # noqa: BLE001
                risk_radar = None

        # 读取热缓存中的 GATE-01、主线题材矩阵与连板监管红线（若未命中则读取最近一次有效闸门快照，避免回落至默认 55 分）
        cached_intraday = await self._cache.get("intraday:overview:v2:ALL:1")
        if not cached_intraday:
            cached_intraday = await self._cache.get("intraday:gate:last")
        cached_sent = await self._cache.get("short_term:sentiment_ladder")
        gate = (cached_intraday or {}).get("gate") or {}
        theme_matrix = (cached_intraday or {}).get("theme_matrix") or []
        reg_list = (cached_sent or {}).get("regulatory_watch") or []
        lu_pool = ((cached_sent or {}).get("pools") or {}).get("limit_up") or []

        return await self._compute_plan_and_cache(
            cache_key=cache_key if now is None else None,
            symbol=symbol,
            name=name,
            board=norm.board,
            industry=sec.industry if sec else "",
            concepts=concepts,
            quote=quote_obj,
            analysis=analysis,
            risk_radar=risk_radar,
            gate=gate,
            theme_matrix=theme_matrix,
            reg_list=reg_list,
            lu_pool=lu_pool,
            dt=dt,
        )

    async def _compute_plan_and_cache(
        self,
        *,
        cache_key: str | None,
        symbol: str,
        name: str,
        board: MarketBoard,
        industry: str,
        concepts: list[str],
        quote: QuoteSnapshot | None,
        analysis: dict[str, Any],
        risk_radar: dict[str, Any] | None,
        gate: dict[str, Any],
        theme_matrix: list[dict[str, Any]],
        reg_list: list[dict[str, Any]],
        lu_pool: list[dict[str, Any]],
        dt: datetime,
    ) -> dict[str, Any]:
        pol_reg = getattr(self, "_policy", None)
        adv_pol = pol_reg.get_policy("advisor.trade_plan") if pol_reg is not None else None
        adv_pol_cfg = typed_policy(adv_pol, TradeAdvisorPolicy)
        plan = self.compose_trade_plan_deterministic(
            symbol=symbol,
            name=name,
            board=board,
            industry=industry,
            concepts=concepts,
            quote=quote,
            analysis=analysis,
            risk_radar=risk_radar,
            gate=gate,
            theme_matrix=theme_matrix,
            reg_list=reg_list,
            lu_pool=lu_pool,
            dt=dt,
            default_stop_loss_pct=float(adv_pol_cfg.default_stop_loss_pct),
            max_single_position_pct=float(adv_pol_cfg.max_single_position_pct),
        )
        if cache_key:
            ttl = 15.0 if trading_calendar.is_market_live(dt) else 60.0
            await self._cache.set(cache_key, plan, ttl_seconds=ttl, max_ttl_seconds=gate_cache_lifetime(gate))

        # v4.1 静默记录可行动买卖点作战卡至统一决策台账（供盘后走势回放与因果复盘）
        pm = None if observing.get() else getattr(self, "_postmortem", None)
        if pm is not None and plan.get("verdict_code") in ("core_focus", "aggressive_core", "pullback_only"):
            try:
                pz = plan.get("pullback_zone") or [None, None]
                vc = str(plan["verdict_code"])
                is_core = vc in ("core_focus", "aggressive_core")
                await pm.record_decision(
                    trade_date=dt.date().isoformat(),
                    triggered_at=dt.strftime("%H:%M:%S"),
                    source_engine="trade_advisor_plan",
                    strategy_code=vc,
                    strategy_name="交易作战卡·核心进攻" if is_core else "交易作战卡·多头低吸",
                    symbol=symbol,
                    name=name,
                    theme=industry,
                    direction="buy",
                    verdict_label=str(plan.get("verdict_label") or ""),
                    confidence_score=min(95.0, max(52.0, float(plan["gate_score"]) + (12.0 if is_core else 4.0))),
                    ref_price=float(plan.get("current_price") or 0.0),
                    entry_low=float(pz[0]) if pz and pz[0] else None,
                    entry_high=float(pz[1]) if pz and len(pz) > 1 and pz[1] else None,
                    stop_loss_price=plan.get("stop_loss_price"),
                    target_price=plan.get("target_price_1"),
                    reasons=list(plan.get("reasons") or []),
                    context_snapshot={
                        "gate_mode": plan.get("gate_mode"),
                        "gate_score": plan.get("gate_score"),
                        "theme_position": plan.get("theme_position"),
                        "breakout_price": (plan.get("breakout_trigger") or {}).get("price"),
                        "risk_reward_ratio": plan.get("risk_reward_ratio"),
                        "t1_risk": (plan.get("t1_overnight_risk") or {}).get("level"),
                    },
                )
            except Exception:  # noqa: BLE001
                pass
        return plan

    @staticmethod
    def compose_trade_plan_deterministic(
        *,
        symbol: str,
        name: str,
        board: MarketBoard,
        industry: str,
        concepts: list[str],
        quote: QuoteSnapshot | None,
        analysis: dict[str, Any],
        risk_radar: dict[str, Any] | None,
        gate: dict[str, Any],
        theme_matrix: list[dict[str, Any]],
        reg_list: list[dict[str, Any]],
        lu_pool: list[dict[str, Any]],
        dt: datetime,
        default_stop_loss_pct: float = -6.0,
        max_single_position_pct: float = 22.0,
    ) -> dict[str, Any]:
        """纯确定性作战卡合成函数（便于单元测试直接验证全部 4 档结论与盈亏比告警）。"""
        bars = analysis.get("bars") or []
        inds = analysis.get("indicators") or {}
        chip = analysis.get("chip_summary") or {}
        levels = analysis.get("levels") or {}
        divs = analysis.get("divergences") or []

        def _last(key: str) -> float | None:
            arr = inds.get(key) or []
            for v in reversed(arr):
                if v is not None:
                    return float(v)
            return None

        price = (
            float(quote.price)
            if (quote and quote.price > 0)
            else (float(bars[-1]["close"]) if bars else 0.0)
        )
        pct_chg = float(quote.pct_chg) if quote else 0.0
        digits = 3 if board == MarketBoard.ETF else 2

        ma5 = _last("ma5") or price
        ma10 = _last("ma10") or price
        ma20 = _last("ma20") or price
        ma60 = _last("ma60") or ma20
        atr14 = _last("atr14") or (price * 0.03 if price > 0 else 0.1)
        bias5 = _last("bias5") or 0.0
        adx = _last("dmi_adx")

        profit_ratio = float(chip.get("profit_ratio") if chip.get("profit_ratio") is not None else 50.0)
        avg_cost = float(chip.get("avg_cost") or price)
        peak_price = float(chip.get("peak_price") or price)
        cost_90 = chip.get("cost_range_90") or [price * 0.92, price * 1.08]
        sup20 = float(levels.get("support_20d") or (price * 0.92))
        res20 = float(levels.get("resistance_20d") or (price * 1.08))
        res60 = float(levels.get("resistance_60d") or (price * 1.15))

        # 实时 VWAP 估计
        vwap = price
        if quote and quote.volume > 0 and quote.amount > 0:
            raw_v = quote.amount / quote.volume
            if quote.low > 0 and quote.high > 0 and quote.low * 0.95 <= raw_v <= quote.high * 1.05:
                vwap = raw_v

        # 检索主线身位、涨停状态与监管红线
        gate_mode = str(gate.get("mode") or "STRUCTURAL_DIVERGENCE")
        gate_score = float(gate.get("gate_score") if gate.get("gate_score") is not None else 55.0)
        im_basis = gate.get("im_basis_annualized_pct")

        risk_level = str((risk_radar or {}).get("risk_level") or "unknown")
        red_flags = list((risk_radar or {}).get("red_flags") or [])

        reg_hit = next((r for r in reg_list if r.get("symbol") == symbol), None)
        lu_hit = next((x for x in lu_pool if x.get("symbol") == symbol), None)

        theme_rank_label = ""
        is_mainline_core = False
        my_themes = {t for t in [industry, *concepts] if t}
        for rank_idx, tm in enumerate(theme_matrix[:5], start=1):
            sp = tm.get("space_leader") or {}
            p20 = tm.get("pioneer_20cm") or {}
            cc = tm.get("capacity_core") or {}
            if symbol in (sp.get("symbol"), p20.get("symbol"), cc.get("symbol")):
                is_mainline_core = True
                role = (
                    "空间龙头"
                    if symbol == sp.get("symbol")
                    else ("20cm先锋" if symbol == p20.get("symbol") else "容量中军")
                )
                theme_rank_label = f"主线 Top{rank_idx}「{tm.get('theme')}」{role}（热度 {tm.get('heat_score')}）"
                break
            if tm.get("theme") in my_themes and not theme_rank_label:
                theme_rank_label = f"隶属主线 Top{rank_idx}「{tm.get('theme')}」（热度 {tm.get('heat_score')}）"

        # 1. 三档精确量化价位带计算
        # 1a. 低吸观察带：结合 VWAP / MA5 / MA10 与下方筹码峰
        low_anchors = [x for x in (vwap, ma5, ma10) if x > 0 and x <= price * 1.02]
        if peak_price > 0 and peak_price <= price:
            low_anchors.append(peak_price)
        if not low_anchors:
            low_anchors = [price * 0.96, price * 0.985]
        pullback_low = round(min(max(min(low_anchors), price * 0.91), price * 0.995), digits)
        pullback_high = round(min(max(max(low_anchors), pullback_low * 1.005), price * 1.008), digits)

        # 1b. 右侧突破确认位：优先锚定近 20 日压力位；仅当 90% 筹码上沿处于合理近波段区间时纳入，
        # 防止深跌股把数月前高位套牢筹码上沿（如 +170%）误当作本轮右侧突破触发位
        chip_upper = float(cost_90[1]) if len(cost_90) == 2 else 0.0
        use_chip_upper = (
            chip_upper > 0
            and (price <= 0 or chip_upper <= price * 1.35)
            and (res20 <= 0 or chip_upper <= res20 * 1.25)
        )
        raw_breakout = max(res20, chip_upper) if use_chip_upper else res20
        if price > 0 and raw_breakout > price * 1.35:
            near_caps = [x for x in (ma20, peak_price, price + 2.5 * atr14) if x > price * 1.02]
            raw_breakout = min(raw_breakout, max(near_caps) if near_caps else price * 1.15)
        breakout_px = round(max(raw_breakout, price * 1.015), digits)
        breakout_vol_req = 1.6 if board != MarketBoard.ETF else 1.3

        # 1c. 硬证伪止损位 & 第一理论目标位 & 实时盈亏比核算（接入 PolicyRegistry default_stop_loss_pct 约束）
        policy_stop_floor = price * (1.0 + max(-10.0, min(-3.0, float(default_stop_loss_pct))) / 100.0)
        stop_candidates = [
            price - 1.8 * atr14,
            min(ma20, ma10) * 0.985,
            sup20 * 0.992,
        ]
        valid_stops = [s for s in stop_candidates if policy_stop_floor <= s < price * 0.985]
        stop_loss_px = round(max(valid_stops) if valid_stops else policy_stop_floor, digits)
        stop_loss_px = min(stop_loss_px, round(price * 0.98, digits))
        _ = max_single_position_pct

        target_candidates = [res20, res60, price + 2.6 * atr14]
        valid_targets = [t for t in target_candidates if t > price * 1.03]
        target_px_1 = round(min(valid_targets) if valid_targets else price * 1.10, digits)
        if target_px_1 <= price * 1.04:
            target_px_1 = round(max(res60, price + 2.4 * atr14, price * 1.08), digits)

        risk_per_share = max(0.01, price - stop_loss_px)
        reward_per_share = max(0.0, target_px_1 - price)
        rr_ratio = round(reward_per_share / risk_per_share, 2) if price > 0 else 0.0
        rr_warning = (
            f"当前位置追入止损宽（-{risk_per_share / price * 100:.1f}%）、上方压力近，盈亏比仅 {rr_ratio:.2f}:1（<1.8），建议等回踩低吸带再介入"
            if price > 0 and rr_ratio < 1.8
            else ""
        )

        # 2. 四选一明确环境定性（绝不模棱两可）
        is_bull_align = price >= ma10 >= ma20 and ma20 >= ma60 * 0.98
        is_broken_down = price < ma20 * 0.985 and ma10 < ma20 and ma20 < ma60
        has_top_div = any(d.get("kind") == "top" for d in divs)
        has_bottom_div = any(d.get("kind") == "bottom" for d in divs)
        high_reg_danger = bool(reg_hit and float(reg_hit.get("dev_10d_pct") or 0.0) >= 85.0)

        verdict_code: str
        verdict_label: str
        verdict_tone: str
        reasons: list[str] = []

        if (
            risk_level == "red"
            or gate_mode == "DEFENSIVE_FREEZE"
            or (is_broken_down and not has_bottom_div)
        ):
            verdict_code = "forbidden"
            verdict_label = "⛔ 触发排雷红灯 / 破位下降通道 / 退潮期冻结 · 严禁左侧盲接"
            verdict_tone = "danger"
            if risk_level == "red":
                reasons.append(f"公告/交易排雷红灯：{red_flags[0] if red_flags else '存在高危风险项'}")
            if gate_mode == "DEFENSIVE_FREEZE":
                reasons.append(f"大盘总闸门处于退潮防守局（{gate_score:.0f}分），冻结开新仓")
            if is_broken_down:
                reasons.append(f"日线空头破位（现价低于 MA20 ¥{ma20:.2f} 且均线空排），防接飞刀")
        elif (is_mainline_core or (lu_hit is not None and not high_reg_danger)) and gate_mode != "DEFENSIVE_FREEZE":
            verdict_code = "core_focus"
            verdict_label = "★ 主线前排核心 · 顺势重点关注"
            verdict_tone = "up"
            if theme_rank_label:
                reasons.append(theme_rank_label)
            if lu_hit:
                reasons.append(
                    f"当日强势封板（{lu_hit.get('continuous_boards', 1)}连板 · {lu_hit.get('board_type') or '换手板'}）"
                )
            reasons.append(f"筹码获利盘 {profit_ratio:.1f}%，均成本 ¥{avg_cost:.2f}，顺势承接较强")
        elif is_bull_align and profit_ratio >= 45.0 and not high_reg_danger:
            verdict_code = "pullback_only"
            verdict_label = "◎ 趋势多头回踩 · 仅限分时均线/MA10低吸（忌追高）"
            verdict_tone = "accent"
            reasons.append(f"日线处于多头结构（现价 ≥ MA10 ¥{ma10:.2f} ≥ MA20 ¥{ma20:.2f}）")
            if bias5 >= 8.0:
                reasons.append(f"短期 BIAS5 达 +{bias5:.1f}%，忌盘中追高，耐心等回踩低吸观察带")
            if adx is not None and adx >= 25.0:
                reasons.append(f"DMI 趋向指标 ADX={adx:.1f}（≥25），单边趋势有效")
        else:
            verdict_code = "watch_wait"
            verdict_tone = "warn"
            if profit_ratio < 45.0:
                verdict_label = "⚠ 后排跟风 / 上方筹码套牢密集 · 盈亏比不足建议观望"
                reasons.append(f"上方套牢筹码偏重（当前获利盘仅 {profit_ratio:.1f}%，主峰 ¥{peak_price:.2f} 压制）")
            elif high_reg_danger and reg_hit:
                verdict_label = "⚠ 逼近异动监管红线 · 高位博弈风险大建议观望"
                reasons.append(f"触近交易所严重异动红线（10日偏离 {reg_hit['dev_10d_pct']:.1f}%），随时面临核按钮")
            else:
                verdict_label = "⚠ 非主线共振 / 盈亏比偏低 · 建议等待放量确认"
            if adx is not None and adx < 20.0:
                reasons.append(f"ADX={adx:.1f}（<20）处于无趋势横盘震荡区，突破胜率偏低")
            if not reasons:
                reasons.append("缺乏主线核心共振或当前盈亏比不足，建议等待放量突破确认位再出手")

        if has_top_div:
            reasons.append("技术面检出阶段顶背离结构，注意逢高控制仓位")
        elif has_bottom_div:
            reasons.append("技术面检出底背离信号，可作为右侧放量拐点的辅助观察依据")

        # 3. T+1 隔夜锁仓风险评估（结合交易时段与 IM 期指基差）
        now_t = dt.time()
        session = trading_calendar.get_session(dt).value
        t1_level, t1_note = _t1_entry_window(im_basis, now_t, session)

        return {
            "symbol": symbol,
            "name": name,
            "theme": industry,
            "risk_level": risk_level,
            "red_flags": list(red_flags[:3]),
            "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "current_price": round(price, digits),
            "pct_chg": round(pct_chg, 2),
            "verdict_code": verdict_code,
            "verdict_label": verdict_label,
            "verdict_tone": verdict_tone,
            "gate_mode": gate_mode,
            "gate_score": round(gate_score, 1),
            "theme_position": theme_rank_label or (f"{industry}（非当日主线前5）" if industry else "常规标的"),
            "pullback_zone": [pullback_low, pullback_high],
            "pullback_basis": f"锚定分时 VWAP(¥{vwap:.2f}) / MA5(¥{ma5:.2f}) / MA10(¥{ma10:.2f})",
            "breakout_trigger": {
                "price": breakout_px,
                "volume_ratio_req": breakout_vol_req,
                "label": f"放量突破 ¥{breakout_px:.{digits}f} 且量比 ≥ {breakout_vol_req:.1f}",
            },
            "stop_loss_price": stop_loss_px,
            "target_price_1": target_px_1,
            "risk_reward_ratio": rr_ratio,
            "rr_warning": rr_warning,
            "t1_overnight_risk": {
                "level": t1_level,
                "note": t1_note,
            },
            "reasons": reasons[:4],
        }

    # =========================================================================
    # ADVICE-02：「会卖才是师父」四维卖点与移动保本止盈教练
    # =========================================================================
    async def evaluate_portfolio_exits(
        self,
        positions: list[dict[str, Any]],
        quote_map: dict[str, QuoteSnapshot],
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """针对本地模拟持仓逐笔检测四维卖点与移动保本/ATR追踪止盈线（ADVICE-02）。"""
        if not positions:
            return []

        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        session = trading_calendar.get_session(dt).value
        syms = [p["symbol"] for p in positions]
        bars_map = await self._lake.run_async(
            lambda: self._lake.get_daily_bars_batch(syms, limit_per_symbol=60)
        )

        # 读取近 30 日红灯公告 & 昨日涨停记录（判断是否为昨板接力股）
        cutoff_ann = (dt.date() - timedelta(days=30)).isoformat()
        eff_td = trading_calendar.effective_data_trading_day(dt).isoformat()
        red_ann_map: dict[str, str] = {}
        prev_lu_syms: set[str] = set()
        try:
            async with self._db.session() as sess:
                ann_rows = (
                    await sess.execute(
                        select(CorporateAnnouncement)
                        .where(
                            CorporateAnnouncement.symbol.in_(syms),
                            CorporateAnnouncement.risk_level == "red",
                            CorporateAnnouncement.publish_date >= cutoff_ann,
                        )
                        .order_by(desc(CorporateAnnouncement.publish_date))
                    )
                ).scalars().all()
                for a in ann_rows:
                    red_ann_map.setdefault(a.symbol, f"[{a.category}] {a.title[:40]}")

                prev_dt = await sess.scalar(
                    select(LimitUpDailyRecord.trade_date)
                    .where(LimitUpDailyRecord.trade_date < eff_td)
                    .order_by(desc(LimitUpDailyRecord.trade_date))
                    .limit(1)
                )
                if prev_dt:
                    lu_rows = (
                        await sess.execute(
                            select(LimitUpDailyRecord.symbol).where(
                                LimitUpDailyRecord.trade_date == prev_dt,
                                LimitUpDailyRecord.pool_type == "limit_up",
                                LimitUpDailyRecord.symbol.in_(syms),
                            )
                        )
                    ).scalars().all()
                    prev_lu_syms = {str(s) for s in lu_rows}
        except Exception:  # noqa: BLE001
            pass

        results: list[dict[str, Any]] = []
        adv_pol = self._policy.get_policy("advisor.trade_plan") if getattr(self, "_policy", None) is not None else None
        adv_typed = typed_policy(adv_pol, TradeAdvisorPolicy)
        trail_trig_pct = float(adv_pol.trailing_trigger_pct if adv_pol is not None else 15.0)
        trail_dd_pct = float(adv_typed.trailing_drawdown_pct)
        default_sl_pct = float(adv_typed.default_stop_loss_pct)
        tlr_pol = self._policy.get_policy("trend.left_right") if getattr(self, "_policy", None) is not None else None
        atr_mult_trail = float(tlr_pol.right_atr_stop_mult if tlr_pol is not None else 2.0)
        as_of_day = dt.date().isoformat()
        for pos in positions:
            sym = pos["symbol"]
            q = quote_map.get(sym)
            df = bars_map.get(sym)
            coach = self.evaluate_single_position_exit(
                pos=pos,
                quote=q,
                df=df,
                was_prev_limit_up=sym in prev_lu_syms,
                red_announcement=red_ann_map.get(sym),
                session=session,
                trailing_trigger_pct=trail_trig_pct,
                atr_stop_multiplier=atr_mult_trail,
                trailing_drawdown_pct=trail_dd_pct,
                default_stop_loss_pct=default_sl_pct,
                as_of_date=as_of_day,
            )
            results.append(coach)

        # 按紧急级别排序（P0 > P1 > P2 > hold）
        priority_order = {"P0": 0, "P1": 1, "P2": 2, "HOLD": 3}
        results.sort(key=lambda x: (priority_order.get(x["priority"], 9), -abs(x["pnl_pct"])))

        # v4.1 静默记录 P0/P1 紧急卖点/止盈预警，用于盘后校验「成功避险 vs 卖飞率」
        pm = None if observing.get() else getattr(self, "_postmortem", None)
        if pm is not None:
            for item in results:
                if item.get("priority") not in ("P0", "P1") or not item.get("alerts"):
                    continue
                top_al = item["alerts"][0]
                try:
                    await pm.record_decision(
                        trade_date=dt.date().isoformat(),
                        triggered_at=dt.strftime("%H:%M:%S"),
                        source_engine="trade_advisor_exit",
                        strategy_code=str(top_al.get("dimension") or "exit_signal"),
                        strategy_name=f"四维卖点·{top_al.get('label') or '纪律离场'}",
                        symbol=str(item["symbol"]),
                        name=str(item.get("name") or item["symbol"]),
                        theme="",
                        direction="sell",
                        verdict_label=f"[{item['priority']}] {top_al.get('label') or '建议卖出'}",
                        confidence_score=85.0 if item["priority"] == "P0" else 72.0,
                        ref_price=float(item.get("market_price") or 0.0),
                        stop_loss_price=item.get("recommended_stop"),
                        reasons=[str(a.get("detail") or "") for a in item["alerts"][:3]],
                        context_snapshot={
                            "priority": item["priority"],
                            "pnl_pct": item.get("pnl_pct"),
                            "max_pnl_pct": item.get("max_pnl_pct"),
                            "bias5": item.get("bias5"),
                            "stop_mode": item.get("stop_mode"),
                        },
                    )
                except Exception:  # noqa: BLE001
                    pass
        return results


def _t1_entry_window(im_basis, now_t, session):
    if session in ("morning", "auction_match") and now_t < time(10, 30):
        t1_level = "high"
        t1_note = "早盘 09:30–10:30 波动剧烈期：A股 T+1 买入当日锁仓，若未封板需防范午后炸板或冲高回落日内大面风险"
    elif session == "afternoon" and now_t >= time(14, 20):
        t1_level = "low"
        t1_note = "尾盘 14:20–15:00 高确定性窗口：全天承接与分时均线结构已明朗，当日 T+1 锁仓日内回撤风险最低"
    elif session in ("post_market", "closed"):
        t1_level = "medium"
        t1_note = (
            "当前已休市：建议在次日 09:20–09:25 竞价结合核按钮/弱转强强度与低吸观察带二次确认后执行"
        )
    else:
        t1_level = "medium"
        t1_note = "盘中震荡换手时段：优先依托分时 VWAP 承接介入，避免在远离均价线 +4% 以上位置盲目追高锁仓"

    if im_basis is not None and float(im_basis) <= -8.0:
        t1_level = "high"
        t1_note += f"；叠加 IM 期指年化贴水 {float(im_basis):.1f}%（对冲情绪偏空），中小盘隔夜溢价承压"
    return t1_level, t1_note
