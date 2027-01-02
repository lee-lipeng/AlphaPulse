from __future__ import annotations

import asyncio
from datetime import datetime
from itertools import zip_longest
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.policy_bindings import typed_policy
from app.core.policy_models import IntradayStrategyMatrixPolicy
from app.core.symbol import MarketBoard, normalize_symbol, normalize_theme_name
from app.engines.sector_linkage_common import sector_flow_cache_key
from app.operations.scope import observing
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    IntradaySignalAction,
)
from app.strategies.intraday_base import IntradayStrategyContext

from .intraday_strategy_common import (
    ALL_INTRADAY_STRATEGIES,
    DEFENSIVE_ALLOWED_STRATEGIES,
    DIVERGENCE_ALLOWED_STRATEGIES,
    STRATEGY_META,
    _circ_mv_yi,
    gate_cache_lifetime,
)


class IntradayStrategyEngineOverviewMixin:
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
                policy = getattr(self, "_policy", None)
                config = getattr(policy, "adaptation", None)
                level = getattr(policy, "autonomy_level", None)
                regime = getattr(policy, "current_regime", None)
                res = await self._compute_overview_unlocked(
                    strategy_id=strategy_id, exclude_st=exclude_st, now=None
                )
                if (
                    config != getattr(policy, "adaptation", None)
                    or level != getattr(policy, "autonomy_level", None)
                    or regime != getattr(policy, "current_regime", None)
                ):
                    # 参数刚刚切换时，不让尚未完成的旧查询重新填充已失效的缓存。
                    return res
                ttl = 12.0 if trading_calendar.is_market_live() else 60.0
                lifetime = gate_cache_lifetime(res.get("gate") or {})
                await self._cache.set(cache_key, res, ttl_seconds=ttl, max_ttl_seconds=lifetime)
                # 保底快照最长 10 分钟，带盘中修正时仍受报价时间限制。
                if strategy_id is None:
                    await self._cache.set(
                        "intraday:gate:last",
                        {
                            "gate": res.get("gate"),
                            "theme_matrix": res.get("theme_matrix"),
                            "tilt_alert": res.get("tilt_alert"),
                        },
                        ttl_seconds=600.0,
                        max_ttl_seconds=lifetime,
                    )
                return res
        return await self._compute_overview_unlocked(
            strategy_id=strategy_id, exclude_st=exclude_st, now=now
        )

    async def capture_live_signals(self, now: datetime) -> int:
        """后台采样与页面读取分开，绕过只读缓存，按首次触发保留每个策略前十条信号。"""
        if observing.get() or not trading_calendar.is_market_live(now):
            return 0
        async with self._overview_lock:
            overview = await self._compute_overview_unlocked(now=now, capture_features=True)
            signals = [
                signal
                for group in overview["signals_by_strategy"].values()
                for signal in group[:10]
            ]
            return await self._persist_signal_logs(overview["trade_date"], signals, context=overview.get("_signal_context"))

    async def _compute_overview_unlocked(
        self,
        *,
        strategy_id: str | None = None,
        exclude_st: bool = True,
        now: datetime | None = None,
        capture_features: bool = False,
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
        (quotes, quote_src), (_, ind_map), sent_pack, dist, anom, macro, auction_data, pulse = (
            await asyncio.gather(
                self._universe.get_market_snapshot(),
                self._universe.get_name_and_industry_maps(),
                self._short_term.get_sentiment_and_ladder(exclude_st=exclude_st),
                self._universe.get_market_breadth_distribution(exclude_st=exclude_st),
                self._short_term.get_anomaly_and_capital_flow(now=dt),
                macro_basis_coro,
                self._short_term.get_auction_analysis(now=dt),
                self._index_snapshot(now),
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

        # 2. GATE-01 大盘红绿灯总闸门（V4 融入本地期权与中金所衍生品脉搏 + P1 四层全球宏观与事件护栏联动 + 盘中临盘覆写）
        deriv_pulse = await self._load_derivatives_pulse_safe()
        # 临盘覆写始终按当前北京时间自然日生效（支持盘前 08:30-09:25 预先设定当日进攻/防守覆写且不回弹）
        live_override = await self.get_live_override()
        bl_items = await self.list_blacklist()
        blacklisted_syms = {b["symbol"] for b in bl_items}
        today_cal_str = dt.date().isoformat()
        action_dates = list({td_str, today_cal_str})
        async with self._db.read_session() as sess:
            act_rows = (
                await sess.execute(
                    select(IntradaySignalAction).where(IntradaySignalAction.trade_date.in_(action_dates))
                )
            ).scalars().all()
        action_by_sig = {a.signal_id: a.action for a in act_rows}

        inputs: dict[str, Any] = {}
        if pulse and pulse.expires_at and pulse.expires_at <= (now or datetime.now(CN_TZ)).timestamp():
            pulse = None
        gate_status = self._evaluate_gate_from_inputs(
            sent_pack, dist, anom, macro, deriv=deriv_pulse, now=dt, observation=inputs,
            pulse=pulse,
        )
        if inputs and (capture_features or now is None) and trading_calendar.is_market_live(dt):
            from app.engines.evolution.ledger import observe
            await observe(self._policy, "intraday.regime_gate", [("000300.SH", "gate", inputs)])
        if not live_override.get("ignore_vix_discount"):
            gate_status = await self._apply_four_layer_overlay_safe(gate_status, now=dt)
        else:
            gate_status["vix_discount_ignored"] = True

        # 应用盘中人工临盘模式覆写（保留原始模型 mode/cap/headline 供复盘对照，消除多套仓位口径冲突）
        gate_status["model_mode"] = gate_status["mode"]
        model_cap_pct = int(gate_status.get("position_cap_pct") or 0)
        model_headline = str(gate_status.get("action_headline") or "")
        gate_status["model_position_cap_pct"] = model_cap_pct
        gate_status["model_headline"] = model_headline
        mode_cn_map = {
            "OFFENSIVE": "主升进攻局",
            "STRUCTURAL_DIVERGENCE": "结构分歧局",
            "DEFENSIVE_FREEZE": "退潮防守局",
        }
        ov_mode = str(live_override.get("gate_mode_override") or "auto")
        if ov_mode in ("OFFENSIVE", "STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE"):
            gate_status["mode"] = ov_mode
            gate_status["overridden"] = True
            if ov_mode == "OFFENSIVE":
                gate_status["allowed_strategies"] = list(ALL_INTRADAY_STRATEGIES)
                ov_cap = max(75, model_cap_pct)
            elif ov_mode == "STRUCTURAL_DIVERGENCE":
                gate_status["allowed_strategies"] = list(DIVERGENCE_ALLOWED_STRATEGIES)
                ov_cap = 50
            else:
                gate_status["allowed_strategies"] = list(DEFENSIVE_ALLOWED_STRATEGIES)
                ov_cap = 10
            gate_status["position_cap_pct"] = ov_cap
            gate_status["effective_position_cap_pct"] = ov_cap
            # 人工覆写生效后清空四层风控的旧上下修对比，防止与新上限并排打架
            gate_status["base_position_cap_pct"] = None
            ov_label = mode_cn_map.get(ov_mode, ov_mode)
            model_label = mode_cn_map.get(str(gate_status["model_mode"]), str(gate_status["model_mode"]))
            gate_status["action_headline"] = (
                f"盘中临盘覆写为【{ov_label}】：生效总仓位上限 ≤ {ov_cap}%，"
                f"已放行 {len(gate_status['allowed_strategies'])} 项策略"
                f"（模型原判：{model_label} {model_cap_pct}%，请严守单票止损纪律）"
            )
        elif live_override.get("unlock_strategies"):
            gate_status["allowed_strategies"] = list(ALL_INTRADAY_STRATEGIES)
            gate_status["overridden"] = True

        # 读取 PolicyRegistry 真实策略参数（彻底消除 10 个死参数脱节），并叠加临盘滑块覆盖
        policy_reg = getattr(self, "_policy", None)
        active_regime = policy_reg.current_regime if policy_reg is not None else "ALL"
        strat_policy = policy_reg.get_policy("intraday.strategy_matrix") if policy_reg is not None else None
        strat_policy_cfg = typed_policy(strat_policy, IntradayStrategyMatrixPolicy)
        signal_context = {}
        if capture_features:
            version = policy_reg.get_policy_meta("intraday.strategy_matrix", active_regime) if policy_reg else {}
            signal_context = {
                "regime": active_regime, "version_id": version.get("version_id"), "gate_score": gate_status.get("gate_score")
            }
        p_max_dist_vwap = float(
            live_override["max_dist_vwap_override"]
            if live_override.get("max_dist_vwap_override") is not None
            else strat_policy_cfg.max_dist_vwap_pct
        )
        p_w2s_min_open = float(strat_policy_cfg.w2s_min_open_pct)
        p_w2s_max_open = float(strat_policy_cfg.w2s_max_open_pct)
        p_w2s_min_ratio = float(strat_policy_cfg.w2s_min_auction_ratio_pct)
        p_vwap_min_above = float(strat_policy_cfg.vwap_min_above_ratio)
        p_tail_min_above = float(strat_policy_cfg.tail_min_above_vwap_ratio)
        p_tail_max_ret5m = float(strat_policy_cfg.tail_max_ret_5m)
        p_seal_decay_thr = float(strat_policy_cfg.seal_decay_alert_pct)
        p_t0_min_spread = float(strat_policy_cfg.t0_min_net_spread_pct)
        p_min_emit_conf = float(
            live_override["min_confidence_override"]
            if live_override.get("min_confidence_override") is not None
            else strat_policy_cfg.min_emit_confidence
        )

        # 通用前置排雷过滤（适用于 STRAT-01 ~ STRAT-06）：剔除 ST、停牌、面值 <1.5 元、公告红灯与全局黑名单
        eligible_quotes = _filter_eligible_quotes(quotes, exclude_st, blacklisted_syms, red_syms)

        pools_node = sent_pack.get("pools") or {}
        limit_up_pool: list[dict[str, Any]] = pools_node.get("limit_up") or []
        broken_pool: list[dict[str, Any]] = pools_node.get("broken") or []
        limit_down_pool: list[dict[str, Any]] = pools_node.get("limit_down") or []
        reg_by_sym: dict[str, dict[str, Any]] = {
            r["symbol"]: r for r in (sent_pack.get("regulatory_watch") or [])
        }
        # 融合「短线板块双口径概念+行业资金流缓存」与「盘中异动资金流」，避免细分概念题材主力净流落空
        sector_flow_map: dict[str, float] = {}
        stock_flow_map: dict[str, float] = {}
        flow_key = sector_flow_cache_key(dt)
        dual_cached = await self._cache.get(flow_key) or await self._cache.get(f"{flow_key}:em_sticky")
        if isinstance(dual_cached, tuple) and len(dual_cached) >= 2:
            for ds in (dual_cached[0] or []):
                k = normalize_theme_name(str(ds.get("theme") or ""))
                val = float(ds.get("main_net_inflow") or 0.0)
                if k and val != 0.0 and k not in sector_flow_map:
                    sector_flow_map[k] = val
            if isinstance(dual_cached[1], dict):
                for sym_k, sf_obj in dual_cached[1].items():
                    v = float((sf_obj or {}).get("main_net_inflow") or 0.0)
                    if v != 0.0:
                        stock_flow_map[str(sym_k)] = v
        for s in (anom.get("sector_flows") or []):
            k = normalize_theme_name(str(s.get("theme") or ""))
            val = float(s.get("main_net_inflow") or 0.0)
            if k and (val != 0.0 or k not in sector_flow_map):
                sector_flow_map[k] = val
        for bucket_key in ("inflow_top", "outflow_top", "divergences"):
            for item in (anom.get(bucket_key) or []):
                sym_k = str(item.get("symbol") or "")
                val = float(item.get("main_net_inflow") or 0.0)
                if sym_k and val != 0.0 and sym_k not in stock_flow_map:
                    stock_flow_map[sym_k] = val
        # 补充热缓存的完整全市场个股主力净流（如已抓取），用于细分概念成分股聚合真实主力净流
        raw_cap_bundle = await self._cache.get("short_term:real_capital_flows")
        if isinstance(raw_cap_bundle, tuple) and len(raw_cap_bundle) >= 3:
            for item in (*(raw_cap_bundle[1] or []), *(raw_cap_bundle[2] or [])):
                sym_k = str(item.get("symbol") or "")
                val = float(item.get("main_net_inflow") or 0.0)
                if sym_k and val != 0.0 and sym_k not in stock_flow_map:
                    stock_flow_map[sym_k] = val

        # 统一批量准备高频候选日线上下文（单次 DuckDB 窗口查询，绝不循环逐票拉外网）
        pre_cand_syms = _daily_context_symbols(
            prev_lu_map, recent_6d_high, held_syms, eligible_quotes, micro_map, quote_map
        )

        daily_ctx = await self._lake.run_read_async(
            self._compute_daily_metrics_batch, list(pre_cand_syms), eff_td
        )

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
            stock_flow_map=stock_flow_map,
            dt=dt,
        )

        ctx = IntradayStrategyContext(
            td_str, dt, gate_status["mode"], gate_status, eligible_quotes, micro_map, ind_map, concept_map, daily_ctx, theme_matrix,
            policy_params=strat_policy.model_dump() if hasattr(strat_policy, "model_dump") else {},
        )
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                locked_themes=locked_themes,
                max_dist_vwap_pct=p_max_dist_vwap,
                eligible_quotes=eligible_quotes,
                micro_map=micro_map,
                ind_map=ind_map,
                concept_map=concept_map,
                prev_lu_map=prev_lu_map,
                daily_ctx=daily_ctx,
        )
        s1_signals = await self.strategies.run("strat_01_leader_arb", ctx)
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                auction_data=auction_data,
                eligible_quotes=eligible_quotes,
                micro_map=micro_map,
                ind_map=ind_map,
                reg_by_sym=reg_by_sym,
                max_dist_vwap_pct=p_max_dist_vwap,
                w2s_min_open_pct=p_w2s_min_open,
                w2s_max_open_pct=p_w2s_max_open,
                w2s_min_auction_ratio_pct=p_w2s_min_ratio,
        )
        s2_signals = await self.strategies.run("strat_02_weak_to_strong", ctx)
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                eligible_quotes=eligible_quotes,
                micro_map=micro_map,
                ind_map=ind_map,
                daily_ctx=daily_ctx,
                vwap_min_above_ratio=p_vwap_min_above,
        )
        s3_signals = await self.strategies.run("strat_03_vwap_pullback", ctx)
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                recent_6d_high=recent_6d_high,
                prev_lu_map=prev_lu_map,
                eligible_quotes=eligible_quotes,
                micro_map=micro_map,
                ind_map=ind_map,
                daily_ctx=daily_ctx,
                max_dist_vwap_pct=p_max_dist_vwap,
        )
        s4_signals = await self.strategies.run("strat_04_first_yin_rebound", ctx)
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                eligible_quotes=eligible_quotes,
                micro_map=micro_map,
                ind_map=ind_map,
                daily_ctx=daily_ctx,
                im_shift=float(gate_status.get("im_basis_intraday_shift") or 0.0),
                max_dist_vwap_pct=p_max_dist_vwap,
                tail_min_above_vwap_ratio=p_tail_min_above,
                tail_max_ret_5m=p_tail_max_ret5m,
        )
        s5_signals = await self.strategies.run("strat_05_tail_t1", ctx)
        s5_window_active = ctx.outputs.get("window_active", False)
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                limit_up_pool=limit_up_pool,
                eligible_quotes=eligible_quotes,
                micro_map=micro_map,
                ind_map=ind_map,
                reg_by_sym=reg_by_sym,
                held_syms=held_syms,
                watched_syms=watched_syms,
                seal_decay_alert_pct=p_seal_decay_thr,
        )
        s6_signals = await self.strategies.run("strat_06_seal_quality", ctx)
        seal_decay_alerts = ctx.outputs.get("seal_decay_alerts", [])
        ctx.inputs = dict(
                td_str=td_str,
                dt=dt,
                positions=pf_positions,
                quote_map=quote_map,
                micro_map=micro_map,
                ind_map=ind_map,
                daily_ctx=daily_ctx,
                red_syms=red_syms,
                gate_mode=gate_status["mode"],
                t0_min_net_spread_pct=p_t0_min_spread,
        )
        s7_signals = await self.strategies.run("strat_07_holding_t0", ctx)

        by_strategy: dict[str, list[dict[str, Any]]] = {
            "strat_01_leader_arb": s1_signals,
            "strat_02_weak_to_strong": s2_signals,
            "strat_03_vwap_pullback": s3_signals,
            "strat_04_first_yin_rebound": s4_signals,
            "strat_05_tail_t1": s5_signals,
            "strat_06_seal_quality": s6_signals,
            "strat_07_holding_t0": s7_signals,
        }

        # 入湖候选复用同一次策略快照和席位预测，页面查询不额外请求未命中的候选。
        lhb_dyn = getattr(self, "_lhb_dynamics", None)
        allowed_set = set(gate_status["allowed_strategies"])
        in_scope = allowed_set & {strategy_id} if strategy_id else allowed_set
        observed = {
            sid: sorted(items, key=lambda item: -item["confidence_score"])[:4]
            for sid, items in ctx.outputs.items()
            if capture_features and sid in in_scope
        }
        near_misses: dict[str, list[dict[str, Any]]] = {}
        await _apply_signal_policy(
            by_strategy,
            strat_policy,
            strat_policy_cfg,
            active_regime,
            lhb_dyn,
            p_min_emit_conf,
            near_misses,
            observed,
            forecast_strategies=in_scope,
        )

        # 挂载人工处置标记（已忽略信号自动置后或标注，已上车标高亮）
        for _sid, sigs in by_strategy.items():
            for sig in sigs:
                sig["user_action"] = action_by_sig.get(sig["signal_id"], "")
            sigs.sort(key=lambda x: (x.get("user_action") == "ignored", -float(x.get("confidence_score") or 0.0)))

        # v4.0 盘中 Near-Miss 反事实特征快照落湖（供进化引擎毫秒级重放校验，绝不阻塞主流程）
        live_session = gate_status.get("session") in {"auction_match", "morning", "afternoon", "closing_auction"}
        if capture_features and live_session and quotes and hasattr(self._lake, "upsert_intraday_candidate_features"):
            try:
                snap_rows: list[dict[str, Any]] = []
                for sid, sigs in by_strategy.items():
                    if sid not in in_scope:
                        continue
                    candidates = [(sig, True) for sig in sigs[:12]]
                    candidates.extend((sig, False) for sig in near_misses.get(sid, []))
                    candidates.extend((sig, False) for sig in observed.get(sid, []))
                    for sig, emitted in candidates:
                        sym = sig["symbol"]
                        q_obj = quote_map.get(sym)
                        m_obj = micro_map.get(sym)
                        fc_mini = sig.get("lhb_next_day_forecast") or {}
                        snap_rows.append(
                            {
                                "trade_date": td_str,
                                "strategy_id": sid,
                                "symbol": sym,
                                "name": sig.get("name") or sym,
                                "theme": sig.get("theme") or "",
                                "regime": active_regime,
                                "gate_score": gate_status.get("gate_score"),
                                "price": float(sig.get("price") or 0.0),
                                "pct_chg": float(sig.get("pct_chg") or 0.0),
                                "vwap": float(sig.get("vwap") or 0.0),
                                "dist_vwap_pct": float(sig.get("dist_vwap_pct") or 0.0),
                                "above_vwap_ratio": float(m_obj.above_vwap_ratio) if m_obj else 0.5,
                                "ret_1m": float(m_obj.ret_1m) if m_obj else 0.0,
                                "ret_3m": float(m_obj.ret_3m) if m_obj else 0.0,
                                "ret_5m": float(m_obj.ret_5m) if m_obj else 0.0,
                                "vol_burst_3m": float(m_obj.vol_burst_3m) if m_obj else 1.0,
                                "seal_to_amount_pct": float(m_obj.seal_to_amount_pct) if m_obj else 0.0,
                                "seal_to_circ_pct": float(m_obj.seal_to_circ_pct) if m_obj else 0.0,
                                "turnover_rate": float(q_obj.turnover_rate or 0.0) if q_obj else 0.0,
                                "circ_mv_yi": _circ_mv_yi(q_obj) if q_obj else 0.0,
                                "lhb_p_dump": fc_mini.get("sell_pressure_prob"),
                                "lhb_p_lock": fc_mini.get("hold_support_prob"),
                                "base_confidence": float(sig.get("_raw_base_confidence", sig["confidence_score"])),
                                "was_emitted": emitted,
                                "open_pct": sig.get("open_pct"),
                                "auction_ratio": sig.get("auction_ratio"),
                                "board_scale": sig.get("board_scale"),
                            }
                        )
                if snap_rows:
                    await self._lake.run_async(self._lake.upsert_intraday_candidate_features, snap_rows)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"盘中策略特征快照保存失败 {td_str}: {exc}")

        # UX-04：严格隔离交易日生命周期，杜绝跨日混入旧触发信号或周末伪造实时触发时间
        session_val = str(gate_status.get("session") or "")
        is_pre_open = session_val in ("pre_market", "auction_cancel", "auction_locked")
        is_post_or_closed = session_val in ("post_market", "closed")
        replay_mode = False
        eod_review_only = False
        replay_trade_date = td_str
        replay_timeline: list[dict[str, Any]] = []
        blocked_counts: dict[str, int] = {}
        blocked_preview: dict[str, list[dict[str, Any]]] = {}

        _filter_blocked_strategies(
            by_strategy, is_post_or_closed, allowed_set, blocked_counts, blocked_preview
        )

        if is_pre_open:
            for sid in ALL_INTRADAY_STRATEGIES:
                by_strategy[sid] = []
            s7_signals = []
            seal_decay_alerts = []
        elif not is_post_or_closed:
            # 信号可能在下一分钟归档之前被处置，只认可已通过闸门的真实信号。
            self._emitted_signals = {
                key: sym for key, sym in self._emitted_signals.items() if key.startswith(f"{td_str}:")
            }
            self._emitted_signals.update(
                (sig["signal_id"], sig["symbol"]) for group in by_strategy.values() for sig in group
            )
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
                    "blocked_candidate_count": blocked_counts.get(sid, 0),
                    "blocked_preview": blocked_preview.get(sid, []),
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
            **({"_signal_context": signal_context} if capture_features else {}),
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
            "live_override": live_override,
            "shadow_blocked_total": sum(blocked_counts.values()),
            "blacklist_count": len(blacklisted_syms),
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


