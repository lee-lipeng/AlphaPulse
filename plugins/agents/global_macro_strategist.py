"""官方 AI 分析师插件：全球宏观与跨境资金策略师（plugins/agents/）。

在个股 7+N 多智能体多空对抗辩论的第一阶段并发执行：
基于 AlphaPulse 本地 DuckDB 实时聚合的全球宏观底座（美元净流动性、美债 10Y TIPS 实际利率、
桥水增长-通胀四象限、美元微笑曲线、Open-RAI 风险偏好、日元套息脆弱度与活跃黑天鹅红线），
结合标的所属行业/风格对海外宏观因子的敏感度（科技成长/资源周期/红利防御/出海制造/跨境 ETF），
为个股多空决策提供 Top-Down 华尔街全球宏观顺逆风判定。
"""

from __future__ import annotations

from typing import Any

from app.ai.base_agent import BaseAnalystAgent
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager


def classify_macro_sensitivity(name: str, theme: str, symbol: str) -> tuple[str, str]:
    """根据标的简称、题材与代码识别其对全球宏观因子的核心敏感类别。"""
    text = f"{name} {theme} {symbol}".upper()
    if any(k in text for k in ("纳指", "标普", "513100", "513500")):
        return "us_equity", "美股宽基/科技折现敏感型"
    if any(k in text for k in ("恒生", "港股", "513330", "中概")):
        return "hk_offshore", "离岸港股美元流动性敏感型"
    if any(k in text for k in ("黄金", "贵金属", "518880", "白银", "金矿")):
        return "gold", "黄金/抗滞胀避险资产"
    if any(k in text for k in ("国债", "511090", "511260", "债券")):
        return "cn_bond", "中国利率债防御资产"
    if any(k in text for k in ("铜", "有色", "石油", "石化", "能源", "煤炭", "化工", "资源", "矿业", "铝", "稀土")):
        return "commodity_cyclical", "全球定价资源与顺周期型"
    if any(k in text for k in ("半导体", "芯片", "AI", "算力", "光模块", "软件", "机器人", "创新药", "科技", "电子", "通信", "新能源", "创业板", "科创")):
        return "growth_tech", "长久期科技成长（高 TIPS 折现敏感型）"
    if any(k in text for k in ("红利", "银行", "电力", "公用", "水电", "高速", "保险", "电信", "运营商")):
        return "dividend_defensive", "高股息红利防御型"
    if any(k in text for k in ("出海", "家电", "汽车", "机械", "航运", "港口", "出口", "跨境")):
        return "export_fx", "全球需求与汇率弹性（出海链）"
    return "broad_cn", "中国核心权益（内外流动性综合型）"


