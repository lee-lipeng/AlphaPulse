from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.symbol import CORE_INDICES, MarketBoard, normalize_symbol
from app.storage.models import (
    NewsArticle,
    PortfolioPosition,
    Security,
    SecurityConcept,
)

from .cross_market_fusion_common import _clamp, _safe_float


class CrossMarketFusionEngineHologramMixin:
    @classmethod
    def compute_stock_hologram_deterministic(
        cls,
        *,
        symbol: str,
        name: str,
        industry: str,
        board: MarketBoard,
        concepts: list[str],
        global_macro: dict[str, Any] | None = None,
        rrg_items: list[dict[str, Any]] | None = None,
        news_items: list[dict[str, Any]] | None = None,
        sentiment_pack: dict[str, Any] | None = None,
        tech_analysis: dict[str, Any] | None = None,
        risk_radar: dict[str, Any] | None = None,
        options_pulse: dict[str, Any] | None = None,
        portfolio_positions: list[dict[str, Any]] | None = None,
        total_capital: float = 500_000.0,
        stock_returns: dict[str, float] | None = None,
        position_returns_map: dict[str, dict[str, float]] | None = None,
        planned_amount_yuan: float = 50_000.0,
    ) -> dict[str, Any]:
        """纯确定性计算个股 8 维全息评分雷达（0~100）与买前组合边际压力测试。"""
        gm = global_macro or {}
        gm_banner = gm.get("banner") or {}
        gm_rates = (gm.get("rates") or {}).get("us10y_decomposition") or {}
        gm_rc = (gm.get("cycle_risk") or {}).get("recession_credit_radar") or {}
        real_tips = _safe_float(gm_rates.get("real_10y_tips"))
        open_rai = _safe_float(gm_banner.get("open_rai_score"))
        vix = _safe_float(gm_rc.get("vix"))
        quadrant = str(gm_banner.get("cycle_quadrant") or "").lower()
        quad_label = str(gm_banner.get("cycle_quadrant_label") or "宏观周期中性")

        macro_prof = cls.classify_stock_macro_sensitivity(
            symbol=symbol, name=name, industry=industry, concepts=concepts
        )
        bucket = macro_prof["bucket"]

        # --- D1: 全球宏观顺逆风 (0~100) ---
        d1_score, d1_notes, d1_status = _macro_tailwind(
            bucket, macro_prof, quadrant, vix, real_tips, open_rai
        )

        # --- D2: 行业 RRG 轮动动量 ---
        rrg_match = None
        if industry and rrg_items:
            ind_clean = industry.strip()
            rrg_match = next(
                (
                    r
                    for r in rrg_items
                    if str(r.get("industry") or "").strip() == ind_clean
                    or ind_clean in str(r.get("industry") or "")
                    or str(r.get("industry") or "") in ind_clean
                ),
                None,
            )
        if rrg_match:
            q_val = str(rrg_match.get("quadrant") or "lagging").strip().lower()
            q_map = {
                "leading": (82.0, "领先象限(Leading)"),
                "improving": (72.0, "改善象限(Improving)"),
                "weakening": (44.0, "转弱象限(Weakening)"),
                "lagging": (28.0, "落后象限(Lagging)"),
            }
            d2_score, q_cn = q_map.get(q_val, (50.0, q_val))
            if rrg_match.get("crowding_alert"):
                d2_score -= 14.0
            d2_score = round(_clamp(d2_score, 10.0, 95.0), 1)
            d2_detail = (
                f"{rrg_match.get('industry')} · {q_cn} · 20D {float(rrg_match.get('ret_20d') or 0):+.1f}%"
                + (" · 高拥挤防兑现" if rrg_match.get("crowding_alert") else "")
            )
            d2_status = "主线领涨" if d2_score >= 68 else ("行业弱势" if d2_score <= 40 else "轮动分化")
        else:
            d2_score = 50.0
            d2_detail = f"行业({industry or '未分类'})暂未命中 RRG 轮动表，按中性计"
            d2_status = "中性待匹配"

        # --- D3: 72h 新闻与事件催化 ---
        n_list = news_items or []
        pos_cnt = sum(1 for n in n_list if str(n.get("sentiment")) == "positive")
        neg_cnt = sum(1 for n in n_list if str(n.get("sentiment")) == "negative")
        if n_list:
            d3_score = round(_clamp(54.0 + pos_cnt * 11.0 - neg_cnt * 16.0, 10.0, 95.0), 1)
            d3_detail = f"近72h关联催化 {len(n_list)} 条（利好 {pos_cnt} / 利空 {neg_cnt}）"
            if n_list[0].get("title"):
                d3_detail += f" · 最新：{str(n_list[0]['title'])[:26]}"
            d3_status = "强正面催化" if d3_score >= 68 else ("负面舆情压制" if d3_score <= 40 else "催化平稳")
        else:
            d3_score = 52.0
            d3_detail = "近 72h 暂无个股或核心概念高重要度催化电报"
            d3_status = "消息静默"

        # --- D4: 短线情绪与主线身位 ---
        sent_obj = (sentiment_pack or {}).get("sentiment") or {}
        pools = (sentiment_pack or {}).get("pools") or {}
        lu_syms = {str(x.get("symbol")) for x in (pools.get("limit_up") or []) if x.get("symbol")}
        ld_syms = {str(x.get("symbol")) for x in (pools.get("limit_down") or []) if x.get("symbol")}
        brk_syms = {str(x.get("symbol")) for x in (pools.get("broken") or []) if x.get("symbol")}
        mkt_sent = _safe_float(sent_obj.get("score"))
        d4_score = 50.0 if mkt_sent is None else round(_clamp(mkt_sent * 0.85 + 8.0, 15.0, 90.0), 1)
        d4_tags: list[str] = []
        if symbol in lu_syms:
            d4_score = min(95.0, d4_score + 18.0)
            d4_tags.append("当前涨停主线领涨")
        elif symbol in ld_syms:
            d4_score = max(10.0, d4_score - 35.0)
            d4_tags.append("处于跌停风险池")
        elif symbol in brk_syms:
            d4_score = max(15.0, d4_score - 18.0)
            d4_tags.append("今日炸板承压")
        if mkt_sent is not None:
            d4_tags.append(f"全市场情绪 {mkt_sent:.0f}分({sent_obj.get('stage') or ''})")
        d4_detail = " · ".join(d4_tags) or "短线情绪池中性"
        d4_status = "情绪顺风" if d4_score >= 66 else ("情绪退潮" if d4_score <= 40 else "情绪分化")

        # --- D5: 技术趋势与筹码结构 ---
        d5_score, d5_detail, d5_status = _technical_dimension(tech_analysis)

        # --- D6: 基本面与公告排雷 ---
        rr = risk_radar or {}
        r_level = str(rr.get("overall_level") or "green")
        r_flags = rr.get("structural_flags") or []
        if r_level == "red":
            d6_score = 15.0
            d6_status = "红灯一票否决"
        elif r_level == "yellow":
            d6_score = 48.0
            d6_status = "黄灯风险关注"
        else:
            d6_score = 82.0
            d6_status = "排雷绿灯安全"
        d6_detail = str(rr.get("summary") or (f"结构风险标记 {len(r_flags)} 项" if r_flags else "近期公告与基本面结构无重大红灯雷区"))

        # --- D7: 对应宽基衍生品风向 ---
        opt = options_pulse or {}
        net_gex = _safe_float(opt.get("net_gex_yi"))
        oi_pcr = _safe_float(opt.get("oi_pcr"))
        im_chg = _safe_float(opt.get("cffex_im_net_chg"))
        if_chg = _safe_float(opt.get("cffex_if_net_chg"))
        is_small_growth = board in {MarketBoard.CHINEXT, MarketBoard.STAR, MarketBoard.BSE}
        inst_ref = im_chg if is_small_growth else (if_chg if if_chg is not None else im_chg)
        inst_label = "中金所IM" if is_small_growth else "中金所IF"
        d7_score = 54.0
        d7_parts: list[str] = []
        if inst_ref is not None:
            d7_score += _clamp(inst_ref / 180.0, -24.0, 24.0)
            d7_parts.append(f"{inst_label}机构净变 {inst_ref:+.0f}手")
        if net_gex is not None:
            d7_score += _clamp(net_gex * 8.0, -16.0, 14.0)
            d7_parts.append(f"期权GEX {net_gex:+.2f}亿")
        if oi_pcr is not None:
            d7_parts.append(f"持仓PCR {oi_pcr:.1f}%")
        d7_score = round(_clamp(d7_score, 15.0, 92.0), 1)
        d7_detail = " · ".join(d7_parts) or "期权/中金所衍生品脉冲中性"
        d7_status = "衍生品顺风" if d7_score >= 65 else ("衍生品对冲承压" if d7_score <= 42 else "衍生品均衡")

        # --- D8: 组合边际适配度 & 买前压力测试（Pre-Trade Portfolio Impact） ---
        positions = portfolio_positions or []
        cap = max(1.0, float(total_capital or 500_000.0))
        planned = max(0.0, float(planned_amount_yuan or 0.0))
        planned_weight_pct = round(planned / cap * 100.0, 1)
        s_ret = stock_returns or {}
        pos_rets = position_returns_map or {}

        already_held, avg_corr, max_corr_item, post_same_ind_pct, est_heat_delta_pct = (
            _portfolio_overlap(
                positions, symbol, industry, cap, planned, planned_weight_pct, pos_rets, s_ret
            )
        )

        d8_score = 78.0
        d8_notes: list[str] = []
        if not positions:
            d8_notes.append("当前空仓，无既有持仓相关性冲突")
        else:
            if max_corr_item is not None:
                mc = max_corr_item["corr"]
                d8_notes.append(f"与持仓「{max_corr_item['name']}」60D相关性 {mc:.2f}")
                if mc >= 0.78:
                    d8_score -= 32.0
                elif mc >= 0.62:
                    d8_score -= 16.0
                elif mc <= 0.15:
                    d8_score += 10.0
                    d8_notes.append("具备组合分散/对冲增益")
            if industry and post_same_ind_pct >= 35.0:
                d8_score -= 22.0
                d8_notes.append(f"买入后「{industry}」行业敞口升至 {post_same_ind_pct:.1f}%")
            if already_held:
                d8_notes.append("当前已持有该标的（属加仓操作）")
        d8_score = round(_clamp(d8_score, 15.0, 95.0), 1)
        d8_status = "组合分散友好" if d8_score >= 68 else ("同质化/集中度偏高" if d8_score <= 45 else "适配度中性")

        dimensions = [
            {"key": "global_macro", "label": "D1 全球宏观", "score": d1_score, "status": d1_status, "detail": " · ".join(d1_notes[:2])},
            {"key": "sector_rrg", "label": "D2 行业RRG", "score": d2_score, "status": d2_status, "detail": d2_detail},
            {"key": "news_catalyst", "label": "D3 72h催化", "score": d3_score, "status": d3_status, "detail": d3_detail},
            {"key": "sentiment_flow", "label": "D4 情绪身位", "score": d4_score, "status": d4_status, "detail": d4_detail},
            {"key": "technical_chip", "label": "D5 技术筹码", "score": d5_score, "status": d5_status, "detail": d5_detail},
            {"key": "risk_fundamental", "label": "D6 排雷基本面", "score": d6_score, "status": d6_status, "detail": d6_detail},
            {"key": "derivatives_flow", "label": "D7 衍生品风向", "score": d7_score, "status": d7_status, "detail": d7_detail},
            {"key": "portfolio_fit", "label": "D8 组合适配", "score": d8_score, "status": d8_status, "detail": " · ".join(d8_notes[:2])},
        ]

        weights = {
            "global_macro": 0.14,
            "sector_rrg": 0.14,
            "news_catalyst": 0.10,
            "sentiment_flow": 0.12,
            "technical_chip": 0.18,
            "risk_fundamental": 0.14,
            "derivatives_flow": 0.08,
            "portfolio_fit": 0.10,
        }
        composite = round(sum(d["score"] * weights[d["key"]] for d in dimensions), 1)
        bull_dims = sum(1 for d in dimensions if d["score"] >= 65.0)
        bear_dims = sum(1 for d in dimensions if d["score"] <= 42.0)

        if r_level == "red":
            verdict = "排雷红灯一票否决"
            verdict_tone = "danger"
            composite = min(composite, 32.0)
            action_note = "基本面或公告触发红灯排雷红线，无论技术面与催化多强，均严禁新开仓。"
        elif composite >= 70.0 and bear_dims <= 1:
            verdict = "八维强共振优选"
            verdict_tone = "ok"
            action_note = f"共 {bull_dims}/8 维共振向好（宏观/行业/技术/组合适配一致），可纳入核心重点执行作战计划。"
        elif composite >= 58.0:
            verdict = "结构偏多择时参与"
            verdict_tone = "accent"
            action_note = f"{bull_dims} 维偏强 / {bear_dims} 维偏弱，建议结合分时 VWAP 回踩与既定止损纪律轻仓试错。"
        elif composite >= 45.0:
            verdict = "多空分歧观望为主"
            verdict_tone = "warn"
            action_note = "顶层宏观/行业或组合适配存在明显背离，等待右侧信号明确或换选更高共振标的。"
        else:
            verdict = "多维逆风建议回避"
            verdict_tone = "danger"
            action_note = f"多达 {bear_dims}/8 个维度亮起逆风提示，当前赔率与胜率不佳，建议回避。"

        return {
            "symbol": symbol,
            "name": name,
            "industry": industry,
            "macro_profile": macro_prof,
            "global_quadrant": quad_label,
            "composite_score": composite,
            "bull_dim_count": bull_dims,
            "bear_dim_count": bear_dims,
            "verdict": verdict,
            "verdict_tone": verdict_tone,
            "action_note": action_note,
            "dimensions": dimensions,
            "portfolio_impact": {
                "planned_amount_yuan": round(planned, 2),
                "planned_weight_pct": planned_weight_pct,
                "estimated_heat_delta_pct": est_heat_delta_pct,
                "existing_position_count": len(positions),
                "already_held": already_held,
                "avg_corr_with_portfolio": avg_corr,
                "max_corr_position": max_corr_item,
                "post_same_industry_pct": post_same_ind_pct,
            },
        }

    async def build_stock_hologram(
        self,
        raw_symbol: str,
        *,
        planned_amount_yuan: float = 50_000.0,
    ) -> dict[str, Any]:
        """实时聚合单只标的的 8 维跨模块全息决策雷达与买前组合边际体检。"""
        upper_sym = raw_symbol.strip().upper()
        is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
        norm = normalize_symbol(raw_symbol, is_index=is_index)
        symbol = norm.standard

        # 读取标的元数据与近 72h 关联新闻
        cutoff_72h = (datetime.now(CN_TZ) - timedelta(hours=72)).strftime("%Y-%m-%d %H:%M:%S")
        async with self._db.read_session() as sess:
            sec = await sess.get(Security, symbol)
            c_rows = (
                await sess.execute(
                    select(SecurityConcept.concept_name)
                    .where(SecurityConcept.symbol == symbol)
                    .limit(8)
                )
            ).scalars().all()
            pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
            recent_news = (
                await sess.execute(
                    select(NewsArticle)
                    .where(NewsArticle.published_at >= cutoff_72h)
                    .order_by(NewsArticle.published_at.desc())
                    .limit(120)
                )
            ).scalars().all()

        name = (sec.name if sec else "") or CORE_INDICES.get(symbol, symbol)
        industry = (sec.industry if sec else "") or ""
        concepts = [str(c).strip() for c in c_rows if str(c).strip()]

        # 筛选与该股代码/名称/核心概念相关的新闻催化
        matched_news: list[dict[str, Any]] = []
        concept_set = set(concepts[:4])
        for n in recent_news:
            sym_hit = symbol in (n.symbols_json or "") or (name and len(name) >= 2 and name in (n.title or ""))
            theme_hit = False
            if not sym_hit and concept_set and n.themes_json:
                try:
                    t_list = json.loads(n.themes_json)
                    theme_hit = any(str(t) in concept_set for t in t_list)
                except Exception:  # noqa: BLE001
                    theme_hit = False
            if sym_hit or theme_hit:
                matched_news.append(
                    {
                        "title": n.title,
                        "sentiment": n.sentiment,
                        "importance": n.importance,
                        "published_at": n.published_at,
                    }
                )

        # 并发读取各模块热缓存/快速快照
        async def _safe_rrg() -> list[dict[str, Any]]:
            cached = await self._cache.get("trend_sides:industry_rrg")
            if isinstance(cached, list):
                return cached
            if self._trend_sides is None:
                return []
            try:
                return await asyncio.wait_for(self._trend_sides.compute_industry_rrg_and_breadth(), timeout=3.5)
            except Exception:  # noqa: BLE001
                return []

        async def _safe_sent() -> dict[str, Any]:
            cached = await self._cache.get("short_term:sentiment_ladder")
            return cached if isinstance(cached, dict) else {}

        async def _safe_risk() -> dict[str, Any] | None:
            if norm.is_index or self._risk is None:
                return None
            try:
                return await asyncio.wait_for(self._risk.scan_stock_risk(symbol), timeout=3.5)
            except Exception:  # noqa: BLE001
                return None

        async def _safe_opt() -> dict[str, Any]:
            if self._options is None:
                return {}
            try:
                return dict(
                    await asyncio.wait_for(self._options.get_intraday_derivatives_pulse(), timeout=2.5)
                    or {}
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_tech() -> tuple[dict[str, Any], Any]:
            if self._tech is None:
                return {}, None
            try:
                df = await self._lake.run_async(
                    self._lake.get_daily_bars,
                    symbol,
                    limit=120,
                    is_index=norm.is_index,
                    adjust="qfq",
                )
                if df is None or df.is_empty():
                    return {}, None
                return self._tech.analyze(df, symbol=symbol, name=name), df
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"个股全息技术面加载降级 [{symbol}]: {exc}")
                return {}, None

        async def _safe_cap() -> float:
            if self._risk is None:
                return 500_000.0
            try:
                return float(await self._risk.get_total_capital())
            except Exception:  # noqa: BLE001
                return 500_000.0

        gm, rrg, sent, risk_res, opt_pulse, (tech_res, target_df), total_cap = await asyncio.gather(
            self.get_global_macro_snapshot_fast(),
            _safe_rrg(),
            _safe_sent(),
            _safe_risk(),
            _safe_opt(),
            _safe_tech(),
            _safe_cap(),
        )

        # 读取 DuckDB 近 80 日收益序列用于与持仓的 60D 边际相关性测算
        active_pos = [p for p in pf_rows if (p.shares or 0) > 0]
        pos_syms = [p.symbol for p in active_pos]
        need_syms = list(dict.fromkeys(([symbol] if not norm.is_index else []) + pos_syms))
        bars_map: dict[str, Any] = {}
        if need_syms:
            try:
                bars_map = await self._lake.run_async(self._lake.get_daily_bars_batch, need_syms, 80)
            except Exception:  # noqa: BLE001
                bars_map = {}

        def _ret_dict(df_obj: Any) -> dict[str, float]:
            if df_obj is None or getattr(df_obj, "is_empty", lambda: True)():
                return {}
            ds = [str(x) for x in df_obj["trade_date"].to_list()]
            cs = [float(x) for x in df_obj["close"].to_list()]
            return {
                ds[i]: (cs[i] - cs[i - 1]) / cs[i - 1]
                for i in range(1, len(cs))
                if cs[i - 1] > 0 and cs[i] > 0
            }

        stock_ret = _ret_dict(target_df if (norm.is_index or symbol not in bars_map) else bars_map.get(symbol))
        pos_rets_map = {ps: _ret_dict(bars_map.get(ps)) for ps in pos_syms if ps in bars_map}

        # 补充持仓所属行业与近似市值
        pos_sec_map: dict[str, str] = {}
        if pos_syms:
            async with self._db.read_session() as sess:
                sec_rows = (
                    await sess.execute(select(Security).where(Security.symbol.in_(pos_syms)))
                ).scalars().all()
            pos_sec_map = {s.symbol: (s.industry or "") for s in sec_rows}

        positions_payload = [
            {
                "symbol": p.symbol,
                "name": p.name or p.symbol,
                "industry": pos_sec_map.get(p.symbol, ""),
                "market_value": float((p.shares or 0) * (p.avg_cost or 0.0)),
            }
            for p in active_pos
        ]

        return self.compute_stock_hologram_deterministic(
            symbol=symbol,
            name=name,
            industry=industry,
            board=norm.board,
            concepts=concepts,
            global_macro=gm,
            rrg_items=rrg,
            news_items=matched_news,
            sentiment_pack=sent,
            tech_analysis=tech_res,
            risk_radar=risk_res,
            options_pulse=opt_pulse,
            portfolio_positions=positions_payload,
            total_capital=total_cap,
            stock_returns=stock_ret,
            position_returns_map=pos_rets_map,
            planned_amount_yuan=planned_amount_yuan,
        )


