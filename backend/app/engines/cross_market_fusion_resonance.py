from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ
from app.core.policy_bindings import typed_policy
from app.core.policy_models import CrossMarketFusionPolicy, DerivativeSignalPolicy

from .cross_market_fusion_common import _clamp, _safe_float, _stance_from_score


class CrossMarketFusionEngineResonanceMixin:
    # =========================================================================
    # 2. 六层全市场资金与风偏共振/背离雷达（纯确定性核心）
    # =========================================================================
    @classmethod
    def compute_cross_layer_resonance_deterministic(
        cls,
        *,
        global_macro: dict[str, Any] | None = None,
        five_dim: dict[str, Any] | None = None,
        options_pulse: dict[str, Any] | None = None,
        futures_basis: list[dict[str, Any]] | None = None,
        rrg_items: list[dict[str, Any]] | None = None,
        style_scissors_diff: float | None = None,
        sentiment_pack: dict[str, Any] | None = None,
        event_guard: dict[str, Any] | None = None,
        as_of: str | None = None,
        derivative_policy: Any | None = None,
        fusion_policy: Any | None = None,
    ) -> dict[str, Any]:
        """将 6 层跨市场资金与风险偏好标准化到 [-100, +100]，自动诊断共振与背离拐点。"""
        gm = global_macro or {}
        fd = five_dim or {}
        opt = options_pulse or {}
        sent = (sentiment_pack or {}).get("sentiment") or {}
        rrg = rrg_items or []

        layers: list[dict[str, Any]] = []

        # --- L1: 全球宏观与跨境资金 ---
        gm_banner = gm.get("banner") or {}
        gm_rates = (gm.get("rates") or {}).get("us10y_decomposition") or {}
        gm_rc = (gm.get("cycle_risk") or {}).get("recession_credit_radar") or {}
        gm_flows = gm.get("flows_positioning") or {}
        gm_etfs = gm_flows.get("global_etf_flows") or []
        gm_alerts = gm.get("black_swan_alerts") or []

        open_rai = _safe_float(gm_banner.get("open_rai_score"))
        real_tips = _safe_float(gm_rates.get("real_10y_tips"))
        vix = _safe_float(gm_rc.get("vix"))
        yen_carry = _safe_float(gm_banner.get("yen_carry_score"))
        fxi_row = next(
            (e for e in gm_etfs if str(e.get("symbol") or e.get("code") or "").upper() == "FXI"),
            None,
        )
        kweb_row = next(
            (e for e in gm_etfs if str(e.get("symbol") or e.get("code") or "").upper() == "KWEB"),
            None,
        )
        fxi_20d = _safe_float((fxi_row or {}).get("ret_20d") if (fxi_row or {}).get("ret_20d") is not None else (fxi_row or {}).get("ret_20d_pct"))
        kweb_20d = _safe_float((kweb_row or {}).get("ret_20d") if (kweb_row or {}).get("ret_20d") is not None else (kweb_row or {}).get("ret_20d_pct"))

        l1_available = any(x is not None for x in (open_rai, real_tips, vix, fxi_20d, kweb_20d))
        l1_score = 0.0
        l1_metrics: list[str] = []
        if open_rai is not None:
            l1_score += _clamp(open_rai * 24.0, -40.0, 40.0)
            l1_metrics.append(f"Open-RAI {open_rai:+.2f}")
        if real_tips is not None:
            # 10Y TIPS 越高于 2.0%，对风险资产折现压制越重
            l1_score += _clamp((2.0 - real_tips) * 26.0, -30.0, 22.0)
            l1_metrics.append(f"10Y TIPS {real_tips:.2f}%")
        if vix is not None:
            if vix >= 28.0:
                l1_score -= min(30.0, (vix - 22.0) * 2.5)
            elif vix <= 15.0:
                l1_score += 10.0
            l1_metrics.append(f"VIX {vix:.1f}")
        if yen_carry is not None and yen_carry >= 65.0:
            l1_score -= min(22.0, (yen_carry - 60.0) * 0.7)
            l1_metrics.append(f"日元套息脆弱度 {yen_carry:.0f}")
        china_offshore_vals = [x for x in (fxi_20d, kweb_20d) if x is not None]
        if china_offshore_vals:
            avg_cn_etf = sum(china_offshore_vals) / len(china_offshore_vals)
            l1_score += _clamp(avg_cn_etf * 3.5, -28.0, 28.0)
            l1_metrics.append(f"海外中国ETF 20D {avg_cn_etf:+.1f}%")
        if gm_alerts:
            p0_alerts = sum(1 for a in gm_alerts if str(a.get("severity") or "").upper() in {"P0", "CRITICAL"})
            p1_alerts = sum(1 for a in gm_alerts if str(a.get("severity") or "").upper() in {"P1", "HIGH"})
            l1_score -= min(28.0, p0_alerts * 12.0 + p1_alerts * 7.0)
        l1_score = round(_clamp(l1_score, -100.0, 100.0), 1) if l1_available else 0.0
        l1_stance, l1_label = _stance_from_score(l1_score)
        layers.append(
            {
                "layer_id": "global_cross_border",
                "rank": 1,
                "name": "L1 全球宏观与跨境外资",
                "short_name": "全球/外资",
                "route": "/global-macro",
                "available": l1_available,
                "score": l1_score,
                "stance": l1_stance,
                "stance_label": l1_label if l1_available else "待同步",
                "summary": " · ".join(l1_metrics[:4]) or "全球宏观序列尚未同步",
                "key_value": f"RAI {open_rai:+.2f}" if open_rai is not None else (f"VIX {vix:.1f}" if vix is not None else "—"),
                "raw": {
                    "quadrant": gm_banner.get("cycle_quadrant_label"),
                    "open_rai": open_rai,
                    "real_10y_tips": real_tips,
                    "vix": vix,
                    "yen_carry_score": yen_carry,
                    "fxi_20d_pct": fxi_20d,
                    "kweb_20d_pct": kweb_20d,
                    "black_swan_count": len(gm_alerts),
                },
            }
        )

        # --- L2: 国家队与宽基 ETF 官方资金流 ---
        dims = fd.get("dimensions") or []
        etf_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"national_etf", "etf_flow"}),
            None,
        )
        etf_5d_yi = _safe_float((etf_dim or {}).get("raw_value"))
        if etf_5d_yi is None:
            etf_5d_yi = _safe_float(fd.get("etf_5d_flow_yi"))
        etf_temp = _safe_float((etf_dim or {}).get("temperature"))
        l2_available = etf_dim is not None and str(etf_dim.get("signal") or "") != "待同步"
        if etf_5d_yi is not None:
            l2_score = round(_clamp(etf_5d_yi * 0.55, -100.0, 100.0), 1)
        elif l2_available and etf_temp is not None:
            # 5 维温度里：国家队大额净申购 -> 温度低(左侧托底)，因此取反映射为资金看多动能
            l2_score = round(_clamp((50.0 - etf_temp) * 2.0, -100.0, 100.0), 1)
        else:
            l2_score = 0.0
        l2_stance, l2_label = _stance_from_score(l2_score)
        layers.append(
            {
                "layer_id": "national_etf",
                "rank": 2,
                "name": "L2 国家队与宽基 ETF 申赎",
                "short_name": "国家队ETF",
                "route": "/national-etf",
                "available": l2_available,
                "score": l2_score,
                "stance": l2_stance,
                "stance_label": l2_label if l2_available else "待同步",
                "summary": str((etf_dim or {}).get("detail") or "核心宽基 ETF 官方份额尚未同步"),
                "key_value": f"{etf_5d_yi:+.1f}亿" if etf_5d_yi is not None else str((etf_dim or {}).get("signal") or "—"),
                "raw": {
                    "etf_5d_flow_yi": etf_5d_yi,
                    "signal": (etf_dim or {}).get("signal"),
                },
            }
        )

        # --- L3: 期权与中金所机构衍生品博弈 ---
        oi_pcr = _safe_float(opt.get("oi_pcr"))
        net_gex_yi = _safe_float(opt.get("net_gex_yi"))
        cffex_im_chg = _safe_float(opt.get("cffex_im_net_chg"))
        cffex_if_chg = _safe_float(opt.get("cffex_if_net_chg"))
        cffex_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"cffex_inst", "cffex"}),
            None,
        )
        opt_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"option_sentiment", "options"}),
            None,
        )
        im_row = next((r for r in (futures_basis or []) if r.get("contract") == "IM0"), None)
        im_basis = _safe_float((im_row or {}).get("annualized_basis_pct"))

        l3_available = any(
            x is not None for x in (oi_pcr, net_gex_yi, cffex_im_chg, cffex_if_chg, im_basis)
        ) or (cffex_dim is not None and str(cffex_dim.get("signal") or "") != "待同步")
        l3_score, l3_parts = _derivatives_pressure(
            cffex_dim,
            cffex_if_chg,
            cffex_im_chg,
            im_basis,
            net_gex_yi,
            oi_pcr,
            opt_dim,
            derivative_policy,
        )

        l3_score = round(_clamp(l3_score, -100.0, 100.0), 1) if l3_available else 0.0
        l3_stance, l3_label = _stance_from_score(l3_score)
        layers.append(
            {
                "layer_id": "derivatives_inst",
                "rank": 3,
                "name": "L3 期权与中金所机构博弈",
                "short_name": "期权/期指",
                "route": "/options",
                "available": l3_available,
                "score": l3_score,
                "stance": l3_stance,
                "stance_label": l3_label if l3_available else "待同步",
                "summary": " · ".join(l3_parts[:4]) or "期权/中金所机构数据待同步",
                "key_value": (
                    f"GEX {net_gex_yi:+.2f}亿"
                    if net_gex_yi is not None
                    else (f"IM {im_basis:+.1f}%" if im_basis is not None else "—")
                ),
                "raw": {
                    "oi_pcr": oi_pcr,
                    "net_gex_yi": net_gex_yi,
                    "cffex_im_net_chg": cffex_im_chg,
                    "cffex_if_net_chg": cffex_if_chg,
                    "im_basis_annualized_pct": im_basis,
                },
            }
        )

        # --- L4: 国内 5 维周期估值与市场宽度（左侧性价比视角） ---
        comp_temp = _safe_float(
            fd.get("temperature_score")
            if fd.get("temperature_score") is not None
            else fd.get("composite_temperature")
        )
        zone_lbl = str(fd.get("regime_label") or fd.get("zone_label") or "")
        breadth_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"breadth", "market_breadth"}),
            None,
        )
        erp_dim = next(
            (d for d in dims if (d.get("id") or d.get("key")) in {"macro_erp", "erp_valuation", "erp"}),
            None,
        )
        l4_available = comp_temp is not None
        # 周期温度：低温度(<35)=极佳赔率/黄金坑(+score)；高温度(>75)=拥挤过热(-score)
        l4_score = round(_clamp((50.0 - comp_temp) * 1.8, -100.0, 100.0), 1) if comp_temp is not None else 0.0
        l4_stance, l4_label = _stance_from_score(l4_score)
        if comp_temp is not None:
            if comp_temp <= 30.0:
                l4_label = "冰点赔率极佳"
            elif comp_temp >= 75.0:
                l4_label = "过热拥挤警戒"
        l4_parts: list[str] = []
        if comp_temp is not None:
            l4_parts.append(f"5维温度 {comp_temp:.1f}° ({zone_lbl})")
        if breadth_dim and breadth_dim.get("detail"):
            l4_parts.append(str(breadth_dim["detail"]).split("(")[0].strip())
        if erp_dim and erp_dim.get("signal") and erp_dim.get("signal") != "待同步":
            l4_parts.append(f"ERP:{erp_dim['signal']}")
        layers.append(
            {
                "layer_id": "domestic_cycle",
                "rank": 4,
                "name": "L4 国内周期温度与估值宽度",
                "short_name": "周期/宽度",
                "route": "/trend",
                "available": l4_available,
                "score": l4_score,
                "stance": l4_stance,
                "stance_label": l4_label if l4_available else "待同步",
                "summary": " · ".join(l4_parts[:3]) or "5维周期共振尚未计算",
                "key_value": f"{comp_temp:.1f}°" if comp_temp is not None else "—",
                "raw": {
                    "composite_temperature": comp_temp,
                    "zone_label": zone_lbl,
                },
            }
        )

        # --- L5: 行业 RRG 轮动与风格扩散 ---
        l5_available = len(rrg) > 0
        leading_cnt = sum(1 for r in rrg if str(r.get("quadrant") or "").strip().lower() == "leading")
        improving_cnt = sum(1 for r in rrg if str(r.get("quadrant") or "").strip().lower() == "improving")
        lagging_cnt = sum(1 for r in rrg if str(r.get("quadrant") or "").strip().lower() == "lagging")
        crowded_cnt = sum(1 for r in rrg if r.get("crowding_alert"))
        if l5_available:
            bull_ratio = (leading_cnt + improving_cnt * 0.7) / max(1, len(rrg))
            l5_score = round(_clamp((bull_ratio - 0.45) * 165.0 - crowded_cnt * 4.0, -100.0, 100.0), 1)
            top_inds = [
                str(r.get("industry"))
                for r in rrg
                if str(r.get("quadrant") or "").strip().lower() == "leading"
            ][:3]
            l5_summary = (
                f"领先 {leading_cnt} / 改善 {improving_cnt} / 落后 {lagging_cnt} 行业"
                + (f" · 领涨：{'/'.join(top_inds)}" if top_inds else "")
                + (f" · 拥挤预警 {crowded_cnt} 个" if crowded_cnt > 0 else "")
            )
            l5_kv = f"强行业 {leading_cnt + improving_cnt}/{len(rrg)}"
        else:
            l5_score = 0.0
            l5_summary = "行业 RRG 轮动数据尚未同步"
            l5_kv = "—"
        if style_scissors_diff is not None and l5_available:
            l5_summary += f" · 大小盘差 {style_scissors_diff:+.2f}%"
        l5_stance, l5_label = _stance_from_score(l5_score)
        layers.append(
            {
                "layer_id": "sector_rrg",
                "rank": 5,
                "name": "L5 行业 RRG 轮动与主线宽度",
                "short_name": "行业RRG",
                "route": "/trend",
                "available": l5_available,
                "score": l5_score,
                "stance": l5_stance,
                "stance_label": l5_label if l5_available else "待同步",
                "summary": l5_summary,
                "key_value": l5_kv,
                "raw": {
                    "total_industries": len(rrg),
                    "leading_count": leading_cnt,
                    "improving_count": improving_cnt,
                    "lagging_count": lagging_cnt,
                    "crowded_count": crowded_cnt,
                    "style_scissors_diff": style_scissors_diff,
                },
            }
        )

        # --- L6: 短线游资情绪与微结构 ---
        sent_score = _safe_float(sent.get("score"))
        broken_rate = _safe_float(sent.get("broken_board_rate"))
        limit_up_cnt = int(sent.get("limit_up_count") or 0)
        limit_down_cnt = int(sent.get("limit_down_count") or 0)
        max_board = int(sent.get("max_continuous_boards") or sent.get("max_board") or 0)
        l6_available = sent_score is not None
        if l6_available and sent_score is not None:
            l6_raw = (sent_score - 50.0) * 1.9
            if broken_rate is not None and broken_rate >= 35.0:
                l6_raw -= (broken_rate - 30.0) * 1.2
            if limit_down_cnt >= 15:
                l6_raw -= min(30.0, (limit_down_cnt - 10) * 1.5)
            l6_score = round(_clamp(l6_raw, -100.0, 100.0), 1)
            l6_summary = (
                f"情绪分 {sent_score:.0f} ({sent.get('stage') or ''}) · 涨停 {limit_up_cnt} / 跌停 {limit_down_cnt}"
                + (f" · 炸板率 {broken_rate:.1f}%" if broken_rate is not None else "")
                + (f" · 最高 {max_board} 板" if max_board > 0 else "")
            )
            l6_kv = f"{sent_score:.0f}分"
        else:
            l6_score = 0.0
            l6_summary = "短线连板与情绪数据待同步"
            l6_kv = "—"
        l6_stance, l6_label = _stance_from_score(l6_score)
        layers.append(
            {
                "layer_id": "short_term_sentiment",
                "rank": 6,
                "name": "L6 短线游资情绪与连板微结构",
                "short_name": "短线情绪",
                "route": "/sentiment",
                "available": l6_available,
                "score": l6_score,
                "stance": l6_stance,
                "stance_label": l6_label if l6_available else "待同步",
                "summary": l6_summary,
                "key_value": l6_kv,
                "raw": {
                    "sentiment_score": sent_score,
                    "stage": sent.get("stage"),
                    "limit_up_count": limit_up_cnt,
                    "limit_down_count": limit_down_cnt,
                    "broken_board_rate": broken_rate,
                    "max_board": max_board,
                },
            }
        )

        # --- 跨层共振与背离模式自动诊断 ---
        available_layers = [x for x in layers if x["available"]]
        # 加权综合共振分（支持 PolicyRegistry `fusion.cross_market` 动态演化权重，按可用层重归一化）
        fp = fusion_policy
        weights_cfg = typed_policy(fp, CrossMarketFusionPolicy)
        weights = {
            "global_cross_border": float(weights_cfg.w_global_cross_border),
            "national_etf": float(weights_cfg.w_national_etf),
            "derivatives_inst": float(weights_cfg.w_derivatives_inst),
            "domestic_cycle": float(weights_cfg.w_domestic_cycle),
            "sector_rrg": float(weights_cfg.w_sector_rrg),
            "short_term_sentiment": float(weights_cfg.w_short_term_sentiment),
        }
        w_sum = sum(weights[x["layer_id"]] for x in available_layers)
        composite_score = (
            round(sum(x["score"] * weights[x["layer_id"]] for x in available_layers) / w_sum, 1)
            if w_sum > 0
            else 0.0
        )

        bull_layers = sum(1 for x in available_layers if x["score"] >= 18.0)
        bear_layers = sum(1 for x in available_layers if x["score"] <= -18.0)

        divergences: list[dict[str, Any]] = []
        # 模式 1：机构/国家队左侧托底共振
        if (
            l6_available
            and l6_score <= -15.0
            and ((l2_available and l2_score >= 22.0) or (l4_available and l4_score >= 30.0))
            and (l3_available and l3_score >= 12.0)
        ):
            divergences.append(
                {
                    "code": "BOTTOM_INSTITUTIONAL_ACCUMULATION",
                    "severity": "opportunity",
                    "title": "机构/国家队左侧托底背离共振",
                    "detail": (
                        f"短线情绪偏冷（{l6_score:+.0f}），但国家队/周期赔率与期权期指机构同步转多"
                        f"（L2 {l2_score:+.0f} / L3 {l3_score:+.0f}），具备高胜率左侧低吸与反抽基础。"
                    ),
                    "action": "分批布局宽基 ETF、红利权重及 RRG 改善象限核心资产，避免在恐慌末端割肉。",
                }
            )

        # 模式 2：游资亢奋 vs 机构/宏观高位派发背离
        if (
            l6_available
            and l6_score >= 25.0
            and ((l3_available and l3_score <= -22.0) or (l1_available and l1_score <= -28.0))
        ):
            divergences.append(
                {
                    "code": "TOP_DISTRIBUTION_DIVERGENCE",
                    "severity": "warning",
                    "title": "短线亢奋 vs 机构/宏观高位派发背离",
                    "detail": (
                        f"短线游资情绪偏热（L6 {l6_score:+.0f}），但衍生品机构对冲加空或全球宏观显著转冷"
                        f"（L3 {l3_score:+.0f} / L1 {l1_score:+.0f}），谨防高位退潮与负 Gamma 踩踏。"
                    ),
                    "action": "收缩后排追涨与高位接力，兑现高弹性盈利仓位，保留核心底仓并收紧移动止盈。",
                }
            )

        # 模式 3：内外资剪刀差分裂（政策托底 vs 外资承压）
        if l2_available and l1_available and l2_score >= 22.0 and l1_score <= -22.0:
            divergences.append(
                {
                    "code": "DOMESTIC_VS_FOREIGN_SPLIT",
                    "severity": "caution",
                    "title": "内资托底 vs 海外/跨境资金承压分裂",
                    "detail": (
                        f"国家队宽基 ETF 护盘明显（L2 {l2_score:+.0f}），但全球流动性/海外中国资产偏弱"
                        f"（L1 {l1_score:+.0f}），市场易呈现指数稳、外资重仓成长承压的分化格局。"
                    ),
                    "action": "结构上偏向内需红利、央国企权重与自主可控，控制港股科技及高外资占比权重。",
                }
            )

        # 模式 4：全链路多头共振
        if bull_layers >= 4 and bear_layers == 0:
            divergences.append(
                {
                    "code": "FULL_SPECTRUM_BULL_RESONANCE",
                    "severity": "opportunity",
                    "title": "全链路多头共振主升窗口",
                    "detail": f"6 层中有 {bull_layers} 层同步偏多且无明显拖累层，跨市场资金形成合力。",
                    "action": "顺势保持较高风险预算，围绕行业 RRG 领先象限与主线核心中军做趋势持有。",
                }
            )

        # 模式 5：全链路系统性避险
        if bear_layers >= 4 or (
            l1_available and l3_available and l6_available and l1_score <= -25.0 and l3_score <= -25.0 and l6_score <= -20.0
        ):
            divergences.append(
                {
                    "code": "FULL_SPECTRUM_RISK_OFF",
                    "severity": "critical",
                    "title": "全链路跨市场系统性 Risk-Off",
                    "detail": f"全球宏观、衍生品与现货情绪出现 {bear_layers} 层联动下行，系统性波动风险高企。",
                    "action": "执行防御性仓位压缩，严控回撤，必要时通过黄金 ETF/国债/红利或现金对冲。",
                }
            )

        regime_code, regime_label = _resonance_regime(
            bear_layers, bull_layers, composite_score, divergences
        )

        headline = (
            divergences[0]["detail"]
            if divergences
            else f"当前 6 层资金综合动能 {composite_score:+.1f}（偏多 {bull_layers} 层 / 承压 {bear_layers} 层），整体呈「{regime_label}」。"
        )

        return {
            "as_of": as_of or datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "composite_score": composite_score,
            "regime_code": regime_code,
            "regime_label": regime_label,
            "bull_layer_count": bull_layers,
            "bear_layer_count": bear_layers,
            "available_layer_count": len(available_layers),
            "headline": headline,
            "layers": layers,
            "divergences": divergences,
            "event_risk_guard": event_guard,
        }

    # =========================================================================
    # 3. 四层级联风控总闸门 2.0 覆盖层（叠加全球宏观 + 事件护栏到 GATE-01）
    # =========================================================================
    @staticmethod
    def compute_four_layer_gate_overlay(
        *,
        base_gate: dict[str, Any],
        global_macro: dict[str, Any] | None = None,
        event_guard: dict[str, Any] | None = None,
        derivative_policy: Any | None = None,
        fusion_policy: Any | None = None,
    ) -> dict[str, Any]:
        """在现有国内 GATE-01 基础上，透明叠加「全球宏观尾部风险 + 事件风险护栏」得到四层风控上限。"""
        fusion_policy_cfg = typed_policy(fusion_policy, CrossMarketFusionPolicy)
        vix_warn = float(fusion_policy_cfg.vix_warn_level)
        vix_high = float(fusion_policy_cfg.vix_high_level)
        cap_scale = float(fusion_policy_cfg.macro_cap_penalty_scale)
        gm = global_macro or {}
        eg = event_guard or {}
        gm_banner = gm.get("banner") or {}
        gm_rates = (gm.get("rates") or {}).get("us10y_decomposition") or {}
        gm_rc = (gm.get("cycle_risk") or {}).get("recession_credit_radar") or {}
        gm_alerts = gm.get("black_swan_alerts") or []

        open_rai = _safe_float(gm_banner.get("open_rai_score"))
        real_tips = _safe_float(gm_rates.get("real_10y_tips"))
        vix = _safe_float(gm_rc.get("vix"))
        yen_carry = _safe_float(gm_banner.get("yen_carry_score"))
        hy_oas = _safe_float(gm_rc.get("hy_oas_pct"))

        global_adj = 0.0
        global_cap_penalty = 0
        global_notes: list[str] = []

        if vix is not None and vix >= vix_high:
            global_adj -= 5.0
            global_cap_penalty += int(round(20 * cap_scale))
            global_notes.append(f"CBOE VIX {vix:.1f} ≥ {vix_high:.0f}：全球波动率冲击，仓位上限收紧")
        elif vix is not None and vix >= vix_warn:
            global_adj -= 2.0
            global_cap_penalty += int(round(10 * cap_scale))
            global_notes.append(f"CBOE VIX {vix:.1f} 偏高：海外波动升温")

        if yen_carry is not None and yen_carry >= 75.0:
            global_adj -= 4.0
            global_cap_penalty += 15
            global_notes.append(f"日元套息脆弱度 {yen_carry:.0f}/100：警惕跨资产去杠杆外溢")

        if hy_oas is not None and hy_oas >= 5.0:
            global_adj -= 5.0
            global_cap_penalty += 20
            global_notes.append(f"美国高收益债利差 {hy_oas:.2f}% 走阔：信用紧缩风险")

        if real_tips is not None and real_tips >= 2.55:
            global_adj -= 2.0
            global_cap_penalty += 5
            global_notes.append(f"美债 10Y TIPS {real_tips:.2f}% 高位压制：成长估值承压，宜控高弹性仓位")

        if open_rai is not None:
            if open_rai <= -1.5:
                global_adj -= 2.0
                global_notes.append(f"Open-RAI {open_rai:+.2f} 处于极度恐慌区：右侧追高需谨慎，左侧可分批盯盘")
            elif open_rai >= 0.8 and global_cap_penalty == 0:
                global_adj += 2.0
                global_notes.append(f"Open-RAI {open_rai:+.2f} 全球风险偏好顺风")

        if gm_alerts and not global_notes:
            global_adj -= 2.5
            global_cap_penalty += 10
            global_notes.append(f"全球宏观触发 {len(gm_alerts)} 项黑天鹅预警")

        global_adj = round(_clamp(global_adj, -12.0, 3.0), 1)
        event_penalty = int(eg.get("position_penalty_pct") or 0)
        total_cap_penalty = min(45, global_cap_penalty + event_penalty)

        base_cap = int(base_gate["position_cap_pct"]) if base_gate.get("position_cap_pct") is not None else 0
        base_score = float(base_gate["gate_score"]) if base_gate.get("gate_score") is not None else 50.0
        # 仅当原始总闸门允许仓位 > 0 时应用跨层折扣；不会将防守冻结态放大
        effective_cap = max(0, base_cap - total_cap_penalty) if base_cap > 0 else 0
        effective_score = round(_clamp(base_score + global_adj - event_penalty * 0.15, 0.0, 100.0), 1)

        out = dict(base_gate)
        factors = dict(base_gate.get("factors") or {})
        factors["global_macro_adj"] = global_adj
        factors["event_penalty_pct"] = event_penalty
        out["factors"] = factors
        out["base_position_cap_pct"] = base_cap
        out["effective_position_cap_pct"] = effective_cap
        out["effective_gate_score"] = effective_score
        # 若跨层风险触发明显折扣，同步收紧展示仓位上限并在 headline 末尾透明提示
        if total_cap_penalty > 0 and effective_cap < base_cap:
            out["position_cap_pct"] = effective_cap
            suffix_parts = global_notes[:1] + list((eg.get("reasons") or [])[:1])
            suffix = "；".join(p for p in suffix_parts if p and "平稳" not in p)
            if suffix:
                out["action_headline"] = (
                    f"{base_gate.get('action_headline', '')} [四层风控联动：总仓位上限由 {base_cap}% 下修至 {effective_cap}%（{suffix}）]"
                )

        out["global_macro_context"] = {
            "quadrant": gm_banner.get("cycle_quadrant_label") or "",
            "open_rai_score": open_rai,
            "real_10y_tips": real_tips,
            "vix": vix,
            "yen_carry_score": yen_carry,
            "black_swan_count": len(gm_alerts),
            "global_macro_adj": global_adj,
            "position_penalty_pct": global_cap_penalty,
            "notes": global_notes,
        }
        out["event_guard"] = eg or None
        return out


