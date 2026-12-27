"""独立「华尔街全球宏观 AI 投委会（Macro IC）」7 节点多空辩论引擎。

核心设计（与 AlphaPulse Grounded-First 架构一脉相承）：
1. **严格确定性事实底座**：全部推理基于 `GlobalMacroEngine.get_overview()` 产出的真实 DuckDB 时序与实时跨资产锚点，严禁编造宏观读数或政策利率；
2. **7 节点华尔街投委会 DAG**：
   - 第一阶段（4 位并行宏观专家）：
     1) 全球流动性与联储管道分析师（Liquidity & Plumbing Strategist）
     2) 央行货币政策与利率曲线分析师（Rates & Central Bank Strategist）
     3) 经济周期、通胀与信用风险分析师（Cycle & Credit Strategist）
     4) 跨境资金流与全球股市配置分析师（Flows & Equity Strategist）
   - 第二阶段（多空交锋）：
     5) 全球 Risk-On 进攻派策略师（Macro Bull）
     6) 华尔街尾部风险风控官（Macro Bear / Tail-Risk）
   - 第三阶段（CIO 终审裁决）：
     7) 全球宏观投委会首席策略官（Global CIO）——输出结构化《全球宏观与股市配置策略书》；
3. **零 Key 100% 可用降级**：未配置 LLM 或启用极速量化模式时，无缝切换为确定性量化规则专家合成，确保任意环境开箱即用。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from loguru import logger
from sqlalchemy import desc, select

from app.ai.agents import DISCLAIMER, extract_structured_verdict
from app.ai.gateway import LLMGatewayService
from app.core.calendar import CN_TZ
from app.engines.global_macro import GlobalMacroEngine
from app.storage.db import DatabaseManager
from app.storage.models import GlobalMacroICReport


def _fmt_opt(val: Any, suffix: str = "") -> str:
    if val is None or val == "":
        return "待同步"
    return f"{val}{suffix}"


class GlobalMacroICService:
    """独立的华尔街全球宏观 AI 投委会（Macro IC）流式辩论编排服务。"""

    def __init__(
        self,
        llm_gateway: LLMGatewayService,
        global_macro_engine: GlobalMacroEngine,
        *,
        db: DatabaseManager | None = None,
    ) -> None:
        self._llm = llm_gateway
        self._macro = global_macro_engine
        self._db = db

    async def stream_macro_ic_debate(
        self,
        *,
        focus_question: str = "",
        tier: Literal["default", "fast", "reasoning"] = "default",
        use_llm: bool = True,
    ) -> AsyncIterator[dict[str, Any]]:
        """以 SSE 事件流依次输出全球宏观四维专家报告、多空交锋与 CIO 终审配置策略书。"""
        yield {
            "type": "stage",
            "stage": "gathering",
            "message": "正在聚合全球流动性管道、央行利率曲线、增长通胀四象限与跨市场资金流事实底座...",
        }

        overview = await self._macro.get_overview(include_live_anchors=True, auto_bootstrap=True)
        banner = overview.get("banner") or {}
        playbook = overview.get("playbook") or {}

        yield {
            "type": "dossier",
            "as_of": overview.get("as_of"),
            "data_mode": overview.get("data_mode"),
            "data_mode_label": overview.get("data_mode_label"),
            "liquidity_signal": banner.get("liquidity_signal"),
            "cycle_quadrant_label": banner.get("cycle_quadrant_label"),
            "dollar_smile_label": banner.get("dollar_smile_label"),
            "risk_temperature": banner.get("risk_temperature"),
            "black_swan_count": len(overview.get("black_swan_alerts") or []),
            "total_nodes": 9 if use_llm else 7,
        }

        specialists: list[tuple[str, str, str]] = [
            (
                "liquidity_strategist",
                "全球流动性与联储管道分析师",
                "剖析美元净流动性(WALCL-TGA-RRP)、银行准备金与管道压力、G4扩表脉冲及中国社融/M1-M2剪刀差",
            ),
            (
                "rates_strategist",
                "央行货币政策与利率曲线分析师",
                "剖析全球央行降息/加息扩散度、美债10Y实际利率/通胀预期/期限溢价拆解与收益率曲线形态含义",
            ),
            (
                "cycle_credit_strategist",
                "经济周期、通胀与信用风险分析师",
                "剖析桥水增长-通胀四象限定位、萨姆规则、SLOOS银行信贷、HY/IG利差、NFCI与美国财政债务压力",
            ),
            (
                "flows_equity_strategist",
                "跨境资金流与全球股市配置分析师",
                "剖析美元微笑定位、跨境资金流向对美/欧/日/新兴/港/A股及黄金国债的传导与国内外共振状态",
            ),
        ]

        yield {
            "type": "stage",
            "stage": "analysts",
            "message": "4 位华尔街全球宏观专职策略师正在并发拆解确定性数据底座...",
        }

        analyst_reports: dict[str, str] = {}
        node_records: list[dict[str, Any]] = []

        async def _run_specialist(role_id: str, role_name: str, mandate: str) -> tuple[str, str, str, str]:
            fallback = self._deterministic_specialist(role_id, overview)
            if not use_llm:
                return role_id, role_name, fallback, "quant"
            sliced = self._slice_overview(role_id, overview)
            if focus_question.strip():
                sliced["user_focus_question"] = focus_question.strip()
            text, mode = await self._call_llm_safe(
                node_id=f"macro.{role_id}", system_prompt=(
                    f"你是华尔街顶级买方投委会的【{role_name}】，职责：{mandate}。\n"
                    "纪律：1) 严格只引用输入 JSON 中真实存在的数值，若某项为 null 则明确说明暂缺，绝不编造；"
                    "2) 用 3-4 条高信息密度中文要点输出，直接点出对风险资产与股市的因果传导，控制在 220 字以内。"
                ),
                user_content=json.dumps(sliced, ensure_ascii=False),
                fallback=fallback,
                tier="fast" if tier == "default" else tier,
            )
            return role_id, role_name, text, mode

        for coro in asyncio.as_completed([_run_specialist(r, n, m) for r, n, m in specialists]):
            rid, rname, content, mode = await coro
            analyst_reports[rid] = content
            rec = {
                "phase": "analyst",
                "role_id": rid,
                "role_name": rname,
                "mode": mode,
                "content": content,
            }
            node_records.append(rec)
            yield {
                "type": "agent_report",
                **rec,
            }

        yield {
            "type": "stage",
            "stage": "debate",
            "message": "Risk-On 进攻派策略师 与 尾部风险风控官 正在展开全球多空对抗辩论...",
        }

        debate_ctx = {
            "banner": banner,
            "black_swan_alerts": overview.get("black_swan_alerts") or [],
            "top_assets": (playbook.get("tier1_global_matrix") or [])[:5],
            "weak_assets": (playbook.get("tier1_global_matrix") or [])[-3:],
            "specialist_notes": analyst_reports,
            "user_focus_question": focus_question.strip(),
        }

        bull_fb = self._deterministic_bull(overview)
        bear_fb = self._deterministic_bear(overview)

        async def _run_debater(
            role_id: str, role_name: str, stance_prompt: str, fallback: str
        ) -> tuple[str, str, str, str]:
            if not use_llm:
                return role_id, role_name, fallback, "quant"
            text, mode = await self._call_llm_safe(
                node_id=f"macro.{role_id}", system_prompt=stance_prompt,
                user_content=json.dumps(debate_ctx, ensure_ascii=False),
                fallback=fallback,
                tier=tier,
            )
            return role_id, role_name, text, mode

        bull_task = _run_debater(
            "macro_bull",
            "全球 Risk-On 进攻派策略师",
            (
                "你是华尔街投委会的【全球 Risk-On 进攻派策略师】。基于给定宏观事实，深挖潜在的全球流动性顺风、"
                "估值赔率、降息预期与资金外溢机会，指出最值得超配的 2-3 个全球股市/大类资产及催化条件。"
                "严禁虚构数据，输出 3 条精炼中文论据（220 字内）。"
            ),
            bull_fb,
        )
        bear_task = _run_debater(
            "macro_bear",
            "华尔街尾部风险风控官",
            (
                "你是华尔街投委会的【尾部风险风控官】。基于给定宏观事实，重点拷问潜在的流动性抽水、实际利率冲击、"
                "信用利差扩大、衰退非线性拐点与汇率/套息踩踏风险，给出最需回避的脆弱资产与风控红线。"
                "严禁虚构数据，输出 3 条精炼中文警示（220 字内）。"
            ),
            bear_fb,
        )

        from app.ai.runtime import PromptRegistry, SharedBlackboard
        board = SharedBlackboard(topic="macro", facts=debate_ctx)
        debate_reports: dict[str, str] = {}
        for coro in asyncio.as_completed([bull_task, bear_task]):
            rid, rname, content, mode = await coro
            debate_reports[rid] = content
            if mode == "llm":
                board.post_claim(rid, content)
            rec = {
                "phase": "debate",
                "role_id": rid,
                "role_name": rname,
                "mode": mode,
                "content": content,
            }
            node_records.append(rec)
            yield {
                "type": "agent_report",
                **rec,
            }

        if len(board.claims) == 2:
            yield {"type": "stage", "stage": "rebuttal", "message": "宏观多空双方正在交叉核对首轮论据"}
            context = json.dumps({"facts": board.facts, "claims": board.claims}, ensure_ascii=False)
            sides = [("macro_bull", "宏观进攻派", "宏观风控官"), ("macro_bear", "宏观风控官", "宏观进攻派")]
            answers = await asyncio.gather(*(self._call_llm_safe(
                node_id=f"macro.{role}.rebuttal", system_prompt=PromptRegistry.build_rebuttal_prompt(title=title, opponent_title=opponent),
                user_content=context, fallback="", tier=tier,
            ) for role, title, opponent in sides))
            for (role, title, _), (text, mode) in zip(sides, answers, strict=True):
                if mode != "llm" or not text:
                    continue
                board.post_rebuttal(role, text)
                rec = dict(phase="rebuttal", role_id=role + "_rebuttal", role_name=title + "复核", mode=mode, content=text)
                node_records.append(rec)
                yield {"type": "agent_report", **rec}

        yield {
            "type": "stage",
            "stage": "verdict",
            "message": "全球宏观首席策略官（Global CIO）正在综合多空论点，签发配置策略书...",
        }

        cio_fb, fb_verdict = self._deterministic_cio_verdict(overview)
        if not use_llm:
            cio_raw, cio_mode = cio_fb, "quant"
        else:
            cio_ctx = {
                "as_of": overview.get("as_of"),
                "data_mode_label": overview.get("data_mode_label"),
                "banner": banner,
                "playbook": playbook,
                "black_swan_alerts": overview.get("black_swan_alerts") or [],
                "rebuttals": board.rebuttals,
                "bull_case": debate_reports.get("macro_bull", ""),
                "bear_case": debate_reports.get("macro_bear", ""),
                "user_focus_question": focus_question.strip(),
            }
            cio_raw, cio_mode = await self._call_llm_safe(
                node_id="macro.cio", system_prompt=(
                    "你是华尔街顶级买方基金的【全球宏观首席策略官（Global CIO）】。\n"
                    "请综合多空双方论据与确定性宏观数据，签发一份专业、前瞻、可落地的《全球宏观与股市配置策略书》（Markdown 格式，500字以内）：\n"
                    "必须包含四个小节：\n"
                    "### 综合定性（用【...】给出核心大类配置基调，如【全球顺风偏多】【防御均衡控仓】【滞胀避险优先】）\n"
                    "### 全球股市与大类资产顺逆风排序（覆盖美股/欧日/新兴/港股/A股/黄金/债券）\n"
                    "### 港A股与国内全天候 ETF 落地建议（明确风格倾斜与内外共振结论）\n"
                    "### 核心风险与量化证伪红线（给出 2-3 条明确的观察阈值）\n"
                    "并在文末另起一行附机器标签：`<!-- VERDICT: {\"verdict\":\"...\",\"stance\":\"bullish|neutral|avoid\",\"confidence\":75} -->`。\n"
                    "严禁编造任何未提供的宏观数值。"
                ),
                user_content=json.dumps(cio_ctx, ensure_ascii=False),
                fallback=cio_fb,
                tier="reasoning" if tier == "reasoning" else "default",
            )

        clean_md, structured = extract_structured_verdict(cio_raw, fb_verdict)
        final_md = f"{clean_md}\n\n---\n*{DISCLAIMER}*"
        done_ts = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")

        verdict_rec = {
            "phase": "verdict",
            "role_id": "global_cio",
            "role_name": "全球宏观首席策略官 (Global CIO)",
            "mode": cio_mode,
            "content": final_md,
            "structured_verdict": structured,
        }
        node_records.append(verdict_rec)

        report_id = await self._archive_report(
            as_of=done_ts,
            focus_question=focus_question.strip(),
            verdict=str(structured.get("verdict") or ""),
            stance=str(structured.get("stance") or "neutral"),
            confidence=structured.get("confidence"),
            engine_mode=cio_mode,
            overview=overview,
            report_md=final_md,
            nodes=node_records,
        )

        yield {
            "type": "agent_report",
            **verdict_rec,
        }
        yield {
            "type": "done",
            "as_of": done_ts,
            "report_id": report_id,
            "verdict": structured["verdict"],
            "stance": structured["stance"],
            "confidence": structured["confidence"],
            "mode": cio_mode,
        }

    # =========================================================================
    # 研报归档持久化与历史策略书管理（Phase 3）
    # =========================================================================
    async def _archive_report(
        self,
        *,
        as_of: str,
        focus_question: str,
        verdict: str,
        stance: str,
        confidence: int | None,
        engine_mode: str,
        overview: dict[str, Any],
        report_md: str,
        nodes: list[dict[str, Any]],
    ) -> int | None:
        if self._db is None:
            return None
        banner = overview.get("banner") or {}
        try:
            async with self._db.session() as sess:
                row = GlobalMacroICReport(
                    as_of=as_of[:32],
                    focus_question=focus_question[:500],
                    verdict=verdict[:96],
                    stance=stance[:24],
                    confidence=int(confidence) if confidence is not None else None,
                    engine_mode=engine_mode[:24],
                    data_mode=str(overview.get("data_mode") or "")[:32],
                    quadrant_label=str(banner.get("cycle_quadrant_label") or "")[:96],
                    open_rai_score=(
                        float(banner["open_rai_score"])
                        if banner.get("open_rai_score") is not None
                        else None
                    ),
                    risk_temperature=(
                        float(banner["risk_temperature"])
                        if banner.get("risk_temperature") is not None
                        else None
                    ),
                    report_md=report_md,
                    nodes_json=json.dumps(nodes, ensure_ascii=False),
                )
                sess.add(row)
                await sess.commit()
                await sess.refresh(row)
                return int(row.id)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"归档全球宏观 AI 投委会研报跳过: {exc}")
            return None

    async def list_archived_reports(self, limit: int = 20) -> list[dict[str, Any]]:
        """按时间倒序列出已归档的全球宏观 AI 投委会历史策略书摘要。"""
        if self._db is None:
            return []
        async with self._db.session() as sess:
            rows = (
                await sess.execute(
                    select(GlobalMacroICReport)
                    .order_by(desc(GlobalMacroICReport.id))
                    .limit(max(1, min(int(limit), 60)))
                )
            ).scalars().all()
        out: list[dict[str, Any]] = []
        for r in rows:
            created_str = (
                r.created_at.replace(tzinfo=UTC).astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
                if r.created_at
                else r.as_of
            )
            out.append(
                {
                    "id": int(r.id),
                    "as_of": r.as_of or created_str,
                    "focus_question": r.focus_question,
                    "verdict": r.verdict,
                    "stance": r.stance,
                    "confidence": r.confidence,
                    "engine_mode": r.engine_mode,
                    "data_mode": r.data_mode,
                    "quadrant_label": r.quadrant_label,
                    "open_rai_score": r.open_rai_score,
                    "risk_temperature": r.risk_temperature,
                    "created_at": created_str,
                }
            )
        return out

    async def get_archived_report(self, report_id: int) -> dict[str, Any] | None:
        """读取单篇已归档全球宏观 AI 投委会策略书完整 7 节点内容。"""
        if self._db is None:
            return None
        async with self._db.session() as sess:
            row = await sess.scalar(select(GlobalMacroICReport).where(GlobalMacroICReport.id == int(report_id)))
        if row is None:
            return None
        try:
            nodes = json.loads(row.nodes_json or "[]")
            if not isinstance(nodes, list):
                nodes = []
        except Exception:  # noqa: BLE001
            nodes = []
        return {
            "id": int(row.id),
            "as_of": row.as_of,
            "created_at": row.created_at.isoformat() if row.created_at else "",
            "focus_question": row.focus_question,
            "verdict": row.verdict,
            "stance": row.stance,
            "confidence": row.confidence,
            "engine_mode": row.engine_mode,
            "data_mode": row.data_mode,
            "quadrant_label": row.quadrant_label,
            "open_rai_score": row.open_rai_score,
            "risk_temperature": row.risk_temperature,
            "report_md": row.report_md,
            "nodes": nodes,
        }

    async def delete_archived_report(self, report_id: int) -> bool:
        """删除指定归档的全球宏观 AI 投委会研报。"""
        if self._db is None:
            return False
        async with self._db.session() as sess:
            row = await sess.scalar(select(GlobalMacroICReport).where(GlobalMacroICReport.id == int(report_id)))
            if row is None:
                return False
            await sess.delete(row)
            await sess.commit()
            return True

    async def _call_llm_safe(
        self,
        *,
        system_prompt: str,
        user_content: str,
        fallback: str,
        node_id: str = "macro.cio",
        tier: Literal["default", "fast", "reasoning"] = "default",
    ) -> tuple[str, str]:
        from app.ai.runtime import run_analyst

        return await run_analyst(
            self._llm, node_id, system_prompt=system_prompt, user_content=user_content,
            fallback=fallback, tier=tier, max_tokens=900,
        )

    def _slice_overview(self, role_id: str, ov: dict[str, Any]) -> dict[str, Any]:
        if role_id == "liquidity_strategist":
            liq = dict(ov.get("liquidity") or {})
            if isinstance(liq.get("usd_net_liquidity"), dict):
                liq["usd_net_liquidity"] = {k: v for k, v in liq["usd_net_liquidity"].items() if k != "history"}
            if isinstance(liq.get("china_credit_pulse"), dict):
                liq["china_credit_pulse"] = {k: v for k, v in liq["china_credit_pulse"].items() if k != "history"}
            return {"as_of": ov.get("as_of"), "data_mode": ov.get("data_mode"), "liquidity": liq}
        if role_id == "rates_strategist":
            rates = dict(ov.get("rates") or {})
            if isinstance(rates.get("us10y_decomposition"), dict):
                rates["us10y_decomposition"] = {k: v for k, v in rates["us10y_decomposition"].items() if k != "history"}
            return {"as_of": ov.get("as_of"), "rates": rates}
        if role_id == "cycle_credit_strategist":
            cr = dict(ov.get("cycle_risk") or {})
            if isinstance(cr.get("quadrant"), dict):
                cr["quadrant"] = {k: v for k, v in cr["quadrant"].items() if k != "trajectory"}
            if isinstance(cr.get("open_rai"), dict):
                cr["open_rai"] = {k: v for k, v in cr["open_rai"].items() if k != "history"}
            if isinstance(cr.get("oecd_cli"), dict):
                cr["oecd_cli"] = {k: v for k, v in cr["oecd_cli"].items() if k != "history"}
            return {
                "as_of": ov.get("as_of"),
                "cycle_risk": cr,
                "black_swan_alerts": ov.get("black_swan_alerts") or [],
            }
        fp = dict(ov.get("flows_positioning") or {})
        return {
            "as_of": ov.get("as_of"),
            "dollar_smile": (ov.get("cycle_risk") or {}).get("dollar_smile"),
            "open_rai_score": ((ov.get("cycle_risk") or {}).get("open_rai") or {}).get("score"),
            "yen_carry_fragility": fp.get("yen_carry_fragility"),
            "cot_positioning": (fp.get("cot_positioning") or [])[:11],
            "cross_asset_ratios": fp.get("cross_asset_ratios") or [],
            "global_etf_flows": (fp.get("global_etf_flows") or [])[:8],
            "cross_asset_anchors": ov.get("cross_asset_anchors") or [],
            "playbook": ov.get("playbook") or {},
        }

    def _deterministic_specialist(self, role_id: str, ov: dict[str, Any]) -> str:
        liq = ov.get("liquidity") or {}
        rates = ov.get("rates") or {}
        cr = ov.get("cycle_risk") or {}
        pb = ov.get("playbook") or {}

        if role_id == "liquidity_strategist":
            usd = liq.get("usd_net_liquidity") or {}
            cn = liq.get("china_credit_pulse") or {}
            lines = [f"- **全球流动性定性**：{liq.get('signal', '待同步')}（扩表央行 {liq.get('cb_expanding_count', 0)}/{liq.get('cb_tracked_count', 0)} 家）。"]
            if usd.get("available"):
                lines.append(
                    f"- **美元净流动性管道**：最新 {usd.get('net_liquidity_b')}B USD（总资产 {usd.get('fed_assets_b')}B − TGA {usd.get('tga_b')}B − RRP {usd.get('rrp_b')}B），"
                    f"近 13 周变动 {usd.get('delta_13w_b') or 0:+.1f}B，管道状态 `{usd.get('plumbing_stress_level')}`。"
                )
            else:
                lines.append("- **美元净流动性管道**：当前运行于无代理国内直连底座，联储周度 WALCL/TGA 尚未同步（可随时配置独立代理或在可直连网络点同步）。")
            if cn.get("m2_yoy") is not None:
                lines.append(
                    f"- **中国信用脉冲**：M2 同比 {cn.get('m2_yoy')}%，M1 同比 {cn.get('m1_yoy')}%，M1-M2 剪刀差 {cn.get('m1_m2_scissors')}%，"
                    f"1Y/5Y LPR {cn.get('lpr_1y')}% / {cn.get('lpr_5y')}%。"
                )
            return "\n".join(lines)

        if role_id == "rates_strategist":
            sp = rates.get("spreads") or {}
            dec = rates.get("us10y_decomposition") or {}
            crg = rates.get("curve_regime") or {}
            cbd = rates.get("cb_diffusion") or {}
            fw = rates.get("fedwatch") or {}
            lines = [
                f"- **全球央行周期**：{cbd.get('label', '待同步')}。",
                f"- **美中收益率与利差**：美债 10Y `{_fmt_opt(dec.get('nominal_10y'), '%')}`、中债 10Y `{_fmt_opt((rates.get('cn_curve') or {}).get('10Y'), '%')}`，中美 10Y 利差 `{_fmt_opt(sp.get('cn_us_10y_spread_bp'), 'bp')}`，美债 2s10s `{_fmt_opt(sp.get('us_2s10s_bp'), 'bp')}`。",
                f"- **曲线形态与三因子**：当前曲线呈「{crg.get('label')}」——{crg.get('implication')}；10Y TIPS 实际利率 `{_fmt_opt(dec.get('real_10y_tips'), '%')}`、盈亏平衡通胀 `{_fmt_opt(dec.get('breakeven_10y'), '%')}`。",
            ]
            if fw.get("available"):
                lines.append(
                    f"- **自研 FedWatch 隐含路径**：当前基准 `{_fmt_opt(fw.get('current_rate'), '%')}` → 未来 8 次会议终端预期 `{_fmt_opt(fw.get('terminal_rate'), '%')}`（累计 `{_fmt_opt(fw.get('cum_12m_change_bp'), 'bp')}`），{fw.get('repricing_label')}。"
                )
            return "\n".join(lines)

        if role_id == "cycle_credit_strategist":
            q = cr.get("quadrant") or {}
            rc = cr.get("recession_credit_radar") or {}
            rai = cr.get("open_rai") or {}
            alerts = ov.get("black_swan_alerts") or []
            lines = [
                f"- **桥水增长-通胀四象限**：当前位于「{q.get('label')}」（增长分 {_fmt_opt(q.get('growth_score'))} / 通胀分 {_fmt_opt(q.get('inflation_score'))}）。",
                f"- **风险与 Open-RAI 雷达**：综合风险温度 `{cr.get('risk_temperature')}/100`；Open-RAI `{_fmt_opt(rai.get('score'))}`（{rai.get('regime_label', '待同步')}）；CBOE VIX `{_fmt_opt(rc.get('vix'))}`、HY OAS `{_fmt_opt(rc.get('hy_oas_pct'), '%')}`、萨姆规则 `{_fmt_opt(rc.get('sahm_rule'), 'pp')}`。",
                f"- **黑天鹅监测**：当前触发 {len(alerts)} 项宏观黑天鹅预警。" + (f" 首要警报：{alerts[0]['title']}。" if alerts else " 暂未触发极端系统性黑天鹅红线。"),
            ]
            return "\n".join(lines)

        ds = cr.get("dollar_smile") or {}
        mat = pb.get("tier1_global_matrix") or []
        top2 = "、".join(f"{x['name']}({x['score']:+.0f})" for x in sorted(mat, key=lambda i: i["score"], reverse=True)[:2])
        bot2 = "、".join(f"{x['name']}({x['score']:+.0f})" for x in sorted(mat, key=lambda i: i["score"])[:2])
        cross = pb.get("a_share_cross_verification") or {}
        fp = ov.get("flows_positioning") or {}
        yc = fp.get("yen_carry_fragility") or {}
        crowded = [
            f"{c['market_name']}({c['crowding_tag']}·52W {c['cot_pctile_52w']}%)"
            for c in (fp.get("cot_positioning") or [])
            if c.get("crowding_tag") in ("极端拥挤多头", "极端拥挤空头")
        ]
        lines = [
            f"- **美元微笑与资金流向**：当前处于「{ds.get('label')}」（美元参考 `{_fmt_opt(ds.get('dxy_price'))}`），{ds.get('description')}",
            f"- **聪明钱 COT 与日元套息**：日元套息脆弱度 `{_fmt_opt(yc.get('score'), '/100')}`（{yc.get('label', '待评估')}）；"
            + (f"极端拥挤合约：{'、'.join(crowded[:3])}。" if crowded else "CFTC 主要合约暂未出现极端单边拥挤踩踏。"),
            f"- **全球股市顺逆风分化**：相对顺风资产为 {top2 or '均衡'}；相对逆风资产为 {bot2 or '无显著单边'}；{cross.get('diagnosis', '待评估')}",
        ]
        return "\n".join(lines)

    def _deterministic_bull(self, ov: dict[str, Any]) -> str:
        pb = ov.get("playbook") or {}
        opps = pb.get("opportunities") or []
        lines = ["- **顺周期/流动性做多核心逻辑**："]
        for item in opps[:3]:
            lines.append(f"- **{item['title']}**：{item['logic']}。")
        return "\n".join(lines)

    def _deterministic_bear(self, ov: dict[str, Any]) -> str:
        pb = ov.get("playbook") or {}
        risks = pb.get("risks") or []
        alerts = ov.get("black_swan_alerts") or []
        lines: list[str] = []
        for a in alerts[:2]:
            lines.append(f"- **【{a['severity']} 活跃黑天鹅】{a['title']}**（{a['metric']}）：{a['impact']}")
        for r in risks[: max(1, 3 - len(lines))]:
            lines.append(f"- **{r['title']}**：{r['logic']}（证伪线：{r['falsification']}）。")
        return "\n".join(lines)

    def _deterministic_cio_verdict(self, ov: dict[str, Any]) -> tuple[str, str]:
        cr = ov.get("cycle_risk") or {}
        pb = ov.get("playbook") or {}
        risk_temp = float(cr.get("risk_temperature") or 45.0)
        alerts = ov.get("black_swan_alerts") or []
        has_p0 = any(a.get("severity") == "P0" for a in alerts)

        if has_p0 or risk_temp >= 72.0:
            verdict_tag, stance, conf = "全球防御控仓·警惕尾部冲击", "avoid", 78
        elif risk_temp <= 36.0 and (ov.get("liquidity") or {}).get("regime") in ("expanding", "cn_easing"):
            verdict_tag, stance, conf = "全球顺风偏多·积极把握核心资产", "bullish", 74
        else:
            verdict_tag, stance, conf = "宏观结构分化·均衡配置精选主线", "neutral", 68

        mat = sorted(pb.get("tier1_global_matrix") or [], key=lambda x: x["score"], reverse=True)
        rank_lines = "\n".join(
            f"- **{x['name']}**：{x['stance']}（评分 `{x['score']:+.0f}`）— {x['driver']}"
            for x in mat[:6]
        )
        style_lines = "\n".join(
            f"- **{s['style']}**（`{s['etf']}`）：**{s['bias']}** — {s['rationale']}"
            for s in (pb.get("tier2_a_share_styles") or [])
        )
        risk_lines = "\n".join(
            f"- **{r['title']}** | 证伪条件：{r['falsification']}"
            for r in (pb.get("risks") or [])[:3]
        )
        cross = (pb.get("a_share_cross_verification") or {}).get("diagnosis") or ""
        md = (
            f"### 综合定性\n"
            f"【{verdict_tag}】{pb.get('cio_headline', '')}\n\n"
            f"### 全球股市与大类资产顺逆风排序\n{rank_lines}\n\n"
            f"### 港A股与国内全天候 ETF 落地建议\n{style_lines}\n- **内外共振诊断**：{cross}\n\n"
            f"### 核心风险与量化证伪红线\n{risk_lines}\n"
            f'<!-- VERDICT: {{"verdict":"{verdict_tag}","stance":"{stance}","confidence":{conf}}} -->'
        )
        return md, verdict_tag
