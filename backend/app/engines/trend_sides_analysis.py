from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any

from loguru import logger

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module
from app.core.policy_bindings import typed_policy
from app.core.policy_models import TrendLeftRightPolicy

if TYPE_CHECKING:
    import polars as pl

else:
    pl = lazy_module("polars")
from app.core.symbol import CORE_INDICES, MarketBoard
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import UNIVERSE_NAME_MAP, UNIVERSE_THEME_MAP


class TrendAndSidesEngineAnalysisMixin:
    async def _analyze_left_right_core(self, sym_info: Any) -> dict[str, Any]:
        """左右侧双视角核心计算。"""
        symbol = sym_info.standard
        is_idx = sym_info.is_index
        is_etf = sym_info.board == MarketBoard.ETF

        df, csi300_df, quotes_tuple = await asyncio.gather(
            self._load_bars_safe(symbol, is_index=is_idx, limit=260),
            self._load_bars_safe("000300.SH", is_index=True, limit=90),
            self._router.fetch_spot_quotes([symbol]),
        )
        quotes, source = quotes_tuple
        spot = quotes[0] if quotes else None
        raw_spot_name = (spot.name or "").strip() if spot else ""
        # 若上游行情源（如扶摇精简快照）未返回中文简称或仅返回纯数字代码，自动回退中文名称映射表
        if not raw_spot_name or raw_spot_name.isdigit():
            name = UNIVERSE_NAME_MAP.get(symbol) or CORE_INDICES.get(symbol) or symbol
        else:
            name = raw_spot_name
        theme = UNIVERSE_THEME_MAP.get(symbol, "指数/ETF" if (is_idx or is_etf) else "A股标的")

        if spot and spot.price > 0 and hasattr(self._market_sync, "fuse_live_quote_into_df"):
            df = self._market_sync.fuse_live_quote_into_df(
                df, spot, is_index=is_idx, persist_post_market=False
            )

        if df.is_empty() or len(df) < 25:
            raise ValueError(f"标的 {symbol} 可用历史 K 线不足（需至少 25 根），暂无法执行左右侧分析")

        tech = self._technical.analyze(df)
        ind = tech["indicators"]

        def _last_val(key: str, default: float) -> float:
            arr = ind.get(key) or []
            for v in reversed(arr):
                if v is not None:
                    return float(v)
            return default

        closes = [float(x) for x in df["close"].to_list()]
        vols = [float(x) for x in df["volume"].to_list()]
        highs = [float(x) for x in df["high"].to_list()]
        lows = [float(x) for x in df["low"].to_list()]

        close = spot.price if (spot and spot.price > 0) else closes[-1]
        ma5 = _last_val("ma5", close)
        ma10 = _last_val("ma10", close)
        ma20 = _last_val("ma20", close)
        ma60 = _last_val("ma60", close)
        ma120 = _last_val("ma120", ma60)
        # FIX-08：使用真实 RSI(14) 而非借用 RSI(12)
        import numpy as np

        rsi14_series = self._technical._calc_rsi(np.asarray(closes, dtype=np.float64), 14)
        valid_rsi14 = [float(v) for v in rsi14_series if not np.isnan(v)]
        rsi14 = valid_rsi14[-1] if valid_rsi14 else _last_val("rsi12", 50.0)
        bias20 = _last_val("bias20", 0.0)
        atr14 = _last_val("atr14", close * 0.025)
        macd_dif = _last_val("macd_dif", 0.0)
        macd_dea = _last_val("macd_dea", 0.0)
        macd_hist = _last_val("macd_hist", 0.0)

        # 基础区间统计
        win60_high = max(highs[-60:]) if len(highs) >= 60 else max(highs)
        win60_low = min(lows[-60:]) if len(lows) >= 60 else min(lows)
        win20_high = max(highs[-20:]) if len(highs) >= 20 else max(highs)
        win20_low = min(lows[-20:]) if len(lows) >= 20 else min(lows)

        drawdown_60d = round((close - win60_high) / win60_high * 100.0, 2) if win60_high > 0 else 0.0
        ret_5d = round((close / closes[-6] - 1.0) * 100.0, 2) if len(closes) >= 6 and closes[-6] > 0 else 0.0
        ret_20d = round((close / closes[-21] - 1.0) * 100.0, 2) if len(closes) >= 21 and closes[-21] > 0 else 0.0

        # 相对强弱（对比沪深300 20日超额收益）
        bench_ret20 = 0.0
        if not csi300_df.is_empty() and len(csi300_df) >= 21:
            b_closes = [float(x) for x in csi300_df["close"].to_list()]
            if b_closes[-21] > 0:
                bench_ret20 = (b_closes[-1] / b_closes[-21] - 1.0) * 100.0
        rel_strength_20d = round(ret_20d - bench_ret20, 2)

        # 量能结构：盘中连续竞价按已交易分钟数线性折算全日预计量，与历史 20 日均量同量纲对比
        hist_vols_20 = vols[:-1][-20:] if len(vols) > 1 else vols[-20:]
        vol_ma20 = sum(hist_vols_20) / max(1, len(hist_vols_20))
        vol_ma5 = sum(vols[-5:]) / max(1, len(vols[-5:]))
        elapsed_min = trading_calendar.elapsed_trading_minutes()
        proj_today_vol = (
            vols[-1] * (240.0 / max(5, elapsed_min))
            if 0 < elapsed_min < 240 and spot is not None and spot.volume > 0
            else vols[-1]
        )
        vol_ratio_today = round(proj_today_vol / vol_ma20, 2) if vol_ma20 > 0 else 1.0
        vol_shrink_ratio = round(vol_ma5 / vol_ma20, 2) if vol_ma20 > 0 else 1.0

        # MA20 斜率（近5日变化%）
        ma20_series = ind.get("ma20", [])
        ma20_prev5 = next((float(x) for x in reversed(ma20_series[:-5]) if x is not None), ma20)
        ma20_slope_pct = round((ma20 - ma20_prev5) / ma20_prev5 * 100.0, 2) if ma20_prev5 else 0.0

        # ---------------------------------------------------------------------
        # 1. 左侧交易视角评估（安全边际 + 缩量企稳 + 防接飞刀熔断）
        # ---------------------------------------------------------------------
        left_factors: list[dict[str, Any]] = []

        # 因子 A：回撤深度（60日回撤 15%~35% 具备较好赔率，过小无安全边际）
        dd_abs = abs(drawdown_60d)
        f_drawdown = min(100.0, max(10.0, dd_abs * 3.4)) if drawdown_60d < 0 else 12.0
        left_factors.append(
            {
                "name": "60日回撤安全边际",
                "value": f"{drawdown_60d:.2f}%",
                "score": round(f_drawdown, 1),
                "status": "达标" if dd_abs >= 12.0 else "偏浅",
            }
        )

        # 因子 B：超跌指标（RSI14 < 40 & BIAS20 < -4%）
        f_oversold = max(0.0, min(100.0, (62.0 - rsi14) * 2.2 + max(0.0, -bias20) * 4.0))
        left_factors.append(
            {
                "name": "超跌偏离 (RSI/BIAS20)",
                "value": f"RSI {rsi14:.1f} / BIAS {bias20:+.1f}%",
                "score": round(f_oversold, 1),
                "status": "超跌区" if rsi14 < 40 or bias20 < -5 else "中性",
            }
        )

        # 因子 C：地量缩量企稳特征（5日均量低于20日均量 0.85 倍视为抛压衰竭）
        f_shrink = max(10.0, min(100.0, (1.35 - vol_shrink_ratio) * 115.0))
        left_factors.append(
            {
                "name": "抛压衰竭 (缩量比)",
                "value": f"5日/20日均量 {vol_shrink_ratio:.2f}x",
                "score": round(f_shrink, 1),
                "status": "地量企稳" if vol_shrink_ratio <= 0.85 else "放量博弈",
            }
        )

        # 因子 D：距 60 日低点支撑距离
        dist_sup_pct = round((close - win60_low) / close * 100.0, 2) if close > 0 else 0.0
        f_support = max(10.0, min(100.0, 100.0 - dist_sup_pct * 4.5))
        left_factors.append(
            {
                "name": "关键支撑位贴近度",
                "value": f"距60日低点 +{dist_sup_pct:.1f}%",
                "score": round(f_support, 1),
                "status": "贴近支撑" if dist_sup_pct <= 6.0 else "远离支撑",
            }
        )

        # OPT-15：基本面估值与巨潮正式公告排雷扫描
        risk_radar, val_score = await self._score_left_valuation(
            symbol, spot, is_idx, is_etf, left_factors
        )

        # 【防接飞刀硬熔断规则（量价急跌 + 均线空头加速 + OPT-15 基本面/公告红灯一票否决）】
        tlr_pol = None
        pol_reg = getattr(self, "_policy", None)
        if pol_reg is not None:
            try:
                tlr_pol = pol_reg.get_policy("trend.left_right")
            except Exception:  # noqa: BLE001
                tlr_pol = None
        tlr_pol_cfg = typed_policy(tlr_pol, TrendLeftRightPolicy)
        knife_ret_th = float(tlr_pol_cfg.knife_ret_5d_trigger)
        knife_slope_th = float(tlr_pol_cfg.knife_ma20_slope_trigger)

        knife_reasons: list[str] = []
        has_regulatory_block = (risk_radar or {}).get("risk_level") == "red"
        if has_regulatory_block:
            for rf in ((risk_radar or {}).get("red_flags") or ["近期有高风险警示"])[:2]:
                knife_reasons.append(f"公告/基本面红灯熔断：{rf}")
        if ret_5d <= knife_ret_th and vol_ratio_today >= 1.15:
            knife_reasons.append(f"近5日急跌 {ret_5d:.1f}% 且今日放量（{vol_ratio_today:.2f}x），恐慌盘尚未出清")
        if ma20_slope_pct <= knife_slope_th and close < ma5 < ma10 < ma20:
            knife_reasons.append(f"均线空头加速发散（MA20五日斜率 {ma20_slope_pct:.2f}%）")
        if rsi14 < 26 and close < lows[-2]:
            knife_reasons.append("日线仍在不断创新低，尚未出现止跌阳线或底背离确认")

        knife_risk = len(knife_reasons) > 0
        if not is_idx:
            from app.engines.evolution.ledger import observe
            fixed = len(knife_reasons) - int(ret_5d <= knife_ret_th and vol_ratio_today >= 1.15)
            fixed -= int(ma20_slope_pct <= knife_slope_th and close < ma5 < ma10 < ma20)
            await observe(pol_reg, "trend.left_right", [(symbol, "trend", dict(
                w_left_drawdown=f_drawdown, w_left_oversold=f_oversold, w_left_shrink=f_shrink,
                w_left_support=f_support, w_left_valuation=val_score, ret=ret_5d, volume=vol_ratio_today,
                slope=ma20_slope_pct, descending=bool(close < ma5 < ma10 < ma20), fixed=bool(fixed),
            ))])
        # 支持 PolicyRegistry `trend.left_right` 可演化左侧五维权重
        w_dd = float(tlr_pol_cfg.w_left_drawdown)
        w_ov = float(tlr_pol_cfg.w_left_oversold)
        w_sh = float(tlr_pol_cfg.w_left_shrink)
        w_sp = float(tlr_pol_cfg.w_left_support)
        w_vl = float(tlr_pol_cfg.w_left_valuation)
        w_lsum = (w_dd + w_ov + w_sh + w_sp + w_vl) or 1.0
        raw_left = (
            f_drawdown * w_dd
            + f_oversold * w_ov
            + f_shrink * w_sh
            + f_support * w_sp
            + val_score * w_vl
        ) / w_lsum
        left_score = round(min(42.0, raw_left) if knife_risk else max(5.0, min(96.0, raw_left)), 1)

        left_action, safety_level = _left_side_guidance(
            knife_risk, left_score, win60_low, win20_low
        )

        # ---------------------------------------------------------------------
        # 2. 右侧交易视角评估（均线多头 + 突破 + RPS相对强弱 + ATR风控）
        # ---------------------------------------------------------------------
        right_factors, ma_pts, f_macd = _right_trend_factors(
            close, ma5, ma10, ma20, ma60, macd_dif, macd_dea, macd_hist
        )

        # 因子 C：20日超额相对强弱（RPS 代理）
        f_rps = max(10.0, min(100.0, 50.0 + rel_strength_20d * 3.8))
        right_factors.append(
            {
                "name": "相对大盘强弱 (vs 沪深300)",
                "value": f"20日超额 {rel_strength_20d:+.2f}%",
                "score": round(f_rps, 1),
                "status": "领涨主线" if rel_strength_20d >= 4.0 else ("同步大盘" if rel_strength_20d >= -3.0 else "跑输大盘"),
            }
        )

        # 因子 D：关键阻力突破与量能确认
        dist_break_pct = round((close - win20_high) / win20_high * 100.0, 2) if win20_high > 0 else 0.0
        f_break = max(12.0, min(100.0, 88.0 + dist_break_pct * 4.5 + (12.0 if vol_ratio_today >= 1.2 and close > ma20 else 0.0)))
        right_factors.append(
            {
                "name": "20日平台突破确认",
                "value": f"距20日高点 {dist_break_pct:+.1f}% · 量比 {vol_ratio_today:.2f}x",
                "score": round(f_break, 1),
                "status": "逼近/突破" if dist_break_pct >= -3.0 else "箱体下方",
            }
        )

        right_score = round(
            max(5.0, min(98.0, ma_pts * 0.32 + f_macd * 0.24 + f_rps * 0.24 + f_break * 0.20)), 1
        )

        # 基于 ATR14 自动测算右侧止损、目标位与盈亏比（接入 PolicyRegistry right_atr_stop_mult）
        right_atr_mult = float(tlr_pol.right_atr_stop_mult if tlr_pol is not None else 2.0)
        stop_loss = round(max(win20_low * 0.99, close - right_atr_mult * atr14), 3 if is_etf else 2)
        if stop_loss <= 0 or stop_loss >= close:
            stop_loss = round(close * 0.94, 3 if is_etf else 2)
        # 目标位锚定 ATR 波段空间；仅在 60 日高点距现价处于合理波段区间（<= 现价 × 1.45）时引用 win60_high × 1.05，
        # 避免深跌空头股把数月前高位套牢前高当作短中期目标、虚增 20:1 以上理论盈亏比
        atr_target = close + 3.2 * atr14
        if close > 0 and win60_high <= close * 1.45:
            target_price = round(max(win60_high * 1.05, atr_target), 3 if is_etf else 2)
        else:
            near_target = min(win20_high, close * 1.35) if win20_high > close else atr_target
            target_price = round(max(atr_target, near_target), 3 if is_etf else 2)
        risk = max(0.001, close - stop_loss)
        reward = max(0.0, target_price - close)
        rr_ratio = round(reward / risk, 2)

        if has_regulatory_block:
            trend_stage = "公告/基本面红灯"
            right_action = "风险红灯优先，技术分数只描述趋势，不代表满足右侧开仓条件。"
        elif right_score >= 72.0:
            trend_stage = "右侧多头主升"
            right_action = f"右侧趋势确立：顺势依托 MA10({ma10:.2f})/MA20({ma20:.2f}) 持有或回踩低吸，硬止损设于 {stop_loss:.2f}（盈亏比 {rr_ratio}:1）。"
        elif right_score >= 52.0:
            trend_stage = "右侧蓄势待突破"
            right_action = f"趋势处于修复蓄势期，等待放量有效站稳 20 日高点 {win20_high:.2f} 后确认右侧加仓信号。"
        else:
            trend_stage = "空头/弱势结构"
            right_action = "尚未形成均线多头与动量共振，不满足右侧顺势交易入场标准。"

        # ---------------------------------------------------------------------
        # 3. 双视角综合结论与 6 维雷达对照数据
        # ---------------------------------------------------------------------
        verdict, verdict_detail = _reconcile_side_scores(
            has_regulatory_block, knife_risk, left_score, right_score
        )

        radar = [
            {"axis": "回撤安全边际", "value": round(f_drawdown, 1), "side": "left"},
            {"axis": "超跌偏离度", "value": round(f_oversold, 1), "side": "left"},
            {"axis": "缩量企稳度", "value": round(f_shrink, 1), "side": "left"},
            {"axis": "均线多头度", "value": float(ma_pts), "side": "right"},
            {"axis": "动量强弱(RPS)", "value": round(f_rps, 1), "side": "right"},
            {"axis": "平台突破确认", "value": round(f_break, 1), "side": "right"},
        ]

        # OPT-19：默认按 50 万参考本金与 1.5% 单笔风控预算生成「以损定仓」测算预览
        position_sizing: dict[str, Any] | None = None
        if not knife_risk and not is_idx and close > 0 and 0 < stop_loss < close:
            try:
                position_sizing = RiskRadarEngine.calculate_position_size(
                    capital=500_000.0,
                    risk_pct=1.5,
                    raw_symbol=symbol,
                    entry_price=close,
                    stop_loss_price=stop_loss,
                    target_price=target_price,
                )
            except Exception:  # noqa: BLE001
                position_sizing = None

        order_book, quote_ts, has_live_price, bar_date, quote_session_date = _quote_session_info(
            spot, df
        )
        result = {
            "symbol": symbol,
            "name": name,
            "theme": theme,
            "source": (spot.source or source) if has_live_price else "local_daily_bars",
            "price_session": quote_session_date if has_live_price else bar_date,
            "price_timestamp": quote_ts.isoformat() if quote_ts else None,
            "price_basis": "raw_quote" if has_live_price and quote_ts else ("unknown" if has_live_price else "qfq_close"),
            "price": close,
            "pct_chg": spot.pct_chg if spot else (round((closes[-1] / closes[-2] - 1.0) * 100.0, 2) if len(closes) >= 2 and closes[-2] > 0 else 0.0),
            "verdict": verdict,
            "verdict_detail": verdict_detail,
            "left_side": {
                "score": left_score,
                "safety_level": safety_level,
                "knife_risk_triggered": knife_risk,
                "knife_warnings": knife_reasons,
                "key_support": round(win60_low, 3 if is_etf else 2),
                "action_plan": left_action,
                "factors": left_factors,
            },
            "right_side": {
                "score": right_score,
                "trend_stage": trend_stage,
                "breakout_level": round(win20_high, 3 if is_etf else 2),
                "atr14": round(atr14, 3),
                "stop_loss_price": stop_loss,
                "target_price": target_price,
                "risk_reward_ratio": rr_ratio,
                "action_plan": right_action,
                "factors": right_factors,
            },
            "metrics": {
                "ma5": round(ma5, 3 if is_etf else 2),
                "ma20": round(ma20, 3 if is_etf else 2),
                "ma60": round(ma60, 3 if is_etf else 2),
                "ma120": round(ma120, 3 if is_etf else 2),
                "rsi14": round(rsi14, 1),
                "bias20": round(bias20, 2),
                "ret_5d": ret_5d,
                "ret_20d": ret_20d,
                "drawdown_60d": drawdown_60d,
                "rel_strength_20d": rel_strength_20d,
            },
            "radar": radar,
            "risk_radar": risk_radar,
            "position_sizing": position_sizing,
            "order_book": order_book,
        }

        # v4.1 静默记录左右侧明确买点信号至统一决策台账（非指数且未触发飞刀红灯）
        pm = getattr(self, "_postmortem", None)
        if (
            pm is not None
            and not is_idx
            and not knife_risk
            and close > 0
            and verdict in ("左侧高赔率潜伏", "右侧趋势优选", "左右侧共振切换点")
        ):
            try:
                now_cn = datetime.now(CN_TZ)
                scode = (
                    "left_dip"
                    if verdict == "左侧高赔率潜伏"
                    else ("right_trend" if verdict == "右侧趋势优选" else "dual_resonance")
                )
                await pm.record_decision(
                    trade_date=(result["price_session"] or now_cn.date().isoformat())[:10],
                    triggered_at=now_cn.strftime("%H:%M:%S"),
                    source_engine="trend_sides",
                    strategy_code=scode,
                    strategy_name=f"左右侧·{verdict}",
                    symbol=symbol,
                    name=name,
                    theme=theme,
                    direction="buy",
                    verdict_label=verdict,
                    confidence_score=round(max(float(left_score), float(right_score)), 1),
                    ref_price=float(close),
                    entry_low=round(win60_low, 3 if is_etf else 2) if scode == "left_dip" else round(ma20, 3 if is_etf else 2),
                    entry_high=float(close),
                    stop_loss_price=stop_loss,
                    target_price=target_price,
                    reasons=[verdict_detail, right_action if scode != "left_dip" else left_action],
                    context_snapshot={
                        "left_score": left_score,
                        "right_score": right_score,
                        "trend_stage": trend_stage,
                        "safety_level": safety_level,
                        "bias20": round(bias20, 2),
                        "rsi14": round(rsi14, 1),
                        "rr_ratio": rr_ratio,
                    },
                )
            except Exception:  # noqa: BLE001
                pass

        return result

    async def _score_left_valuation(
        self, symbol, spot, is_idx, is_etf, left_factors: list[dict[str, Any]]
    ):
        risk_radar: dict[str, Any] | None = None
        if self._risk is not None:
            try:
                risk_radar = await self._risk.scan_stock_risk(symbol, spot=spot)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"左右侧排雷雷达扫描跳过 [{symbol}]: {exc}")

        val_pe = (
            spot.pe_ttm
            if (spot and spot.pe_ttm is not None)
            else ((risk_radar or {}).get("valuation", {}).get("pe_ttm"))
        )
        val_pb = (
            spot.pb
            if (spot and spot.pb is not None)
            else ((risk_radar or {}).get("valuation", {}).get("pb"))
        )
        val_score = 55.0
        if val_pe is not None or val_pb is not None:
            pe_str = f"PE {val_pe:.1f}" if val_pe is not None else "PE —"
            pb_str = f"PB {val_pb:.2f}" if val_pb is not None else "PB —"
            val_pct_info: dict[str, Any] = {}
            if self._lake is not None and not is_idx and not is_etf:
                try:
                    val_pct_info = await self._lake.run_async(
                        lambda: self._lake.get_valuation_percentile(
                            symbol, current_pe=val_pe, current_pb=val_pb, lookback_days=1250
                        )
                    )
                except Exception:  # noqa: BLE001
                    val_pct_info = {}

            pe_pct = val_pct_info.get("pe_percentile")
            pb_pct = val_pct_info.get("pb_percentile")
            pct_list = [x for x in (pe_pct, pb_pct) if x is not None]

            if val_pe is not None and val_pe < 0:
                val_score = 20.0
                val_status = "亏损警示"
                val_display = f"{pe_str} / {pb_str}"
            elif pct_list:
                # 优先按近 5 年历史估值分位打分（消除银行与科技股静态 PE 阈值一刀切偏差）
                avg_pct = sum(pct_list) / len(pct_list)
                val_score = round(max(15.0, min(95.0, 100.0 - avg_pct * 0.85)), 1)
                val_status = (
                    "历史低估安全垫"
                    if avg_pct <= 25.0
                    else ("历史高位估值" if avg_pct >= 80.0 else "历史中性分位")
                )
                pct_note = f"历史分位 {avg_pct:.0f}%({val_pct_info.get('sample_days', 0)}日)"
                val_display = f"{pe_str} / {pb_str} · {pct_note}"
            else:
                if val_pe is not None and 0 < val_pe <= 22.0:
                    val_score = 86.0 if (val_pb is not None and 0 < val_pb <= 1.8) else 80.0
                elif val_pb is not None and 0 < val_pb <= 1.2:
                    val_score = 76.0
                else:
                    val_score = 55.0
                val_status = "低估安全垫(绝对)" if val_score >= 75 else "常规估值(绝对)"
                val_display = f"{pe_str} / {pb_str}"

            left_factors.append(
                {
                    "name": "基本面估值水位",
                    "value": val_display,
                    "score": val_score,
                    "status": val_status,
                }
            )
        return risk_radar, val_score

    # =========================================================================
    # 内部数据加载与指标核算辅助
    # =========================================================================
    async def _load_bars_safe(self, symbol: str, is_index: bool, limit: int = 260) -> pl.DataFrame:
        """优先命中 DuckDB 本地数据湖，不足时通过 MarketSync 自动增量补齐（单标的 8 秒超时保护）。"""
        try:
            df, _ = await asyncio.wait_for(
                self._market_sync.ensure_daily_bars(
                    symbol=symbol,
                    lookback_days=max(400, int(limit * 1.7)),
                    limit=limit,
                    adjust="qfq",
                ),
                timeout=8.0,
            )
            return df
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"加载 {symbol} 历史日线失败: {exc}")
            return await self._lake.run_async(
                lambda: self._lake.get_daily_bars(symbol, limit=limit, is_index=is_index)
            )

    @staticmethod
    def _classify_index_trend(symbol: str, name: str, df: pl.DataFrame) -> dict[str, Any]:
        """根据 MA20/60/120/250 排列与斜率判定指数所处趋势周期阶段。"""
        if df.is_empty() or len(df) < 20:
            return {
                "symbol": symbol,
                "name": name,
                "close": 0.0,
                "pct_chg": 0.0,
                "ret_5d": 0.0,
                "ret_20d": 0.0,
                "ma20": 0.0,
                "ma60": 0.0,
                "ma120": 0.0,
                "ma250": 0.0,
                "above_ma20": False,
                "above_ma60": False,
                "above_ma250": False,
                "phase": "数据同步中",
                "bias20": 0.0,
            }

        closes = [float(x) for x in df["close"].to_list()]
        close = closes[-1]
        prev = closes[-2] if len(closes) >= 2 else close
        pct = round((close - prev) / prev * 100.0, 2) if prev > 0 else 0.0
        ret_5d = round((close / closes[-6] - 1.0) * 100.0, 2) if len(closes) >= 6 else 0.0
        ret_20d = round((close / closes[-21] - 1.0) * 100.0, 2) if len(closes) >= 21 else 0.0

        def _sma(n: int) -> float:
            seg = closes[-n:] if len(closes) >= n else closes
            return round(sum(seg) / len(seg), 2)

        ma20, ma60, ma120, ma250 = _sma(20), _sma(60), _sma(120), _sma(250)
        bias20 = round((close - ma20) / ma20 * 100.0, 2) if ma20 > 0 else 0.0

        if close > ma20 > ma60 and ret_20d > 1.5:
            phase = "高位派发期" if bias20 >= 6.5 else "上升趋势期"
        elif close < ma20 < ma60 and ret_20d < -2.0:
            phase = "吸筹筑底期" if bias20 <= -5.5 and ret_5d > -1.0 else "下跌趋势期"
        elif close >= ma60 and close < ma20:
            phase = "高位派发期" if ret_20d < -3.0 else "震荡整理期"
        elif close >= ma20 and ma20 <= ma60:
            phase = "吸筹筑底期"
        else:
            phase = "震荡整理期"

        return {
            "symbol": symbol,
            "name": name,
            "close": round(close, 2),
            "pct_chg": pct,
            "ret_5d": ret_5d,
            "ret_20d": ret_20d,
            "ma20": ma20,
            "ma60": ma60,
            "ma120": ma120,
            "ma250": ma250,
            "above_ma20": close >= ma20,
            "above_ma60": close >= ma60,
            "above_ma250": close >= ma250,
            "phase": phase,
            "bias20": bias20,
        }