def _filter_eligible_quotes(quotes, exclude_st: bool, blacklisted_syms, red_syms):
    eligible_quotes: dict[str, QuoteSnapshot] = {}
    for q in quotes:
        if exclude_st and "ST" in q.name.upper():
            continue
        if q.price <= 0 or q.prev_close <= 0:
            continue
        if q.volume <= 0 and q.amount <= 0:
            continue
        if q.symbol in red_syms or q.symbol in blacklisted_syms:
            continue
        if q.price < 1.50 and normalize_symbol(q.symbol).board != MarketBoard.ETF:
            continue
        eligible_quotes[q.symbol] = q
    return eligible_quotes


def _daily_context_symbols(
    prev_lu_map,
    recent_6d_high,
    held_syms,
    eligible_quotes: dict[str, QuoteSnapshot],
    micro_map,
    quote_map,
):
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
    return pre_cand_syms


def _forecast_symbols(
    by_strategy: dict[str, list[dict[str, Any]]],
    observed: dict[str, list[dict[str, Any]]],
    allowed: set[str] | None,
) -> list[str]:
    """优先命中，再查候选。放行策略按置信度轮流取一只，避免单策略独占名额。"""
    selected: dict[str, None] = {}
    for groups in (by_strategy, observed):
        queues = [
            sorted(sigs, key=lambda sig: -float(sig.get("confidence_score") or 0))
            for sid, sigs in groups.items() if sigs and (allowed is None or sid in allowed)
        ]
        for batch in zip_longest(*queues):
            for sig in batch:
                if sig is not None:
                    selected[sig["symbol"]] = None
                if len(selected) == 30:
                    return list(selected)
    return list(selected)


