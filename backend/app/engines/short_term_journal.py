from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import (
    normalize_symbol,
)
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    DailyBattlePlanItem,
    DailyReviewSnapshot,
    TradeJournalEntry,
)


class ShortTermEngineJournalMixin:
    async def _upsert_review_snapshot(
        self, trade_date_str: str, summary_obj: dict[str, Any], watch_pool: list[dict[str, Any]]
    ) -> None:
        summary_txt = json.dumps(summary_obj, ensure_ascii=False)
        watch_txt = json.dumps(watch_pool, ensure_ascii=False)
        async with self._review_write_lock, self._db.session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == trade_date_str)
            )
            if snap is None:
                sess.add(
                    DailyReviewSnapshot(
                        trade_date=trade_date_str,
                        summary_json=summary_txt,
                        watch_pool_json=watch_txt,
                        updated_at=datetime.now(UTC),
                    )
                )
            else:
                snap.summary_json = summary_txt
                snap.watch_pool_json = watch_txt
                snap.updated_at = datetime.now(UTC)

    @staticmethod
    def _compute_journal_attribution(entries: list[TradeJournalEntry]) -> dict[str, Any]:
        """统计个人交易错题本按标签与方向的真实胜率、平均盈亏与累计贡献（OPT-21）。"""
        closed = [e for e in entries if e.pnl_pct is not None]
        if not closed:
            return {
                "total_records": len(entries),
                "closed_trades": 0,
                "win_rate": 0.0,
                "avg_pnl_pct": 0.0,
                "by_tag": [],
            }
        wins = [e for e in closed if (e.pnl_pct or 0.0) > 0]
        tag_buckets: dict[str, list[float]] = {}
        for e in closed:
            tag_buckets.setdefault(e.mistake_tag or "未分类", []).append(float(e.pnl_pct or 0.0))

        by_tag = []
        for tag, vals in tag_buckets.items():
            w_cnt = sum(1 for v in vals if v > 0)
            by_tag.append(
                {
                    "tag": tag,
                    "count": len(vals),
                    "win_rate": round(w_cnt / len(vals) * 100.0, 1),
                    "avg_pnl_pct": round(sum(vals) / len(vals), 2),
                    "cum_pnl_pct": round(sum(vals), 2),
                }
            )
        by_tag.sort(key=lambda x: x["cum_pnl_pct"])
        return {
            "total_records": len(entries),
            "closed_trades": len(closed),
            "win_rate": round(len(wins) / len(closed) * 100.0, 1),
            "avg_pnl_pct": round(sum(float(e.pnl_pct or 0.0) for e in closed) / len(closed), 2),
            "by_tag": by_tag,
        }

    async def save_review_note(
        self,
        trade_date_str: str,
        user_note: str | None = None,
        ai_summary: str | None = None,
    ) -> dict[str, Any]:
        """保存个人复盘笔记与 AI 复盘总结（仅更新传入的非 None 字段，防止流式 AI 覆盖最新用户笔记）。"""
        async with self._review_write_lock, self._db.session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == trade_date_str)
            )
            if snap is None:
                snap = DailyReviewSnapshot(
                    trade_date=trade_date_str,
                    user_note=user_note or "",
                    ai_summary=ai_summary or "",
                    updated_at=datetime.now(UTC),
                )
                sess.add(snap)
            else:
                if user_note is not None:
                    snap.user_note = user_note
                if ai_summary is not None:
                    snap.ai_summary = ai_summary
                snap.updated_at = datetime.now(UTC)
        return {"saved": True, "trade_date": trade_date_str}

    async def add_journal_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        """新增一条个人交易日志或错题本记录。"""
        raw_sym = str(payload.get("symbol") or "").strip()
        std_sym = ""
        if raw_sym:
            try:
                std_sym = normalize_symbol(raw_sym).standard
            except ValueError:
                std_sym = raw_sym.upper()

        name_map, _ = await self._get_name_industry_maps()
        name = str(payload.get("name") or "").strip() or name_map.get(std_sym, std_sym)
        trade_date_str = str(
            payload.get("trade_date") or trading_calendar.last_trading_day().isoformat()
        )

        async with self._db.session() as sess:
            entry = TradeJournalEntry(
                trade_date=trade_date_str,
                symbol=std_sym,
                name=name,
                direction=str(payload.get("direction") or "observe"),
                entry_pattern=str(payload.get("entry_pattern") or "").strip()[:48],
                market_stage=str(payload.get("market_stage") or "").strip()[:32],
                mistake_tag=str(payload.get("mistake_tag") or "严守纪律"),
                pnl_pct=float(payload["pnl_pct"])
                if payload.get("pnl_pct") not in (None, "")
                else None,
                reflection=str(payload.get("reflection") or "").strip(),
                next_plan=str(payload.get("next_plan") or "").strip(),
            )
            sess.add(entry)
            await sess.flush()
            return {"id": entry.id, "trade_date": entry.trade_date, "symbol": entry.symbol}

    async def update_journal_entry(self, entry_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        """在线修订交易日志（支持盘中买入记录、收盘补录盈亏/买点模式/情绪阶段/错因反思）。"""
        async with self._db.session() as sess:
            entry = await sess.get(TradeJournalEntry, entry_id)
            if entry is None:
                return None
            if payload.get("direction"):
                entry.direction = str(payload["direction"])
            if "entry_pattern" in payload and payload["entry_pattern"] is not None:
                entry.entry_pattern = str(payload["entry_pattern"]).strip()[:48]
            if "market_stage" in payload and payload["market_stage"] is not None:
                entry.market_stage = str(payload["market_stage"]).strip()[:32]
            if "mistake_tag" in payload and payload["mistake_tag"] is not None:
                entry.mistake_tag = str(payload["mistake_tag"]).strip()[:64]
            if "pnl_pct" in payload:
                entry.pnl_pct = float(payload["pnl_pct"]) if payload["pnl_pct"] not in (None, "") else None
            if "reflection" in payload and payload["reflection"] is not None:
                entry.reflection = str(payload["reflection"]).strip()
            if "next_plan" in payload and payload["next_plan"] is not None:
                entry.next_plan = str(payload["next_plan"]).strip()
            return {"updated": True, "id": entry.id, "trade_date": entry.trade_date, "symbol": entry.symbol}

    # =========================================================================
    # 可交互「盘前/盘中作战计划单（DailyBattlePlanItem）」CRUD 与实盘自动状态流转
    # =========================================================================
    async def list_battle_plan(self, trade_date_str: str | None = None) -> dict[str, Any]:
        """读取指定交易日作战计划单并结合实时行情自动评估竞价/盘中触发状态。"""
        dt_now = datetime.now(CN_TZ)
        td = (trade_date_str or "").strip()[:10] or dt_now.date().isoformat()
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(DailyBattlePlanItem)
                    .where(DailyBattlePlanItem.trade_date == td)
                    .order_by(DailyBattlePlanItem.sort_order.asc(), DailyBattlePlanItem.id.asc())
                )
            ).scalars().all()

        syms = [r.symbol for r in rows]
        q_map: dict[str, QuoteSnapshot] = {}
        if syms:
            if self._universe is not None:
                latest = self._universe.get_latest_quotes_map()
                for s in syms:
                    if s in latest:
                        q_map[s] = latest[s]
            missing = [s for s in syms if s not in q_map]
            if missing:
                try:
                    fetched, _ = await self._router.fetch_spot_quotes(missing)
                    for q in fetched:
                        q_map[q.symbol] = q
                except Exception:  # noqa: BLE001
                    pass

        items: list[dict[str, Any]] = []
        for r in rows:
            q = q_map.get(r.symbol)
            live_px = round(float(q.price), 2) if (q and q.price > 0) else None
            live_pct = round(float(q.pct_chg), 2) if q else None
            open_pct = (
                round((q.open - q.prev_close) / q.prev_close * 100.0, 2)
                if (q and q.open > 0 and q.prev_close > 0)
                else live_pct
            )
            auto_hint = ""
            if r.status == "pending" and q is not None and open_pct is not None:
                if r.auction_open_min_pct is not None and r.auction_open_max_pct is not None:
                    if r.auction_open_min_pct <= open_pct <= r.auction_open_max_pct:
                        auto_hint = "竞价落入预期区间"
                    elif open_pct < r.auction_open_min_pct:
                        auto_hint = "开幅不及预期"
                    else:
                        auto_hint = "高开超区间防追高"
                if r.stop_loss and live_px is not None and live_px <= r.stop_loss:
                    auto_hint = "已破止损失效位"
                elif r.entry_price and live_px is not None and abs(live_px - r.entry_price) / r.entry_price <= 0.012:
                    auto_hint = "触及计划买点区"

            items.append(
                {
                    "id": r.id,
                    "trade_date": r.trade_date,
                    "symbol": r.symbol,
                    "name": r.name or (q.name if q else r.symbol),
                    "theme": r.theme,
                    "role": r.role,
                    "auction_open_min_pct": r.auction_open_min_pct,
                    "auction_open_max_pct": r.auction_open_max_pct,
                    "auction_min_amount_wan": r.auction_min_amount_wan,
                    "entry_trigger": r.entry_trigger,
                    "entry_price": r.entry_price,
                    "stop_loss": r.stop_loss,
                    "target_price": r.target_price,
                    "position_pct": r.position_pct,
                    "invalidation_rule": r.invalidation_rule,
                    "status": r.status,
                    "notes": r.notes,
                    "sort_order": r.sort_order,
                    "live_price": live_px,
                    "live_pct_chg": live_pct,
                    "open_pct": open_pct,
                    "auto_hint": auto_hint,
                }
            )
        return {"trade_date": td, "count": len(items), "items": items}

    async def upsert_battle_plan_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        """新增或覆盖一条盘前/盘中作战计划单记录。"""
        sym = normalize_symbol(str(payload["symbol"])).standard
        td = (str(payload.get("trade_date") or "").strip()[:10]) or datetime.now(CN_TZ).date().isoformat()
        name_map, ind_map = await self._get_name_industry_maps()
        nm = str(payload.get("name") or "").strip() or name_map.get(sym, sym)
        th = str(payload.get("theme") or "").strip() or ind_map.get(sym, "")

        async with self._db.session() as sess:
            row = await sess.scalar(
                select(DailyBattlePlanItem).where(
                    DailyBattlePlanItem.trade_date == td,
                    DailyBattlePlanItem.symbol == sym,
                )
            )
            if row is None:
                row = DailyBattlePlanItem(
                    trade_date=td,
                    symbol=sym,
                    name=nm[:64],
                    theme=th[:64],
                    role=str(payload.get("role") or "核心前排")[:32],
                    auction_open_min_pct=payload.get("auction_open_min_pct"),
                    auction_open_max_pct=payload.get("auction_open_max_pct"),
                    auction_min_amount_wan=payload.get("auction_min_amount_wan"),
                    entry_trigger=str(payload.get("entry_trigger") or "")[:160],
                    entry_price=payload.get("entry_price"),
                    stop_loss=payload.get("stop_loss"),
                    target_price=payload.get("target_price"),
                    position_pct=payload.get("position_pct"),
                    invalidation_rule=str(payload.get("invalidation_rule") or "")[:200],
                    status=str(payload.get("status") or "pending")[:24],
                    notes=str(payload.get("notes") or ""),
                    sort_order=int(payload.get("sort_order") or 0),
                    updated_at=datetime.now(UTC),
                )
                sess.add(row)
                await sess.flush()
            else:
                for field_name in (
                    "name", "theme", "role", "auction_open_min_pct", "auction_open_max_pct",
                    "auction_min_amount_wan", "entry_trigger", "entry_price", "stop_loss",
                    "target_price", "position_pct", "invalidation_rule", "status", "notes", "sort_order",
                ):
                    # 和行内编辑一致，省略的字段保持不变，显式 null 清空可选价位。
                    if field_name in payload:
                        setattr(row, field_name, payload[field_name])
                row.updated_at = datetime.now(UTC)
            return {"id": row.id, "trade_date": row.trade_date, "symbol": row.symbol, "status": row.status}

    async def patch_battle_plan_item(self, item_id: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        """行内局部更新作战计划单价格、竞价条件、仓位或盘中状态。"""
        async with self._db.session() as sess:
            row = await sess.get(DailyBattlePlanItem, item_id)
            if row is None:
                return None
            for field_name in (
                "role", "theme", "auction_open_min_pct", "auction_open_max_pct",
                "auction_min_amount_wan", "entry_trigger", "entry_price", "stop_loss",
                "target_price", "position_pct", "invalidation_rule", "status", "notes", "sort_order",
            ):
                if field_name in payload:
                    setattr(row, field_name, payload[field_name])
            row.updated_at = datetime.now(UTC)
            return {"updated": True, "id": row.id, "symbol": row.symbol, "status": row.status}

    async def delete_battle_plan_item(self, item_id: int) -> bool:
        """删除一条作战计划单记录。"""
        async with self._db.session() as sess:
            res = await sess.execute(delete(DailyBattlePlanItem).where(DailyBattlePlanItem.id == item_id))
            return (res.rowcount or 0) > 0

    async def delete_journal_entry(self, entry_id: int) -> bool:
        """删除指定交易日志。"""
        async with self._db.session() as sess:
            res = await sess.execute(
                delete(TradeJournalEntry).where(TradeJournalEntry.id == entry_id)
            )
            return (res.rowcount or 0) > 0

    async def push_review_notification(
        self,
        web_base_url: str,
        *,
        trade_date: str | None = None,
        include_notes: bool = False,
    ) -> list[dict[str, Any]]:
        """推送指定交易日复盘；仅在明确选择时包含该日个人笔记。"""
        review = await self.get_daily_review(trade_date)
        sent = review["sentiment"]
        liq = review["liquidity"]
        sh = next((i for i in review["indices"] if i["symbol"] == "000001.SH"), None)
        top_sec = review["top_sectors"][0] if review["top_sectors"] else None

        md_lines = [
            f"- **情绪阶段**：{sent['stage']}（{sent['score']} 分）· 仓位建议：{sent['position_advice']}",
            f"- **涨跌停生态**：涨停 {sent['limit_up_count']} 家 / 跌停 {sent['limit_down_count']} 家 · 最高 {sent['max_continuous_board']} 板 · 炸板率 {sent['broken_board_rate']}%",
        ]
        if top_sec:
            md_lines.append(
                f"- **主力主攻方向**：{top_sec['theme']}（净流入 {top_sec['main_net_inflow'] / 1e8:+.2f} 亿，领涨：{top_sec['leader_name']}）"
            )
        if review["next_day_watch_pool"]:
            anchors = "、".join(
                f"{w['name']}({w['role']})" for w in review["next_day_watch_pool"][:3]
            )
            md_lines.append(f"- **次日锚定观察**：{anchors}")
        if include_notes and review["user_note"]:
            md_lines.append(f"\n**个人复盘笔记**：\n{review['user_note'][:300]}")

        payload = NotificationPayload(
            topic="review.daily",
            priority=NotifyPriority.P1,
            title=f"AlphaPulse 每日复盘简报 ({review['trade_date']})",
            summary=f"短线情绪处于【{sent['stage']}】，预计全天成交 {liq['predicted_full_day_amount'] / 1e8:.0f} 亿。",
            metrics=[
                MetricItem(
                    label="上证指数",
                    value=f"{sh['price']:.2f} ({sh['pct_chg']:+.2f}%)" if sh else "—",
                    trend="up" if (sh and sh["pct_chg"] >= 0) else "down",
                ),
                MetricItem(
                    label="情绪温度",
                    value=f"{sent['score']} · {sent['stage']}",
                    trend="up"
                    if sent["score"] >= 55
                    else ("down" if sent["score"] < 35 else "warn"),
                ),
                MetricItem(
                    label="连板高度 / 晋级",
                    value=f"{sent['max_continuous_board']}板 ({sent['promotion_rate']}%)",
                    trend="up",
                ),
                MetricItem(
                    label="预计全天量能",
                    value=f"{liq['predicted_full_day_amount'] / 1e8:.0f}亿 ({liq['vs_baseline_pct']:+.1f}%)",
                    trend="up" if liq["vs_baseline_pct"] >= 0 else "down",
                ),
            ],
            markdown_body="\n".join(md_lines),
            tags=[sent["stage"], "每日复盘"],
            action_url=f"{web_base_url.rstrip('/')}/review",
            action_label="打开每日复盘工作台",
        )
        return await self._notifier.dispatch(payload)