def _left_side_guidance(knife_risk, left_score, win60_low, win20_low):
    if knife_risk:
        left_action = (
            "触发防接飞刀熔断：严禁急跌放量阶段盲目抄底，等待缩量横盘 3 日或放量止跌底分型确认。"
        )
        safety_level = "高风险（熔断拦截）"
    elif left_score >= 68.0:
        left_action = f"左侧赔率进入关注区：可在 {win60_low:.2f} ~ {win20_low:.2f} 支撑带分 3 批网格潜伏，跌破 {win60_low * 0.96:.2f} 无条件止损。"
        safety_level = "较高安全边际"
    elif left_score >= 48.0:
        left_action = "安全边际中等，建议小仓位观察回踩关键均线承接，不急于重仓左侧抄底。"
        safety_level = "中等安全边际"
    else:
        left_action = "当前价格未进入左侧深跌价值区，不具备高赔率左侧潜伏条件。"
        safety_level = "偏低（非左侧区）"
    return left_action, safety_level


def _right_trend_factors(close, ma5, ma10, ma20, ma60, macd_dif, macd_dea, macd_hist):
    right_factors: list[dict[str, Any]] = []

    # 因子 A：均线多头排列结构
    ma_pts = 0
    if close > ma5:
        ma_pts += 20
    if ma5 > ma10:
        ma_pts += 20
    if ma10 > ma20:
        ma_pts += 25
    if close > ma60:
        ma_pts += 20
    if ma20 > ma60:
        ma_pts += 15
    right_factors.append(
        {
            "name": "均线多头排列",
            "value": f"MA5 {ma5:.2f} / MA20 {ma20:.2f} / MA60 {ma60:.2f}",
            "score": float(ma_pts),
            "status": "多头排列" if ma_pts >= 80 else ("震荡缠绕" if ma_pts >= 45 else "空头压制"),
        }
    )

    # 因子 B：趋势动量（MACD 零轴上方与红柱扩张）
    f_macd = 30.0
    if macd_dif > 0 and macd_dea > 0:
        f_macd += 35.0
    elif macd_dif > macd_dea:
        f_macd += 20.0
    if macd_hist > 0:
        f_macd += 25.0
    if macd_dif < 0 and macd_hist < 0:
        f_macd = 18.0
    f_macd = min(100.0, f_macd)
    right_factors.append(
        {
            "name": "MACD 趋势动量",
            "value": f"DIF {macd_dif:.3f} / 柱 {macd_hist:+.3f}",
            "score": round(f_macd, 1),
            "status": "零轴多头"
            if macd_dif > 0 and macd_hist >= 0
            else ("金叉修复" if macd_hist > 0 else "空头弱势"),
        }
    )
    return right_factors, ma_pts, f_macd


