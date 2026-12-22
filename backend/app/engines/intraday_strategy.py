"""盘中大盘环境「红绿灯总闸门（GATE-01）」与七大 A 股 T+1 盘中实战策略独立引擎（STRAT-01 ~ STRAT-07）。

严格遵守 ROADMAP_V2_2_INTRADAY.md 第 0 节工程红线：
1. 独立拆分模块，严禁向 `short_term.py` 堆砌新策略；
2. 零付费数据源与防封禁：全市场扫描 100% 复用 `MarketUniverseEngine` 的 24 帧内存环形队列与实时 `VWAP`，仅对初筛入围的小样本候选标的（<= 30 只）按需拉取 `1m` 分时 K 线确认；
3. 合规与本地辅助边界：所有买点、做 T、封单衰减与止损提示均为本地研究与风控辅助决策，绝不接入任何实盘自动交易通道。
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.symbol import MarketBoard, calc_limit_prices, normalize_symbol, normalize_theme_name
from app.engines.macro_timing import MacroTimingEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import ShortTermEngine
from app.engines.technical import TechnicalEngine
from app.engines.trade_advisor import classify_theme_lifecycle
from app.engines.universe import MarketUniverseEngine, StockMicroMetrics, compute_adaptive_vwap
from app.providers.base import QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    CorporateAnnouncement,
    IntradaySignalLog,
    LimitUpDailyRecord,
    PortfolioPosition,
    WatchlistItem,
)

IntradayRegimeMode = Literal["OFFENSIVE", "STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE"]

ALL_INTRADAY_STRATEGIES: tuple[str, ...] = (
    "strat_01_leader_arb",
    "strat_02_weak_to_strong",
    "strat_03_vwap_pullback",
    "strat_04_first_yin_rebound",
    "strat_05_tail_t1",
    "strat_06_seal_quality",
    "strat_07_holding_t0",
)

DIVERGENCE_ALLOWED_STRATEGIES: tuple[str, ...] = (
    "strat_01_leader_arb",
    "strat_03_vwap_pullback",
    "strat_05_tail_t1",
    "strat_07_holding_t0",
)

DEFENSIVE_ALLOWED_STRATEGIES: tuple[str, ...] = ("strat_07_holding_t0",)

STRATEGY_META: dict[str, dict[str, str]] = {
    "strat_01_leader_arb": {
        "name": "主线一字联动套利",
        "window": "09:25–11:30 · 13:00–14:15",
        "summary": "前排龙头锁死时，自动分层切入同主线换手卡位、20cm 双创弹性与百亿容量中军",
    },
    "strat_02_weak_to_strong": {
        "name": "早盘真·弱转强确认",
        "window": "09:25–09:50",
        "summary": "严格核验昨日炸板/烂板/首阴分歧基因 + 09:25 真实竞价放量 + 开盘承接不破低",
    },
    "strat_03_vwap_pullback": {
        "name": "分时 VWAP 首踩低吸",
        "window": "09:50–14:00",
        "summary": "上升趋势高 RPS 股早盘确立强势后，首次缩量回踩分时黄线（VWAP）企稳拐头",
    },
    "strat_04_first_yin_rebound": {
        "name": "人气股首阴反包点火",
        "window": "09:35–14:20",
        "summary": "近6日连板/20cm 人气股昨日健康首阴洗盘，今日放量点火同步穿越 VWAP 与昨阴半分位",
    },
    "strat_05_tail_t1": {
        "name": "尾盘 14:30 T+1 先手",
        "window": "14:25–14:55",
        "summary": "全天 80% 时长站稳 VWAP 且防尾盘偷袭（5m 涨速 ≤ 2.5%），压缩 T+1 隔夜风险",
    },
    "strat_06_seal_quality": {
        "name": "打板封单与防炸雷达",
        "window": "09:30–14:55",
        "summary": "量化封成比/封流比/梯队共振并一票否决严重异动红线，实时监测封单骤减防炸板",
    },
    "strat_07_holding_t0": {
        "name": "本地持仓做 T 降本",
        "window": "09:35–14:45",
        "summary": "针对本地模拟持仓监测 VWAP 脉冲过冲倒 T 高抛与急杀支撑正 T 低吸（实扣摩擦成本）",
    },
}


def _circ_mv_yi(q: QuoteSnapshot) -> float:
    raw = float(q.circ_mv or 0.0)
    if raw <= 0:
        return 0.0
    return raw / 1e8 if raw > 1e7 else raw


def _total_mv_yi(q: QuoteSnapshot) -> float:
    raw = float(q.total_mv or 0.0)
    if raw <= 0:
        return _circ_mv_yi(q)
    return raw / 1e8 if raw > 1e7 else raw


class IntradayRegimeGate:
    """盘中大盘环境红绿灯总闸门（GATE-01）：基于五维实时盘面指标输出策略许可与总仓位上限。"""

    def __init__(self) -> None:
        self._morning_basis_baseline: dict[tuple[str, str], float] = {}

    def evaluate(
        self,
        *,
        sentiment_score: float,
        broken_board_rate: float,
        limit_down_count: int,
        up_ratio: float,
        median_pct: float,
        yellow_white_diff: float,
        im_basis_annualized_pct: float | None,
        if_basis_annualized_pct: float | None = None,
        volume_vs_ma5_pct: float = 0.0,
        option_oi_pcr: float | None = None,
        option_net_gex_yi: float | None = None,
        cffex_im_net_chg: float | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """根据五维客观实时指标计算总闸门得分 (0~100) 与三档许可状态机（GATE-01）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        td_str = dt.date().isoformat()
        session_val = trading_calendar.get_session(dt).value

        # 1. 短线情绪得分（权重 30%）
        s_sent = max(0.0, min(100.0, float(sentiment_score)))

        # 2. 实时炸板率惩罚（权重 25%：<22% 加分，25%~35% 中性，>38% 重度扣分）
        br = max(0.0, float(broken_board_rate))
        if br <= 15.0:
            s_broken = 100.0
        elif br <= 22.0:
            s_broken = 85.0 + (22.0 - br) / 7.0 * 15.0
        elif br <= 35.0:
            s_broken = 45.0 + (35.0 - br) / 13.0 * 40.0
        elif br <= 48.0:
            s_broken = 10.0 + (48.0 - br) / 13.0 * 35.0
        else:
            s_broken = max(0.0, 10.0 - (br - 48.0) * 0.5)

        # 3. 赚钱效应广度：上涨家数占比 + 全市场涨跌幅中位数（权重 20%）
        med_score = max(0.0, min(100.0, 50.0 + float(median_pct) * 18.0))
        s_breadth = max(0.0, min(100.0, float(up_ratio) * 0.65 + med_score * 0.35))

        # 4. 期指盘中基差风向：IM / IF 年化贴水水平与较早盘急扩惩罚（权重 15%）
        im_shift = 0.0
        if im_basis_annualized_pct is not None:
            b_key = (td_str, "IM0")
            if b_key not in self._morning_basis_baseline:
                self._morning_basis_baseline[b_key] = float(im_basis_annualized_pct)
            im_shift = float(im_basis_annualized_pct) - self._morning_basis_baseline[b_key]
            base_im = max(0.0, min(100.0, 68.0 + float(im_basis_annualized_pct) * 2.2))
            if if_basis_annualized_pct is not None:
                base_if = max(0.0, min(100.0, 68.0 + float(if_basis_annualized_pct) * 2.5))
                s_basis = base_im * 0.65 + base_if * 0.35
            else:
                s_basis = base_im
            if im_shift <= -4.0:
                s_basis = max(0.0, s_basis - min(25.0, abs(im_shift) * 3.0))
        else:
            s_basis = 55.0

        # 5. 动态量能预期比 vs 近5日均量（权重 10%）
        s_vol = max(0.0, min(100.0, 55.0 + float(volume_vs_ma5_pct) * 1.1))

        # 6. V4 衍生品微调项（期权 Net GEX / 持仓 PCR + 中金所 IM 机构净变，上限 ±6 分，温和防踩踏）
        deriv_adj = 0.0
        deriv_notes: list[str] = []
        if option_net_gex_yi is not None:
            if option_net_gex_yi <= -0.8:
                deriv_adj -= 3.0
                deriv_notes.append(f"期权负Gamma ({option_net_gex_yi:+.2f}亿)：日内波动易放大，忌盲目左侧重仓抄底")
            elif option_net_gex_yi >= 0.8:
                deriv_notes.append(f"期权正Gamma ({option_net_gex_yi:+.2f}亿)：做市商高抛低吸有助于收敛振幅")
        if cffex_im_net_chg is not None:
            if cffex_im_net_chg <= -3000.0:
                deriv_adj -= 3.0
                deriv_notes.append(f"中金所IM机构单日净增空 {cffex_im_net_chg:.0f}手：中小盘对冲压力偏大")
            elif cffex_im_net_chg >= 3000.0:
                deriv_adj += 2.5
                deriv_notes.append(f"中金所IM机构单日净加多/平空 +{cffex_im_net_chg:.0f}手：中小盘风偏改善")
        if option_oi_pcr is not None and option_oi_pcr >= 95.0:
            deriv_notes.append(f"股票期权持仓PCR {option_oi_pcr:.1f}% 偏高：恐慌接近极值，警惕情绪反抽")

        gate_score = round(
            max(
                0.0,
                min(
                    100.0,
                    s_sent * 0.30
                    + s_broken * 0.25
                    + s_breadth * 0.20
                    + s_basis * 0.15
                    + s_vol * 0.10
                    + deriv_adj,
                ),
            ),
            1,
        )

        mode: IntradayRegimeMode
        if gate_score < 38.0 or int(limit_down_count) >= 20 or br >= 45.0:
            mode = "DEFENSIVE_FREEZE"
            position_cap_pct = 15 if int(limit_down_count) < 35 else 0
            allowed = list(DEFENSIVE_ALLOWED_STRATEGIES)
            action_headline = (
                f"退潮防守局（总闸门 {gate_score:.1f} 分 · 炸板率 {br:.1f}% · 跌停 {int(limit_down_count)} 家）："
                "自动禁用全部开新仓策略，仅保留持仓倒 T 减仓与破位防守预警，建议空仓或极轻仓观望。"
            )
        elif gate_score >= 62.0 and br < 28.0:
            mode = "OFFENSIVE"
            position_cap_pct = 80
            allowed = list(ALL_INTRADAY_STRATEGIES)
            action_headline = (
                f"主升进攻局（总闸门 {gate_score:.1f} 分 · 炸板率 {br:.1f}% · 涨家占比 {up_ratio:.1f}%）："
                "开放全部 7 套盘中策略，围绕主线核心进攻，单笔建议仓位上限 20%~25%。"
            )
        else:
            mode = "STRUCTURAL_DIVERGENCE"
            position_cap_pct = 50
            allowed = list(DIVERGENCE_ALLOWED_STRATEGIES)
            action_headline = (
                f"结构分歧局（总闸门 {gate_score:.1f} 分 · 炸板率 {br:.1f}%）："
                "屏蔽普通后排追涨并警示打板风险，主推主线 20cm/中军套利、分时 VWAP 首踩低吸、14:30 尾盘先手与持仓做 T（总仓位 ≤ 50%）。"
            )

        return {
            "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "session": session_val,
            "mode": mode,
            "gate_score": gate_score,
            "broken_board_rate": round(br, 1),
            "up_ratio": round(float(up_ratio), 1),
            "median_pct": round(float(median_pct), 2),
            "yellow_white_diff": round(float(yellow_white_diff), 2),
            "im_basis_annualized_pct": (
                round(float(im_basis_annualized_pct), 2)
                if im_basis_annualized_pct is not None
                else None
            ),
            "im_basis_intraday_shift": round(im_shift, 2),
            "volume_vs_ma5_pct": round(float(volume_vs_ma5_pct), 2),
            "position_cap_pct": position_cap_pct,
            "allowed_strategies": allowed,
            "action_headline": action_headline,
            "factors": {
                "sentiment_score": round(s_sent, 1),
                "broken_score": round(s_broken, 1),
                "breadth_score": round(s_breadth, 1),
                "basis_score": round(s_basis, 1),
                "volume_score": round(s_vol, 1),
                "derivatives_adj": round(deriv_adj, 1),
            },
            "derivatives_context": {
                "option_oi_pcr": option_oi_pcr,
                "option_net_gex_yi": option_net_gex_yi,
                "cffex_im_net_chg": cffex_im_net_chg,
                "notes": deriv_notes,
            },
        }


