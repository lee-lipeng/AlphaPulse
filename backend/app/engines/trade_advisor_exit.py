from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np

else:
    np = lazy_module("numpy")
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.technical import TechnicalEngine
from app.engines.universe import compute_adaptive_vwap
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    Security,
    SecurityConcept,
)

from .trade_advisor_common import resolve_macro_style


class TradeAdvisorEngineExitMixin:
    @staticmethod
    def evaluate_single_position_exit(
        *,
        pos: dict[str, Any],
        quote: QuoteSnapshot | None,
        df: Any,
        was_prev_limit_up: bool,
        red_announcement: str | None,
        session: str,
        trailing_trigger_pct: float = 15.0,
        atr_stop_multiplier: float = 2.0,
        trailing_drawdown_pct: float = 5.0,
        default_stop_loss_pct: float = -6.0,
        as_of_date: str | None = None,
    ) -> dict[str, Any]:
        """单只持仓四维卖点、初始硬止损建议与移动止盈锁确定性评估（纯函数，便于单测全覆盖）。"""
        sym = pos["symbol"]
        board = normalize_symbol(sym).board
        digits = 3 if board == MarketBoard.ETF else 2
        avg_cost = float(pos.get("avg_cost") or 0.0)
        mkt_px = float(quote.price) if (quote and quote.price > 0) else float(pos.get("market_price") or avg_cost)
        pnl_pct = round((mkt_px / avg_cost - 1.0) * 100.0, 2) if avg_cost > 0 else 0.0
        opened_at = str(pos.get("opened_at") or "").strip()[:10]

        # 确定评估基准日，用于严格区分建仓当日与建仓次日，杜绝建仓当日买入前盘中高点的前视偏差
        ref_today = (as_of_date or "").strip()[:10]
        if not ref_today and quote is not None and getattr(quote, "updated_at", None) is not None:
            try:
                ref_today = quote.updated_at.strftime("%Y-%m-%d")
            except Exception:  # noqa: BLE001
                ref_today = ""

        # 建仓以来峰值基线：默认仅锚定成本与现价，避免无建仓时间精确到分钟时误把买前高点当浮盈
        peak_px = max(avg_cost, mkt_px)
        atr14 = mkt_px * 0.03 if mkt_px > 0 else 0.1
        bias5 = 0.0
        ma5 = mkt_px
        has_long_upper_shadow = False

        if df is not None and not df.is_empty():
            rows = df.to_dicts()
            closes = np.asarray([float(r["close"]) for r in rows], dtype=np.float64)
            highs = np.asarray([float(r["high"]) for r in rows], dtype=np.float64)
            lows = np.asarray([float(r["low"]) for r in rows], dtype=np.float64)
            if not ref_today:
                last_td = str(rows[-1].get("trade_date") or "").strip()[:10]
                if last_td:
                    ref_today = last_td
            if len(closes) >= 5:
                ma5 = float(np.mean(closes[-5:]))
                if ma5 > 0:
                    bias5 = round((mkt_px - ma5) / ma5 * 100.0, 2)
            if len(closes) >= 3:
                atr_arr = TechnicalEngine._calc_atr(highs, lows, closes, min(14, len(closes) - 1))
                if len(atr_arr) > 0 and not np.isnan(float(atr_arr[-1])):
                    atr14 = float(atr_arr[-1])
            # 仅当存在明确建仓日时才回溯持仓期日线峰值：
            # - 建仓次日及之后（td > opened_at）完整持有全天，计入 high；
            # - 建仓当日（td == opened_at 且已收盘）仅参考 close，禁止使用当日盘中 high 防止低吸被早盘高点误判浮盈。
            if opened_at:
                for r in rows:
                    td = str(r.get("trade_date") or "").strip()[:10]
                    if not td or td < opened_at:
                        continue
                    if td > opened_at:
                        peak_px = max(peak_px, float(r.get("high") or 0.0))
                    elif not ref_today or td < ref_today:
                        peak_px = max(peak_px, float(r.get("close") or 0.0))

        # 实时 quote.high 仅在已过建仓日（或无日线样本的纯快照场景）才计入持仓峰值，防止当日低吸被早盘高点误触发
        if quote and quote.high > 0:
            if (opened_at and ref_today and ref_today > opened_at) or (not opened_at and df is None):
                peak_px = max(peak_px, float(quote.high))

        if quote and quote.high > 0 and quote.low > 0 and quote.high > quote.low:
            body_top = max(quote.open if quote.open > 0 else mkt_px, mkt_px)
            upper_shadow = quote.high - body_top
            if upper_shadow / max(quote.high - quote.low, 1e-4) >= 0.45 and quote.pct_chg > 0:
                has_long_upper_shadow = True

        max_pnl_pct = round((peak_px / avg_cost - 1.0) * 100.0, 2) if avg_cost > 0 else pnl_pct

        # 计算初始硬止损建议（严格低于成本线）以及移动保本止盈锁 / 追踪止盈线（ADVICE-02 规则 3）
        trail_trig_pct = float(trailing_trigger_pct)
        breakeven_trig_pct = max(4.0, round(trail_trig_pct * 0.47, 1))
        atr_mult_trail = float(atr_stop_multiplier)

        suggested_stop_loss: float | None = None
        if avg_cost > 0:
            pct_floor = avg_cost * (1.0 + max(-10.0, min(-3.0, float(default_stop_loss_pct))) / 100.0)
            atr_floor = avg_cost - atr_mult_trail * atr14
            raw_init_stop = max(pct_floor, atr_floor)
            raw_init_stop = min(raw_init_stop, avg_cost * 0.97)
            if raw_init_stop > 0:
                suggested_stop_loss = round(raw_init_stop, digits)

        breakeven_stop = round(avg_cost * 1.012, digits) if avg_cost > 0 else None
        trailing_stop: float | None = None
        stop_mode = "initial"
        stop_mode_label = "初始预设止损"
        user_stop = float(pos["stop_loss"]) if (pos.get("stop_loss") is not None and float(pos["stop_loss"]) > 0) else None
        recommended_stop: float | None = user_stop

        if max_pnl_pct >= trail_trig_pct and avg_cost > 0:
            dd_stop = peak_px * (1.0 - max(2.0, float(trailing_drawdown_pct)) / 100.0)
            atr_stop = peak_px - atr_mult_trail * atr14
            trailing_stop = round(max(avg_cost * 1.012, atr_stop, dd_stop), digits)
            recommended_stop = max(user_stop or 0.0, trailing_stop)
            stop_mode = "trailing_atr"
            if dd_stop >= atr_stop and dd_stop > avg_cost * 1.012:
                stop_mode_label = f"高点回撤移动止盈（峰值 ¥{peak_px:.{digits}f}，曾浮盈+{max_pnl_pct:.1f}%）"
            else:
                stop_mode_label = f"ATR移动追踪止盈（峰值 ¥{peak_px:.{digits}f}，曾浮盈+{max_pnl_pct:.1f}%）"
        elif max_pnl_pct >= breakeven_trig_pct and breakeven_stop is not None:
            trailing_stop = breakeven_stop
            recommended_stop = max(user_stop or 0.0, breakeven_stop)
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
            compute_adaptive_vwap(mkt_px, quote.volume, quote.amount, quote.low, quote.high)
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
        stop_breached = bool(recommended_stop is not None and mkt_px > 0 and mkt_px <= recommended_stop)
        if stop_breached and recommended_stop is not None:
            line_kind = "预设硬止损线" if stop_mode == "initial" else "动态止盈保护线"
            alerts.append(
                {
                    "dimension": "trailing_stop_hit",
                    "priority": "P0",
                    "label": f"触及{stop_mode_label}",
                    "detail": f"现价 ¥{mkt_px:.{digits}f} 已跌破{line_kind} ¥{recommended_stop:.{digits}f}，执行锁定利润/风控离场",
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
        elif stop_mode in ("breakeven_lock", "trailing_atr") and not stop_breached and recommended_stop is not None:
            alerts.append(
                {
                    "dimension": "stop_raised",
                    "priority": "P2",
                    "label": f"已激活{stop_mode_label}",
                    "detail": f"建议将动态止盈保护上移至 ¥{recommended_stop:.{digits}f}，严防大幅浮盈坐过山车倒亏出局",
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
            "suggested_stop_loss": suggested_stop_loss,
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

        port_dates_sorted, exposures, beta_lookup = _factor_exposures(
            port_rets, factor_specs, macro_map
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


def _factor_exposures(port_rets: dict[str, float], factor_specs, macro_map):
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
                    "正敏感(顺风)"
                    if impact_per_step >= 0.15
                    else ("负敏感(承压)" if impact_per_step <= -0.15 else "低敏感")
                ),
            }
        )
    return port_dates_sorted, exposures, beta_lookup
