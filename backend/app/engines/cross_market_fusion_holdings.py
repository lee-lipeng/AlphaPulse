from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.core.calendar import CN_TZ, trading_calendar
from app.storage.models import (
    CorporateAnnouncement,
    GlobalMacroICReport,
    PortfolioPosition,
)

from .cross_market_fusion_common import _safe_float


class CrossMarketFusionEngineHoldingsMixin:
    # =========================================================================
    # 4. 在线并发聚合入口（热缓存优先，不拖慢主页面）
    # =========================================================================
    async def _load_holding_announcements(self, days: int = 3) -> list[dict[str, Any]]:
        try:
            cutoff = (datetime.now(CN_TZ).date() - timedelta(days=days)).isoformat()
            async with self._db.read_session() as sess:
                pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
                syms = [p.symbol for p in pf_rows if (p.shares or 0) > 0]
                if not syms:
                    return []
                name_map = {p.symbol: (p.name or p.symbol) for p in pf_rows}
                anns = (
                    await sess.execute(
                        select(CorporateAnnouncement)
                        .where(
                            CorporateAnnouncement.symbol.in_(syms),
                            CorporateAnnouncement.publish_date >= cutoff,
                            CorporateAnnouncement.risk_level.in_(["red", "yellow"]),
                        )
                        .order_by(CorporateAnnouncement.publish_date.desc())
                        .limit(12)
                    )
                ).scalars().all()
            return [
                {
                    "symbol": a.symbol,
                    "name": a.name or name_map.get(a.symbol, a.symbol),
                    "title": a.title,
                    "category": a.category,
                    "risk_level": a.risk_level,
                    "publish_date": a.publish_date,
                }
                for a in anns
            ]
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"加载持仓公告事件护栏降级: {exc}")
            return []

    async def get_latest_macro_ic_consensus(self) -> dict[str, Any] | None:
        """读取最近一期已归档的全球宏观 AI 投委会结论摘要（供机构联席晨报与个股辩论复用）。"""
        try:
            async with self._db.read_session() as sess:
                row = await sess.scalar(
                    select(GlobalMacroICReport)
                    .order_by(GlobalMacroICReport.created_at.desc())
                    .limit(1)
                )
            if row is None:
                return None
            raw_md = (row.report_md or "").strip()
            plain_summary = " ".join(
                line.lstrip("#>-* ")
                .replace("**", "")
                .replace("__", "")
                .replace("`", "")
                .strip()
                for line in raw_md.splitlines()
                if line.strip() and not line.strip().startswith("|")
            )[:360]
            return {
                "report_id": int(row.id),
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "regime_label": row.quadrant_label or "",
                "focus_topic": row.focus_question or "",
                "verdict": row.verdict or "",
                "confidence": row.confidence,
                "summary": plain_summary,
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"读取最新 Macro IC 归档降级: {exc}")
            return None

    async def get_event_risk_guard(self, now: datetime | None = None) -> dict[str, Any]:
        """获取实时事件窗口风险护栏（30s 缓存）。"""
        cached = await self._cache.get("fusion:event_risk_guard")
        if cached is not None and now is None:
            return cached
        dt_ref = now.astimezone(CN_TZ) if now else datetime.now(CN_TZ)
        cal_events: list[dict[str, Any]] = []
        try:
            cal_events = await self._lake.run_async(
                self._lake.get_global_economic_calendar,
                start_iso=(dt_ref - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M"),
                end_iso=(dt_ref + timedelta(hours=72)).strftime("%Y-%m-%d %H:%M"),
                limit=120,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"读取全球宏观日历护栏降级: {exc}")
            cal_events = []
        holding_anns = await self._load_holding_announcements(days=3)
        guard = self.evaluate_event_risk_guard_deterministic(
            calendar_events=cal_events,
            holding_announcements=holding_anns,
            now=now,
        )
        if now is None:
            await self._cache.set("fusion:event_risk_guard", guard, ttl_seconds=30.0)
        return guard

    async def get_global_macro_snapshot_fast(self) -> dict[str, Any]:
        """热缓存优先读取全球宏观总览，避免高频页面触发慢查询。"""
        cached = await self._cache.get("global_macro:overview_v1")
        if isinstance(cached, dict):
            return cached
        if self._global_macro is None:
            return {}
        try:
            return await asyncio.wait_for(
                self._global_macro.get_overview(include_live_anchors=False, auto_bootstrap=False),
                timeout=10.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"快速读取全球宏观快照降级: {exc}")
            return {}

    async def get_cross_layer_resonance(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """聚合全市场 6 层资金共振雷达与事件风险护栏（SWR 单飞保护）。"""
        cache_key = "fusion:cross_layer_resonance:v1"
        ttl = 20.0 if trading_calendar.is_market_live() else 180.0
        return await self._cache.get_or_swr(
            cache_key,
            self._compute_cross_layer_resonance_core,
            ttl_seconds=ttl,
            stale_ttl_seconds=1800.0,
            force_refresh=force_refresh,
            validator=lambda r: int(r.get("available_layer_count") or 0) >= 5,
        )

    async def _compute_cross_layer_resonance_core(self) -> dict[str, Any]:

        async def _safe_five_dim() -> dict[str, Any]:
            cached_fd = await self._cache.get("macro:five_dim_cycle_resonance")
            if isinstance(cached_fd, dict):
                return cached_fd
            if self._macro is None:
                return {}
            try:
                return await asyncio.wait_for(
                    self._macro.get_five_dim_cycle_resonance(options_engine=self._options),
                    timeout=10.0,
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_basis() -> list[dict[str, Any]]:
            if self._macro is None:
                return []
            try:
                res = await asyncio.wait_for(self._macro.get_futures_basis_fast(), timeout=3.0)
                return list(res.get("futures_basis") or [])
            except Exception:  # noqa: BLE001
                return []

        async def _safe_options_pulse() -> dict[str, Any]:
            if self._options is None:
                return {}
            try:
                return dict(
                    await asyncio.wait_for(self._options.get_intraday_derivatives_pulse(), timeout=3.0)
                    or {}
                )
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_rrg() -> list[dict[str, Any]]:
            cached_rrg = await self._cache.get("trend_sides:industry_rrg")
            if isinstance(cached_rrg, list):
                return cached_rrg
            if self._trend_sides is None:
                return []
            try:
                res = await asyncio.wait_for(
                    self._trend_sides.compute_industry_rrg_and_breadth(),
                    timeout=7.5,
                )
                return list(res or [])
            except Exception:  # noqa: BLE001
                return []

        async def _safe_scissors() -> float | None:
            if self._universe is None:
                return None
            try:
                dist = await asyncio.wait_for(
                    self._universe.get_market_breadth_distribution(exclude_st=True),
                    timeout=3.0,
                )
                return _safe_float(dist.get("scissors_diff"))
            except Exception:  # noqa: BLE001
                return None

        gm, fd, basis, opt_pulse, rrg, sent, scissors, ev_guard = await asyncio.gather(
            self.get_global_macro_snapshot_fast(),
            _safe_five_dim(),
            _safe_basis(),
            _safe_options_pulse(),
            _safe_rrg(),
            self._safe_market_sentiment(),
            _safe_scissors(),
            self.get_event_risk_guard(),
        )

        # 如果 options_pulse 缺中金所近 3 日数据，从 DuckDB 快速兜底补充 IF+IM 净变动
        if opt_pulse.get("cffex_im_net_chg") is None and opt_pulse.get("cffex_if_net_chg") is None:
            try:
                im_h = await self._lake.run_async(self._lake.get_cffex_net_history, "IM", None, 3)
                if_h = await self._lake.run_async(self._lake.get_cffex_net_history, "IF", None, 3)
                if im_h:
                    opt_pulse["cffex_im_net_chg"] = sum(float(x.get("net_chg") or 0.0) for x in im_h)
                if if_h:
                    opt_pulse["cffex_if_net_chg"] = sum(float(x.get("net_chg") or 0.0) for x in if_h)
            except Exception:  # noqa: BLE001
                pass

        pol_reg = getattr(self, "_policy", None)
        fusion_pol = pol_reg.get_policy("fusion.cross_market") if pol_reg is not None else None
        result = self.compute_cross_layer_resonance_deterministic(
            derivative_policy=pol_reg.get_policy("derivatives.signal_thresholds") if pol_reg else None,
            global_macro=gm,
            five_dim=fd,
            options_pulse=opt_pulse,
            futures_basis=basis,
            rrg_items=rrg,
            style_scissors_diff=scissors,
            sentiment_pack=sent,
            event_guard=ev_guard,
            fusion_policy=fusion_pol,
        )
        from app.engines.evolution.ledger import observe
        layers = {x["layer_id"]: x for x in result["layers"] if x["available"]}
        if len(layers) >= 2:
            scores = {"w_" + key: layer["score"] for key, layer in layers.items()}
            await observe(pol_reg, "fusion.cross_market", [("000300.SH", "layers", scores)])
        raw = layers.get("derivatives_inst", {}).get("raw") or {}
        if raw.get("oi_pcr") is not None or raw.get("net_gex_yi") is not None:
            await observe(pol_reg, "derivatives.signal_thresholds", [("000300.SH", "options", {
                "pcr": raw.get("oi_pcr"), "gex": raw.get("net_gex_yi"),
            })])
        return result

    async def _safe_market_sentiment(self) -> dict[str, Any]:
        cached_sent = await self._cache.get("short_term:sentiment_ladder")
        if (
            isinstance(cached_sent, dict)
            and (cached_sent.get("sentiment") or {}).get("score") is not None
        ):
            return cached_sent
        if self._short_term is not None:
            try:
                live_sent = await asyncio.wait_for(
                    self._short_term.get_sentiment_and_ladder(exclude_st=True),
                    timeout=4.5,
                )
                if (
                    isinstance(live_sent, dict)
                    and (live_sent.get("sentiment") or {}).get("score") is not None
                ):
                    return live_sent
            except Exception:  # noqa: BLE001
                pass
        # 冷启动兜底：毫秒级读取 DuckDB 最新一日情绪快照，防止首页首次加载出现空白
        try:
            hist = await self._lake.run_async(self._lake.get_sentiment_history, 2)
            if hist:
                last_s = hist[-1]
                sc = (
                    last_s.get("sentiment_score")
                    if last_s.get("sentiment_score") is not None
                    else last_s.get("score")
                )
                if sc is not None:
                    return {
                        "sentiment": {
                            "score": float(sc),
                            "stage": str(last_s.get("stage") or last_s.get("trade_date") or ""),
                            "broken_board_rate": last_s.get("broken_board_rate"),
                            "limit_up_count": int(last_s.get("limit_up_count") or 0),
                            "limit_down_count": int(last_s.get("limit_down_count") or 0),
                            "max_continuous_boards": int(
                                last_s.get("max_board") or last_s.get("max_continuous_boards") or 0
                            ),
                        }
                    }
        except Exception:  # noqa: BLE001
            pass
        return {}

    # =========================================================================
    # 5. 跨层复合共振预警信号评估（供 AutomationAlertEngine 消费）
    # =========================================================================
    @staticmethod
    def evaluate_cross_layer_alerts(resonance: dict[str, Any]) -> list[dict[str, Any]]:
        """从六层共振与事件护栏中提取高置信度跨模块复合预警信号。"""
        alerts: list[dict[str, Any]] = []
        divergences = resonance.get("divergences") or []
        ev_guard = resonance.get("event_risk_guard") or {}

        for div in divergences:
            code = str(div.get("code") or "")
            if code == "BOTTOM_INSTITUTIONAL_ACCUMULATION":
                alerts.append(
                    {
                        "rule_type": "cross_bottom_institutional_resonance",
                        "severity": "medium",
                        "title": "跨层左侧底部共振：国家队/衍生品机构同步托底",
                        "detail": str(div.get("detail") or ""),
                        "action": str(div.get("action") or ""),
                    }
                )
            elif code in {"TOP_DISTRIBUTION_DIVERGENCE", "FULL_SPECTRUM_RISK_OFF"}:
                alerts.append(
                    {
                        "rule_type": "cross_top_distribution_divergence",
                        "severity": "high" if code == "FULL_SPECTRUM_RISK_OFF" else "medium",
                        "title": str(div.get("title") or "跨层高位派发/避险预警"),
                        "detail": str(div.get("detail") or ""),
                        "action": str(div.get("action") or ""),
                    }
                )

        if str(ev_guard.get("level") or "") == "high_alert":
            alerts.append(
                {
                    "rule_type": "cross_event_risk_guard",
                    "severity": "high",
                    "title": f"高危事件窗口护栏触发（建议仓位折扣 -{int(ev_guard.get('position_penalty_pct') or 0)}%）",
                    "detail": "；".join(ev_guard.get("reasons") or []),
                    "action": "在重大事件落地前收缩高弹性敞口，优先核查持仓红灯公告。",
                }
            )

        return alerts

    # =========================================================================
    # 6. P2 个股 8 维全息评分雷达 & 买前组合边际影响分析（Stock Hologram）
    # =========================================================================
    @staticmethod
    def classify_stock_macro_sensitivity(
        *,
        symbol: str,
        name: str,
        industry: str = "",
        concepts: list[str] | None = None,
    ) -> dict[str, Any]:
        """根据代码/名称/行业/概念判定标的所属全球宏观风格敏感类型。"""
        text = f"{symbol} {name} {industry} {' '.join(concepts or [])}".upper()
        if any(k in text for k in ("黄金", "贵金属", "GOLD", "518880", "159934", "紫金", "赤峰", "中金黄金", "山东黄金")):
            return {"bucket": "gold_hedge", "label": "黄金/避险对冲资产"}
        if any(k in text for k in ("国债", "债ETF", "511090", "511260", "511010", "利率债")):
            return {"bucket": "rate_bond", "label": "防御性利率债"}
        if any(k in text for k in ("半导体", "芯片", "算力", "AI", "人工智能", "软件", "机器人", "光模块", "CPO", "科创", "创新药", "游戏", "传媒", "计算机", "电子", "688", "300")):
            return {"bucket": "high_beta_growth", "label": "高久期成长/科技"}
        if any(k in text for k in ("红利", "银行", "电力", "煤炭", "公用事业", "高速公路", "电信", "水电", "高股息", "石油", "石化", "保险")):
            return {"bucket": "value_dividend", "label": "红利低波/现金流防御"}
        if any(k in text for k in ("有色", "铜", "铝", "稀土", "锂", "油气", "能源", "化工", "矿业", "航运")):
            return {"bucket": "cyclical_commodity", "label": "顺周期资源/大宗商品"}
        if any(k in text for k in ("恒生", "港股", "中概", "互联网", "纳指", "标普", "跨境", "513")):
            return {"bucket": "offshore_china", "label": "跨境/离岸外资敏感"}
        if any(k in text for k in ("出海", "家电", "汽车", "光伏", "储能", "机械", "纺织", "外贸", "出口")):
            return {"bucket": "export_fx", "label": "出海制造/汇率敏感"}
        return {"bucket": "broad_cn", "label": "国内宽基/内需均衡"}