async def _apply_signal_policy(
    by_strategy: dict[str, list[dict[str, Any]]],
    strat_policy,
    strat_policy_cfg,
    active_regime,
    lhb_dyn,
    p_min_emit_conf,
    near_misses: dict[str, list[dict[str, Any]]],
    observed: dict[str, list[dict[str, Any]]] | None = None,
    *,
    forecast_strategies: set[str] | None = None,
) -> None:
    if strat_policy is not None:
        mult_map = strat_policy_cfg.multipliers
        cooled_set = set(strat_policy_cfg.cooled_strategies or [])
        dump_w = float(strat_policy_cfg.lhb_dump_penalty_weight)
        lock_w = float(strat_policy_cfg.lhb_lock_boost_weight)

        # 先查真实信号，再用剩余名额补候选，确保未命中样本不会挤掉风险提示。
        lhb_fc_map: dict[str, dict[str, Any]] = {}
        if lhb_dyn is not None:
            hit_syms = _forecast_symbols(by_strategy, observed or {}, forecast_strategies)
            if hit_syms:
                # 限制并发度为 4，防止 30 只标的瞬间扇出占满 SQLite 连接池与 DuckDB 单线程队列
                lhb_sem = asyncio.Semaphore(4)

                async def _safe_fc(sym: str) -> tuple[str, dict[str, Any] | None]:
                    async with lhb_sem:
                        try:
                            fc = await asyncio.wait_for(
                                lhb_dyn.forecast_stock_next_day(sym, regime=active_regime),
                                timeout=0.6,
                            )
                            probs = fc.get("action_probs")
                            if not fc.get("has_lhb_data") or not probs:
                                return sym, None
                            return sym, {
                                "dominant_label": fc.get("dominant_label"),
                                "risk_level": fc.get("risk_level"),
                                "sell_pressure_prob": round(float(probs.get("dump_open", 0)) + float(probs.get("intraday_t0", 0)), 4),
                                "hold_support_prob": round(float(probs.get("lock_hold", 0)) + float(probs.get("add_position", 0)), 4),
                            }
                        except Exception:  # noqa: BLE001
                            return sym, None

                for sym, fc in await asyncio.gather(*[_safe_fc(s) for s in hit_syms]):
                    if fc is not None:
                        lhb_fc_map[sym] = fc
            for samples in (observed or {}).values():
                for sample in samples:
                    if (forecast := lhb_fc_map.get(sample["symbol"])) is not None:
                        sample["lhb_next_day_forecast"] = forecast

        for sid, sigs in by_strategy.items():
            m_val = float(mult_map.get(sid, 1.0))
            is_cooled = sid in cooled_set
            cap = strat_policy_cfg.cooled_confidence_cap if is_cooled else 99.0
            for sig in sigs:
                base_c = float(
                    60.0 if sig.get("confidence_score") is None else sig["confidence_score"]
                )
                sig["_raw_base_confidence"] = round(base_c, 1)
                adj_c = base_c * m_val
                if is_cooled:
                    adj_c = min(adj_c, cap)
                    if sig.get("risk_level") != "red":
                        sig["risk_level"] = "yellow"
                    sig["reasons"] = [
                        f"[自进化冷却保护] 该策略在 {active_regime} 周期近期逆风（倍率 {m_val:.2f}x），已自动降权提示控制仓位",
                        *(sig.get("reasons") or []),
                    ]
                fc = lhb_fc_map.get(sig["symbol"])
                if fc is not None:
                    p_dump = fc["sell_pressure_prob"]
                    p_lock = fc["hold_support_prob"]
                    if p_dump >= 0.45:
                        adj_c -= dump_w * (p_dump - 0.30)
                        if sig.get("risk_level") != "red":
                            sig["risk_level"] = "yellow"
                        sig["reasons"] = [
                            f"[龙虎榜五态防砸警示] 席位次日核砸+做T概率 {p_dump * 100:.0f}%（{fc.get('dominant_label')}），警惕早盘冲高兑现",
                            *(sig.get("reasons") or []),
                        ]
                    elif p_lock >= 0.48:
                        adj_c += lock_w * (p_lock - 0.35)
                        sig["reasons"] = [
                            *(sig.get("reasons") or []),
                            f"[龙虎榜格局共振] 买方席位次日锁仓+加仓概率 {p_lock * 100:.0f}%（{fc.get('dominant_label')}）",
                        ]
                    sig["lhb_next_day_forecast"] = fc
                # 席位加分也不能突破冷却上限，与反事实回放一致。
                sig["confidence_score"] = round(max(10.0, min(cap, adj_c)), 1)
            # 应用 PolicyRegistry / 临盘滑块的最小置信度门槛（保留持仓做T不受最低开仓置信度误滤）
            if sid != "strat_07_holding_t0" and p_min_emit_conf > 0:
                # 保留真实命中策略但未达到最终置信度门槛的候选，按距离门槛由近到远采样。
                rejected = [x for x in sigs if x["confidence_score"] < p_min_emit_conf]
                near_misses[sid] = sorted(rejected, key=lambda x: -x["confidence_score"])[:4]
                sigs[:] = [x for x in sigs if x["confidence_score"] >= p_min_emit_conf]
            sigs.sort(key=lambda x: x["confidence_score"], reverse=True)


def _filter_blocked_strategies(
    by_strategy: dict[str, list[dict[str, Any]]],
    is_post_or_closed,
    allowed_set,
    blocked_counts: dict[str, int],
    blocked_preview: dict[str, list[dict[str, Any]]],
) -> None:
    if not is_post_or_closed:
        # Keep risk-only alerts, but record shadow counts/preview of gate-blocked candidates for transparency.
        for sid in ALL_INTRADAY_STRATEGIES:
            if sid not in allowed_set:
                raw_blocked = by_strategy.get(sid) or []
                blocked_counts[sid] = len(raw_blocked)
                blocked_preview[sid] = [
                    {
                        "symbol": str(item.get("symbol") or ""),
                        "name": str(item.get("name") or ""),
                        "pct_chg": item.get("pct_chg"),
                        "confidence_score": item.get("confidence_score"),
                    }
                    for item in raw_blocked[:3]
                ]
                by_strategy[sid] = []
