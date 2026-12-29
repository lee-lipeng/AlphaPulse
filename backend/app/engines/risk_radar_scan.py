from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from loguru import logger
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ, trading_calendar
from app.core.symbol import MarketBoard, normalize_mv_yi, normalize_symbol
from app.providers.base import QuoteSnapshot
from app.storage.models import PortfolioPosition, Security, SystemSetting

from .risk_radar_common import (
    _PORTFOLIO_CAPITAL_KEY,
    evaluate_structural_risk_flags,
)


class RiskRadarEngineScanMixin:
    async def scan_stock_risk(
        self, raw_symbol: str, spot: QuoteSnapshot | None = None
    ) -> dict[str, Any]:
        """对单只标的执行基本面估值 + 交易制度状态 + 官方异动监控 + 正式公告多级并发排雷扫描（OPT-15）。"""
        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard
        is_idx = sym_info.is_index
        is_etf = sym_info.board == MarketBoard.ETF

        if spot is None:
            try:
                quotes, _ = await self._router.fetch_spot_quotes([symbol])
                spot = quotes[0] if quotes else None
            except Exception:  # noqa: BLE001
                spot = None

        async with self._db.read_session() as sess:
            sec = await sess.get(Security, symbol)

        name = (spot.name if spot and spot.name else "") or (sec.name if sec else "") or symbol
        is_st = bool((sec and sec.is_st) or ("ST" in name.upper()) or ("退" in name))
        price = float(spot.price) if (spot and spot.price > 0) else 0.0

        # 读取行情快照或 DuckDB 估值快照中的真实 PE(TTM) / PB / 总市值（自适应元/亿元折算）
        pe_ttm = spot.pe_ttm if (spot and spot.pe_ttm is not None) else None
        pb = spot.pb if (spot and spot.pb is not None) else None
        total_mv_yi = normalize_mv_yi(spot.total_mv) if spot else None

        if pe_ttm is None and not is_idx and not is_etf:
            try:
                val_map = await self._lake.run_async(
                    lambda: self._lake.get_latest_valuations([symbol])
                )
                if symbol in val_map:
                    v = val_map[symbol]
                    pe_ttm = v.get("pe_ttm")
                    pb = pb if pb is not None else v.get("pb")
                    if total_mv_yi is None and v.get("total_mv") is not None:
                        total_mv_yi = normalize_mv_yi(v["total_mv"])
            except Exception:  # noqa: BLE001
                pass

        # 并发拉取正式公告、结构化风控画像与交易所官方异动监控名单（压降端到端排雷延迟 ~50%）
        async def _safe_structural() -> dict[str, Any]:
            if is_idx or is_etf:
                return {}
            try:
                return await self._fetch_structural_risk_profile(symbol)
            except Exception:  # noqa: BLE001
                return {}

        async def _safe_abn_monitor() -> dict[str, Any] | None:
            if is_idx or is_etf:
                return None
            abn_map = await self._get_fuyao_abnormal_monitor_map()
            return abn_map.get(symbol)

        (announcements, ann_status), structural_risks, abnormal_monitor = await asyncio.gather(
            self.fetch_cninfo_announcements(symbol, limit=25),
            _safe_structural(),
            _safe_abn_monitor(),
        )

        # 超短线核心监管红线检测（10日+100% / 30日+200% 偏离，覆盖非连板趋势大牛股）
        reg_redline = await self._regulatory_redline(symbol, price, is_idx, is_etf)

        red_flags: list[str] = []
        yellow_flags: list[str] = []

        if not is_idx and not is_etf:
            if abnormal_monitor is not None:
                abn_range = f"{abnormal_monitor['start_date']} ~ {abnormal_monitor['end_date']}"
                if abnormal_monitor.get("is_severe"):
                    red_flags.append(
                        f"交易所官方{abnormal_monitor['monitor_label']}监控：监控区间 {abn_range}，高度警惕停牌核查与流动性折价"
                    )
                else:
                    yellow_flags.append(
                        f"交易所官方{abnormal_monitor['monitor_label']}名单：监控区间 {abn_range}，留意监管压异动节奏"
                    )
            if reg_redline is not None:
                d10 = float(reg_redline["dev_10d_max_pct"])
                d30 = float(reg_redline.get("dev_30d_max_pct") or 0.0)
                if d10 >= 98.0 or d30 >= 198.0:
                    red_flags.append(
                        f"监管严重异动红线：近10日最大偏离 {d10:+.1f}%（近30日 {d30:+.1f}%，基准 {reg_redline['benchmark']}），高度警惕停牌核查/核按钮"
                    )
                elif d10 >= 80.0 or d30 >= 170.0:
                    yellow_flags.append(
                        f"逼近严重异动红线：近10日最大偏离 {d10:+.1f}%（近30日 {d30:+.1f}%），留意压异动与监管压制"
                    )
            if is_st:
                red_flags.append(f"交易风险警示：{name} 处于 ST/*ST 或退市整理状态")
            if 0 < price < 1.50:
                red_flags.append(f"面值退市高危：最新价 {price:.2f} 元逼近 1.00 元面值退市红线")

            s_red, s_yellow = evaluate_structural_risk_flags(structural_risks, thresholds=self._runtime_config.current.risk_radar)
            red_flags.extend(s_red[:3])
            yellow_flags.extend(s_yellow[:3])

            for ann in announcements:
                if ann["risk_level"] == "red" and len(red_flags) < 6:
                    red_flags.append(f"[{ann['publish_date']} {ann['category']}] {ann['title']}")
                elif ann["risk_level"] == "yellow" and len(yellow_flags) < 6:
                    yellow_flags.append(f"[{ann['publish_date']} {ann['category']}] {ann['title']}")

            if pe_ttm is not None and pe_ttm < 0:
                yellow_flags.append("盈利警示：滚动市盈率 PE(TTM) 为负，最近滚动四季度处于亏损状态")
            elif pe_ttm is not None and pe_ttm > 160:
                yellow_flags.append(f"高估值波动关注：当前滚动 PE(TTM) 达 {pe_ttm:.1f} 倍，业绩兑现敏感度高")

            if (
                spot
                and spot.pct_chg <= -7.0
                and spot.turnover_rate is not None
                and spot.turnover_rate >= 12.0
            ):
                yellow_flags.append(
                    f"放量重挫警示：日内跌幅 {spot.pct_chg:.2f}% 且换手率 {spot.turnover_rate:.1f}%，短线筹码松动"
                )

        if red_flags:
            risk_level = "red"
            label = "红灯高危排雷"
            summary = f"检测到 {len(red_flags)} 项高危风险信号，左侧抄底自动熔断拦截，建议严格规避。"
        elif yellow_flags:
            risk_level = "yellow"
            label = "黄灯审慎关注"
            summary = f"未见退市/立案级硬伤，但存在 {len(yellow_flags)} 项估值或公告关注事项，建议控制单票仓位。"
        else:
            risk_level = "green"
            label = "绿灯常态安全"
            summary = "近期正式公告与交易状态未见明显排雷红黄灯异常。"

        positive_catalysts = [
            f"[{a['publish_date']}] {a['title']}"
            for a in announcements
            if a["category"] == "回购/增持/催化"
        ][:3]

        return {
            "symbol": symbol,
            "name": name,
            "risk_level": risk_level,
            "label": label,
            "summary": summary,
            "red_flags": red_flags,
            "yellow_flags": yellow_flags,
            "positive_catalysts": positive_catalysts,
            "valuation": {
                "pe_ttm": round(float(pe_ttm), 2) if pe_ttm is not None else None,
                "pb": round(float(pb), 2) if pb is not None else None,
                "total_mv_yi": total_mv_yi,
            },
            "structural_risks": structural_risks or None,
            "abnormal_monitor": abnormal_monitor,
            "announcements": announcements,
            "data_status": ann_status,
        }

    async def _regulatory_redline(self, symbol, price, is_idx, is_etf):
        reg_redline: dict[str, Any] | None = None
        if not is_idx and not is_etf:
            try:
                from app.core.symbol import (
                    get_regulatory_benchmark,
                    get_regulatory_benchmark_fallback,
                )

                b_sym = get_regulatory_benchmark(symbol)

                def _load_reg_dfs() -> tuple[str, Any, Any]:
                    bs = b_sym
                    bdf = self._lake.get_daily_bars(bs, limit=35, is_index=True, adjust="none")
                    if bdf.is_empty() or len(bdf) < 12:
                        bs = get_regulatory_benchmark_fallback(bs)
                        bdf = self._lake.get_daily_bars(bs, limit=35, is_index=True, adjust="none")
                    sdf = self._lake.get_daily_bars(symbol, limit=35, adjust="qfq")
                    return bs, bdf, sdf

                b_sym, b_df, s_df = await self._lake.run_async(_load_reg_dfs)
                if not s_df.is_empty() and not b_df.is_empty() and len(s_df) >= 3:
                    b_map = {
                        str(r["trade_date"])[:10]: float(r["close"])
                        for r in b_df.select(["trade_date", "close"]).to_dicts()
                        if r.get("close")
                    }
                    s_rows = s_df.select(["trade_date", "close"]).to_dicts()
                    cur_px = price if price > 0 else float(s_rows[-1]["close"] or 0.0)
                    cur_dt = datetime.now(CN_TZ).date().isoformat()
                    b_cur = (
                        b_map.get(cur_dt)
                        or b_map.get(str(s_rows[-1]["trade_date"])[:10])
                        or (list(b_map.values())[-1] if b_map else 0.0)
                    )
                    max_dev10 = -999.0
                    max_dev30 = -999.0
                    for k in range(1, min(11, len(s_rows))):
                        r_k = s_rows[-1 - k]
                        p_k = float(r_k["close"] or 0.0)
                        b_k = b_map.get(str(r_k["trade_date"])[:10])
                        if p_k > 0 and b_k and b_k > 0 and b_cur > 0:
                            dv = ((cur_px / p_k - 1.0) - (b_cur / b_k - 1.0)) * 100.0
                            if dv > max_dev10:
                                max_dev10 = dv
                    for k in range(1, min(31, len(s_rows))):
                        r_k = s_rows[-1 - k]
                        p_k = float(r_k["close"] or 0.0)
                        b_k = b_map.get(str(r_k["trade_date"])[:10])
                        if p_k > 0 and b_k and b_k > 0 and b_cur > 0:
                            dv = ((cur_px / p_k - 1.0) - (b_cur / b_k - 1.0)) * 100.0
                            if dv > max_dev30:
                                max_dev30 = dv
                    if max_dev10 > -900:
                        reg_redline = {
                            "benchmark": b_sym,
                            "dev_10d_max_pct": round(max_dev10, 2),
                            "dev_30d_max_pct": round(max_dev30, 2) if max_dev30 > -900 else None,
                        }
            except Exception:  # noqa: BLE001
                reg_redline = None
        return reg_redline

    # =========================================================================
    # 2. OPT-19：「以损定仓」动态头寸与赔率测算器
    # =========================================================================
    @staticmethod
    def calculate_position_size(
        capital: float,
        risk_pct: float,
        raw_symbol: str,
        entry_price: float,
        stop_loss_price: float,
        target_price: float | None = None,
        max_single_weight_pct: float = 35.0,
    ) -> dict[str, Any]:
        """根据账户本金、单笔最大可承受亏损比例与止损距离精确计算建议买入股数（OPT-19）。"""
        if capital <= 0:
            raise ValueError("账户总资金必须大于 0")
        if entry_price <= 0 or stop_loss_price <= 0:
            raise ValueError("计划买入价与止损价必须大于 0")
        if stop_loss_price >= entry_price:
            raise ValueError("多头开仓止损价必须低于计划买入价")

        risk_pct = max(0.1, min(10.0, float(risk_pct)))
        max_single_weight_pct = max(5.0, min(100.0, float(max_single_weight_pct)))

        sym_info = normalize_symbol(raw_symbol)
        is_etf = sym_info.board == MarketBoard.ETF
        is_star = sym_info.board == MarketBoard.STAR

        # 双边交易摩擦成本（股票含卖出印花税约 0.19%，场内 ETF 免印花税约 0.14%）
        friction_rate = 0.0014 if is_etf else 0.0019
        per_share_loss = (entry_price - stop_loss_price) + entry_price * friction_rate
        max_risk_budget = capital * (risk_pct / 100.0)

        raw_shares = max_risk_budget / per_share_loss
        max_weight_shares = (capital * (max_single_weight_pct / 100.0)) / entry_price
        capped_by_weight = raw_shares > max_weight_shares
        effective_raw_shares = min(raw_shares, max_weight_shares)

        warnings: list[str] = []
        if is_star:
            lot_rule = "科创板规则：单笔申报最低 200 股起（按百股整手取整）"
            if effective_raw_shares < 200:
                shares = 0
                warnings.append("当前风控预算或本金不足科创板最低 200 股起购门槛，建议收窄止损或放弃该笔交易")
            else:
                shares = max(200, (int(effective_raw_shares) // 100) * 100)
        else:
            lot_rule = "A股整手规则：按 100 股（1手）向下取整"
            shares = (int(effective_raw_shares) // 100) * 100
            if shares == 0:
                warnings.append("当前风控预算不足买入 1 手（100股），请检查股价与资金规模匹配度")

        if capped_by_weight and shares > 0:
            warnings.append(f"因止损距离较窄，仓位已自动受单票上限（{max_single_weight_pct:.0f}%）封顶保护")

        pos_value = round(shares * entry_price, 2)
        pos_weight_pct = round(pos_value / capital * 100.0, 2)
        actual_max_loss = round(shares * per_share_loss, 2)
        actual_risk_pct = round(actual_max_loss / capital * 100.0, 2)
        stop_dist_pct = round((entry_price - stop_loss_price) / entry_price * 100.0, 2)

        rr_ratio: float | None = None
        expected_profit_yuan: float | None = None
        if target_price is not None and target_price > entry_price:
            net_gain_per_share = max(0.0, (target_price - entry_price) - entry_price * friction_rate)
            rr_ratio = round(net_gain_per_share / per_share_loss, 2) if per_share_loss > 0 else 0.0
            expected_profit_yuan = round(shares * net_gain_per_share, 2)
            if rr_ratio < 2.0:
                warnings.append(f"扣费后净盈亏比仅 {rr_ratio:.2f}:1（低于 2.0:1 实战基准），赔率偏低需谨慎")

        return {
            "symbol": sym_info.standard,
            "capital": round(capital, 2),
            "risk_pct": risk_pct,
            "entry_price": round(entry_price, 3 if is_etf else 2),
            "stop_loss_price": round(stop_loss_price, 3 if is_etf else 2),
            "target_price": round(target_price, 3 if is_etf else 2) if target_price else None,
            "stop_distance_pct": stop_dist_pct,
            "friction_rate_pct": round(friction_rate * 100.0, 2),
            "suggested_shares": shares,
            "suggested_lots": shares // 100,
            "position_value": pos_value,
            "position_weight_pct": pos_weight_pct,
            "max_risk_budget_yuan": round(max_risk_budget, 2),
            "actual_max_loss_yuan": actual_max_loss,
            "actual_risk_pct": actual_risk_pct,
            "risk_reward_ratio": rr_ratio,
            "expected_profit_yuan": expected_profit_yuan,
            "capped_by_weight": capped_by_weight,
            "lot_rule": lot_rule,
            "warnings": warnings,
        }

    # =========================================================================
    # 3. OPT-18：本地隐私优先模拟持仓与组合风控体检（Local-First）
    # =========================================================================
    async def get_total_capital(self) -> float:
        """读取本地模拟账户总本金设置（默认 500,000 元）。"""
        async with self._db.read_session() as sess:
            row = await sess.get(SystemSetting, _PORTFOLIO_CAPITAL_KEY)
            if row and row.value:
                try:
                    val = float(row.value)
                    if val > 0:
                        return val
                except ValueError:
                    pass
        return self._runtime_config.current.risk_radar.default_portfolio_capital

    async def set_total_capital(self, capital: float) -> float:
        """更新本地模拟账户总本金。"""
        if capital <= 0:
            raise ValueError("模拟账户总本金必须大于 0")
        val = round(float(capital), 2)
        async with self._db.session() as sess:
            row = await sess.get(SystemSetting, _PORTFOLIO_CAPITAL_KEY)
            if row is None:
                sess.add(SystemSetting(key=_PORTFOLIO_CAPITAL_KEY, value=str(val), updated_at=datetime.now(UTC)))
            else:
                row.value = str(val)
                row.updated_at = datetime.now(UTC)
        return val

    async def upsert_position(
        self,
        raw_symbol: str,
        shares: int,
        avg_cost: float,
        stop_loss: float | None = None,
        target_price: float | None = None,
        theme: str = "",
        thesis: str = "",
    ) -> dict[str, Any]:
        """新增或更新单笔本地模拟持仓。"""
        if shares <= 0:
            raise ValueError("持仓股数必须为正整数")
        if avg_cost <= 0:
            raise ValueError("持仓成本价必须大于 0")

        sym_info = normalize_symbol(raw_symbol)
        symbol = sym_info.standard

        sec_name = ""
        sec_theme = theme.strip()
        async with self._db.session() as sess:
            sec = await sess.get(Security, symbol)
            if sec:
                sec_name = sec.name
                if not sec_theme and sec.industry:
                    sec_theme = sec.industry

        if not sec_name:
            try:
                quotes, _ = await self._router.fetch_spot_quotes([symbol])
                if quotes and quotes[0].name:
                    sec_name = quotes[0].name
            except Exception:  # noqa: BLE001
                pass
        sec_name = sec_name or symbol
        sec_theme = sec_theme or ("场内ETF" if sym_info.board == MarketBoard.ETF else "A股自选")
        today_str = datetime.now(CN_TZ).strftime("%Y-%m-%d")

        async with self._db.session() as sess:
            existing = await sess.scalar(
                select(PortfolioPosition).where(PortfolioPosition.symbol == symbol)
            )
            if existing is None:
                pos = PortfolioPosition(
                    symbol=symbol,
                    name=sec_name[:64],
                    theme=sec_theme[:64],
                    shares=int(shares),
                    avg_cost=round(float(avg_cost), 3),
                    stop_loss=round(float(stop_loss), 3) if stop_loss else None,
                    target_price=round(float(target_price), 3) if target_price else None,
                    thesis=thesis.strip()[:255],
                    opened_at=today_str,
                    updated_at=datetime.now(UTC),
                )
                sess.add(pos)
            else:
                existing.name = sec_name[:64]
                existing.theme = sec_theme[:64]
                existing.shares = int(shares)
                existing.avg_cost = round(float(avg_cost), 3)
                # 防止局部编辑持仓（如首页仅改股数/止损）时静默清空已设止盈目标价或止损位
                if stop_loss is not None:
                    existing.stop_loss = round(float(stop_loss), 3) if stop_loss > 0 else None
                if target_price is not None:
                    existing.target_price = round(float(target_price), 3) if target_price > 0 else None
                if thesis.strip():
                    existing.thesis = thesis.strip()[:255]
                existing.updated_at = datetime.now(UTC)

        return await self.get_portfolio_overview()

    async def patch_position(
        self,
        raw_symbol: str,
        *,
        shares: int | None = None,
        avg_cost: float | None = None,
        stop_loss: float | None = None,
        clear_stop_loss: bool = False,
        target_price: float | None = None,
        clear_target_price: bool = False,
        theme: str | None = None,
        thesis: str | None = None,
    ) -> dict[str, Any]:
        """精确局部更新持仓字段（支持盘中行内秒改止损/止盈/备注而不误清其他字段）。"""
        symbol = normalize_symbol(raw_symbol).standard
        async with self._db.session() as sess:
            existing = await sess.scalar(
                select(PortfolioPosition).where(PortfolioPosition.symbol == symbol)
            )
            if existing is None:
                raise ValueError(f"本地模拟持仓中未找到 {symbol}")
            if shares is not None and shares > 0:
                existing.shares = int(shares)
            if avg_cost is not None and avg_cost > 0:
                existing.avg_cost = round(float(avg_cost), 3)
            if clear_stop_loss:
                existing.stop_loss = None
            elif stop_loss is not None and stop_loss > 0:
                existing.stop_loss = round(float(stop_loss), 3)
            if clear_target_price:
                existing.target_price = None
            elif target_price is not None and target_price > 0:
                existing.target_price = round(float(target_price), 3)
            if theme is not None and theme.strip():
                existing.theme = theme.strip()[:64]
            if thesis is not None:
                existing.thesis = thesis.strip()[:255]
            existing.updated_at = datetime.now(UTC)
        return await self.get_portfolio_overview()

    async def delete_position(self, raw_symbol: str) -> dict[str, Any]:
        """移除指定本地模拟持仓记录。"""
        symbol = normalize_symbol(raw_symbol).standard
        async with self._db.session() as sess:
            await sess.execute(delete(PortfolioPosition).where(PortfolioPosition.symbol == symbol))
        return await self.get_portfolio_overview()

    async def get_portfolio_overview(
        self,
        sentiment_score: float | None = None,
        sentiment_stage: str = "",
        gate_cap_pct: float | None = None,
        gate_mode: str = "",
    ) -> dict[str, Any]:
        """获取本地模拟持仓实时盈亏、行业暴露集中度与止损/情绪纪律体检（OPT-18）。"""
        total_capital = await self.get_total_capital()
        async with self._db.read_session() as sess:
            rows = (
                await sess.execute(select(PortfolioPosition).order_by(PortfolioPosition.id))
            ).scalars().all()
            # 按 A 股 T+1 制度核算当日新买入冻结股数（场内 ETF 豁免 T+0）
            from app.storage.models import TradeExecution
            today_cn_str = trading_calendar.last_trading_day(datetime.now(CN_TZ).date()).isoformat()
            today_buys_rows = (
                await sess.execute(
                    select(TradeExecution.symbol, TradeExecution.shares).where(
                        TradeExecution.trade_date == today_cn_str,
                        TradeExecution.side.in_(["buy", "t_buy"]),
                    )
                )
            ).all()
        today_bought_map: dict[str, int] = {}
        for b_sym, b_sh in today_buys_rows:
            today_bought_map[str(b_sym)] = today_bought_map.get(str(b_sym), 0) + int(b_sh or 0)

        syms = [r.symbol for r in rows]
        q_map: dict[str, QuoteSnapshot] = {}
        if syms:
            try:
                quotes, _ = await self._router.fetch_spot_quotes(syms)
                q_map = {q.symbol: q for q in quotes}
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"模拟持仓实时行情刷新回退成本价: {exc}")

        positions_out: list[dict[str, Any]] = []
        total_mv = 0.0
        total_cost = 0.0
        theme_mv_map: dict[str, float] = {}
        discipline_warnings: list[str] = []

        for r in rows:
            q = q_map.get(r.symbol)
            mkt_price = float(q.price) if (q and q.price > 0) else float(r.avg_cost)
            today_pct = float(q.pct_chg) if q else 0.0
            mv = round(r.shares * mkt_price, 2)
            cost_val = round(r.shares * r.avg_cost, 2)
            pnl = round(mv - cost_val, 2)
            pnl_pct = round((mkt_price / r.avg_cost - 1.0) * 100.0, 2) if r.avg_cost > 0 else 0.0
            weight_pct = round(mv / total_capital * 100.0, 2) if total_capital > 0 else 0.0

            stop_breached = bool(r.stop_loss is not None and mkt_price <= r.stop_loss)
            target_reached = bool(r.target_price is not None and mkt_price >= r.target_price)
            dist_stop_pct = (
                round((mkt_price - r.stop_loss) / mkt_price * 100.0, 2)
                if (r.stop_loss and mkt_price > 0)
                else None
            )

            if stop_breached:
                discipline_warnings.append(
                    f"硬止损纪律触发：{r.name}({r.symbol}) 最新价 {mkt_price:.2f} 已触及/跌破止损位 {r.stop_loss:.2f}"
                )
            elif dist_stop_pct is not None and 0 < dist_stop_pct <= 1.8:
                discipline_warnings.append(
                    f"临近止损警戒：{r.name}({r.symbol}) 距止损位仅余 {dist_stop_pct:.2f}%"
                )

            total_mv += mv
            total_cost += cost_val
            theme_key = r.theme or "未分类"
            theme_mv_map[theme_key] = theme_mv_map.get(theme_key, 0.0) + mv

            is_etf_pos = normalize_symbol(r.symbol).board == MarketBoard.ETF
            frozen_sh = 0 if is_etf_pos else min(int(r.shares), today_bought_map.get(r.symbol, 0))
            avail_sh = max(0, int(r.shares) - frozen_sh)
            positions_out.append(
                {
                    "symbol": r.symbol,
                    "name": r.name,
                    "theme": theme_key,
                    "shares": r.shares,
                    "available_shares": avail_sh,
                    "frozen_shares": frozen_sh,
                    "is_t0_eligible": is_etf_pos,
                    "avg_cost": r.avg_cost,
                    "market_price": round(mkt_price, 3),
                    "today_pct_chg": round(today_pct, 2),
                    "market_value": mv,
                    "unrealized_pnl": pnl,
                    "unrealized_pnl_pct": pnl_pct,
                    "weight_pct": weight_pct,
                    "stop_loss": r.stop_loss,
                    "target_price": r.target_price,
                    "dist_to_stop_pct": dist_stop_pct,
                    "stop_breached": stop_breached,
                    "target_reached": target_reached,
                    "thesis": r.thesis,
                    "opened_at": r.opened_at,
                }
            )

        positions_out.sort(key=lambda x: x["market_value"], reverse=True)
        exposure_pct = round(total_mv / total_capital * 100.0, 2) if total_capital > 0 else 0.0
        cash_available = round(max(0.0, total_capital - total_mv), 2)
        total_pnl = round(total_mv - total_cost, 2)
        total_pnl_pct = round(total_pnl / total_capital * 100.0, 2) if total_capital > 0 else 0.0

        # 情绪周期与大盘红绿灯总闸门仓位上限联动封顶（总闸门为硬风控天花板）
        if sentiment_score is not None:
            if sentiment_score < 30:
                regime_cap = 20.0
            elif sentiment_score < 45:
                regime_cap = 45.0
            elif sentiment_score < 68:
                regime_cap = 70.0
            else:
                regime_cap = 85.0
        else:
            regime_cap = 70.0

        capped_by_gate = False
        if gate_cap_pct is not None:
            g_cap = max(0.0, min(100.0, float(gate_cap_pct)))
            if g_cap < regime_cap:
                regime_cap = g_cap
                capped_by_gate = True

        if exposure_pct > regime_cap + 5.0:
            if capped_by_gate:
                gate_cn = {
                    "DEFENSIVE_FREEZE": "退潮防守局总闸门",
                    "STRUCTURAL_DIVERGENCE": "结构分歧局总闸门",
                    "OFFENSIVE": "主升进攻局总闸门",
                }.get(gate_mode, "大盘红绿灯总闸门")
                stage_label = gate_cn
            else:
                stage_label = sentiment_stage or "当前大盘情绪"
            discipline_warnings.append(
                f"逆周期重仓警示：实持仓位 {exposure_pct:.1f}% 超出【{stage_label}】建议风控上限（{regime_cap:.0f}%）"
            )

        theme_exposure = [
            {
                "theme": th,
                "market_value": round(mv, 2),
                "weight_pct": round(mv / total_capital * 100.0, 2) if total_capital > 0 else 0.0,
                "share_of_invested_pct": round(mv / total_mv * 100.0, 1) if total_mv > 0 else 0.0,
            }
            for th, mv in sorted(theme_mv_map.items(), key=lambda kv: kv[1], reverse=True)
        ]
        if theme_exposure and theme_exposure[0]["weight_pct"] >= 40.0:
            top_th = theme_exposure[0]
            discipline_warnings.append(
                f"板块集中度偏高：【{top_th['theme']}】单方向占总资金 {top_th['weight_pct']:.1f}%，需防范主线集体退潮相关性风险"
            )

        return {
            "total_capital": total_capital,
            "total_market_value": round(total_mv, 2),
            "cash_available": cash_available,
            "total_exposure_pct": exposure_pct,
            "regime_cap_pct": regime_cap,
            "total_unrealized_pnl": total_pnl,
            "total_return_on_capital_pct": total_pnl_pct,
            "position_count": len(positions_out),
            "positions": positions_out,
            "theme_exposure": theme_exposure,
            "discipline_warnings": discipline_warnings,
            "compliance_note": "本地隐私模拟持仓账本：仅用于仓位暴露核算与止损纪律跟踪，绝不连接任何实盘交易接口。",
        }