class GlobalMacroStrategistAgent(BaseAnalystAgent):
    """华尔街全球宏观与跨境资金策略师插件（注入个股 7+N 多空辩论）。"""

    agent_id = "ext_global_macro_strategist"
    name = "全球宏观与跨境资金策略师"
    mandate = (
        "从 Top-Down 华尔街宏观视角评估美元净流动性、10Y TIPS 实际利率、桥水四象限、"
        "美元微笑、Open-RAI 与黑天鹅红线对该标的所在风格的顺逆风影响"
    )

    def slice_dossier(self, dossier: dict[str, Any]) -> dict[str, Any]:
        sens_code, sens_label = classify_macro_sensitivity(
            str(dossier.get("name") or ""),
            str(dossier.get("theme") or ""),
            str(dossier.get("symbol") or ""),
        )
        return {
            "symbol": dossier.get("symbol"),
            "name": dossier.get("name"),
            "theme": dossier.get("theme"),
            "price": dossier.get("price"),
            "macro_sensitivity": {"code": sens_code, "label": sens_label},
            "global_macro": dossier.get("global_macro"),
        }

    def deterministic_report(self, dossier: dict[str, Any]) -> str:
        gm = dossier.get("global_macro")
        if not isinstance(gm, dict) or not gm.get("available"):
            return (
                "- **全球宏观底座状态**：本地全球宏观数据湖尚未完成首次同步，暂无法提供外部流动性与实际利率 Top-Down 校验。\n"
                "- **建议**：前往「全球宏观（快捷键 G W）」点击全量同步，解锁美元净流动性、TIPS 实际利率与桥水四象限联动。"
            )

        name = str(dossier.get("name") or dossier.get("symbol") or "")
        theme = str(dossier.get("theme") or "")
        symbol = str(dossier.get("symbol") or "")
        sens_code, sens_label = classify_macro_sensitivity(name, theme, symbol)

        q_code = str(gm.get("cycle_quadrant") or "")
        q_label = str(gm.get("cycle_quadrant_label") or "待定位").split("（")[0]
        liq_sig = str(gm.get("liquidity_signal") or "待同步")
        ds_zone = str(gm.get("dollar_smile_zone") or "")
        ds_label = str(gm.get("dollar_smile_label") or "中枢震荡")
        tips = gm.get("real_10y_tips")
        rai = gm.get("open_rai_score")
        yc_score = gm.get("yen_carry_score")
        alerts = gm.get("black_swan_alerts") or []

        # 按标的宏观敏感类别生成确定性顺逆风研判
        if sens_code == "gold":
            bias = "宏观顺风占优" if (q_code in ("stagflation", "deflation") or (tips is not None and tips <= 1.8)) else "温和对冲"
            reason = f"当前处于「{q_label}」，黄金兼具抗滞胀与尾部对冲属性"
        elif sens_code == "dividend_defensive":
            bias = "宏观防御占优" if (q_code in ("stagflation", "deflation") or (tips is not None and tips >= 2.2)) else "稳健底仓"
            reason = f"在「{q_label}」× 高折现率环境下，低估值高股息现金流抗压优势突出"
        elif sens_code == "growth_tech":
            if tips is not None and tips >= 2.4:
                bias = "折现率逆风承压"
                reason = f"美债 10Y TIPS 实际利率达 {tips:.2f}% 处于高位压制区间，叠加「{q_label}」，需严控高估值弹性仓位，优先关注景气兑现核心龙头"
            elif q_code == "goldilocks" and gm.get("liquidity_regime") == "expanding":
                bias = "宏观顺风主升"
                reason = f"美元流动性扩张叠加「{q_label}」，长久期科技成长估值扩张阻力最小"
            else:
                bias = "结构分化精选"
                reason = f"当前处于「{q_label}」×「{ds_label}」，科技成长受海外折现率制约，以本土产业催化主导"
        elif sens_code == "commodity_cyclical":
            if q_code in ("reflation", "stagflation"):
                bias = "宏观景气顺风"
                reason = f"「{q_label}」环境下上游能源与工业金属具备通胀定价与供给弹性优势"
            else:
                bias = "需求周期博弈"
                reason = f"当前处于「{q_label}」，需密切跟踪 OECD 领先指标与中国社融/PMI 需求兑现"
        elif sens_code == "hk_offshore":
            if ds_zone in ("left_stress", "right_exceptionalism"):
                bias = "外资流动性逆风"
                reason = f"美元处于「{ds_label}」，离岸港股对外资资金面与 TIPS 折现率较敏感，宜防外盘波动"
            else:
                bias = "离岸流动性改善"
                reason = f"美元「{ds_label}」缓和离岸资金外流压力，利于估值修复"
        elif sens_code == "export_fx":
            bias = "关注汇率与欧美需求差"
            reason = f"美元处于「{ds_label}」，出海链需同步权衡汇兑弹性与海外增长景气度"
        else:
            bias = "内外均衡结构市"
            reason = f"外部处于「{q_label}」×「{ds_label}」，以国内政策与 A 股自身周期为主、防范海外黑天鹅外溢"

        metrics_parts = [f"桥水象限【{q_label}】", f"流动性【{liq_sig}】", f"美元【{ds_label}】"]
        if tips is not None:
            metrics_parts.append(f"10Y TIPS {tips:.2f}%")
        if rai is not None:
            metrics_parts.append(f"Open-RAI {rai:+.2f}")
        if yc_score is not None:
            metrics_parts.append(f"日元套息脆弱度 {yc_score:.0f}/100")

        alert_line = (
            f"触发 {len(alerts)} 项黑天鹅预警（首要：{alerts[0]['title']}），严控杠杆与高 Beta 暴露"
            if alerts
            else "当前 9 项全球宏观黑天鹅风控红线均未触发，无系统性流动性事故压制"
        )

        return (
            f"- **宏观大环境锚定**：{' · '.join(metrics_parts)}。\n"
            f"- **标的宏观传导（{sens_label}）**：**{bias}** — {reason}。\n"
            f"- **跨境尾部风控闸门**：{alert_line}。"
        )


def register(manager: PluginManager) -> None:
    agent = GlobalMacroStrategistAgent()
    manager.register(
        PluginDescriptor(
            plugin_id=agent.agent_id,
            name=agent.name,
            category=PluginCategory.AGENT,
            version="1.0.0",
            builtin=False,
            description="华尔街 Top-Down 全球宏观策略师：将美元流动性、TIPS 实际利率、桥水四象限与黑天鹅红线注入个股多空辩论",
            author="AlphaPulse",
            instance=agent,
        )
    )
