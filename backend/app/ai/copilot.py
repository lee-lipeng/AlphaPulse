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
from collections.abc import AsyncIterator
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
MAX_HISTORY_MESSAGES = 12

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
    (("选股", "筛选", "策略库", "因子"), "list_screener_strategies"),
    (("自选", "监控池", "预警线"), "get_watchlist"),
    (("持仓", "仓位", "浮盈", "止盈", "集中度", "账户"), "get_portfolio_overview"),
    (("复盘", "日志", "错题", "观察池"), "get_daily_review"),
    (("研报", "辩论", "多角色"), "get_archived_research_reports"),
    (("大盘", "指数", "全景", "黄白线", "中位数", "涨跌分布", "拥挤度"), "get_market_overview"),
    (("顶底", "共振灯", "温度计", "五维周期", "黄金坑", "极度过热"), "get_market_cycle_resonance"),
    (("买前体检", "买前检查", "能买吗", "风控体检", "反冲动"), "run_pre_trade_checklist"),
    (("净值", "mae", "MAE", "mfe", "MFE", "买卖流水", "行为诊断", "过山车"), "get_portfolio_performance_analytics"),
    (("组合回测", "回测实验室", "夏普", "卡玛", "牛熊胜率"), "run_strategy_backtest"),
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
            "5. 同一轮可并行发起多个工具调用以提高分析深度与响应速度。\n"
            f"6. 当用户询问“当前页面展示的数据 / 结合我当前页面分析”时，请调用 `get_page_snapshot(page='{page_id}', focus_symbol='{focus_symbol}')` 或当前页面核心工具（{page_tools}）。"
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
    ) -> AsyncIterator[dict[str, Any]]:
        """运行完整 AI Copilot 对话循环并流式产出结构化 SSE 事件。"""
        clean_q = question.strip()
        state = dict(page_state or {})
        effective_focus = focus_symbol.strip() or str(state.get("focus_symbol") or "").strip()
        raw_page = str(state.get("page_id") or page_context or "市场全景")
        page_id = resolve_page_id(raw_page)
        page_label = PAGE_TOOL_MAPPING.get(page_id, {}).get("label", page_context or "市场全景")

        from app.ai.runtime import DynamicToolRouter

        openai_tools = (
            DynamicToolRouter.select_openai_tools(
                self._registry,
                page_id=page_id,
                question=clean_q,
                focus_symbol=effective_focus,
                max_tools=15,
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
        messages.append({"role": "user", "content": clean_q})

        used_tools: list[str] = []
        executed_results: list[ToolExecutionResult] = []
        dedup_cache: dict[str, ToolExecutionResult] = {}
        total_calls = 0
        final_mode = "function_call" if enable_tools else "direct"

        # 阶段一：尝试原生多轮并行 Function Calling 循环
        try:
            for round_idx in range(MAX_TOOL_ROUNDS):
                allow_tools_now = (
                    enable_tools
                    and bool(openai_tools)
                    and round_idx < MAX_TOOL_ROUNDS - 1
                    and total_calls < MAX_TOTAL_TOOL_CALLS
                )
                round_text = ""
                round_tool_calls: list[dict[str, Any]] = []

                async for ev in self._llm.stream_chat_round(
                    messages=messages,
                    tools=openai_tools if allow_tools_now else None,
                    tier=tier,
                    temperature=0.25,
                ):
                    if ev["type"] == "text" and ev.get("content"):
                        yield {"type": "delta", "content": ev["content"]}
                    elif ev["type"] == "round_end":
                        round_text = str(ev.get("content") or "")
                        round_tool_calls = list(ev.get("tool_calls") or [])

                if not round_tool_calls:
                    yield {
                        "type": "done",
                        "mode": final_mode,
                        "tool_calls_count": total_calls,
                        "used_tools": list(dict.fromkeys(used_tools)),
                    }
                    return

                # 写入本轮 assistant tool_calls 帧
                messages.append(
                    {
                        "role": "assistant",
                        "content": round_text or None,
                        "tool_calls": round_tool_calls,
                    }
                )

                # 解析并并发调度本轮全部工具调用（同参数去重复用）
                pending_coros: list[tuple[int, str, str, dict[str, Any], str]] = []
                batch_results: dict[int, ToolExecutionResult] = {}

                for pos, tc in enumerate(round_tool_calls):
                    cid = str(tc.get("id") or f"call_{round_idx}_{pos}")
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "").strip()
                    t_args = _safe_parse_json_args(str(fn.get("arguments") or ""))
                    defn = self._registry.get_definition(t_name)
                    t_label = defn.label if defn else t_name
                    cache_key = f"{t_name}:{json.dumps(t_args, sort_keys=True, ensure_ascii=False)}"

                    yield {
                        "type": "tool_start",
                        "call_id": cid,
                        "tool": t_name,
                        "label": t_label,
                        "arguments": t_args,
                    }

                    if cache_key in dedup_cache:
                        batch_results[pos] = dedup_cache[cache_key]
                    else:
                        pending_coros.append((pos, cid, t_name, t_args, cache_key))

                if pending_coros:
                    ran = await asyncio.gather(
                        *[
                            self._registry.execute(t_name, t_args)
                            for _, _, t_name, t_args, _ in pending_coros
                        ]
                    )
                    for (pos, _, _, _, cache_key), res in zip(pending_coros, ran, strict=True):
                        dedup_cache[cache_key] = res
                        batch_results[pos] = res

                for pos, tc in enumerate(round_tool_calls):
                    cid = str(tc.get("id") or f"call_{round_idx}_{pos}")
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "").strip()
                    res = batch_results[pos]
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
                    # 当 AI 副驾驶通过超短线受控写工具生成交互确认执行卡时，直接推送前端渲染一键确认卡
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
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": cid,
                            "name": t_name,
                            "content": res.to_llm_message_content(max_chars=12000),
                        }
                    )

                if round_text.strip():
                    yield {"type": "delta", "content": "\n\n"}

            # 达到最大轮次仍未收敛时的安全结束
            yield {
                "type": "done",
                "mode": final_mode,
                "tool_calls_count": total_calls,
                "used_tools": list(dict.fromkeys(used_tools)),
            }
            return

        except Exception as exc:  # noqa: BLE001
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

                grounded_bundle = {
                    res.tool: json.loads(res.to_llm_message_content(max_chars=9000))
                    for res in executed_results
                }
                fallback_sys = self._build_system_prompt(
                    page_context=page_label,
                    page_id=page_id,
                    focus_symbol=effective_focus,
                    page_state=state,
                    enable_tools=False,
                )
                fallback_msgs: list[dict[str, Any]] = [{"role": "system", "content": fallback_sys}]
                fallback_msgs.extend(self._normalize_history(history))
                fallback_msgs.append(
                    {
                        "role": "user",
                        "content": (
                            f"【已自动拉取的 AlphaPulse 实时数据】\n```json\n"
                            f"{json.dumps(grounded_bundle, ensure_ascii=False)}\n```\n\n"
                            f"【用户提问】\n{clean_q}"
                        ),
                    }
                )
                try:
                    async for ev in self._llm.stream_chat_round(
                        messages=fallback_msgs, tools=None, tier=tier, temperature=0.25
                    ):
                        if ev["type"] == "text" and ev.get("content"):
                            yield {"type": "delta", "content": ev["content"]}
                    yield {
                        "type": "done",
                        "mode": final_mode,
                        "tool_calls_count": total_calls,
                        "used_tools": list(dict.fromkeys(used_tools)),
                    }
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
            yield {
                "type": "done",
                "mode": "quant_fallback",
                "tool_calls_count": total_calls,
                "used_tools": list(dict.fromkeys(used_tools)),
            }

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