class IntradayStrategyEngine:
    """盘中红绿灯总闸门与七大 A 股 T+1 实时实战策略引擎（STRAT-01 ~ STRAT-07）。"""

    def __init__(
        self,
        router: DataRouter,
        lake: MarketDataLake,
        db: DatabaseManager,
        cache: MemoryTTLCache,
        universe_engine: MarketUniverseEngine,
        short_term_engine: ShortTermEngine,
        macro_engine: MacroTimingEngine,
        risk_engine: RiskRadarEngine,
        options_engine: Any | None = None,
    ) -> None:
        self._router = router
        self._lake = lake
        self._db = db
        self._cache = cache
        self._universe = universe_engine
        self._short_term = short_term_engine
        self._macro = macro_engine
        self._risk = risk_engine
        self._options = options_engine
        self._fusion: Any | None = None
        self.gate = IntradayRegimeGate()
        # 当日首次触发时间戳与首次触发价全天锁定缓存：(trade_date, strategy_id, symbol) -> (HH:MM:SS, epoch_ts)
        self._signal_first_ts: dict[tuple[str, str, str], tuple[str, float]] = {}
        self._signal_first_price: dict[tuple[str, str, str], float] = {}
        self._hydrated_trigger_dates: set[str] = set()
        self._overview_lock = asyncio.Lock()

    def _pin_triggered_at(
        self, td_str: str, strategy_id: str, symbol: str, dt: datetime
    ) -> str:
        """全天锁定单标的同策略当日首次触发时间戳，杜绝轮询漂移；非交易日或收盘后绝不生成伪实时时间戳（UX-04）。"""
        key = (td_str, strategy_id, symbol)
        now_ts = dt.timestamp()
        prev = self._signal_first_ts.get(key)
        if prev is not None:
            return prev[0]
        if not trading_calendar.is_trading_day(dt.date()) or dt.time() > time(15, 0):
            ts_str = "15:00:00"
        elif dt.time() < time(9, 15):
            ts_str = "09:25:00"
        else:
            ts_str = dt.strftime("%H:%M:%S")
        self._signal_first_ts[key] = (ts_str, now_ts)
        return ts_str

    async def _hydrate_today_triggers(self, td_str: str) -> None:
        """从 SQLite 恢复当日已持久化的首次触发时间与触发价，确保进程重启后首触价与触发后涨幅依然精确。"""
        hydrated_set = getattr(self, "_hydrated_trigger_dates", None)
        if hydrated_set is None:
            self._hydrated_trigger_dates = set()
            hydrated_set = self._hydrated_trigger_dates
        if td_str in hydrated_set:
            return
        self._signal_first_ts = {
            k: v for k, v in self._signal_first_ts.items() if k[0] == td_str
        }
        first_px_map = getattr(self, "_signal_first_price", None)
        if first_px_map is None:
            self._signal_first_price = {}
            first_px_map = self._signal_first_price
        else:
            self._signal_first_price = {
                k: v for k, v in first_px_map.items() if k[0] == td_str
            }
            first_px_map = self._signal_first_price

        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(IntradaySignalLog).where(IntradaySignalLog.trade_date == td_str)
                )
            ).scalars().all()
        for r in rows:
            k = (td_str, r.strategy_id, r.symbol)
            if k not in self._signal_first_ts and r.triggered_at:
                self._signal_first_ts[k] = (r.triggered_at, 0.0)
            if k not in first_px_map and r.trigger_price and r.trigger_price > 0:
                first_px_map[k] = float(r.trigger_price)
        hydrated_set.add(td_str)

    async def _load_red_risk_symbols(self) -> set[str]:
        """从本地公告排雷表极速读取近 30 日红灯标的集合（零额外外部 HTTP）。"""
        cutoff = (date.today() - timedelta(days=30)).isoformat()
        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(CorporateAnnouncement.symbol).where(
                        CorporateAnnouncement.risk_level == "red",
                        CorporateAnnouncement.publish_date >= cutoff,
                    )
                )
            ).scalars().all()
        return {str(s) for s in rows}

    async def _load_held_and_watched_symbols(self) -> tuple[set[str], set[str], list[PortfolioPosition]]:
        async with self._db.session() as sess:
            pf_rows = (
                await sess.execute(
                    select(PortfolioPosition).where(PortfolioPosition.shares > 0)
                )
            ).scalars().all()
            wl_rows = (await sess.execute(select(WatchlistItem.symbol))).scalars().all()
        return {p.symbol for p in pf_rows}, {str(s) for s in wl_rows}, list(pf_rows)

    async def _load_recent_limit_history(
        self, eff_td: date
    ) -> tuple[dict[str, dict[str, Any]], set[str], dict[str, int]]:
        """读取昨日涨停池与过去 6 个交易日连板/20cm 高辨识度标的池。"""
        eff_str = eff_td.isoformat()
        prev_lu_map: dict[str, dict[str, Any]] = {}
        recent_6d_high_recog: dict[str, int] = {}
        prev_broken: set[str] = set()

        async with self._db.session() as sess:
            dts = (
                await sess.execute(
                    select(LimitUpDailyRecord.trade_date)
                    .where(LimitUpDailyRecord.trade_date < eff_str)
                    .distinct()
                    .order_by(LimitUpDailyRecord.trade_date.desc())
                    .limit(6)
                )
            ).scalars().all()
            if not dts:
                return prev_lu_map, prev_broken, recent_6d_high_recog

            prev_dt = dts[0]
            rows = (
                await sess.execute(
                    select(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date.in_(list(dts)))
                )
            ).scalars().all()

        for r in rows:
            if r.trade_date == prev_dt:
                if r.pool_type == "limit_up":
                    prev_lu_map[r.symbol] = {
                        "symbol": r.symbol,
                        "name": r.name,
                        "theme": r.theme,
                        "continuous_boards": int(r.continuous_boards or 1),
                        "amount": float(r.amount or 0.0),
                    }
                elif r.pool_type == "broken":
                    prev_broken.add(r.symbol)
            if r.pool_type == "limit_up":
                board = normalize_symbol(r.symbol).board
                is_20cm = board in (MarketBoard.CHINEXT, MarketBoard.STAR)
                if int(r.continuous_boards or 1) >= 2 or is_20cm:
                    recent_6d_high_recog[r.symbol] = max(
                        recent_6d_high_recog.get(r.symbol, 0), int(r.continuous_boards or 1)
                    )
        return prev_lu_map, prev_broken, recent_6d_high_recog

    def _compute_daily_metrics_batch(
        self, symbols: list[str], eff_td: date
    ) -> dict[str, dict[str, Any]]:
        """单次 DuckDB 批量拉取候选标的近 65 日前复权日线，计算 MA/RPS20/回撤/昨阴半分位/ATR14。"""
        if not symbols:
            return {}
        bars_map = self._lake.get_daily_bars_batch(list(dict.fromkeys(symbols)), limit_per_symbol=65)
        eff_iso = eff_td.isoformat()
        out: dict[str, dict[str, Any]] = {}
        ret20_list: list[tuple[str, float]] = []

        for sym, df in bars_map.items():
            if df.is_empty() or len(df) < 2:
                continue
            rows = [r for r in df.to_dicts() if str(r["trade_date"])[:10] < eff_iso]
            if len(rows) < 2:
                rows = df.to_dicts()
            closes = [float(r["close"]) for r in rows]
            highs = [float(r["high"]) for r in rows]
            lows = [float(r["low"]) for r in rows]
            amts = [float(r.get("amount") or 0.0) for r in rows]
            n = len(closes)

            def _ma(k: int, arr: list[float] = closes) -> float:
                seg = arr[-k:] if len(arr) >= k else arr
                return sum(seg) / max(1, len(seg))

            c_prev = closes[-1]
            ma5 = _ma(5)
            ma10 = _ma(10)
            ma20 = _ma(20)
            ret20 = ((c_prev / closes[-20] - 1.0) * 100.0) if n >= 20 and closes[-20] > 0 else (
                (c_prev / closes[0] - 1.0) * 100.0 if closes[0] > 0 else 0.0
            )
            hi60 = max(highs[-60:]) if highs else c_prev
            dd60 = ((c_prev - hi60) / hi60 * 100.0) if hi60 > 0 else 0.0
            hi15_close = max(closes[-15:]) if closes else c_prev
            hi20 = max(highs[-20:]) if highs else c_prev
            avg_amt_5d = sum(amts[-5:]) / max(1, len(amts[-5:]))

            c_arr = np.asarray(closes, dtype=np.float64)
            h_arr = np.asarray(highs, dtype=np.float64)
            l_arr = np.asarray(lows, dtype=np.float64)
            std20 = float(np.std(c_arr[-20:])) if n >= 20 else float(np.std(c_arr))
            boll_upper = ma20 + 2.0 * std20
            atr_arr = TechnicalEngine._calc_atr(h_arr, l_arr, c_arr, min(14, max(2, n - 1)))
            atr14 = float(atr_arr[-1]) if len(atr_arr) > 0 and not math.isnan(float(atr_arr[-1])) else c_prev * 0.025

            y_bar = rows[-1]
            y_open = float(y_bar.get("open") or c_prev)
            y_close = c_prev
            y_pct = float(y_bar.get("pct_chg") or 0.0)
            if y_pct == 0.0 and n >= 2 and closes[-2] > 0:
                y_pct = round((y_close / closes[-2] - 1.0) * 100.0, 2)
            y_turn = float(y_bar.get("turnover_rate") or 0.0)

            out[sym] = {
                "close_prev": c_prev,
                "ma5": ma5,
                "ma10": ma10,
                "ma20": ma20,
                "ret_20d": round(ret20, 2),
                "rps20": 50.0,
                "drawdown_60d": round(dd60, 2),
                "high_15d_close": hi15_close,
                "high_20d": hi20,
                "boll_upper": boll_upper,
                "atr14": atr14,
                "avg_amt_5d": avg_amt_5d,
                "y_open": y_open,
                "y_close": y_close,
                "y_mid": (y_open + y_close) / 2.0,
                "y_pct_chg": y_pct,
                "y_turnover": y_turn,
            }
            ret20_list.append((sym, ret20))

        # 横截面欧奈尔 RPS20 百分位
        if ret20_list:
            ret20_list.sort(key=lambda x: x[1])
            total_n = len(ret20_list)
            for idx, (sym, _) in enumerate(ret20_list):
                out[sym]["rps20"] = round((idx + 1) / total_n * 100.0, 1) if total_n > 1 else 80.0
        return out

    async def _load_derivatives_pulse_safe(self) -> dict[str, Any]:
        if self._options is None:
            return {}
        try:
            return await asyncio.wait_for(
                self._options.get_intraday_derivatives_pulse(), timeout=0.8
            )
        except Exception:  # noqa: BLE001
            return {}

    async def _apply_four_layer_overlay_safe(
        self, base_gate: dict[str, Any], *, now: datetime | None = None
    ) -> dict[str, Any]:
        """在现有国内 GATE-01 之上透明叠加全球宏观尾部风险与事件护栏（超时/缺省自动零损耗退回）。"""
        if self._fusion is None:
            return base_gate
        try:
            gm, ev_guard = await asyncio.gather(
                self._fusion.get_global_macro_snapshot_fast(),
                self._fusion.get_event_risk_guard(now=now),
            )
            return self._fusion.compute_four_layer_gate_overlay(
                base_gate=base_gate,
                global_macro=gm,
                event_guard=ev_guard,
            )
        except Exception:  # noqa: BLE001
            return base_gate

    async def evaluate_live_gate(self, now: datetime | None = None) -> dict[str, Any]:
        """聚合全市场广度、情绪炸板、动态量能、期指基差、衍生品与全球宏观事件护栏计算四层总闸门。"""
        sent_pack = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
        dist = await self._universe.get_market_breadth_distribution(exclude_st=True)
        anom = await self._short_term.get_anomaly_and_capital_flow(now=now)
        macro = await self._macro.get_macro_overview()
        deriv = await self._load_derivatives_pulse_safe()
        base_gate = self._evaluate_gate_from_inputs(sent_pack, dist, anom, macro, deriv=deriv, now=now)
        return await self._apply_four_layer_overlay_safe(base_gate, now=now)

    def _evaluate_gate_from_inputs(
        self,
        sent_pack: dict[str, Any],
        dist: dict[str, Any],
        anom: dict[str, Any],
        macro: dict[str, Any],
        deriv: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        s_obj = sent_pack.get("sentiment") or {}
        liq = anom.get("liquidity_overview") or {}
        d_obj = deriv or {}
        im_row = next(
            (r for r in (macro.get("futures_basis") or []) if r.get("contract") == "IM0"),
            None,
        )
        if_row = next(
            (r for r in (macro.get("futures_basis") or []) if r.get("contract") == "IF0"),
            None,
        )
        breadth_value = dist.get("up_ratio")
        if breadth_value is None:
            breadth_value = s_obj.get("up_ratio")
        sentiment = s_obj.get("score")
        has_market_inputs = all(
            val is not None
            for val in (sentiment, breadth_value, s_obj.get("broken_board_rate"), s_obj.get("limit_down_count"))
        ) and dist.get("sample_count") != 0
        result = self.gate.evaluate(
            sentiment_score=float(sentiment) if sentiment is not None else 0.0,
            broken_board_rate=float(s_obj.get("broken_board_rate") or 0.0),
            limit_down_count=int(s_obj.get("limit_down_count") or 0),
            up_ratio=float(breadth_value) if breadth_value is not None else 0.0,
            median_pct=float(dist.get("median_pct") or 0.0),
            yellow_white_diff=float(dist.get("scissors_diff") or 0.0),
            im_basis_annualized_pct=(
                float(im_row["annualized_basis_pct"]) if im_row is not None else None
            ),
            if_basis_annualized_pct=(
                float(if_row["annualized_basis_pct"]) if if_row is not None else None
            ),
            volume_vs_ma5_pct=float(liq.get("vs_baseline_pct") or 0.0),
            option_oi_pcr=d_obj.get("oi_pcr"),
            option_net_gex_yi=d_obj.get("net_gex_yi"),
            cffex_im_net_chg=d_obj.get("cffex_im_net_chg"),
            now=now,
        )
        result["market_inputs_available"] = has_market_inputs
        if not has_market_inputs:
            result.update(
                mode="DEFENSIVE_FREEZE",
                position_cap_pct=0,
                allowed_strategies=list(DEFENSIVE_ALLOWED_STRATEGIES),
                action_headline="缺少有效市场情绪/宽度样本，暂无法判断市场阶段，暂停开新仓信号。",
            )
        return result

    def _build_signal(
        self,
        *,
        td_str: str,
        dt: datetime,
        strategy_id: str,
        sub_tag: str,
        q: QuoteSnapshot,
        micro: StockMicroMetrics,
        theme: str,
        confidence_score: float,
        entry_zone: str,
        stop_loss_price: float | None,
        stop_rule: str,
        reasons: list[str],
        linked_leader: str | None = None,
        risk_level: Literal["green", "yellow"] = "green",
    ) -> dict[str, Any]:
        """构造严格对齐 Section 6.2 TypeScript IntradayStrategySignal 契约的信号字典。"""
        triggered_at = self._pin_triggered_at(td_str, strategy_id, q.symbol, dt)
        first_px_map = getattr(self, "_signal_first_price", None)
        if first_px_map is None:
            self._signal_first_price = {}
            first_px_map = self._signal_first_price
        cur_px = round(q.price, 3)
        trig_px = first_px_map.setdefault((td_str, strategy_id, q.symbol), cur_px)
        is_live_now = trading_calendar.is_trading_day(dt.date()) and time(9, 25) <= dt.time() <= time(15, 0)
        post_pnl = (
            round((cur_px - trig_px) / trig_px * 100.0, 2)
            if is_live_now and trig_px > 0 and cur_px > 0
            else None
        )
        return {
            "signal_id": f"{td_str}:{strategy_id}:{q.symbol}",
            "strategy_id": strategy_id,
            "strategy_name": STRATEGY_META[strategy_id]["name"],
            "sub_tag": sub_tag,
            "triggered_at": triggered_at,
            "symbol": q.symbol,
            "name": q.name,
            "theme": theme,
            "price": cur_px,
            "trigger_price": trig_px if is_live_now else None,
            "post_trigger_pnl_pct": post_pnl,
            "pct_chg": round(q.pct_chg, 2),
            "vwap": round(micro.vwap, 3),
            "dist_vwap_pct": round(micro.dist_vwap_pct, 2),
            "ret_3m": round(micro.ret_3m, 2),
            "vol_burst_3m": round(micro.vol_burst_3m, 2),
            "turnover_rate": round(float(q.turnover_rate or 0.0), 2),
            "amount_yi": round(q.amount / 1e8, 2),
            "confidence_score": round(max(10.0, min(99.0, confidence_score)), 1),
            "linked_leader": linked_leader,
            "entry_zone": entry_zone,
            "stop_loss_price": round(stop_loss_price, 3) if stop_loss_price is not None else None,
            "stop_rule": stop_rule,
            "risk_level": risk_level,
            "reasons": reasons,
        }

    # =========================================================================
    # 主入口：GET /api/v1/intraday/overview（聚合总闸门 + 7 策略 + 题材五维矩阵 + 雷达）
    # =========================================================================
    async def get_overview(
        self,
        *,
        strategy_id: str | None = None,
        exclude_st: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """实时计算盘中红绿灯总闸门、七大策略命中池、主线五维共振矩阵与封单/持仓风控雷达。"""
        # 仅在不传固定测试时间 now 时启用短 TTL 单飞热缓存（盘中 12s / 休市 60s），显著提速首屏与剔除ST切换
        cache_key = f"intraday:overview:v2:{strategy_id or 'ALL'}:{int(exclude_st)}"
        if now is None:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                return cached
            async with self._overview_lock:
                cached = await self._cache.get(cache_key)
                if cached is not None:
                    return cached
                res = await self._compute_overview_unlocked(
                    strategy_id=strategy_id, exclude_st=exclude_st, now=None
                )
                ttl = 12.0 if trading_calendar.is_market_live() else 60.0
                await self._cache.set(cache_key, res, ttl_seconds=ttl)
                return res
        return await self._compute_overview_unlocked(
            strategy_id=strategy_id, exclude_st=exclude_st, now=now
        )

    async def _compute_overview_unlocked(
        self,
        *,
        strategy_id: str | None = None,
        exclude_st: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        eff_td = trading_calendar.effective_data_trading_day(dt)
        td_str = eff_td.isoformat()
        await self._hydrate_today_triggers(td_str)

        # 1. 并发拉取全市场共享底座（均命中 SWR 热缓存，期指基差走 150ms 极速通道避免被 5 年国债序列阻塞）
        macro_basis_coro = (
            self._macro.get_futures_basis_fast()
            if hasattr(self._macro, "get_futures_basis_fast")
            and not getattr(self._macro.get_macro_overview, "__name__", "").startswith("_mock")
            else self._macro.get_macro_overview()
        )
        (quotes, quote_src), (_, ind_map), sent_pack, dist, anom, macro, auction_data = (
            await asyncio.gather(
                self._universe.get_market_snapshot(),
                self._universe.get_name_and_industry_maps(),
                self._short_term.get_sentiment_and_ladder(exclude_st=exclude_st),
                self._universe.get_market_breadth_distribution(exclude_st=exclude_st),
                self._short_term.get_anomaly_and_capital_flow(now=dt),
                macro_basis_coro,
                self._short_term.get_auction_analysis(now=dt),
            )
        )
        if quotes and self._universe.ring_buffer_depth == 0:
            self._universe.push_snapshot_frame(quotes, frame_ts=dt.timestamp(), wall_dt=dt)

        micro_map = self._universe.get_microstructure_map()
        quote_map = {q.symbol: q for q in quotes}
        red_syms, (held_syms, watched_syms, pf_positions), (prev_lu_map, prev_broken_set, recent_6d_high) = (
            await asyncio.gather(
                self._load_red_risk_symbols(),
                self._load_held_and_watched_symbols(),
                self._load_recent_limit_history(eff_td),
            )
        )

        # 加载细粒度概念映射（OPT-23 落库后自动生效，否则无缝回退 Security.industry / 涨停题材）
        concept_map = await self._load_symbol_concepts_map()

        # 2. GATE-01 大盘红绿灯总闸门（V4 融入本地期权与中金所衍生品脉搏 + P1 四层全球宏观与事件护栏联动）
        deriv_pulse = await self._load_derivatives_pulse_safe()
        gate_status = self._evaluate_gate_from_inputs(
            sent_pack, dist, anom, macro, deriv=deriv_pulse, now=dt
        )
        gate_status = await self._apply_four_layer_overlay_safe(gate_status, now=dt)

        # 通用前置排雷过滤（适用于 STRAT-01 ~ STRAT-06）：剔除 ST、停牌、面值 <1.5 元与公告红灯
        eligible_quotes: dict[str, QuoteSnapshot] = {}
        for q in quotes:
            if exclude_st and "ST" in q.name.upper():
                continue
            if q.price <= 0 or q.prev_close <= 0:
                continue
            if q.volume <= 0 and q.amount <= 0:
                continue
            if q.symbol in red_syms:
                continue
            if q.price < 1.50 and normalize_symbol(q.symbol).board != MarketBoard.ETF:
                continue
            eligible_quotes[q.symbol] = q

        pools_node = sent_pack.get("pools") or {}
        limit_up_pool: list[dict[str, Any]] = pools_node.get("limit_up") or []
        broken_pool: list[dict[str, Any]] = pools_node.get("broken") or []
        limit_down_pool: list[dict[str, Any]] = pools_node.get("limit_down") or []
        reg_by_sym: dict[str, dict[str, Any]] = {
            r["symbol"]: r for r in (sent_pack.get("regulatory_watch") or [])
        }
        sector_flow_map: dict[str, float] = {
            normalize_theme_name(str(s.get("theme") or "")): float(s.get("main_net_inflow") or 0.0)
            for s in (anom.get("sector_flows") or [])
        }

        # 统一批量准备高频候选日线上下文（单次 DuckDB 窗口查询，绝不循环逐票拉外网）
        pre_cand_syms: set[str] = set(prev_lu_map.keys()) | set(recent_6d_high.keys()) | held_syms
        for q in eligible_quotes.values():
            m = micro_map.get(q.symbol)
            if m is None:
                continue
            if (
                q.amount >= 80_000_000
                or m.above_vwap_ratio >= 0.70
                or q.pct_chg >= 2.0
                or m.is_at_limit_up
            ):
                pre_cand_syms.add(q.symbol)
        # 限制单批最多 1200 只高活跃标的以保持毫秒级计算
        if len(pre_cand_syms) > 1200:
            ranked_syms = sorted(
                pre_cand_syms,
                key=lambda s: quote_map[s].amount if s in quote_map else 0.0,
                reverse=True,
            )[:1200]
            pre_cand_syms = set(ranked_syms)

        daily_ctx = self._compute_daily_metrics_batch(list(pre_cand_syms), eff_td)

        # 3. 执行七大盘中实时策略矩阵（STRAT-01 ~ STRAT-07）
        theme_matrix, locked_themes = self._build_theme_battle_matrix(
            limit_up_pool=limit_up_pool,
            broken_pool=broken_pool,
            limit_down_pool=limit_down_pool,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            concept_map=concept_map,
            daily_ctx=daily_ctx,
            sector_flow_map=sector_flow_map,
            dt=dt,
        )

        s1_signals = self._run_strat_01_leader_arb(
            td_str=td_str,
            dt=dt,
            locked_themes=locked_themes,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            concept_map=concept_map,
            prev_lu_map=prev_lu_map,
            daily_ctx=daily_ctx,
        )
        s2_signals = await self._run_strat_02_weak_to_strong(
            td_str=td_str,
            dt=dt,
            auction_data=auction_data,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            reg_by_sym=reg_by_sym,
        )
        s3_signals = await self._run_strat_03_vwap_pullback(
            td_str=td_str,
            dt=dt,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            daily_ctx=daily_ctx,
        )
        s4_signals = self._run_strat_04_first_yin_rebound(
            td_str=td_str,
            dt=dt,
            recent_6d_high=recent_6d_high,
            prev_lu_map=prev_lu_map,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            daily_ctx=daily_ctx,
        )
        s5_signals, s5_window_active = self._run_strat_05_tail_t1(
            td_str=td_str,
            dt=dt,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            daily_ctx=daily_ctx,
            im_shift=float(gate_status.get("im_basis_intraday_shift") or 0.0),
        )
        s6_signals, seal_decay_alerts = self._run_strat_06_seal_quality(
            td_str=td_str,
            dt=dt,
            limit_up_pool=limit_up_pool,
            eligible_quotes=eligible_quotes,
            micro_map=micro_map,
            ind_map=ind_map,
            reg_by_sym=reg_by_sym,
            held_syms=held_syms,
            watched_syms=watched_syms,
        )
        s7_signals = await self._run_strat_07_holding_t0(
            td_str=td_str,
            dt=dt,
            positions=pf_positions,
            quote_map=quote_map,
            micro_map=micro_map,
            ind_map=ind_map,
            daily_ctx=daily_ctx,
            red_syms=red_syms,
            gate_mode=gate_status["mode"],
        )

        by_strategy: dict[str, list[dict[str, Any]]] = {
            "strat_01_leader_arb": s1_signals,
            "strat_02_weak_to_strong": s2_signals,
            "strat_03_vwap_pullback": s3_signals,
            "strat_04_first_yin_rebound": s4_signals,
            "strat_05_tail_t1": s5_signals,
            "strat_06_seal_quality": s6_signals,
            "strat_07_holding_t0": s7_signals,
        }

        # UX-04：严格隔离交易日生命周期，杜绝跨日混入旧触发信号或周末伪造实时触发时间
        session_val = str(gate_status.get("session") or "")
        is_pre_open = session_val in ("pre_market", "auction_cancel", "auction_locked")
        is_post_or_closed = session_val in ("post_market", "closed")
        replay_mode = False
        eod_review_only = False
        replay_trade_date = td_str
        replay_timeline: list[dict[str, Any]] = []
        allowed_set = set(gate_status["allowed_strategies"])

        if not is_post_or_closed:
            # Keep risk-only alerts, but don't return or record opening signals that are prohibited.
            for sid in ALL_INTRADAY_STRATEGIES:
                if sid not in allowed_set:
                    by_strategy[sid] = []

        if is_pre_open:
            for sid in ALL_INTRADAY_STRATEGIES:
                by_strategy[sid] = []
            s7_signals = []
            seal_decay_alerts = []
        elif not is_post_or_closed:
            live_to_log = [
                sig
                for sid in ALL_INTRADAY_STRATEGIES
                for sig in by_strategy[sid][:10]
            ]
            if live_to_log:
                try:
                    await self._persist_signal_logs(td_str, live_to_log)
                except Exception:  # noqa: BLE001
                    pass
        else:
            replay_timeline, replay_trade_date = await self._load_post_market_replay(
                td_str=td_str, quote_map=quote_map
            )
            if replay_timeline:
                replay_mode = True
                for sid in ALL_INTRADAY_STRATEGIES:
                    by_strategy[sid] = [r for r in replay_timeline if r["strategy_id"] == sid]
                s7_signals = by_strategy["strat_07_holding_t0"]
                seal_decay_alerts = []
            else:
                eod_review_only = True
                by_strategy["strat_02_weak_to_strong"] = []
                by_strategy["strat_06_seal_quality"] = []
                by_strategy["strat_07_holding_t0"] = []
                s7_signals = []
                seal_decay_alerts = []
                eod_label = f"{td_str[5:]} 收盘"
                for sid in (
                    "strat_01_leader_arb",
                    "strat_03_vwap_pullback",
                    "strat_04_first_yin_rebound",
                    "strat_05_tail_t1",
                ):
                    for sig in by_strategy[sid]:
                        sig["triggered_at"] = eod_label
                        sig["trigger_price"] = None
                        sig["post_trigger_pnl_pct"] = None

        tail_stats = await self.get_signal_history(strategy_id="strat_05_tail_t1", days=20)

        strategy_tabs: list[dict[str, Any]] = []
        for sid in ALL_INTRADAY_STRATEGIES:
            meta = STRATEGY_META[sid]
            sigs = by_strategy[sid]
            is_allowed = sid in allowed_set
            lock_reason = ""
            if not is_allowed:
                lock_reason = (
                    "退潮防守局已自动冻结开新仓策略"
                    if gate_status["mode"] == "DEFENSIVE_FREEZE"
                    else "结构分歧局高炸板率环境下已屏蔽高风险追高/硬打板策略"
                )
            elif sid == "strat_05_tail_t1" and not s5_window_active and not replay_mode:
                lock_reason = "尾盘先手策略仅在 14:25–14:55 激活实时买点"
            strategy_tabs.append(
                {
                    "strategy_id": sid,
                    "name": meta["name"],
                    "window": meta["window"],
                    "summary": meta["summary"],
                    "allowed": is_allowed,
                    "lock_reason": lock_reason,
                    "signal_count": len(sigs),
                }
            )

        # Tilt Circuit Breaker（OPT-26 预留并在 overview 直接返回，供前端盘中策略页与选股页复用）
        tilt_alert = await self._compute_tilt_circuit_breaker(
            gate_status=gate_status,
            positions=pf_positions,
            quote_map=quote_map,
        )

        selected_signals = (
            by_strategy.get(strategy_id, [])
            if strategy_id and strategy_id in by_strategy
            else [sig for sid in ALL_INTRADAY_STRATEGIES for sig in by_strategy[sid]]
        )

        return {
            "data_status": "live" if quotes else "unavailable",
            "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "trade_date": td_str,
            "source": quote_src,
            "ring_buffer_depth": self._universe.ring_buffer_depth,
            "replay_mode": replay_mode,
            "eod_review_only": eod_review_only,
            "replay_trade_date": replay_trade_date,
            "replay_timeline": replay_timeline,
            "gate": gate_status,
            "tilt_alert": tilt_alert,
            "strategy_tabs": strategy_tabs,
            "signals_by_strategy": by_strategy,
            "signals": selected_signals,
            "theme_matrix": theme_matrix[:8],
            "seal_decay_radar": [] if replay_mode else seal_decay_alerts[:15],
            "holding_t_signals": s7_signals,
            "tail_t1_stats": tail_stats["stats"],
            "tail_t1_window_active": s5_window_active,
        }

    async def _load_post_market_replay(
        self,
        *,
        td_str: str,
        quote_map: dict[str, QuoteSnapshot],
    ) -> tuple[list[dict[str, Any]], str]:
        """盘后/休市严格只读取当前有效交易日 (td_str) 当天真实触发信号，绝不跨日拉取旧信号造成涨幅失真（UX-04）。"""
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(IntradaySignalLog)
                    .where(IntradaySignalLog.trade_date == td_str)
                    .order_by(IntradaySignalLog.triggered_at.asc(), IntradaySignalLog.id.asc())
                )
            ).scalars().all()

        if not rows:
            return [], td_str

        lake_close_by_sym: dict[str, tuple[float, float]] = {}
        lake_ref = getattr(self, "_lake", None)
        if lake_ref is not None:
            try:
                syms = list({r.symbol for r in rows})
                bars_map = await lake_ref.run_async(
                    lambda: lake_ref.get_daily_bars_batch(syms, limit_per_symbol=5)
                )
                for sym, b_df in bars_map.items():
                    if b_df is None or b_df.is_empty():
                        continue
                    for b_row in b_df.to_dicts():
                        if str(b_row.get("trade_date") or "")[:10] == td_str:
                            lake_close_by_sym[sym] = (
                                float(b_row.get("close") or 0.0),
                                float(b_row.get("pct_chg") or 0.0),
                            )
                            break
            except Exception:  # noqa: BLE001
                pass

        timeline: list[dict[str, Any]] = []
        for r in rows:
            q = quote_map.get(r.symbol)
            trig_px = float(r.trigger_price or 0.0)
            lake_hit = lake_close_by_sym.get(r.symbol)
            if lake_hit and lake_hit[0] > 0:
                close_px = round(lake_hit[0], 3)
                close_pct = round(lake_hit[1], 2)
            else:
                close_px = round(float(q.price), 3) if (q and q.price > 0) else trig_px
                close_pct = round(float(q.pct_chg), 2) if q else 0.0
            post_pnl = (
                round((close_px - trig_px) / trig_px * 100.0, 2)
                if trig_px > 0 and close_px > 0
                else None
            )
            try:
                reasons = json.loads(r.reasons_json or "[]")
                if not isinstance(reasons, list):
                    reasons = []
            except Exception:  # noqa: BLE001
                reasons = []
            timeline.append(
                {
                    "signal_id": r.signal_id,
                    "strategy_id": r.strategy_id,
                    "strategy_name": r.strategy_name or STRATEGY_META.get(r.strategy_id, {}).get("name", r.strategy_id),
                    "sub_tag": r.sub_tag,
                    "triggered_at": r.triggered_at,
                    "symbol": r.symbol,
                    "name": r.name or (q.name if q else r.symbol),
                    "theme": r.theme,
                    "price": trig_px,
                    "trigger_price": trig_px,
                    "close_price": close_px,
                    "post_trigger_pnl_pct": post_pnl,
                    "pct_chg": close_pct,
                    "vwap": float(r.vwap or trig_px),
                    "dist_vwap_pct": float(r.dist_vwap_pct or 0.0),
                    "ret_3m": 0.0,
                    "vol_burst_3m": 0.0,
                    "turnover_rate": round(float(q.turnover_rate or 0.0), 2) if q else 0.0,
                    "amount_yi": round(float(q.amount or 0.0) / 1e8, 2) if q else 0.0,
                    "confidence_score": float(r.confidence_score or 0.0),
                    "linked_leader": None,
                    "entry_zone": r.entry_zone,
                    "stop_loss_price": r.stop_loss_price,
                    "stop_rule": r.stop_rule,
                    "risk_level": "green",
                    "reasons": reasons,
                }
            )
        return timeline, td_str

    # =========================================================================
    # 独立专用接口支持：持仓做 T / 封单防炸雷达 / 信号历史与 T+1 胜率验证
    # =========================================================================
    async def get_holding_t_signals(self, now: datetime | None = None) -> dict[str, Any]:
        """仅针对本地模拟持仓股计算正 T / 倒 T 降本辅助信号（STRAT-07）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        eff_td = trading_calendar.effective_data_trading_day(dt)
        td_str = eff_td.isoformat()
        held_syms, _, pf_positions = await self._load_held_and_watched_symbols()
        if not pf_positions:
            return {
                "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "positions_count": 0,
                "signals": [],
                "note": "本地模拟持仓账本暂无持仓标的，请先在首页或个股以损定仓面板录入持仓。",
            }

        quotes, _ = await self._router.fetch_spot_quotes(list(held_syms))
        quote_map = {q.symbol: q for q in quotes}
        micro_map = self._universe.get_microstructure_map()
        _, ind_map = await self._universe.get_name_and_industry_maps()
        daily_ctx = self._compute_daily_metrics_batch(list(held_syms), eff_td)
        red_syms = await self._load_red_risk_symbols()
        gate_status = await self.evaluate_live_gate(now=dt)

        signals = await self._run_strat_07_holding_t0(
            td_str=td_str,
            dt=dt,
            positions=pf_positions,
            quote_map=quote_map,
            micro_map=micro_map,
            ind_map=ind_map,
            daily_ctx=daily_ctx,
            red_syms=red_syms,
            gate_mode=gate_status["mode"],
        )
        return {
            "as_of": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "gate_mode": gate_status["mode"],
            "positions_count": len(pf_positions),
            "signals": signals,
        }

    async def get_seal_radar(
        self, only_watch_and_held: bool = False, now: datetime | None = None
    ) -> dict[str, Any]:
        """获取冲板封单质量优选榜与已涨停封单衰减防炸撤单雷达（STRAT-06）。"""
        ov = await self.get_overview(strategy_id="strat_06_seal_quality", exclude_st=True, now=now)
        held_syms, watched_syms, _ = await self._load_held_and_watched_symbols()
        focus_set = held_syms | watched_syms

        quality_list = ov["signals_by_strategy"]["strat_06_seal_quality"]
        decay_list = ov["seal_decay_radar"]
        if only_watch_and_held:
            quality_list = [x for x in quality_list if x["symbol"] in focus_set]
            decay_list = [x for x in decay_list if x["symbol"] in focus_set]

        return {
            "as_of": ov["as_of"],
            "gate_mode": ov["gate"]["mode"],
            "only_watch_and_held": only_watch_and_held,
            "quality_pool": quality_list,
            "decay_alerts": decay_list,
        }

    async def record_tail_t1_signals(self, now: datetime | None = None) -> dict[str, Any]:
        """每日 14:45 自动持久化尾盘 T+1 先手前 5 只命中信号并回填过往信号 T+1 兑现率（STRAT-05）。"""
        dt = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        if not trading_calendar.is_trading_day(dt.date()):
            return {"skipped": True, "reason": "非交易日"}

        await self.backfill_signal_realizations()
        ov = await self.get_overview(strategy_id="strat_05_tail_t1", exclude_st=True, now=dt)
        top5 = ov["signals_by_strategy"]["strat_05_tail_t1"][:5]
        saved = await self._persist_signal_logs(ov["trade_date"], top5)
        return {"trade_date": ov["trade_date"], "recorded": saved}

    async def _persist_signal_logs(self, trade_date_str: str, signals: list[dict[str, Any]]) -> int:
        if not signals:
            return 0
        count = 0
        async with self._db.session() as sess:
            for sig in signals:
                sid_key = sig["signal_id"]
                existing = await sess.scalar(
                    select(IntradaySignalLog).where(IntradaySignalLog.signal_id == sid_key)
                )
                if existing is None:
                    sess.add(
                        IntradaySignalLog(
                            signal_id=sid_key,
                            trade_date=trade_date_str,
                            strategy_id=sig["strategy_id"],
                            strategy_name=sig["strategy_name"],
                            sub_tag=sig["sub_tag"],
                            triggered_at=sig["triggered_at"],
                            symbol=sig["symbol"],
                            name=sig["name"],
                            theme=sig["theme"],
                            trigger_price=float(sig.get("trigger_price") or sig["price"]),
                            vwap=float(sig["vwap"]),
                            dist_vwap_pct=float(sig["dist_vwap_pct"]),
                            confidence_score=float(sig["confidence_score"]),
                            entry_zone=sig["entry_zone"],
                            stop_loss_price=sig.get("stop_loss_price"),
                            stop_rule=sig["stop_rule"],
                            reasons_json=json.dumps(sig.get("reasons") or [], ensure_ascii=False),
                            updated_at=datetime.now(UTC),
                        )
                    )
                    count += 1
        return count

    async def backfill_signal_realizations(self) -> int:
        """回填真实次一交易日已收盘的信号收益；缺少当日 K 线不得借用后续交易日。"""
        completed = trading_calendar.latest_completed_trading_day()
        async with self._db.session() as sess:
            pending = (
                await sess.execute(
                    select(IntradaySignalLog)
                    .where(
                        IntradaySignalLog.t1_calculation_version < 1,
                        IntradaySignalLog.trade_date < completed.isoformat(),
                    )
                )
            ).scalars().all()
            due: list[tuple[IntradaySignalLog, str]] = []
            sessions: list[tuple[str, str]] = []
            for row in pending:
                try:
                    session = date.fromisoformat(row.trade_date) + timedelta(days=1)
                except ValueError:
                    continue
                for _ in range(30):
                    if trading_calendar.is_trading_day(session):
                        break
                    session += timedelta(days=1)
                else:
                    continue
                if session > completed or row.trigger_price <= 0:
                    continue
                target = session.isoformat()
                due.append((row, target))
                sessions.extend(((row.symbol, row.trade_date), (row.symbol, target)))

            bars = await self._lake.run_async(self._lake.get_session_prices, sessions)
            updated = 0
            for row, target in due:
                signal_bar = bars.get((row.symbol, row.trade_date))
                next_bar = bars.get((row.symbol, target))
                if signal_bar is None or next_bar is None:
                    continue
                trigger_adj, next_adj = signal_bar[3], next_bar[3]
                if not trigger_adj or trigger_adj <= 0 or not next_adj or next_adj <= 0:
                    continue
                base = row.trigger_price * trigger_adj
                row.t1_open_ret_pct, row.t1_high_ret_pct, row.t1_close_ret_pct = (
                    round((px * next_adj / base - 1.0) * 100.0, 2) for px in next_bar[:3]
                )
                row.t1_calculation_version = 1
                row.updated_at = datetime.now(UTC)
                updated += 1
        return updated

    async def get_signal_history(
        self, strategy_id: str | None = None, days: int = 20
    ) -> dict[str, Any]:
        """查询盘中策略历史信号归档与 T+1 冲高/收盘胜率统计。"""
        await self.backfill_signal_realizations()
        cutoff = (date.today() - timedelta(days=max(days * 2, 14))).isoformat()
        async with self._db.session() as sess:
            stmt = (
                select(IntradaySignalLog)
                .where(IntradaySignalLog.trade_date >= cutoff)
                .order_by(desc(IntradaySignalLog.trade_date), desc(IntradaySignalLog.id))
                .limit(200)
            )
            if strategy_id:
                stmt = stmt.where(IntradaySignalLog.strategy_id == strategy_id)
            rows = (await sess.execute(stmt)).scalars().all()

        realized = [r for r in rows if r.t1_calculation_version >= 1 and r.t1_close_ret_pct is not None]
        high_rets = [float(r.t1_high_ret_pct or 0.0) for r in realized]
        close_rets = [float(r.t1_close_ret_pct or 0.0) for r in realized]
        win_cnt = sum(1 for v in close_rets if v > 0)
        high_win_cnt = sum(1 for v in high_rets if v >= 1.5)

        return {
            "strategy_id": strategy_id or "ALL",
            "days": days,
            "stats": {
                "total_signals": len(rows),
                "realized_count": len(realized),
                "t1_close_win_rate": round(win_cnt / len(realized) * 100.0, 1) if realized else 0.0,
                "t1_high_1_5_win_rate": round(high_win_cnt / len(realized) * 100.0, 1) if realized else 0.0,
                "avg_t1_high_ret_pct": round(sum(high_rets) / len(realized), 2) if realized else 0.0,
                "avg_t1_close_ret_pct": round(sum(close_rets) / len(realized), 2) if realized else 0.0,
            },
            "items": [
                {
                    "signal_id": r.signal_id,
                    "trade_date": r.trade_date,
                    "strategy_id": r.strategy_id,
                    "strategy_name": r.strategy_name,
                    "sub_tag": r.sub_tag,
                    "triggered_at": r.triggered_at,
                    "symbol": r.symbol,
                    "name": r.name,
                    "theme": r.theme,
                    "trigger_price": r.trigger_price,
                    "vwap": r.vwap,
                    "dist_vwap_pct": r.dist_vwap_pct,
                    "confidence_score": r.confidence_score,
                    "stop_loss_price": r.stop_loss_price,
                    "t1_open_ret_pct": r.t1_open_ret_pct if r.t1_calculation_version >= 1 else None,
                    "t1_high_ret_pct": r.t1_high_ret_pct if r.t1_calculation_version >= 1 else None,
                    "t1_close_ret_pct": r.t1_close_ret_pct if r.t1_calculation_version >= 1 else None,
                    "reasons": json.loads(r.reasons_json or "[]"),
                }
                for r in rows
            ],
        }

    # =========================================================================
    # 七大策略具体量化筛选实现（STRAT-01 ~ STRAT-07）
    # =========================================================================
    async def _load_symbol_concepts_map(self) -> dict[str, list[str]]:
        """读取细粒度概念映射表并二次过滤宽泛噪音标签（OPT-23）。"""
        from app.engines.universe import is_noise_concept
        from app.storage.models import SecurityConcept

        try:
            async with self._db.session() as sess:
                rows = (await sess.execute(select(SecurityConcept))).scalars().all()
            cmap: dict[str, list[str]] = {}
            for r in rows:
                cname = str(r.concept_name or "").strip()
                if not cname or is_noise_concept(cname):
                    continue
                bucket = cmap.setdefault(r.symbol, [])
                if cname not in bucket:
                    bucket.append(cname)
            return cmap
        except Exception:  # noqa: BLE001
            return {}

    def _build_theme_battle_matrix(
        self,
        *,
        limit_up_pool: list[dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        concept_map: dict[str, list[str]],
        daily_ctx: dict[str, dict[str, Any]],
        sector_flow_map: dict[str, float],
        dt: datetime,
        broken_pool: list[dict[str, Any]] | None = None,
        limit_down_pool: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """构建主线题材五维共振矩阵，并识别当日龙头封死的 Top 1~3 最强进攻主线。"""
        theme_lu: dict[str, list[dict[str, Any]]] = {}
        for item in limit_up_pool:
            sym = item["symbol"]
            themes_for_sym = [normalize_theme_name(t) for t in (concept_map.get(sym) or []) if normalize_theme_name(t)]
            base_theme = normalize_theme_name(str(item.get("theme") or ind_map.get(sym) or "").strip())
            if base_theme and base_theme not in ("A股涨停", "A股标的", "活跃标的"):
                if base_theme not in themes_for_sym:
                    themes_for_sym.insert(0, base_theme)
            for th in themes_for_sym[:3]:
                theme_lu.setdefault(th, []).append(item)

        zb_by_theme: dict[str, int] = {}
        for zb_item in broken_pool or []:
            zb_sym = zb_item.get("symbol", "")
            zb_themes = [normalize_theme_name(t) for t in (concept_map.get(zb_sym) or []) if normalize_theme_name(t)]
            zb_base = normalize_theme_name(str(zb_item.get("theme") or ind_map.get(zb_sym) or "").strip())
            if zb_base and zb_base not in zb_themes:
                zb_themes.insert(0, zb_base)
            for th in zb_themes[:3]:
                zb_by_theme[th] = zb_by_theme.get(th, 0) + 1

        dt_by_theme: dict[str, int] = {}
        for dt_item in limit_down_pool or []:
            dt_sym = dt_item.get("symbol", "")
            dt_base = normalize_theme_name(str(dt_item.get("theme") or ind_map.get(dt_sym) or "").strip())
            if dt_base:
                dt_by_theme[dt_base] = dt_by_theme.get(dt_base, 0) + 1

        # 构建题材 -> 全部活跃成分股列表
        theme_members: dict[str, list[QuoteSnapshot]] = {}
        for sym, q in eligible_quotes.items():
            th_set: list[str] = list(concept_map.get(sym) or [])
            ind = ind_map.get(sym)
            if ind and ind not in th_set:
                th_set.append(ind)
            for th in th_set:
                if th in theme_lu:
                    theme_members.setdefault(th, []).append(q)

        min_lu_required = 2 if dt.time() < time(9, 40) else 3
        matrix: list[dict[str, Any]] = []
        locked_themes: list[dict[str, Any]] = []

        for th, lu_items in theme_lu.items():
            lu_sorted = sorted(
                lu_items,
                key=lambda x: (
                    int(x.get("continuous_boards") or 1),
                    float(x.get("seal_amount") or 0.0),
                ),
                reverse=True,
            )
            max_board = max((int(x.get("continuous_boards") or 1) for x in lu_sorted), default=1)
            front_leader = lu_sorted[0]
            leader_sym = front_leader["symbol"]
            leader_micro = micro_map.get(leader_sym)
            leader_seal = max(
                float(front_leader.get("seal_amount") or 0.0),
                float(leader_micro.seal_amount) if leader_micro else 0.0,
            )
            leader_amt = max(
                float(front_leader.get("amount") or 0.0),
                float(eligible_quotes[leader_sym].amount) if leader_sym in eligible_quotes else 0.0,
            )
            leader_seal_ratio = (
                (leader_seal / leader_amt * 100.0)
                if leader_amt > 0
                else (leader_micro.seal_to_amount_pct if leader_micro else 0.0)
            )
            fst = str(front_leader.get("first_seal_time") or "09:35:00")
            is_fast_or_locked = (fst <= "09:35:00" and leader_seal >= 1.5e8) or (
                int(front_leader.get("continuous_boards") or 1) >= 2 and leader_seal_ratio >= 35.0
            )

            members = theme_members.get(th) or []
            # DATA-FIX-07：维护角色去重集合，严禁同一标的重复占据「空间高标 / 20cm先锋 / 百亿中军」三槽位
            used_symbols: set[str] = {leader_sym}

            pioneer_20cm = None
            cands_20 = [
                q
                for q in members
                if q.symbol not in used_symbols
                and normalize_symbol(q.symbol).board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            ]
            if cands_20:
                cands_20.sort(key=lambda q: (q.pct_chg, q.amount), reverse=True)
                p20 = cands_20[0]
                used_symbols.add(p20.symbol)
                pioneer_20cm = {
                    "symbol": p20.symbol,
                    "name": p20.name,
                    "pct_chg": round(p20.pct_chg, 2),
                }

            cap_core = None
            cands_cap = [
                q
                for q in members
                if q.symbol not in used_symbols
                and _circ_mv_yi(q) >= 150.0
                and (q.amount >= 5e8 or (daily_ctx.get(q.symbol) or {}).get("avg_amt_5d", 0.0) >= 15e8)
            ]
            if cands_cap:
                cands_cap.sort(key=lambda q: (q.amount, q.pct_chg), reverse=True)
                cc = cands_cap[0]
                used_symbols.add(cc.symbol)
                cap_core = {
                    "symbol": cc.symbol,
                    "name": cc.name,
                    "pct_chg": round(cc.pct_chg, 2),
                    "amount_yi": round(cc.amount / 1e8, 2),
                }

            net_flow = sector_flow_map.get(th, 0.0)
            # DATA-FIX-07：对数平滑热度曲线（上限 98.0），拉开主线梯度，彻底消除 Top8 全部封顶 100 的饱和失真
            raw_heat = (
                22.0 * math.log1p(len(lu_items))
                + min(20.0, max_board * 3.8)
                + min(14.0, math.log1p(max(0.0, leader_seal) / 2e7) * 3.8)
                + max(-8.0, min(12.0, net_flow / 4e8))
            )
            heat_score = round(max(12.0, min(98.0, raw_heat)), 1)

            # ADVICE-03：题材生命周期五阶段时钟（按该题材真实炸板未回封池家数核算炸板率，严禁用已封板股开板次数替代）
            broken_in_theme = zb_by_theme.get(th, 0)
            dt_in_theme = dt_by_theme.get(th, 0)
            leader_q = eligible_quotes.get(leader_sym)
            lifecycle = classify_theme_lifecycle(
                limit_up_count=len(lu_items),
                max_board=max_board,
                broken_count=broken_in_theme,
                limit_down_count=dt_in_theme,
                heat_score=heat_score,
                main_net_inflow=net_flow,
                leader_locked=is_fast_or_locked,
                leader_pct=float(leader_q.pct_chg) if leader_q else 9.9,
            )

            row = {
                "theme": th,
                "heat_score": heat_score,
                "limit_up_count": len(lu_items),
                "main_net_inflow": round(net_flow, 2),
                "max_board": max_board,
                **lifecycle,
                "space_leader": {
                    "symbol": leader_sym,
                    "name": front_leader["name"],
                    "boards": int(front_leader.get("continuous_boards") or 1),
                    "seal_amount_yi": round(leader_seal / 1e8, 2),
                },
                "fast_leader": {
                    "symbol": leader_sym,
                    "name": front_leader["name"],
                    "first_seal_time": fst,
                    "seal_amount_yi": round(leader_seal / 1e8, 2),
                    "locked": is_fast_or_locked,
                },
                "pioneer_20cm": pioneer_20cm,
                "capacity_core": cap_core,
            }
            matrix.append(row)

            # 满足主线锁定条件：涨停家数 >= 3（早盘 09:40 前 >= 2）且存在一字/强封龙头
            if (len(lu_items) >= min_lu_required or (len(lu_items) >= 2 and is_fast_or_locked)) and is_fast_or_locked:
                locked_themes.append(
                    {
                        "theme": th,
                        "leader_label": f"{front_leader['name']} {front_leader.get('continuous_boards', 1)}板 · 封单{leader_seal / 1e8:.2f}亿",
                        "leader_name": front_leader["name"],
                        "heat_score": heat_score,
                        "lu_count": len(lu_items),
                    }
                )

        matrix.sort(key=lambda x: (x["heat_score"], x["limit_up_count"]), reverse=True)
        locked_themes.sort(key=lambda x: (x["heat_score"], x["lu_count"]), reverse=True)
        return matrix, locked_themes[:3]

    def _run_strat_01_leader_arb(
        self,
        *,
        td_str: str,
        dt: datetime,
        locked_themes: list[dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        concept_map: dict[str, list[str]],
        prev_lu_map: dict[str, dict[str, Any]],
        daily_ctx: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """STRAT-01：主线龙头锁死 → 换手卡位 / 20cm 弹性 / 容量中军联动套利。"""
        if not locked_themes:
            return []
        locked_map = {t["theme"]: t for t in locked_themes}
        signals: list[dict[str, Any]] = []

        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            if m is None or m.is_at_limit_up or m.dist_vwap_pct > 3.8:
                continue

            # 匹配所属锁定主线
            cand_themes = list(concept_map.get(sym) or [])
            ind = ind_map.get(sym)
            if ind and ind not in cand_themes:
                cand_themes.append(ind)
            hit_theme_info = next((locked_map[t] for t in cand_themes if t in locked_map), None)
            if hit_theme_info is None:
                continue

            th_name = hit_theme_info["theme"]
            leader_label = hit_theme_info["leader_label"]
            d_info = daily_ctx.get(sym) or {}
            board = normalize_symbol(sym).board
            open_pct = ((q.open - q.prev_close) / q.prev_close * 100.0) if q.open > 0 else 0.0
            stop_px = round(min(q.low if q.low > 0 else q.price * 0.97, m.vwap * 0.982), 2)
            stop_rule = (
                f"锚定龙头 {hit_theme_info['leader_name']} 炸板立即降级失效；"
                f"硬止损 min(日内低点, VWAP×0.982) = ¥{stop_px:.2f}"
            )

            # A 类：前排换手卡位晋级
            if (
                sym in prev_lu_map
                and 2.0 <= open_pct <= 7.0
                and 4.0 <= q.pct_chg <= 8.8
                and q.price >= m.vwap
                and m.ret_3m >= 1.2
            ):
                conf = 76.0 + min(18.0, m.ret_3m * 3.0 + hit_theme_info["lu_count"] * 2.0)
                signals.append(
                    self._build_signal(
                        td_str=td_str,
                        dt=dt,
                        strategy_id="strat_01_leader_arb",
                        sub_tag="前排换手卡位",
                        q=q,
                        micro=m,
                        theme=th_name,
                        confidence_score=conf,
                        entry_zone=f"分时均价 ¥{m.vwap:.2f} 上方放量换手半路介入",
                        stop_loss_price=stop_px,
                        stop_rule=stop_rule,
                        linked_leader=leader_label,
                        reasons=[
                            f"主线【{th_name}】前排龙头已封死，同题材昨日涨停今日高开 {open_pct:+.1f}% 换手晋级",
                            f"站稳 VWAP (偏离 {m.dist_vwap_pct:+.2f}%)，3m 涨速 {m.ret_3m:+.2f}%",
                        ],
                    )
                )
                continue

            # B 类：20cm 双创弹性套利
            tot_mv = _total_mv_yi(q)
            rps20 = float(d_info.get("rps20") or 80.0)
            if (
                board in (MarketBoard.CHINEXT, MarketBoard.STAR)
                and (tot_mv == 0.0 or 40.0 <= tot_mv <= 600.0)
                and rps20 >= 75.0
                and 3.0 <= q.pct_chg <= 11.5
                and q.price >= m.vwap
                and -0.5 <= m.dist_vwap_pct <= 3.5
                and m.vol_burst_3m >= 1.6
            ):
                conf = 74.0 + min(22.0, m.vol_burst_3m * 4.5 + (rps20 - 75.0) * 0.4)
                signals.append(
                    self._build_signal(
                        td_str=td_str,
                        dt=dt,
                        strategy_id="strat_01_leader_arb",
                        sub_tag="20cm弹性套利",
                        q=q,
                        micro=m,
                        theme=th_name,
                        confidence_score=conf,
                        entry_zone=f"¥{m.vwap:.2f} ~ ¥{q.price * 1.008:.2f} 均线上顺势切入",
                        stop_loss_price=stop_px,
                        stop_rule=stop_rule,
                        linked_leader=leader_label,
                        reasons=[
                            f"主板龙头封死触发 20cm 补涨弹性，RPS20={rps20:.0f}，市值 {tot_mv:.0f} 亿",
                            f"3m 成交放量 {m.vol_burst_3m:.1f}x，偏离 VWAP {m.dist_vwap_pct:+.2f}%（非追高尖顶）",
                        ],
                    )
                )
                continue

            # C 类：百亿容量趋势中军低吸
            circ_mv = _circ_mv_yi(q)
            avg_amt_5d = float(d_info.get("avg_amt_5d") or 0.0)
            ma20 = float(d_info.get("ma20") or 0.0)
            if (
                circ_mv >= 150.0
                and (avg_amt_5d >= 15e8 or q.amount >= 8e8)
                and (ma20 <= 0 or q.price >= ma20)
                and 1.0 <= q.pct_chg <= 6.5
                and abs(m.dist_vwap_pct) <= 1.2
                and m.above_vwap_ratio >= 0.70
            ):
                conf = 75.0 + min(20.0, m.above_vwap_ratio * 15.0 + min(10.0, q.amount / 3e8))
                signals.append(
                    self._build_signal(
                        td_str=td_str,
                        dt=dt,
                        strategy_id="strat_01_leader_arb",
                        sub_tag="容量中军低吸",
                        q=q,
                        micro=m,
                        theme=th_name,
                        confidence_score=conf,
                        entry_zone=f"VWAP 附近 ¥{m.vwap * 0.996:.2f} ~ ¥{m.vwap * 1.006:.2f}",
                        stop_loss_price=stop_px,
                        stop_rule=stop_rule,
                        linked_leader=leader_label,
                        reasons=[
                            f"百亿容量趋势中军（流通 {circ_mv:.0f} 亿，成交 {q.amount / 1e8:.1f} 亿），站稳 MA20",
                            f"全天 {m.above_vwap_ratio * 100:.0f}% 时长居 VWAP 上方，当前贴近均价线 ({m.dist_vwap_pct:+.2f}%)",
                        ],
                    )
                )

        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:20]

    async def _run_strat_02_weak_to_strong(
        self,
        *,
        td_str: str,
        dt: datetime,
        auction_data: dict[str, Any],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        reg_by_sym: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """STRAT-02：早盘 09:25–09:50「真·竞价弱转强」开盘承接确认策略。"""
        w2s_rows = (auction_data.get("tabs") or {}).get("weak_to_strong") or []
        if not w2s_rows:
            return []

        is_prep_window = time(9, 25) <= dt.time() < time(9, 30)
        signals: list[dict[str, Any]] = []

        for row in w2s_rows[:15]:
            sym = row["symbol"]
            q = eligible_quotes.get(sym)
            m = micro_map.get(sym)
            if q is None or m is None or m.is_at_limit_up or m.dist_vwap_pct > 3.8:
                continue
            open_pct = float(row.get("open_pct_0925") or 0.0)
            auc_ratio = row.get("auction_ratio_prev")
            auc_amt = row.get("auction_amount")
            slope = float(row.get("phase2_slope") or 0.0)
            reg_info = reg_by_sym.get(sym) or {}
            dev10 = float(reg_info.get("dev_10d_pct") or 0.0)

            if not (1.5 <= open_pct <= 6.8):
                continue
            if auc_ratio is None or float(auc_ratio) < 6.0:
                continue
            if auc_amt is not None and float(auc_amt) < 15_000_000.0:
                continue
            if slope < -0.8 or dev10 >= 85.0:
                continue

            if is_prep_window:
                sub_tag = "竞价预备待确认"
                conf = 72.0 + min(18.0, float(auc_ratio) * 1.2)
                stop_px = round(q.open * 0.982, 2)
                reasons = [
                    f"昨日真分歧标的，今日 09:25 竞价高开 {open_pct:+.2f}%、占昨成交 {float(auc_ratio):.1f}%",
                    "处于 09:25–09:30 预备态，等待 09:31 后开盘承接不破低且站稳 VWAP 确认",
                ]
            else:
                # 09:31 之后必须经开盘真实承接确认（拒绝瀑布杀）
                floor_px = max(q.prev_close * 0.995, q.open * 0.982)
                if q.low > 0 and q.low < floor_px:
                    continue
                if q.price < q.open or q.price < m.vwap:
                    continue
                sub_tag = "开盘承接已确认"
                conf = 80.0 + min(18.0, float(auc_ratio) * 1.0 + max(0.0, m.ret_3m) * 2.0)
                stop_px = round(q.low if q.low > 0 else floor_px, 2)
                reasons = [
                    f"昨日分歧 + 今日 09:25 竞价爆量（占昨量 {float(auc_ratio):.1f}%，开盘 {open_pct:+.2f}%）",
                    f"开盘承接确认：最低价 {q.low:.2f} 守住强支撑且现价站稳开盘价与 VWAP (¥{m.vwap:.2f})",
                ]

            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_02_weak_to_strong",
                    sub_tag=sub_tag,
                    q=q,
                    micro=m,
                    theme=str(row.get("theme") or ind_map.get(sym) or "竞价热点"),
                    confidence_score=conf,
                    entry_zone=f"站稳开盘价 ¥{q.open:.2f} 与 VWAP ¥{m.vwap:.2f} 上方介入",
                    stop_loss_price=stop_px,
                    stop_rule=f"硬止损严格锚定今日开盘最低价 ¥{stop_px:.2f}，次日低开破位无条件止损",
                    reasons=reasons,
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:15]

    async def _run_strat_03_vwap_pullback(
        self,
        *,
        td_str: str,
        dt: datetime,
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """STRAT-03：强势股盘中分时均价线（VWAP）首次缩量回踩承接低吸。"""
        pre_hits: list[tuple[QuoteSnapshot, StockMicroMetrics, dict[str, Any]]] = []
        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            d = daily_ctx.get(sym)
            if m is None or d is None or m.is_at_limit_up:
                continue
            # 1. 日线多头底座
            if not (d["close_prev"] > d["ma10"] > d["ma20"]):
                continue
            if d["rps20"] < 78.0 or d["drawdown_60d"] <= -18.0:
                continue
            # 2. 早盘已确立日内多头主导权
            high_pct = ((q.high - q.prev_close) / q.prev_close * 100.0) if q.high > 0 else q.pct_chg
            if not (3.2 <= high_pct <= 8.0) or m.above_vwap_ratio < 0.75:
                continue
            # 3. 回踩分时均价线黄金承接带并企稳
            if not (-0.35 <= m.dist_vwap_pct <= 0.85) or q.pct_chg < 1.2:
                continue
            if m.ret_1m < 0.0:
                continue
            pre_hits.append((q, m, d))

        pre_hits.sort(key=lambda x: (x[2]["rps20"], x[1].above_vwap_ratio), reverse=True)
        top_cands = pre_hits[:10]
        if not top_cands:
            return []

        # 仅在盘中连续交易时段对初筛入围 <= 10 只标的按需拉取 1m 分时做缩量回踩精检（休市直走环形微结构零外网等待）
        is_live_session = trading_calendar.is_market_live(dt)
        sem = asyncio.Semaphore(5)

        async def _verify_1m_shrink(sym: str, vwap_val: float) -> tuple[bool, str]:
            if not is_live_session:
                return True, "环形微结构确认回踩缩量且企稳于分时均价线上方"
            async with sem:
                try:
                    bars, _ = await asyncio.wait_for(
                        self._router.fetch_period_bars(sym, period="1m", count=60),
                        timeout=1.2,
                    )
                    if bars and len(bars) >= 12:
                        vols = [float(b.get("volume") or 0.0) for b in bars]
                        peak_5m = max(
                            sum(vols[i : i + 5]) / 5.0 for i in range(0, max(1, len(vols) - 6))
                        )
                        recent_5m = sum(vols[-5:]) / 5.0
                        last_bar = bars[-1]
                        is_green = float(last_bar.get("close") or 0.0) >= float(
                            last_bar.get("open") or 0.0
                        )
                        above_vw = float(last_bar.get("close") or 0.0) >= vwap_val * 0.998
                        if peak_5m > 0 and recent_5m < peak_5m * 0.55 and is_green and above_vw:
                            ratio_pct = recent_5m / peak_5m * 100.0
                            return True, f"1m 分时确认缩量回踩（近5m均量仅为早盘峰值 {ratio_pct:.0f}%）且收阳站稳 VWAP"
                        return False, ""
                except Exception:  # noqa: BLE001
                    pass
                # 1m 通道未命中或离线环境：回退环形队列缩量校验（vol_burst_3m <= 0.95）
                return True, "环形微结构确认回踩缩量且企稳于分时均价线上方"

        checks = await asyncio.gather(
            *[_verify_1m_shrink(q.symbol, m.vwap) for q, m, _ in top_cands]
        )

        signals: list[dict[str, Any]] = []
        for (q, m, d), (ok_1m, verify_note) in zip(top_cands, checks, strict=False):
            if not ok_1m:
                continue
            if "环形" in verify_note and m.vol_burst_3m > 1.05:
                continue
            stop_px = round(min(m.vwap * 0.988, d["ma10"]), 2)
            conf = 75.0 + min(22.0, (d["rps20"] - 75.0) * 0.6 + m.above_vwap_ratio * 12.0)
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_03_vwap_pullback",
                    sub_tag="VWAP首次缩量回踩",
                    q=q,
                    micro=m,
                    theme=ind_map.get(q.symbol) or "趋势强势",
                    confidence_score=conf,
                    entry_zone=f"¥{m.vwap * 0.998:.2f} ~ ¥{m.vwap * 1.006:.2f}",
                    stop_loss_price=stop_px,
                    stop_rule=f"盘中连续 10 分钟有效跌破 VWAP 超 -1.2% 或跌破日线 MA10 (¥{d['ma10']:.2f}) 止损",
                    reasons=[
                        f"日线多头底座：close > MA10 > MA20，RPS20={d['rps20']:.0f}，60日回撤 {d['drawdown_60d']:.1f}%",
                        f"早盘主导权强（站稳均线上占比 {m.above_vwap_ratio * 100:.0f}%），当前偏离 VWAP {m.dist_vwap_pct:+.2f}%",
                        verify_note,
                    ],
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:18]

    def _run_strat_04_first_yin_rebound(
        self,
        *,
        td_str: str,
        dt: datetime,
        recent_6d_high: dict[str, int],
        prev_lu_map: dict[str, dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """STRAT-04：辨识度人气股「涨停首阴反包 / 断板次日分时点火」。"""
        signals: list[dict[str, Any]] = []
        for sym, hist_boards in recent_6d_high.items():
            if sym in prev_lu_map:
                continue  # 昨日仍涨停不算断板首阴
            q = eligible_quotes.get(sym)
            m = micro_map.get(sym)
            d = daily_ctx.get(sym)
            if q is None or m is None or d is None or m.is_at_limit_up or m.dist_vwap_pct > 3.8:
                continue

            # 昨日健康首阴洗盘校验
            if not (-7.5 <= d["y_pct_chg"] <= 3.5) or d["y_close"] < d["ma10"]:
                continue
            if d["y_turnover"] > 0 and not (12.0 <= d["y_turnover"] <= 42.0):
                continue

            # 今日放量点火并同步站稳 VWAP 与昨日阴线实体半分位
            if m.ret_3m < 2.2 or m.vol_burst_3m < 2.2:
                continue
            if q.price < m.vwap or q.price < d["y_mid"]:
                continue

            stop_px = round(min(m.vwap, d["ma10"]), 2)
            conf = 76.0 + min(22.0, m.ret_3m * 3.0 + m.vol_burst_3m * 3.5 + hist_boards * 2.0)
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_04_first_yin_rebound",
                    sub_tag="首阴反包点火",
                    q=q,
                    micro=m,
                    theme=ind_map.get(sym) or "人气主线",
                    confidence_score=conf,
                    entry_zone=f"放量突破昨阴半分位 ¥{d['y_mid']:.2f} 与 VWAP ¥{m.vwap:.2f}",
                    stop_loss_price=stop_px,
                    stop_rule=f"止损锚定 min(分时 VWAP, MA10) = ¥{stop_px:.2f}，博弈反包涨停及次日溢价",
                    reasons=[
                        f"近6日高辨识度人气股（曾录得 {hist_boards} 板/20cm），昨日首阴 {d['y_pct_chg']:+.2f}% 守住 MA10",
                        f"盘中 3m 放量点火 {m.ret_3m:+.2f}%（{m.vol_burst_3m:.1f}x），同步站稳 VWAP 与昨阴半分位 ¥{d['y_mid']:.2f}",
                    ],
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:15]

    def _run_strat_05_tail_t1(
        self,
        *,
        td_str: str,
        dt: datetime,
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
        im_shift: float,
    ) -> tuple[list[dict[str, Any]], bool]:
        """STRAT-05：尾盘 14:25–14:55「T+1 先手博弈」策略。"""
        in_window = time(14, 25) <= dt.time() <= time(14, 55)
        if not in_window or im_shift <= -4.0:
            return [], in_window

        signals: list[dict[str, Any]] = []
        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            d = daily_ctx.get(sym)
            if m is None or d is None or m.is_at_limit_up or m.dist_vwap_pct > 3.8:
                continue
            # 1. 全天真承接防偷袭（严防 14:45 直线拉升庄股）
            if m.above_vwap_ratio < 0.80 or m.ret_5m > 2.5:
                continue
            # 2. 温和蓄势不透支
            board = normalize_symbol(sym).board
            is_20 = board in (MarketBoard.CHINEXT, MarketBoard.STAR)
            if is_20:
                if not (2.5 <= q.pct_chg <= 8.0):
                    continue
            else:
                if not (2.0 <= q.pct_chg <= 5.8):
                    continue
            turn = float(q.turnover_rate or 0.0)
            vr = float(q.volume_ratio or 1.5)
            cmv = _circ_mv_yi(q)
            if turn > 0 and not (3.8 <= turn <= 16.0):
                continue
            if not (1.15 <= vr <= 2.80):
                continue
            if cmv > 0 and not (35.0 <= cmv <= 800.0):
                continue
            # 3. 日线多头突破临界点
            if not (q.price >= d["ma5"] and q.price >= d["ma20"]):
                continue
            hi15 = float(d["high_15d_close"])
            dist_hi15 = ((q.price - hi15) / hi15 * 100.0) if hi15 > 0 else 0.0
            if not (-2.0 <= dist_hi15 <= 3.0):
                continue

            stop_px = round(min(m.vwap * 0.985, d["ma5"]), 2)
            conf = 76.0 + min(22.0, m.above_vwap_ratio * 14.0 + (2.5 - max(0.0, m.ret_5m)) * 3.0)
            signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_05_tail_t1",
                    sub_tag="尾盘T+1先手",
                    q=q,
                    micro=m,
                    theme=ind_map.get(sym) or "尾盘蓄势",
                    confidence_score=conf,
                    entry_zone=f"14:35–14:50 均价线上 ¥{m.vwap:.2f} ~ ¥{q.price:.2f} 分批埋伏",
                    stop_loss_price=stop_px,
                    stop_rule=f"次日早盘低开破 ¥{stop_px:.2f} 纪律止损；冲高 +3%~+5% 止盈兑现",
                    reasons=[
                        f"全天 {m.above_vwap_ratio * 100:.0f}% 时长稳居 VWAP 上方，5m 涨速 {m.ret_5m:+.2f}%（排除尾盘偷袭庄股）",
                        f"站稳 MA5/MA20 且距近15日高点 {dist_hi15:+.1f}% 蓄势突破区，换手 {turn:.1f}% / 量比 {vr:.2f}x",
                    ],
                )
            )
        signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return signals[:15], True

    def _run_strat_06_seal_quality(
        self,
        *,
        td_str: str,
        dt: datetime,
        limit_up_pool: list[dict[str, Any]],
        eligible_quotes: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        reg_by_sym: dict[str, dict[str, Any]],
        held_syms: set[str],
        watched_syms: set[str],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """STRAT-06：打板/排板「封单质量评估」与已涨停「防炸撤单雷达」。"""
        theme_lu_counts: dict[str, int] = {}
        lu_meta_map: dict[str, dict[str, Any]] = {}
        for item in limit_up_pool:
            th = str(item.get("theme") or ind_map.get(item["symbol"]) or "")
            if th:
                theme_lu_counts[th] = theme_lu_counts.get(th, 0) + 1
            lu_meta_map[item["symbol"]] = item

        quality_signals: list[dict[str, Any]] = []
        decay_alerts: list[dict[str, Any]] = []

        for sym, q in eligible_quotes.items():
            m = micro_map.get(sym)
            if m is None:
                continue
            up_lim, _ = calc_limit_prices(q.prev_close, sym, q.name)
            if up_lim <= 0:
                continue
            dist_to_lu_pct = (up_lim - q.price) / up_lim * 100.0
            th = str((lu_meta_map.get(sym) or {}).get("theme") or ind_map.get(sym) or "打板热点")
            lu_meta = lu_meta_map.get(sym) or {}
            reg = reg_by_sym.get(sym) or {}
            dev10 = float(reg.get("dev_10d_pct") or 0.0)
            high_reg_risk = dev10 >= 82.0

            # 子模块 B：已封死涨停标的防炸撤单雷达
            if m.is_at_limit_up:
                seal_amt = max(m.seal_amount, float(lu_meta.get("seal_amount") or 0.0))
                thin_seal = (0 < seal_amt < 18_000_000.0) or (0 < m.seal_to_circ_pct < 0.4)
                rapid_decay = m.seal_delta_1m_pct <= -45.0
                if thin_seal or rapid_decay:
                    severity = "critical" if rapid_decay else "warning"
                    alert_msg = (
                        f"封单急剧衰减 {m.seal_delta_1m_pct:+.1f}% · 防炸板撤单"
                        if rapid_decay
                        else f"封单偏薄（{seal_amt / 1e4:.0f}万 / 封流比 {m.seal_to_circ_pct:.2f}%）· 警惕开板"
                    )
                    decay_alerts.append(
                        {
                            "symbol": sym,
                            "name": q.name,
                            "theme": th,
                            "price": q.price,
                            "seal_amount": round(seal_amt, 2),
                            "seal_to_amount_pct": m.seal_to_amount_pct,
                            "seal_to_circ_pct": m.seal_to_circ_pct,
                            "seal_delta_1m_pct": m.seal_delta_1m_pct,
                            "severity": severity,
                            "alert_label": alert_msg,
                            "is_held": sym in held_syms,
                            "is_watched": sym in watched_syms,
                            "triggered_at": self._pin_triggered_at(td_str, "strat_06_decay", sym, dt),
                        }
                    )

            # 子模块 A：冲板攻板（距涨停 <= 1.8% 且 1m 放量上攻）或首板/连板回封优选打分
            is_attacking = (not m.is_at_limit_up) and (0.0 < dist_to_lu_pct <= 1.8) and m.ret_1m > 0.0
            is_quality_sealed = m.is_at_limit_up and int(lu_meta.get("broken_count") or m.broken_count) <= 1
            if not (is_attacking or is_quality_sealed):
                continue

            raw_lu_fst = str(lu_meta.get("first_seal_time") or "").strip()
            raw_m_fst = str(m.first_seal_time or "").strip()
            valid_m_fst = raw_m_fst if ("09:25:00" <= raw_m_fst <= "15:05:00") else ""
            fst = raw_lu_fst or valid_m_fst or "盘中封板"
            if fst == "盘中封板":
                s_time = 62.0
            else:
                s_time = 100.0 if fst <= "09:40:00" else (82.0 if fst <= "10:15:00" else (62.0 if fst <= "13:30:00" else 42.0))
            s_amt = min(100.0, (m.seal_to_amount_pct / 25.0) * 100.0) if m.is_at_limit_up else min(85.0, m.vol_burst_3m * 30.0)
            s_circ = min(100.0, (m.seal_to_circ_pct / 2.0) * 100.0) if m.is_at_limit_up else 65.0
            s_theme = min(100.0, theme_lu_counts.get(th, 1) * 25.0)
            s_reg = 100.0 if dev10 < 60.0 else (60.0 if dev10 < 82.0 else 10.0)
            score = s_time * 0.25 + s_amt * 0.25 + s_circ * 0.20 + s_theme * 0.20 + s_reg * 0.10
            if high_reg_risk:
                score = max(15.0, score - 35.0)

            sub_tag = "高危监管压制·慎接力" if high_reg_risk else ("放量冲板" if is_attacking else "高质量封板/回封")
            stop_px = round(m.vwap * 0.985, 2)
            reasons = [
                f"封单质量评分 {score:.1f}（封成比 {m.seal_to_amount_pct:.1f}% · 封流比 {m.seal_to_circ_pct:.2f}% · 题材共振 {theme_lu_counts.get(th, 1)} 家）",
                f"首封 {fst}，距涨停 {dist_to_lu_pct:.2f}% / 1m 封单变化 {m.seal_delta_1m_pct:+.1f}%",
            ]
            if high_reg_risk:
                reasons.insert(0, f"严重异常波动红线预警：10日偏离已达 {dev10:.1f}%（≥82%），严控接力风险")

            quality_signals.append(
                self._build_signal(
                    td_str=td_str,
                    dt=dt,
                    strategy_id="strat_06_seal_quality",
                    sub_tag=sub_tag,
                    q=q,
                    micro=m,
                    theme=th,
                    confidence_score=score,
                    entry_zone=f"涨停价 ¥{up_lim:.2f} 排板/扫板确认（封成比 ≥25% 优）",
                    stop_loss_price=stop_px,
                    stop_rule="若 1 分钟买一封单衰减 ≥45% 立即撤单防炸板；次日低开破 VWAP 止损",
                    risk_level="yellow" if high_reg_risk else "green",
                    reasons=reasons,
                )
            )

        decay_alerts.sort(
            key=lambda x: (x["is_held"] or x["is_watched"], x["severity"] == "critical", -x["seal_delta_1m_pct"]),
            reverse=True,
        )
        quality_signals.sort(key=lambda x: x["confidence_score"], reverse=True)
        return quality_signals[:20], decay_alerts

    async def _run_strat_07_holding_t0(
        self,
        *,
        td_str: str,
        dt: datetime,
        positions: list[PortfolioPosition],
        quote_map: dict[str, QuoteSnapshot],
        micro_map: dict[str, StockMicroMetrics],
        ind_map: dict[str, str],
        daily_ctx: dict[str, dict[str, Any]],
        red_syms: set[str],
        gate_mode: IntradayRegimeMode,
    ) -> list[dict[str, Any]]:
        """STRAT-07：本地模拟持仓股盘中「正 T / 倒 T 降本辅助信号」（实扣摩擦成本）。"""
        if not positions:
            return []

        sem = asyncio.Semaphore(5)

        async def _load_1m_stats(sym: str) -> tuple[float, float]:
            """拉取单只持仓股 1m 分时计算日内波动率标准差与 1m RSI6。"""
            async with sem:
                try:
                    bars, _ = await asyncio.wait_for(
                        self._router.fetch_period_bars(sym, period="1m", count=60),
                        timeout=1.8,
                    )
                    if bars and len(bars) >= 8:
                        closes = np.asarray([float(b["close"]) for b in bars], dtype=np.float64)
                        mean_c = float(np.mean(closes))
                        std_pct = (float(np.std(closes)) / mean_c * 100.0) if mean_c > 0 else 1.0
                        rsi6_arr = TechnicalEngine._calc_rsi(closes, 6)
                        valid_r = [float(v) for v in rsi6_arr if not math.isnan(float(v))]
                        rsi6 = valid_r[-1] if valid_r else 50.0
                        return std_pct, rsi6
                except Exception:  # noqa: BLE001
                    pass
                return 1.0, 50.0

        stats_list = await asyncio.gather(*[_load_1m_stats(p.symbol) for p in positions[:20]])
        signals: list[dict[str, Any]] = []

        for pos, (intraday_std_pct, rsi6_1m) in zip(positions[:20], stats_list, strict=False):
            q = quote_map.get(pos.symbol)
            if q is None or q.price <= 0 or q.prev_close <= 0:
                continue
            m = micro_map.get(pos.symbol)
            if m is None:
                vw = compute_adaptive_vwap(q.price, q.volume, q.amount, q.low, q.high)
                dist_v = round((q.price - vw) / vw * 100.0, 2) if vw > 0 else 0.0
                up_lim, _ = calc_limit_prices(q.prev_close, q.symbol, q.name)
                m = StockMicroMetrics(
                    symbol=q.symbol,
                    vwap=vw,
                    dist_vwap_pct=dist_v,
                    above_vwap_ratio=0.5,
                    ret_1m=0.0,
                    ret_3m=0.0,
                    ret_5m=0.0,
                    amt_3m=0.0,
                    vol_burst_3m=1.0,
                    drawdown_from_high_pct=0.0,
                    rebound_from_low_pct=0.0,
                    is_at_limit_up=(up_lim > 0 and q.price >= up_lim - 0.01 and q.pct_chg > 0),
                    seal_amount=0.0,
                    seal_to_amount_pct=0.0,
                    seal_to_circ_pct=0.0,
                    seal_delta_1m_pct=0.0,
                )

            d = daily_ctx.get(pos.symbol) or {}
            is_etf = normalize_symbol(pos.symbol).board == MarketBoard.ETF
            friction_pct = 0.08 if is_etf else 0.20
            threshold_pct = max(2.2, round(1.8 * intraday_std_pct, 2))
            expected_net_pct = round(abs(m.dist_vwap_pct) - friction_pct, 2)

            # 必须满足扣除双边交易摩擦后净降本空间 >= 1.2%（预期回归空间 >= 1.4%）
            if abs(m.dist_vwap_pct) < threshold_pct or expected_net_pct < 1.2:
                continue

            # 1) 倒 T 先卖后买（脉冲高抛，避免卖飞硬封涨停板）
            if m.dist_vwap_pct >= threshold_pct and not m.is_at_limit_up:
                near_resist = (
                    (d.get("boll_upper") and q.price >= float(d["boll_upper"]) * 0.985)
                    or (d.get("high_20d") and q.price >= float(d["high_20d"]) * 0.985)
                    or rsi6_1m >= 82.0
                    or m.dist_vwap_pct >= threshold_pct + 0.6
                )
                if near_resist:
                    sell_shares = max(100, (pos.shares // 3 // 100) * 100)
                    signals.append(
                        self._build_signal(
                            td_str=td_str,
                            dt=dt,
                            strategy_id="strat_07_holding_t0",
                            sub_tag="倒T高抛降本",
                            q=q,
                            micro=m,
                            theme=pos.theme or ind_map.get(pos.symbol) or "持仓标的",
                            confidence_score=78.0 + min(18.0, expected_net_pct * 4.5),
                            entry_zone=f"高抛约 {sell_shares} 股，回落至 VWAP (¥{m.vwap:.2f}) 接回",
                            stop_loss_price=pos.stop_loss,
                            stop_rule=f"建议先高抛底仓 1/3 ~ 1/2，待回落至 VWAP (¥{m.vwap:.2f}) 附近接回（实扣摩擦 {friction_pct:.2f}%，预估净差价 +{expected_net_pct:.2f}%）",
                            reasons=[
                                f"脉冲急拉偏离分时均价线 +{m.dist_vwap_pct:.2f}%（阈值 ≥ +{threshold_pct:.2f}%），1m RSI6={rsi6_1m:.0f}",
                                f"扣除摩擦 {friction_pct:.2f}% 后具备 +{expected_net_pct:.2f}% 净降本空间，未封死涨停无卖飞硬板冲突",
                            ],
                        )
                    )
            # 2) 正 T 先买后卖（急杀低吸，严格要求大盘非 DEFENSIVE_FREEZE 且标的无排雷红灯）
            elif (
                m.dist_vwap_pct <= -threshold_pct
                and gate_mode != "DEFENSIVE_FREEZE"
                and pos.symbol not in red_syms
            ):
                ma10 = float(d.get("ma10") or 0.0)
                ma20 = float(d.get("ma20") or 0.0)
                near_sup = (
                    (ma10 > 0 and q.price >= ma10 * 0.985)
                    or (ma20 > 0 and q.price >= ma20 * 0.985)
                    or m.ret_1m >= 0.0
                )
                if near_sup:
                    buy_shares = max(100, (pos.shares // 3 // 100) * 100)
                    signals.append(
                        self._build_signal(
                            td_str=td_str,
                            dt=dt,
                            strategy_id="strat_07_holding_t0",
                            sub_tag="正T急杀低吸",
                            q=q,
                            micro=m,
                            theme=pos.theme or ind_map.get(pos.symbol) or "持仓标的",
                            confidence_score=74.0 + min(18.0, expected_net_pct * 4.0),
                            entry_zone=f"低吸不超过 {buy_shares} 股，反弹至 VWAP (¥{m.vwap:.2f}) 卖出还原",
                            stop_loss_price=pos.stop_loss or round(q.price * 0.97, 2),
                            stop_rule=f"建议低吸不超过底仓 1/3 仓位做正 T，反弹至 VWAP (¥{m.vwap:.2f}) 或收盘前务必卖出同等股数完成仓位还原（严禁把做 T 变成被动死扛加仓）",
                            reasons=[
                                f"情绪急杀偏离分时均价线 {m.dist_vwap_pct:.2f}%（阈值 ≤ -{threshold_pct:.2f}%），排雷绿灯且大盘非退潮冻结",
                                f"扣除摩擦 {friction_pct:.2f}% 后回归 VWAP 具备 +{expected_net_pct:.2f}% 净降本空间",
                            ],
                        )
                    )

        return signals

    async def _compute_tilt_circuit_breaker(
        self,
        *,
        gate_status: dict[str, Any],
        positions: list[PortfolioPosition],
        quote_map: dict[str, QuoteSnapshot],
    ) -> dict[str, Any]:
        """交易员日内回撤/连亏冷静熔断检测（OPT-26）。"""
        from app.storage.models import TradeJournalEntry

        # 1. 计算当日模拟持仓浮亏回撤
        total_prev_mv = 0.0
        total_day_pnl = 0.0
        for p in positions:
            q = quote_map.get(p.symbol)
            if q and q.prev_close > 0 and q.price > 0 and p.shares > 0:
                total_prev_mv += q.prev_close * p.shares
                total_day_pnl += (q.price - q.prev_close) * p.shares
        intraday_dd_pct = round((total_day_pnl / total_prev_mv * 100.0), 2) if total_prev_mv > 0 else 0.0

        # 2. 检查最近 3 笔已平仓交易日志是否连亏
        consecutive_losses = 0
        try:
            async with self._db.session() as sess:
                recent_closed = (
                    await sess.execute(
                        select(TradeJournalEntry)
                        .where(TradeJournalEntry.pnl_pct.is_not(None))
                        .order_by(desc(TradeJournalEntry.id))
                        .limit(5)
                    )
                ).scalars().all()
            for entry in recent_closed:
                if float(entry.pnl_pct or 0.0) < 0:
                    consecutive_losses += 1
                else:
                    break
        except Exception:  # noqa: BLE001
            consecutive_losses = 0

        non_offensive = gate_status["mode"] in ("STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE")
        triggered = non_offensive and (intraday_dd_pct <= -2.0 or consecutive_losses >= 3)
        br = float(gate_status.get("broken_board_rate") or 0.0)
        message = (
            f"风控纪律提醒：当前盘面炸板率 {br:.1f}% 且组合处于回撤保护区"
            f"（当日持仓回撤 {intraday_dd_pct:+.2f}% · 近期连亏 {consecutive_losses} 笔），"
            "严禁盘中临时起意计划外追高补仓！"
            if triggered
            else ""
        )
        return {
            "triggered": triggered,
            "intraday_drawdown_pct": intraday_dd_pct,
            "consecutive_losses": consecutive_losses,
            "broken_board_rate": br,
            "message": message,
        }
