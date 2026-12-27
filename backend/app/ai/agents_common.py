"""Phase 4 多智能体多空辩论投研、AI 自然语言选股（NL→DSL）与全局上下文 Copilot 引擎（FR-14）。

核心架构原则：
1. **确定性事实先行（Grounded-First）**：所有智能体推理均建立在本地量化引擎实时产出的精确数据底座之上，严禁编造价位与指标；
2. **7 节点 DAG 多角色编排**：
   - 第一阶段（四维并行分析）：技术与左右侧分析师、资金与流动性分析师、情绪周期分析师、消息面催化分析师；
   - 第二阶段（多空对抗辩论）：多头研究员（Bull）vs 空头风控辩手（Bear）；
   - 第三阶段（终审裁决）：首席策略风控官（综合仓位、关键位、证伪条件与合规免责）；
3. **韧性降级机制**：优先调用 `LLMGatewayService`（Magpie 本地网关 / LiteLLM 100+ 模型），若用户未配置 Key 或选用极速模式，
   自动无缝降级为确定性量化规则专家合成，确保 100% 可用且输出结构一致；
4. **透明可编辑 NL→DSL**：自然语言选股必须先转为标准 `ScreenerEngine` JSON DSL 并经严格 Schema 校验，拒绝黑盒推荐。
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

DISCLAIMER = "以上分析均基于公开实时与历史量化数据推演，仅供投研参考，不构成任何投资建议。"

_VERDICT_TAG_RE = re.compile(r"<!--\s*VERDICT:\s*(\{.*?\})\s*-->", re.DOTALL)


def classify_verdict_stance(verdict_text: str) -> Literal["bullish", "avoid", "neutral"]:
    """将综合定性文本归类为看多 / 高危回避 / 中性观望，用于 T+N 胜率与躲跌率校准统计。"""
    t = (verdict_text or "").strip()
    if any(k in t for k in ("回避", "禁接", "高危", "破位", "空头", "偏空", "看空", "清仓", "冻结", "飞刀", "警惕")):
        return "avoid"
    if any(k in t for k in ("中性", "观望", "待确认")):
        return "neutral"
    if any(k in t for k in ("看多", "偏多", "低吸", "主升", "强势", "右侧", "进攻", "重点关注", "潜伏", "机会", "多头")):
        return "bullish"
    return "neutral"


def extract_structured_verdict(
    chief_text: str, fallback_verdict: str
) -> tuple[str, dict[str, Any]]:
    """从首席策略官终审报告中解析结构化定性（优先机器标签，其次 ### 综合定性正文）并返回清洗后正文。"""
    raw = chief_text or ""
    parsed: dict[str, Any] = {}
    m = _VERDICT_TAG_RE.search(raw)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            parsed = {}
        clean_md = _VERDICT_TAG_RE.sub("", raw).strip()
    else:
        clean_md = raw.strip()

    verdict_str = str(parsed.get("verdict") or "").strip()
    if not verdict_str:
        # 兜底从 ### 综合定性 段落提取【...】定性标签
        sec_m = re.search(r"###\s*综合定性([\s\S]{0,220})", clean_md)
        if sec_m:
            bracket_m = re.search(r"【([^】]{2,28})】", sec_m.group(1))
            if bracket_m:
                verdict_str = bracket_m.group(1).strip()
    if not verdict_str:
        verdict_str = str(fallback_verdict or "中性观察").strip()

    stance_raw = str(parsed.get("stance") or "").strip().lower()
    if stance_raw not in ("bullish", "avoid", "neutral"):
        stance_raw = classify_verdict_stance(verdict_str)

    conf_val: int | None = None
    if parsed.get("confidence") is not None:
        try:
            conf_val = max(0, min(100, int(round(float(parsed["confidence"])))))
        except (TypeError, ValueError, OverflowError):
            conf_val = None

    return clean_md, {
        "verdict": verdict_str[:64],
        "stance": stance_raw,
        "confidence": conf_val,
    }
