"""基于 LiteLLM 的全模型统一网关与 Magpie 生态协同服务。

核心能力：
1. 借助 LiteLLM 覆盖市面上几乎全部大模型（OpenAI/Claude/Gemini/DeepSeek/Qwen/GLM/Kimi/Ollama/vLLM 等）；
2. 原生支持 Magpie (`yetone/magpie`) 本地网关自动探测、模型列表同步与流量标识 (`User-Agent: alphapulse/... litellm`)；
3. 提供防幻觉数据注入的流式（SSE）个股技术面快速诊股能力，强制附带数据溯源与非投资建议免责声明。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from typing import Any, Literal

# 强制 LiteLLM 使用内置本地模型价格表，避免离线或弱网环境下导入时请求 GitHub 导致启动阻塞
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import httpx
from loguru import logger

from app import __version__
from app.ai.llm_config import LLMConfigManager


def _extract_reasoning_delta(delta: Any) -> str:
    """兼容各模型/网关的思考流字段（Kimi K2.5/K3、DeepSeek-R1、Qwen3、Anthropic Thinking 等）。"""
    if delta is None:
        return ""
    for attr in ("reasoning_content", "reasoning", "thinking"):
        val = delta.get(attr) if isinstance(delta, dict) else getattr(delta, attr, None)
        if isinstance(val, str) and val:
            return val
    psf = (
        delta.get("provider_specific_fields")
        if isinstance(delta, dict)
        else getattr(delta, "provider_specific_fields", None)
    )
    if isinstance(psf, dict):
        for attr in ("reasoning_content", "reasoning", "thinking"):
            val = psf.get(attr)
            if isinstance(val, str) and val:
                return val
    return ""


def _extract_text_and_thinking(delta: Any) -> tuple[str, str]:
    """同时提取增量正文与增量思考文本，兼容字符串与内容块列表两种格式。"""
    reasoning_text = _extract_reasoning_delta(delta)
    raw_content = (
        delta.get("content") if isinstance(delta, dict) else getattr(delta, "content", None)
    )
    if isinstance(raw_content, str):
        return raw_content, reasoning_text
    if isinstance(raw_content, list):
        text_parts: list[str] = []
        extra_thinking: list[str] = []
        for blk in raw_content:
            if not isinstance(blk, dict):
                continue
            b_type = str(blk.get("type") or "")
            if b_type in ("thinking", "reasoning"):
                val = blk.get("thinking") or blk.get("reasoning") or blk.get("text")
                if isinstance(val, str) and val:
                    extra_thinking.append(val)
            elif isinstance(blk.get("text"), str):
                text_parts.append(blk["text"])
        if extra_thinking and not reasoning_text:
            reasoning_text = "".join(extra_thinking)
        return "".join(text_parts), reasoning_text
    return "", reasoning_text


def _get_litellm() -> Any:
    """按需懒加载 LiteLLM，避免应用冷启动时因重量级依赖拖慢首屏响应。"""
    import litellm

    litellm.telemetry = False
    litellm.suppress_debug_info = True
    return litellm

# 常用直连模型供应商预设，供前端快速下拉选择
SUPPORTED_PROVIDER_PRESETS: list[dict[str, Any]] = [
    {"id": "magpie", "name": "Magpie 本地统一网关 (推荐)", "example_models": ["openai/deepseek-chat", "openai/claude-sonnet-4", "openai/gemini-2.5-pro"]},
    {"id": "deepseek", "name": "DeepSeek", "example_models": ["deepseek/deepseek-chat", "deepseek/deepseek-reasoner"]},
    {"id": "openai", "name": "OpenAI", "example_models": ["openai/gpt-4o", "openai/gpt-4o-mini", "openai/o3-mini"]},
    {"id": "anthropic", "name": "Anthropic Claude", "example_models": ["anthropic/claude-3-7-sonnet-latest", "anthropic/claude-3-5-haiku-latest"]},
    {"id": "gemini", "name": "Google Gemini", "example_models": ["gemini/gemini-2.5-pro", "gemini/gemini-2.5-flash"]},
    {"id": "dashscope", "name": "阿里通义千问 (DashScope)", "example_models": ["dashscope/qwen-max", "dashscope/qwen-plus", "dashscope/qwen-turbo"]},
    {"id": "zai", "name": "智谱 GLM", "example_models": ["openai/glm-4-plus", "openai/glm-4-flash"]},
    {"id": "moonshot", "name": "月之暗面 Kimi", "example_models": ["moonshot/moonshot-v1-8k", "moonshot/kimi-k2-0711-preview"]},
    {"id": "ollama", "name": "本地 Ollama (零成本)", "example_models": ["ollama/qwen2.5:14b", "ollama/deepseek-r1:14b"]},
    {"id": "openrouter", "name": "OpenRouter 聚合", "example_models": ["openrouter/deepseek/deepseek-r1", "openrouter/anthropic/claude-3.7-sonnet"]},
]


class ModelOutputError(RuntimeError):
    """可直接向用户展示的本地模型调用错误。"""


def stream_error_message(exc: Exception) -> str:
    """保留可行动的错误信息，避免把供应商响应、请求参数或凭据透传到前端。"""
    if isinstance(exc, ModelOutputError):
        return str(exc)
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "等待模型响应超时，请稍后重试"
    logger.warning("AI 流式生成失败，异常类型 {}", type(exc).__name__)
    return "生成中断，请检查模型配置或稍后重试"


class LLMGatewayService:
    """AlphaPulse AI 模型网关统一门面。"""

    def __init__(self, config_mgr: LLMConfigManager) -> None:
        self._cfg_mgr = config_mgr
        self._ua = f"alphapulse/{__version__} litellm"
        self._usage_date: str = ""
        self._daily_tokens_used: int = 0
        self._daily_requests: int = 0
        self._client: Any = None
        self._load_lock = asyncio.Lock()

    async def _load_client(self) -> Any:
        """首次加载模型库会读取分词表。在线程中初始化，避免阻塞健康探针和行情推送。"""
        if self._client is None:
            async with self._load_lock:
                if self._client is None:
                    self._client = await asyncio.to_thread(_get_litellm)
        return self._client

    def _record_usage(self, tokens: int) -> None:
        from app.core.calendar import trading_calendar

        today = trading_calendar.today_cn().isoformat()
        if today != self._usage_date:
            self._usage_date = today
            self._daily_tokens_used = 0
            self._daily_requests = 0
        self._daily_requests += 1
        if tokens > 0:
            self._daily_tokens_used += int(tokens)

    def _check_budget(self) -> None:
        from app.core.calendar import trading_calendar

        today = trading_calendar.today_cn().isoformat()
        if today != self._usage_date:
            self._usage_date = today
            self._daily_tokens_used = 0
            self._daily_requests = 0
        budget = int(self._cfg_mgr.current.daily_token_budget or 0)
        if budget > 0 and self._daily_tokens_used >= budget:
            raise ModelOutputError(
                f"当日 AI Token 预算已用尽 ({self._daily_tokens_used:,}/{budget:,})，可在系统配置调高预算或明日自动重置"
            )

    def get_usage_stats(self) -> dict[str, Any]:
        """返回当日 AI Token 实际消耗与预算状态，供系统诊断面板展示。"""
        from app.core.calendar import trading_calendar

        today = trading_calendar.today_cn().isoformat()
        used = self._daily_tokens_used if today == self._usage_date else 0
        reqs = self._daily_requests if today == self._usage_date else 0
        budget = int(self._cfg_mgr.current.daily_token_budget or 0)
        return {
            "date": today,
            "tokens_used": used,
            "requests": reqs,
            "daily_token_budget": budget,
            "utilization_pct": round(used / budget * 100.0, 2) if budget > 0 else 0.0,
        }

    async def probe_magpie(self, gateway_url: str | None = None) -> dict[str, Any]:
        """探测本地 Magpie 网关存活状态并拉取其 `/v1/models` 模型池列表。"""
        from app.core.net_guard import validate_outbound_url

        base = (gateway_url or self._cfg_mgr.current.magpie_gateway_url or "http://127.0.0.1:3425").rstrip("/")
        try:
            base = validate_outbound_url(
                base, allow_http=True, allow_local=True, field_name="magpie_gateway_url"
            ).rstrip("/")
        except ValueError as exc:
            return {
                "online": False,
                "gateway_url": base,
                "v1_url": f"{base}/v1",
                "models": [],
                "message": str(exc),
            }
        v1_url = base if base.endswith("/v1") else f"{base}/v1"
        headers = {"User-Agent": self._ua}
        if self._cfg_mgr.current.api_key:
            headers["Authorization"] = f"Bearer {self._cfg_mgr.current.api_key}"

        try:
            # 显式关闭 trust_env，防止本机系统代理劫持 127.0.0.1:3425 本地 Magpie 探测请求
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(3.5, connect=2.0), trust_env=False
            ) as client:
                resp = await client.get(f"{v1_url}/models", headers=headers)
                resp.raise_for_status()
                payload = resp.json()
                raw_list = payload.get("data", []) if isinstance(payload, dict) else []
                models = [
                    str(item.get("id"))
                    for item in raw_list
                    if isinstance(item, dict) and item.get("id")
                ]
                return {
                    "online": True,
                    "gateway_url": base,
                    "v1_url": v1_url,
                    "models": models,
                    "message": f"已探测到 Magpie 网关在线，共发现 {len(models)} 个可用模型/路由组",
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "online": False,
                "gateway_url": base,
                "v1_url": v1_url,
                "models": [],
                "message": f"未检测到 Magpie 网关运行 ({type(exc).__name__}: {exc})",
            }

    def _resolve_call_kwargs(
        self,
        tier: Literal["default", "fast", "reasoning"] = "default",
        model_override: str | None = None,
    ) -> dict[str, Any]:
        """按网关模式（Magpie / LiteLLM 直连）与任务分级解析 LiteLLM 调用参数。"""
        cfg = self._cfg_mgr.current
        if model_override:
            model = model_override
        elif tier == "fast" and cfg.fast_model:
            model = cfg.fast_model
        elif tier == "reasoning" and cfg.reasoning_model:
            model = cfg.reasoning_model
        else:
            model = cfg.default_model

        kwargs: dict[str, Any] = {
            "model": model,
            "extra_headers": {"User-Agent": self._ua},
            "timeout": 120 if tier == "reasoning" else 90,
        }

        if cfg.gateway_mode == "magpie":
            # 通过 Magpie 本地 OpenAI 兼容网关统一转发，确保模型名带 openai/ 前缀供 LiteLLM 路由
            if not model.startswith("openai/"):
                kwargs["model"] = f"openai/{model}"
            kwargs["api_base"] = cfg.api_base or f"{cfg.magpie_gateway_url.rstrip('/')}/v1"
            kwargs["api_key"] = cfg.api_key or "magpie-local"
            return kwargs

        # LiteLLM 直连模式：根据模型前缀自动匹配用户在 direct_providers 中配置的 Key/Base
        provider_prefix = model.split("/", 1)[0] if "/" in model else "openai"
        cred = cfg.direct_providers.get(provider_prefix) or cfg.direct_providers.get("default")
        if cred:
            if cred.api_key:
                kwargs["api_key"] = cred.api_key
            if cred.api_base:
                kwargs["api_base"] = cred.api_base
        elif cfg.api_key:
            kwargs["api_key"] = cfg.api_key
            if cfg.api_base and provider_prefix == "openai":
                kwargs["api_base"] = cfg.api_base
        return kwargs

    async def complete_text(
        self,
        messages: list[dict[str, str]],
        tier: Literal["default", "fast", "reasoning"] = "default",
        model_override: str | None = None,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        """执行一次非流式文本补全（带 429/5xx 瞬态指数退避重试），返回正文与用量统计。"""
        self._check_budget()
        litellm = await self._load_client()
        kwargs = self._resolve_call_kwargs(tier=tier, model_override=model_override)
        if max_tokens is not None and max_tokens > 0:
            kwargs["max_tokens"] = int(max_tokens)
        last_exc: Exception | None = None
        resp: Any = None
        for attempt in range(max(1, int(max_retries) + 1)):
            try:
                resp = await litellm.acompletion(
                    messages=messages,
                    temperature=temperature,
                    stream=False,
                    **kwargs,
                )
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                msg = str(exc).lower()
                is_transient = any(
                    tok in msg
                    for tok in ("429", "rate limit", "timeout", "timed out", "502", "503", "504", "connection")
                )
                if not is_transient or attempt >= max_retries:
                    raise
                await asyncio.sleep(0.6 * (2**attempt))
        if resp is None and last_exc is not None:
            raise last_exc
        content = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        p_tok = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
        c_tok = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
        t_tok = int(getattr(usage, "total_tokens", 0) or 0) if usage else 0
        est_tok = t_tok or (p_tok + c_tok) or max(1, (sum(len(str(m.get("content") or "")) for m in messages) + len(content)) // 3)
        self._record_usage(est_tok)
        return {
            "model": kwargs["model"],
            "gateway_mode": self._cfg_mgr.current.gateway_mode,
            "content": content,
            "usage": {
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": t_tok or est_tok,
            },
        }

    async def stream_stock_diagnosis(
        self,
        grounded_context: dict[str, Any],
        user_question: str | None = None,
        tier: Literal["default", "fast", "reasoning"] = "default",
    ) -> AsyncIterator[str]:
        """流式生成基于确定性数据的个股技术面与交易视角速评（严格防幻觉）。"""
        system_prompt = (
            "你是 AlphaPulse A 股专业量化投研分析助手。你必须严格遵守以下铁律：\n"
            "1. 严禁编造任何未在【确定性事实数据包】中出现的价格、涨跌幅、指标数值、财务数据或日期；\n"
            "2. 必须同时从【右侧趋势视角】与【左侧赔率视角】客观分析，并明确指出看多依据、潜在风险与逻辑证伪条件；\n"
            "3. 语言简洁专业，使用结构化 Markdown 输出（核心结论 / 技术与量价拆解 / 左右侧双视角观察 / 关键价位与风控提示）；\n"
            "4. 结尾必须附带“以上分析基于公开历史与实时行情计算，仅供研究参考，不构成任何投资建议”。"
        )
        context_json = json.dumps(grounded_context, ensure_ascii=False, indent=2)
        question = user_question.strip() if user_question else "请基于上述实时行情、均线/MACD/KDJ/RSI/布林带、筹码分布近似与支撑压力位，给出客观的深度技术面诊断。"
        user_prompt = f"【确定性事实数据包】\n```json\n{context_json}\n```\n\n【分析指令】\n{question}"

        self._check_budget()
        litellm = await self._load_client()
        kwargs = self._resolve_call_kwargs(tier=tier)
        logger.info(
            f"发起 AI 个股流式诊股 [mode={self._cfg_mgr.current.gateway_mode}, model={kwargs['model']}]"
        )
        stream_resp = await litellm.acompletion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.25,
            stream=True,
            **kwargs,
        )
        char_acc = len(user_prompt) // 3
        finish_reason = None
        has_text = False
        async for chunk in stream_resp:
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            finish_reason = getattr(choice, "finish_reason", None) or finish_reason
            text = getattr(choice.delta, "content", None)
            if text:
                has_text = has_text or bool(text.strip())
                char_acc += max(1, len(text) // 2)
                yield text
        self._record_usage(char_acc)
        # 只有明确正常结束的正文才允许作为已完成复盘落库，保留此前保存的完整版本。
        if not has_text:
            raise ModelOutputError("模型未返回正文，请稍后重试")
        if finish_reason != "stop":
            raise ModelOutputError("模型输出未完整结束，请重新生成")

    async def stream_chat_round(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tier: Literal["default", "fast", "reasoning"] = "default",
        model_override: str | None = None,
        temperature: float = 0.25,
    ) -> AsyncIterator[dict[str, Any]]:
        """执行单轮流式对话补全（原生支持 OpenAI/LiteLLM Function Calling 与推理思考流）。

        产出事件格式：
        - `{"type": "reasoning", "content": "..."}`：实时增量思考过程 Token（Kimi/DeepSeek-R1/Qwen3 等）；
        - `{"type": "text", "content": "..."}`：实时增量正文 Token；
        - `{"type": "tool_call_progress", "count": int, "tool": "..."}`：工具参数生成保活进度；
        - `{"type": "round_end", "content": "...", "reasoning": "...", "tool_calls": [...], "finish_reason": "...", "model": "..."}`：本轮结束汇总。
        """
        self._check_budget()
        litellm = await self._load_client()
        kwargs = self._resolve_call_kwargs(tier=tier, model_override=model_override)
        call_kwargs: dict[str, Any] = {
            "messages": messages,
            "temperature": temperature,
            "stream": True,
            **kwargs,
        }
        if tools:
            call_kwargs["tools"] = tools
            call_kwargs["tool_choice"] = "auto"

        stream_resp = await litellm.acompletion(**call_kwargs)

        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_acc: dict[int, dict[str, Any]] = {}
        last_finish_reason = ""
        last_progress_ts = time.monotonic()

        async for chunk in stream_resp:
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            choice0 = choices[0]
            fr = (
                choice0.get("finish_reason")
                if isinstance(choice0, dict)
                else getattr(choice0, "finish_reason", None)
            )
            if fr:
                last_finish_reason = str(fr)

            delta = (
                choice0.get("delta")
                if isinstance(choice0, dict)
                else getattr(choice0, "delta", None)
            )
            if delta is None:
                continue

            text, reasoning_text = _extract_text_and_thinking(delta)
            if reasoning_text:
                reasoning_parts.append(reasoning_text)
                last_progress_ts = time.monotonic()
                yield {"type": "reasoning", "content": reasoning_text}

            if text:
                text_parts.append(text)
                last_progress_ts = time.monotonic()
                yield {"type": "text", "content": text}

            raw_tcs = (
                delta.get("tool_calls")
                if isinstance(delta, dict)
                else getattr(delta, "tool_calls", None)
            ) or []
            emitted_new_tool = False
            latest_tool_name = ""
            for pos, tc in enumerate(raw_tcs):
                idx = getattr(tc, "index", None) if not isinstance(tc, dict) else tc.get("index")
                if idx is None:
                    idx = pos
                idx = int(idx)
                is_new = idx not in tc_acc
                entry = tc_acc.setdefault(
                    idx,
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                tc_id = getattr(tc, "id", None) if not isinstance(tc, dict) else tc.get("id")
                if tc_id:
                    entry["id"] = str(tc_id)

                fn = getattr(tc, "function", None) if not isinstance(tc, dict) else tc.get("function")
                if fn is not None:
                    fn_name = (
                        getattr(fn, "name", None) if not isinstance(fn, dict) else fn.get("name")
                    )
                    fn_args = (
                        getattr(fn, "arguments", None)
                        if not isinstance(fn, dict)
                        else fn.get("arguments")
                    )
                    if fn_name:
                        entry["function"]["name"] += str(fn_name)
                        if is_new:
                            emitted_new_tool = True
                    if fn_args:
                        entry["function"]["arguments"] += str(fn_args)
                if entry["function"]["name"]:
                    latest_tool_name = entry["function"]["name"]

            if raw_tcs:
                now_ts = time.monotonic()
                if emitted_new_tool or (now_ts - last_progress_ts >= 2.0):
                    last_progress_ts = now_ts
                    yield {
                        "type": "tool_call_progress",
                        "count": len(tc_acc),
                        "tool": latest_tool_name,
                    }

        tool_calls_out: list[dict[str, Any]] = []
        for idx in sorted(tc_acc.keys()):
            item = tc_acc[idx]
            if not item["function"]["name"]:
                continue
            if not item["id"]:
                item["id"] = f"call_{idx}"
            tool_calls_out.append(item)

        full_text = "".join(text_parts)
        full_reasoning = "".join(reasoning_parts)
        prompt_chars = sum(len(str(m.get("content") or "")) for m in messages)
        tc_chars = sum(len(it["function"]["arguments"]) for it in tool_calls_out)
        self._record_usage(
            max(1, (prompt_chars + len(full_text) + len(full_reasoning) + tc_chars) // 3)
        )

        yield {
            "type": "round_end",
            "content": full_text,
            "reasoning": full_reasoning,
            "tool_calls": tool_calls_out,
            "finish_reason": last_finish_reason,
            "model": kwargs["model"],
        }