def _macro_tailwind(bucket, macro_prof, quadrant, vix, real_tips, open_rai):
    d1_score = 55.0
    d1_notes: list[str] = [f"风格定位：{macro_prof['label']}"]
    if bucket == "high_beta_growth":
        if real_tips is not None and real_tips >= 2.35:
            d1_score -= min(28.0, (real_tips - 2.0) * 32.0)
            d1_notes.append(f"10Y TIPS {real_tips:.2f}% 高位压制长久期估值")
        elif real_tips is not None and real_tips <= 1.7:
            d1_score += 18.0
            d1_notes.append(f"10Y TIPS {real_tips:.2f}% 低位利好估值扩张")
        if open_rai is not None:
            d1_score += _clamp(open_rai * 12.0, -18.0, 18.0)
        if "goldilocks" in quadrant or "recovery" in quadrant:
            d1_score += 12.0
        elif "stagflation" in quadrant:
            d1_score -= 15.0
    elif bucket == "gold_hedge":
        if vix is not None and vix >= 22.0:
            d1_score += 18.0
            d1_notes.append(f"VIX {vix:.1f} 偏高强化避险配置价值")
        if any(k in quadrant for k in ("stagflation", "deflation", "recession")):
            d1_score += 16.0
            d1_notes.append("滞胀/通缩衰退象限天然顺风黄金")
        if real_tips is not None and real_tips >= 2.6:
            d1_score -= 8.0
    elif bucket in {"value_dividend", "rate_bond"}:
        if any(k in quadrant for k in ("stagflation", "deflation", "recession")) or (
            vix is not None and vix >= 22.0
        ):
            d1_score += 18.0
            d1_notes.append("偏防御宏观环境凸显高股息/低波确定性")
        if real_tips is not None and real_tips >= 2.35:
            d1_score += 8.0
    elif bucket == "cyclical_commodity":
        if "reflation" in quadrant or "overheat" in quadrant or "stagflation" in quadrant:
            d1_score += 18.0
            d1_notes.append("再通胀/供给通胀象限顺风资源品")
        elif "deflation" in quadrant or "recession" in quadrant:
            d1_score -= 20.0
            d1_notes.append("通缩/衰退预期压制工业需求定价")
    elif bucket == "offshore_china":
        if open_rai is not None:
            d1_score += _clamp(open_rai * 16.0, -24.0, 22.0)
        if real_tips is not None and real_tips >= 2.4:
            d1_score -= 12.0
            d1_notes.append("高美元实际利率抽离离岸流动性")
    else:
        if open_rai is not None:
            d1_score += _clamp(open_rai * 8.0, -14.0, 14.0)
    d1_score = round(_clamp(d1_score, 10.0, 95.0), 1)
    d1_status = "顺风共振" if d1_score >= 66 else ("宏观逆风" if d1_score <= 42 else "中性适配")
    return d1_score, d1_notes, d1_status


