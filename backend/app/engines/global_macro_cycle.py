from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from app.core.calendar import CN_TZ

from .global_macro_common import (
    _align_ffill_value,
    _clamp,
    _delta_lookback,
    _latest_val,
    _pct_change_lookback,
    _percentile_rank,
)


class GlobalMacroEngineCycleMixin:
    # =========================================================================
    # 6. L3 增长-通胀四象限、衰退/信用雷达与美元微笑曲线
    # =========================================================================
    def _build_cycle_and_risk_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
        anchors: list[dict[str, Any]],
        rates: dict[str, Any],
    ) -> dict[str, Any]:
        def _v(sid: str) -> float | None:
            return round(float(l_map[sid]["value"]), 3) if sid in l_map else None

        # --- A. 增长动量轴 [-100, +100]（严格可审计因子明细，融合 OECD CLI 领先指标） ---
        g_signals: list[dict[str, Any]] = []
        cli_us = _v("OECD_CLI_US")
        if cli_us is not None:
            sc = _clamp((cli_us - 100.0) * 26.0, -45.0, 45.0)
            g_signals.append({"name": "OECD美国领先指标CLI", "value": cli_us, "score": round(sc, 1)})
        cli_cn = _v("OECD_CLI_CN")
        if cli_cn is not None:
            sc = _clamp((cli_cn - 100.0) * 16.0, -40.0, 40.0)
            g_signals.append({"name": "OECD中国领先指标CLI", "value": cli_cn, "score": round(sc, 1)})
        cn_pmi = _v("CN_PMI_MFG")
        if cn_pmi is not None:
            sc = _clamp((cn_pmi - 50.0) * 18.0, -45.0, 45.0)
            g_signals.append({"name": "中国制造业PMI", "value": cn_pmi, "score": round(sc, 1)})
        de_ifo = _v("DE_IFO")
        if de_ifo is not None:
            sc = _clamp((de_ifo - 90.0) * 3.5, -35.0, 35.0)
            g_signals.append({"name": "德国IFO景气", "value": de_ifo, "score": round(sc, 1)})
        sahm = _v("US_SAHM_RULE")
        if sahm is not None:
            sc = _clamp((0.25 - sahm) * 120.0, -60.0, 30.0)
            g_signals.append({"name": "美国萨姆规则(反向)", "value": sahm, "score": round(sc, 1)})
        sloos = _v("US_SLOOS_CI")
        if sloos is not None:
            sc = _clamp((10.0 - sloos) * 1.4, -45.0, 35.0)
            g_signals.append({"name": "SLOOS银行信贷(反向)", "value": sloos, "score": round(sc, 1)})
        hy_oas = _v("US_HY_OAS")
        if hy_oas is not None:
            sc = _clamp((4.0 - hy_oas) * 24.0, -60.0, 40.0)
            g_signals.append({"name": "美国高收益债利差(反向)", "value": hy_oas, "score": round(sc, 1)})
        us_2s10s = rates["spreads"]["us_2s10s_bp"]
        if us_2s10s is not None:
            sc = _clamp(us_2s10s * 0.35, -30.0, 30.0)
            g_signals.append({"name": "美债2s10s斜率", "value": us_2s10s, "score": round(sc, 1)})

        growth_score = (
            round(_clamp(sum(x["score"] for x in g_signals) / max(1, len(g_signals)) * 1.8, -100.0, 100.0), 1)
            if g_signals
            else 0.0
        )

        # --- B. 通胀动量轴 [-100, +100]（以全球央行 2.3%-2.5% 为中性锚） ---
        i_signals: list[dict[str, Any]] = []
        us_cpi = _v("US_CPI_YOY")
        if us_cpi is not None:
            sc = _clamp((us_cpi - 2.5) * 28.0, -55.0, 65.0)
            i_signals.append({"name": "美国CPI同比", "value": us_cpi, "score": round(sc, 1)})
        us_pce = _v("US_CORE_PCE_YOY")
        if us_pce is not None:
            sc = _clamp((us_pce - 2.4) * 32.0, -55.0, 65.0)
            i_signals.append({"name": "美国核心PCE", "value": us_pce, "score": round(sc, 1)})
        be10 = _v("US_10Y_BREAKEVEN")
        if be10 is not None:
            sc = _clamp((be10 - 2.30) * 75.0, -45.0, 55.0)
            i_signals.append({"name": "美债10Y通胀预期", "value": be10, "score": round(sc, 1)})
        cn_cpi = _v("CN_CPI_YOY")
        if cn_cpi is not None:
            sc = _clamp((cn_cpi - 1.5) * 18.0, -35.0, 35.0)
            i_signals.append({"name": "中国CPI同比", "value": cn_cpi, "score": round(sc, 1)})
        cn_ppi = _v("CN_PPI_YOY")
        if cn_ppi is not None:
            sc = _clamp(cn_ppi * 8.0, -35.0, 35.0)
            i_signals.append({"name": "中国PPI同比", "value": cn_ppi, "score": round(sc, 1)})

        inflation_score = (
            round(_clamp(sum(x["score"] for x in i_signals) / max(1, len(i_signals)) * 1.6, -100.0, 100.0), 1)
            if i_signals
            else 0.0
        )

        # 桥水四象限判定
        q_code, q_desc, q_label, q_winners = _macro_quadrant(growth_score, inflation_score)

        # 构造过去 12 个月四象限移动轨迹（基于月度 PMI / CPI 真实历史序列）
        trajectory = _macro_trajectory(s_map)

        # --- C. 衰退与信用风险温度计 (0=极度安全, 100=系统性危局) ---
        nfci = _v("US_NFCI")
        stlfsi = _v("US_STLFSI")
        vix = _v("GLOBAL_VIX")
        ig_oas = _v("US_IG_OAS")
        ccc_oas = _v("US_CCC_OAS")
        claims_4w = _v("US_INITIAL_CLAIMS_4W")
        debt_t = _v("US_DEBT_TOTAL")
        debt_rate = _v("US_DEBT_AVG_RATE")

        risk_parts: list[float] = []
        if hy_oas is not None:
            # HY OAS 2.8% -> 15; 4.0% -> 45; 5.5% -> 82; >=7% -> 100
            risk_parts.append(_clamp((hy_oas - 2.2) / 4.5 * 100.0, 5.0, 100.0))
        if sahm is not None:
            risk_parts.append(_clamp(sahm / 0.65 * 100.0, 5.0, 100.0))
        if nfci is not None:
            # NFCI -0.5 -> 20; 0.0 -> 55; +0.8 -> 95
            risk_parts.append(_clamp(55.0 + nfci * 55.0, 5.0, 100.0))
        if vix is not None:
            risk_parts.append(_clamp((vix - 11.0) / 24.0 * 100.0, 5.0, 100.0))
        if sloos is not None:
            risk_parts.append(_clamp(35.0 + sloos * 1.1, 5.0, 100.0))
        if cn_pmi is not None and not risk_parts:
            risk_parts.append(_clamp(50.0 + (50.0 - cn_pmi) * 12.0, 15.0, 85.0))

        risk_temp = round(sum(risk_parts) / len(risk_parts), 1) if risk_parts else 45.0
        if risk_temp <= 32.0:
            risk_label = "低风险顺风区（信用与金融条件健康）"
        elif risk_temp <= 55.0:
            risk_label = "中性可控区（结构分化、局部扰动）"
        elif risk_temp <= 75.0:
            risk_label = "风险升温警戒区（警惕信用收紧与盈利下修）"
        else:
            risk_label = "系统性压力高危区（严控风险资产敞口）"

        # --- D. 美元微笑曲线（Dollar Smile）定量定位 ---
        dxy_anchor = next((a for a in anchors if a.get("code") == "DINIW"), None)
        dxy_live_price = float(dxy_anchor["price"]) if dxy_anchor else None
        dxy_price = dxy_live_price if dxy_live_price is not None else _v("USD_BROAD_INDEX")
        dxy_pct = float(dxy_anchor["pct_chg"]) if dxy_anchor else None
        # 优先使用 ETF_UUP 20D 动量；仅在存在真实 DXY(DINIW) 时才应用 103.5/99.5 绝对阈值，杜绝 USD_BROAD_INDEX(~122) 量纲误判
        usd_20d_chg = _pct_change_lookback(s_map.get("ETF_UUP", []), 20)
        if usd_20d_chg is None:
            usd_20d_chg = _pct_change_lookback(s_map.get("USD_BROAD_INDEX", []), 20)
        usd_strong = (
            (usd_20d_chg is not None and usd_20d_chg >= 0.8)
            or (dxy_live_price is not None and dxy_live_price >= 103.5)
            or (dxy_pct is not None and dxy_pct >= 0.45)
        )
        usd_weak = (
            (usd_20d_chg is not None and usd_20d_chg <= -0.8)
            or (dxy_live_price is not None and dxy_live_price <= 99.5)
            or (dxy_pct is not None and dxy_pct <= -0.45)
        )

        if usd_strong and (risk_temp >= 58.0 or (vix is not None and vix >= 23.0)):
            ds_zone = "left_stress"
            ds_label = "微笑左侧 · 避险美元走强"
            ds_desc = "全球避险情绪与美元融资需求推高美元，对新兴市场、港A股及大宗商品构成显著抽血与估值压制"
        elif usd_strong:
            ds_zone = "right_exceptionalism"
            ds_label = "微笑右侧 · 美国例外论强美元"
            ds_desc = "美国相对高利率/增长优势吸引全球资本单边流入美股，非美市场面临汇率与资金外流逆风"
        elif usd_weak and risk_temp < 62.0:
            ds_zone = "bottom_recovery"
            ds_label = "微笑底部 · 弱美元全球复苏"
            ds_desc = "美元温和走弱释放全球非美流动性，新兴市场、港股、A股核心资产与贵金属/铜迎来戴维斯双击"
        else:
            ds_zone = "neutral_range"
            ds_label = "中枢震荡 · 无单边美元挤压"
            ds_desc = "美元指数处于中枢区间，全球股市表现由各区域盈利周期与本土政策主导"

        # --- E. Phase 2 增强：Open-RAI 风险偏好、OECD CLI 多国曲线、IMF WEO 前瞻与 BIS 债务雷达 ---
        open_rai = self._build_open_rai(s_map)
        oecd_cli = self._build_oecd_cli_panel(s_map)
        imf_weo = self._build_imf_weo_panel(s_map)
        bis_debt_radar = self._build_bis_debt_radar(l_map)

        return {
            "quadrant": {
                "code": q_code,
                "label": q_label,
                "description": q_desc,
                "growth_score": growth_score,
                "inflation_score": inflation_score,
                "growth_signals": g_signals,
                "inflation_signals": i_signals,
                "favored_assets": q_winners,
                "trajectory": trajectory,
            },
            "risk_temperature": risk_temp,
            "risk_regime_label": risk_label,
            "open_rai": open_rai,
            "oecd_cli": oecd_cli,
            "imf_weo": imf_weo,
            "bis_debt_radar": bis_debt_radar,
            "recession_credit_radar": {
                "sahm_rule": sahm,
                "sloos_ci_tightening": sloos,
                "hy_oas_pct": hy_oas,
                "hy_oas_pctile": _percentile_rank(s_map.get("US_HY_OAS", []), hy_oas) if hy_oas is not None else None,
                "hy_oas_5d_chg_bp": (
                    round(float(_delta_lookback(s_map.get("US_HY_OAS", []), 5) or 0.0) * 100.0, 1)
                    if len(s_map.get("US_HY_OAS", [])) > 5
                    else None
                ),
                "ig_oas_pct": ig_oas,
                "ccc_oas_pct": ccc_oas,
                "nfci": nfci,
                "stlfsi": stlfsi,
                "vix": vix,
                "initial_claims_4w_k": claims_4w,
                "us_debt_trillions": debt_t,
                "us_debt_avg_rate_pct": debt_rate,
                "cn_gdp_yoy": _v("CN_GDP_YOY"),
                "cn_pmi_mfg": cn_pmi,
                "cn_cpi_yoy": cn_cpi,
                "cn_ppi_yoy": cn_ppi,
                "us_cpi_yoy": us_cpi,
                "us_core_pce_yoy": us_pce,
                "us_unrate": _v("US_UNRATE"),
                "de_ifo": de_ifo,
                "jp_cpi_yoy": _v("JP_CPI_YOY"),
            },
            "dollar_smile": {
                "zone": ds_zone,
                "label": ds_label,
                "description": ds_desc,
                "dxy_price": round(dxy_price, 2) if dxy_price is not None else None,
                "dxy_pct_chg": dxy_pct,
                "usd_broad_20d_chg_pct": usd_20d_chg,
            },
        }

    # =========================================================================
    # 6B. Phase 2 量化子引擎：Open-RAI / OECD CLI / IMF WEO / BIS 债务 / 资金流与 COT
    # =========================================================================
    @staticmethod
    def _build_open_rai(s_map: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """开源复刻版「高盛风险偏好指数 Open-RAI」（252日滚动 Z-Score 等权合成，[-3, +3]）。

        采用 8 组全球核心跨资产风险偏好代理（前 7 组 100% 国内/CBOE 免代理直连）：
        1. EEM/SPY（新兴 vs 发达股市）  2. IWM/SPY（小盘周期 vs 大盘）
        3. HYG/TLT（高收益信用 vs 美债）  4. HYG/LQD（垃圾债 vs 投资级压缩）
        5. QQQ/TLT（长久期科技 vs 美债）  6. SPY/GLD（权益 vs 避险黄金）
        7. -GLOBAL_VIX（恐慌波动率反向）  8. -US_HY_OAS（可选 FRED 高收益利差反向）
        """
        # 构造每个代理变量的日频字典 {date: value}
        def _to_map(sid: str) -> dict[str, float]:
            return {str(r["obs_date"]): float(r["value"]) for r in s_map.get(sid, []) if r.get("value") is not None}

        def _ratio_map(num_sid: str, den_sid: str) -> dict[str, float]:
            nm = _to_map(num_sid)
            dm = _to_map(den_sid)
            out: dict[str, float] = {}
            for d, nv in nm.items():
                dv = dm.get(d)
                if dv is not None and dv > 1e-9:
                    out[d] = nv / dv
            return out

        def _inv_map(sid: str) -> dict[str, float]:
            return {d: -v for d, v in _to_map(sid).items()}

        factor_defs: list[tuple[str, str, dict[str, float]]] = [
            ("eem_spy", "新兴/发达股市 (EEM/SPY)", _ratio_map("ETF_EEM", "ETF_SPY")),
            ("iwm_spy", "小盘/大盘风格 (IWM/SPY)", _ratio_map("ETF_IWM", "ETF_SPY")),
            ("hyg_tlt", "高收益信用/美债 (HYG/TLT)", _ratio_map("ETF_HYG", "ETF_TLT")),
            ("hyg_lqd", "信用压缩 (HYG/LQD)", _ratio_map("ETF_HYG", "ETF_LQD")),
            ("qqq_tlt", "科技成长/美债 (QQQ/TLT)", _ratio_map("ETF_QQQ", "ETF_TLT")),
            ("spy_gld", "权益/黄金避险 (SPY/GLD)", _ratio_map("ETF_SPY", "ETF_GLD")),
            ("neg_vix", "恐慌指数反向 (-VIX)", _inv_map("GLOBAL_VIX")),
            ("neg_hy_oas", "高收益债利差反向 (-HY OAS)", _inv_map("US_HY_OAS")),
        ]
        active_factors = [(k, lbl, m) for k, lbl, m in factor_defs if len(m) >= 20]
        if not active_factors:
            return {
                "available": False,
                "score": None,
                "momentum_20d": None,
                "regime_label": "待同步 ETF/VIX 日线",
                "as_of": None,
                "components": [],
                "history": [],
            }

        # 对齐公共交易日并计算单因子滚动 Z-Score（最长 252 日窗口，最少 20 日）
        all_dates = sorted({d for _, _, m in active_factors for d in m.keys()})[-260:]
        per_factor_z: dict[str, dict[str, float]] = {}
        latest_components: list[dict[str, Any]] = []

        for key, lbl, fmap in active_factors:
            fdates = sorted(fmap.keys())
            fvals = [fmap[d] for d in fdates]
            zmap: dict[str, float] = {}
            for idx, d in enumerate(fdates):
                win = fvals[max(0, idx - 251) : idx + 1]
                if len(win) < 20:
                    continue
                mean_v = sum(win) / len(win)
                var_v = sum((x - mean_v) ** 2 for x in win) / len(win)
                std_v = math.sqrt(var_v)
                z = _clamp((fvals[idx] - mean_v) / std_v, -3.0, 3.0) if std_v > 1e-9 else 0.0
                zmap[d] = round(z, 3)
            if zmap:
                per_factor_z[key] = zmap
                last_d = max(zmap.keys())
                latest_components.append(
                    {
                        "key": key,
                        "name": lbl,
                        "zscore": round(zmap[last_d], 2),
                        "as_of": last_d,
                    }
                )

        history: list[dict[str, Any]] = []
        for d in all_dates:
            zs = [zm[d] for zm in per_factor_z.values() if d in zm]
            if len(zs) >= max(2, len(per_factor_z) // 2):
                history.append({"date": d, "score": round(_clamp(sum(zs) / len(zs), -3.0, 3.0), 2)})

        if not history:
            return {
                "available": False,
                "score": None,
                "momentum_20d": None,
                "regime_label": "历史窗口样本不足",
                "as_of": None,
                "components": latest_components,
                "history": [],
            }

        latest_score = history[-1]["score"]
        mom_20d = round(latest_score - history[-21]["score"], 2) if len(history) > 20 else None
        if latest_score <= -1.5:
            reg_lbl = "极度恐慌区 (<-1.5 · 关注左侧赔率)"
        elif latest_score <= -0.5:
            reg_lbl = "风险偏好偏谨慎"
        elif latest_score >= 1.2:
            reg_lbl = "拥挤过热警戒区 (>+1.2 · 谨防回调)"
        elif latest_score >= 0.4:
            reg_lbl = "风险偏好顺风偏乐观"
        else:
            reg_lbl = "风险偏好中性均衡"

        return {
            "available": True,
            "score": latest_score,
            "momentum_20d": mom_20d,
            "regime_label": reg_lbl,
            "as_of": history[-1]["date"],
            "components": latest_components,
            "history": history[-180:],
        }

    @staticmethod
    def _build_oecd_cli_panel(s_map: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """整理 OECD 综合领先指标（USA/CHN/DEU/JPN/GBR，100 荣枯线与近 24 月对比曲线）。"""
        specs = (
            ("US", "美国", "OECD_CLI_US"),
            ("CN", "中国", "OECD_CLI_CN"),
            ("DE", "德国", "OECD_CLI_DE"),
            ("JP", "日本", "OECD_CLI_JP"),
            ("GB", "英国", "OECD_CLI_GB"),
        )
        summary: list[dict[str, Any]] = []
        by_month: dict[str, dict[str, Any]] = {}
        for code, name, sid in specs:
            seq = s_map.get(sid, [])
            val, dt = _latest_val(seq)
            if val is None:
                continue
            chg_3m = _delta_lookback(seq, 3)
            stance = (
                "扩张加速" if (val >= 100.0 and (chg_3m is None or chg_3m >= 0))
                else ("复苏爬坡" if (val < 100.0 and chg_3m is not None and chg_3m > 0.05)
                      else ("高位放缓" if val >= 100.0 else "收缩探底"))
            )
            summary.append(
                {
                    "region": code,
                    "name": name,
                    "value": round(val, 2),
                    "chg_3m": round(chg_3m, 2) if chg_3m is not None else None,
                    "obs_date": dt,
                    "stance": stance,
                }
            )
            for r in seq[-24:]:
                ym = str(r["obs_date"])[:7]
                by_month.setdefault(ym, {"month": ym})[code] = round(float(r["value"]), 2)

        history = [by_month[k] for k in sorted(by_month.keys())[-24:]]
        return {"available": len(summary) > 0, "summary": summary, "history": history}

    @staticmethod
    def _build_imf_weo_panel(s_map: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        """整理 IMF WEO 官方中长期宏观预测对比矩阵与 US - RoW 增长差。"""
        cur_yr = datetime.now(CN_TZ).year
        yrs = (cur_yr, cur_yr + 1, cur_yr + 2)
        economies = (
            ("US", "美国"),
            ("CN", "中国"),
            ("DE", "德国"),
            ("JP", "日本"),
            ("GB", "英国"),
            ("IN", "印度"),
        )
        rows: list[dict[str, Any]] = []
        us_gdp_cur: float | None = None
        row_gdps_cur: list[float] = []

        for code, name in economies:
            gdp_map = {str(r["obs_date"])[:4]: round(float(r["value"]), 2) for r in s_map.get(f"IMF_GDP_{code}", [])}
            cpi_map = {str(r["obs_date"])[:4]: round(float(r["value"]), 2) for r in s_map.get(f"IMF_CPI_{code}", [])}
            debt_map = {str(r["obs_date"])[:4]: round(float(r["value"]), 1) for r in s_map.get(f"IMF_DEBT_{code}", [])}
            if not gdp_map and not cpi_map and not debt_map:
                continue
            g0 = gdp_map.get(str(yrs[0]))
            if code == "US":
                us_gdp_cur = g0
            elif g0 is not None:
                row_gdps_cur.append(g0)
            rows.append(
                {
                    "region": code,
                    "name": name,
                    "gdp_y0": g0,
                    "gdp_y1": gdp_map.get(str(yrs[1])),
                    "gdp_y2": gdp_map.get(str(yrs[2])),
                    "cpi_y0": cpi_map.get(str(yrs[0])),
                    "cpi_y1": cpi_map.get(str(yrs[1])),
                    "debt_gdp_y0": debt_map.get(str(yrs[0])),
                    "debt_gdp_y1": debt_map.get(str(yrs[1])),
                }
            )

        us_row_diff = (
            round(us_gdp_cur - (sum(row_gdps_cur) / len(row_gdps_cur)), 2)
            if (us_gdp_cur is not None and row_gdps_cur)
            else None
        )
        return {
            "available": len(rows) > 0,
            "years": list(yrs),
            "us_minus_row_gdp_y0": us_row_diff,
            "rows": rows,
        }

    @staticmethod
    def _build_bis_debt_radar(l_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """整理 BIS 私营信贷/GDP 缺口与偿债率（达利欧债务周期脆弱度雷达）。"""
        out: list[dict[str, Any]] = []
        for code, name in (("US", "美国"), ("CN", "中国"), ("JP", "日本"), ("DE", "德国"), ("GB", "英国")):
            cg = l_map.get(f"BIS_CGAP_{code}")
            dsr = l_map.get(f"BIS_DSR_{code}")
            if not cg and not dsr:
                continue
            cg_val = round(float(cg["value"]), 1) if cg else None
            dsr_val = round(float(dsr["value"]), 1) if dsr else None
            risk_tag = (
                "信贷过热警示 (>10%)" if (cg_val is not None and cg_val >= 10.0)
                else ("去杠杆修复" if (cg_val is not None and cg_val <= -5.0) else "杠杆温和")
            )
            out.append(
                {
                    "region": code,
                    "name": name,
                    "credit_gap_pct": cg_val,
                    "dsr_pct": dsr_val,
                    "as_of": (cg or dsr or {}).get("obs_date"),
                    "status": risk_tag,
                }
            )
        return out


def _macro_quadrant(growth_score, inflation_score):
    if growth_score >= 0 and inflation_score < 12.0:
        q_code = "goldilocks"
        q_label = "复苏 / 金发姑娘（增长韧性 · 通胀温和）"
        q_desc = "全球股票与成长风格黄金窗口，信用债与新兴市场顺风"
        q_winners = ["美股科技成长", "新兴市场与港A核心资产", "高收益信用债"]
    elif growth_score >= 0 and inflation_score >= 12.0:
        q_code = "reflation"
        q_label = "过热 / 再通胀（增长偏强 · 通胀粘性）"
        q_desc = "大宗商品、能源资源与顺周期价值占优，长久期债券与高估值受折现率压制"
        q_winners = ["能源与工业金属", "顺周期/资源价值股", "黄金与抗通胀资产"]
    elif growth_score < 0 and inflation_score >= 12.0:
        q_code = "stagflation"
        q_label = "滞胀警戒（增长放缓 · 通胀顽固）"
        q_desc = "经典股债双杀高危象限，现金美元、黄金、能源与高股息红利相对抗跌"
        q_winners = ["黄金与美元现金", "能源供给链", "高股息红利防御"]
    else:
        q_code = "deflation"
        q_label = "衰退 / 通缩压力（增长走弱 · 通胀回落）"
        q_desc = "主权长债、黄金与防御性必需消费占优，严控权益 Beta 与高负债周期股"
        q_winners = ["中债/美债主权长债", "黄金避险", "高股息公用事业"]
    return q_code, q_desc, q_label, q_winners


def _macro_trajectory(s_map: dict[str, list[dict[str, Any]]]):
    trajectory: list[dict[str, Any]] = []
    pmi_hist = s_map.get("CN_PMI_MFG", [])[-12:]
    uscpi_hist = s_map.get("US_CPI_YOY", [])
    cncpi_hist = s_map.get("CN_CPI_YOY", [])
    for row in pmi_hist:
        ym = str(row["obs_date"])[:7]
        d_end = f"{ym}-28"
        g_pt = round(_clamp((float(row["value"]) - 50.0) * 20.0, -85.0, 85.0), 1)
        uc_v = _align_ffill_value(uscpi_hist, d_end)
        cc_v = _align_ffill_value(cncpi_hist, d_end)
        if uc_v is not None and cc_v is not None:
            i_pt = round(_clamp(((uc_v - 2.5) * 28.0 + (cc_v - 1.5) * 14.0) * 0.7, -85.0, 85.0), 1)
        elif uc_v is not None:
            i_pt = round(_clamp((uc_v - 2.5) * 28.0, -85.0, 85.0), 1)
        elif cc_v is not None:
            i_pt = round(_clamp((cc_v - 1.5) * 22.0, -85.0, 85.0), 1)
        else:
            i_pt = 0.0
        trajectory.append({"month": ym, "growth": g_pt, "inflation": i_pt})
    return trajectory
