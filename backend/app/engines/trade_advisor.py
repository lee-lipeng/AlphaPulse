"""V3.0 Sprint 4 实战交易建议与风控决策引擎（ADVICE-01 ~ 04）。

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
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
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

# 隐性宏观风格赛道映射字典（ADVICE-04：穿透不同代码/细分题材底层的共同风格贝塔）
_STYLE_BUCKETS: list[tuple[str, float, tuple[str, ...]]] = [
    (
        "科技成长(AI/半导体/电子)",
        3.6,
        (
            "半导体", "芯片", "算力", "人工智能", "AI", "光模块", "CPO", "信创",
            "鸿蒙", "华为", "软件", "计算机", "通信", "消费电子", "电子", "机器人",
            "低空", "游戏", "传媒", "互联网", "数据要素", "液冷", "服务器", "PCB",
        ),
    ),
    (
        "新能源与高端制造",
        3.1,
        (
            "电池", "锂电", "光伏", "风电", "储能", "新能源", "汽车", "整车",
            "智能驾驶", "电力设备", "特高压", "机械", "自动化", "工业母机", "航运",
        ),
    ),
    (
        "大金融与红利公用",
        1.8,
        (
            "银行", "保险", "证券", "券商", "非银", "电力", "公用", "煤炭",
            "石油", "运营商", "高速", "水电", "红利", "央企", "建筑", "基建",
        ),
    ),
    (
        "大消费与医药医疗",
        2.3,
        (
            "白酒", "食品", "饮料", "家电", "零售", "旅游", "免税", "医药",
            "医疗", "生物", "创新药", "中药", "农业", "养殖", "纺织", "美容",
        ),
    ),
    (
        "周期资源与国防军工",
        3.0,
        (
            "有色", "黄金", "铜", "稀土", "化工", "钢铁", "地产", "房地产",
            "建材", "军工", "国防", "航天", "卫星", "航空", "船舶",
        ),
    ),
]


def classify_theme_lifecycle(
    *,
    limit_up_count: int,
    max_board: int,
    broken_count: int = 0,
    limit_down_count: int = 0,
    heat_score: float = 50.0,
    main_net_inflow: float = 0.0,
    leader_locked: bool = True,
    leader_pct: float = 9.9,
) -> dict[str, str]:
    """ADVICE-03：题材生命周期五阶段时钟与标准高低切战术指引。"""
    total_touch = max(1, limit_up_count + broken_count)
    broken_rate = broken_count / total_touch * 100.0

    # ⑤ 退潮出清期：空间龙断板大跌或题材出现跌停+高炸板
    if (limit_down_count >= 1 and broken_rate >= 45.0) or (leader_pct <= -5.0 and limit_up_count <= 2):
        return {
            "lifecycle_code": "recede",
            "lifecycle_stage": "⑤ 退潮出清期",
            "lifecycle_tone": "danger",
            "lifecycle_action": "全面回避该题材抄底反抽，防 A 字杀跌接飞刀",
        }

    # ④ 强分歧检验期：炸板率飙升或主力明显流出但前排活口尚存
    if broken_rate >= 38.0 or (main_net_inflow <= -3e8 and not leader_locked):
        return {
            "lifecycle_code": "divergence",
            "lifecycle_stage": "④ 强分歧检验期",
            "lifecycle_tone": "warn",
            "lifecycle_action": "去弱留强，观察核心前排能否分歧转一致或切入低位新支线（高低切）",
        }

    # ③ 高潮拥挤期：单日涨停 ≥15 家或热度逼近饱和（后排杂毛普涨）
    if limit_up_count >= 15 or (limit_up_count >= 10 and heat_score >= 88.0):
        return {
            "lifecycle_code": "climax",
            "lifecycle_stage": "③ 高潮拥挤期",
            "lifecycle_tone": "warn",
            "lifecycle_action": "严禁次日早盘接力缩量加速后排，持仓准备次日冲高分批兑现",
        }

    # ② 发酵主升期：晋级顺畅（≥3连板或涨停 ≥5 家且龙头封死/资金流入）
    if max_board >= 3 or (limit_up_count >= 5 and (leader_locked or main_net_inflow >= 0)):
        return {
            "lifecycle_code": "main_rise",
            "lifecycle_stage": "② 发酵主升期",
            "lifecycle_tone": "up",
            "lifecycle_action": "重仓聚焦换手卡位龙与百亿容量中军分时均线低吸",
        }

    # ① 启动试错期：首日/次日涨停 2~6 家、空间 1~2 板
    return {
        "lifecycle_code": "ignition",
        "lifecycle_stage": "① 启动试错期",
        "lifecycle_tone": "accent",
        "lifecycle_action": "聚焦首板早封先锋与逻辑最正宗的 20cm 弹性票",
    }


def resolve_macro_style(theme: str, industry: str = "", concepts: list[str] | None = None) -> tuple[str, float]:
    """将标的行业与细分概念映射至宏观风格贝塔赛道（用于隐性集中度穿透）。"""
    blob = " ".join([theme or "", industry or "", *(concepts or [])]).upper()
    for style_name, daily_vol, keywords in _STYLE_BUCKETS:
        for kw in keywords:
            if kw.upper() in blob:
                return style_name, daily_vol
    return "独立逻辑/其他", 2.4


class TradeAdvisorEngine:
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
    ) -> None:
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

        # 读取热缓存中的 GATE-01、主线题材矩阵与连板监管红线（若未命中则按轻量安全默认降级，不拖慢个股页）
        cached_intraday = await self._cache.get("intraday:overview:v2:ALL:1")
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
        )
        if cache_key:
            ttl = 15.0 if trading_calendar.is_market_live(dt) else 60.0
            await self._cache.set(cache_key, plan, ttl_seconds=ttl)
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

        # 1b. 右侧突破确认位：近 20 日压力位 / 90%筹码上沿
        raw_breakout = max(res20, float(cost_90[1]) if len(cost_90) == 2 else res20)
        breakout_px = round(max(raw_breakout, price * 1.015), digits)
        breakout_vol_req = 1.6 if board != MarketBoard.ETF else 1.3

        # 1c. 硬证伪止损位 & 第一理论目标位 & 实时盈亏比核算
        stop_candidates = [
            price - 1.8 * atr14,
            min(ma20, ma10) * 0.985,
            sup20 * 0.992,
        ]
        valid_stops = [s for s in stop_candidates if 0 < s < price * 0.985]
        stop_loss_px = round(max(valid_stops) if valid_stops else price * 0.94, digits)
        stop_loss_px = min(stop_loss_px, round(price * 0.98, digits))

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
            verdict_label = "⚠ 后排跟风 / 上方筹码套牢密集 · 盈亏比不足建议观望"
            verdict_tone = "warn"
            if profit_ratio < 45.0:
                reasons.append(f"上方套牢筹码偏重（当前获利盘仅 {profit_ratio:.1f}%，主峰 ¥{peak_price:.2f} 压制）")
            if high_reg_danger and reg_hit:
                reasons.append(f"触近交易所严重异动红线（10日偏离 {reg_hit['dev_10d_pct']:.1f}%），随时面临核按钮")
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
        if session in ("morning", "auction_match") and now_t < time(10, 30):
            t1_level = "high"
            t1_note = "早盘 09:30–10:30 波动剧烈期：A股 T+1 买入当日锁仓，若未封板需防范午后炸板或冲高回落日内大面风险"
        elif session == "afternoon" and now_t >= time(14, 20):
            t1_level = "low"
            t1_note = "尾盘 14:20–15:00 高确定性窗口：全天承接与分时均线结构已明朗，当日 T+1 锁仓日内回撤风险最低"
        elif session in ("post_market", "closed"):
            t1_level = "medium"
            t1_note = "当前已休市：建议在次日 09:20–09:25 竞价结合核按钮/弱转强强度与低吸观察带二次确认后执行"
        else:
            t1_level = "medium"
            t1_note = "盘中震荡换手时段：优先依托分时 VWAP 承接介入，避免在远离均价线 +4% 以上位置盲目追高锁仓"

        if im_basis is not None and float(im_basis) <= -8.0:
            t1_level = "high"
            t1_note += f"；叠加 IM 期指贴水 {float(im_basis):.1f}%（对冲情绪偏空），中小盘隔夜溢价承压"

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
        bars_map = self._lake.get_daily_bars_batch(syms, limit_per_symbol=60)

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
            )
            results.append(coach)

        # 按紧急级别排序（P0 > P1 > P2 > hold）
        priority_order = {"P0": 0, "P1": 1, "P2": 2, "HOLD": 3}
        results.sort(key=lambda x: (priority_order.get(x["priority"], 9), -abs(x["pnl_pct"])))
        return results

    @staticmethod
    def evaluate_single_position_exit(
        *,
        pos: dict[str, Any],
        quote: QuoteSnapshot | None,
        df: Any,
        was_prev_limit_up: bool,
        red_announcement: str | None,
        session: str,
    ) -> dict[str, Any]:
        """单只持仓四维卖点与移动止盈锁确定性评估（纯函数，便于单测全覆盖）。"""
        sym = pos["symbol"]
        board = normalize_symbol(sym).board
        digits = 3 if board == MarketBoard.ETF else 2
        avg_cost = float(pos.get("avg_cost") or 0.0)
        mkt_px = float(quote.price) if (quote and quote.price > 0) else float(pos.get("market_price") or avg_cost)
        pnl_pct = round((mkt_px / avg_cost - 1.0) * 100.0, 2) if avg_cost > 0 else 0.0
        opened_at = str(pos.get("opened_at") or "")

        # 从历史日线提取建仓以来最高价、MA5、BIAS5 与 ATR14
        peak_px = max(avg_cost, mkt_px, float(quote.high) if (quote and quote.high > 0) else mkt_px)
        atr14 = mkt_px * 0.03 if mkt_px > 0 else 0.1
        bias5 = 0.0
        ma5 = mkt_px
        has_long_upper_shadow = False

        if df is not None and not df.is_empty():
            rows = df.to_dicts()
            closes = np.asarray([float(r["close"]) for r in rows], dtype=np.float64)
            highs = np.asarray([float(r["high"]) for r in rows], dtype=np.float64)
            lows = np.asarray([float(r["low"]) for r in rows], dtype=np.float64)
            if len(closes) >= 5:
                ma5 = float(np.mean(closes[-5:]))
                if ma5 > 0:
                    bias5 = round((mkt_px - ma5) / ma5 * 100.0, 2)
            if len(closes) >= 3:
                atr_arr = TechnicalEngine._calc_atr(highs, lows, closes, min(14, len(closes) - 1))
                if len(atr_arr) > 0 and not np.isnan(float(atr_arr[-1])):
                    atr14 = float(atr_arr[-1])
            for r in rows:
                td = str(r.get("trade_date") or "")[:10]
                if not opened_at or td >= opened_at:
                    peak_px = max(peak_px, float(r.get("high") or 0.0))

        if quote and quote.high > 0 and quote.low > 0 and quote.high > quote.low:
            body_top = max(quote.open if quote.open > 0 else mkt_px, mkt_px)
            upper_shadow = quote.high - body_top
            if upper_shadow / max(quote.high - quote.low, 1e-4) >= 0.45 and quote.pct_chg > 0:
                has_long_upper_shadow = True

        max_pnl_pct = round((peak_px / avg_cost - 1.0) * 100.0, 2) if avg_cost > 0 else pnl_pct

        # 计算移动保本止盈锁 & ATR 追踪止盈线（ADVICE-02 规则 3）
        breakeven_stop = round(avg_cost * 1.012, digits) if avg_cost > 0 else None
        trailing_stop: float | None = None
        stop_mode = "initial"
        stop_mode_label = "初始预设止损"
        recommended_stop: float | None = pos.get("stop_loss")

        if max_pnl_pct >= 15.0 and avg_cost > 0:
            trailing_stop = round(max(avg_cost * 1.012, peak_px - 2.0 * atr14), digits)
            recommended_stop = trailing_stop
            stop_mode = "trailing_atr"
            stop_mode_label = f"ATR移动追踪止盈（曾浮盈+{max_pnl_pct:.1f}%）"
        elif max_pnl_pct >= 7.0 and breakeven_stop is not None:
            trailing_stop = breakeven_stop
            recommended_stop = max(recommended_stop or 0.0, breakeven_stop)
            stop_mode = "breakeven_lock"
            stop_mode_label = f"移动保本微利锁（成本×1.012，曾浮盈+{max_pnl_pct:.1f}%）"

        alerts: list[dict[str, str]] = []

        # 维度 4：基本面 / 公告证伪（最高优先级 P0）
        if red_announcement:
            alerts.append(
                {
                    "dimension": "falsification",
                    "priority": "P0",
                    "label": "基本面证伪清仓警报",
                    "detail": f"检出红灯风险公告：{red_announcement}，建议果断证伪离场",
                }
            )

        # 维度 1：短线接力「不及预期早盘纪律卖点」
        open_pct = (
            round((quote.open - quote.prev_close) / quote.prev_close * 100.0, 2)
            if (quote and quote.open > 0 and quote.prev_close > 0)
            else 0.0
        )
        vwap_est = (
            quote.amount / quote.volume
            if (quote and quote.volume > 0 and quote.amount > 0)
            else mkt_px
        )
        if was_prev_limit_up and (open_pct <= -2.0 or (session in ("morning", "auction_match") and mkt_px < vwap_est and quote and quote.pct_chg < 0)):
            alerts.append(
                {
                    "dimension": "morning_under_expect",
                    "priority": "P0",
                    "label": "不及预期早盘纪律卖点",
                    "detail": f"昨日涨停股今日开盘 {open_pct:+.2f}% 且弱于分时均价，杜绝幻想，逢反抽纪律止盈/止损",
                }
            )

        # 维度 3：硬止损 / 移动保本 / 追踪止盈线触发
        if recommended_stop is not None and mkt_px > 0 and mkt_px <= recommended_stop:
            alerts.append(
                {
                    "dimension": "trailing_stop_hit",
                    "priority": "P0",
                    "label": f"触及{stop_mode_label}",
                    "detail": f"现价 ¥{mkt_px:.{digits}f} 已跌破动态保护线 ¥{recommended_stop:.{digits}f}，执行锁定利润/风控离场",
                }
            )

        # 维度 2：主升趋势股「BIAS5 乖离极值分批止盈」
        is_20cm = board in (MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE)
        bias_thresh = 18.0 if is_20cm else 12.0
        if bias5 >= bias_thresh:
            extra = "并伴随长上影派发迹象" if has_long_upper_shadow else ""
            alerts.append(
                {
                    "dimension": "bias5_overheat",
                    "priority": "P1",
                    "label": "乖离极值分批止盈",
                    "detail": f"BIAS5 达 +{bias5:.1f}%（≥+{bias_thresh:.0f}% 过热阈值）{extra}，建议高抛兑现 1/2 锁定利润，余仓沿 MA5(¥{ma5:.{digits}f}) 格局持有",
                }
            )
        elif stop_mode in ("breakeven_lock", "trailing_atr"):
            alerts.append(
                {
                    "dimension": "stop_raised",
                    "priority": "P2",
                    "label": f"已激活{stop_mode_label}",
                    "detail": f"建议将止损保护上移至 ¥{recommended_stop:.{digits}f}，严防大幅浮盈坐过山车倒亏出局",
                }
            )

        top_priority = alerts[0]["priority"] if alerts else "HOLD"
        return {
            "symbol": sym,
            "name": pos.get("name") or sym,
            "avg_cost": avg_cost,
            "market_price": round(mkt_px, digits),
            "peak_price": round(peak_px, digits),
            "pnl_pct": pnl_pct,
            "max_pnl_pct": max_pnl_pct,
            "bias5": bias5,
            "atr14": round(atr14, digits),
            "stop_mode": stop_mode,
            "stop_mode_label": stop_mode_label,
            "recommended_stop": recommended_stop,
            "priority": top_priority,
            "alerts": alerts,
        }

    # =========================================================================
    # ADVICE-04：组合「隐性赛道共振集中度」与单日压力测试
    # =========================================================================
    async def evaluate_hidden_sector_concentration(
        self,
        positions: list[dict[str, Any]],
        total_capital: float,
    ) -> dict[str, Any]:
        """穿透个股行业与细分概念，识别不同代码背后的单一宏观风格贝塔过度集中风险（ADVICE-04）。"""
        if not positions or total_capital <= 0:
            return {
                "dominant_style": "空仓/无暴露",
                "dominant_style_share_pct": 0.0,
                "dominant_style_weight_pct": 0.0,
                "stress_test_daily_swing_pct": 0.0,
                "risk_level": "green",
                "warning": "",
                "style_breakdown": [],
            }

        syms = [p["symbol"] for p in positions]
        ind_map: dict[str, str] = {}
        concept_map: dict[str, list[str]] = {}
        try:
            async with self._db.session() as sess:
                sec_rows = (
                    await sess.execute(select(Security).where(Security.symbol.in_(syms)))
                ).scalars().all()
                ind_map = {s.symbol: s.industry or "" for s in sec_rows}
                c_rows = (
                    await sess.execute(select(SecurityConcept).where(SecurityConcept.symbol.in_(syms)))
                ).scalars().all()
                for c in c_rows:
                    concept_map.setdefault(c.symbol, []).append(c.concept_name)
        except Exception:  # noqa: BLE001
            pass

        return self.compute_concentration_deterministic(
            positions=positions,
            total_capital=total_capital,
            ind_map=ind_map,
            concept_map=concept_map,
        )

    @staticmethod
    def compute_concentration_deterministic(
        *,
        positions: list[dict[str, Any]],
        total_capital: float,
        ind_map: dict[str, str] | None = None,
        concept_map: dict[str, list[str]] | None = None,
    ) -> dict[str, Any]:
        """纯函数版隐性赛道集中度与单日压力测试核算（便于直接单测）。"""
        ind_map = ind_map or {}
        concept_map = concept_map or {}
        total_mv = sum(float(p.get("market_value") or 0.0) for p in positions)
        if total_mv <= 0 or total_capital <= 0:
            return {
                "dominant_style": "空仓/无暴露",
                "dominant_style_share_pct": 0.0,
                "dominant_style_weight_pct": 0.0,
                "stress_test_daily_swing_pct": 0.0,
                "risk_level": "green",
                "warning": "",
                "style_breakdown": [],
            }

        bucket_mv: dict[str, float] = {}
        bucket_members: dict[str, list[str]] = {}
        bucket_vol: dict[str, float] = {}

        for p in positions:
            sym = p["symbol"]
            mv = float(p.get("market_value") or 0.0)
            style_name, base_vol = resolve_macro_style(
                str(p.get("theme") or ""),
                ind_map.get(sym, ""),
                concept_map.get(sym, []),
            )
            # 20cm/30cm 弹性票放大单日波动弹性系数
            board = normalize_symbol(sym).board
            vol_mult = 1.35 if board in (MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE) else 1.0
            eff_vol = base_vol * vol_mult

            bucket_mv[style_name] = bucket_mv.get(style_name, 0.0) + mv
            bucket_members.setdefault(style_name, []).append(str(p.get("name") or sym))
            bucket_vol[style_name] = max(bucket_vol.get(style_name, 0.0), eff_vol)

        breakdown = [
            {
                "style": st,
                "market_value": round(mv, 2),
                "weight_pct": round(mv / total_capital * 100.0, 1),
                "share_of_invested_pct": round(mv / total_mv * 100.0, 1),
                "members": bucket_members[st],
            }
            for st, mv in sorted(bucket_mv.items(), key=lambda kv: kv[1], reverse=True)
        ]

        top = breakdown[0]
        # 压力测试：同赛道内部相关性按 0.88 叠加，跨赛道按 0.35 分散计算极端单日组合波动幅度(%)
        variance_sum = 0.0
        for b in breakdown:
            w = b["weight_pct"] / 100.0
            v = bucket_vol.get(b["style"], 2.5)
            variance_sum += (w * v) ** 2
        # 跨赛道协方差项
        for i in range(len(breakdown)):
            for j in range(i + 1, len(breakdown)):
                wi = breakdown[i]["weight_pct"] / 100.0
                wj = breakdown[j]["weight_pct"] / 100.0
                vi = bucket_vol.get(breakdown[i]["style"], 2.5)
                vj = bucket_vol.get(breakdown[j]["style"], 2.5)
                variance_sum += 2.0 * 0.35 * wi * wj * vi * vj

        # 极端风格回调冲击按 1.6 倍单日波动率估算
        stress_swing = round((variance_sum**0.5) * 1.6, 2)

        warning = ""
        risk_level = "green"
        if top["share_of_invested_pct"] >= 65.0 and top["weight_pct"] >= 35.0:
            risk_level = "red" if top["weight_pct"] >= 55.0 else "yellow"
            warning = (
                f"组合单一风格暴露过高（【{top['style']}】占已投仓位 {top['share_of_invested_pct']:.0f}% / 总资金 {top['weight_pct']:.1f}%，"
                f"含 {'、'.join(top['members'][:4])}）；若遇该风格退潮回调，预计组合单日极端波动 ±{stress_swing:.1f}%，"
                "建议搭配红利/低相关独立逻辑标的分散或严控总仓位"
            )
        elif stress_swing >= 4.0:
            risk_level = "yellow"
            warning = f"高弹性组合压力提醒：当前仓位结构预计极端风格切换单日波动可达 ±{stress_swing:.1f}%，注意分批止盈降波动"

        return {
            "dominant_style": top["style"],
            "dominant_style_share_pct": top["share_of_invested_pct"],
            "dominant_style_weight_pct": top["weight_pct"],
            "stress_test_daily_swing_pct": stress_swing,
            "risk_level": risk_level,
            "warning": warning,
            "style_breakdown": breakdown,
        }

    # =========================================================================
    # P1-1：组合真·风控 2.0（DuckDB 60日相关性矩阵 / Portfolio Heat / VaR / 渐进式仓位暴露）
    # =========================================================================
    async def evaluate_portfolio_quant_risk(
        self,
        positions: list[dict[str, Any]],
        total_capital: float,
        *,
        regime_cap_pct: float = 70.0,
    ) -> dict[str, Any]:
        """基于本地 DuckDB 历史日线实算组合 60 日相关性矩阵、Beta、历史 VaR(95%)、总在险风险与渐进式暴露。"""
        import asyncio

        syms = [str(p["symbol"]) for p in positions if p.get("symbol")]
        bars_map: dict[str, Any] = {}
        bench_df: Any = None
        macro_series_map: dict[str, list[dict[str, Any]]] = {}
        if syms and self._lake is not None:
            run_fn = getattr(self._lake, "run_async", None)
            macro_fn = getattr(self._lake, "get_global_macro_series_batch", None)

            async def _fetch_macro_safe() -> dict[str, list[dict[str, Any]]]:
                if macro_fn is None:
                    return {}
                ids = [
                    "US_10Y_REAL_TIPS",
                    "US_10Y",
                    "GLOBAL_VIX",
                    "ETF_GLD",
                    "ETF_SLV",
                    "ETF_FXI",
                    "ETF_QQQ",
                    "ETF_SPY",
                ]
                return await (run_fn(macro_fn, ids, 160) if callable(run_fn) else asyncio.to_thread(macro_fn, ids, 160))

            bars_coro = (
                run_fn(self._lake.get_daily_bars_batch, syms, 130)
                if callable(run_fn)
                else asyncio.to_thread(self._lake.get_daily_bars_batch, syms, 130)
            )
            bench_coro = (
                run_fn(self._lake.get_daily_bars, "000300.SH", limit=130, is_index=True, adjust="none")
                if callable(run_fn)
                else asyncio.to_thread(
                    lambda: self._lake.get_daily_bars(
                        "000300.SH", limit=130, is_index=True, adjust="none"
                    )
                )
            )
            res_bars, res_bench, res_macro = await asyncio.gather(
                bars_coro,
                bench_coro,
                _fetch_macro_safe(),
                return_exceptions=True,
            )
            bars_map = res_bars if isinstance(res_bars, dict) else {}
            bench_df = None if isinstance(res_bench, BaseException) else res_bench
            macro_series_map = res_macro if isinstance(res_macro, dict) else {}

        base_risk = self.compute_portfolio_quant_risk_deterministic(
            positions=positions,
            total_capital=total_capital,
            bars_map=bars_map,
            bench_df=bench_df,
            regime_cap_pct=regime_cap_pct,
        )
        base_risk["macro_stress_test"] = self.compute_portfolio_macro_stress_deterministic(
            positions=positions,
            total_capital=total_capital,
            bars_map=bars_map,
            macro_series_map=macro_series_map,
        )
        return base_risk

    @classmethod
    def compute_portfolio_macro_stress_deterministic(
        cls,
        *,
        positions: list[dict[str, Any]],
        total_capital: float,
        bars_map: dict[str, Any] | None = None,
        macro_series_map: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """P2：基于 DuckDB 持仓真实收益序列 × 全球宏观因子序列实算组合宏观 Beta 敞口与 4 大极端情景压力测试。"""
        bars_map = bars_map or {}
        macro_map = macro_series_map or {}
        cap = max(1.0, float(total_capital or 0.0))
        total_mv = sum(float(p.get("market_value") or 0.0) for p in positions)
        if not positions or total_mv <= 0:
            return {
                "available": False,
                "reason": "当前无持仓，暂不进行宏观因子敞口与情景压力测试",
                "factor_exposures": [],
                "stress_scenarios": [],
                "dominant_bet": "",
                "hedge_suggestions": [],
            }

        ret_by_sym: dict[str, dict[str, float]] = {}
        weight_by_sym: dict[str, float] = {}
        for p in positions:
            sym = str(p.get("symbol") or "")
            if not sym:
                continue
            weight_by_sym[sym] = weight_by_sym.get(sym, 0.0) + float(p.get("market_value") or 0.0) / cap
            if sym in bars_map and sym not in ret_by_sym:
                rs = cls._extract_return_series(bars_map[sym])
                if len(rs) >= 15:
                    ret_by_sym[sym] = rs

        corr_syms = [s for s in weight_by_sym if s in ret_by_sym]
        total_w = sum(weight_by_sym.values())
        port_rets: dict[str, float] = {}
        if corr_syms and total_w > 0:
            all_dates = sorted({d for s in corr_syms for d in ret_by_sym[s].keys()})[-120:]
            for d in all_dates:
                r_day = 0.0
                cov_w = 0.0
                for s in corr_syms:
                    rv = ret_by_sym[s].get(d)
                    if rv is not None:
                        r_day += weight_by_sym[s] * rv
                        cov_w += weight_by_sym[s]
                if cov_w >= total_w * 0.7:
                    # 归一化到当前已覆盖持仓的真实资金口径
                    port_rets[d] = r_day * (total_w / cov_w)

        if len(port_rets) < 15:
            return {
                "available": False,
                "reason": "持仓历史日线交集不足 15 个交易日，待行情同步后自动生成宏观压力测试",
                "factor_exposures": [],
                "stress_scenarios": [],
                "dominant_bet": "",
                "hedge_suggestions": [],
            }

        # 定义 6 大核心全球宏观因子（利率取日差分 bp，其余价格/波动率取日涨跌幅 %）
        factor_specs = [
            ("US_10Y_REAL_TIPS", "美债10Y实际利率", "diff_bp", 10.0, "+10bp"),
            ("GLOBAL_VIX", "CBOE恐慌指数VIX", "pct", 10.0, "+10%"),
            ("ETF_FXI", "海外中国大盘(FXI)", "pct", 1.0, "+1%"),
            ("ETF_QQQ", "纳指100成长(QQQ)", "pct", 1.0, "+1%"),
            ("ETF_GLD", "国际黄金(GLD)", "pct", 1.0, "+1%"),
            ("ETF_SPY", "标普500大盘(SPY)", "pct", 1.0, "+1%"),
        ]
        # 若 TIPS 序列缺省则回退真实名义 10Y (US_10Y)
        if len(macro_map.get("US_10Y_REAL_TIPS") or []) < 15 and len(macro_map.get("US_10Y") or []) >= 15:
            factor_specs[0] = ("US_10Y", "美债10Y名义利率", "diff_bp", 10.0, "+10bp")

        port_dates_sorted = sorted(port_rets.keys())
        exposures: list[dict[str, Any]] = []
        beta_lookup: dict[str, float] = {}

        for sid, label, mode, unit_scale, unit_label in factor_specs:
            rows = macro_map.get(sid) or []
            if len(rows) < 18:
                continue
            # 构造因子变动序列
            f_chg: dict[str, float] = {}
            for i in range(1, len(rows)):
                try:
                    prev_v = float(rows[i - 1]["value"])
                    cur_v = float(rows[i]["value"])
                    d_str = str(rows[i]["obs_date"])[:10]
                except (KeyError, TypeError, ValueError):
                    continue
                if mode == "diff_bp":
                    f_chg[d_str] = (cur_v - prev_v) * 100.0  # 百分点转 bp
                elif prev_v > 1e-9:
                    f_chg[d_str] = (cur_v / prev_v - 1.0) * 100.0  # 涨跌幅 %

            # 严格使用美盘 T-1（obs_date < td）对齐 A 股 T 日，避免收盘先后 13h 引发前视偏差，并校验真实日历间隔 <= 5 天且去重美股休市日
            from datetime import date as _date_cls

            f_dates = sorted(f_chg.keys())
            xs: list[float] = []
            ys: list[float] = []
            f_idx = 0
            last_used_fd: str | None = None
            for td in port_dates_sorted:
                while f_idx + 1 < len(f_dates) and f_dates[f_idx + 1] < td:
                    f_idx += 1
                if f_idx < len(f_dates) and f_dates[f_idx] < td:
                    fd_str = f_dates[f_idx]
                    if fd_str == last_used_fd:
                        continue
                    try:
                        day_gap = (_date_cls.fromisoformat(td) - _date_cls.fromisoformat(fd_str)).days
                    except ValueError:
                        continue
                    if 0 < day_gap <= 5:
                        xs.append(f_chg[fd_str])
                        ys.append(port_rets[td] * 100.0)  # 组合占总资金的日收益 %
                        last_used_fd = fd_str

            if len(xs) < 15:
                continue
            xa = np.asarray(xs, dtype=np.float64)
            ya = np.asarray(ys, dtype=np.float64)
            x_var = float(np.var(xa, ddof=1))
            x_std = float(np.std(xa, ddof=1))
            y_std = float(np.std(ya, ddof=1))
            if x_var <= 1e-10 or y_std <= 1e-10:
                continue
            cov = float(np.cov(ya, xa, ddof=1)[0, 1])
            beta_per_unit = cov / x_var
            corr = float(cov / (x_std * y_std))
            impact_per_step = round(beta_per_unit * unit_scale, 2)
            beta_lookup[sid] = beta_per_unit
            exposures.append(
                {
                    "series_id": sid,
                    "label": label,
                    "sample_days": len(xs),
                    "corr": round(corr, 2),
                    "unit_label": unit_label,
                    "impact_pct_per_unit": impact_per_step,
                    "direction": (
                        "正敏感(顺风)" if impact_per_step >= 0.15 else ("负敏感(承压)" if impact_per_step <= -0.15 else "低敏感")
                    ),
                }
            )

        # 4 大极端情景压力测试（组合占总资金预估损益% 与 元）
        rate_key = "US_10Y_REAL_TIPS" if "US_10Y_REAL_TIPS" in beta_lookup else "US_10Y"
        scenario_specs = [
            ("rate_shock_30bp", "美债利率急升冲击 (+30bp)", rate_key, 30.0, "长久期科技成长承压，检验组合抗折现率冲击能力"),
            ("vix_spike_35pct", "全球恐慌波动飙升 (VIX +35%)", "GLOBAL_VIX", 35.0, "模拟海外黑天鹅/流动性收紧引发跨市场去杠杆"),
            ("fxi_drop_5pct", "离岸中国资产回撤 (FXI -5%)", "ETF_FXI", -5.0, "模拟外资流出与人民币汇率承压传导至 A 股"),
            ("qqq_drop_5pct", "纳指科技风险收缩 (QQQ -5%)", "ETF_QQQ", -5.0, "模拟全球 AI/科技主线共振回调对持仓的拖拽"),
        ]
        scenarios: list[dict[str, Any]] = []
        for sc_id, sc_name, fk, shock_val, sc_desc in scenario_specs:
            if fk not in beta_lookup:
                continue
            est_pct = round(max(-18.0, min(18.0, beta_lookup[fk] * shock_val)), 2)
            est_yuan = round(cap * est_pct / 100.0, 2)
            scenarios.append(
                {
                    "scenario_id": sc_id,
                    "name": sc_name,
                    "est_pnl_pct": est_pct,
                    "est_pnl_yuan": est_yuan,
                    "severity": "danger" if est_pct <= -2.5 else ("warn" if est_pct <= -1.0 else "ok"),
                    "description": sc_desc,
                }
            )

        exposures.sort(key=lambda x: abs(x["corr"]), reverse=True)
        dominant_bet = ""
        hedge_suggestions: list[str] = []
        if exposures:
            top_e = exposures[0]
            dominant_bet = (
                f"当前持仓最敏感的全球宏观因子为「{top_e['label']}」（相关系数 {top_e['corr']:+.2f}，"
                f"每变动 {top_e['unit_label']} 预计影响总资金 {top_e['impact_pct_per_unit']:+.2f}%）。"
            )
        worst_sc = min(scenarios, key=lambda x: x["est_pnl_pct"]) if scenarios else None
        if worst_sc and worst_sc["est_pnl_pct"] <= -2.0:
            if worst_sc["scenario_id"] == "rate_shock_30bp":
                hedge_suggestions.append("组合对美债实际利率上行敏感，可适度配置红利低波 ETF (512890.SH) 或现金缓冲缩短久期。")
            elif worst_sc["scenario_id"] == "vix_spike_35pct":
                hedge_suggestions.append("组合在海外高波冲击下回撤偏大，建议配置 10%~15% 黄金 ETF (518880.SH) 或 30 年国债 ETF (511090.SH) 对冲尾部波动。")
            else:
                hedge_suggestions.append("组合与海外风险偏好联动偏强，宜避免同质化成长满仓，引入低相关内需防御标的。")
        elif exposures:
            hedge_suggestions.append("当前持仓对单一海外极端宏观冲击的预计回撤可控，维持止损纪律即可。")

        return {
            "available": len(exposures) > 0,
            "reason": "" if exposures else "全球宏观历史序列暂未覆盖当前持仓区间（可在全球宏观页点击同步后生效）",
            "factor_exposures": exposures,
            "stress_scenarios": scenarios,
            "dominant_bet": dominant_bet,
            "hedge_suggestions": hedge_suggestions,
        }

    @staticmethod
    def _extract_return_series(df: Any) -> dict[str, float]:
        """从 Polars DataFrame 提取按交易日索引的日收益率字典（小数口径）。"""
        if df is None or getattr(df, "is_empty", lambda: True)():
            return {}
        dates = [str(d) for d in df["trade_date"].to_list()]
        closes = [float(x) for x in df["close"].to_list()]
        out: dict[str, float] = {}
        for i in range(1, len(closes)):
            if closes[i - 1] > 0 and closes[i] > 0:
                out[dates[i]] = (closes[i] - closes[i - 1]) / closes[i - 1]
        return out

    @classmethod
    def compute_portfolio_quant_risk_deterministic(
        cls,
        *,
        positions: list[dict[str, Any]],
        total_capital: float,
        bars_map: dict[str, Any] | None = None,
        bench_df: Any = None,
        regime_cap_pct: float = 70.0,
    ) -> dict[str, Any]:
        """纯函数版组合真·风控 2.0 核算（便于直接单测与买前体检复用）。"""
        bars_map = bars_map or {}
        cap = max(1.0, float(total_capital or 0.0))
        total_mv = sum(float(p.get("market_value") or 0.0) for p in positions)
        total_pnl = sum(float(p.get("unrealized_pnl") or 0.0) for p in positions)
        invested_pct = round(total_mv / cap * 100.0, 1)
        profit_cushion_pct = round(total_pnl / cap * 100.0, 2)
        gate_cap = max(0.0, min(100.0, float(regime_cap_pct)))

        # 1. Portfolio Heat（组合总止损在险风险：若全部持仓同时触及止损，总资金最大回撤%）
        per_pos_heat: list[dict[str, Any]] = []
        total_risk_yuan = 0.0
        stop_missing_cnt = 0
        for p in positions:
            sym = str(p.get("symbol") or "")
            name = str(p.get("name") or sym)
            mv = float(p.get("market_value") or 0.0)
            shares = float(p.get("shares") or 0.0)
            mkt_px = float(p.get("market_price") or p.get("avg_cost") or 0.0)
            stop_px = p.get("stop_loss")
            if stop_px is not None and float(stop_px) > 0 and mkt_px > 0 and shares > 0:
                risk_yuan = max(0.0, (mkt_px - float(stop_px)) * shares)
                missing = False
            else:
                # 未设硬止损按默认 7% 波动风险计提，并提示补全止损位
                risk_yuan = max(0.0, mv * 0.07)
                missing = True
                stop_missing_cnt += 1
            total_risk_yuan += risk_yuan
            per_pos_heat.append(
                {
                    "symbol": sym,
                    "name": name,
                    "risk_yuan": round(risk_yuan, 2),
                    "risk_pct_of_capital": round(risk_yuan / cap * 100.0, 2),
                    "stop_missing": missing,
                }
            )

        portfolio_heat_pct = round(total_risk_yuan / cap * 100.0, 2)
        heat_level = (
            "red"
            if portfolio_heat_pct >= 6.0
            else ("yellow" if portfolio_heat_pct >= 4.0 else "green")
        )

        # 2. 基于 DuckDB 实算近 60 日收益率相关性矩阵、组合 Realized Beta 与历史 VaR(95%)
        ret_by_sym: dict[str, dict[str, float]] = {}
        name_by_sym: dict[str, str] = {}
        weight_by_sym: dict[str, float] = {}
        for p in positions:
            sym = str(p.get("symbol") or "")
            if not sym:
                continue
            name_by_sym[sym] = str(p.get("name") or sym)
            weight_by_sym[sym] = weight_by_sym.get(sym, 0.0) + float(p.get("market_value") or 0.0) / cap
            if sym in bars_map and sym not in ret_by_sym:
                rs = cls._extract_return_series(bars_map[sym])
                if len(rs) >= 15:
                    ret_by_sym[sym] = rs

        corr_syms = [sym for sym in weight_by_sym if sym in ret_by_sym]
        total_weight = sum(weight_by_sym.values())
        covered_weight = sum(weight_by_sym[sym] for sym in corr_syms)
        history_coverage_pct = 100.0 * covered_weight / total_weight if total_weight > 0 else 0.0
        corr_names = [name_by_sym[s] for s in corr_syms]
        corr_matrix: list[list[float | None]] = []
        high_corr_pairs: list[dict[str, Any]] = []

        for i, sa in enumerate(corr_syms):
            row_vals: list[float | None] = []
            ra = ret_by_sym[sa]
            for j, sb in enumerate(corr_syms):
                if i == j:
                    row_vals.append(1.0)
                    continue
                rb = ret_by_sym[sb]
                common_d = sorted(set(ra.keys()) & set(rb.keys()))[-60:]
                if len(common_d) < 15:
                    row_vals.append(None)
                    continue
                va = np.asarray([ra[d] for d in common_d], dtype=np.float64)
                vb = np.asarray([rb[d] for d in common_d], dtype=np.float64)
                sa_std = float(np.std(va))
                sb_std = float(np.std(vb))
                if sa_std <= 1e-10 or sb_std <= 1e-10:
                    corr_v = 0.0
                else:
                    corr_v = float(np.corrcoef(va, vb)[0, 1])
                    if np.isnan(corr_v) or np.isinf(corr_v):
                        corr_v = 0.0
                corr_r = round(corr_v, 2)
                row_vals.append(corr_r)
                if j > i and corr_r >= 0.72:
                    high_corr_pairs.append(
                        {
                            "sym_a": sa,
                            "name_a": name_by_sym[sa],
                            "sym_b": sb,
                            "name_b": name_by_sym[sb],
                            "corr": corr_r,
                        }
                    )
            corr_matrix.append(row_vals)
        high_corr_pairs.sort(key=lambda x: x["corr"], reverse=True)

        # 计算真实历史组合收益序列 → 95% 历史单日 VaR & 相对沪深 300 Realized Beta
        method = "insufficient_history"
        var_95_pct: float | None = None
        daily_vol_pct: float | None = None
        portfolio_beta: float | None = None
        if corr_syms:
            all_dates_union = sorted({d for s in corr_syms for d in ret_by_sym[s].keys()})[-60:]
            port_rets_by_date: dict[str, float] = {}
            for d in all_dates_union:
                day_r = 0.0
                covered_w = 0.0
                for s in corr_syms:
                    rv = ret_by_sym[s].get(d)
                    if rv is not None:
                        day_r += weight_by_sym[s] * rv
                        covered_w += weight_by_sym[s]
                # Missing positive-weight histories are not cash; only use coverage-complete days.
                if total_weight > 0 and covered_w >= total_weight - 1e-9:
                    port_rets_by_date[d] = day_r
            if len(port_rets_by_date) >= 15:
                method = "duckdb_realized"
                p_arr = np.asarray(list(port_rets_by_date.values()), dtype=np.float64)
                daily_vol_pct = round(float(np.std(p_arr, ddof=1)) * 100.0, 2)
                p05 = float(np.percentile(p_arr, 5))
                var_95_pct = round(abs(min(0.0, p05)) * 100.0, 2)

                bench_rets = cls._extract_return_series(bench_df)
                if bench_rets:
                    b_common = sorted(set(port_rets_by_date.keys()) & set(bench_rets.keys()))[-60:]
                    if len(b_common) >= 15:
                        pa = np.asarray([port_rets_by_date[d] for d in b_common], dtype=np.float64)
                        ba = np.asarray([bench_rets[d] for d in b_common], dtype=np.float64)
                        b_var = float(np.var(ba, ddof=1))
                        if b_var > 1e-10:
                            cov = float(np.cov(pa, ba, ddof=1)[0, 1])
                            portfolio_beta = round(cov / b_var, 2)

        # 3. 渐进式仓位暴露（Progressive Exposure — Minervini 顺风扩仓 / 逆风缩仓原则）
        if not positions:
            rec_max = round(min(gate_cap, 30.0), 1)
            prog_stage = "空仓试错先锋期"
            prog_tone = "accent"
            prog_guidance = (
                f"当前空仓起步：建议先用 ≤{rec_max:.0f}% 先锋仓验证赚钱效应，切忌一次性打满。"
            )
        elif portfolio_heat_pct >= 6.0:
            rec_max = round(invested_pct, 1)
            prog_stage = "在险风险超载 · 冻结扩仓"
            prog_tone = "danger"
            prog_guidance = (
                f"组合总止损在险风险达 {portfolio_heat_pct:.1f}%（突破 6% 红线），"
                "严禁继续加仓，优先收紧止损或减仓降低总热度。"
            )
        elif profit_cushion_pct < -0.5 and invested_pct >= 25.0:
            rec_max = round(min(gate_cap, max(20.0, invested_pct - 10.0)), 1)
            prog_stage = "逆风浮亏收缩期"
            prog_tone = "warn"
            prog_guidance = (
                f"现有持仓处于浮亏状态（浮盈安全垫 {profit_cushion_pct:+.2f}%），"
                "严禁逆势摊平加仓，先去弱留强待仓位转正后再扩仓。"
            )
        elif profit_cushion_pct >= 2.0 and portfolio_heat_pct < 4.5:
            rec_max = round(gate_cap, 1)
            prog_stage = "顺风浮盈扩仓期"
            prog_tone = "ok"
            prog_guidance = (
                f"已有 {profit_cushion_pct:+.2f}% 浮盈安全垫且在险风险仅 {portfolio_heat_pct:.1f}%，"
                f"允许围绕主线顺势扩仓至大盘闸门上限 {rec_max:.0f}%。"
            )
        else:
            rec_max = round(min(gate_cap, max(invested_pct, 50.0)), 1)
            prog_stage = "底仓稳健观察期"
            prog_tone = "accent"
            prog_guidance = (
                f"当前仓位 {invested_pct:.1f}% / 安全垫 {profit_cushion_pct:+.2f}%，"
                f"建议在 {rec_max:.0f}% 以内精选核心，待底仓拉出利润并上移保本止损后再扩仓。"
            )

        incremental_budget_pct = round(max(0.0, rec_max - invested_pct), 1)
        return {
            "method": method,
            "window_days": 60,
            "history_coverage_pct": round(history_coverage_pct, 1),
            "portfolio_heat_pct": portfolio_heat_pct,
            "total_risk_yuan": round(total_risk_yuan, 2),
            "heat_level": heat_level,
            "stop_missing_count": stop_missing_cnt,
            "per_position_heat": per_pos_heat,
            "daily_vol_pct": daily_vol_pct,
            "var_95_pct": var_95_pct,
            "portfolio_beta": portfolio_beta,
            "correlation_matrix": {
                "symbols": corr_syms,
                "names": corr_names,
                "matrix": corr_matrix,
            },
            "high_corr_pairs": high_corr_pairs,
            "progressive_exposure": {
                "invested_pct": invested_pct,
                "profit_cushion_pct": profit_cushion_pct,
                "gate_cap_pct": round(gate_cap, 1),
                "recommended_max_exposure_pct": rec_max,
                "incremental_budget_pct": incremental_budget_pct,
                "stage_label": prog_stage,
                "tone": prog_tone,
                "guidance": prog_guidance,
            },
        }

    # =========================================================================
    # V4 买前 6 项「反冲动冷静闸门」风控体检卡（Pre-Trade Risk Checklist）
    # =========================================================================
    async def run_pre_trade_checklist(
        self,
        raw_symbol: str,
        *,
        entry_price: float | None = None,
        stop_loss: float | None = None,
        target_price: float | None = None,
        planned_amount: float | None = None,
    ) -> dict[str, Any]:
        """执行 6 项确定性买前风控体检（总闸门/公告排雷/盈亏比与套牢盘/隐性集中度/衍生品多空/连亏情绪）。"""
        import asyncio

        upper_sym = raw_symbol.strip().upper()
        is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
        norm = normalize_symbol(raw_symbol, is_index=is_index)
        symbol = norm.standard

        plan = await self.build_stock_trade_plan(symbol)
        # 轻量并发补齐：持仓概览、个股期权/两融融合、日K高阶指标（上方套牢盘/SuperTrend）
        async def _safe(coro: Any, timeout: float = 2.5) -> Any:
            try:
                return await asyncio.wait_for(coro, timeout=timeout)
            except Exception:  # noqa: BLE001
                return None

        async def _load_bars() -> Any:
            if self._market_sync is not None:
                return await self._market_sync.ensure_period_bars(
                    symbol, period="day", limit=150, adjust="qfq"
                )
            return (self._lake.get_daily_bars(symbol, limit=150, is_index=is_index), "lake")

        pf_data, opt_fusion, df_pair, cached_intraday = await asyncio.gather(
            _safe(self._risk.get_portfolio_overview(), 2.0),
            _safe(self._options.get_stock_derivatives_fusion(symbol), 2.5)
            if self._options is not None
            else asyncio.sleep(0, result=None),
            _safe(_load_bars(), 2.0),
            _safe(self._cache.get("intraday:overview:v2:ALL:1"), 1.0),
        )

        price = float(entry_price or plan.get("current_price") or plan.get("price") or 0.0)
        stop = float(stop_loss or plan.get("stop_loss_price") or 0.0)
        target = float(target_price or plan.get("target_price_1") or plan.get("target_price") or 0.0)

        analysis = (
            self._tech.analyze(df_pair[0], symbol=symbol, name=plan.get("name") or symbol)
            if (isinstance(df_pair, tuple) and not df_pair[0].is_empty())
            else {}
        )
        chip = analysis.get("chip_summary") or {}
        has_overhead = chip.get("overhead_supply_pct") is not None
        overhead_pct = float(chip.get("overhead_supply_pct") or 0.0)
        overhead_peak = chip.get("max_overhead_peak_price")
        ind = analysis.get("indicators") or {}
        st_dir_arr = ind.get("supertrend_dir") or []
        st_val_arr = ind.get("supertrend") or []
        st_dir = st_dir_arr[-1] if st_dir_arr else None
        st_val = st_val_arr[-1] if st_val_arr else None

        checks: list[dict[str, Any]] = []

        # 1. 大盘红绿灯总闸门与仓位上限
        gate = (cached_intraday or {}).get("gate") or {}
        gate_mode = str(gate.get("mode") or plan.get("gate_mode") or "UNKNOWN")
        cap_raw = gate.get("position_cap_pct")
        gate_cap = int(cap_raw) if cap_raw is not None else {"OFFENSIVE": 80, "DEFENSIVE_FREEZE": 15, "STRUCTURAL_DIVERGENCE": 50}.get(gate_mode, 0)
        if gate_mode == "UNKNOWN":
            checks.append({"id": "market_gate", "title": "大盘红绿灯", "status": "warn", "summary": "盘面数据不足，未评估开仓许可"})
        elif gate_mode == "DEFENSIVE_FREEZE":
            checks.append(
                {
                    "id": "market_gate",
                    "title": "大盘红绿灯总闸门",
                    "status": "block",
                    "summary": f"退潮防守局（总仓位上限 {gate_cap}%），严禁盲目开新仓",
                }
            )
        elif gate_mode == "OFFENSIVE":
            checks.append(
                {
                    "id": "market_gate",
                    "title": "大盘红绿灯总闸门",
                    "status": "pass",
                    "summary": f"主升进攻局（建议总仓位上限 {gate_cap}%），允许围绕主线开仓",
                }
            )
        else:
            checks.append(
                {
                    "id": "market_gate",
                    "title": "大盘红绿灯总闸门",
                    "status": "warn",
                    "summary": f"结构分歧局（建议总仓位 ≤ {gate_cap}%），仅适合低吸/核心不追后排",
                }
            )

        # 2. 巨潮公告排雷与异常波动红线
        risk_lv = str(plan.get("risk_level") or "unknown")
        if risk_lv not in ("green", "yellow", "red"):
            checks.append({"id": "risk_radar", "title": "公告排雷与监管红线", "status": "warn", "summary": "排雷数据不可用，未评估"})
        elif risk_lv == "red":
            checks.append(
                {
                    "id": "risk_radar",
                    "title": "公告排雷与监管红线",
                    "status": "block",
                    "summary": "触发红灯风险公告或严重异动监管红线，强烈建议回避",
                }
            )
        elif risk_lv == "yellow":
            checks.append(
                {
                    "id": "risk_radar",
                    "title": "公告排雷与监管红线",
                    "status": "warn",
                    "summary": "存在黄灯关注事项（如减持计划/业绩波动），控制单票仓位",
                }
            )
        else:
            checks.append(
                {
                    "id": "risk_radar",
                    "title": "公告排雷与监管红线",
                    "status": "pass",
                    "summary": "近期无红黄灯雷区公告，合规与异动状态正常",
                }
            )

        # 3. 盈亏比 + 上方套牢盘阻力带 + SuperTrend 趋势状态
        rr = (
            round((target - price) / (price - stop), 2)
            if (price > 0 and stop > 0 and target > price and price > stop)
            else None
        )
        rr_ok = rr is not None and rr >= 2.0
        if rr is None:
            checks.append({"id": "rr_overhead", "title": "盈亏比与上方套牢盘", "status": "block", "summary": "价位无效，需满足 0 < 止损价 < 入场价 < 目标价"})
        elif not has_overhead:
            checks.append({"id": "rr_overhead", "title": "盈亏比与上方套牢盘", "status": "warn", "summary": f"盈亏比 {rr:.2f}:1；K 线/筹码数据不足，未评估抛压"})
        elif rr < 1.2 or overhead_pct >= 32.0:
            checks.append(
                {
                    "id": "rr_overhead",
                    "title": "盈亏比与上方套牢盘",
                    "status": "block" if (rr is not None and rr < 1.0) else "warn",
                    "summary": (
                        f"盈亏比 {rr:.2f}:1" if rr is not None else "未测算盈亏比"
                    )
                    + f" · 上方+3%~15%套牢筹码 {overhead_pct:.1f}%"
                    + (f"（压力峰 {overhead_peak}）" if overhead_peak else ""),
                }
            )
        elif st_dir is not None and st_dir < 0:
            checks.append(
                {
                    "id": "rr_overhead",
                    "title": "盈亏比与趋势位置",
                    "status": "warn",
                    "summary": f"价格仍处 SuperTrend 空头轨({st_val})下方 · 上方套牢 {overhead_pct:.1f}%",
                }
            )
        else:
            checks.append(
                {
                    "id": "rr_overhead",
                    "title": "盈亏比与上方套牢盘",
                    "status": "pass" if rr_ok and overhead_pct < 18.0 else "warn",
                    "summary": (
                        f"盈亏比 {rr:.2f}:1" if rr is not None else "赔率尚可"
                    )
                    + f" · 上方套牢盘仅 {overhead_pct:.1f}%（抛压较轻）",
                }
            )

        # 4. 组合隐性赛道集中度 + Portfolio Heat 总在险风险 + 60日真实相关性穿透
        total_cap = float((pf_data or {}).get("total_capital") or 500_000.0)
        existing_positions = list((pf_data or {}).get("positions") or [])
        sim_amt = float(planned_amount or (total_cap * 0.15))
        sim_shares = int(sim_amt / max(price, 0.01)) if price > 0 else 0
        sim_positions = [
            *existing_positions,
            {
                "symbol": symbol,
                "name": plan.get("name") or symbol,
                "theme": plan.get("theme") or "",
                "shares": sim_shares,
                "market_price": price,
                "stop_loss": stop if stop > 0 else None,
                "market_value": sim_amt,
                "weight_pct": round(sim_amt / max(total_cap, 1.0) * 100.0, 2),
            },
        ]
        conc = self.compute_concentration_deterministic(
            positions=sim_positions, total_capital=total_cap
        )
        # 实算模拟买入后的 Portfolio Heat 与与现有持仓的最高 60 日收益率相关性
        sim_quant = await self.evaluate_portfolio_quant_risk(
            sim_positions, total_cap, regime_cap_pct=float(gate_cap)
        )
        sim_heat = float(sim_quant.get("portfolio_heat_pct") or 0.0)
        max_corr_peer: tuple[str, float] | None = None
        for hp in sim_quant.get("high_corr_pairs") or []:
            if hp["sym_a"] == symbol:
                max_corr_peer = (hp["name_b"], float(hp["corr"]))
                break
            if hp["sym_b"] == symbol:
                max_corr_peer = (hp["name_a"], float(hp["corr"]))
                break

        if pf_data is None:
            checks.append({"id": "concentration", "title": "组合相关性与在险风险 (Heat)", "status": "warn", "summary": "持仓快照不可用，未评估组合风险"})
        elif sim_heat >= 6.0 or conc["risk_level"] == "red":
            heat_note = (
                f"组合总止损在险风险将升至 {sim_heat:.1f}%（超 6% 红线）"
                if sim_heat >= 6.0
                else f"买入后【{conc['dominant_style']}】占总资金达 {conc['dominant_style_weight_pct']:.1f}%"
            )
            checks.append(
                {
                    "id": "concentration",
                    "title": "组合相关性与在险风险 (Heat)",
                    "status": "block",
                    "summary": f"{heat_note}（极端波动 ±{conc['stress_test_daily_swing_pct']:.1f}%）",
                }
            )
        elif max_corr_peer is not None or conc["risk_level"] == "yellow" or sim_heat >= 4.5:
            corr_note = (
                f"与持仓「{max_corr_peer[0]}」近60日相关性达 {max_corr_peer[1]:.2f} · "
                if max_corr_peer
                else ""
            )
            checks.append(
                {
                    "id": "concentration",
                    "title": "组合相关性与在险风险 (Heat)",
                    "status": "warn",
                    "summary": (
                        f"{corr_note}预计组合在险风险 {sim_heat:.1f}% · "
                        f"主风格【{conc['dominant_style']}】占已投仓位 {conc['dominant_style_share_pct']:.0f}%"
                    ),
                }
            )
        elif existing_positions and sim_quant.get("method") != "duckdb_realized":
            checks.append({"id": "concentration", "title": "组合相关性与在险风险 (Heat)", "status": "warn", "summary": "持仓日线覆盖不足，未评估组合相关性"})
        else:
            checks.append(
                {
                    "id": "concentration",
                    "title": "组合相关性与在险风险 (Heat)",
                    "status": "pass",
                    "summary": (
                        f"组合分散良好 · 预计总在险风险 {sim_heat:.1f}%（<4.5%）· "
                        f"主风格 {conc['dominant_style'] or '均衡'} {conc['dominant_style_weight_pct']:.1f}%"
                    ),
                }
            )

        # 5. 个股两融与期权/机构多空画像
        if isinstance(opt_fusion, dict) and opt_fusion.get("fusion") and opt_fusion["fusion"].get("score") is not None:
            f_obj = opt_fusion.get("fusion") or {}
            cp_obj = opt_fusion.get("capital_profile") or {}
            f_score = float(f_obj["score"]) if f_obj.get("score") is not None else 50.0
            cp_code = str(cp_obj.get("profile_code") or "")
            if cp_code == "retail_leverage_baghold" or f_score <= 35.0:
                checks.append(
                    {
                        "id": "derivatives_capital",
                        "title": "两融机构与期权多空",
                        "status": "block" if cp_code == "retail_leverage_baghold" else "warn",
                        "summary": f"联动评分 {f_score:.0f}分 · {cp_obj.get('label') or f_obj.get('regime')}",
                    }
                )
            elif f_score >= 55.0:
                checks.append(
                    {
                        "id": "derivatives_capital",
                        "title": "两融机构与期权多空",
                        "status": "pass",
                        "summary": f"联动评分 {f_score:.0f}分（{f_obj.get('regime')}）· {cp_obj.get('label', '')}",
                    }
                )
            else:
                checks.append(
                    {
                        "id": "derivatives_capital",
                        "title": "两融机构与期权多空",
                        "status": "warn",
                        "summary": f"联动评分 {f_score:.0f}分（{f_obj.get('regime', '均衡')}）· 留意衍生品对冲动向",
                    }
                )
        else:
            checks.append(
                {
                    "id": "derivatives_capital",
                    "title": "两融机构与期权多空",
                    "status": "warn",
                    "summary": "衍生品数据不可用，未评估",
                }
            )

        # 6. 个人 Tilt 情绪与连亏熔断检查
        tilt = (cached_intraday or {}).get("tilt_alert") or {}
        if "triggered" not in tilt:
            checks.append({"id": "tilt_guard", "title": "账户连亏与情绪熔断", "status": "warn", "summary": "熔断状态不可用，未评估"})
        elif tilt.get("triggered"):
            checks.append(
                {
                    "id": "tilt_guard",
                    "title": "账户连亏与情绪熔断",
                    "status": "block",
                    "summary": str(tilt.get("message") or "触发防上头熔断保护，建议暂停开新仓冷静复盘"),
                }
            )
        else:
            checks.append(
                {
                    "id": "tilt_guard",
                    "title": "账户连亏与情绪熔断",
                    "status": "pass",
                    "summary": "近期无连续亏损触发熔断，纪律状态正常",
                }
            )

        # 7. 本地反思记忆（P1-4：召回历史同类标的/题材/环境交易胜率与错题教训）
        if self._memory is not None:
            try:
                mem = await self._memory.recall_context(
                    symbol=symbol,
                    theme=str(plan.get("theme") or ""),
                    market_stage=str(gate.get("label") or gate_mode),
                    max_lessons=3,
                )
                if mem.get("has_memory"):
                    m_status = str(mem.get("status") or "pass")
                    m_summary = (
                        mem.get("risk_bias_warning")
                        or mem.get("personal_edge_note")
                        or (
                            mem["lessons"][0]["summary"]
                            if mem.get("lessons")
                            else "已核对历史交易反思记录，未命中高危复发错题"
                        )
                    )
                    checks.append(
                        {
                            "id": "reflective_memory",
                            "title": "历史同类情景反思记忆",
                            "status": m_status if m_status in ("pass", "warn", "block") else "pass",
                            "summary": m_summary,
                        }
                    )
            except Exception:  # noqa: BLE001
                pass

        block_cnt = sum(1 for c in checks if c["status"] == "block")
        warn_cnt = sum(1 for c in checks if c["status"] == "warn")
        pass_cnt = sum(1 for c in checks if c["status"] == "pass")
        total_chk = max(1, len(checks))
        readiness_score = round(
            max(
                0.0,
                min(
                    100.0,
                    (pass_cnt * 100.0 + warn_cnt * 45.0) / total_chk - block_cnt * 15.0,
                ),
            ),
            0,
        )

        if block_cnt >= 1:
            verdict = "禁止冲动开仓（存在红灯阻断项）"
            verdict_tone = "danger"
        elif warn_cnt >= 3:
            verdict = "审慎轻仓试错（黄灯项较多）"
            verdict_tone = "warn"
        elif warn_cnt >= 1:
            verdict = "满足基本风控，按计划严格执行止损"
            verdict_tone = "accent"
        else:
            verdict = "已通过当前规则检查，不代表未来胜率"
            verdict_tone = "ok"

        return {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": symbol,
            "name": plan.get("name") or symbol,
            "entry_price": round(price, 3),
            "stop_loss": round(stop, 3),
            "target_price": round(target, 3),
            "risk_reward_ratio": rr,
            "overhead_supply_pct": round(overhead_pct, 2),
            "supertrend_price": st_val,
            "supertrend_dir": st_dir,
            "readiness_score": readiness_score,
            "block_count": block_cnt,
            "warn_count": warn_cnt,
            "pass_count": pass_cnt,
            "verdict": verdict,
            "verdict_tone": verdict_tone,
            "checks": checks,
        }