def _technical_dimension(tech_analysis: dict[str, Any] | None):
    ta = tech_analysis or {}
    bars = ta.get("bars") or []
    inds = ta.get("indicators") or {}
    chip = ta.get("chip_summary") or {}

    def _last_ind(k: str) -> float | None:
        arr = inds.get(k) or []
        for v in reversed(arr):
            if v is not None:
                return float(v)
        return None

    close_px = float(bars[-1]["close"]) if bars else 0.0
    ma5 = _last_ind("ma5")
    ma20 = _last_ind("ma20")
    ma60 = _last_ind("ma60")
    rsi14 = _last_ind("rsi14")
    profit_ratio = _safe_float(chip.get("profit_ratio"))
    d5_score = 50.0
    d5_notes: list[str] = []
    if close_px > 0 and ma20 is not None:
        if close_px >= ma20:
            d5_score += 14.0
            d5_notes.append("站稳MA20")
        else:
            d5_score -= 14.0
            d5_notes.append("弱于MA20")
        if ma5 is not None and ma60 is not None and ma5 > ma20 > ma60:
            d5_score += 14.0
            d5_notes.append("均线多头排列")
        elif ma5 is not None and ma60 is not None and ma5 < ma20 < ma60:
            d5_score -= 14.0
            d5_notes.append("均线空头压制")
    if profit_ratio is not None:
        if 55.0 <= profit_ratio <= 88.0:
            d5_score += 8.0
        elif profit_ratio < 20.0:
            d5_score -= 6.0
        d5_notes.append(f"获利盘 {profit_ratio:.0f}%")
    if rsi14 is not None and rsi14 >= 80.0:
        d5_score -= 10.0
        d5_notes.append(f"RSI14 {rsi14:.0f} 短线超买")
    d5_score = round(_clamp(d5_score, 10.0, 95.0), 1)
    d5_detail = " · ".join(d5_notes) or "技术形态中性"
    d5_status = "趋势多头" if d5_score >= 66 else ("技术弱势" if d5_score <= 42 else "震荡整理")
    return d5_score, d5_detail, d5_status


