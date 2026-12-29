from __future__ import annotations

from typing import Any

from .global_macro_common import (
    _CORE_CB_META,
    _align_ffill_value,
    _delta_lookback,
    _latest_val,
    _pct_change_lookback,
)


class GlobalMacroEngineLiquidityMixin:
    # =========================================================================
    # 4. L1 全球流动性管道量化模型
    # =========================================================================
    def _build_liquidity_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        fed_s_raw = s_map.get("US_FED_ASSETS", [])
        # 同源口径防阶跃：若存在 FRED WALCL 主源，则剔除 nyfed_soma 仅组合口径避免周间虚假 350B 跳变
        fred_fed = [r for r in fed_s_raw if str(r.get("source") or "").startswith("fred")]
        fed_s = fred_fed if len(fred_fed) >= 10 else fed_s_raw
        tga_s = s_map.get("US_TGA_BALANCE", [])
        rrp_s = s_map.get("US_ON_RRP", [])
        res_s = s_map.get("US_BANK_RESERVES", [])

        # 精确对齐周三美联储总资产日期计算 USD Net Liquidity = WALCL - WDTGAL - RRP（全量单位：USD Billions）
        net_liq_series: list[dict[str, Any]] = []
        for row in fed_s:
            d = str(row["obs_date"])
            walcl = float(row["value"])
            tga_v = _align_ffill_value(tga_s, d)
            rrp_v = _align_ffill_value(rrp_s, d)
            # TGA 为净流动性主项，缺失时跳过该历史点避免以 0 代替制造阶梯断崖
            if tga_v is None:
                continue
            rrp_use = rrp_v if rrp_v is not None else 0.0
            net_v = round(walcl - tga_v - rrp_use, 2)
            net_liq_series.append(
                {
                    "date": d,
                    "net_liquidity_b": net_v,
                    "fed_assets_b": round(walcl, 2),
                    "tga_b": round(tga_v, 2),
                    "rrp_b": round(rrp_use, 2),
                }
            )

        net_latest = net_liq_series[-1]["net_liquidity_b"] if net_liq_series else None
        net_as_of = net_liq_series[-1]["date"] if net_liq_series else None
        delta_4w = (
            round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-5]["net_liquidity_b"], 2)
            if len(net_liq_series) >= 5
            else None
        )
        delta_13w = (
            round(net_liq_series[-1]["net_liquidity_b"] - net_liq_series[-14]["net_liquidity_b"], 2)
            if len(net_liq_series) >= 14
            else None
        )
        yoy_pct = (
            round(
                (net_liq_series[-1]["net_liquidity_b"] / net_liq_series[-53]["net_liquidity_b"] - 1.0) * 100.0,
                2,
            )
            if len(net_liq_series) >= 53 and net_liq_series[-53]["net_liquidity_b"] > 0
            else None
        )

        # 金融管道压力探针（银行准备金 + 常备回购 + 贴现窗口）
        reserves_b, reserves_dt = _latest_val(res_s)
        srf_b, _ = _latest_val(s_map.get("US_SRF_USAGE", []))
        dw_b, _ = _latest_val(s_map.get("US_DISCOUNT_WINDOW", []))
        plumbing_flags: list[str] = []
        plumbing_level = "normal"
        if reserves_b is not None and reserves_b < 2900.0:
            plumbing_flags.append(f"商业银行准备金降至 {reserves_b:.0f}B，逼近稀缺警戒线 (<2900B)")
            plumbing_level = "elevated"
        if dw_b is not None and dw_b >= 15.0:
            plumbing_flags.append(f"美联储贴现窗口借款脉冲至 {dw_b:.1f}B，警惕中小银行流动性挤兑")
            plumbing_level = "critical"
        if srf_b is not None and srf_b >= 20.0:
            plumbing_flags.append(f"常备回购工具 SRF 用量升至 {srf_b:.1f}B，货币市场资金偏紧")
            plumbing_level = "critical" if plumbing_level == "critical" else "elevated"

        # G5 央行资产负债表扩散追踪（Fed / ECB / BoJ / PBoC / BoE）；
        # 若 BIS 中国央行总资产缺失，方以中国 M2 同比作为中国流动性代理，避免中国被重复计入 2 次导致 1/6
        cb_specs: list[tuple[str, str, int, str]] = [
            ("US_FED_ASSETS", "美联储总资产", 13, "十亿美元"),
            ("EU_ECB_ASSETS", "欧洲央行总资产", 13, "十亿欧元"),
            ("JP_BOJ_ASSETS", "日本央行总资产", 3, "万亿日元"),
            ("CN_PBOC_ASSETS", "中国央行总资产 (BIS)", 3, "十亿美元"),
            ("GB_BOE_ASSETS", "英国央行总资产 (BIS)", 3, "十亿美元"),
        ]
        if _latest_val(s_map.get("CN_PBOC_ASSETS", []))[0] is None:
            cb_specs.append(("CN_M2_YOY", "中国 M2 同比（代理）", 3, "%"))

        cb_pulses: list[dict[str, Any]] = []
        expanding_cnt = 0
        tracked_cnt = 0
        for sid, label, steps, unit_lbl in cb_specs:
            seq = s_map.get(sid, [])
            val, dt = _latest_val(seq)
            if val is None:
                continue
            tracked_cnt += 1
            chg = _delta_lookback(seq, steps) if sid == "CN_M2_YOY" else _pct_change_lookback(seq, steps)
            is_exp = (chg is not None and chg > 0.15) if sid != "CN_M2_YOY" else (val >= 7.5 and (chg is None or chg >= -0.3))
            if is_exp:
                expanding_cnt += 1
            cb_pulses.append(
                {
                    "series_id": sid,
                    "label": label,
                    "value": round(val, 2),
                    "unit": unit_lbl,
                    "obs_date": dt,
                    "momentum_3m": chg,
                    "stance": "扩表/宽松" if is_exp else "缩表/偏紧",
                }
            )

        # BIS 全球离岸美元跨境信贷周期 (WS_GLI)
        gli_seq = s_map.get("BIS_GLI_USD_NONUS", [])
        gli_val, gli_dt = _latest_val(gli_seq)
        gli_yoy = _pct_change_lookback(gli_seq, 4) if len(gli_seq) > 4 else None
        bis_cross_border = {
            "available": gli_val is not None,
            "usd_nonus_credit_b": round(gli_val, 1) if gli_val is not None else None,
            "as_of": gli_dt,
            "yoy_pct": gli_yoy,
            "history": [
                {"date": str(r["obs_date"])[:7], "value_b": round(float(r["value"]), 1)}
                for r in gli_seq[-16:]
            ],
        }

        # 中国内生货币与信用脉冲（100% 国内无代理底座）
        m2_yoy, m2_dt = _latest_val(s_map.get("CN_M2_YOY", []))
        m1_yoy, _ = _latest_val(s_map.get("CN_M1_YOY", []))
        m1_m2_scissors = round(m1_yoy - m2_yoy, 2) if (m1_yoy is not None and m2_yoy is not None) else None
        sf_latest, sf_dt = _latest_val(s_map.get("CN_SOCIAL_FIN_FLOW", []))
        sf_3m_sum = (
            round(sum(float(x["value"]) for x in s_map["CN_SOCIAL_FIN_FLOW"][-3:]), 1)
            if len(s_map.get("CN_SOCIAL_FIN_FLOW", [])) >= 3
            else None
        )
        lpr1y, _ = _latest_val(s_map.get("CN_LPR_1Y", []))
        lpr5y, _ = _latest_val(s_map.get("CN_LPR_5Y", []))
        rrr, _ = _latest_val(s_map.get("CN_RRR_LARGE", []))
        fx_res, _ = _latest_val(s_map.get("CN_FX_RESERVES", []))
        gold_res, _ = _latest_val(s_map.get("CN_GOLD_RESERVES", []))

        # 合并中国 M1/M2 月度历史图序列（最近 36 个月）
        m1_by_dt = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("CN_M1_YOY", [])}
        china_money_chart = [
            {
                "date": str(r["obs_date"])[:7],
                "m2_yoy": round(float(r["value"]), 2),
                "m1_yoy": round(m1_by_dt[str(r["obs_date"])], 2) if str(r["obs_date"]) in m1_by_dt else None,
                "scissors": (
                    round(m1_by_dt[str(r["obs_date"])] - float(r["value"]), 2)
                    if str(r["obs_date"]) in m1_by_dt
                    else None
                ),
            }
            for r in s_map.get("CN_M2_YOY", [])[-36:]
        ]

        # 综合流动性周期定性
        if net_latest is not None and delta_13w is not None:
            if delta_13w >= 180.0 and plumbing_level == "normal":
                regime, signal = "expanding", "美元流动性扩张顺风"
            elif delta_13w <= -180.0 or plumbing_level == "critical":
                regime, signal = "tightening", "美元流动性收缩逆风"
            elif delta_4w is not None and delta_4w <= -150.0:
                regime, signal = "draining", "短期 TGA/逆回购抽水承压"
            else:
                regime, signal = "neutral", "全球流动性存量震荡"
        elif m2_yoy is not None:
            if m1_m2_scissors is not None and m1_m2_scissors > -4.0 and m2_yoy >= 7.5:
                regime, signal = "cn_easing", "国内宽货币向实体传导改善（海外联储源待同步）"
            else:
                regime, signal = "domestic_neutral", "国内流动性平稳（海外联储源待同步）"
        else:
            regime, signal = "unavailable", "待同步流动性数据"

        latest_net_row = net_liq_series[-1] if net_liq_series else None
        return {
            "regime": regime,
            "signal": signal,
            "usd_net_liquidity": {
                "available": net_latest is not None,
                "as_of": net_as_of,
                "fed_assets_source": str(l_map["US_FED_ASSETS"]["source"]) if "US_FED_ASSETS" in l_map else "",
                "net_liquidity_b": net_latest,
                "fed_assets_b": latest_net_row["fed_assets_b"] if latest_net_row else None,
                # 与 net_liquidity_b 严格同日对齐（as_of 日），保证卡片内 Fed - TGA - RRP == Net Liquidity 恒成立
                "tga_b": (
                    latest_net_row["tga_b"]
                    if latest_net_row is not None
                    else (round(float(l_map["US_TGA_BALANCE"]["value"]), 2) if "US_TGA_BALANCE" in l_map else None)
                ),
                "rrp_b": (
                    latest_net_row["rrp_b"]
                    if latest_net_row is not None
                    else (round(float(l_map["US_ON_RRP"]["value"]), 2) if "US_ON_RRP" in l_map else None)
                ),
                "bank_reserves_b": round(reserves_b, 2) if reserves_b is not None else None,
                "bank_reserves_date": reserves_dt,
                "srf_usage_b": round(srf_b, 2) if srf_b is not None else None,
                "discount_window_b": round(dw_b, 2) if dw_b is not None else None,
                "delta_4w_b": delta_4w,
                "delta_13w_b": delta_13w,
                "yoy_pct": yoy_pct,
                "plumbing_stress_level": plumbing_level,
                "plumbing_flags": plumbing_flags,
                "history": net_liq_series[-104:],
            },
            "cb_balance_pulses": cb_pulses,
            "cb_expanding_count": expanding_cnt,
            "cb_tracked_count": tracked_cnt,
            "bis_cross_border_usd": bis_cross_border,
            "china_credit_pulse": {
                "as_of": m2_dt or sf_dt,
                "m2_yoy": round(m2_yoy, 2) if m2_yoy is not None else None,
                "m1_yoy": round(m1_yoy, 2) if m1_yoy is not None else None,
                "m1_m2_scissors": m1_m2_scissors,
                "social_fin_latest_yi": round(sf_latest, 1) if sf_latest is not None else None,
                "social_fin_3m_yi": sf_3m_sum,
                "lpr_1y": round(lpr1y, 2) if lpr1y is not None else None,
                "lpr_5y": round(lpr5y, 2) if lpr5y is not None else None,
                "rrr_large": round(rrr, 2) if rrr is not None else None,
                "fx_reserves_usd_yi": round(fx_res, 1) if fx_res is not None else None,
                "gold_reserves_wan_oz": round(gold_res, 1) if gold_res is not None else None,
                "history": china_money_chart,
            },
        }

    # =========================================================================
    # 5. L2 全球央行利率矩阵与美中收益率曲线拆解
    # =========================================================================
    def _build_rates_panel(
        self,
        s_map: dict[str, list[dict[str, Any]]],
        l_map: dict[str, dict[str, Any]],
        rate_path_snaps: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # 1. 美/中收益率曲线点位
        def _v(sid: str) -> float | None:
            return round(float(l_map[sid]["value"]), 3) if sid in l_map else None

        us_3m, us_2y, us_5y, us_10y, us_30y = _v("US_3M"), _v("US_2Y"), _v("US_5Y"), _v("US_10Y"), _v("US_30Y")
        cn_2y, cn_5y, cn_10y, cn_30y = _v("CN_2Y"), _v("CN_5Y"), _v("CN_10Y"), _v("CN_30Y")
        eu_10y = _v("EU_10Y")
        us_2s10s_bp = round((us_10y - us_2y) * 100.0, 1) if (us_10y is not None and us_2y is not None) else None
        us_3m10y_bp = round((us_10y - us_3m) * 100.0, 1) if (us_10y is not None and us_3m is not None) else None
        cn_2s10s_bp = round((cn_10y - cn_2y) * 100.0, 1) if (cn_10y is not None and cn_2y is not None) else None
        cn_us_10y_bp = round((cn_10y - us_10y) * 100.0, 1) if (cn_10y is not None and us_10y is not None) else None

        # 2. 收益率曲线 20 日四象限形态判定（Bull/Bear Steepening & Flattening）
        us2y_chg20 = _delta_lookback(s_map.get("US_2Y", []), 20)
        us10y_chg20 = _delta_lookback(s_map.get("US_10Y", []), 20)
        curve_regime = "neutral"
        curve_label = "曲线平稳震荡"
        curve_implication = "短长端利率变动温和，估值定价以盈利与基本面为主"
        if us2y_chg20 is not None and us10y_chg20 is not None:
            d2_bp = round(us2y_chg20 * 100.0, 1)
            d10_bp = round(us10y_chg20 * 100.0, 1)
            slope_chg = d10_bp - d2_bp
            if d2_bp <= -8.0 and slope_chg >= 5.0:
                curve_regime = "bull_steepening"
                curve_label = "牛陡（短端快降）"
                curve_implication = "市场加速定价降息；若信用利差保持低位利好成长股与黄金，若利差飙升则警惕衰退式降息"
            elif d10_bp >= 8.0 and slope_chg >= 5.0:
                curve_regime = "bear_steepening"
                curve_label = "熊陡（长端急升）"
                curve_implication = "再通胀或美债供给/赤字担忧推升长端，压制高估值科技股与长债，相对利好能源资源与金融"
            elif d10_bp <= -8.0 and slope_chg <= -5.0:
                curve_regime = "bull_flattening"
                curve_label = "牛平（长端下行）"
                curve_implication = "通胀降温与增长放缓共振，利好主权长债、优质红利与低负债核心成长"
            elif d2_bp >= 8.0 and slope_chg <= -5.0:
                curve_regime = "bear_flattening"
                curve_label = "熊平（短端紧缩）"
                curve_implication = "美联储鹰派再定价推高短端利率，现金与美元占优，全面压制风险资产估值"
        else:
            d2_bp, d10_bp = None, None

        # 3. 美债 10Y 三因子结构拆解（名义 = TIPS 实际利率 + 盈亏平衡通胀，叠加期限溢价）
        real_10y = _v("US_10Y_REAL_TIPS")
        be_10y = _v("US_10Y_BREAKEVEN")
        fwd_5y5y = _v("US_5Y5Y_INFLATION")
        tp_10y = _v("US_10Y_TERM_PREMIUM")
        real_chg20_bp = (
            round(float(_delta_lookback(s_map.get("US_10Y_REAL_TIPS", []), 20) or 0.0) * 100.0, 1)
            if len(s_map.get("US_10Y_REAL_TIPS", [])) > 20
            else None
        )
        be_chg20_bp = (
            round(float(_delta_lookback(s_map.get("US_10Y_BREAKEVEN", []), 20) or 0.0) * 100.0, 1)
            if len(s_map.get("US_10Y_BREAKEVEN", [])) > 20
            else None
        )

        # 对齐最近 180 天美债三因子历史曲线
        real_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("US_10Y_REAL_TIPS", [])}
        be_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("US_10Y_BREAKEVEN", [])}
        tp_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("US_10Y_TERM_PREMIUM", [])}
        cn10_map = {str(r["obs_date"]): float(r["value"]) for r in s_map.get("CN_10Y", [])}
        decomp_history: list[dict[str, Any]] = []
        for row in s_map.get("US_10Y", [])[-180:]:
            d = str(row["obs_date"])
            decomp_history.append(
                {
                    "date": d,
                    "us10y": round(float(row["value"]), 3),
                    "real_tips": round(real_map[d], 3) if d in real_map else None,
                    "breakeven": round(be_map[d], 3) if d in be_map else None,
                    "term_premium": round(tp_map[d], 3) if d in tp_map else None,
                    "cn10y": round(cn10_map[d], 3) if d in cn10_map else None,
                }
            )

        # 4. 全球主要央行政策利率矩阵与加降息扩散指数
        cb_rows: list[dict[str, Any]] = []
        cut_cnt = 0
        hike_cnt = 0
        hold_cnt = 0
        for sid, cb_name, reg, cpi_sid in _CORE_CB_META:
            seq = s_map.get(sid, [])
            # 若 BIS CB_RATE_US 暂未落库，则诚实以官方 US_EFFR 作为美国政策基准代理
            used_sid = sid
            if not seq and sid == "CB_RATE_US" and s_map.get("US_EFFR"):
                seq = s_map["US_EFFR"]
                used_sid = "US_EFFR"
            if not seq:
                continue
            rate_now = float(seq[-1]["value"])
            obs_dt = str(seq[-1]["obs_date"])
            # 按约 6 个月回溯判断加息/降息/维持周期（月频取 6 步，日频取 120 步）
            lb_steps = 120 if used_sid == "US_EFFR" else 6
            prev_idx = max(0, len(seq) - 1 - lb_steps)
            chg_6m_bp = round((rate_now - float(seq[prev_idx]["value"])) * 100.0, 1) if len(seq) > 1 else 0.0
            if chg_6m_bp <= -15.0:
                stance = "降息周期"
                cut_cnt += 1
            elif chg_6m_bp >= 15.0:
                stance = "加息周期"
                hike_cnt += 1
            else:
                stance = "高位/维持" if rate_now >= 3.5 else "温和维持"
                hold_cnt += 1

            cpi_val = _v(cpi_sid) if cpi_sid else None
            real_policy_rate = round(rate_now - cpi_val, 2) if cpi_val is not None else None
            cb_rows.append(
                {
                    "series_id": used_sid,
                    "name": cb_name,
                    "region": reg,
                    "rate_pct": round(rate_now, 2),
                    "obs_date": obs_dt,
                    "chg_6m_bp": chg_6m_bp,
                    "stance": stance,
                    "cpi_yoy": cpi_val,
                    "real_policy_rate": real_policy_rate,
                }
            )

        net_cutting_diffusion = cut_cnt - hike_cnt
        if net_cutting_diffusion >= 2:
            cb_cycle_label = f"全球央行同步宽松期（降息 {cut_cnt} 家 vs 加息 {hike_cnt} 家）"
        elif net_cutting_diffusion <= -2:
            cb_cycle_label = f"全球央行紧缩逆风期（加息 {hike_cnt} 家 vs 降息 {cut_cnt} 家）"
        elif cb_rows:
            cb_cycle_label = f"全球货币政策异步分化期（降息 {cut_cnt} / 维持 {hold_cnt} / 加息 {hike_cnt}）"
        else:
            cb_cycle_label = "央行利率矩阵待同步"

        # 5. 自研免密 FedWatch 隐含利率路径与 7D/30D 鹰鸽再定价偏移
        fedwatch = self._build_fedwatch_panel(rate_path_snaps or {})

        return {
            "us_curve": {
                "3M": us_3m, "2Y": us_2y, "5Y": us_5y, "10Y": us_10y, "30Y": us_30y,
                "as_of": l_map["US_10Y"]["obs_date"] if "US_10Y" in l_map else None,
            },
            "cn_curve": {
                "2Y": cn_2y, "5Y": cn_5y, "10Y": cn_10y, "30Y": cn_30y,
                "as_of": l_map["CN_10Y"]["obs_date"] if "CN_10Y" in l_map else None,
            },
            "spreads": {
                "us_2s10s_bp": us_2s10s_bp,
                "us_3m10y_bp": us_3m10y_bp,
                "cn_2s10s_bp": cn_2s10s_bp,
                "cn_us_10y_spread_bp": cn_us_10y_bp,
                "eu_10y": eu_10y,
                "us_effr": _v("US_EFFR"),
                "us_sofr": _v("US_SOFR"),
            },
            "curve_regime": {
                "code": curve_regime,
                "label": curve_label,
                "us2y_chg_20d_bp": d2_bp,
                "us10y_chg_20d_bp": d10_bp,
                "implication": curve_implication,
            },
            "us10y_decomposition": {
                "nominal_10y": us_10y,
                "real_10y_tips": real_10y,
                "breakeven_10y": be_10y,
                "forward_5y5y": fwd_5y5y,
                "term_premium_10y": tp_10y,
                "real_chg_20d_bp": real_chg20_bp,
                "breakeven_chg_20d_bp": be_chg20_bp,
                "history": decomp_history,
            },
            "fedwatch": fedwatch,
            "central_banks": cb_rows,
            "cb_diffusion": {
                "cut_count": cut_cnt,
                "hike_count": hike_cnt,
                "hold_count": hold_cnt,
                "net_cutting": net_cutting_diffusion,
                "label": cb_cycle_label,
            },
        }

    @staticmethod
    def _build_fedwatch_panel(snaps: dict[str, Any]) -> dict[str, Any]:
        """整理美联储隐含利率路径与 T-7D / T-30D 鹰鸽再定价偏移（bp）。"""
        latest: list[dict[str, Any]] = list(snaps.get("latest") or [])
        if not latest:
            return {
                "available": False,
                "source": "",
                "snapshot_date": None,
                "date_7d": None,
                "date_30d": None,
                "current_rate": None,
                "terminal_rate": None,
                "cum_12m_change_bp": None,
                "repricing_7d_bp": None,
                "repricing_30d_bp": None,
                "repricing_label": "待同步短端曲线",
                "next_meeting": None,
                "meetings": [],
            }
        map_7d = {str(r["meeting_date"]): float(r["implied_rate"]) for r in (snaps.get("snap_7d") or []) if r.get("implied_rate") is not None}
        map_30d = {str(r["meeting_date"]): float(r["implied_rate"]) for r in (snaps.get("snap_30d") or []) if r.get("implied_rate") is not None}

        meetings: list[dict[str, Any]] = []
        for r in latest[:8]:
            mdate = str(r["meeting_date"])
            impl = float(r["implied_rate"]) if r.get("implied_rate") is not None else None
            i7 = map_7d.get(mdate)
            i30 = map_30d.get(mdate)
            meetings.append(
                {
                    "meeting_date": mdate,
                    "implied_rate": round(impl, 3) if impl is not None else None,
                    "implied_7d": round(i7, 3) if i7 is not None else None,
                    "implied_30d": round(i30, 3) if i30 is not None else None,
                    "repricing_7d_bp": round((impl - i7) * 100.0, 1) if (impl is not None and i7 is not None) else None,
                    "repricing_30d_bp": round((impl - i30) * 100.0, 1) if (impl is not None and i30 is not None) else None,
                    "prob_cut_50bp": float(r.get("prob_cut_50bp") or 0.0),
                    "prob_cut_25bp": float(r.get("prob_cut_25bp") or 0.0),
                    "prob_hold": float(r.get("prob_hold") or 0.0),
                    "prob_hike_25bp": float(r.get("prob_hike_25bp") or 0.0),
                    "cum_change_bp": float(r.get("cum_change_bp") or 0.0),
                }
            )

        last_m = meetings[-1]
        rep_7d = next((m["repricing_7d_bp"] for m in reversed(meetings) if m["repricing_7d_bp"] is not None), None)
        rep_30d = next((m["repricing_30d_bp"] for m in reversed(meetings) if m["repricing_30d_bp"] is not None), None)
        if rep_7d is not None and rep_7d >= 15.0:
            rep_lbl = f"鹰派再定价升温（7日上移 {rep_7d:+.0f}bp）"
        elif rep_7d is not None and rep_7d <= -15.0:
            rep_lbl = f"鸽派降息预期强化（7日下移 {rep_7d:+.0f}bp）"
        elif rep_30d is not None and rep_30d >= 20.0:
            rep_lbl = f"月度偏鹰重定价（30日 {rep_30d:+.0f}bp）"
        elif rep_30d is not None and rep_30d <= -20.0:
            rep_lbl = f"月度偏鸽重定价（30日 {rep_30d:+.0f}bp）"
        else:
            rep_lbl = "市场利率路径预期相对平稳"

        return {
            "available": True,
            "source": str(latest[0].get("source") or "ust_forward_bootstrap"),
            "snapshot_date": snaps.get("latest_date"),
            "date_7d": snaps.get("date_7d"),
            "date_30d": snaps.get("date_30d"),
            "current_rate": float(latest[0]["current_rate"]) if latest[0].get("current_rate") is not None else None,
            "terminal_rate": last_m["implied_rate"],
            "cum_12m_change_bp": last_m["cum_change_bp"],
            "repricing_7d_bp": rep_7d,
            "repricing_30d_bp": rep_30d,
            "repricing_label": rep_lbl,
            "next_meeting": meetings[0] if meetings else None,
            "meetings": meetings,
        }
