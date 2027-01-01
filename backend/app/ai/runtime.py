"""AlphaPulse 统一 Agent 运行时底座（Unified AgentRuntime · Phase 3）。

聚合此前散落在 copilot / agents / macro_ic / ai 四处的公共能力：
1. `SharedBlackboard`：结构化多智能体共享黑板（证据、观点、风险旗标、关键数值）；
2. `DynamicToolRouter`：基于页面上下文 + 用户问题意图动态裁剪 Top 15 高相关工具 Schema，
   彻底消除 Copilot 每轮塞入全量 66 工具导致的 ~18k Token 轰炸与工具幻觉；
3. `DeterministicFactCritic`：零 Token 确定性事实核验器，校验终审报告关键数值与红灯排雷是否偏离事实底座；
4. `PromptRegistry`：版本化集中提示词模板与统一防幻觉/免责声明片段；
5. `AgentTraceSpan`：逐节点耗时、模式与 Token 遥测对象。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

UNIFIED_DISCLAIMER = (
    "风险提示：以上分析基于公开量化与历史数据自动生成，仅供本地投研与风控辅助参考，不构成任何投资建议。"
)


@dataclass(slots=True)
class AgentTraceSpan:
    """单个 Agent 节点执行遥测跨度。"""

    node_id: str
    phase: str
    mode: str
    duration_ms: int
    tokens_used: int = 0
    ok: bool = True
    error: str | None = None


@dataclass
class SharedBlackboard:
    """多智能体协作共享黑板：统一沉淀权威事实底座、专家结构化论据与风控红灯。"""

    topic: str
    facts: dict[str, Any] = field(default_factory=dict)
    claims: dict[str, str] = field(default_factory=dict)
    rebuttals: dict[str, str] = field(default_factory=dict)
    risk_flags: list[str] = field(default_factory=list)
    role_weights: dict[str, float] = field(default_factory=dict)
    traces: list[AgentTraceSpan] = field(default_factory=list)

    def post_claim(self, role_id: str, content: str) -> None:
        self.claims[role_id] = content

    def post_rebuttal(self, role_id: str, content: str) -> None:
        self.rebuttals[role_id] = content

    def add_trace(self, span: AgentTraceSpan) -> None:
        self.traces.append(span)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "role_weights": dict(self.role_weights),
            "risk_flags": list(self.risk_flags),
            "claims_count": len(self.claims),
            "rebuttals_count": len(self.rebuttals),
            "traces": [
                {
                    "node_id": t.node_id,
                    "phase": t.phase,
                    "mode": t.mode,
                    "duration_ms": t.duration_ms,
                    "ok": t.ok,
                }
                for t in self.traces
            ],
        }


class PromptRegistry:
    """集中版本化 Prompt 模板注册表（统一防幻觉铁律与免责声明，便于离线评测追踪）。"""

    VERSION = "v5.0"

    ANTI_HALLUCINATION_RULE = (
        "严禁编造任何未在输入数据包中出现的价格、涨跌幅、成交额、财务指标、连板数或新闻公告；"
        "遇到缺失字段须明确说明数据暂缺。"
    )

    @classmethod
    def build_rebuttal_prompt(cls, *, title: str, opponent_title: str, policy_injection: str = "") -> str:
        return (
            f"你是 AlphaPulse 投研辩论席的【{title}】，现进入第二轮【交叉质询反驳（Cross-Rebuttal）】。\n"
            f"请直面【{opponent_title}】在第一轮提出的核心质疑与证据，逐点回应：\n"
            "1. 指出对方逻辑中忽略的量化事实或过度悲观/乐观的前提；\n"
            "2. 明确承认对方成立的真实风险点，并给出可量化的应对或证伪条件。\n"
            f"{policy_injection}"
            f"{cls.ANTI_HALLUCINATION_RULE}\n"
            "输出 2~3 条精炼反驳要点（总计 160 字以内）。"
        )

    @classmethod
    def build_chief_verdict_prompt(cls, *, role_weights: dict[str, float], policy_injection: str = "") -> str:
        weight_line = " · ".join(f"{k}={v:.2%}" for k, v in role_weights.items())
        return (
            "你是 AlphaPulse 【首席策略风控官】。\n"
            f"请综合所有分析师报告、多空双轮交叉辩论（含反驳），按专家权重（{weight_line}）"
            "给出客观、可执行的 Markdown 终审研判：\n"
            f"{policy_injection}"
            "第一行必须输出隐藏结构化结论标签（供事后 T+N 胜率校准），格式严格为：\n"
            '<!-- VERDICT: {"verdict": "简短定性(8字内如右侧强势主升/回踩低吸观察/中性震荡观望/高危破位回避)", "stance": "bullish|neutral|avoid", "confidence": 0到100整数} -->\n'
            "随后必须包含：### 综合定性、### 左右侧策略适配、### 关键价位与风控底线（止损/支撑/目标）、### 逻辑证伪条件。\n"
            f"{cls.ANTI_HALLUCINATION_RULE}\n"
            f"结尾必须附带：{UNIFIED_DISCLAIMER}"
        )


class DeterministicFactCritic:
    """零 Token 确定性事实核验器：检测终审文本是否存在明显价格幻觉或遗漏排雷红灯。"""

    _PRICE_RE = re.compile(r"(?:现价|当前价|股价|最新价|止损位?|目标位?)\s*[:：约为]?\s*[¥￥]?\s*(\d+(?:\.\d{1,3})?)")

    @classmethod
    def audit_verdict(
        cls,
        *,
        verdict_text: str,
        parsed_verdict: dict[str, Any],
        dossier: dict[str, Any],
    ) -> dict[str, Any]:
        """对比终审文本与 dossier 事实底座，输出结构化核验结果。"""
        warnings: list[str] = []
        ref_price = float(dossier.get("price") or 0.0)
        risk_radar = dossier.get("risk_radar") or {}
        risk_level = str(risk_radar.get("risk_level") or "unknown")
        stance = str(parsed_verdict.get("stance") or "neutral")

        # 1. 红灯排雷硬约束校验
        if risk_level == "red" and stance == "bullish":
            warnings.append("红灯排雷标的严禁输出看多结论，已由 Fact-Critic 强制纠偏为回避")
            parsed_verdict["stance"] = "avoid"
            parsed_verdict["verdict"] = "红灯风险回避"

        # 2. 关键报价偏离校验（若文本提及现价但偏离真实报价超过 18%，标记疑似数值幻觉）
        if ref_price > 0 and verdict_text:
            for m in cls._PRICE_RE.finditer(verdict_text):
                label_span = m.group(0)
                if any(k in label_span for k in ("现价", "当前价", "股价", "最新价")):
                    mentioned = float(m.group(1))
                    if mentioned > 0 and abs(mentioned - ref_price) / ref_price > 0.18:
                        warnings.append(
                            f"数值核验提示：文内提及价格 {mentioned:.2f} 与实时基准价 {ref_price:.2f} 偏差超 18%，请以顶部锚定行情为准"
                        )
                        break

        # 3. 左/右侧飞刀熔断一致性校验
        knife = bool(((dossier.get("left_right") or {}).get("left_side") or {}).get("knife_risk_triggered"))
        if knife and stance == "bullish":
            warnings.append("飞刀硬熔断已触发但终审偏多，请务必等待止跌结构确认后再行动")

        return {
            "passed": len(warnings) == 0,
            "checked_at": round(time.time(), 2),
            "ref_price": ref_price,
            "risk_level": risk_level,
            "warnings": warnings,
        }


class AgentRuntime:
    """每个应用容器共享的模型执行器。只保留节点摘要，不在遥测缓存中保存提示词和响应。"""

    def __init__(self, gateway: Any, config: Any) -> None:
        self.gateway = gateway
        self.config = config
        self.traces: deque[AgentTraceSpan] = deque(maxlen=256)

    def timeout(self, tier: str) -> float:
        profiles = self.config.current.runtime_profiles
        return profiles.llm_reasoning_timeout_seconds if tier == "reasoning" else profiles.llm_standard_timeout_seconds

    @property
    def daily_tokens_used(self) -> int:
        # 网关在新一天首次请求前可能还保留昨天的原始计数。
        if hasattr(self.gateway, "get_usage_stats"):
            return int(self.gateway.get_usage_stats()["tokens_used"])
        return int(getattr(self.gateway, "_daily_tokens_used", 0) or 0)

    @asynccontextmanager
    async def node(self, name: str, phase: str) -> AsyncIterator[AgentTraceSpan]:
        start = time.monotonic()
        trace = AgentTraceSpan(name, phase, "llm", 0)
        try:
            yield trace
        except BaseException as exc:
            trace.ok = False
            trace.error = type(exc).__name__
            raise
        finally:
            trace.duration_ms = round(1000 * (time.monotonic() - start))
            self.traces.append(trace)

    async def run_analysis(self, name: str, fn: Any, *args: Any) -> Any:
        """数值分析与模型节点共用遥测，计算在工作线程执行。"""
        async with self.node(name, "analysis") as trace:
            trace.mode = "quant"
            return await asyncio.to_thread(fn, *args)

    async def complete_text(self, *, node_id: str = "completion", **kwargs: Any) -> dict[str, Any]:
        async with self.node(node_id, "completion") as trace:
            async with asyncio.timeout(self.timeout(kwargs.get("tier", "default"))):
                response = await self.gateway.complete_text(**kwargs)
            if not str(response.get("content") or "").strip():
                trace.ok = False
                trace.error = "EmptyResponse"
            trace.tokens_used = int((response.get("usage") or {}).get("total_tokens") or 0)
            return response

    async def _stream(self, name: str, iterator: AsyncIterator[Any], tier: str) -> AsyncIterator[Any]:
        # 每次等上游下一项单独计时，不将客户端消费耗时算作模型超时；
        # 工具汇总、诊股和复盘的大段上下文会增加首包等待时间，保留显式配置的短超时。
        first_chunk = True
        async with self.node(name, "stream"), aclosing(iterator):
            while True:
                base_timeout = self.timeout(tier)
                wait_sec = (
                    max(base_timeout, 75.0)
                    if (name in {"copilot", "diagnosis"} and first_chunk and base_timeout >= 10.0)
                    else base_timeout
                )
                try:
                    async with asyncio.timeout(wait_sec):
                        item = await anext(iterator)
                except StopAsyncIteration:
                    return
                first_chunk = False
                yield item

    def stream_chat_round(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        return self._stream("copilot", self.gateway.stream_chat_round(**kwargs), kwargs.get("tier", "default"))

    def stream_stock_diagnosis(self, *args: Any, **kwargs: Any) -> AsyncIterator[str]:
        return self._stream("diagnosis", self.gateway.stream_stock_diagnosis(*args, **kwargs), kwargs.get("tier", "default"))


async def run_analyst(
    gateway: Any, node_id: str, *, system_prompt: str, user_content: str,
    fallback: str, tier: str, max_tokens: int | None = None, timeout: float | None = None,
) -> tuple[str, str]:
    """同一节点回退契约，取消请求直接上抛，空文本和上游异常均不得标记为模型结果。"""
    kwargs = dict(messages=[{"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content}], tier=tier, temperature=0.25)
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if isinstance(gateway, AgentRuntime):
        kwargs["node_id"] = node_id
    try:
        async with asyncio.timeout(timeout):
            result = await gateway.complete_text(**kwargs)
        text = (result.get("content") or "").strip()
        if text:
            return text, "llm"
    except Exception as exc:
        from loguru import logger
        logger.debug(f"{node_id} 节点回退 {type(exc).__name__}")
    return fallback, "quant_fallback"