def _derivatives_pressure(
    cffex_dim,
    cffex_if_chg,
    cffex_im_chg,
    im_basis,
    net_gex_yi,
    oi_pcr,
    opt_dim,
    derivative_policy: Any | None,
):
    l3_score = 0.0
    l3_parts: list[str] = []
    if cffex_im_chg is not None or cffex_if_chg is not None:
        inst_net = (cffex_im_chg or 0.0) + (cffex_if_chg or 0.0)
        l3_score += _clamp(inst_net / 120.0, -45.0, 45.0)
        l3_parts.append(f"中金所机构净变 {inst_net:+.0f}手")
    elif cffex_dim is not None and str(cffex_dim.get("signal") or "") != "待同步":
        t_cf = _safe_float(cffex_dim.get("temperature"))
        if t_cf is not None:
            l3_score += _clamp((50.0 - t_cf) * 1.1, -40.0, 40.0)
        l3_parts.append(str(cffex_dim.get("signal")))
    derivative_policy_cfg = typed_policy(derivative_policy, DerivativeSignalPolicy)
    if net_gex_yi is not None:
        l3_score += _clamp(net_gex_yi * derivative_policy_cfg.gex_scale, -25.0, 20.0)
        l3_parts.append(f"期权Net GEX {net_gex_yi:+.2f}亿")
    if oi_pcr is not None:
        # 极高 PCR (>95%) 往往代表卖沽护盘/恐慌临近反转，偏右侧保护；极低 (<55%) 为认购过热
        if oi_pcr >= derivative_policy_cfg.pcr_high:
            l3_score += 12.0
        elif oi_pcr <= derivative_policy_cfg.pcr_low:
            l3_score -= 12.0
        l3_parts.append(f"持仓PCR {oi_pcr:.1f}%")
    elif opt_dim is not None and str(opt_dim.get("signal") or "") != "待同步":
        l3_parts.append(str(opt_dim.get("signal")))
    if im_basis is not None:
        l3_score += _clamp((im_basis + 6.0) * 2.2, -25.0, 20.0)
        l3_parts.append(f"IM年化基差 {im_basis:+.1f}%")
    return l3_score, l3_parts


def _resonance_regime(bear_layers, bull_layers, composite_score, divergences: list[dict[str, Any]]):
    if any(d["severity"] == "critical" for d in divergences):
        regime_code = "SYSTEMIC_RISK_OFF"
        regime_label = "跨层系统性避险"
    elif any(d["code"] == "TOP_DISTRIBUTION_DIVERGENCE" for d in divergences):
        regime_code = "TOP_DIVERGENCE"
        regime_label = "高位背离警戒"
    elif any(d["code"] == "BOTTOM_INSTITUTIONAL_ACCUMULATION" for d in divergences):
        regime_code = "BOTTOM_RESONANCE"
        regime_label = "机构左侧托底共振"
    elif bull_layers >= 4 and bear_layers == 0:
        regime_code = "BULL_RESONANCE"
        regime_label = "全链路多头共振"
    elif composite_score >= 18.0:
        regime_code = "CONSTRUCTIVE"
        regime_label = "多维偏暖可为"
    elif composite_score <= -18.0:
        regime_code = "DEFENSIVE"
        regime_label = "偏弱防守蓄势"
    else:
        regime_code = "MIXED_ROTATION"
        regime_label = "跨层分化结构轮动"
    return regime_code, regime_label
