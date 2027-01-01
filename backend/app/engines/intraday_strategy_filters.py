from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import desc, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np

    from app.engines.evolution.market_pulse import MarketPulse
else:
    np = lazy_module("numpy")
from app.core.symbol import MarketBoard, normalize_symbol
from app.engines.technical import TechnicalEngine
from app.engines.universe import StockMicroMetrics
from app.providers.base import QuoteSnapshot
from app.storage.models import (
    COMPARE_GROUPS_KEY,
    CorporateAnnouncement,
    IntradaySignalAction,
    IntradaySignalLog,
    LimitUpDailyRecord,
    PortfolioPosition,
    SymbolBlacklistItem,
    SystemSetting,
    WatchlistItem,
)

from .intraday_strategy_common import DEFENSIVE_ALLOWED_STRATEGIES, STRATEGY_META


class IntradayStrategyEngineFiltersMixin:
    async def set_live_override(self, patch: dict[str, Any]) -> dict[str, Any]:
        """保存盘中临盘覆写配置并即时失效盘中总览缓存。"""
        td = datetime.now(CN_TZ).date().isoformat()
        cur = await self.get_live_override(td)
        for key in (
            "gate_mode_override",
            "ignore_vix_discount",
            "unlock_strategies",
            "max_dist_vwap_override",
            "min_confidence_override",
            "note",
        ):
            if key in patch:
                cur[key] = patch[key]
        if cur["gate_mode_override"] not in ("auto", "OFFENSIVE", "STRUCTURAL_DIVERGENCE", "DEFENSIVE_FREEZE"):
            cur["gate_mode_override"] = "auto"
        cur["trade_date"] = td
        cur["updated_at"] = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        cur["active"] = (
            cur["gate_mode_override"] != "auto"
            or bool(cur["ignore_vix_discount"])
            or bool(cur["unlock_strategies"])
            or cur["max_dist_vwap_override"] is not None
            or cur["min_confidence_override"] is not None
        )
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, self._OVERRIDE_KEY)
            val_str = json.dumps(cur, ensure_ascii=False)
            if row is None:
                sess.add(SystemSetting(key=self._OVERRIDE_KEY, value=val_str, updated_at=datetime.now(UTC)))
            else:
                row.value = val_str
                row.updated_at = datetime.now(UTC)
        await self._cache.invalidate_prefix("intraday:overview:")
        await self._cache.invalidate_prefix("workbench:command_deck:")
        return cur

    async def clear_live_override(self) -> dict[str, Any]:
        """一键复位盘中临盘覆写，回归模型原始判定。"""
        return await self.set_live_override(
            {
                "gate_mode_override": "auto",
                "ignore_vix_discount": False,
                "unlock_strategies": False,
                "max_dist_vwap_override": None,
                "min_confidence_override": None,
                "note": "",
            }
        )

    async def list_blacklist(self) -> list[dict[str, Any]]:
        """列出当前生效的全局屏蔽黑名单（自动过滤已过期条目）。"""
        today_str = datetime.now(CN_TZ).date().isoformat()
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(select(SymbolBlacklistItem).order_by(desc(SymbolBlacklistItem.id)))
            ).scalars().all()
        out: list[dict[str, Any]] = []
        for r in rows:
            if r.expires_date and r.expires_date < today_str:
                continue
            out.append(
                {
                    "id": r.id,
                    "symbol": r.symbol,
                    "name": r.name,
                    "reason": r.reason,
                    "expires_date": r.expires_date,
                    "created_at": r.created_at.isoformat() if r.created_at else "",
                }
            )
        return out

    async def add_blacklist(
        self, raw_symbol: str, *, name: str = "", reason: str | None = None, days: int = 5
    ) -> dict[str, Any]:
        """将标的加入全局黑名单（默认屏蔽 5 个自然日，传 days=0 表示永久）。"""
        sym = normalize_symbol(raw_symbol).standard
        exp_str = (
            (datetime.now(CN_TZ).date() + timedelta(days=max(1, int(days)))).isoformat()
            if days and int(days) > 0
            else None
        )
        async with self._db.session() as sess:
            existing = await sess.scalar(
                select(SymbolBlacklistItem).where(SymbolBlacklistItem.symbol == sym)
            )
            if existing is None:
                existing = SymbolBlacklistItem(
                    symbol=sym,
                    name=name.strip() or sym,
                    reason=reason.strip()[:200] if reason is not None else "手动拉黑降噪",
                    expires_date=exp_str,
                    created_at=datetime.now(UTC),
                )
                sess.add(existing)
            else:
                if name.strip():
                    existing.name = name.strip()
                if reason is not None:
                    existing.reason = reason.strip()[:200]
                existing.expires_date = exp_str
        await self._cache.invalidate_prefix("intraday:overview:")
        return {"symbol": sym, "name": existing.name, "reason": existing.reason, "expires_date": exp_str}

    async def remove_blacklist(self, raw_symbol: str) -> bool:
        """从全局黑名单移除指定标的。"""
        sym = normalize_symbol(raw_symbol).standard
        from sqlalchemy import delete as sa_delete
        async with self._db.session() as sess:
            res = await sess.execute(sa_delete(SymbolBlacklistItem).where(SymbolBlacklistItem.symbol == sym))
            ok = (res.rowcount or 0) > 0
        if ok:
            await self._cache.invalidate_prefix("intraday:overview:")
        return ok

    def has_live_signal(self, signal_id: str, trade_date: str, symbol: str) -> bool:
        return signal_id.startswith(f"{trade_date}:") and self._emitted_signals.get(signal_id) == symbol

    async def set_signal_action(
        self,
        signal_id: str,
        *,
        symbol: str,
        action: str,
        note: str = "",
        trade_date_str: str | None = None,
    ) -> dict[str, Any]:
        """记录或清除某条盘中信号的人工处置状态（ignored / entered / watching / clear）。"""
        td = trade_date_str or trading_calendar.effective_data_trading_day().isoformat()
        std_sym = normalize_symbol(symbol).standard if symbol else ""
        async with self._db.session() as sess:
            row = await sess.scalar(
                select(IntradaySignalAction).where(
                    IntradaySignalAction.trade_date == td,
                    IntradaySignalAction.signal_id == signal_id,
                )
            )
            if action == "clear":
                if row is not None:
                    await sess.delete(row)
            elif row is None:
                row = IntradaySignalAction(
                    trade_date=td,
                    signal_id=signal_id,
                    symbol=std_sym,
                    action=action,
                    note=note.strip()[:200],
                    updated_at=datetime.now(UTC),
                )
                sess.add(row)
            else:
                row.action = action
                row.note = note.strip()[:200]
                row.updated_at = datetime.now(UTC)
        await self._cache.invalidate_prefix("intraday:overview:")
        return {"signal_id": signal_id, "symbol": std_sym, "action": action, "trade_date": td}

    async def get_compare_groups(self) -> list[dict[str, Any]]:
        """获取用户保存的跨板块多股分时联盯分组预设。"""
        default_groups = [
            {"id": "core_dragons", "name": "核心龙头联盯", "symbols": []},
            {"id": "my_holdings", "name": "实盘持仓对照", "symbols": []},
        ]
        async with self._db.read_session() as sess:
            row = await sess.get(SystemSetting, COMPARE_GROUPS_KEY)
            if not row or not row.value:
                return default_groups
            try:
                loaded = json.loads(row.value)
                return loaded if isinstance(loaded, list) and loaded else default_groups
            except json.JSONDecodeError:
                return default_groups

    async def save_compare_groups(self, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """持久化保存跨板块多股分时联盯分组预设。"""
        cleaned: list[dict[str, Any]] = []
        for idx, g in enumerate(groups[:12]):
            gid = str(g.get("id") or f"grp_{idx + 1}").strip()[:40]
            gname = str(g.get("name") or f"联盯组{idx + 1}").strip()[:32]
            syms: list[str] = []
            for s in (g.get("symbols") or [])[:12]:
                try:
                    std = normalize_symbol(str(s)).standard
                    if std not in syms:
                        syms.append(std)
                except ValueError:
                    continue
            cleaned.append({"id": gid, "name": gname, "symbols": syms})
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, COMPARE_GROUPS_KEY)
            val_str = json.dumps(cleaned, ensure_ascii=False)
            if row is None:
                sess.add(SystemSetting(key=COMPARE_GROUPS_KEY, value=val_str, updated_at=datetime.now(UTC)))
            else:
                row.value = val_str
                row.updated_at = datetime.now(UTC)
        return cleaned

    def _pin_triggered_at(
        self, td_str: str, strategy_id: str, symbol: str, dt: datetime
    ) -> str:
        """全天锁定单标的同策略当日首次触发时间戳，杜绝轮询漂移；非交易日或收盘后绝不生成伪实时时间戳（UX-04）。"""
        key = (td_str, strategy_id, symbol)
        now_ts = dt.timestamp()
        prev = self._signal_first_ts.get(key)
        if prev is not None:
            return prev[0]
        if not trading_calendar.is_trading_day(dt.date()) or dt.time() > time(15, 0):
            ts_str = "15:00:00"
        elif dt.time() < time(9, 15):
            ts_str = "09:25:00"
        else:
            ts_str = dt.strftime("%H:%M:%S")
        self._signal_first_ts[key] = (ts_str, now_ts)
        return ts_str

    async def _hydrate_today_triggers(self, td_str: str) -> None:
        """从业务库恢复当日已持久化的首次触发时间与触发价，确保进程重启后首触价与触发后涨幅依然精确。"""
        hydrated_set = getattr(self, "_hydrated_trigger_dates", None)
        if hydrated_set is None:
            self._hydrated_trigger_dates = set()
            hydrated_set = self._hydrated_trigger_dates
        if td_str in hydrated_set:
            return
        self._signal_first_ts = {
            k: v for k, v in self._signal_first_ts.items() if k[0] == td_str
        }
        first_px_map = getattr(self, "_signal_first_price", None)
        if first_px_map is None:
            self._signal_first_price = {}
            first_px_map = self._signal_first_price
        else:
            self._signal_first_price = {
                k: v for k, v in first_px_map.items() if k[0] == td_str
            }
            first_px_map = self._signal_first_price

        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(IntradaySignalLog).where(IntradaySignalLog.trade_date == td_str)
                )
            ).scalars().all()
        for r in rows:
            k = (td_str, r.strategy_id, r.symbol)
            if k not in self._signal_first_ts and r.triggered_at:
                self._signal_first_ts[k] = (r.triggered_at, 0.0)
            if k not in first_px_map and r.trigger_price and r.trigger_price > 0:
                first_px_map[k] = float(r.trigger_price)
        hydrated_set.add(td_str)

    async def _load_red_risk_symbols(self) -> set[str]:
        """从本地公告排雷表极速读取近 30 日红灯标的集合（零额外外部 HTTP）。"""
        cutoff = (date.today() - timedelta(days=30)).isoformat()
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(
                    select(CorporateAnnouncement.symbol).where(
                        CorporateAnnouncement.risk_level == "red",
                        CorporateAnnouncement.publish_date >= cutoff,
                    )
                )
            ).scalars().all()
        return {str(s) for s in rows}

    async def _load_held_and_watched_symbols(self) -> tuple[set[str], set[str], list[PortfolioPosition]]:
        async with self._db.read_session() as sess:
            pf_rows = (
                await sess.execute(
                    select(PortfolioPosition).where(PortfolioPosition.shares > 0)
                )
            ).scalars().all()
            wl_rows = (await sess.execute(select(WatchlistItem.symbol))).scalars().all()
        return {p.symbol for p in pf_rows}, {str(s) for s in wl_rows}, list(pf_rows)

    async def _load_recent_limit_history(
        self, eff_td: date
    ) -> tuple[dict[str, dict[str, Any]], set[str], dict[str, int]]:
        """读取昨日涨停池与过去 6 个交易日连板/20cm 高辨识度标的池。"""
        eff_str = eff_td.isoformat()
        prev_lu_map: dict[str, dict[str, Any]] = {}
        recent_6d_high_recog: dict[str, int] = {}
        prev_broken: set[str] = set()

        async with self._db.read_session() as sess:
            dts = (
                await sess.execute(
                    select(LimitUpDailyRecord.trade_date)
                    .where(LimitUpDailyRecord.trade_date < eff_str)
                    .distinct()
                    .order_by(LimitUpDailyRecord.trade_date.desc())
                    .limit(6)
                )
            ).scalars().all()
            if not dts:
                return prev_lu_map, prev_broken, recent_6d_high_recog

            prev_dt = dts[0]
            rows = (
                await sess.execute(
                    select(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date.in_(list(dts)))
                )
            ).scalars().all()

        for r in rows:
            if r.trade_date == prev_dt:
                if r.pool_type == "limit_up":
                    prev_lu_map[r.symbol] = {
                        "symbol": r.symbol,
                        "name": r.name,
                        "theme": r.theme,
                        "continuous_boards": int(r.continuous_boards or 1),
                        "amount": float(r.amount or 0.0),
                    }
                elif r.pool_type == "broken":
                    prev_broken.add(r.symbol)
            if r.pool_type == "limit_up":
                board = normalize_symbol(r.symbol).board
                is_20cm = board in (MarketBoard.CHINEXT, MarketBoard.STAR)
                if int(r.continuous_boards or 1) >= 2 or is_20cm:
                    recent_6d_high_recog[r.symbol] = max(
                        recent_6d_high_recog.get(r.symbol, 0), int(r.continuous_boards or 1)
                    )
        return prev_lu_map, prev_broken, recent_6d_high_recog

    def _compute_daily_metrics_batch(
        self, symbols: list[str], eff_td: date
    ) -> dict[str, dict[str, Any]]:
        """单次 DuckDB 批量拉取候选标的近 65 日前复权日线，计算 MA/RPS20/回撤/昨阴半分位/ATR14。"""
        if not symbols:
            return {}
        bars_map = self._lake.get_daily_bars_batch(list(dict.fromkeys(symbols)), limit_per_symbol=65)
        eff_iso = eff_td.isoformat()
        out: dict[str, dict[str, Any]] = {}
        ret20_list: list[tuple[str, float]] = []

        for sym, df in bars_map.items():
            if df.is_empty() or len(df) < 2:
                continue
            rows = [r for r in df.to_dicts() if str(r["trade_date"])[:10] < eff_iso]
            if len(rows) < 2:
                rows = df.to_dicts()
            closes = [float(r["close"]) for r in rows]
            highs = [float(r["high"]) for r in rows]
            lows = [float(r["low"]) for r in rows]
            amts = [float(r.get("amount") or 0.0) for r in rows]
            n = len(closes)

            def _ma(k: int, arr: list[float] = closes) -> float:
                seg = arr[-k:] if len(arr) >= k else arr
                return sum(seg) / max(1, len(seg))

            c_prev = closes[-1]
            ma5 = _ma(5)
            ma10 = _ma(10)
            ma20 = _ma(20)
            ret20 = ((c_prev / closes[-20] - 1.0) * 100.0) if n >= 20 and closes[-20] > 0 else (
                (c_prev / closes[0] - 1.0) * 100.0 if closes[0] > 0 else 0.0
            )
            hi60 = max(highs[-60:]) if highs else c_prev
            dd60 = ((c_prev - hi60) / hi60 * 100.0) if hi60 > 0 else 0.0
            hi15_close = max(closes[-15:]) if closes else c_prev
            hi20 = max(highs[-20:]) if highs else c_prev
            avg_amt_5d = sum(amts[-5:]) / max(1, len(amts[-5:]))

            c_arr = np.asarray(closes, dtype=np.float64)
            h_arr = np.asarray(highs, dtype=np.float64)
            l_arr = np.asarray(lows, dtype=np.float64)
            std20 = float(np.std(c_arr[-20:])) if n >= 20 else float(np.std(c_arr))
            boll_upper = ma20 + 2.0 * std20
            atr_arr = TechnicalEngine._calc_atr(h_arr, l_arr, c_arr, min(14, max(2, n - 1)))
            atr14 = float(atr_arr[-1]) if len(atr_arr) > 0 and not math.isnan(float(atr_arr[-1])) else c_prev * 0.025

            y_bar = rows[-1]
            y_open = float(y_bar.get("open") or c_prev)
            y_close = c_prev
            y_pct = float(y_bar.get("pct_chg") or 0.0)
            if y_pct == 0.0 and n >= 2 and closes[-2] > 0:
                y_pct = round((y_close / closes[-2] - 1.0) * 100.0, 2)
            y_turn = float(y_bar.get("turnover_rate") or 0.0)

            out[sym] = {
                "close_prev": c_prev,
                "ma5": ma5,
                "ma10": ma10,
                "ma20": ma20,
                "ret_20d": round(ret20, 2),
                "rps20": 50.0,
                "drawdown_60d": round(dd60, 2),
                "high_15d_close": hi15_close,
                "high_20d": hi20,
                "boll_upper": boll_upper,
                "atr14": atr14,
                "avg_amt_5d": avg_amt_5d,
                "y_open": y_open,
                "y_close": y_close,
                "y_mid": (y_open + y_close) / 2.0,
                "y_pct_chg": y_pct,
                "y_turnover": y_turn,
            }
            ret20_list.append((sym, ret20))

        # 横截面欧奈尔 RPS20 百分位
        if ret20_list:
            ret20_list.sort(key=lambda x: x[1])
            total_n = len(ret20_list)
            for idx, (sym, _) in enumerate(ret20_list):
                out[sym]["rps20"] = round((idx + 1) / total_n * 100.0, 1) if total_n > 1 else 80.0
        return out

    async def _load_derivatives_pulse_safe(self) -> dict[str, Any]:
        if self._options is None:
            return {}
        try:
            return await asyncio.wait_for(
                self._options.get_intraday_derivatives_pulse(), timeout=0.8
            )
        except Exception:  # noqa: BLE001
            return {}

    async def _apply_four_layer_overlay_safe(
        self, base_gate: dict[str, Any], *, now: datetime | None = None
    ) -> dict[str, Any]:
        """在现有国内 GATE-01 之上透明叠加全球宏观尾部风险与事件护栏（超时/缺省自动零损耗退回）。"""
        if self._fusion is None:
            return base_gate
        try:
            gm, ev_guard = await asyncio.gather(
                self._fusion.get_global_macro_snapshot_fast(),
                self._fusion.get_event_risk_guard(now=now),
            )
            pol_reg = getattr(self, "_policy", None)
            fusion_pol = pol_reg.get_policy("fusion.cross_market") if pol_reg is not None else None
            return self._fusion.compute_four_layer_gate_overlay(
                base_gate=base_gate,
                global_macro=gm,
                event_guard=ev_guard,
                fusion_policy=fusion_pol,
            )
        except Exception:  # noqa: BLE001
            return base_gate

    async def evaluate_live_gate(self, now: datetime | None = None) -> dict[str, Any]:
        """聚合全市场广度、情绪炸板、动态量能、期指基差、衍生品与全球宏观事件护栏计算四层总闸门。"""
        sent_pack = await self._short_term.get_sentiment_and_ladder(exclude_st=True)
        dist = await self._universe.get_market_breadth_distribution(exclude_st=True)
        anom = await self._short_term.get_anomaly_and_capital_flow(now=now)
        macro = await self._macro.get_macro_overview()
        deriv = await self._load_derivatives_pulse_safe()
        base_gate = self._evaluate_gate_from_inputs(
            sent_pack, dist, anom, macro, deriv=deriv, now=now,
            pulse=await self._index_snapshot(now),
        )
        return await self._apply_four_layer_overlay_safe(base_gate, now=now)

    async def _index_snapshot(self, now: datetime | None) -> MarketPulse | None:
        service = getattr(self, "_market_pulse", None)
        return await service.snapshot(now) if service is not None else None

    def _evaluate_gate_from_inputs(
        self,
        sent_pack: dict[str, Any],
        dist: dict[str, Any],
        anom: dict[str, Any],
        macro: dict[str, Any],
        deriv: dict[str, Any] | None = None,
        now: datetime | None = None,
        observation: dict[str, Any] | None = None,
        pulse: MarketPulse | None = None,
    ) -> dict[str, Any]:
        s_obj = sent_pack.get("sentiment") or {}
        liq = anom.get("liquidity_overview") or {}
        d_obj = deriv or {}
        im_row = next(
            (r for r in (macro.get("futures_basis") or []) if r.get("contract") == "IM0"),
            None,
        )
        if_row = next(
            (r for r in (macro.get("futures_basis") or []) if r.get("contract") == "IF0"),
            None,
        )
        breadth_value = dist.get("up_ratio")
        if breadth_value is None:
            breadth_value = s_obj.get("up_ratio")
        sentiment = s_obj.get("score")
        has_market_inputs = all(
            val is not None
            for val in (sentiment, breadth_value, s_obj.get("broken_board_rate"), s_obj.get("limit_down_count"))
        ) and dist.get("sample_count") != 0
        gate_policy = None
        policy_reg = getattr(self, "_policy", None)
        if policy_reg is not None:
            try:
                gate_policy = policy_reg.get_policy("intraday.regime_gate")
            except Exception:  # noqa: BLE001
                gate_policy = None
        zt_touch_cnt = int(s_obj.get("limit_up_count") or 0) + int((dist or {}).get("broken_board_count") or 0)
        inputs = dict(
            sentiment_score=float(sentiment) if sentiment is not None else 0.0,
            broken_board_rate=float(s_obj.get("broken_board_rate") or 0.0),
            limit_down_count=int(s_obj.get("limit_down_count") or 0),
            up_ratio=float(breadth_value) if breadth_value is not None else 0.0,
            median_pct=float(dist.get("median_pct") or 0.0),
            yellow_white_diff=float(dist.get("scissors_diff") or 0.0),
            touch_count=zt_touch_cnt,
            prev_zt_premium=float(s_obj["prev_zt_premium"]) if s_obj.get("prev_zt_premium") is not None else None,
            im_basis_annualized_pct=(
                float(im_row["annualized_basis_pct"]) if im_row is not None else None
            ),
            if_basis_annualized_pct=(
                float(if_row["annualized_basis_pct"]) if if_row is not None else None
            ),
            volume_vs_ma5_pct=float(liq.get("vs_baseline_pct") or 0.0),
            option_oi_pcr=d_obj.get("oi_pcr"),
            option_net_gex_yi=d_obj.get("net_gex_yi"),
            cffex_im_net_chg=d_obj.get("cffex_im_net_chg"),
            index_adjustment=pulse.gate_adjustment if has_market_inputs and pulse and pulse.status == "active" else 0.0,
            now=now,
        )
        result = self.gate.evaluate(**inputs, gate_policy=gate_policy)
        if pulse and result.get("index_adjustment"):
            result["index_quote_as_of"] = pulse.as_of
            result["index_expires_at"] = pulse.expires_at
        if observation is not None and has_market_inputs:
            observation.update({key: value for key, value in inputs.items() if key != "now"})
            observation["timestamp"] = result["as_of"]
        result["market_inputs_available"] = has_market_inputs
        if not has_market_inputs:
            result.update(
                mode="DEFENSIVE_FREEZE",
                position_cap_pct=0,
                allowed_strategies=list(DEFENSIVE_ALLOWED_STRATEGIES),
                action_headline="缺少有效市场情绪/宽度样本，暂无法判断市场阶段，暂停开新仓信号。",
            )
        return result

    def _build_signal(
        self,
        *,
        td_str: str,
        dt: datetime,
        strategy_id: str,
        sub_tag: str,
        q: QuoteSnapshot,
        micro: StockMicroMetrics,
        theme: str,
        confidence_score: float,
        entry_zone: str,
        stop_loss_price: float | None,
        stop_rule: str,
        reasons: list[str],
        linked_leader: str | None = None,
        risk_level: Literal["green", "yellow"] = "green",
    ) -> dict[str, Any]:
        """构造严格对齐 Section 6.2 TypeScript IntradayStrategySignal 契约的信号字典。"""
        triggered_at = self._pin_triggered_at(td_str, strategy_id, q.symbol, dt)
        first_px_map = getattr(self, "_signal_first_price", None)
        if first_px_map is None:
            self._signal_first_price = {}
            first_px_map = self._signal_first_price
        cur_px = round(q.price, 3)
        safe_stop = round(stop_loss_price, 3) if stop_loss_price is not None else None
        # 多头开仓策略（非持仓做 T 信号）硬止损必须严格低于现价，防止边界贴价导致 0%/负风险距离
        if (
            strategy_id != "strat_07_holding_t0"
            and safe_stop is not None
            and cur_px > 0
            and (safe_stop <= 0 or safe_stop >= cur_px)
        ):
            safe_stop = round(cur_px * 0.985, 3)
        trig_px = first_px_map.setdefault((td_str, strategy_id, q.symbol), cur_px)
        is_live_now = trading_calendar.is_trading_day(dt.date()) and time(9, 25) <= dt.time() <= time(15, 0)
        post_pnl = (
            round((cur_px - trig_px) / trig_px * 100.0, 2)
            if is_live_now and trig_px > 0 and cur_px > 0
            else None
        )
        return {
            "signal_id": f"{td_str}:{strategy_id}:{q.symbol}",
            "strategy_id": strategy_id,
            "strategy_name": STRATEGY_META[strategy_id]["name"],
            "sub_tag": sub_tag,
            "triggered_at": triggered_at,
            "symbol": q.symbol,
            "name": q.name,
            "theme": theme,
            "price": cur_px,
            "trigger_price": trig_px if is_live_now else None,
            "post_trigger_pnl_pct": post_pnl,
            "pct_chg": round(q.pct_chg, 2),
            "vwap": round(micro.vwap, 3),
            "dist_vwap_pct": round(micro.dist_vwap_pct, 2),
            "ret_3m": round(micro.ret_3m, 2),
            "vol_burst_3m": round(micro.vol_burst_3m, 2),
            "turnover_rate": round(float(q.turnover_rate or 0.0), 2),
            "amount_yi": round(q.amount / 1e8, 2),
            "confidence_score": round(max(10.0, min(99.0, confidence_score)), 1),
            "linked_leader": linked_leader,
            "entry_zone": entry_zone,
            "stop_loss_price": safe_stop,
            "stop_rule": stop_rule,
            "risk_level": risk_level,
            "reasons": reasons,
        }
