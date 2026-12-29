from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.policy_bindings import typed_policy
from app.core.policy_models import TradeAdvisorPolicy
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol


class TradeAdvisorEngineChecklistMixin:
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
                try:
                    pair = await asyncio.wait_for(
                        self._market_sync.ensure_period_bars(
                            symbol, period="day", limit=150, adjust="qfq"
                        ),
                        timeout=4.5,
                    )
                    if isinstance(pair, tuple) and not pair[0].is_empty():
                        return pair
                except Exception:  # noqa: BLE001
                    pass
            # 远端同步瞬时超时时无缝回退本地数据湖已水合日 K，杜绝误报「K 线/筹码数据不足」
            return (
                await self._lake.run_async(
                    lambda: self._lake.get_daily_bars(symbol, limit=150, is_index=is_index)
                ),
                "lake",
            )

        pf_data, opt_fusion, df_pair, cached_intraday = await asyncio.gather(
            _safe(self._risk.get_portfolio_overview(), 3.0),
            _safe(self._options.get_stock_derivatives_fusion(symbol), 9.0)
            if self._options is not None
            else asyncio.sleep(0, result=None),
            _safe(_load_bars(), 6.0),
            _safe(self._cache.get("intraday:overview:v2:ALL:1"), 1.0),
        )
        if not cached_intraday:
            cached_intraday = await _safe(self._cache.get("intraday:gate:last"), 1.0)

        price = float(entry_price or plan.get("current_price") or plan.get("price") or 0.0)
        plan_price = float(plan.get("current_price") or plan.get("price") or 0.0)
        plan_stop = float(plan.get("stop_loss_price") or 0.0)
        if stop_loss is not None and float(stop_loss) > 0:
            stop = float(stop_loss)
        elif plan_stop > 0 and (price <= 0 or plan_stop < price):
            stop = plan_stop
        elif price > 0:
            # 用户自定义了更低的低吸计划入场价且未手填止损时，按作战卡原止损比例（保底 -5%）基于计划入场价重算，防止止损 >= 入场价
            ratio = (plan_stop / plan_price) if (plan_price > 0 and 0 < plan_stop < plan_price) else 0.95
            ratio = max(0.90, min(0.98, ratio))
            stop = round(price * ratio, 3 if norm.board == MarketBoard.ETF else 2)
        else:
            stop = 0.0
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
        _check_portfolio_concentration(
            checks, conc, existing_positions, pf_data, sim_heat, sim_quant, symbol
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
        await self._check_trading_memory(checks, gate, gate_mode, plan, symbol)

        # 8. v4.0 龙虎榜席位动力学次日抛压核验（若近期上榜则评估砸盘/格局/毒药同车风险）
        lhb_dyn = getattr(self, "_lhb_dynamics", None)
        pol_reg = getattr(self, "_policy", None)
        adv_pol = pol_reg.get_policy("advisor.trade_plan") if pol_reg is not None else None
        adv_pol_cfg = typed_policy(adv_pol, TradeAdvisorPolicy)
        warn_prob = float(adv_pol_cfg.lhb_dump_checklist_warn_prob)
        block_prob = float(adv_pol_cfg.lhb_dump_checklist_block_prob)
        pressure, toxic = await _check_seat_pressure(lhb_dyn, symbol, warn_prob, block_prob, checks)

        from app.engines.evolution.ledger import observe
        await observe(pol_reg, "advisor.trade_plan", [(symbol, "checklist", {
            "checks": [c["status"] for c in checks if c.get("id") != "lhb_seat_dynamics"],
            "pressure": pressure, "toxic": toxic,
        })])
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

        min_readiness = float(adv_pol_cfg.checklist_min_readiness)
        if block_cnt >= 1:
            verdict = "禁止冲动开仓（存在红灯阻断项）"
            verdict_tone = "danger"
        elif warn_cnt >= 3 or readiness_score < min_readiness:
            verdict = f"审慎轻仓试错（就绪分 {readiness_score:.0f} < 放行阈值 {min_readiness:.0f} 或黄灯项较多）"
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

    async def _check_trading_memory(
        self, checks: list[dict[str, Any]], gate, gate_mode, plan, symbol
    ) -> None:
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


def _check_portfolio_concentration(
    checks: list[dict[str, Any]], conc, existing_positions, pf_data, sim_heat, sim_quant, symbol
) -> None:
    max_corr_peer: tuple[str, float] | None = None
    for hp in sim_quant.get("high_corr_pairs") or []:
        if hp["sym_a"] == symbol:
            max_corr_peer = (hp["name_b"], float(hp["corr"]))
            break
        if hp["sym_b"] == symbol:
            max_corr_peer = (hp["name_a"], float(hp["corr"]))
            break

    if pf_data is None:
        checks.append(
            {
                "id": "concentration",
                "title": "组合相关性与在险风险 (Heat)",
                "status": "warn",
                "summary": "持仓快照不可用，未评估组合风险",
            }
        )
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
        checks.append(
            {
                "id": "concentration",
                "title": "组合相关性与在险风险 (Heat)",
                "status": "warn",
                "summary": "持仓日线覆盖不足，未评估组合相关性",
            }
        )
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


async def _check_seat_pressure(
    lhb_dyn, symbol, warn_prob, block_prob, checks: list[dict[str, Any]]
):
    pressure = None
    toxic = False
    if lhb_dyn is not None:
        try:
            fc = await asyncio.wait_for(lhb_dyn.forecast_stock_next_day(symbol), timeout=1.2)
            if fc.get("has_lhb_data") and fc.get("action_probs"):
                sell_p = float(fc.get("sell_pressure_prob") or 0.0)
                hold_p = float(fc.get("hold_support_prob") or 0.0)
                pressure, toxic = sell_p, bool(fc.get("toxic_pairs"))
                if sell_p >= block_prob or fc.get("toxic_pairs"):
                    checks.append(
                        {
                            "id": "lhb_seat_dynamics",
                            "title": "龙虎榜席位次日抛压",
                            "status": "block",
                            "summary": f"高危砸盘/量化做T压力 {sell_p * 100:.0f}%（{fc.get('dominant_label')}）· {str(fc.get('tactical_counterplay') or '')[:80]}",
                        }
                    )
                elif sell_p >= warn_prob:
                    checks.append(
                        {
                            "id": "lhb_seat_dynamics",
                            "title": "龙虎榜席位次日抛压",
                            "status": "warn",
                            "summary": f"次日兑现/做T压力 {sell_p * 100:.0f}%（{fc.get('dominant_label')}），忌远离 VWAP 追高",
                        }
                    )
                else:
                    checks.append(
                        {
                            "id": "lhb_seat_dynamics",
                            "title": "龙虎榜席位次日抛压",
                            "status": "pass",
                            "summary": f"席位格局/加仓支撑 {hold_p * 100:.0f}%（{fc.get('dominant_label')}），筹码锁定较好",
                        }
                    )
        except Exception:  # noqa: BLE001
            pass
    return pressure, toxic
