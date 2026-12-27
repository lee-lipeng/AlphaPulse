from __future__ import annotations

from typing import Any


class GlobalMacroEngineAlertsMixin:
    # =========================================================================
    # 8. 宏观黑天鹅预警检测（供前端告警条与 AutomationAlertEngine 推送调用）
    # =========================================================================
    def evaluate_black_swan_alerts(
        self,
        *,
        liquidity: dict[str, Any],
        rates: dict[str, Any],
        cycle_risk: dict[str, Any],
        anchors: list[dict[str, Any]],
        flows_positioning: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """基于确定性华尔街风控红线检测 9 类全球宏观黑天鹅/拐点预警信号。"""
        alerts: list[dict[str, Any]] = []
        cfg = self._runtime_config.current.black_swan
        rc = cycle_risk["recession_credit_radar"]
        liq = liquidity["usd_net_liquidity"]
        decomp = rates["us10y_decomposition"]

        # 1. 美国高收益债信用利差急扩（信用危机金丝雀）
        hy_oas = rc.get("hy_oas_pct")
        hy_5d = rc.get("hy_oas_5d_chg_bp")
        if (hy_oas is not None and hy_oas >= cfg.hy_oas_pct) or (hy_5d is not None and hy_5d >= cfg.hy_oas_jump_bp):
            alerts.append({
                "rule_type": "macro_hy_oas_surge",
                "severity": "P0" if (hy_oas is not None and hy_oas >= 5.5) else "P1",
                "title": "全球信用风险警报：美国高收益债 HY OAS 急扩",
                "metric": f"HY OAS {hy_oas:.2f}% (5日 {hy_5d:+.0f}bp)" if (hy_oas is not None and hy_5d is not None) else f"HY OAS {hy_oas}",
                "threshold": f"HY OAS >= {cfg.hy_oas_pct:g}% 或 5日骤升 >= {cfg.hy_oas_jump_bp:g}bp",
                "impact": "企业再融资趋紧、信用违约预期升温，历史上往往伴随全球股市显著回撤，建议压降高 Beta 与垃圾债敞口。",
            })

        # 2. 萨姆规则衰退触发
        sahm = rc.get("sahm_rule")
        if sahm is not None and sahm >= cfg.sahm_rule_pp:
            alerts.append({
                "rule_type": "macro_sahm_recession",
                "severity": "P0",
                "title": "美国经济衰退警报：萨姆规则 (Sahm Rule) 触发",
                "metric": f"Sahm Rule = {sahm:.2f}pp",
                "threshold": f">= {cfg.sahm_rule_pp:g}pp",
                "impact": "劳动力市场出现非线性恶化信号，市场大概率切换至“衰退交易”，主权长债与黄金相对股市占优。",
            })

        # 3. 美债实际利率高位压制或飙升杀估值
        real_10y = decomp.get("real_10y_tips")
        real_20d = decomp.get("real_chg_20d_bp")
        if (real_10y is not None and real_10y >= cfg.real_10y_tips_pct) or (real_20d is not None and real_20d >= cfg.real_10y_tips_jump_bp):
            is_surge = real_20d is not None and real_20d >= cfg.real_10y_tips_jump_bp
            alerts.append({
                "rule_type": "macro_real_yield_shock",
                "severity": "P1",
                "title": "折现率冲击预警：美债 10Y 实际利率急升" if is_surge else "折现率高位预警：美债 10Y 实际利率高企压制估值",
                "metric": f"10Y TIPS {real_10y:.2f}% (20日 {real_20d:+.0f}bp)" if (real_10y is not None and real_20d is not None) else f"10Y TIPS {real_10y}",
                "threshold": f"DFII10 >= {cfg.real_10y_tips_pct:g}% 或 20日飙升 >= {cfg.real_10y_tips_jump_bp:g}bp",
                "impact": "无风险实际折现率处于高位区间，持续压制纳指高估值成长、恒生科技、A 股高估值科技及长久期资产估值。",
            })

        # 4. 美元净流动性骤降或联储紧急管道脉冲
        d4w = liq.get("delta_4w_b")
        if (d4w is not None and d4w <= cfg.net_liquidity_drain_b) or liq.get("plumbing_stress_level") == "critical":
            alerts.append({
                "rule_type": "macro_liquidity_drain",
                "severity": "P0" if liq.get("plumbing_stress_level") == "critical" else "P1",
                "title": "美元流动性管道预警：净流动性抽水或联储紧急救助放量",
                "metric": f"4周变动 {d4w:+.0f}B · 管道状态 {liq.get('plumbing_stress_level')}" if d4w is not None else f"管道状态 {liq.get('plumbing_stress_level')}",
                "threshold": f"4周骤降 >= {-cfg.net_liquidity_drain_b:g}B 或 贴现窗口/SRF 异常脉冲",
                "impact": "美元基础流动性收紧易引发跨资产无差别去杠杆，需警惕流动性冲击波。",
            })

        # 5. VIX 恐慌飙升
        vix = rc.get("vix")
        if vix is not None and vix >= cfg.vix_warn:
            alerts.append({
                "rule_type": "macro_vix_stress",
                "severity": "P0" if vix >= cfg.vix_danger else "P1",
                "title": "全球波动率黑天鹅预警：CBOE VIX 进入恐慌区",
                "metric": f"VIX = {vix:.2f}",
                "threshold": f"VIX >= {cfg.vix_warn:g}",
                "impact": "期权隐含波动率飙升触发 CTA 与风险平价基金被动降仓，短线谨防连锁踩踏（极值后亦孕育左侧赔率）。",
            })

        # 6. 离岸人民币急贬或外汇大幅波动
        cnh = next((a for a in anchors if a.get("code") == "whUSDCNH"), None)
        if cnh is not None and float(cnh.get("pct_chg") or 0.0) >= cfg.cnh_jump_pct:
            alerts.append({
                "rule_type": "macro_cnh_stress",
                "severity": "P1",
                "title": "跨境汇率波动预警：离岸人民币 USD/CNH 单日急贬",
                "metric": f"USD/CNH {cnh['price']:.4f} ({cnh['pct_chg']:+.2f}%)",
                "threshold": f"单日贬值幅度 >= +{cfg.cnh_jump_pct:g}%",
                "impact": "离岸汇率剧烈波动压制外资风险偏好，关注港股与 A 股权重核心资产承压节奏。",
            })

        # 7. 日元套息交易极端拥挤平仓警报（Phase 2）
        yc = (flows_positioning or {}).get("yen_carry_fragility") or {}
        yc_score = yc.get("score")
        if yc_score is not None and float(yc_score) >= cfg.yen_carry_warn:
            usdjpy_p = yc.get("usdjpy_price")
            jpy_pct = yc.get("jpy_cot_pctile_52w")
            alerts.append({
                "rule_type": "macro_yen_carry_unwind",
                "severity": "P0" if float(yc_score) >= cfg.yen_carry_danger else "P1",
                "title": "跨市场去杠杆警报：日元套息交易脆弱度进入高危区",
                "metric": (
                    f"脆弱度 {float(yc_score):.1f}/100 · USD/JPY "
                    f"{usdjpy_p if usdjpy_p is not None else '—'} · 日元 COT 52W "
                    f"{f'{float(jpy_pct):.0f}%' if jpy_pct is not None else '—'}"
                ),
                "threshold": f"日元套息脆弱度 >= {cfg.yen_carry_warn:g}",
                "impact": "日元套息仓位极端拥挤遇汇率/波动冲击，历史上易触发美股科技、日经与贵金属无差别流动去杠杆。",
            })

        # 8. 自研 FedWatch 7 日鹰鸽再定价突变（Phase 2）
        fw = rates.get("fedwatch") or {}
        rep_7d = fw.get("repricing_7d_bp")
        if rep_7d is not None and abs(float(rep_7d)) >= cfg.fedwatch_shift_bp:
            direction = "鹰派上移" if float(rep_7d) > 0 else "鸽派下移"
            alerts.append({
                "rule_type": "macro_fedwatch_repricing",
                "severity": "P1",
                "title": f"货币政策路径突变：FedWatch 12M 利率预期 7 日大幅{direction}",
                "metric": f"7日再定价 {float(rep_7d):+.0f}bp（终端预期 {fw.get('terminal_rate') or '—'}%）",
                "threshold": f"7 日隐含利率路径偏移 >= ±{cfg.fedwatch_shift_bp:g}bp",
                "impact": "短端利率预期剧烈重定价将直接重塑美债收益率、美元指数及纳指/恒生科技折现估值中枢。",
            })

        # 9. Open-RAI 跨资产风险偏好极值警报（Phase 2）
        rai = cycle_risk.get("open_rai") or {}
        rai_sc = rai.get("score")
        rai_mom = rai.get("momentum_20d")
        if rai_sc is not None and float(rai_sc) <= -cfg.open_rai_extreme_abs:
            alerts.append({
                "rule_type": "macro_open_rai_extreme",
                "severity": "P1",
                "title": "风险偏好极值机会提示：Open-RAI 跌入极度恐慌区",
                "metric": f"Open-RAI = {float(rai_sc):+.2f}（20日动量 {rai_mom if rai_mom is not None else '—'}）",
                "threshold": f"Open-RAI <= -{cfg.open_rai_extreme_abs:g}（左侧赔率窗口）",
                "impact": "跨资产风险偏好进入历史极度悲观分位，若未伴随深度衰退，未来 6–12 个月权益资产常呈正偏赔率。",
            })
        elif rai_sc is not None and float(rai_sc) >= cfg.open_rai_extreme_abs and (rai_mom is not None and float(rai_mom) <= -0.25):
            alerts.append({
                "rule_type": "macro_open_rai_extreme",
                "severity": "P1",
                "title": "风险偏好过热回落警报：Open-RAI 高位拐头",
                "metric": f"Open-RAI = {float(rai_sc):+.2f}（20日动量 {float(rai_mom):+.2f}）",
                "threshold": f"Open-RAI >= +{cfg.open_rai_extreme_abs:g} 且 20 日动量转负",
                "impact": "跨资产风险偏好处于极度拥挤高位且动量走弱，警惕高 Beta 板块获利了结与波动放大。",
            })

        return alerts
