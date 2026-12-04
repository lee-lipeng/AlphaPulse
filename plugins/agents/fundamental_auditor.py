"""官方 AI 分析师插件：财报质量与排雷审计官（plugins/agents/）。

在多智能体多空对抗辩论的第一阶段并发执行，基于真实估值、财报核心指标（ROE/毛利率/营收与利润增速/负债率）
与巨潮公告红黄灯排雷清单，为多空辩论提供基本面与合规底线核查。
"""

from __future__ import annotations

from typing import Any

from app.ai.base_agent import BaseAnalystAgent
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager


class FundamentalAuditorAgent(BaseAnalystAgent):
    """财报质量与公告排雷审计专家插件。"""

    agent_id = "ext_fundamental_auditor"
    name = "财报质量与排雷审计官"
    mandate = "核查估值水位、ROE/利润增速/资产负债率质量，以及巨潮红黄灯排雷与催化公告"

    def slice_dossier(self, dossier: dict[str, Any]) -> dict[str, Any]:
        return {
            "symbol": dossier.get("symbol"),
            "name": dossier.get("name"),
            "theme": dossier.get("theme"),
            "price": dossier.get("price"),
            "fundamentals": dossier.get("fundamentals"),
            "risk_radar": dossier.get("risk_radar"),
        }

    def deterministic_report(self, dossier: dict[str, Any]) -> str:
        fund = dossier.get("fundamentals") or {}
        val = fund.get("valuation") or {}
        fin = fund.get("financials") or {}
        rr = dossier.get("risk_radar") or {}

        pe = val.get("pe_ttm")
        pb = val.get("pb_mrq") if val.get("pb_mrq") is not None else val.get("pb")
        mv = val.get("total_mv_yi")
        val_parts: list[str] = []
        if pe is not None:
            val_parts.append(f"PE-TTM={pe}")
        if pb is not None:
            val_parts.append(f"PB={pb}")
        if mv is not None:
            val_parts.append(f"总市值={mv}亿")
        val_line = "、".join(val_parts) if val_parts else "暂无实时估值快照"

        fin_parts: list[str] = []
        if fin.get("report_period"):
            fin_parts.append(f"报告期 {fin['report_period']}")
        if fin.get("roe") is not None:
            fin_parts.append(f"ROE {fin['roe']}%")
        if fin.get("revenue_yoy") is not None:
            fin_parts.append(f"营收同比 {fin['revenue_yoy']:+.1f}%")
        if fin.get("net_profit_yoy") is not None:
            fin_parts.append(f"净利同比 {fin['net_profit_yoy']:+.1f}%")
        if fin.get("gross_margin") is not None:
            fin_parts.append(f"毛利率 {fin['gross_margin']}%")
        if fin.get("debt_to_asset") is not None:
            fin_parts.append(f"资产负债率 {fin['debt_to_asset']}%")
        fin_line = "，".join(fin_parts) if fin_parts else "当前未获取到季度财报明细（ETF/指数或上游暂缺）"

        risk_label = rr.get("label") or "绿灯常态安全"
        red_flags = rr.get("red_flags") or []
        yellow_flags = rr.get("yellow_flags") or []
        pos_cats = rr.get("positive_catalysts") or []
        if red_flags:
            risk_line = f"{risk_label}：触发 {len(red_flags)} 项红灯（{'; '.join(red_flags[:2])}）"
        elif yellow_flags:
            risk_line = f"{risk_label}：存在 {len(yellow_flags)} 项黄灯关注（{'; '.join(yellow_flags[:2])}）"
        else:
            risk_line = f"{risk_label}，近期未检出退市/立案/重大减持红黄灯公告"
        if pos_cats:
            risk_line += f"；正向催化：{pos_cats[0]}"

        return (
            f"- **估值水位**：{val_line}。\n"
            f"- **财报成色**：{fin_line}。\n"
            f"- **公告排雷审计**：{risk_line}。"
        )


def register(manager: PluginManager) -> None:
    agent = FundamentalAuditorAgent()
    manager.register(
        PluginDescriptor(
            plugin_id=agent.agent_id,
            name=agent.name,
            category=PluginCategory.AGENT,
            version="1.0.0",
            builtin=False,
            description="多智能体辩论扩展专家：独立核查估值、最新季度财报指标与红黄灯公告排雷",
            author="AlphaPulse",
            instance=agent,
        )
    )
