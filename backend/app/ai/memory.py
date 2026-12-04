"""本地反思记忆引擎（Reflective Memory · P1-4）。

无需外部向量数据库，纯本地检索 SQLite 中的三类真实历史反馈：
1. `TradeExecution` 已完结交易流水（同标的/同题材/同大盘阶段/同策略的真实胜率与盈亏）；
2. `TradeJournalEntry` 个人交易日志与错题本（高频失血 mistake_tag 与历史教训）；
3. `AiResearchReport` 已回填 T+5 收益的历史 AI 研报（识别同类情景下的历史误判教训）。

将召回的个性化教训实时注入多智能体多空对抗辩论、买前反冲动体检卡与 AI Copilot，
实现“交易执行 → 错题归因 → 下次出手前主动纠偏”的自进化闭环。
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from sqlalchemy import desc, select

from app.core.symbol import normalize_symbol
from app.storage.db import DatabaseManager
from app.storage.models import AiResearchReport, TradeExecution, TradeJournalEntry


class ReflectiveMemoryService:
    """基于本地账本、错题本与历史 AI 研报的零依赖反思记忆召回服务。"""

    def __init__(self, db: DatabaseManager | None) -> None:
        self._db = db

    async def recall_context(
        self,
        *,
        symbol: str = "",
        theme: str = "",
        market_stage: str = "",
        strategy_tag: str = "",
        max_lessons: int = 5,
    ) -> dict[str, Any]:
        """按标的、题材、大盘情绪阶段与策略标签检索最相关的历史教训与胜率画像。"""
        if self._db is None:
            return self._empty_result()

        std_sym = ""
        if symbol.strip():
            try:
                std_sym = normalize_symbol(symbol.strip()).standard
            except ValueError:
                std_sym = symbol.strip().upper()
        theme_kw = (theme or "").strip()
        stage_kw = (market_stage or "").strip()
        strat_kw = (strategy_tag or "").strip()

        async with self._db.session() as sess:
            exec_rows = (
                await sess.execute(
                    select(TradeExecution)
                    .where(TradeExecution.realized_pnl_pct.is_not(None))
                    .order_by(desc(TradeExecution.trade_date), desc(TradeExecution.id))
                    .limit(200)
                )
            ).scalars().all()
            journal_rows = (
                await sess.execute(
                    select(TradeJournalEntry)
                    .order_by(desc(TradeJournalEntry.trade_date), desc(TradeJournalEntry.id))
                    .limit(120)
                )
            ).scalars().all()
            report_rows = (
                await sess.execute(
                    select(AiResearchReport)
                    .where(AiResearchReport.ret_t5.is_not(None))
                    .order_by(desc(AiResearchReport.id))
                    .limit(120)
                )
            ).scalars().all()

        return self.build_memory_brief_deterministic(
            exec_rows=exec_rows,
            journal_rows=journal_rows,
            report_rows=report_rows,
            symbol=std_sym,
            theme=theme_kw,
            market_stage=stage_kw,
            strategy_tag=strat_kw,
            max_lessons=max_lessons,
        )

    @staticmethod
    def _empty_result() -> dict[str, Any]:
        return {
            "has_memory": False,
            "status": "pass",
            "matched_trade_stats": {
                "sample_count": 0,
                "win_rate_pct": None,
                "avg_pnl_pct": None,
                "total_pnl_yuan": 0.0,
            },
            "top_mistake_tags": [],
            "lessons": [],
            "risk_bias_warning": "",
            "personal_edge_note": "",
        }

    @classmethod
    def build_memory_brief_deterministic(
        cls,
        *,
        exec_rows: list[Any],
        journal_rows: list[Any],
        report_rows: list[Any],
        symbol: str = "",
        theme: str = "",
        market_stage: str = "",
        strategy_tag: str = "",
        max_lessons: int = 5,
    ) -> dict[str, Any]:
        """纯函数版反思记忆相关性召回与短板诊断（便于直接单测）。"""
        if not exec_rows and not journal_rows and not report_rows:
            return cls._empty_result()

        scored_lessons: list[tuple[float, dict[str, Any]]] = []
        matched_execs: list[Any] = []
        has_query_filter = bool(symbol or theme or market_stage or strategy_tag)

        # 1. 检索历史已完结交易流水
        for e in exec_rows:
            rel = 0.0
            match_tags: list[str] = []
            if symbol and str(e.symbol) == symbol:
                rel += 5.0
                match_tags.append("同标的")
            if market_stage and e.market_stage and market_stage in str(e.market_stage):
                rel += 2.5
                match_tags.append(f"同环境({e.market_stage})")
            if strategy_tag and e.strategy_tag and strategy_tag in str(e.strategy_tag):
                rel += 2.5
                match_tags.append(f"同策略({e.strategy_tag})")
            blob = f"{e.name or ''} {e.thesis or ''} {e.strategy_tag or ''}"
            if theme and len(theme) >= 2 and theme in blob:
                rel += 2.5
                match_tags.append(f"同题材({theme})")

            if rel > 0 or not has_query_filter:
                matched_execs.append(e)
            pnl_pct = float(e.realized_pnl_pct or 0.0)
            if rel > 0 and pnl_pct <= -2.5:
                scored_lessons.append(
                    (
                        rel + (2.0 if pnl_pct <= -5.0 else 1.0),
                        {
                            "source": "execution",
                            "trade_date": str(e.trade_date),
                            "severity": "danger" if pnl_pct <= -5.0 else "warn",
                            "match_basis": "·".join(match_tags) or "历史流水",
                            "summary": (
                                f"{e.trade_date} {e.name or e.symbol}（{e.strategy_tag or '常规'} / {e.market_stage or '未标环境'}）"
                                f"平仓亏 {pnl_pct:+.1f}%（{float(e.realized_pnl_yuan or 0.0):+.0f}元）"
                                + (f"，原逻辑：{e.thesis[:40]}" if e.thesis else "")
                            ),
                        },
                    )
                )

        # 2. 检索个人错题本与交易日志（统计高频亏损 mistake_tag）
        tag_losses: dict[str, list[float]] = defaultdict(list)
        for j in journal_rows:
            jpnl = float(j.pnl_pct) if j.pnl_pct is not None else None
            mtag = str(j.mistake_tag or "").strip()
            if mtag and mtag != "严守纪律" and jpnl is not None and jpnl < 0:
                tag_losses[mtag].append(jpnl)

            rel = 0.0
            match_tags = []
            if symbol and str(j.symbol) == symbol:
                rel += 5.0
                match_tags.append("同标的错题")
            j_blob = f"{j.name or ''} {j.reflection or ''} {j.next_plan or ''} {mtag}"
            if theme and len(theme) >= 2 and theme in j_blob:
                rel += 2.5
                match_tags.append(f"同题材({theme})")
            if market_stage and market_stage in j_blob:
                rel += 2.0
                match_tags.append(f"同环境({market_stage})")

            if (rel > 0 or (jpnl is not None and jpnl <= -4.0)) and (j.reflection or mtag):
                boost = 1.8 if (jpnl is not None and jpnl <= -3.0) else 0.5
                scored_lessons.append(
                    (
                        rel + boost,
                        {
                            "source": "journal",
                            "trade_date": str(j.trade_date),
                            "severity": "danger" if (jpnl is not None and jpnl <= -5.0) else "warn",
                            "match_basis": "·".join(match_tags) or f"高频错题({mtag or '复盘'})",
                            "summary": (
                                f"{j.trade_date} {j.name or j.symbol or '复盘'} [{mtag or '交易日志'}]"
                                + (f" ({jpnl:+.1f}%)" if jpnl is not None else "")
                                + f"：{str(j.reflection or j.next_plan)[:68]}"
                            ),
                        },
                    )
                )

        top_mistake_tags = [
            {
                "tag": tag,
                "count": len(vals),
                "avg_pnl_pct": round(sum(vals) / len(vals), 2),
            }
            for tag, vals in sorted(
                tag_losses.items(),
                key=lambda kv: (len(kv[1]), abs(sum(kv[1]))),
                reverse=True,
            )[:4]
        ]

        # 3. 检索历史 AI 辩论研报中的 T+5 误判案例（防止 AI 重复相同盲区）
        for r in report_rows:
            rt5 = float(r.ret_t5) if r.ret_t5 is not None else None
            if rt5 is None:
                continue
            stance = "neutral"
            rep_stage = ""
            try:
                dj = json.loads(r.dossier_json or "{}")
                if isinstance(dj, dict):
                    stance = str(dj.get("stance") or "neutral")
                    rep_stage = str(dj.get("sentiment_stage") or "")
            except json.JSONDecodeError:
                pass

            rel = 0.0
            match_tags = []
            if symbol and str(r.symbol) == symbol:
                rel += 5.0
                match_tags.append("同标的研报")
            if market_stage and rep_stage and market_stage in rep_stage:
                rel += 2.0
                match_tags.append(f"同环境({rep_stage})")

            if rel > 0 and stance == "bullish" and rt5 <= -3.0:
                scored_lessons.append(
                    (
                        rel + 2.2,
                        {
                            "source": "ai_report",
                            "trade_date": str(r.trade_date),
                            "severity": "warn",
                            "match_basis": "·".join(match_tags),
                            "summary": (
                                f"{r.trade_date} AI 曾对 {r.name or r.symbol} 给出【{r.verdict}】偏多结论，"
                                f"但 T+5 实际回撤 {rt5:+.1f}%，本次需重点核验量价承接与证伪止损位"
                            ),
                        },
                    )
                )

        # 4. 聚合匹配交易统计与风险偏误警示
        sample_cnt = len(matched_execs)
        win_rate: float | None = None
        avg_pnl: float | None = None
        total_pnl_yuan = 0.0
        if sample_cnt > 0:
            wins = sum(1 for e in matched_execs if float(e.realized_pnl_pct or 0.0) > 0)
            win_rate = round(wins / sample_cnt * 100.0, 1)
            avg_pnl = round(
                sum(float(e.realized_pnl_pct or 0.0) for e in matched_execs) / sample_cnt, 2
            )
            total_pnl_yuan = round(
                sum(float(e.realized_pnl_yuan or 0.0) for e in matched_execs), 2
            )

        risk_bias_warning = ""
        personal_edge_note = ""
        status = "pass"
        if sample_cnt >= 4 and win_rate is not None and win_rate < 30.0 and (avg_pnl or 0.0) <= -2.5:
            status = "block"
            risk_bias_warning = (
                f"历史高危失血场景：同类情景近 {sample_cnt} 笔交易胜率仅 {win_rate:.0f}%"
                f"（均亏 {avg_pnl:+.1f}% / 累计 {total_pnl_yuan:+.0f} 元），强烈建议缩仓或放弃。"
            )
        elif sample_cnt >= 2 and win_rate is not None and win_rate < 45.0 and (avg_pnl or 0.0) < 0:
            status = "warn"
            risk_bias_warning = (
                f"历史偏弱情景提醒：同类情景 {sample_cnt} 笔胜率 {win_rate:.0f}%"
                f"（均盈亏 {avg_pnl:+.1f}%），建议严格等待低吸买点并收紧止损。"
            )
        elif any(item[1]["source"] == "ai_report" for item in scored_lessons):
            status = "warn"
            risk_bias_warning = "历史上 AI 对该标的/同类环境曾出现看多 T+5 回撤误判，请重点核对空头证伪条件。"
        elif sample_cnt >= 3 and win_rate is not None and win_rate >= 60.0 and (avg_pnl or 0.0) > 0:
            personal_edge_note = (
                f"个人优势舒适区：历史同类情景 {sample_cnt} 笔胜率 {win_rate:.0f}%（均盈 {avg_pnl:+.1f}%）。"
            )

        scored_lessons.sort(key=lambda x: x[0], reverse=True)
        # 多源去冗多样性挑选：优先为每种非空反馈源（流水 / 错题本 / AI研报误判）保留最高分 1 条，再按总分补齐
        limit_n = max(1, int(max_lessons))
        picked_idx: set[int] = set()
        top_lessons: list[dict[str, Any]] = []
        for src_kind in ("journal", "ai_report", "execution"):
            for idx_s, (_, item) in enumerate(scored_lessons):
                if item["source"] == src_kind and idx_s not in picked_idx:
                    picked_idx.add(idx_s)
                    top_lessons.append(item)
                    break
        for idx_s, (_, item) in enumerate(scored_lessons):
            if len(top_lessons) >= limit_n:
                break
            if idx_s not in picked_idx:
                picked_idx.add(idx_s)
                top_lessons.append(item)
        top_lessons = top_lessons[:limit_n]

        return {
            "has_memory": bool(top_lessons or sample_cnt > 0 or top_mistake_tags),
            "status": status,
            "matched_trade_stats": {
                "sample_count": sample_cnt,
                "win_rate_pct": win_rate,
                "avg_pnl_pct": avg_pnl,
                "total_pnl_yuan": total_pnl_yuan,
            },
            "top_mistake_tags": top_mistake_tags,
            "lessons": top_lessons,
            "risk_bias_warning": risk_bias_warning,
            "personal_edge_note": personal_edge_note,
        }