def _reconcile_side_scores(has_regulatory_block, knife_risk, left_score, right_score):
    if knife_risk:
        verdict = "红灯风险回避" if has_regulatory_block else "防飞刀观望期"
        verdict_detail = "已触发风险熔断，左右侧均不满足开仓条件。"
    elif right_score >= 70.0 and left_score < 55.0:
        verdict = "右侧趋势优选"
        verdict_detail = "量价与均线处于多头右侧通道，宜遵循趋势跟踪与移动止损纪律，不猜顶。"
    elif left_score >= 65.0 and not knife_risk and right_score < 55.0:
        verdict = "左侧高赔率潜伏"
        verdict_detail = "回撤与超跌安全边际显现且抛压趋缓，适合分批低吸潜伏，静待右侧放量拐点。"
    elif right_score >= 58.0 and left_score >= 55.0 and not knife_risk:
        verdict = "左右侧共振切换点"
        verdict_detail = "刚走出底部缩量区并初步确立多头拐点，赔率与胜率兼具，重点跟踪量能持续性。"
    else:
        verdict = "中性震荡观察"
        verdict_detail = "价格处于箱体中枢区间，上方有阻、下方安全边际一般，建议等待方向选择。"
    return verdict, verdict_detail


def _quote_session_info(spot, df):
    order_book: dict[str, Any] | None = None
    if spot and (spot.bids or spot.asks):
        order_book = {
            "bids": [{"price": lv.price, "volume_lots": lv.volume_lots} for lv in spot.bids],
            "asks": [{"price": lv.price, "volume_lots": lv.volume_lots} for lv in spot.asks],
            "committee_ratio": spot.committee_ratio,
            "outer_vol": spot.outer_vol,
            "inner_vol": spot.inner_vol,
        }

    quote_ts = getattr(spot, "exchange_timestamp", None) if spot and spot.price > 0 else None
    if quote_ts is not None and quote_ts.tzinfo is None:
        quote_ts = None
    has_live_price = bool(spot and spot.price > 0)
    bar_date = str(df["trade_date"][-1])[:10] if "trade_date" in df.columns else None
    quote_session_date: str | None = None
    if quote_ts is not None:
        q_d = quote_ts.astimezone(CN_TZ).date()
        if not trading_calendar.is_trading_day(q_d):
            q_d = trading_calendar.last_trading_day(q_d)
        quote_session_date = q_d.isoformat()
    return order_book, quote_ts, has_live_price, bar_date, quote_session_date
