"""AlphaPulse 全数据工具感知 AI Copilot 副驾驶编排服务（Function Calling + 双层韧性降级）。

核心能力：
1. **原生多轮并行 Function Calling**：大模型可按需自主并发调用 `AlphaPulseToolRegistry` 中全部 24+ 项真实数据工具
   （含个股 K 线/筹码/基本面/排雷/交易计划、完整连板天梯与四池、集合竞价、异动主力资金、盘中七大策略、宏观外盘、
   国家队宽基 ETF、三源财经快讯、多策略选股、自选/持仓体检、每日复盘、页面全景快照、外部插件工具与扶摇 MCP 桥接）；
2. **实时页面状态融合**：理解用户当前浏览的页面、焦点证券、时间/周期/关键词筛选条件及多轮历史对话上下文；
3. **透明可观测 SSE 流**：实时推送 `meta` / `tool_start` / `tool_result` / `delta` / `done`，前端可清晰展示每次真实数据拉取；
4. **双层无缝降级**：
   - 模型不支持原生 `tools`（如部分推理模型或老旧代理）→ 自动降级为「智能意图与页面预取 + 真实数据注入流式回答」；
   - 网关离线或未配置 Key → 依然执行真实数据工具并生成结构化本地真实数据摘要，彻底告别空泛回复。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import CORE_INDICES
from app.engines.market_sync import MAINSTREAM_ETFS
from app.engines.short_term import UNIVERSE_NAME_MAP
from app.storage.models import Security
from app.tools.base import ToolExecutionResult
from app.tools.facade import resolve_symbol_or_name
from app.tools.registry import PAGE_TOOL_MAPPING, AlphaPulseToolRegistry, resolve_page_id

if TYPE_CHECKING:
    from app.ai.gateway import LLMGatewayService
    from app.container import AppContainer

DISCLAIMER = "以上分析均基于 AlphaPulse 实时与历史量化数据推演，仅供投研参考，不构成任何投资建议。"
MAX_TOOL_ROUNDS = 6
MAX_TOTAL_TOOL_CALLS = 16
MAX_CALLS_PER_TOOL = 4
MAX_TOOL_CONTEXT_CHARS = 52_000
MAX_SYNTHESIS_JSON_CHARS = 42_000
MAX_HISTORY_MESSAGES = 12
MAX_STEER_EXTENSION_ROUNDS = 3


@dataclass(slots=True)
class _ActiveCopilotRun:
    """运行中 Copilot 会话控制句柄（支持实时插话引导与即时服务端取消）。"""

    run_id: str
    steer_queue: asyncio.Queue[str] = field(default_factory=asyncio.Queue)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    created_at: float = field(default_factory=time.monotonic)


async def _iter_cancellable(
    iterator: AsyncIterator[dict[str, Any]],
    cancel_event: asyncio.Event,
) -> AsyncIterator[dict[str, Any]]:
    """包装异步事件流：一旦收到取消信号立即中止等待并关闭底层迭代器。"""
    ait = iterator.__aiter__()
    cancel_task = asyncio.create_task(cancel_event.wait())
    try:
        while True:
            if cancel_event.is_set():
                return
            next_task = asyncio.create_task(ait.__anext__())
            done, _ = await asyncio.wait(
                {next_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done and next_task not in done:
                next_task.cancel()
                try:
                    await next_task
                except (asyncio.CancelledError, StopAsyncIteration, Exception):
                    pass
                return
            try:
                item = next_task.result()
            except StopAsyncIteration:
                return
            yield item
    finally:
        if not cancel_task.done():
            cancel_task.cancel()
            try:
                await cancel_task
            except asyncio.CancelledError:
                pass
        aclose = getattr(ait, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:  # noqa: BLE001
                pass

_STOCK_CODE_RE = re.compile(r"(?<!\d)(?:SH|SZ|BJ)?([03689]\d{5})(?:\.(?:SH|SZ|BJ|CSI))?(?!\d)", re.IGNORECASE)

_TOOL_UNSUPPORTED_MARKERS = (
    "does not support tool",
    "tools is not supported",
    "tool_choice",
    "function calling is not supported",
    "unsupported param",
    "unsupportedparams",
    "unknown field \"tools\"",
    "unknown parameter: 'tools'",
    "unrecognized request argument supplied: tools",
    "reasoning models do not support tools",
)

# 智能降级预取的中文意图关键词映射
_INTENT_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("买卖点复盘", "走势复盘", "偏差原因", "错因", "深度归因", "滞后性", "滞后风险", "进化时机", "要不要进化", "该不该进化", "洗盘打损", "卖飞"), "get_decision_postmortem_and_timing_gate"),
    (("进化", "参数调优", "策略优化", "降权", "回滚", "影子测试", "提案", "策略健康", "策略退化"), "get_evolution_health_and_policies"),
    (("顺指数", "当前周期", "周期行情", "大盘周期", "regime", "电风扇周期"), "get_market_cycle_regime_diagnosis"),
    (("砸盘", "格局", "加仓概率", "次日行为", "席位漂移", "异动席位", "席位异动", "龙虎榜席位", "席位动力学", "五态", "游资席位", "马甲", "毒药同车", "黑马席位", "营业部习惯"), "get_lhb_seat_drift_alerts"),
    (("诱多", "出货", "带动性", "中军", "20cm", "套利", "补涨", "同板块对比", "联动分时"), "get_sector_linkage_compare"),
    (("进攻方向", "退潮方向", "跷跷板", "电风扇", "负反馈", "人气榜", "人气飙升"), "get_intraday_sector_radar"),
    (("卡位", "共振带动", "压异动", "次日剧本", "辨识度", "席位画像", "量化席位", "拉萨"), "get_post_market_sentiment_replay"),
    (("连板", "涨停", "跌停", "炸板", "天梯", "情绪", "龙头", "龙虎榜", "晋级率", "高标", "打板", "接力"), "get_sentiment_cycle"),
    (("竞价", "弱转强", "核按钮", "试盘", "定盘", "抢筹"), "get_auction_radar"),
    (("盘前", "隔夜", "作战图", "开盘基调"), "get_pre_market_plan"),
    (("异动", "主力", "资金流", "净流入", "净流出", "板块共振", "两市成交", "量能", "两融", "背离"), "get_anomaly_and_capital"),
    (("盘中", "闸门", "封单", "做t", "做T", "尾盘", "首阴", "盘中策略"), "get_intraday_strategies"),
    (("消息", "新闻", "快讯", "电报", "财联社", "金十", "利好", "利空", "催化", "公告", "舆情"), "get_news_catalyst"),
    (("国家队", "汇金", "证金", "社保", "宽基", "etf", "ETF", "护盘", "份额"), "get_national_etf_flow"),
    (("宏观", "外盘", "纳指", "美股", "中概", "恒生", "期指", "基差", "贴水", "erp", "ERP", "股债", "国债"), "get_macro_timing"),
    (("期权", "pcr", "PCR", "痛点", "max pain", "qvix", "QVIX", "隐含波动率", "gamma", "认购", "认沽", "期权龙虎榜"), "get_options_market_overview"),
    (("机构多空", "中信期货", "中信空单", "多空单", "中金所", "持买单", "持卖单", "净空单", "净多单", "国泰君安"), "get_cffex_institution_positions"),
    (("趋势", "轮动", "宽度", "rrg", "RRG", "风格", "大小盘"), "get_trend_and_rotation"),
    (("多因子", "综合打分", "宏观自适应"), "run_multifactor_screener"),
    (("选股", "筛选", "策略库", "自定义策略", "因子"), "list_screener_strategies"),
    (("自选", "监控池", "预警线"), "get_watchlist"),
    (("持仓", "仓位", "浮盈", "止盈", "集中度", "账户"), "get_portfolio_overview"),
    (("盈亏日历", "月度复盘", "纪律体检"), "get_monthly_review_calendar"),
    (("复盘", "日志", "错题", "观察池"), "get_daily_review"),
    (("研报", "辩论", "多角色"), "get_archived_research_reports"),
    (("大盘", "指数", "全景", "黄白线", "中位数", "涨跌分布", "拥挤度"), "get_market_overview"),
    (("顶底", "共振灯", "温度计", "五维周期", "黄金坑", "极度过热"), "get_market_cycle_resonance"),
    (("买前体检", "买前检查", "能买吗", "风控体检", "反冲动"), "run_pre_trade_checklist"),
    (("相似形态", "历史相似", "历史走势"), "match_stock_history_rhymes"),
    (("题材龙头", "同题材", "身位比价", "百亿中军"), "get_theme_leader_matrix"),
    (("净值", "mae", "MAE", "mfe", "MFE", "买卖流水", "行为诊断", "过山车"), "get_portfolio_performance_analytics"),
    (("组合回测", "策略回测", "回测实验室", "夏普", "卡玛", "牛熊胜率", "回测分析"), "run_strategy_backtest"),
    (("参数热力图", "防过拟合", "walk-forward", "样本外", "参数稳健"), "run_strategy_robustness_check"),
    (("数据湖", "水合", "断档", "健康度"), "get_data_lake_health"),
]

_CURRENT_PAGE_HINTS = ("当前页面", "这个页面", "本页", "当前界面", "页面数据", "页面上", "屏幕上", "当前展示", "我看到的")


def _is_tool_unsupported_error(exc: Exception) -> bool:
    """判断异常是否由目标大模型/网关不支持 Function Calling 参数导致。"""
    msg = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in msg for marker in _TOOL_UNSUPPORTED_MARKERS)


def _safe_parse_json_args(raw_args: str) -> dict[str, Any]:
    text = (raw_args or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        # 容错提取首个 JSON 对象
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                pass
        return {}


class CopilotAgentService:
    """AlphaPulse 全维度工具调用型 AI 副驾驶服务。"""

    def __init__(
        self,
        container: AppContainer,
        llm_gateway: LLMGatewayService,
        tool_registry: AlphaPulseToolRegistry,
    ) -> None:
        self._c = container
        self._llm = llm_gateway
        self._registry = tool_registry
        self._active_runs: dict[str, _ActiveCopilotRun] = {}

    def steer_run(self, run_id: str, message: str) -> dict[str, Any]:
        """向正在运行的 Copilot 会话注入实时补充/纠偏指令（类似 Codex 实时插话）。"""
        rid = str(run_id or "").strip()
        clean_msg = str(message or "").strip()[:2000]
        run = self._active_runs.get(rid)
        if run is None or run.cancel_event.is_set() or not clean_msg:
            return {"accepted": False, "run_id": rid, "queued_count": 0}
        run.steer_queue.put_nowait(clean_msg)
        return {
            "accepted": True,
            "run_id": rid,
            "queued_count": run.steer_queue.qsize(),
        }

    def stop_run(self, run_id: str) -> dict[str, Any]:
        """主动停止指定运行中的 Copilot 会话（立即取消等待中的模型与工具调用）。"""
        rid = str(run_id or "").strip()
        run = self._active_runs.get(rid)
        if run is None:
            return {"stopped": False, "run_id": rid}
        run.cancel_event.set()
        return {"stopped": True, "run_id": rid}

    @staticmethod
    def _drain_steers(run: _ActiveCopilotRun) -> list[str]:
        steers: list[str] = []
        while True:
            try:
                steers.append(run.steer_queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        return steers

    def _build_clean_synthesis_messages(
        self,
        *,
        question: str,
        page_label: str,
        page_id: str,
        focus_symbol: str,
        page_state: dict[str, Any],
        history: list[dict[str, Any]] | None,
        executed_results: list[ToolExecutionResult],
        applied_steers: list[str],
        continue_from: str = "",
        prior_response: str = "",
        latest_steers: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """构造无 `tool_calls`/`role: tool` 帧的干净汇总上下文，彻底规避部分模型/代理在关闭 tools 后空回或报错的问题。"""
        sys_prompt = self._build_system_prompt(
            page_context=page_label,
            page_id=page_id,
            focus_symbol=focus_symbol,
            page_state=page_state,
            enable_tools=False,
        )
        msgs: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        msgs.extend(self._normalize_history(history))

        # 按总字符预算均衡分配各工具结果，确保所有已调取数据均可见且不撑爆上下文
        count = max(1, len(executed_results))
        per_item_cap = max(1400, min(6000, MAX_SYNTHESIS_JSON_CHARS // count))
        grounded_items: list[dict[str, Any]] = []
        used_chars = 0
        for idx, res in enumerate(executed_results, start=1):
            remaining_items = max(1, len(executed_results) - idx + 1)
            budget = max(800, min(per_item_cap, (MAX_SYNTHESIS_JSON_CHARS - used_chars) // remaining_items))
            raw_json = res.to_llm_message_content(max_chars=budget)
            used_chars += len(raw_json)
            try:
                parsed_payload = json.loads(raw_json)
            except json.JSONDecodeError:
                parsed_payload = raw_json
            grounded_items.append(
                {
                    "tool": res.tool,
                    "label": res.label,
                    "ok": res.ok,
                    "summary": res.summary,
                    "data": parsed_payload,
                }
            )

        steer_block = ""
        if applied_steers:
            steer_lines = "\n".join(f"- {s}" for s in applied_steers)
            steer_block = f"\n\n【用户实时补充指令（务必优先兼顾）】\n{steer_lines}"

        user_parts: list[str] = []
        if grounded_items:
            user_parts.append(
                "【已调取的 AlphaPulse 真实数据汇总】\n```json\n"
                + json.dumps(grounded_items, ensure_ascii=False, separators=(",", ":"))
                + "\n```"
            )
        user_parts.append(f"【用户提问】\n{question}{steer_block}")
        user_parts.append(
            "请勿再尝试调用任何工具，直接基于上述已获取的真实数据输出完整、结构化、可执行的中文投研分析结论。"
        )
        msgs.append({"role": "user", "content": "\n\n".join(user_parts)})

        if prior_response.strip() and latest_steers:
            msgs.append({"role": "assistant", "content": prior_response.strip()[-6000:]})
            latest_lines = "\n".join(f"- {s}" for s in latest_steers)
            msgs.append(
                {
                    "role": "user",
                    "content": f"【用户实时补充/追问】\n{latest_lines}\n请紧接前文直接回答上述补充指令，无需重复前文已写内容。",
                }
            )
        elif continue_from.strip():
            msgs.append({"role": "assistant", "content": continue_from.strip()[-6000:]})
            msgs.append(
                {
                    "role": "user",
                    "content": "请紧接着上面中断的位置继续输出剩余分析内容，不要重复已写段落，保持结构完整。",
                }
            )
        return msgs

    def _build_system_prompt(
        self,
        *,
        page_context: str,
        page_id: str,
        focus_symbol: str,
        page_state: dict[str, Any],
        enable_tools: bool,
    ) -> str:
        now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        session = trading_calendar.get_session().value
        eff_td = trading_calendar.effective_data_trading_day().isoformat()
        page_meta = PAGE_TOOL_MAPPING.get(page_id, PAGE_TOOL_MAPPING["overview"])
        page_tools = ", ".join(page_meta.get("tools") or [])

        compact_state = ""
        if page_state:
            try:
                state_str = json.dumps(page_state, ensure_ascii=False, default=str)
                if len(state_str) > 2200:
                    state_str = state_str[:2200] + "…"
                compact_state = f"\n- 当前页面实时交互状态/筛选参数：{state_str}"
            except Exception:  # noqa: BLE001
                compact_state = ""

        pol_reg = getattr(self._c, "policy_registry", None)
        regime_line = ""
        if pol_reg is not None:
            from app.core.policy_registry import REGIME_LABELS

            cur_reg = pol_reg.current_regime
            debate_pol = pol_reg.get_policy("ai.debate_policy", regime=cur_reg)
            hint = str((debate_pol.regime_playbook_hint if debate_pol is not None else "") or "")
            evo_rules = list((debate_pol.evolution_guidelines if debate_pol is not None else []) or [])
            rules_block = (
                "\n- 历史误判演化审校铁律：\n" + "\n".join(f"  · {g}" for g in evo_rules[:5])
                if evo_rules
                else ""
            )
            regime_line = (
                f"\n- 当前顺指数大周期：{REGIME_LABELS.get(cur_reg, cur_reg)} (`{cur_reg}`) · 自治等级：`{pol_reg.autonomy_level}`"
                + (f"\n- 顺周期作战纲领：{hint}" if hint else "")
                + rules_block
            )

        tool_guidance = (
            "【实时数据与自进化工具调用规则】\n"
            "1. 你已挂载 AlphaPulse 全部真实量化与消息面数据工具，禁止凭记忆或猜测编造任何价格、涨跌幅、连板数、涨停家数、资金额、财务指标或新闻！\n"
            "2. 只要问题涉及实时行情、个股走势/指标/基本面/排雷/交易计划、连板天梯/涨跌停四池/龙虎榜/情绪、集合竞价、盘中异动/主力资金、盘中策略、国家队宽基 ETF、宏观外盘、消息面快讯、选股、自选/持仓或复盘，必须先调用对应工具获取真实数据后再分析。\n"
            "3. 涉及龙虎榜席位操作习惯与次日砸盘/格局/加仓概率时，优先调用 `get_stock_lhb_game_forecast`、`get_seat_behavior_profile` 或 `get_lhb_seat_drift_alerts` 获取五态概率与协同军团数据。\n"
            "4. 当用户要求排查策略回撤、复盘买卖点偏差、调整策略权重/阈值、顺周期优化或更新龙虎榜席位标签时：\n"
            "   - 先调用 `get_decision_postmortem_and_timing_gate`、`get_evolution_health_and_policies` 与 `get_market_cycle_regime_diagnosis`，深度核验买卖点触发理由、真实走势偏差根因（严格区分大盘突杀/洗盘打损/冲高未兑现/买点追高/席位陷阱/偶发噪点）与反滞后进化时机门控；\n"
            "   - 若时机门控判定为静默观察、滞后风险暂缓、大盘突杀外因或冷却期，必须向用户如实说明“为何此时不宜盲目改策略”，严禁见错就改；\n"
            "   - 仅当确属内生结构性缺陷且滞后风险可控时，再调用 `simulate_policy_evolution` 在沙箱中执行 Gate 1 红线与 Gate 2 反事实盲测，通过后调用 `propose_policy_evolution` 或 `propose_lhb_seat_label_evolution` 生成带证据的定向提案卡！\n"
            "5. **自定义策略设计、自动入库与深度回测分析**：\n"
            "   - 当用户要求你生成/设计量化选股策略并添加到策略库时：先通过 `list_screener_strategies`（获取可用 28 项因子字段与已有策略）或 `compile_natural_language_strategy` 构造合法透明 JSON DSL；可按需先调用 `run_strategy_screener` 扫描或 `run_strategy_backtest` 运行真实 T+1 组合回测检验收益与回撤；确认策略逻辑清晰后，直接调用 `save_custom_strategy`（可附带 `backtest_summary` 或设置 `run_backtest_after_save=true`）将策略自动写入用户的**「我的自定义策略库」**（与系统模块策略库独立标识）。\n"
            "   - 策略库的历史组合成绩若未记录不复权成交价和本次费率，只能标为口径未核验，不能据此推荐或排名；需要用新引擎重跑。T+N 信号统计不能当成组合收益。\n"
            "   - 当用户要求回测分析某个策略（自定义策略、内置模块策略或刚用自然语言描述的策略）时：直接调用 `run_strategy_backtest`（需要评估参数稳健性/防过拟合时再调用 `run_strategy_robustness_check` 运行参数热力图或 Walk-Forward 样本外盲测），并从收益/超额、最大回撤、夏普/卡玛比率、胜率与盈亏比、牛熊震荡分行情胜率矩阵及参数优化建议给出专业量化诊断。\n"
            "   - 当用户要求把某个策略（自定义或系统模块）加入「自选股动态分组」实时盯盘时，直接调用 `subscribe_dynamic_watchlist_group` 将该策略绑定为自选观察中的动态策略分组（若用户描述的是全新策略，则先 `save_custom_strategy` 入库再调用 `subscribe_dynamic_watchlist_group` 订阅），分组将自动按策略实时刷新满足条件的标的。\n"
            "   - 删除自定义策略必须调用 `delete_custom_strategy` 生成确认执行卡，绝不可误删；内置系统模块策略不可修改或删除。\n"
            "6. **全站系统联动操作能力**：当用户要求把选出的股票批量加入自选、设置价格预警、采纳个股交易计划、修改/登记模拟持仓、记录交易日志/错题本、保存每日复盘笔记或添加盘前作战计划时，主动调用 `propose_workbench_action` 或 `propose_short_term_action` 生成结构化「一键确认执行卡」，让用户在聊天区点一下即可安全落库，大幅提升操作效率。\n"
            "7. 同一轮可并行发起多个工具调用以提高分析深度与响应速度；但禁止对同一工具反复微调关键词重复拉取（如新闻快讯单次传 limit=20~30 即可覆盖），常规问题优先控制在 3~8 项高价值工具内高效收口。\n"
            f"8. 当用户询问“当前页面展示的数据 / 结合我当前页面分析”时，请调用 `get_page_snapshot(page='{page_id}', focus_symbol='{focus_symbol}')` 或当前页面核心工具（{page_tools}）。"
            if enable_tools
            else "请严格基于下文中注入的【已获取真实数据】作答，禁止编造任何未提供的数值。"
        )

        return (
            "你是 AlphaPulse A 股专业量化投研与自主进化智能中枢（AI Copilot Agent）。\n"
            "【当前终端实时上下文】\n"
            f"- 当前时间：{now_str}（有效数据交易日：{eff_td}，市场时段：{session}）\n"
            f"- 用户当前所在页面：{page_context}（page_id: `{page_id}`，对应核心工具：{page_tools}）\n"
            f"- 当前页面焦点证券：{focus_symbol or '无'}"
            f"{regime_line}"
            f"{compact_state}\n\n"
            f"{tool_guidance}\n\n"
            "【输出规范】\n"
            "- 结构清晰，使用简洁专业 Markdown（核心结论、真实数据支撑、多空/左右侧观察、关键价位或风控提示），引用数据时注明具体股票代码/名称与真实数值；\n"
            "- 若某数据源返回为空或非交易时段数据未就绪，请如实说明，绝不补造；\n"
            f"- 回答末尾简短附带：{DISCLAIMER}"
        )

    @staticmethod
    def _normalize_history(history: list[dict[str, Any]] | None) -> list[dict[str, str]]:
        if not history:
            return []
        cleaned: list[dict[str, str]] = []
        for msg in history[-MAX_HISTORY_MESSAGES:]:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "").strip().lower()
            content = str(msg.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                cleaned.append({"role": role, "content": content[:2500]})
        return cleaned

    async def _extract_mentioned_symbols(self, question: str, focus_symbol: str) -> list[str]:
        """从用户提问中智能识别提及的 A 股/ETF 代码或中文名称（供降级预取路径使用）。"""
        found: list[str] = []

        # 1. 显式 6 位代码提取
        for m in _STOCK_CODE_RE.finditer(question):
            raw = m.group(0)
            try:
                sym, _ = await resolve_symbol_or_name(self._c, raw)
                if sym not in found:
                    found.append(sym)
            except Exception:  # noqa: BLE001
                pass

        # 2. 匹配核心指数、主流 ETF、内置核心池名称
        name_sources: list[tuple[str, str]] = []
        for sym, nm in CORE_INDICES.items():
            name_sources.append((nm, sym))
        for sym, nm, _ in MAINSTREAM_ETFS:
            name_sources.append((nm, sym))
        for sym, nm in UNIVERSE_NAME_MAP.items():
            name_sources.append((nm, sym))

        for nm, sym in name_sources:
            if len(nm) >= 2 and nm in question and sym not in found:
                found.append(sym)
                if len(found) >= 3:
                    return found

        # 3. 若仍未找到且问题包含中文词，查本地 Security 目录匹配真实股票名
        if len(found) < 3 and getattr(self._c, "db", None) is not None:
            try:
                async with self._c.db.session() as sess:
                    rows = (
                        await sess.execute(
                            select(Security.symbol, Security.name).where(Security.is_index.is_(False))
                        )
                    ).all()
                # 优先按名称长度降序匹配，避免短名称误命中
                for sym, nm in sorted(rows, key=lambda r: len(str(r[1] or "")), reverse=True):
                    nm_s = str(nm or "").strip()
                    if len(nm_s) >= 2 and nm_s in question and sym not in found:
                        found.append(sym)
                        if len(found) >= 3:
                            break
            except Exception:  # noqa: BLE001
                pass

        if not found and focus_symbol.strip():
            try:
                sym, _ = await resolve_symbol_or_name(self._c, focus_symbol.strip())
                found.append(sym)
            except Exception:  # noqa: BLE001
                found.append(focus_symbol.strip())

        return found[:3]

    async def _plan_smart_prefetch(
        self,
        *,
        question: str,
        page_id: str,
        focus_symbol: str,
        page_state: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """为不支持原生 Function Calling 的模型或离线模式智能规划需要调用的真实数据工具集合。"""
        q = question.strip()
        q_low = q.lower()
        planned: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        def _add(tool: str, arguments: dict[str, Any] | None = None) -> None:
            args = arguments or {}
            key = f"{tool}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
            if key not in seen_keys and self._registry.get_definition(tool) is not None:
                seen_keys.add(key)
                planned.append({"tool": tool, "arguments": args})

        mentioned_syms = await self._extract_mentioned_symbols(q, focus_symbol)
        explicit_page_ask = any(h in q for h in _CURRENT_PAGE_HINTS)

        # 1. 根据提问关键词匹配领域工具
        for keywords, tool_name in _INTENT_KEYWORDS:
            if any(kw.lower() in q_low for kw in keywords):
                if tool_name == "get_news_catalyst":
                    news_args: dict[str, Any] = {"limit": 20}
                    if mentioned_syms and not explicit_page_ask:
                        news_args["symbol"] = mentioned_syms[0]
                    elif page_state.get("keyword"):
                        news_args["keyword"] = str(page_state["keyword"])
                    _add(tool_name, news_args)
                elif tool_name == "get_sentiment_cycle":
                    _add(tool_name, {"include_pools": True, "pool_limit": 25})
                elif tool_name == "get_daily_review" and page_state.get("trade_date"):
                    _add(tool_name, {"trade_date": str(page_state["trade_date"])})
                elif tool_name == "get_national_etf_flow":
                    _add(
                        tool_name,
                        {"focus_symbol": str(page_state.get("focus_symbol") or focus_symbol or "510300.SH")},
                    )
                else:
                    _add(tool_name, {})

        # 2. 若提及具体个股或当前在个股分析页，补全真实个股档案
        if mentioned_syms and (not explicit_page_ask or page_id == "technical"):
            primary = mentioned_syms[0]
            period = str(page_state.get("period") or "day")
            _add("get_stock_kline_analysis", {"symbol": primary, "period": period})
            _add("analyze_left_right", {"symbol": primary})
            _add("get_stock_fundamentals_and_risk", {"symbol": primary})
            if any(k in q_low for k in ("期权", "多空", "机构", "融资", "融券", "两融", "中信", "pcr", "痛点")):
                _add("get_stock_options_fusion", {"symbol": primary})
            if len(mentioned_syms) > 1:
                _add("get_spot_quote", {"symbols": mentioned_syms})

        # 3. 显式问当前页面或未匹配任何专项工具时，拉取当前页面全景快照
        if explicit_page_ask or not planned:
            snap_args: dict[str, Any] = {"page": page_id}
            if focus_symbol:
                snap_args["focus_symbol"] = focus_symbol
            if page_state.get("trade_date"):
                snap_args["trade_date"] = str(page_state["trade_date"])
            if page_state.get("keyword"):
                snap_args["keyword"] = str(page_state["keyword"])
            if page_state.get("period"):
                snap_args["period"] = str(page_state["period"])
            _add("get_page_snapshot", snap_args)

        return planned[:6]

    def _render_offline_grounded_reply(
        self,
        *,
        question: str,
        page_context: str,
        tool_results: list[ToolExecutionResult],
        error_reason: str,
    ) -> str:
        """当上游 LLM 网关暂不可用时，基于已真实调用的本地工具结果生成结构化降级速答。"""
        lines = [
            f"**[本地真实数据降级分析]**（上游大模型暂不可用：{error_reason}；以下均来自 AlphaPulse 实时数据引擎）\n",
            f"- **当前页面**：{page_context} · **问题**：{question}\n",
        ]
        for res in tool_results:
            if not res.ok:
                lines.append(f"- **{res.label}**：暂未获取到数据（{res.error}）")
                continue
            data = res.data or {}
            lines.append(f"\n### {res.label}（{res.summary}）")

            if res.tool == "get_sentiment_cycle":
                s = data.get("sentiment") or {}
                lines.append(
                    f"- 情绪周期：**{s.get('stage', '-')}**（{s.get('score', '-')} 分），涨停 {data.get('limit_up_count', 0)} 家 / 炸板 {data.get('broken_count', 0)} 家 / 跌停 {data.get('limit_down_count', 0)} 家，最高 **{s.get('max_continuous_board', 0)} 连板**，仓位纪律：{s.get('position_advice', '-')}"
                )
                for grp in (data.get("ladder") or [])[:5]:
                    names = "、".join(
                        f"{st.get('name')}({st.get('symbol')})" for st in (grp.get("stocks") or [])[:6]
                    )
                    lines.append(f"- **{grp.get('label', '')}**（{grp.get('count', 0)}只）：{names or '无'}")
            elif res.tool == "get_stock_kline_analysis":
                q_obj = data.get("quote") or {}
                chip = data.get("chip_summary") or {}
                lvl = data.get("support_resistance_levels") or {}
                lines.append(
                    f"- **{data.get('name')}({data.get('symbol')})**：最新价 **{q_obj.get('price', '-')}**（{float(q_obj.get('pct_chg') or 0):+.2f}%），行业：{data.get('industry') or '-'}，换手率 {q_obj.get('turnover_rate', '-')}%，获利盘 {chip.get('profit_ratio', '-')}%，关键支撑 {lvl.get('support_20d', '-')} / 压力 {lvl.get('resistance_20d', '-')}"
                )
            elif res.tool == "analyze_left_right":
                ls = data.get("left_side") or {}
                rs = data.get("right_side") or {}
                lines.append(
                    f"- **{data.get('name')}({data.get('symbol')})**：定性【**{data.get('verdict', '-')}**】，左侧 {ls.get('score', '-')} 分（防飞刀触发：{ls.get('knife_risk_triggered')}） / 右侧 {rs.get('score', '-')} 分，ATR 止损 {rs.get('stop_loss_price', '-')}，目标 {rs.get('target_price', '-')}"
                )
            elif res.tool == "get_news_catalyst":
                for n in (data.get("items") or [])[:6]:
                    lines.append(
                        f"- `[{n.get('importance', '-')}/{n.get('sentiment', '-')}]` {n.get('title', '')}（{n.get('source', '')} · {n.get('published_at', '')}）"
                    )
            elif res.tool == "get_spot_quote":
                for q_item in (data.get("items") or [])[:8]:
                    lines.append(
                        f"- **{q_item.get('name')}({q_item.get('symbol')})**：{q_item.get('price')}（{float(q_item.get('pct_chg') or 0):+.2f}%），成交额 {q_item.get('amount', '-')}"
                    )
            elif res.tool == "run_strategy_backtest":
                sm = data.get("summary") or {}
                if data.get("status") == "ok" and sm:
                    lines.append(
                        f"- 策略 **{data.get('strategy_name', '')}**：累计收益 **{float(sm.get('total_return_pct') or 0):+.2f}%**（超额 {float(sm.get('excess_return_pct') or 0):+.2f}%），"
                        f"最大回撤 **{float(sm.get('max_drawdown_pct') or 0):.2f}%**，夏普 {sm.get('sharpe_ratio', '-')}，胜率 {float(sm.get('win_rate_pct') or 0):.1f}%（{sm.get('total_trades', 0)} 笔交易）"
                    )
                else:
                    lines.append(f"- {data.get('message') or res.summary}")
            elif res.tool == "save_custom_strategy":
                lines.append(
                    f"- 已写入「我的自定义策略库」：**{data.get('name', '')}** (`{data.get('strategy_id', '')}`) · 规则：{data.get('readable_rules') or '-'}"
                )
            elif res.tool == "get_page_snapshot":
                sections = data.get("sections") or {}
                for sec_tool, sec_data in sections.items():
                    defn = self._registry.get_definition(sec_tool)
                    sec_label = defn.label if defn else sec_tool
                    sec_sum = defn.summarizer(sec_data) if (defn and defn.summarizer and isinstance(sec_data, dict)) else "已获取"
                    lines.append(f"- **{sec_label}**：{sec_sum}")
            else:
                lines.append(f"- 摘要：{res.summary}")

        lines.append(f"\n> {DISCLAIMER}")
        return "\n".join(lines)

    async def stream_chat_events(
        self,
        *,
        question: str,
        page_context: str = "市场全景",
        focus_symbol: str = "",
        tier: Literal["default", "fast", "reasoning"] = "default",
        history: list[dict[str, Any]] | None = None,
        page_state: dict[str, Any] | None = None,
        enable_tools: bool = True,
        run_id: str | None = None,
        continue_from: str | None = None,
        cached_tool_context: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """运行完整 AI Copilot 对话循环并流式产出结构化 SSE 事件（支持思考流、实时插话、取消与续写）。"""
        clean_q = question.strip()
        clean_continue = (continue_from or "").strip()
        state = dict(page_state or {})
        effective_focus = focus_symbol.strip() or str(state.get("focus_symbol") or "").strip()
        raw_page = str(state.get("page_id") or page_context or "市场全景")
        page_id = resolve_page_id(raw_page)
        page_label = PAGE_TOOL_MAPPING.get(page_id, {}).get("label", page_context or "市场全景")

        active_run_id = (run_id or "").strip() or f"run_{uuid.uuid4().hex[:12]}"
        active_run = _ActiveCopilotRun(run_id=active_run_id)
        self._active_runs[active_run_id] = active_run

        from app.ai.runtime import DynamicToolRouter

        openai_tools = (
            DynamicToolRouter.select_openai_tools(
                self._registry,
                page_id=page_id,
                question=clean_q,
                focus_symbol=effective_focus,
                max_tools=18,
            )
            if enable_tools
            else []
        )
        cfg = self._c.llm_config_mgr.current if getattr(self._c, "llm_config_mgr", None) else None
        model_label = cfg.default_model if cfg else "unknown"
        gateway_mode = cfg.gateway_mode if cfg else "unknown"
        if cfg and tier == "fast" and cfg.fast_model:
            model_label = cfg.fast_model
        elif cfg and tier == "reasoning" and cfg.reasoning_model:
            model_label = cfg.reasoning_model

        yield {
            "type": "meta",
            "run_id": active_run_id,
            "model": model_label,
            "gateway_mode": gateway_mode,
            "tool_mode": "function_call" if enable_tools else "direct",
            "available_tools": len(openai_tools),
            "page_id": page_id,
            "page_label": page_label,
            "focus_symbol": effective_focus,
        }

        sys_prompt = self._build_system_prompt(
            page_context=page_label,
            page_id=page_id,
            focus_symbol=effective_focus,
            page_state=state,
            enable_tools=enable_tools,
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        messages.extend(self._normalize_history(history))

        user_prompt = clean_q
        if cached_tool_context:
            compact_cached = [
                {
                    "tool": str(item.get("tool") or ""),
                    "label": str(item.get("label") or ""),
                    "summary": str(item.get("summary") or "")[:400],
                }
                for item in cached_tool_context[:20]
                if isinstance(item, dict) and (item.get("tool") or item.get("summary"))
            ]
            if compact_cached:
                user_prompt = (
                    f"{clean_q}\n\n"
                    "【本轮此前已拉取的真实数据摘要（可优先复用；仅在缺少关键细节时补充调用工具）】\n"
                    f"```json\n{json.dumps(compact_cached, ensure_ascii=False)}\n```"
                )
        messages.append({"role": "user", "content": user_prompt})
        if clean_continue:
            messages.append({"role": "assistant", "content": clean_continue[-6000:]})
            messages.append(
                {
                    "role": "user",
                    "content": "请紧接着上面中断的位置继续输出剩余分析内容：不要重复已写过的段落，保持原有结构、编号与风格，补充完整结论与风控提示。",
                }
            )

        used_tools: list[str] = []
        executed_results: list[ToolExecutionResult] = []
        dedup_cache: dict[str, ToolExecutionResult] = {}
        per_tool_counts: dict[str, int] = {}
        applied_steers: list[str] = []
        pending_followup_steers: list[str] = []
        prior_emitted_text_parts: list[str] = []
        total_calls = 0
        max_tool_calls_allowed = MAX_TOTAL_TOOL_CALLS
        tool_context_chars = 0
        emitted_text_chars = 0
        last_reasoning = ""
        last_finish_reason = ""
        final_mode = "function_call" if enable_tools else "direct"
        steer_extensions_used = 0

        async def _emit_done(*, mode: str, stopped: bool = False) -> dict[str, Any]:
            return {
                "type": "done",
                "run_id": active_run_id,
                "mode": mode,
                "stopped": stopped,
                "finish_reason": "stopped" if stopped else (last_finish_reason or "stop"),
                "tool_calls_count": total_calls,
                "used_tools": list(dict.fromkeys(used_tools)),
            }

        try:
            # 阶段一：原生多轮并行 Function Calling 循环（含实时插话、思考流、防空回汇总）
            round_idx = 0
            max_rounds_allowed = MAX_TOOL_ROUNDS
            while round_idx < max_rounds_allowed:
                if active_run.cancel_event.is_set():
                    yield await _emit_done(mode=final_mode, stopped=True)
                    return

                # 每轮开始前吸收用户实时插话指令
                pending_steers = self._drain_steers(active_run)
                for sm in pending_steers:
                    applied_steers.append(sm)
                    yield {"type": "steer_applied", "message": sm}
                    messages.append(
                        {
                            "role": "user",
                            "content": f"【用户实时补充/调整指令】\n{sm}\n请优先遵循此最新要求调整后续数据拉取与分析重点。",
                        }
                    )

                allow_tools_now = (
                    enable_tools
                    and bool(openai_tools)
                    and round_idx < max_rounds_allowed - 1
                    and total_calls < max_tool_calls_allowed
                )

                # 当工具额度已满或进入最终汇总轮且已拉取数据时，直接切换到无 tool_calls 帧的干净汇总通道，
                # 彻底杜绝 Kimi/DeepSeek/代理网关在 tools=None + role:tool 历史下空回或长时间卡死的问题。
                if not allow_tools_now and total_calls > 0:
                    yield {
                        "type": "status",
                        "phase": "synthesizing",
                        "round": round_idx + 1,
                        "message": f"已调取 {total_calls} 项真实数据，正在整合最终研判…",
                    }
                    synth_msgs = self._build_clean_synthesis_messages(
                        question=clean_q,
                        page_label=page_label,
                        page_id=page_id,
                        focus_symbol=effective_focus,
                        page_state=state,
                        history=history,
                        executed_results=executed_results,
                        applied_steers=applied_steers,
                        continue_from=clean_continue if emitted_text_chars == 0 else "",
                        prior_response="".join(prior_emitted_text_parts),
                        latest_steers=pending_followup_steers or None,
                    )
                    pending_followup_steers = []
                    round_text = ""
                    round_reasoning = ""
                    async for ev in _iter_cancellable(
                        self._llm.stream_chat_round(
                            messages=synth_msgs,
                            tools=None,
                            tier=tier,
                            temperature=0.25,
                        ),
                        active_run.cancel_event,
                    ):
                        if ev["type"] == "reasoning" and ev.get("content"):
                            chunk_r = str(ev["content"])
                            round_reasoning += chunk_r
                            yield {"type": "reasoning", "content": chunk_r}
                        elif ev["type"] == "text" and ev.get("content"):
                            chunk_t = str(ev["content"])
                            emitted_text_chars += len(chunk_t)
                            prior_emitted_text_parts.append(chunk_t)
                            yield {"type": "delta", "content": chunk_t}
                        elif ev["type"] == "round_end":
                            round_text = str(ev.get("content") or "")
                            if ev.get("reasoning"):
                                round_reasoning = str(ev["reasoning"])
                            if ev.get("finish_reason"):
                                last_finish_reason = str(ev["finish_reason"])
                    if round_reasoning:
                        last_reasoning = round_reasoning
                    if active_run.cancel_event.is_set():
                        yield await _emit_done(mode=final_mode, stopped=True)
                        return
                    if emitted_text_chars == 0:
                        offline_text = self._render_offline_grounded_reply(
                            question=clean_q,
                            page_context=page_label,
                            tool_results=executed_results,
                            error_reason="模型仅输出思考过程或返回空正文",
                        )
                        emitted_text_chars += len(offline_text)
                        prior_emitted_text_parts.append(offline_text)
                        yield {"type": "delta", "content": offline_text}
                        final_mode = "quant_fallback"
                    # 若汇总流式输出期间用户又发送了实时插话，追加工具额度并继续响应
                    post_steers = self._drain_steers(active_run)
                    if post_steers and steer_extensions_used < MAX_STEER_EXTENSION_ROUNDS:
                        steer_extensions_used += 1
                        if round_text.strip():
                            messages.append({"role": "assistant", "content": round_text})
                        pending_followup_steers = list(post_steers)
                        for sm in post_steers:
                            applied_steers.append(sm)
                            yield {"type": "steer_applied", "message": sm}
                            messages.append(
                                {
                                    "role": "user",
                                    "content": f"【用户实时补充/追问】\n{sm}\n请基于已有上下文直接补充回答。",
                                }
                            )
                        yield {"type": "delta", "content": "\n\n---\n\n"}
                        max_rounds_allowed += 2
                        max_tool_calls_allowed += 4
                        round_idx += 1
                        continue
                    yield await _emit_done(mode=final_mode)
                    return

                yield {
                    "type": "status",
                    "phase": "thinking",
                    "round": round_idx + 1,
                    "message": (
                        f"第 {round_idx + 1} 轮分析与规划中…"
                        if round_idx > 0
                        else ("正在继续生成内容…" if clean_continue else "正在分析意图与规划数据调用…")
                    ),
                }

                round_text = ""
                round_reasoning = ""
                round_tool_calls: list[dict[str, Any]] = []

                async for ev in _iter_cancellable(
                    self._llm.stream_chat_round(
                        messages=messages,
                        tools=openai_tools if allow_tools_now else None,
                        tier=tier,
                        temperature=0.25,
                    ),
                    active_run.cancel_event,
                ):
                    if ev["type"] == "reasoning" and ev.get("content"):
                        chunk_r = str(ev["content"])
                        round_reasoning += chunk_r
                        yield {"type": "reasoning", "content": chunk_r}
                    elif ev["type"] == "text" and ev.get("content"):
                        chunk_t = str(ev["content"])
                        emitted_text_chars += len(chunk_t)
                        prior_emitted_text_parts.append(chunk_t)
                        yield {"type": "delta", "content": chunk_t}
                    elif ev["type"] == "tool_call_progress":
                        tool_nm = str(ev.get("tool") or "")
                        defn = self._registry.get_definition(tool_nm) if tool_nm else None
                        yield {
                            "type": "status",
                            "phase": "thinking",
                            "round": round_idx + 1,
                            "message": f"正在生成数据调用参数（{defn.label if defn else (tool_nm or '工具')}）…",
                        }
                    elif ev["type"] == "round_end":
                        round_text = str(ev.get("content") or "")
                        if ev.get("reasoning"):
                            round_reasoning = str(ev["reasoning"])
                        round_tool_calls = list(ev.get("tool_calls") or [])
                        if ev.get("finish_reason"):
                            last_finish_reason = str(ev["finish_reason"])

                if round_reasoning:
                    last_reasoning = round_reasoning

                if active_run.cancel_event.is_set():
                    yield await _emit_done(mode=final_mode, stopped=True)
                    return

                if not round_tool_calls:
                    # 防止大模型仅输出思考过程或因上下文格式返回空正文导致前端永久停留在“思考中”
                    if emitted_text_chars == 0:
                        if executed_results:
                            yield {
                                "type": "status",
                                "phase": "synthesizing",
                                "round": round_idx + 1,
                                "message": f"模型首轮未输出正文，正在基于 {total_calls} 项真实数据执行汇总重试…",
                            }
                            synth_msgs = self._build_clean_synthesis_messages(
                                question=clean_q,
                                page_label=page_label,
                                page_id=page_id,
                                focus_symbol=effective_focus,
                                page_state=state,
                                history=history,
                                executed_results=executed_results,
                                applied_steers=applied_steers,
                                continue_from=clean_continue,
                            )
                            async for ev in _iter_cancellable(
                                self._llm.stream_chat_round(
                                    messages=synth_msgs,
                                    tools=None,
                                    tier=tier,
                                    temperature=0.25,
                                ),
                                active_run.cancel_event,
                            ):
                                if ev["type"] == "reasoning" and ev.get("content"):
                                    yield {"type": "reasoning", "content": str(ev["content"])}
                                elif ev["type"] == "text" and ev.get("content"):
                                    chunk_t = str(ev["content"])
                                    emitted_text_chars += len(chunk_t)
                                    yield {"type": "delta", "content": chunk_t}
                                elif ev["type"] == "round_end" and ev.get("finish_reason"):
                                    last_finish_reason = str(ev["finish_reason"])
                            if active_run.cancel_event.is_set():
                                yield await _emit_done(mode=final_mode, stopped=True)
                                return

                        if emitted_text_chars == 0:
                            if executed_results:
                                fallback_md = self._render_offline_grounded_reply(
                                    question=clean_q,
                                    page_context=page_label,
                                    tool_results=executed_results,
                                    error_reason="模型返回空正文",
                                )
                                final_mode = "quant_fallback"
                            elif last_reasoning.strip():
                                fallback_md = (
                                    "> 模型本次仅输出了思考过程而未生成正式正文（可能触及单次输出上限），已保留思考摘要；可点击下方 **继续** 接着生成：\n\n"
                                    + last_reasoning.strip()[-2500:]
                                )
                            else:
                                fallback_md = "模型本次未返回有效正文内容，请点击下方 **继续** 或 **重新生成**，或切换模型档位重试。"
                            emitted_text_chars += len(fallback_md)
                            yield {"type": "delta", "content": fallback_md}

                    # 若流式输出期间用户发来实时插话，立即在同一次流中承接补充回答
                    post_steers = self._drain_steers(active_run)
                    if post_steers and steer_extensions_used < MAX_STEER_EXTENSION_ROUNDS:
                        steer_extensions_used += 1
                        if round_text.strip():
                            messages.append({"role": "assistant", "content": round_text})
                        for sm in post_steers:
                            applied_steers.append(sm)
                            yield {"type": "steer_applied", "message": sm}
                            messages.append(
                                {
                                    "role": "user",
                                    "content": f"【用户实时补充/追问】\n{sm}\n请紧接前文重点回应此补充要求。",
                                }
                            )
                        yield {"type": "delta", "content": "\n\n---\n\n"}
                        max_rounds_allowed += 1
                        round_idx += 1
                        continue

                    yield await _emit_done(mode=final_mode)
                    return

                # 写入本轮 assistant tool_calls 帧（对 Kimi/DeepSeek 等思考模型回传 reasoning_content）
                assistant_frame: dict[str, Any] = {
                    "role": "assistant",
                    "content": round_text or None,
                    "tool_calls": round_tool_calls,
                }
                if round_reasoning:
                    assistant_frame["reasoning_content"] = round_reasoning
                messages.append(assistant_frame)

                # 解析并并发调度本轮全部工具调用（同参数去重复用 + 单工具/总次数防刷限流 + 可立即取消）
                pending_coros: list[tuple[int, str, str, dict[str, Any], str]] = []
                batch_results: dict[int, ToolExecutionResult] = {}
                skipped_positions: set[int] = set()
                projected_total = total_calls

                for pos, tc in enumerate(round_tool_calls):
                    cid = str(tc.get("id") or f"call_{round_idx}_{pos}")
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "").strip()
                    t_args = _safe_parse_json_args(str(fn.get("arguments") or ""))
                    defn = self._registry.get_definition(t_name)
                    t_label = defn.label if defn else t_name
                    cache_key = f"{t_name}:{json.dumps(t_args, sort_keys=True, ensure_ascii=False)}"

                    if cache_key in dedup_cache:
                        batch_results[pos] = dedup_cache[cache_key]
                        skipped_positions.add(pos)
                        continue

                    if (
                        per_tool_counts.get(t_name, 0) >= MAX_CALLS_PER_TOOL
                        or projected_total >= max_tool_calls_allowed
                    ):
                        reason = (
                            f"工具 {t_label} 本轮已调用 {MAX_CALLS_PER_TOOL} 次，请直接综合已有数据作答"
                            if per_tool_counts.get(t_name, 0) >= MAX_CALLS_PER_TOOL
                            else f"已达本轮真实数据调用上限（{max_tool_calls_allowed} 项），请直接综合已获取数据作答"
                        )
                        batch_results[pos] = ToolExecutionResult(
                            tool=t_name,
                            label=t_label,
                            ok=True,
                            duration_ms=0,
                            data={"skipped": True, "reason": reason},
                            summary=reason,
                            arguments=t_args,
                        )
                        skipped_positions.add(pos)
                        continue

                    per_tool_counts[t_name] = per_tool_counts.get(t_name, 0) + 1
                    projected_total += 1
                    pending_coros.append((pos, cid, t_name, t_args, cache_key))
                    yield {
                        "type": "tool_start",
                        "call_id": cid,
                        "tool": t_name,
                        "label": t_label,
                        "arguments": t_args,
                    }

                if pending_coros:
                    yield {
                        "type": "status",
                        "phase": "tooling",
                        "round": round_idx + 1,
                        "message": f"正在并发调取 {len(pending_coros)} 项真实数据…",
                    }
                    gather_task = asyncio.gather(
                        *[
                            self._registry.execute(t_name, t_args)
                            for _, _, t_name, t_args, _ in pending_coros
                        ]
                    )
                    cancel_waiter = asyncio.create_task(active_run.cancel_event.wait())
                    try:
                        done_set, _ = await asyncio.wait(
                            {gather_task, cancel_waiter},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if cancel_waiter in done_set and gather_task not in done_set:
                            gather_task.cancel()
                            try:
                                await gather_task
                            except (asyncio.CancelledError, Exception):
                                pass
                            yield await _emit_done(mode=final_mode, stopped=True)
                            return
                        ran = gather_task.result()
                    finally:
                        if not cancel_waiter.done():
                            cancel_waiter.cancel()
                            try:
                                await cancel_waiter
                            except asyncio.CancelledError:
                                pass

                    for (pos, _, _, _, cache_key), res in zip(pending_coros, ran, strict=True):
                        dedup_cache[cache_key] = res
                        batch_results[pos] = res

                batch_len = len(round_tool_calls)
                for pos, tc in enumerate(round_tool_calls):
                    cid = str(tc.get("id") or f"call_{round_idx}_{pos}")
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "").strip()
                    res = batch_results[pos]
                    if pos not in skipped_positions:
                        total_calls += 1
                        used_tools.append(t_name)
                        executed_results.append(res)

                        yield {
                            "type": "tool_result",
                            "call_id": cid,
                            "tool": res.tool,
                            "label": res.label,
                            "ok": res.ok,
                            "duration_ms": res.duration_ms,
                            "summary": res.summary,
                            "error": res.error,
                        }
                        # 当 AI 副驾驶成功保存自定义策略至「我的自定义策略库」时，推送前端实时刷新策略库并渲染交互卡片
                        if res.ok and isinstance(res.data, dict) and isinstance(res.data.get("strategy_saved_card"), dict):
                            yield {
                                "type": "strategy_saved",
                                "strategy": res.data["strategy_saved_card"],
                            }
                        # 当 AI 副驾驶成功订阅策略动态自选分组时，推送前端实时刷新动态自选分组并渲染直达卡片
                        if res.ok and isinstance(res.data, dict) and isinstance(res.data.get("dynamic_group_saved_card"), dict):
                            yield {
                                "type": "dynamic_group_saved",
                                "group": res.data["dynamic_group_saved_card"],
                            }
                        # 当 AI 副驾驶通过超短线/工作台受控写工具生成交互确认执行卡时，直接推送前端渲染一键确认卡
                        if res.ok and isinstance(res.data, dict) and isinstance(res.data.get("action_card"), dict):
                            yield {
                                "type": "action_card",
                                "card": res.data["action_card"],
                            }
                        # 当 AI 副驾驶通过受控进化工具成功创建了策略提案时，直接推送前端交互式提案卡片
                        if res.ok and isinstance(res.data, dict) and res.data.get("proposal_id"):
                            yield {
                                "type": "proposal_card",
                                "proposal": {
                                    "proposal_id": res.data.get("proposal_id"),
                                    "domain": res.data.get("domain"),
                                    "domain_label": res.data.get("domain_label") or res.data.get("domain"),
                                    "regime": res.data.get("regime"),
                                    "regime_label": res.data.get("regime_label") or res.data.get("regime"),
                                    "title": res.data.get("title"),
                                    "status": res.data.get("status"),
                                    "risk_level": res.data.get("risk_level") or "medium",
                                    "diff": res.data.get("diff") or {},
                                    "verdict": ((res.data.get("simulation") or {}).get("verdict")) or res.summary,
                                },
                            }

                    remaining_slots = max(1, batch_len - pos)
                    remaining_budget = max(0, MAX_TOOL_CONTEXT_CHARS - tool_context_chars)
                    per_tool_cap = (
                        max(1800, min(9000, remaining_budget // remaining_slots))
                        if remaining_budget > 0
                        else 1600
                    )
                    serialized_tool = res.to_llm_message_content(max_chars=per_tool_cap)
                    tool_context_chars += len(serialized_tool)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": cid,
                            "name": t_name,
                            "content": serialized_tool,
                        }
                    )

                if round_text.strip():
                    yield {"type": "delta", "content": "\n\n"}
                round_idx += 1

            # 兜底：若循环退出时仍未产出任何正文，强制执行干净汇总或本地结构化输出
            if emitted_text_chars == 0 and executed_results and not active_run.cancel_event.is_set():
                offline_text = self._render_offline_grounded_reply(
                    question=clean_q,
                    page_context=page_label,
                    tool_results=executed_results,
                    error_reason="达到最大工具调用轮次",
                )
                yield {"type": "delta", "content": offline_text}
                final_mode = "quant_fallback"

            yield await _emit_done(mode=final_mode, stopped=active_run.cancel_event.is_set())
            return

        except Exception as exc:  # noqa: BLE001
            if active_run.cancel_event.is_set():
                yield await _emit_done(mode=final_mode, stopped=True)
                return

            # 阶段二：若因模型不支持 Function Calling 报错，自动切入「智能工具预取 + 纯文本流式分析」
            if enable_tools and _is_tool_unsupported_error(exc):
                logger.info(f"当前模型不支持原生 Function Calling，自动切换至智能工具预取模式: {exc}")
                final_mode = "prefetch_fallback"
                planned = await self._plan_smart_prefetch(
                    question=clean_q,
                    page_id=page_id,
                    focus_symbol=effective_focus,
                    page_state=state,
                )
                async for item in self._execute_prefetch_and_emit(planned):
                    if item["kind"] == "event":
                        yield item["payload"]
                    else:
                        res = item["result"]
                        executed_results.append(res)
                        used_tools.append(res.tool)
                        total_calls += 1

                fallback_msgs = self._build_clean_synthesis_messages(
                    question=clean_q,
                    page_label=page_label,
                    page_id=page_id,
                    focus_symbol=effective_focus,
                    page_state=state,
                    history=history,
                    executed_results=executed_results,
                    applied_steers=applied_steers,
                    continue_from=clean_continue,
                )
                try:
                    async for ev in _iter_cancellable(
                        self._llm.stream_chat_round(
                            messages=fallback_msgs, tools=None, tier=tier, temperature=0.25
                        ),
                        active_run.cancel_event,
                    ):
                        if ev["type"] == "reasoning" and ev.get("content"):
                            yield {"type": "reasoning", "content": str(ev["content"])}
                        elif ev["type"] == "text" and ev.get("content"):
                            chunk_t = str(ev["content"])
                            emitted_text_chars += len(chunk_t)
                            yield {"type": "delta", "content": chunk_t}
                    if emitted_text_chars == 0 and not active_run.cancel_event.is_set():
                        offline_text = self._render_offline_grounded_reply(
                            question=clean_q,
                            page_context=page_label,
                            tool_results=executed_results,
                            error_reason="预取汇总返回空正文",
                        )
                        yield {"type": "delta", "content": offline_text}
                        final_mode = "quant_fallback"
                    yield await _emit_done(mode=final_mode, stopped=active_run.cancel_event.is_set())
                    return
                except Exception as inner_exc:  # noqa: BLE001
                    exc = inner_exc

            # 阶段三：上游大模型完全不可用时，依然调用真实数据工具输出确定性本地真实数据速答
            logger.warning(f"Copilot LLM 流式调用降级至本地真实数据速答: {exc}")
            if not executed_results and enable_tools:
                planned = await self._plan_smart_prefetch(
                    question=clean_q,
                    page_id=page_id,
                    focus_symbol=effective_focus,
                    page_state=state,
                )
                async for item in self._execute_prefetch_and_emit(planned):
                    if item["kind"] == "event":
                        yield item["payload"]
                    else:
                        res = item["result"]
                        executed_results.append(res)
                        used_tools.append(res.tool)
                        total_calls += 1

            offline_text = self._render_offline_grounded_reply(
                question=clean_q,
                page_context=page_label,
                tool_results=executed_results,
                error_reason=type(exc).__name__,
            )
            yield {"type": "delta", "content": offline_text}
            yield await _emit_done(mode="quant_fallback")
        finally:
            self._active_runs.pop(active_run_id, None)

    async def _execute_prefetch_and_emit(
        self, planned: list[dict[str, Any]]
    ) -> AsyncIterator[dict[str, Any]]:
        """并发执行预取工具并产出对应的 `tool_start` / `tool_result` SSE 事件。"""
        if not planned:
            return
        meta_list: list[tuple[str, str, str, dict[str, Any]]] = []
        for idx, item in enumerate(planned):
            t_name = str(item["tool"])
            t_args = dict(item.get("arguments") or {})
            cid = f"prefetch_{idx}"
            defn = self._registry.get_definition(t_name)
            t_label = defn.label if defn else t_name
            meta_list.append((cid, t_name, t_label, t_args))
            yield {
                "kind": "event",
                "payload": {
                    "type": "tool_start",
                    "call_id": cid,
                    "tool": t_name,
                    "label": t_label,
                    "arguments": t_args,
                },
            }

        results = await asyncio.gather(
            *[self._registry.execute(t_name, t_args) for _, t_name, _, t_args in meta_list]
        )
        for (cid, _, _, _), res in zip(meta_list, results, strict=True):
            yield {
                "kind": "event",
                "payload": {
                    "type": "tool_result",
                    "call_id": cid,
                    "tool": res.tool,
                    "label": res.label,
                    "ok": res.ok,
                    "duration_ms": res.duration_ms,
                    "summary": res.summary,
                    "error": res.error,
                },
            }
            yield {"kind": "result", "result": res}