def _portfolio_overlap(
    positions, symbol: str, industry: str, cap, planned, planned_weight_pct, pos_rets, s_ret
):
    corrs: list[dict[str, Any]] = []
    same_ind_mv = 0.0
    already_held = False
    for p in positions:
        psym = str(p.get("symbol") or "")
        if not psym:
            continue
        if psym == symbol:
            already_held = True
        if industry and str(p.get("industry") or "") == industry:
            same_ind_mv += float(p.get("market_value") or 0.0)
        pr = pos_rets.get(psym)
        if psym != symbol and s_ret and pr:
            common = sorted(set(s_ret.keys()) & set(pr.keys()))[-60:]
            if len(common) >= 15:
                va = [s_ret[d] for d in common]
                vb = [pr[d] for d in common]
                ma = sum(va) / len(va)
                mb = sum(vb) / len(vb)
                da = [x - ma for x in va]
                db = [x - mb for x in vb]
                den = math.sqrt(sum(x * x for x in da) * sum(x * x for x in db))
                c_val = (
                    round(sum(x * y for x, y in zip(da, db, strict=False)) / den, 2)
                    if den > 1e-10
                    else 0.0
                )
                corrs.append({"symbol": psym, "name": str(p.get("name") or psym), "corr": c_val})
    corrs.sort(key=lambda x: x["corr"], reverse=True)
    max_corr_item = corrs[0] if corrs else None
    avg_corr = round(sum(x["corr"] for x in corrs) / len(corrs), 2) if corrs else None
    post_same_ind_pct = (
        round((same_ind_mv + planned) / cap * 100.0, 1) if industry else planned_weight_pct
    )
    est_heat_delta_pct = round(planned * 0.07 / cap * 100.0, 2)
    return already_held, avg_corr, max_corr_item, post_same_ind_pct, est_heat_delta_pct
