from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Any

from loguru import logger
from sqlalchemy import desc, select

from app.ai.llm_config import ModelTier
from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import normalize_symbol
from app.engines.screener import DSL_FIELD_CATALOG
from app.storage.models import AiResearchReport

from .agents_common import DISCLAIMER, classify_verdict_stance


class MultiAgentResearchServiceCalibrationMixin:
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

        async with self._db.read_session() as sess:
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

        async with self._db.read_session() as sess:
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

        q_map: dict[str, float] = {}
        if self._router is not None:
            try:
                quotes, _ = await self._router.fetch_spot_quotes(list({r.symbol for r in rows}))
                q_map = {q.symbol: q.price for q in quotes if q.price > 0}
            except Exception:  # noqa: BLE001
                pass

        # 批量读取锚定日与最新日复权因子，确保「最新价/区间表现」准确反映分红除息后的含息总收益
        completed = trading_calendar.latest_completed_trading_day()
        anchor_map: dict[int, date | None] = {
            r.id: self._resolve_anchor_trading_day(r.trade_date) for r in rows
        }
        anchor_bars: dict[tuple[str, str], tuple[float, float, float, float | None]] = {}
        latest_adjs: dict[str, float] = {}
        if self._lake is not None:
            req_syms = list({r.symbol for r in rows})
            req_sessions = [
                (r.symbol, anchor_map[r.id].isoformat())  # type: ignore[union-attr]
                for r in rows
                if anchor_map.get(r.id) is not None
            ]
            try:
                def _load_adj_maps() -> tuple[dict[tuple[str, str], tuple[float, float, float, float | None]], dict[str, float]]:
                    ab = self._lake.get_session_prices(req_sessions) if req_sessions else {}
                    la = (
                        self._lake.get_latest_adj_factors(req_syms)
                        if hasattr(self._lake, "get_latest_adj_factors")
                        else {}
                    )
                    return ab, la

                anchor_bars, latest_adjs = await self._lake.run_async(_load_adj_maps)
            except Exception:  # noqa: BLE001
                anchor_bars, latest_adjs = {}, {}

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

            anchor_d = anchor_map.get(r.id)
            anchor_td_str = anchor_d.isoformat() if anchor_d is not None else str(r.trade_date)[:10]
            h_dates = self._compute_horizon_dates(anchor_d, completed) if anchor_d is not None else {}

            cur_px = q_map.get(r.symbol)
            dj_dict: dict[str, Any] = {}
            try:
                parsed_dj = json.loads(r.dossier_json or "{}")
                if isinstance(parsed_dj, dict):
                    dj_dict = parsed_dj
            except (json.JSONDecodeError, TypeError, ValueError):
                dj_dict = {}

            basis = dj_dict.get("price_basis")
            effective_base = float(r.base_price or 0.0)
            if cur_px and effective_base > 0:
                ab = anchor_bars.get((r.symbol, anchor_td_str))
                la = latest_adjs.get(r.symbol)
                if ab and ab[3] and ab[3] > 0 and la and la > 0 and abs(ab[3] - la) > 1e-6:
                    base_raw = ab[2] if basis == "qfq_close" else effective_base
                    effective_base = base_raw * (ab[3] / la)
                elif (
                    ab
                    and ab[2] > 0
                    and (
                        basis == "qfq_close"
                        or (not basis and r_dt is not None and (r_dt.hour >= 15 or r_dt.hour < 9))
                    )
                ):
                    # 数据湖直接存储前复权日线（adj_factor=1.0）时，休市/盘后归档的旧研报用锚定日前复权收盘对齐分红除息
                    effective_base = ab[2]
            ret_since = (
                round((cur_px / effective_base - 1.0) * 100.0, 2)
                if (cur_px and effective_base > 0)
                else None
            )
            stance = classify_verdict_stance(r.verdict)
            confidence: int | None = None
            if dj_dict.get("stance") in ("bullish", "avoid", "neutral"):
                stance = str(dj_dict["stance"])
            if dj_dict.get("confidence") is not None:
                try:
                    confidence = int(dj_dict["confidence"])
                except (TypeError, ValueError):
                    confidence = None
            out.append(
                {
                    "id": r.id,
                    "symbol": r.symbol,
                    "name": r.name,
                    "trade_date": r.trade_date,
                    "anchor_trade_date": anchor_td_str,
                    "base_price": r.base_price,
                    "current_price": cur_px,
                    "ret_since_report_pct": ret_since,
                    "ret_t3": r.ret_t3,
                    "ret_t5": r.ret_t5,
                    "ret_t10": r.ret_t10,
                    "t3_date": h_dates.get(3),
                    "t5_date": h_dates.get(5),
                    "t10_date": h_dates.get(10),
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
        tier: ModelTier = "default",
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
            async for event in self._llm.stream_chat_round(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                ], tier=tier, temperature=0.3,
            ):
                if event.get("type") == "text" and event.get("content"):
                    yield event["content"]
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

        lhb_forecast: dict[str, Any] | None = None
        lhb_dyn = getattr(self, "_lhb_dynamics", None)
        if lhb_dyn is not None:
            try:
                fc = await asyncio.wait_for(lhb_dyn.forecast_stock_next_day(symbol), timeout=1.5)
                if fc.get("has_lhb_data"):
                    lhb_forecast = fc
            except Exception:  # noqa: BLE001
                lhb_forecast = None

        return {
            "symbol": lr_data["symbol"],
            "name": lr_data["name"],
            "theme": lr_data["theme"],
            "price": lr_data["price"],
            "pct_chg": lr_data["pct_chg"],
            "left_right": lr_data,
            "lhb_next_day_forecast": lhb_forecast,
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
                "lhb_next_day_forecast": dossier.get("lhb_next_day_forecast"),
            }
        if role_id == "sentiment_analyst":
            return {
                **base,
                "sentiment": dossier["sentiment"],
                "ladder_top": dossier.get("ladder_top") or [],
                "top_sectors": dossier["top_sectors"],
            }
        return {**base, "news": dossier["news"]}
