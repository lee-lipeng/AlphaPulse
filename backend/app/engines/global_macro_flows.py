from __future__ import annotations

import math
from typing import Any

from .global_macro_common import (
    _clamp,
    _latest_val,
    _pct_change_lookback,
)


class GlobalMacroEngineFlowsMixin:
    def _build_flows_positioning_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
        cot_rows: list[dict[str, Any]],
        anchors: list[dict[str, Any]],
        rates: dict[str, Any],
        cycle_risk: dict[str, Any],
    ) -> dict[str, Any]:
        """构建 L4 华尔街聪明钱 CFTC COT 持仓雷达、日元套息脆弱度仪表与全球 ETF 资金流向矩阵。"""
        # 1. CFTC COT 持仓与拥挤度标签
        cot_items: list[dict[str, Any]] = []
        jpy_cot: dict[str, Any] | None = None
        for r in cot_rows:
            rtype = str(r.get("report_type") or "")
            pct52 = r.get("cot_pctile_52w")
            z156 = r.get("cot_zscore_156w")
            am_net = r.get("asset_mgr_net")
            lv_net = r.get("lev_funds_net")
            mm_net = r.get("managed_money_net")
            primary_net = lv_net if rtype == "tff" else mm_net

            if pct52 is None:
                crowd = "样本积累中"
            elif pct52 >= 90.0:
                crowd = "极端拥挤多头"
            elif pct52 <= 10.0:
                crowd = "极端拥挤空头"
            elif pct52 >= 78.0:
                crowd = "偏多拥挤"
            elif pct52 <= 22.0:
                crowd = "偏空拥挤"
            else:
                crowd = "中性区间"

            # 识别长线机构（Asset Manager）与对冲基金（Leveraged Funds）的显著多空分歧
            divergence = bool(
                rtype == "tff"
                and am_net is not None
                and lv_net is not None
                and (am_net * lv_net < 0)
                and abs(am_net) > 15000
                and abs(lv_net) > 15000
            )
            item = {
                "report_type": rtype,
                "market_code": str(r.get("market_code") or ""),
                "market_name": str(r.get("market_name") or ""),
                "asset_class": str(r.get("asset_class") or ""),
                "report_date": str(r.get("report_date") or ""),
                "open_interest": float(r.get("open_interest") or 0.0),
                "asset_mgr_net": am_net,
                "lev_funds_net": lv_net,
                "dealer_net": r.get("dealer_net"),
                "managed_money_net": mm_net,
                "primary_net": primary_net,
                "net_chg_1w": r.get("net_chg_1w"),
                "cot_pctile_52w": pct52,
                "cot_zscore_156w": z156,
                "crowding_tag": crowd,
                "divergence_flag": divergence,
            }
            cot_items.append(item)
            if item["market_code"] == "097741":
                jpy_cot = item

        # 2. 日元套息交易（Yen Carry Trade）脆弱度仪表盘 (0-100)
        usdjpy_anchor = next((a for a in anchors if a.get("code") == "fx_susdjpy"), None)
        usdjpy_px = float(usdjpy_anchor["price"]) if usdjpy_anchor else None
        usdjpy_pct = float(usdjpy_anchor["pct_chg"]) if usdjpy_anchor else None
        us_rate = float(l_map["CB_RATE_US"]["value"]) if "CB_RATE_US" in l_map else (rates["spreads"].get("us_effr"))
        jp_rate = float(l_map["CB_RATE_JP"]["value"]) if "CB_RATE_JP" in l_map else None
        us_jp_spread_bp = round((us_rate - jp_rate) * 100.0, 0) if (us_rate is not None and jp_rate is not None) else None
        vix = cycle_risk["recession_credit_radar"].get("vix")

        yc_score = 22.0
        yc_factors: list[str] = []
        if usdjpy_px is not None:
            if usdjpy_px >= 158.0:
                yc_score += 24.0
                yc_factors.append(f"USD/JPY 达 {usdjpy_px:.2f} 处于财务省干预与平仓高敏感带")
            elif usdjpy_px >= 150.0:
                yc_score += 14.0
                yc_factors.append(f"USD/JPY {usdjpy_px:.2f} 偏高，积累套息多头脆弱性")
        if usdjpy_pct is not None and usdjpy_pct <= -0.85:
            yc_score += 22.0
            yc_factors.append(f"日元单日急升（USD/JPY {usdjpy_pct:+.2f}%），疑似触发套息止损盘")
        if jpy_cot is not None and jpy_cot.get("cot_pctile_52w") is not None:
            jp_pct = float(jpy_cot["cot_pctile_52w"])
            if jp_pct <= 12.0:
                yc_score += 28.0
                yc_factors.append(f"CFTC 杠杆基金日元净空头极端拥挤（52W 分位仅 {jp_pct:.1f}%）")
            elif jp_pct <= 28.0:
                yc_score += 14.0
                yc_factors.append(f"CFTC 日元杠杆空头偏拥挤（52W 分位 {jp_pct:.1f}%）")
            elif jp_pct >= 80.0:
                yc_score -= 10.0
                yc_factors.append(f"CFTC 杠杆基金已转向日元净多头（52W 分位 {jp_pct:.1f}%），空头踩踏风险缓和")
        if vix is not None and vix >= 22.0:
            yc_score += _clamp((vix - 18.0) * 1.6, 5.0, 24.0)
            yc_factors.append(f"CBOE VIX 升至 {vix:.1f}，压迫套息策略波动率目标强平")
        if jp_rate is not None and jp_rate >= 0.50:
            yc_score += 8.0
            yc_factors.append(f"日本央行利率升至 {jp_rate:.2f}%，融资端成本持续抬升")

        yc_score = round(_clamp(yc_score, 5.0, 100.0), 1)
        if yc_score >= 75.0:
            yc_lvl, yc_lbl = "critical", "高危平仓预警区"
            yc_diag = "日元套息拥挤度与波动/汇率催化共振，警惕纳指、日经、黄金等风险资产遭遇跨市场流动性抽血。"
        elif yc_score >= 55.0:
            yc_lvl, yc_lbl = "high", "脆弱度升温警戒"
            yc_diag = "日元汇率与套息仓位已具较高敏感度，密切盯防日本央行鹰派表态或美国疲软数据引发急跌。"
        elif yc_score >= 35.0:
            yc_lvl, yc_lbl = "elevated", "中等关注区间"
            yc_diag = "套息交易维持运转，但需持续跟踪美日利差变化与 CFTC 日元持仓拥挤度。"
        else:
            yc_lvl, yc_lbl = "low", "低脆弱度平稳区"
            yc_diag = "日元套息平仓系统性冲击风险较低，跨市场杠杆传导平稳。"

        yen_carry = {
            "score": yc_score,
            "level": yc_lvl,
            "label": yc_lbl,
            "usdjpy_price": round(usdjpy_px, 2) if usdjpy_px is not None else None,
            "usdjpy_pct_chg": usdjpy_pct,
            "jpy_cot_pctile_52w": jpy_cot.get("cot_pctile_52w") if jpy_cot else None,
            "jpy_lev_net": jpy_cot.get("lev_funds_net") if jpy_cot else None,
            "us_jp_policy_spread_bp": us_jp_spread_bp,
            "vix": vix,
            "factors": yc_factors or ["暂无显著套息极端拥挤信号"],
            "diagnosis": yc_diag,
        }

        # 3. 全球 13 只核心 ETF 相对强弱与动量矩阵（100% 国内新浪直连）
        etf_defs: tuple[tuple[str, str, str], ...] = (
            ("SPY", "标普500", "美股大盘"),
            ("QQQ", "纳斯达克100", "美股科技"),
            ("IWM", "罗素2000", "美股小盘"),
            ("VGK", "欧洲股市", "发达非美"),
            ("EWJ", "日本股市", "发达非美"),
            ("EEM", "新兴市场", "新兴市场"),
            ("FXI", "中国大盘", "中国离岸"),
            ("KWEB", "中概互联", "中国离岸"),
            ("TLT", "20Y+美债", "利率债券"),
            ("HYG", "高收益信用债", "信用债"),
            ("LQD", "投资级公司债", "信用债"),
            ("GLD", "黄金现货", "贵金属"),
            ("UUP", "美元指数多头", "汇率"),
        )
        etf_rows: list[dict[str, Any]] = []
        for sym, name, grp in etf_defs:
            seq = s_map.get(f"ETF_{sym}", [])
            close_v, dt = _latest_val(seq)
            if close_v is None:
                continue
            r5 = _pct_change_lookback(seq, 5)
            r20 = _pct_change_lookback(seq, 20)
            r60 = _pct_change_lookback(seq, 60)
            trend = (
                "强势领涨" if (r20 is not None and r20 >= 3.5)
                else ("温和走强" if (r20 is not None and r20 >= 0.8)
                      else ("显著走弱" if (r20 is not None and r20 <= -3.5)
                            else ("偏弱承压" if (r20 is not None and r20 <= -0.8) else "震荡整理")))
            )
            etf_rows.append(
                {
                    "symbol": sym,
                    "name": name,
                    "group": grp,
                    "close": round(close_v, 2),
                    "as_of": dt,
                    "ret_5d": r5,
                    "ret_20d": r20,
                    "ret_60d": r60,
                    "trend_label": trend,
                }
            )
        etf_rows.sort(key=lambda x: x["ret_20d"] if x["ret_20d"] is not None else -999.0, reverse=True)

        # 4. 5 大华尔街跨资产资金流比率（EM/DM、成长/小盘、信用/国债、股/金）
        ratio_defs = (
            ("EEM/SPY", "新兴 / 美股 (资金外溢度)", "ETF_EEM", "ETF_SPY", "资金向非美新兴外溢", "资金单边回流美股"),
            ("QQQ/IWM", "科技巨头 / 小盘周期", "ETF_QQQ", "ETF_IWM", "长久期大盘科技占优", "周期小盘广度扩散"),
            ("HYG/TLT", "高收益债 / 长久期美债", "ETF_HYG", "ETF_TLT", "风险偏好扩张 (Risk-On)", "避险转入主权长债"),
            ("HYG/LQD", "高收益 / 投资级 (信用压缩)", "ETF_HYG", "ETF_LQD", "低评级信用利差收敛", "信用分层避险升温"),
            ("SPY/GLD", "标普权益 / 黄金避险", "ETF_SPY", "ETF_GLD", "权益风险资产跑赢黄金", "避险/抗滞胀黄金占优"),
        )
        cross_ratios: list[dict[str, Any]] = []
        for pair, lbl, n_sid, d_sid, up_sig, dn_sig in ratio_defs:
            nm = {str(r["obs_date"]): float(r["value"]) for r in s_map.get(n_sid, [])}
            dm = {str(r["obs_date"]): float(r["value"]) for r in s_map.get(d_sid, [])}
            common = sorted(d for d in nm if d in dm and dm[d] > 1e-9)
            if len(common) < 22:
                continue
            vals = [nm[d] / dm[d] for d in common]
            cur = vals[-1]
            c20 = round((cur / vals[-21] - 1.0) * 100.0, 2)
            c60 = round((cur / vals[-61] - 1.0) * 100.0, 2) if len(vals) > 60 else None
            win = vals[-252:]
            mean_v = sum(win) / len(win)
            std_v = math.sqrt(sum((x - mean_v) ** 2 for x in win) / len(win))
            z252 = round((cur - mean_v) / std_v, 2) if std_v > 1e-9 else 0.0
            cross_ratios.append(
                {
                    "pair": pair,
                    "label": lbl,
                    "latest_ratio": round(cur, 4),
                    "chg_20d_pct": c20,
                    "chg_60d_pct": c60,
                    "zscore_252d": z252,
                    "signal": up_sig if c20 >= 0.8 else (dn_sig if c20 <= -0.8 else "相对均衡震荡"),
                }
            )

        return {
            "cot_available": len(cot_items) > 0,
            "cot_as_of": cot_items[0]["report_date"] if cot_items else None,
            "cot_positioning": cot_items,
            "yen_carry_fragility": yen_carry,
            "global_etf_flows": etf_rows,
            "cross_asset_ratios": cross_ratios,
        }

    async def get_cot_detail(self, market_code: str, limit: int = 156) -> dict[str, Any]:
        """查询单个期货品种近 3 年 CFTC COT 持仓历史（供前端钻取与 MCP 工具调用）。"""
        rows = await self._lake.run_async(self._lake.get_cftc_cot_history, market_code, limit)
        return {
            "market_code": market_code,
            "market_name": rows[-1]["market_name"] if rows else market_code,
            "count": len(rows),
            "history": rows,
        }

    # =========================================================================
    # 7. L4/L5 两级全球股市与大类资产传导剧本（全球定价锚 + 港A/ETF实盘落地）
    # =========================================================================
    def _build_two_tier_equity_playbook(
        self,
        liquidity: dict[str, Any],
        rates: dict[str, Any],
        cycle_risk: dict[str, Any],
        anchors: list[dict[str, Any]],
        a_share_res: dict[str, Any] | None,
    ) -> dict[str, Any]:
        liq_reg = liquidity["regime"]
        q_code = cycle_risk["quadrant"]["code"]
        ds_zone = cycle_risk["dollar_smile"]["zone"]
        risk_temp = float(cycle_risk["risk_temperature"])
        real_10y = rates["us10y_decomposition"]["real_10y_tips"]
        real_chg20 = rates["us10y_decomposition"]["real_chg_20d_bp"]
        cn_us_bp = rates["spreads"]["cn_us_10y_spread_bp"]
        m1_m2 = liquidity["china_credit_pulse"]["m1_m2_scissors"]
        cn_pmi = cycle_risk["recession_credit_radar"]["cn_pmi_mfg"]
        net_cut = rates["cb_diffusion"]["net_cutting"]

        liq_bias = 28 if liq_reg == "expanding" else (-32 if liq_reg in ("tightening", "draining") else (10 if liq_reg == "cn_easing" else 0))
        real_rate_drag = (
            -25 if (real_10y is not None and real_10y >= 2.2) else (18 if (real_10y is not None and real_10y <= 1.5) else 0)
        )
        if real_chg20 is not None and real_chg20 >= 20.0:
            real_rate_drag -= 15
        elif real_chg20 is not None and real_chg20 <= -20.0:
            real_rate_drag += 15

        def _stance(score: float) -> str:
            if score >= 30:
                return "顺风偏多"
            if score >= 10:
                return "温和偏多"
            if score <= -30:
                return "逆风防御"
            if score <= -10:
                return "温和承压"
            return "中性分化"

        # Tier 1：全球 10 大资产客观定价矩阵
        us_tech_sc = _clamp(
            liq_bias + real_rate_drag
            + (24 if q_code == "goldilocks" else (-22 if q_code == "stagflation" else (-15 if q_code == "deflation" else 4)))
            + (14 if ds_zone == "right_exceptionalism" else (-20 if ds_zone == "left_stress" else 8))
            + (10 if net_cut >= 2 else 0),
            -95, 95,
        )
        us_broad_sc = _clamp(
            liq_bias * 0.8 + real_rate_drag * 0.45
            + (22 if q_code == "goldilocks" else (12 if q_code == "reflation" else -22))
            + (15 if ds_zone == "right_exceptionalism" else (-22 if ds_zone == "left_stress" else 6)),
            -95, 95,
        )
        eu_jp_sc = _clamp(
            liq_bias * 0.6
            + (18 if q_code in ("goldilocks", "reflation") else -20)
            + (15 if ds_zone == "bottom_recovery" else (-18 if ds_zone == "left_stress" else -5))
            + (8 if net_cut >= 2 else 0),
            -95, 95,
        )
        em_sc = _clamp(
            liq_bias * 0.85
            + (28 if ds_zone == "bottom_recovery" else (-35 if ds_zone == "left_stress" else (-18 if ds_zone == "right_exceptionalism" else 0)))
            + (18 if q_code == "goldilocks" else (12 if q_code == "reflation" else -20)),
            -95, 95,
        )
        hk_sc = _clamp(
            em_sc * 0.55 + real_rate_drag * 0.65
            + (16 if (cn_pmi is not None and cn_pmi >= 50.0) else -8)
            + (10 if (m1_m2 is not None and m1_m2 > -4.0) else -4),
            -95, 95,
        )
        cn_a_sc = _clamp(
            (18 if (cn_pmi is not None and cn_pmi >= 50.0) else -8)
            + (14 if (m1_m2 is not None and m1_m2 > -4.0) else -6)
            + (16 if ds_zone == "bottom_recovery" else (-20 if ds_zone == "left_stress" else -6 if ds_zone == "right_exceptionalism" else 4))
            + (12 if (cn_us_bp is not None and cn_us_bp > -160) else -8)
            + liq_bias * 0.35,
            -95, 95,
        )
        gold_sc = _clamp(
            -real_rate_drag * 0.9
            + (24 if q_code in ("stagflation", "deflation") else (10 if q_code == "reflation" else 0))
            + (18 if ds_zone == "bottom_recovery" else (12 if risk_temp >= 60 else -6))
            + (10 if liq_reg == "expanding" else 0),
            -95, 95,
        )
        us_bond_sc = _clamp(
            (32 if q_code == "deflation" else (-28 if q_code in ("reflation", "stagflation") else 8))
            + (18 if risk_temp >= 62 else -5)
            + (12 if net_cut >= 2 else 0),
            -95, 95,
        )
        cn_bond_sc = _clamp(
            (24 if (cn_pmi is not None and cn_pmi < 50.0) else -6)
            + (14 if q_code == "deflation" else -6)
            + (10 if (liquidity["china_credit_pulse"]["lpr_1y"] is not None and liquidity["china_credit_pulse"]["lpr_1y"] <= 3.5) else 0),
            -95, 95,
        )
        comm_sc = _clamp(
            (32 if q_code == "reflation" else (12 if q_code == "goldilocks" else (8 if q_code == "stagflation" else -32)))
            + (20 if ds_zone == "bottom_recovery" else (-22 if ds_zone == "left_stress" else -6))
            + (14 if (cn_pmi is not None and cn_pmi >= 50.0) else -8),
            -95, 95,
        )

        q_short = str(cycle_risk["quadrant"]["label"]).split("（")[0]
        ds_short = str(cycle_risk["dollar_smile"]["label"])
        tier1_global_matrix = [
            {
                "asset_id": "us_tech", "name": "美股成长科技（纳指/费半）", "group": "海外股市",
                "score": round(us_tech_sc, 1), "stance": _stance(us_tech_sc),
                "etf_proxy": "513100.SH", "driver": f"{liquidity['signal']} · 实际利率{'高压' if real_rate_drag < 0 else '温和'}",
            },
            {
                "asset_id": "us_broad", "name": "美股宽基价值（标普500）", "group": "海外股市",
                "score": round(us_broad_sc, 1), "stance": _stance(us_broad_sc),
                "etf_proxy": "513500.SH", "driver": f"经济周期[{q_short}] · {ds_short}",
            },
            {
                "asset_id": "eu_jp", "name": "欧洲与日本股市（DAX/日经）", "group": "海外股市",
                "score": round(eu_jp_sc, 1), "stance": _stance(eu_jp_sc),
                "etf_proxy": "", "driver": f"全球央行扩散度 {net_cut:+d} · 欧日制造业周期",
            },
            {
                "asset_id": "em_equity", "name": "新兴市场股市（EM）", "group": "海外股市",
                "score": round(em_sc, 1), "stance": _stance(em_sc),
                "etf_proxy": "", "driver": f"{ds_short}主导跨境美元外溢/回流效应",
            },
            {
                "asset_id": "hk_equity", "name": "港股离岸市场（恒生/恒科）", "group": "中国资产",
                "score": round(hk_sc, 1), "stance": _stance(hk_sc),
                "etf_proxy": "513330.SH", "driver": "对美债实际利率与外资风险偏好双敏感",
            },
            {
                "asset_id": "cn_a_share", "name": "中国 A 股核心资产（沪深300）", "group": "中国资产",
                "score": round(cn_a_sc, 1), "stance": _stance(cn_a_sc),
                "etf_proxy": "510300.SH", "driver": "内生信用/PMI为主锚，中美利差与汇率决定外资边际",
            },
            {
                "asset_id": "gold", "name": "黄金（COMEX Gold）", "group": "避险与大宗",
                "score": round(gold_sc, 1), "stance": _stance(gold_sc),
                "etf_proxy": "518880.SH", "driver": "实际利率反向 + 财政赤字与滞胀/避险对冲",
            },
            {
                "asset_id": "us_bond", "name": "美债长端（US10Y/TLT）", "group": "主权利率债",
                "score": round(us_bond_sc, 1), "stance": _stance(us_bond_sc),
                "etf_proxy": "", "driver": f"收益率曲线[{rates['curve_regime']['label']}]",
            },
            {
                "asset_id": "cn_bond", "name": "中债长端（CN10Y/30Y）", "group": "主权利率债",
                "score": round(cn_bond_sc, 1), "stance": _stance(cn_bond_sc),
                "etf_proxy": "511090.SH", "driver": "国内降息周期与名义增长节奏主导",
            },
            {
                "asset_id": "commodities", "name": "工业金属与能源（伦铜/原油）", "group": "避险与大宗",
                "score": round(comm_sc, 1), "stance": _stance(comm_sc),
                "etf_proxy": "", "driver": "中国信用周期 + 全球再通胀预期 + 美元方向",
            },
        ]

        # Tier 2：AlphaPulse A股风格落地映射 + 与现有五维晴雨表内外共振诊断
        a_style_tilts = [
            {
                "style": "红利低波与央国企价值",
                "etf": "510880.SH / 512890.SH",
                "bias": "超配防御" if (risk_temp >= 55 or q_code in ("stagflation", "deflation") or real_rate_drag < 0) else "底仓配置",
                "rationale": "高实际利率或全球避险升温期具备类债防御与现金流优势",
            },
            {
                "style": "科技成长 / 半导体 / AI 硬件",
                "etf": "512480.SH / 588000.SH",
                "bias": "顺风进攻" if (us_tech_sc >= 15 and risk_temp < 55) else ("精选结构" if us_tech_sc >= -10 else "严控估值"),
                "rationale": "高度联动纳指/费城半导体映射与美债 10Y 实际利率折现率",
            },
            {
                "style": "黄金有色与上游周期资源",
                "etf": "518880.SH",
                "bias": "重点受益" if (gold_sc >= 15 or comm_sc >= 15) else "中性观察",
                "rationale": "受益于再通胀/滞胀对冲、弱美元外溢或中国信用脉冲修复",
            },
            {
                "style": "跨境全球全天候分散",
                "etf": "513100.SH / 513500.SH / 511090.SH",
                "bias": "均衡对冲" if ds_zone in ("right_exceptionalism", "left_stress") else "按动量轮动",
                "rationale": "强美元阶段利用美股/黄金/国债分散单一市场汇率与估值风险（注意场内溢价率）",
            },
        ]

        resonance_note = "A 股五维晴雨表待同步，暂仅输出全球宏观单边视角"
        a_temp: float | None = None
        if a_share_res and a_share_res.get("temperature_score") is not None:
            a_temp = float(a_share_res["temperature_score"])
            if cn_a_sc >= 10 and a_temp <= 40:
                resonance_note = f"【内外共振黄金布局窗口】全球宏观对港A温和顺风 ({cn_a_sc:+.0f}) + A股五维温度偏冷 ({a_temp:.1f}°)，高赔率左侧/右侧共振"
            elif cn_a_sc <= -15 and a_temp >= 70:
                resonance_note = f"【内外双重过热警示】全球宏观逆风 ({cn_a_sc:+.0f}) + A股五维拥挤偏热 ({a_temp:.1f}°)，建议严格防御控仓"
            elif cn_a_sc <= -10 and a_temp <= 35:
                resonance_note = f"【外压内托结构市】外部美元/利率施压 ({cn_a_sc:+.0f})，但A股内部已近冰点 ({a_temp:.1f}°)，下行有国家队/ERP托底，宜守红利等外部拐点"
            else:
                resonance_note = f"【内外均衡结构分化】全球宏观总分 {cn_a_sc:+.0f} × A股五维温度 {a_temp:.1f}° ({a_share_res.get('regime_label', '')})，遵循主线与风险预算"

        # 生成 Top 3 机会与 Top 3 尾部风险（带差异化量化证伪红线）
        sorted_assets = sorted(tier1_global_matrix, key=lambda x: x["score"], reverse=True)
        _asset_falsification: dict[str, str] = {
            "cn_bond": "若国内宽信用超预期带动社融/PMI 连续回升且中债 10Y 突破上行趋势则止盈",
            "gold": "若美债 10Y 实际利率飙升超 +25bp 或美元指数大幅破位上行则逻辑削弱",
            "us_tech": "若 US10Y 实际利率突破 2.4% 或美元净流动性连续 4 周大幅抽水则降仓",
            "us_broad": "若 US HY OAS 突破 4.5% 或萨姆规则触发 >=0.50pp 衰退警报则切换防御",
            "commodities": "若中国制造业 PMI 持续萎缩或美元转入避险单边走强则顺周期逻辑失效",
            "cn_a_share": "若离岸人民币急贬叠加北向/社融走弱则收缩弹性仓位",
            "hk_equity": "若美债长端急升且恒生科技跌破 20 日趋势线则等待流动性拐点",
            "us_bond": "若美国核心通胀反弹引发美债熊陡及期限溢价跳升则缩短久期",
        }
        opportunities = [
            {
                "title": (
                    f"{item['name']}（{item['stance']} · 评分 {int(item['score'] + (0.5 if item['score'] >= 0 else -0.5)):+d}）"
                    if item["score"] > 0
                    else f"{item['name']}（相对抗跌/对冲观察 · 评分 {int(item['score'] + (0.5 if item['score'] >= 0 else -0.5)):+d}）"
                ),
                "logic": item["driver"],
                "falsification": _asset_falsification.get(
                    item["asset_id"],
                    "若高收益债利差 HY OAS 突破 4.5% 或央行转向超预期鹰派则逻辑削弱",
                ),
            }
            for item in sorted_assets[:3]
        ]

        risks: list[dict[str, str]] = []
        rc = cycle_risk["recession_credit_radar"]
        if rc["hy_oas_pct"] is not None and rc["hy_oas_pct"] >= 4.0:
            risks.append({
                "title": f"高收益债信用利差抬头（HY OAS {rc['hy_oas_pct']:.2f}%）",
                "logic": "企业融资成本上行通常领先股市盈利下修与估值收缩",
                "falsification": "HY OAS 回落至 3.6% 以下则信用警报解除",
            })
        if real_10y is not None and real_10y >= 2.1:
            risks.append({
                "title": f"美债实际利率高位压制（10Y TIPS {real_10y:.2f}%）",
                "logic": "长久期科技股、纳指高估值板块与港股成长面临折现率抽水压力",
                "falsification": "10Y TIPS 回落至 1.85% 下方则释放成长股估值弹性",
            })
        if rc["sahm_rule"] is not None and rc["sahm_rule"] >= 0.35:
            risks.append({
                "title": f"美国劳动力市场降温逼近萨姆阈值（{rc['sahm_rule']:.2f}pp）",
                "logic": "若触发 >=0.50pp 衰退规则，市场将从“交易降息”切换为“交易盈利衰退”",
                "falsification": "初请失业金回落且萨姆规则重回 0.30pp 下方",
            })
        if liq_reg in ("tightening", "draining"):
            risks.append({
                "title": f"美元流动性边际收缩（{liquidity['signal']}）",
                "logic": "TGA 回补或缩表抽水导致风险资产边际增量资金减少，波动率放大",
                "falsification": "USD 净流动性 4 周变动重新转正且准备金企稳 >3000B",
            })
        if len(risks) < 3:
            risks.append({
                "title": "全球货币政策异步与汇率剧烈波动风险",
                "logic": f"当前美元处于「{cycle_risk['dollar_smile']['label']}」，警惕套息交易平仓与跨境资金切换引发的短期踩踏",
                "falsification": "DXY 稳定在 99–103 区间且 USD/JPY 日波动收窄",
            })
        if len(risks) < 3:
            risks.append({
                "title": "宏观数据修正与再通胀二次抬头风险",
                "logic": "若能源价格或核心服务通胀反弹迫使央行延后宽松，收益率曲线熊陡将引发股债双杀",
                "falsification": "美国核心 PCE 与 5Y5Y 远期通胀预期维持在 2.4% 附近温和锚定",
            })
        if len(risks) < 3:
            risks.append({
                "title": "主权财政赤字扩张与期限溢价上行风险",
                "logic": "美债高赤字供给或地缘冲击可能推高期限溢价与无风险折现率，压制全球长久期权益估值",
                "falsification": "10Y 期限溢价稳定在 0.80% 下方且国债拍卖需求平稳",
            })

        top_pick = sorted_assets[0]["name"]
        weak_pick = sorted_assets[-1]["name"]
        # 统一采用标准四舍五入（与前端 JS toFixed(0) 一致），避免 Python 银行家舍入导致 18.5 显示 18 vs 19 差 1 分
        risk_temp_int = int(risk_temp + 0.5) if risk_temp >= 0 else -int(-risk_temp + 0.5)
        cio_headline = (
            f"当前处于「{cycle_risk['quadrant']['label'].split('（')[0]}」×「{liquidity['signal']}」×「{cycle_risk['dollar_smile']['label']}」，"
            f"风险温度 {risk_temp_int}/100；相对顺风：{top_pick}，相对承压：{weak_pick}。"
        )

        return {
            "cio_headline": cio_headline,
            "tier1_global_matrix": tier1_global_matrix,
            "tier2_a_share_styles": a_style_tilts,
            "a_share_cross_verification": {
                "a_share_temperature": a_temp,
                "a_share_regime": a_share_res.get("regime_label") if a_share_res else None,
                "diagnosis": resonance_note,
            },
            "opportunities": opportunities[:3],
            "risks": risks[:3],
        }
