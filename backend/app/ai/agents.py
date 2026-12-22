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

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from loguru import logger
from sqlalchemy import desc, or_, select

from app.ai.base_agent import BaseAnalystAgent
from app.ai.gateway import LLMGatewayService
from app.core.calendar import CN_TZ, trading_calendar
from app.core.plugin_manager import PluginCategory, PluginManager
from app.core.symbol import normalize_symbol
from app.engines.etf_national import NationalEtfEngine
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.screener import DSL_FIELD_CATALOG, ScreenerEngine
from app.engines.short_term import ShortTermEngine
from app.engines.trend_sides import TrendAndSidesEngine
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import AiResearchReport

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


class MultiAgentResearchService:
    """多角色投研、多空辩论、自然语言选股与全局 Copilot 统一编排服务。"""

    def __init__(
        self,
        llm_gateway: LLMGatewayService,
        short_term: ShortTermEngine,
        trend_sides: TrendAndSidesEngine,
        national_etf: NationalEtfEngine,
        news_engine: NewsCatalystEngine,
        screener: ScreenerEngine,
        db: DatabaseManager | None = None,
        router: DataRouter | None = None,
        options_engine: Any | None = None,
        plugin_manager: PluginManager | None = None,
        lake: MarketDataLake | None = None,
        fundamentals_fetcher: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        memory_service: Any | None = None,
        global_macro_engine: Any | None = None,
    ) -> None:
        self._llm = llm_gateway
        self._short_term = short_term
        self._trend_sides = trend_sides
        self._national_etf = national_etf
        self._news = news_engine
        self._screener = screener
        self._db = db
        self._router = router
        self._options = options_engine
        self._plugins = plugin_manager
        self._lake = lake
        self._fundamentals_fetcher = fundamentals_fetcher
        self._memory = memory_service
        self._global_macro = global_macro_engine

    # =========================================================================
    # 1. 多智能体 7 节点多空辩论研判流（SSE）
    # =========================================================================
    async def stream_multi_agent_debate(
        self,
        raw_symbol: str,
        tier: Literal["default", "fast", "reasoning"] = "default",
        use_llm: bool = True,
    ) -> AsyncIterator[dict[str, Any]]:
        """按 DAG 顺序流式输出四维专家报告、多空辩论与首席策略官终审结论。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard

        yield {
            "type": "stage",
            "stage": "gathering",
            "message": f"正在聚合 {symbol} 的量价、左右侧结构、大盘情绪、宽基资金与消息面事实底座...",
        }

        dossier = await self._build_grounded_dossier(symbol)

        # 发现并挂载已启用的自定义 AI 分析师插件（PluginCategory.AGENT）
        ext_agents: list[BaseAnalystAgent] = []
        if self._plugins is not None:
            for desc in self._plugins.list_by_category(PluginCategory.AGENT, enabled_only=True):
                if isinstance(desc.instance, BaseAnalystAgent):
                    ext_agents.append(desc.instance)

        yield {
            "type": "dossier",
            "symbol": symbol,
            "name": dossier["name"],
            "price": dossier["price"],
            "pct_chg": dossier["pct_chg"],
            "left_score": dossier["left_right"]["left_side"]["score"],
            "right_score": dossier["left_right"]["right_side"]["score"],
            "sentiment_stage": dossier["sentiment"]["stage"],
            "sentiment_score": dossier["sentiment"]["score"],
            "total_nodes": 7 + len(ext_agents),
            "plugin_agents": [
                {"role_id": a.agent_id, "role_name": a.name} for a in ext_agents
            ],
        }

        # 定义 4 位内置领域专家角色
        specialists = [
            ("technical_analyst", "技术与左右侧分析师", "评估均线趋势、左右侧评分、防飞刀风险与 ATR 关键支撑压力"),
            ("capital_analyst", "资金与流动性分析师", "评估核心池主力流向、宽基 ETF 资金态度与市场整体量能"),
            ("sentiment_analyst", "情绪周期与主线分析师", "评估当前 0–100 情绪阶段、连板空间与所处题材主线地位"),
            ("news_analyst", "消息面与催化剂分析师", "评估近期关联电报、题材催化级别（S/A/B/C）与舆情多空倾向"),
        ]

        analyst_total = len(specialists) + len(ext_agents)
        yield {
            "type": "stage",
            "stage": "analysts",
            "message": f"{analyst_total} 位领域分析师（含 {len(ext_agents)} 位插件专家）正在并发拆解确定性数据...",
        }

        analyst_reports: dict[str, str] = {}
        async def _run_one(
            role_id: str, role_name: str, mandate: str
        ) -> tuple[str, str, str, str, bool]:
            fallback_text = self._deterministic_specialist_report(role_id, dossier)
            if not use_llm:
                return role_id, role_name, fallback_text, "quant", False
            text, used_mode = await self._call_llm_with_fallback(
                system_prompt=(
                    f"你是 AlphaPulse 投研团队的【{role_name}】，职责：{mandate}。\n"
                    "要求：严格只使用给定 JSON 数据，禁止编造任何价格或指标；用 3-4 条简洁中文要点输出，控制在 180 字以内。"
                ),
                user_content=json.dumps(self._slice_dossier_for_role(role_id, dossier), ensure_ascii=False),
                fallback=fallback_text,
                tier="fast" if tier == "default" else tier,
            )
            return role_id, role_name, text, used_mode, False

        async def _run_plugin_agent(
            agent: BaseAnalystAgent,
        ) -> tuple[str, str, str, str, bool]:
            try:
                fallback_text = agent.deterministic_report(dossier)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"AI 分析师插件确定性回退异常 [{agent.agent_id}]: {exc}")
                fallback_text = f"- 插件 [{agent.name}] 执行异常：{exc}"
            if not use_llm:
                return agent.agent_id, agent.name, fallback_text, "quant", True
            try:
                sliced = agent.slice_dossier(dossier)
                sys_p = agent.build_system_prompt(dossier)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"AI 分析师插件切片异常 [{agent.agent_id}]: {exc}")
                return agent.agent_id, agent.name, fallback_text, "quant_fallback", True
            text, used_mode = await self._call_llm_with_fallback(
                system_prompt=sys_p,
                user_content=json.dumps(sliced, ensure_ascii=False),
                fallback=fallback_text,
                tier="fast" if tier == "default" else tier,
            )
            return agent.agent_id, agent.name, text, used_mode, True

        tasks = [
            *[_run_one(rid, rname, m) for rid, rname, m in specialists],
            *[_run_plugin_agent(ag) for ag in ext_agents],
        ]
        for coro in asyncio.as_completed(tasks):
            role_id, role_name, content, used_mode, is_plugin = await coro
            analyst_reports[role_id] = content
            yield {
                "type": "agent_report",
                "phase": "analyst",
                "role_id": role_id,
                "role_name": role_name,
                "mode": used_mode,
                "plugin": is_plugin,
                "content": content,
            }

        # 第二阶段：多头研究员 (Bull) vs 空头风控辩手 (Bear) 并发对抗辩论
        yield {"type": "stage", "stage": "debate", "message": "多头研究员与空头风控辩手正在展开观点交锋..."}

        debate_brief = {
            "symbol": dossier["symbol"],
            "name": dossier["name"],
            "price": dossier["price"],
            "pct_chg": dossier["pct_chg"],
            "verdict": dossier["left_right"]["verdict"],
            "fundamentals": dossier.get("fundamentals"),
            "risk_radar": dossier.get("risk_radar"),
            "reflective_memory": dossier.get("reflective_memory"),
            "analyst_reports": analyst_reports,
        }
        bull_fallback = self._deterministic_debate_report("bull", dossier)
        bear_fallback = self._deterministic_debate_report("bear", dossier)

        async def _run_debater(side: str, title: str, instruction: str, fb: str) -> tuple[str, str, str, str]:
            if not use_llm:
                return side, title, fb, "quant"
            txt, mode = await self._call_llm_with_fallback(
                system_prompt=(
                    f"你是 AlphaPulse 投研辩论席的【{title}】。\n"
                    f"任务：{instruction}\n"
                    "严禁编造数据，用 3 条极具说服力的结构化论点作答（总计 180 字以内）。"
                ),
                user_content=json.dumps(debate_brief, ensure_ascii=False),
                fallback=fb,
                tier=tier,
            )
            return side, title, txt, mode

        bull_res, bear_res = await asyncio.gather(
            _run_debater(
                "bull_advocate",
                "多头研究员 (Bull)",
                "立足技术动能、资金承接、赔率优势与潜在催化，提炼最核心的看多逻辑与上行空间依据。",
                bull_fallback,
            ),
            _run_debater(
                "bear_advocate",
                "空头风控辩手 (Bear)",
                "专门挑刺与压力测试：指出趋势隐患、超买/飞刀风险、大盘情绪制约及核心逻辑证伪触发位。",
                bear_fallback,
            ),
        )
        for role_id, role_name, content, used_mode in (bull_res, bear_res):
            analyst_reports[role_id] = content
            yield {
                "type": "agent_report",
                "phase": "debate",
                "role_id": role_id,
                "role_name": role_name,
                "mode": used_mode,
                "content": content,
            }

        # 第三阶段：首席策略风控官终审裁决
        yield {"type": "stage", "stage": "verdict", "message": "首席策略风控官正在综合多空证据出具终审策略..."}

        chief_fallback = self._deterministic_chief_verdict(dossier)
        risk_block = (dossier.get("risk_radar") or {}).get("risk_level") == "red"
        if use_llm and not risk_block:
            chief_text_raw, chief_mode = await self._call_llm_with_fallback(
                system_prompt=(
                    "你是 AlphaPulse 【首席策略风控官】。\n"
                    "请综合所有分析师报告（含扩展插件专家）与多空双方的核心辩论，给出客观、可执行的 Markdown 终审研判：\n"
                    "第一行必须输出隐藏结构化结论标签（供事后 T+N 胜率校准），格式严格为：\n"
                    '<!-- VERDICT: {"verdict": "简短定性(8字内如右侧强势主升/回踩低吸观察/中性震荡观望/高危破位回避)", "stance": "bullish|neutral|avoid", "confidence": 0到100整数} -->\n'
                    "随后必须包含：### 综合定性、### 左右侧策略适配、### 关键价位与风控底线（止损/支撑/目标）、### 逻辑证伪条件。\n"
                    f"严禁编造未出现的数值，结尾必须附带：{DISCLAIMER}"
                ),
                user_content=json.dumps(
                    {
                        "symbol": dossier["symbol"],
                        "name": dossier["name"],
                        "price": dossier["price"],
                        "fundamentals": dossier.get("fundamentals"),
                        "risk_radar": dossier.get("risk_radar"),
                        "reflective_memory": dossier.get("reflective_memory"),
                        "left_right_summary": {
                            "verdict": dossier["left_right"]["verdict"],
                            "left_score": dossier["left_right"]["left_side"]["score"],
                            "right_score": dossier["left_right"]["right_side"]["score"],
                            "knife_risk": dossier["left_right"]["left_side"]["knife_risk_triggered"],
                            "support": dossier["left_right"]["left_side"]["key_support"],
                            "stop_loss": dossier["left_right"]["right_side"]["stop_loss_price"],
                            "target": dossier["left_right"]["right_side"]["target_price"],
                            "rr_ratio": dossier["left_right"]["right_side"]["risk_reward_ratio"],
                        },
                        "sentiment": dossier["sentiment"],
                        "reports": analyst_reports,
                    },
                    ensure_ascii=False,
                ),
                fallback=chief_fallback,
                tier="reasoning" if tier == "reasoning" else tier,
            )
        else:
            chief_text_raw, chief_mode = chief_fallback, "quant_fallback" if use_llm else "quant"

        chief_text, parsed_verdict = extract_structured_verdict(
            chief_text_raw,
            fallback_verdict=str(dossier["left_right"]["verdict"]),
        )

        if risk_block:
            parsed_verdict.update(verdict="红灯风险回避", stance="avoid", confidence=None)
        anchors = dossier.get("data_anchors") or {}
        if anchors:
            lines = [
                f"- {label}：{item.get('source') or '来源未提供'}；{item.get('date') or '时间/报告期未提供'}"
                for label, item in anchors.items()
            ]
            chief_text = "### 数据锚定清单\n" + "\n".join(lines) + "\n\n" + chief_text
        if not chief_text.rstrip().endswith(DISCLAIMER):
            chief_text = f"{chief_text}\n\n> {DISCLAIMER}"

        yield {
            "type": "agent_report",
            "phase": "verdict",
            "role_id": "chief_strategist",
            "role_name": "首席策略风控官 (终审裁决)",
            "mode": chief_mode,
            "content": chief_text,
        }
        final_mode = chief_mode
        report_id = await self._archive_research_report(
            dossier, chief_text, final_mode, parsed_verdict=parsed_verdict
        )
        yield {
            "type": "done",
            "engine_mode": final_mode,
            "report_id": report_id,
            "verdict": parsed_verdict["verdict"],
            "stance": parsed_verdict["stance"],
            "confidence": parsed_verdict["confidence"],
            "disclaimer": DISCLAIMER,
        }

    async def _archive_research_report(
        self,
        dossier: dict[str, Any],
        report_md: str,
        engine_mode: str,
        *,
        parsed_verdict: dict[str, Any] | None = None,
    ) -> int | None:
        """将完成的多智能体辩论研报归档至本地 SQLite，持久化结构化裁决以支撑 T+N 胜率闭环回溯（OPT-22）。"""
        if self._db is None:
            return None
        try:
            price_session = dossier.get("price_session")
            today_str = price_session or trading_calendar.effective_data_trading_day().isoformat()
            quant_verdict = str(dossier["left_right"]["verdict"])[:64]
            final_verdict = str((parsed_verdict or {}).get("verdict") or quant_verdict)[:64]
            stance = str(
                (parsed_verdict or {}).get("stance") or classify_verdict_stance(final_verdict)
            )
            confidence = (parsed_verdict or {}).get("confidence")
            summary_dossier = {
                "price": dossier["price"],
                "pct_chg": dossier["pct_chg"],
                "left_score": dossier["left_right"]["left_side"]["score"],
                "right_score": dossier["left_right"]["right_side"]["score"],
                "sentiment_stage": dossier["sentiment"]["stage"],
                "risk_level": (dossier.get("risk_radar") or {}).get("risk_level", "green"),
                "quant_verdict": quant_verdict,
                "stance": stance,
                "confidence": confidence,
                "price_basis": dossier.get("price_basis", "unknown"),
                "data_anchors": dossier.get("data_anchors") or {},
            }
            md_to_store = report_md if len(report_md) <= 6000 else f"{report_md[:5900]}\n\n> {DISCLAIMER}"
            async with self._db.session() as sess:
                # DATA-FIX-09：同标的/交易日/引擎 60 秒内幂等 Upsert，避免重复归档
                recent_row = await sess.scalar(
                    select(AiResearchReport)
                    .where(
                        AiResearchReport.symbol == dossier["symbol"],
                        AiResearchReport.trade_date == today_str,
                        AiResearchReport.engine_mode == engine_mode,
                    )
                    .order_by(desc(AiResearchReport.id))
                    .limit(1)
                )
                now_utc = datetime.now(UTC)
                if recent_row is not None and recent_row.created_at is not None:
                    prev_utc = (
                        recent_row.created_at.replace(tzinfo=UTC)
                        if recent_row.created_at.tzinfo is None
                        else recent_row.created_at.astimezone(UTC)
                    )
                    if (now_utc - prev_utc).total_seconds() <= 60.0:
                        recent_row.base_price = float(dossier["price"] or 0.0)
                        recent_row.verdict = final_verdict
                        recent_row.dossier_json = json.dumps(summary_dossier, ensure_ascii=False)
                        recent_row.report_md = md_to_store
                        recent_row.created_at = now_utc
                        await sess.flush()
                        return recent_row.id

                rec = AiResearchReport(
                    symbol=dossier["symbol"],
                    name=str(dossier["name"])[:64],
                    trade_date=today_str,
                    base_price=float(dossier["price"] or 0.0),
                    verdict=final_verdict,
                    engine_mode=engine_mode,
                    dossier_json=json.dumps(summary_dossier, ensure_ascii=False),
                    report_md=md_to_store,
                    created_at=now_utc,
                )
                sess.add(rec)
                await sess.flush()
                return rec.id
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"归档 AI 研报记录跳过: {exc}")
            return None

    async def backfill_research_report_returns(self, limit: int = 200) -> dict[str, int]:
        """利用 DuckDB 前复权日线自动回填已归档 AI 研报的 T+3 / T+5 / T+10 真实涨跌幅（除权对齐）。"""
        if self._db is None or self._lake is None:
            return {"checked": 0, "updated": 0}

        async with self._db.session() as sess:
            pending = (
                await sess.execute(
                    select(AiResearchReport)
                    .where(
                        or_(
                            AiResearchReport.ret_t3.is_(None),
                            AiResearchReport.ret_t5.is_(None),
                            AiResearchReport.ret_t10.is_(None),
                        )
                    )
                    .order_by(desc(AiResearchReport.id))
                    .limit(max(1, min(int(limit), 500)))
                )
            ).scalars().all()
            if not pending:
                return {"checked": 0, "updated": 0}

            completed = trading_calendar.latest_completed_trading_day()
            reference: dict[int, tuple[str, dict[int, str]]] = {}
            session_keys: list[tuple[str, str]] = []
            legacy = []
            for row in pending:
                try:
                    dossier = json.loads(row.dossier_json or "{}")
                except json.JSONDecodeError:
                    dossier = {}
                basis = (dossier if isinstance(dossier, dict) else {}).get("price_basis")
                if not basis:
                    legacy.append(row)
                    continue
                if basis not in ("raw_quote", "qfq_close"):
                    continue  # a quote without a verified exchange date cannot anchor a return
                try:
                    ref_day = cursor = date.fromisoformat(row.trade_date)
                except ValueError:
                    continue
                if ref_day >= completed:
                    continue
                dates: dict[int, str] = {}
                sessions = 0
                for _ in range(45):
                    cursor += timedelta(days=1)
                    if cursor > completed:
                        break
                    if trading_calendar.is_trading_day(cursor):
                        sessions += 1
                        if sessions in (3, 5, 10) and getattr(row, f"ret_t{sessions}") is None:
                            dates[sessions] = cursor.isoformat()
                        if sessions == 10:
                            break
                if dates:
                    reference[row.id] = basis, dates
                    session_keys.extend((row.symbol, d) for d in [row.trade_date, *dates.values()])

            exact = await self._lake.run_async(self._lake.get_session_prices, session_keys) if session_keys else {}
            updated = 0
            for row in pending:
                if row.id not in reference:
                    continue
                basis, dates = reference[row.id]
                base_bar = exact.get((row.symbol, row.trade_date))
                if base_bar is None or not base_bar[3] or base_bar[3] <= 0:
                    continue
                reference_price = (row.base_price if basis == "raw_quote" else base_bar[2]) * base_bar[3]
                if reference_price <= 0:
                    continue
                changed = False
                for horizon, target in dates.items():
                    bar = exact.get((row.symbol, target))
                    if bar and bar[3] and bar[3] > 0:
                        setattr(row, f"ret_t{horizon}", round((bar[2] * bar[3] / reference_price - 1.0) * 100.0, 2))
                        changed = True
                updated += int(changed)

            series_map = {}
            if legacy:
                symbols = sorted({r.symbol for r in legacy})
                earliest = min(str(r.trade_date)[:10] for r in legacy if r.trade_date)
                series_map = await asyncio.to_thread(self._lake.get_qfq_closes_from_date, symbols, earliest)
            for r in legacy:
                series = series_map.get(r.symbol)
                if not series:
                    continue
                td = str(r.trade_date)[:10]
                # 优先使用同日前复权收盘作为基价，消除分红送转导致的跨期误差；否则退回 base_price
                same_day_px = next((px for d, px in series if d == td), None)
                ref_px = same_day_px if (same_day_px and same_day_px > 0) else 0.0
                if ref_px <= 0:
                    continue
                after_closes = [px for d, px in series if td < d <= completed.isoformat()]
                changed = False
                if r.ret_t3 is None and len(after_closes) >= 3:
                    r.ret_t3 = round((after_closes[2] / ref_px - 1.0) * 100.0, 2)
                    changed = True
                if r.ret_t5 is None and len(after_closes) >= 5:
                    r.ret_t5 = round((after_closes[4] / ref_px - 1.0) * 100.0, 2)
                    changed = True
                if r.ret_t10 is None and len(after_closes) >= 10:
                    r.ret_t10 = round((after_closes[9] / ref_px - 1.0) * 100.0, 2)
                    changed = True
                if changed:
                    updated += 1

        return {"checked": len(pending), "updated": updated}

    async def get_research_calibration_stats(self, limit: int = 200) -> dict[str, Any]:
        """汇总已归档 AI 研报的 T+3 / T+5 / T+10 胜率、躲跌率及大模型 vs 量化引擎对比校准面板。"""
        if self._db is None:
            return {
                "total_reports": 0,
                "evaluated_t3": 0,
                "evaluated_t5": 0,
                "evaluated_t10": 0,
                "bullish_hit_rate_t3": None,
                "bullish_hit_rate_t5": None,
                "bullish_hit_rate_t10": None,
                "bullish_avg_ret_t5": None,
                "avoid_dodge_rate_t5": None,
                "by_engine": [],
            }

        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(AiResearchReport)
                    .order_by(desc(AiResearchReport.id))
                    .limit(max(1, min(int(limit), 500)))
                )
            ).scalars().all()

        if not rows:
            return {
                "total_reports": 0,
                "evaluated_t3": 0,
                "evaluated_t5": 0,
                "evaluated_t10": 0,
                "bullish_hit_rate_t3": None,
                "bullish_hit_rate_t5": None,
                "bullish_hit_rate_t10": None,
                "bullish_avg_ret_t5": None,
                "avoid_dodge_rate_t5": None,
                "by_engine": [],
            }

        def _row_stance(r: AiResearchReport) -> str:
            try:
                dj = json.loads(r.dossier_json or "{}")
                if isinstance(dj, dict) and dj.get("stance") in ("bullish", "avoid", "neutral"):
                    return str(dj["stance"])
            except json.JSONDecodeError:
                pass
            return classify_verdict_stance(r.verdict)

        def _hit_rate(vals: list[float], positive: bool = True) -> float | None:
            if not vals:
                return None
            hits = sum(1 for v in vals if (v > 0 if positive else v <= 0))
            return round(hits / len(vals) * 100.0, 1)

        bull_t3: list[float] = []
        bull_t5: list[float] = []
        bull_t10: list[float] = []
        avoid_t5: list[float] = []
        eval_t3 = 0
        eval_t5 = 0
        eval_t10 = 0
        engine_buckets: dict[str, dict[str, Any]] = {}

        for r in rows:
            stance = _row_stance(r)
            eng_key = "llm" if r.engine_mode == "llm" else "quant"
            bucket = engine_buckets.setdefault(
                eng_key,
                {
                    "engine": eng_key,
                    "label": "大模型辩论" if eng_key == "llm" else "确定性量化",
                    "count": 0,
                    "evaluated_t5": 0,
                    "bull_t5": [],
                    "all_t5": [],
                },
            )
            bucket["count"] += 1

            if r.ret_t3 is not None:
                eval_t3 += 1
                if stance == "bullish":
                    bull_t3.append(float(r.ret_t3))
            if r.ret_t5 is not None:
                eval_t5 += 1
                bucket["evaluated_t5"] += 1
                bucket["all_t5"].append(float(r.ret_t5))
                if stance == "bullish":
                    bull_t5.append(float(r.ret_t5))
                    bucket["bull_t5"].append(float(r.ret_t5))
                elif stance == "avoid":
                    avoid_t5.append(float(r.ret_t5))
            if r.ret_t10 is not None:
                eval_t10 += 1
                if stance == "bullish":
                    bull_t10.append(float(r.ret_t10))

        by_engine = [
            {
                "engine": b["engine"],
                "label": b["label"],
                "count": b["count"],
                "evaluated_t5": b["evaluated_t5"],
                "bullish_hit_rate_t5": _hit_rate(b["bull_t5"], positive=True),
                "avg_ret_t5": (
                    round(sum(b["all_t5"]) / len(b["all_t5"]), 2) if b["all_t5"] else None
                ),
            }
            for b in engine_buckets.values()
        ]

        return {
            "total_reports": len(rows),
            "evaluated_t3": eval_t3,
            "evaluated_t5": eval_t5,
            "evaluated_t10": eval_t10,
            "bullish_hit_rate_t3": _hit_rate(bull_t3, positive=True),
            "bullish_hit_rate_t5": _hit_rate(bull_t5, positive=True),
            "bullish_hit_rate_t10": _hit_rate(bull_t10, positive=True),
            "bullish_avg_ret_t5": (
                round(sum(bull_t5) / len(bull_t5), 2) if bull_t5 else None
            ),
            "avoid_dodge_rate_t5": _hit_rate(avoid_t5, positive=False),
            "by_engine": by_engine,
        }

    async def list_research_reports(self, symbol: str = "", limit: int = 20) -> list[dict[str, Any]]:
        """查询已归档的 AI 辩论研报，惰性触发 T+3/5/10 DuckDB 回填并结合现价计算研报后表现（OPT-22）。"""
        if self._db is None:
            return []
        try:
            await self.backfill_research_report_returns(limit=max(limit, 40))
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"惰性回填 AI 研报 T+N 收益跳过: {exc}")

        std_sym = ""
        if symbol.strip():
            try:
                std_sym = normalize_symbol(symbol.strip()).standard
            except ValueError:
                std_sym = symbol.strip().upper()

        async with self._db.session() as sess:
            stmt = select(AiResearchReport).order_by(desc(AiResearchReport.id)).limit(max(1, min(limit, 60)))
            if std_sym:
                stmt = (
                    select(AiResearchReport)
                    .where(AiResearchReport.symbol == std_sym)
                    .order_by(desc(AiResearchReport.id))
                    .limit(max(1, min(limit, 60)))
                )
            rows = (await sess.execute(stmt)).scalars().all()

        if not rows:
            return []

        q_map = {}
        if self._router is not None:
            try:
                quotes, _ = await self._router.fetch_spot_quotes(list({r.symbol for r in rows}))
                q_map = {q.symbol: q.price for q in quotes if q.price > 0}
            except Exception:  # noqa: BLE001
                pass

        out: list[dict[str, Any]] = []
        seen_recent: dict[tuple[str, str], datetime] = {}
        for r in rows:
            r_dt = (
                r.created_at.replace(tzinfo=UTC).astimezone(CN_TZ)
                if (r.created_at and r.created_at.tzinfo is None)
                else (r.created_at.astimezone(CN_TZ) if r.created_at else None)
            )
            dedup_key = (r.symbol, str(r.trade_date))
            if r_dt is not None and dedup_key in seen_recent:
                if abs((seen_recent[dedup_key] - r_dt).total_seconds()) <= 120.0:
                    continue
            if r_dt is not None:
                seen_recent[dedup_key] = r_dt

            cur_px = q_map.get(r.symbol)
            ret_since = (
                round((cur_px / r.base_price - 1.0) * 100.0, 2)
                if (cur_px and r.base_price > 0)
                else None
            )
            stance = classify_verdict_stance(r.verdict)
            confidence: int | None = None
            try:
                dj = json.loads(r.dossier_json or "{}")
                if isinstance(dj, dict):
                    if dj.get("stance") in ("bullish", "avoid", "neutral"):
                        stance = str(dj["stance"])
                    if dj.get("confidence") is not None:
                        confidence = int(dj["confidence"])
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
            out.append(
                {
                    "id": r.id,
                    "symbol": r.symbol,
                    "name": r.name,
                    "trade_date": r.trade_date,
                    "base_price": r.base_price,
                    "current_price": cur_px,
                    "ret_since_report_pct": ret_since,
                    "ret_t3": r.ret_t3,
                    "ret_t5": r.ret_t5,
                    "ret_t10": r.ret_t10,
                    "verdict": r.verdict,
                    "stance": stance,
                    "confidence": confidence,
                    "engine_mode": r.engine_mode,
                    "report_md": r.report_md,
                    "created_at": r_dt.strftime("%Y-%m-%d %H:%M:%S") if r_dt else r.trade_date,
                }
            )
        return out

    # =========================================================================
    # 2. AI 自然语言选股（NL -> 透明可编辑 JSON DSL）
    # =========================================================================
    async def parse_natural_language_to_dsl(
        self, prompt: str, use_llm: bool = True
    ) -> dict[str, Any]:
        """将中文自然语言选股描述转为经严格校验的标准 JSON DSL 条件树。"""
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("请输入选股条件描述")

        # 1. 优先尝试大模型精准语义解析
        if use_llm:
            field_desc = "\n".join(f"- {f['field']}: {f['label']}" for f in DSL_FIELD_CATALOG)
            sys_prompt = (
                "你是 A 股量化选股 DSL 编译器。将用户的中文选股需求严格编译为 JSON 对象，禁止输出任何多余解释文字。\n"
                f"可用字段仅限以下列表：\n{field_desc}\n"
                "可用运算符仅限：\">\", \">=\", \"<\", \"<=\", \"==\", \"!=\"。\n"
                "输出格式示例：\n"
                '{"name": "简洁策略名", "explanation": "一句话说明解析出的筛选逻辑", "dsl": {"logic": "AND", "rules": [{"field": "above_ma20", "op": "==", "value": 1}]}}'
            )
            try:
                res = await asyncio.wait_for(
                    self._llm.complete_text(
                        messages=[
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": clean_prompt},
                        ],
                        tier="fast",
                        temperature=0.1,
                    ),
                    timeout=18.0,
                )
                parsed = self._extract_json_object(res["content"])
                if parsed and isinstance(parsed.get("dsl"), dict):
                    self._screener._validate_dsl(parsed["dsl"])
                    return {
                        "name": str(parsed.get("name") or clean_prompt[:18]),
                        "explanation": str(parsed.get("explanation") or "由 AI 模型解析生成的透明量化 DSL 条件。"),
                        "dsl": parsed["dsl"],
                        "parser_mode": "llm",
                    }
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"LLM 自然语言选股解析回退规则编译器: {exc}")

        # 2. 确定性中文量化语法编译器（离线/无 Key/超时时 100% 稳定可用）
        return self._rule_parse_nl_to_dsl(clean_prompt)

    # =========================================================================
    # 3. 全局上下文感知 AI Copilot 副驾驶流式问答
    # =========================================================================
    async def stream_copilot_chat(
        self,
        question: str,
        page_context: str = "市场全景",
        focus_symbol: str = "",
        tier: Literal["default", "fast", "reasoning"] = "default",
    ) -> AsyncIterator[str]:
        """自动注入当前页面上下文、大盘情绪与焦点标的数据进行流式投研问答。"""
        sent_data = await self._short_term.get_sentiment_and_ladder()
        ctx: dict[str, Any] = {
            "current_page": page_context,
            "market_sentiment": sent_data["sentiment"],
        }
        if focus_symbol.strip():
            try:
                lr = await self._trend_sides.analyze_left_right(focus_symbol.strip())
                ctx["focus_stock"] = {
                    "symbol": lr["symbol"],
                    "name": lr["name"],
                    "price": lr["price"],
                    "pct_chg": lr["pct_chg"],
                    "verdict": lr["verdict"],
                    "left_score": lr["left_side"]["score"],
                    "right_score": lr["right_side"]["score"],
                    "knife_risk": lr["left_side"]["knife_risk_triggered"],
                    "stop_loss": lr["right_side"]["stop_loss_price"],
                    "target": lr["right_side"]["target_price"],
                    "metrics": lr["metrics"],
                }
            except Exception:  # noqa: BLE001
                pass

        sys_prompt = (
            "你是 AlphaPulse A 股智能投研副驾驶（Copilot）。\n"
            "你能够看到用户当前终端的大盘实时情绪状态与焦点个股量化指标。\n"
            "原则：简洁直接、禁止编造未提供的价格和财务数据、客观提示风险，结尾附带简短非投资建议提示。"
        )
        user_msg = (
            f"【当前终端实时上下文】\n```json\n{json.dumps(ctx, ensure_ascii=False)}\n```\n\n"
            f"【用户提问】\n{question.strip()}"
        )

        try:
            from app.ai.gateway import _get_litellm

            litellm = _get_litellm()
            kwargs = self._llm._resolve_call_kwargs(tier=tier)
            stream_resp = await litellm.acompletion(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                ],
                temperature=0.3,
                stream=True,
                **kwargs,
            )
            async for chunk in stream_resp:
                delta = chunk.choices[0].delta if chunk.choices else None
                text = getattr(delta, "content", None) if delta else None
                if text:
                    yield text
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Copilot LLM 流式调用降级至本地实时上下文速答: {exc}")
            s = sent_data["sentiment"]
            lines = [
                f"**[本地量化副驾驶降级回复]**（上游模型暂不可用：{type(exc).__name__}）\n\n",
                f"- **当前市场情绪**：{s['stage']}（{s['score']} 分），涨停 {s['limit_up_count']} 家 / 跌停 {s['limit_down_count']} 家，仓位纪律：{s['position_advice']}。\n",
            ]
            if "focus_stock" in ctx:
                fs = ctx["focus_stock"]
                lines.append(
                    f"- **焦点标的 {fs['name']}({fs['symbol']})**：最新价 {fs['price']}（{fs['pct_chg']:+.2f}%），"
                    f"左右侧定性【{fs['verdict']}】（左侧 {fs['left_score']} / 右侧 {fs['right_score']}），"
                    f"ATR 止损参考 {fs['stop_loss']}。\n"
                )
            lines.append(f"\n> {DISCLAIMER}")
            for seg in lines:
                yield seg

    # =========================================================================
    # 内部数据汇聚与确定性规则回退器
    # =========================================================================
    async def _build_grounded_dossier(self, symbol: str) -> dict[str, Any]:
        async def _safe_options() -> dict[str, Any] | None:
            if self._options is None:
                return None
            try:
                raw = await asyncio.wait_for(
                    self._options.get_stock_derivatives_fusion(symbol),
                    timeout=3.5,
                )
                return {
                    "mapping": raw.get("mapping"),
                    "beta_linkage": raw.get("beta_linkage"),
                    "fusion": raw.get("fusion"),
                    "stock_margin_latest": (raw.get("stock_margin") or {}).get("latest"),
                    "stock_org_lhb": (raw.get("stock_org_lhb") or {}).get("summary"),
                    "anchor_option": raw.get("anchor_option"),
                    "anchor_cffex_futures": (raw.get("anchor_cffex_futures") or {}).get("summary"),
                }
            except Exception:  # noqa: BLE001
                return None

        async def _safe_fundamentals() -> dict[str, Any] | None:
            if self._fundamentals_fetcher is None:
                return None
            try:
                return await asyncio.wait_for(self._fundamentals_fetcher(symbol), timeout=3.0)
            except Exception:  # noqa: BLE001
                return None

        async def _safe_global_macro() -> dict[str, Any] | None:
            if self._global_macro is None:
                return None
            try:
                cached_ov = await self._global_macro._cache.get("global_macro:overview_v1")
                ov = (
                    cached_ov
                    if isinstance(cached_ov, dict)
                    else await asyncio.wait_for(
                        self._global_macro.get_overview(include_live_anchors=False, auto_bootstrap=False),
                        timeout=4.5,
                    )
                )
                if not isinstance(ov, dict) or (ov.get("lake_stats") or {}).get("row_count", 0) == 0:
                    return {"available": False}
                banner = ov.get("banner") or {}
                decomp = (ov.get("rates") or {}).get("us10y_decomposition") or {}
                fw = (ov.get("rates") or {}).get("fedwatch") or {}
                liq = (ov.get("liquidity") or {}).get("usd_net_liquidity") or {}
                return {
                    "available": True,
                    "as_of": ov.get("as_of"),
                    "data_mode": ov.get("data_mode"),
                    "liquidity_regime": banner.get("liquidity_regime"),
                    "liquidity_signal": banner.get("liquidity_signal"),
                    "usd_net_liquidity_b": liq.get("net_liquidity_b"),
                    "usd_net_liq_delta_13w_b": liq.get("delta_13w_b"),
                    "cycle_quadrant": banner.get("cycle_quadrant"),
                    "cycle_quadrant_label": banner.get("cycle_quadrant_label"),
                    "dollar_smile_zone": banner.get("dollar_smile_zone"),
                    "dollar_smile_label": banner.get("dollar_smile_label"),
                    "risk_temperature": banner.get("risk_temperature"),
                    "open_rai_score": banner.get("open_rai_score"),
                    "open_rai_label": banner.get("open_rai_label"),
                    "real_10y_tips": decomp.get("real_10y_tips"),
                    "breakeven_10y": decomp.get("breakeven_10y"),
                    "fedwatch_12m_bp": fw.get("cum_12m_change_bp"),
                    "fedwatch_repricing_7d_bp": fw.get("repricing_7d_bp"),
                    "yen_carry_score": banner.get("yen_carry_score"),
                    "cio_headline": banner.get("cio_headline"),
                    "black_swan_alerts": [
                        {"severity": a.get("severity"), "title": a.get("title"), "metric": a.get("metric")}
                        for a in (ov.get("black_swan_alerts") or [])[:4]
                    ],
                }
            except Exception:  # noqa: BLE001
                return None

        lr_data, sent_data, anom_data, news_data, etf_data, opt_fusion, fund_data, global_macro_snap = await asyncio.gather(
            self._trend_sides.analyze_left_right(symbol),
            self._short_term.get_sentiment_and_ladder(),
            self._short_term.get_anomaly_and_capital_flow(),
            self._news.get_news_feed(symbol=symbol, limit=5),
            self._national_etf.get_overview(focus_symbol="510300.SH"),
            _safe_options(),
            _safe_fundamentals(),
            _safe_global_macro(),
        )
        # 若该股无直接匹配电报，补充按题材匹配或最新 3 条市场快讯
        news_items = news_data["items"]
        news_scope = "标的关联"
        if not news_items:
            broad_news = await self._news.get_news_feed(limit=4)
            news_items = broad_news["items"]
            news_scope = "市场背景，未关联标的"

        stock_flow = next(
            (x for x in (anom_data["stock_inflow_top"] + anom_data["stock_outflow_top"]) if x["symbol"] == symbol),
            None,
        )
        reflective_mem: dict[str, Any] | None = None
        if self._memory is not None:
            try:
                reflective_mem = await self._memory.recall_context(
                    symbol=symbol,
                    theme=str(lr_data.get("theme") or ""),
                    market_stage=str((sent_data.get("sentiment") or {}).get("stage") or ""),
                    max_lessons=4,
                )
            except Exception:  # noqa: BLE001
                reflective_mem = None

        return {
            "symbol": lr_data["symbol"],
            "name": lr_data["name"],
            "theme": lr_data["theme"],
            "price": lr_data["price"],
            "pct_chg": lr_data["pct_chg"],
            "left_right": lr_data,
            "price_session": lr_data.get("price_session"),
            "price_basis": lr_data.get("price_basis", "unknown"),
            "data_anchors": {
                "量价": {"source": lr_data.get("source"), "date": lr_data.get("price_timestamp") or lr_data.get("price_session")},
                "情绪": {"source": sent_data.get("source"), "date": sent_data.get("trade_date")},
                "资金": {"source": anom_data.get("flow_source") or anom_data.get("source")},
                "ETF": {"source": etf_data.get("source"), "date": etf_data.get("as_of")},
                "财报": {"source": (fund_data or {}).get("source"), "date": ((fund_data or {}).get("financials") or {}).get("report_period")},
                "消息": {"source": news_scope, "date": (news_items[0].get("published_at") if news_items else None)},
            },
            "fundamentals": fund_data,
            "global_macro": global_macro_snap,
            "risk_radar": lr_data.get("risk_radar"),
            "reflective_memory": reflective_mem,
            "order_book": lr_data.get("order_book"),
            "sentiment": sent_data["sentiment"],
            "ladder_top": [
                {
                    "label": g.get("label"),
                    "count": g.get("count"),
                    "stocks": [f"{s.get('name')}({s.get('symbol')})" for s in (g.get("stocks") or [])[:5]],
                }
                for g in (sent_data.get("ladder") or [])[:4]
            ],
            "liquidity": anom_data["liquidity_overview"],
            "stock_flow": stock_flow,
            "top_sectors": anom_data["sector_flows"][:4],
            "etf_summary": etf_data["summary"],
            "intervention": {
                "score": etf_data["intervention_monitor"]["overall_score"],
                "level": etf_data["intervention_monitor"]["alert_level"],
            },
            "options_fusion": opt_fusion,
            "news": [
                {
                    "title": n["title"],
                    "importance": n["importance"],
                    "sentiment": n["sentiment"],
                    "published_at": n["published_at"],
                    "scope": news_scope,
                }
                for n in news_items[:4]
            ],
        }

    @staticmethod
    def _slice_dossier_for_role(role_id: str, dossier: dict[str, Any]) -> dict[str, Any]:
        base = {
            "symbol": dossier["symbol"],
            "name": dossier["name"],
            "theme": dossier["theme"],
            "price": dossier["price"],
            "pct_chg": dossier["pct_chg"],
        }
        if role_id == "technical_analyst":
            return {**base, "left_right": dossier["left_right"]}
        if role_id == "capital_analyst":
            return {
                **base,
                "liquidity": dossier["liquidity"],
                "stock_flow": dossier["stock_flow"],
                "etf_summary": dossier["etf_summary"],
                "intervention": dossier["intervention"],
                "options_fusion": dossier.get("options_fusion"),
            }
        if role_id == "sentiment_analyst":
            return {
                **base,
                "sentiment": dossier["sentiment"],
                "ladder_top": dossier.get("ladder_top") or [],
                "top_sectors": dossier["top_sectors"],
            }
        return {**base, "news": dossier["news"]}

    async def _call_llm_with_fallback(
        self,
        system_prompt: str,
        user_content: str,
        fallback: str,
        tier: Literal["default", "fast", "reasoning"] = "default",
    ) -> tuple[str, str]:
        try:
            res = await asyncio.wait_for(
                self._llm.complete_text(
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content},
                    ],
                    tier=tier,
                    temperature=0.25,
                ),
                timeout=22.0,
            )
            content = (res.get("content") or "").strip()
            if content:
                return content, "llm"
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"多智能体节点回退确定性量化引擎: {exc}")
        return fallback, "quant_fallback"

    @staticmethod
    def _deterministic_specialist_report(role_id: str, d: dict[str, Any]) -> str:
        lr = d["left_right"]
        m = lr["metrics"]
        if role_id == "technical_analyst":
            knife = "已触发防接飞刀熔断，严禁盲目抄底" if lr["left_side"]["knife_risk_triggered"] else "未触发飞刀熔断"
            return (
                f"- **双视角定性**：{lr['verdict']}（右侧 {lr['right_side']['score']} 分 / 左侧 {lr['left_side']['score']} 分，{knife}）。\n"
                f"- **均线与动量**：MA5={m['ma5']}、MA20={m['ma20']}、MA60={m['ma60']}，20日超额收益 {m['rel_strength_20d']:+.2f}%，BIAS20={m['bias20']:+.2f}%。\n"
                f"- **关键参考位**：60日支撑 {lr['left_side']['key_support']}，ATR 止损位 {lr['right_side']['stop_loss_price']}，目标参考 {lr['right_side']['target_price']}（盈亏比 {lr['right_side']['risk_reward_ratio']}:1）。"
            )
        if role_id == "capital_analyst":
            liq = d["liquidity"]
            sf = d["stock_flow"]
            flow_str = (
                f"核心池主力净额 {sf['main_net_inflow'] / 1e8:+.2f} 亿（净占比 {sf['main_net_ratio']:+.2f}%）"
                if sf
                else "暂未进入主力大单极值前排，资金呈常规换手特征"
            )
            return (
                f"- **全市场量能**：预计全天成交 {liq['predicted_full_day_amount'] / 1e8:.0f} 亿（较基准 {liq['vs_baseline_pct']:+.1f}%）。\n"
                f"- **个股资金**：{flow_str}。\n"
                f"- **宽基与托底**：8大宽基近5日净流 {d['etf_summary']['total_net_flow_5d'] / 1e8:+.2f} 亿，护盘监测 {d['intervention']['score']} 分（{d['intervention']['level']}）。"
            )
        if role_id == "sentiment_analyst":
            s = d["sentiment"]
            top_themes = "、".join(t["theme"] for t in d["top_sectors"][:3]) or "均衡轮动"
            return (
                f"- **市场情绪坐标**：处于【{s['stage']}】（{s['score']} 分），涨停 {s['limit_up_count']} 家 / 跌停 {s['limit_down_count']} 家，炸板率 {s['broken_board_rate']}%。\n"
                f"- **主线映射**：标的所属【{d['theme']}】，当前资金主攻前排板块为：{top_themes}。\n"
                f"- **情绪仓位纪律**：{s['position_advice']}。"
            )
        # news_analyst
        if not d["news"]:
            return "- 近期暂无直接命中该标的的 S/A 级突发公告或电报催化，走势主要受量价与大盘情绪主导。"
        lines = [
            f"- [{n.get('scope', '范围未标明')} · {n['importance']}级/{n['sentiment']}] {n['title']}（{n['published_at']}）"
            for n in d["news"][:3]
        ]
        return "\n".join(lines)

    @staticmethod
    def _deterministic_debate_report(side: str, d: dict[str, Any]) -> str:
        lr = d["left_right"]
        m = lr["metrics"]
        if side == "bull":
            sector_match = next(
                (row for row in d.get("top_sectors") or [] if row.get("theme") == d.get("theme")),
                None,
            )
            flow = (
                f"所属【{d['theme']}】出现在当前资金前排清单，仍需观察后续承接。"
                if sector_match else "现有板块快照未证实该标的属于资金主线。"
            )
            return (
                f"- **结构与相对强弱**：{d['name']} 当前右侧评分 {lr['right_side']['score']} 分，20日相对沪深300超额 {m['rel_strength_20d']:+.2f}%，具备趋势弹性基础。\n"
                f"- **赔率与关键位**：若站稳 20 日均线 {m['ma20']} 并将硬止损严控在 {lr['right_side']['stop_loss_price']}，理论盈亏比达 {lr['right_side']['risk_reward_ratio']}:1。\n"
                f"- **流动性核验**：{flow}"
            )
        rr = d.get("risk_radar") or {}
        risk_line = (
            f"- **基本面与公告排雷**：{rr.get('label', '常态')} — {'; '.join((rr.get('red_flags') or rr.get('yellow_flags') or ['近期未见立案/减持红灯'])[:2])}。\n"
            if rr
            else ""
        )
        rm = d.get("reflective_memory") or {}
        mem_warn = str(rm.get("risk_bias_warning") or "").strip()
        mem_line = f"- **历史反思记忆警示**：{mem_warn}\n" if mem_warn else ""
        return (
            f"{risk_line}"
            f"{mem_line}"
            f"- **回撤与乖离风险**：当前 BIAS20={m['bias20']:+.2f}%、RSI={m['rsi14']}、60日最大回撤 {m['drawdown_60d']:.2f}%，需防范脉冲冲高回落或量能不济导致的假突破。\n"
            f"- **大盘情绪约束**：市场当前情绪处于【{d['sentiment']['stage']}】（{d['sentiment']['score']} 分），若市场整体缩量或炸板率抬升，个股独立走强难度加大。\n"
            f"- **核心证伪条件**：一旦放量跌破 {lr['right_side']['stop_loss_price']} 或跌穿 60 日关键支撑 {lr['left_side']['key_support']}，多头假设即告失效。"
        )

    @staticmethod
    def _deterministic_chief_verdict(d: dict[str, Any]) -> str:
        lr = d["left_right"]
        s = d["sentiment"]
        if (d.get("risk_radar") or {}).get("risk_level") == "red":
            return (
                f"### 综合定性\n**{d['name']} ({d['symbol']})**：**【红灯风险回避】**。"
                f"风险红灯优先，技术评分不构成开仓依据。\n\n> {DISCLAIMER}"
            )
        return (
            f"### 综合定性\n"
            f"**{d['name']} ({d['symbol']})** 最新价 **{d['price']}**（{d['pct_chg']:+.2f}%），"
            f"四维分析与多空辩论综合定性为：**【{lr['verdict']}】**。\n\n"
            f"### 左右侧策略适配\n"
            f"- **右侧策略（{lr['right_side']['score']} 分）**：{lr['right_side']['action_plan']}\n"
            f"- **左侧策略（{lr['left_side']['score']} 分）**：{lr['left_side']['action_plan']}\n\n"
            f"### 关键价位与风控底线\n"
            f"- 60日关键支撑：**{lr['left_side']['key_support']}** · ATR 止损位：**{lr['right_side']['stop_loss_price']}** · 目标参考：**{lr['right_side']['target_price']}**（盈亏比 {lr['right_side']['risk_reward_ratio']}:1）\n"
            f"- 结合大盘【{s['stage']}】情绪环境，建议仓位纪律：**{s['position_advice']}**\n\n"
            f"### 逻辑证伪条件\n"
            f"- 连续 2 个交易日放量跌破 ATR 止损位 **{lr['right_side']['stop_loss_price']}** 或大盘情绪跌入冰点/退潮期，应无条件减仓回避。\n\n"
            f"> {DISCLAIMER}"
        )

    @staticmethod
    def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
        text = raw_text.strip()
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _rule_parse_nl_to_dsl(prompt: str) -> dict[str, Any]:
        """确定性中文金融自然语言 → 标准 ScreenerEngine JSON DSL 规则编译器。"""
        rules: list[dict[str, Any]] = []
        logic: Literal["AND", "OR"] = "OR" if ("或者" in prompt or "任一" in prompt) else "AND"

        if any(k in prompt for k in ("多头排列", "均线多头", "右侧主升")):
            rules.append({"field": "ma_bullish", "op": "==", "value": 1})
        if any(k in prompt for k in ("站上20日", "20日线上", "站稳20日")):
            rules.append({"field": "above_ma20", "op": "==", "value": 1})
        if any(k in prompt for k in ("站上60日", "60日线上", "生命线上")):
            rules.append({"field": "above_ma60", "op": "==", "value": 1})
        if any(k in prompt for k in ("macd红柱", "MACD红柱", "macd金叉", "MACD金叉", "零轴上方")):
            rules.append({"field": "macd_hist", "op": ">", "value": 0})
        if any(k in prompt for k in ("突破20日新高", "逼近新高", "创20日新高")):
            rules.append({"field": "dist_high20_pct", "op": ">=", "value": -2.5})
        if any(k in prompt for k in ("超跌", "左侧", "潜伏", "深跌")):
            rules.append({"field": "drawdown_60d", "op": "<=", "value": -12.0})
            rules.append({"field": "rsi14", "op": "<=", "value": 45.0})
        if "缩量" in prompt:
            rules.append({"field": "volume_ratio", "op": "<=", "value": 0.95})
        elif "放量" in prompt:
            rules.append({"field": "volume_ratio", "op": ">=", "value": 1.2})
        if "口袋支点" in prompt:
            rules.append({"field": "pocket_pivot", "op": "==", "value": 1})
        if "筹码集中" in prompt:
            rules.append({"field": "chip_conc90", "op": "<=", "value": 16.0})

        # 提取常见数值阈值（成交额、RSI、RPS、换手率、市盈率、市净率、市值、涨幅、回撤、量比）
        if m := re.search(r"rps\s*60[^\d]{0,4}(\d+(?:\.\d+)?)", prompt, re.I):
            rules.append({"field": "rps60", "op": ">=", "value": float(m.group(1))})
        elif m := re.search(r"rps(?:\s*20)?[^\d]{0,4}(\d+(?:\.\d+)?)", prompt, re.I):
            rules.append({"field": "rps20", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"换手率?[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "turnover_rate", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"(?:pe|市盈率)[小于低于<=]+(\d+(?:\.\d+)?)", prompt, re.I):
            rules.append({"field": "pe_ttm", "op": ">", "value": 0})
            rules.append({"field": "pe_ttm", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"(?:pb|市净率)[小于低于<=]+(\d+(?:\.\d+)?)", prompt, re.I):
            rules.append({"field": "pb", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"市值[大于超过>=]+(\d+(?:\.\d+)?)\s*亿", prompt):
            rules.append({"field": "total_mv_yi", "op": ">=", "value": float(m.group(1))})
        elif m := re.search(r"市值[小于低于<=]+(\d+(?:\.\d+)?)\s*亿", prompt):
            rules.append({"field": "total_mv_yi", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"成交额[大于超过>=至少]+(\d+(?:\.\d+)?)\s*亿", prompt):
            rules.append({"field": "amount_yi", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"量比[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "volume_ratio", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"rsi[^\d]{0,4}(\d+(?:\.\d+)?)\s*[到至\-~]\s*(\d+(?:\.\d+)?)", prompt, re.I):
            rules.append({"field": "rsi14", "op": ">=", "value": float(m.group(1))})
            rules.append({"field": "rsi14", "op": "<=", "value": float(m.group(2))})
        elif m := re.search(r"rsi[小于低于<=]+(\d+(?:\.\d+)?)", prompt, re.I):
            rules.append({"field": "rsi14", "op": "<=", "value": float(m.group(1))})
        if m := re.search(r"涨幅[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "pct_chg", "op": ">=", "value": float(m.group(1))})
        if m := re.search(r"回撤[大于超过>=]+(\d+(?:\.\d+)?)", prompt):
            rules.append({"field": "drawdown_60d", "op": "<=", "value": -abs(float(m.group(1)))})

        # 若未命中任何特定关键词，提供稳健的默认多头趋势条件组合
        if not rules:
            rules = [
                {"field": "above_ma20", "op": "==", "value": 1},
                {"field": "ret_20d", "op": ">", "value": 0},
                {"field": "volume_ratio", "op": ">=", "value": 1.0},
            ]

        return {
            "name": f"语义选股：{prompt[:16]}",
            "explanation": f"已通过量化语法编译器解析为 {len(rules)} 条透明可编辑因子规则（逻辑：{logic}），可在下方微调后一键扫描与历史验证。",
            "dsl": {"logic": logic, "rules": rules},
            "parser_mode": "rule_compiler",
        }
