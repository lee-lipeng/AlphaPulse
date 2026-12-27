"""历史情绪周期零虚构真实校准引擎（SentimentReconciler · v5.1）。

设计原则（严格零伪造、可溯源）：
1. 绝不使用“指数涨跌幅线性倒推涨跌停/连板数”的虚构公式，并自动清除旧库残留的此类脏行与空池全零行；
2. 采用双权威真实数据源分层校准 `sentiment_daily`：
   - **一级权威源 (`official_eod`)**：近 ~18 个已收盘交易日，并发直连东财 `push2ex` 官方历史四池
     （涨停池/炸板池/跌停池/昨涨停池），获取交易所真实连板高度、涨跌停家数、炸板率、昨涨停溢价与晋级率，
     同时同步补齐 SQLite `limit_up_daily_records` 残缺日；
   - **二级权威源 (`lake_ohlcv`)**：本地 DuckDB `daily_bars` 覆盖 ≥3500 只全市场 A 股的历史交易日，
     按 A 股最小变动价位四舍五入规则（`calc_limit_prices`）逐股逐日精算真实涨停/炸板/跌停、跨日真实连板数
     （自动在停牌断档日清零）、昨涨停次日溢价、连板晋级率、全市场红盘率与日内 ≥10% 大面家数；
3. 当某历史日既无 3500+ 全市场日 K 线也无实盘快照红盘率时，绝不伪造 `up_ratio`（记为 `-1.0` 哨兵并在
   评分公式中仅对已核验维度重归一化权重，前端透明展示 `—`）。
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import delete, func, select

from app.core.calendar import trading_calendar
from app.core.symbol import calc_limit_prices
from app.storage.models import DailyReviewSnapshot, LimitUpDailyRecord, Security

if TYPE_CHECKING:
    from app.container import AppContainer


def classify_sentiment_stage(
    score: float, broken_rate: float, prev_zt_premium: float, max_board: int
) -> tuple[str, str, str]:
    """统一 0–100 情绪周期六阶段判定（与 short_term 保持单一事实来源）。"""
    if score < 28.0:
        return (
            "冰点期",
            "建议轻仓或空仓试错（≤ 20%）",
            "亏钱效应集中释放，耐心等待空间压制解除后的首板破局先锋",
        )
    if score < 44.0:
        if prev_zt_premium >= 0.0:
            return (
                "启动试错期",
                "适度分仓试错（20% ~ 40%）",
                "情绪自冰点温和修复，聚焦新题材首板与 1 进 2 卡位龙头",
            )
        return (
            "退潮期",
            "严格防守控仓（≤ 20%）",
            "高位股补跌与核按钮频发，规避中高位接力与跟风后排",
        )
    if score >= 78.0:
        return (
            "高潮亢奋期",
            "持筹逢高兑现，忌新开后排（50% ~ 70%）",
            "涨停潮一致性过高，次日极易出现强分歧，仅保留主线核心前排",
        )
    if broken_rate >= 35.0 or (score >= 52.0 and prev_zt_premium < -0.5):
        return (
            "分歧期",
            "去弱留强，聚焦弱转强（40% ~ 60%）",
            "盘面炸板率抬升、高低切换加剧，观察主线核心能否分歧转一致",
        )
    if score >= 56.0 and max_board >= 3:
        return (
            "发酵主升期",
            "积极围绕主线进攻（60% ~ 80%）",
            "连板晋级顺畅、赚钱效应扩散，优先锁定主线龙头与容量中军",
        )
    return (
        "混沌轮动期",
        "控仓低吸主线核心（30% ~ 50%）",
        "题材快速轮动缺乏绝对主升共识，忌追高宜分歧低吸",
    )


def compute_sentiment_score_and_stage(
    *,
    zt_cnt: int,
    dt_cnt: int,
    broken_rate: float,
    max_board: int,
    prev_zt_premium: float,
    up_ratio: float | None,
    big_drawdown_cnt: int = 0,
    promotion_rate: float | None = None,
    nuclear_drop_cnt: int = 0,
) -> tuple[float, str]:
    """按统一规则核算 0–100 情绪得分与阶段（全站单一事实源）；融合连板晋级率与核按钮亏钱效应，缺测 up_ratio 时重归一化绝不造假。"""
    zt_norm = min(100.0, zt_cnt * 1.1)
    board_norm = min(100.0, max_board * 14.0)
    prem_norm = max(0.0, min(100.0, 50.0 + prev_zt_premium * 10.0))
    seal_norm = max(0.0, 100.0 - broken_rate)
    # 核按钮（跌幅<=-7%含一字跌停）补强亏钱效应刻画
    extra_nuclear = max(0, nuclear_drop_cnt - dt_cnt) * 0.12
    loss_penalty = min(38.0, dt_cnt * 1.1 + max(0, big_drawdown_cnt) * 0.35 + extra_nuclear)
    promo_adj = 0.0
    if promotion_rate is not None:
        if promotion_rate >= 35.0:
            promo_adj = min(5.0, (promotion_rate - 30.0) * 0.15)
        elif promotion_rate <= 12.0:
            promo_adj = -min(5.0, (15.0 - promotion_rate) * 0.25)

    if up_ratio is not None and up_ratio >= 0.0:
        raw_score = (
            up_ratio * 0.28
            + zt_norm * 0.28
            + board_norm * 0.16
            + prem_norm * 0.16
            + seal_norm * 0.12
            + promo_adj
            - loss_penalty
        )
    else:
        base_4 = (
            zt_norm * 0.28
            + board_norm * 0.16
            + prem_norm * 0.16
            + seal_norm * 0.12
        ) / 0.72
        raw_score = base_4 + promo_adj - loss_penalty

    score = round(max(3.0, min(98.0, raw_score)), 1)
    stage, _, _ = classify_sentiment_stage(score, broken_rate, prev_zt_premium, max_board)
    return score, stage


def is_corrupt_sentiment_row(row: dict[str, Any]) -> bool:
    """识别明显失真/污染行（旧版指数倒推单位错乱 legacy 行或空池全零行）。"""
    amt = float(row.get("total_amount_yi") or 0.0)
    zt = int(row.get("limit_up_count") or 0)
    dt = int(row.get("limit_down_count") or 0)
    mb = int(row.get("max_continuous") or 0)
    src = str(row.get("source") or "legacy")
    if src == "legacy" and amt > 500_000.0:
        return True
    if zt == 0 and dt == 0 and mb == 0:
        return True
    return False


def _is_st_name(name: str) -> bool:
    up = (name or "").upper()
    return "ST" in up or "退" in up


def _is_a_share_symbol(sym: str) -> bool:
    code = sym.split(".")[0]
    if not code or len(code) != 6 or not code.isdigit():
        return False
    if code.startswith(("51", "56", "58", "15", "16", "50", "52")):
        return False
    return code.startswith(("00", "30", "60", "68", "8", "9", "4"))


def _reconstruct_from_lake_ohlcv(
    container: AppContainer,
    *,
    sec_names: dict[str, str],
    trading_dates: list[date],
    sh_pct_by_dt: dict[date, float],
    amt_yi_by_dt: dict[date, float],
    min_stocks_per_day: int = 3500,
) -> dict[date, dict[str, Any]]:
    """从 DuckDB 全市场 `daily_bars`（单日覆盖 ≥3500 只真实 A 股）精确核算每日情绪指标。"""
    if not trading_dates:
        return {}
    # 额外往前多取 15 个日历日用于预热连板 streak
    start_dt = trading_dates[0] - timedelta(days=20)
    end_dt = trading_dates[-1]

    with container.lake.read_cursor() as conn:
        valid_date_rows = conn.execute(
            """
            SELECT trade_date, COUNT(DISTINCT symbol) AS cnt
            FROM daily_bars
            WHERE trade_date >= ? AND trade_date <= ?
            GROUP BY trade_date
            HAVING COUNT(DISTINCT symbol) >= ?
            ORDER BY trade_date ASC
            """,
            [start_dt, end_dt, min_stocks_per_day],
        ).fetchall()
        full_dates = [r[0] for r in valid_date_rows]
        if len(full_dates) < 2:
            return {}

        min_full_dt = full_dates[0]
        max_full_dt = full_dates[-1]
        bar_rows = conn.execute(
            """
            SELECT symbol, trade_date, high, close, amount
            FROM daily_bars
            WHERE trade_date >= ? AND trade_date <= ?
            ORDER BY symbol ASC, trade_date ASC
            """,
            [min_full_dt, max_full_dt],
        ).fetchall()

    full_date_set = set(full_dates)
    dt_index = {d: idx for idx, d in enumerate(full_dates)}
    target_set = set(trading_dates)

    day_acc: dict[date, dict[str, Any]] = defaultdict(
        lambda: {
            "total": 0,
            "up": 0,
            "zt_cnt": 0,
            "zb_cnt": 0,
            "dt_cnt": 0,
            "max_board": 0,
            "big_dd": 0,
            "prev_zt_pcts": [],
            "promoted": 0,
            "prev_zt_total": 0,
            "sum_amount_yuan": 0.0,
        }
    )

    cur_sym = ""
    cur_name = ""
    skip_sym = True
    prev_dt_idx = -999
    prev_close = 0.0
    streak = 0
    prev_was_zt = False

    for sym, dt, hi, cl, amt in bar_rows:
        if dt not in full_date_set:
            continue
        if sym != cur_sym:
            cur_sym = sym
            cur_name = sec_names.get(sym, "")
            skip_sym = (not _is_a_share_symbol(sym)) or _is_st_name(cur_name)
            prev_dt_idx = -999
            prev_close = 0.0
            streak = 0
            prev_was_zt = False

        if skip_sym:
            continue

        d_idx = dt_index[dt]
        cl_f = float(cl or 0.0)
        hi_f = float(hi or 0.0)
        amt_f = float(amt or 0.0)
        if cl_f <= 0.0:
            prev_dt_idx = -999
            prev_close = 0.0
            streak = 0
            prev_was_zt = False
            continue

        # 仅在连续相邻交易日计算真实涨跌幅与连板（停牌复牌首日自动重置连板，防虚高）
        if prev_close > 0.0 and d_idx == prev_dt_idx + 1:
            up_lim, dn_lim = calc_limit_prices(prev_close, sym, cur_name, trade_date=dt)
            real_pct = (cl_f / prev_close - 1.0) * 100.0
            is_zt = up_lim > 0.0 and cl_f >= up_lim - 0.01 and real_pct > 0.0
            is_zb = (not is_zt) and up_lim > 0.0 and hi_f >= up_lim - 0.01
            is_dt = dn_lim > 0.0 and cl_f <= dn_lim + 0.01 and real_pct < 0.0

            st = day_acc[dt]
            st["total"] += 1
            if amt_f > 0.0:
                st["sum_amount_yuan"] += amt_f
            if real_pct > 0.0:
                st["up"] += 1
            if hi_f > 0.0 and (cl_f - hi_f) / hi_f * 100.0 <= -10.0:
                st["big_dd"] += 1
            if prev_was_zt:
                st["prev_zt_total"] += 1
                st["prev_zt_pcts"].append(real_pct)

            if is_zt:
                streak += 1
                st["zt_cnt"] += 1
                if streak > st["max_board"]:
                    st["max_board"] = streak
                if prev_was_zt:
                    st["promoted"] += 1
                prev_was_zt = True
            else:
                if is_zb:
                    st["zb_cnt"] += 1
                if is_dt:
                    st["dt_cnt"] += 1
                streak = 0
                prev_was_zt = False
        else:
            streak = 0
            prev_was_zt = False

        prev_dt_idx = d_idx
        prev_close = cl_f

    out: dict[date, dict[str, Any]] = {}
    for dt, st in day_acc.items():
        if dt not in target_set or st["total"] < min_stocks_per_day * 0.8:
            continue
        zt_cnt = int(st["zt_cnt"])
        zb_cnt = int(st["zb_cnt"])
        dt_cnt = int(st["dt_cnt"])
        max_board = int(st["max_board"])
        if zt_cnt == 0 and dt_cnt == 0 and max_board == 0:
            continue
        broken_rate = round(zb_cnt / max(1, zt_cnt + zb_cnt) * 100.0, 1)
        up_ratio = round(st["up"] / max(1, st["total"]) * 100.0, 1)
        prev_pcts = st["prev_zt_pcts"]
        prev_zt_prem = round(sum(prev_pcts) / len(prev_pcts), 2) if prev_pcts else 0.0
        promo_rate = (
            round(st["promoted"] / st["prev_zt_total"] * 100.0, 1)
            if st["prev_zt_total"] > 0
            else 0.0
        )
        score, stage = compute_sentiment_score_and_stage(
            zt_cnt=zt_cnt,
            dt_cnt=dt_cnt,
            broken_rate=broken_rate,
            max_board=max_board,
            prev_zt_premium=prev_zt_prem,
            up_ratio=up_ratio,
            big_drawdown_cnt=int(st["big_dd"]),
        )
        idx_amt_yi = amt_yi_by_dt.get(dt, 0.0)
        bars_amt_yi = round(float(st["sum_amount_yuan"]) / 1e8, 2) if st["sum_amount_yuan"] > 0 else 0.0
        # 若旧指数表存在单位错位（如超过 10 万亿亿元），优先采用全市场 5300 股日线真实成交额汇总
        final_amt_yi = (
            bars_amt_yi
            if (bars_amt_yi > 0 and (idx_amt_yi <= 0 or idx_amt_yi > 100_000.0))
            else round(idx_amt_yi, 2)
        )
        out[dt] = {
            "trade_date": dt,
            "score": score,
            "stage": stage,
            "limit_up_count": zt_cnt,
            "limit_down_count": dt_cnt,
            "broken_board_rate": broken_rate,
            "max_continuous": max_board,
            "prev_zt_premium": prev_zt_prem,
            "promotion_rate": promo_rate,
            "up_ratio": up_ratio,
            "total_amount_yi": final_amt_yi,
            "index_pct_chg": round(sh_pct_by_dt.get(dt, 0.0), 2),
            "big_drawdown_cnt": int(st["big_dd"]),
            "source": "lake_ohlcv",
        }
    return out


async def _upsert_sqlite_limit_records_if_richer(
    container: AppContainer,
    td_str: str,
    limit_up: list[dict[str, Any]],
    broken: list[dict[str, Any]],
    limit_down: list[dict[str, Any]],
) -> None:
    """若官方历史四池比 SQLite 现有记录更完整（例如修复盘中残缺快照），幂等回写 `limit_up_daily_records`。"""
    if not limit_up and not broken and not limit_down:
        return
    async with container.db.session() as sess:
        existing_lu = int(
            (
                await sess.scalar(
                    select(func.count())
                    .select_from(LimitUpDailyRecord)
                    .where(
                        LimitUpDailyRecord.trade_date == td_str,
                        LimitUpDailyRecord.pool_type == "limit_up",
                    )
                )
            )
            or 0
        )
        if existing_lu >= len(limit_up) and existing_lu > 0:
            return

        await sess.execute(
            delete(LimitUpDailyRecord).where(LimitUpDailyRecord.trade_date == td_str)
        )
        seen: set[tuple[str, str]] = set()
        for r in limit_up:
            k = (r["symbol"], "limit_up")
            if k in seen:
                continue
            seen.add(k)
            sess.add(
                LimitUpDailyRecord(
                    trade_date=td_str,
                    symbol=r["symbol"],
                    name=r["name"],
                    theme=r.get("theme") or "",
                    pool_type="limit_up",
                    continuous_boards=int(r.get("continuous_boards") or 1),
                    first_seal_time=str(r.get("first_seal_time") or ""),
                    seal_amount=float(r.get("seal_amount") or 0.0),
                    price=float(r.get("price") or 0.0),
                    pct_chg=float(r.get("pct_chg") or 0.0),
                    amount=float(r.get("amount") or 0.0),
                    turnover_rate=float(r.get("turnover_rate") or 0.0),
                )
            )
        for r in broken:
            k = (r["symbol"], "broken")
            if k in seen:
                continue
            seen.add(k)
            sess.add(
                LimitUpDailyRecord(
                    trade_date=td_str,
                    symbol=r["symbol"],
                    name=r["name"],
                    theme=r.get("theme") or "",
                    pool_type="broken",
                    continuous_boards=0,
                    first_seal_time=str(r.get("first_seal_time") or ""),
                    seal_amount=0.0,
                    price=float(r.get("price") or 0.0),
                    pct_chg=float(r.get("pct_chg") or 0.0),
                    amount=float(r.get("amount") or 0.0),
                    turnover_rate=float(r.get("turnover_rate") or 0.0),
                )
            )
        for r in limit_down:
            k = (r["symbol"], "limit_down")
            if k in seen:
                continue
            seen.add(k)
            sess.add(
                LimitUpDailyRecord(
                    trade_date=td_str,
                    symbol=r["symbol"],
                    name=r["name"],
                    theme=r.get("theme") or "",
                    pool_type="limit_down",
                    continuous_boards=0,
                    first_seal_time=str(r.get("first_seal_time") or ""),
                    seal_amount=0.0,
                    price=float(r.get("price") or 0.0),
                    pct_chg=float(r.get("pct_chg") or 0.0),
                    amount=float(r.get("amount") or 0.0),
                    turnover_rate=float(r.get("turnover_rate") or 0.0),
                )
            )


async def reconcile_sentiment_history(
    container: AppContainer,
    *,
    lookback_days: int = 45,
    force: bool = False,
) -> dict[str, Any]:
    """执行历史情绪周期零虚构真实校准（官方四池 + 本地 5300 股日线精算 + 脏行清洗）。"""
    # 1. 先清除旧库残留的指数倒推脏行与空池全零行
    purged_corrupt = await container.lake.run_async(container.lake.purge_corrupt_sentiment_rows)

    # 2. 从 DuckDB 指数日线获取真实交易日历、上证涨跌幅及沪深北三市总成交额
    def _load_index_and_existing() -> tuple[
        list[date], dict[date, float], dict[date, float], dict[date, dict[str, Any]]
    ]:
        sh_df = container.lake.get_daily_bars(
            "000001.SH", limit=max(lookback_days + 5, 65), is_index=True, adjust="none"
        )
        if sh_df.is_empty():
            return [], {}, {}, {}

        sh_rows = sh_df.to_dicts()
        all_dates: list[date] = []
        sh_pct_map: dict[date, float] = {}
        for r in sh_rows:
            td_raw = r.get("trade_date")
            td = td_raw if isinstance(td_raw, date) else date.fromisoformat(str(td_raw)[:10])
            all_dates.append(td)
            sh_pct_map[td] = float(r.get("pct_chg") or 0.0)

        target_dates = all_dates[-lookback_days:]
        amt_map: dict[date, float] = {}
        with container.lake.read_cursor() as conn:
            cur = conn.execute(
                """
                SELECT trade_date, SUM(amount) / 1e8 AS total_yi
                FROM index_daily_bars
                WHERE symbol IN ('000001.SH', '399001.SZ', '899050.BJ')
                  AND trade_date >= ?
                GROUP BY trade_date
                """,
                [target_dates[0]],
            )
            for td_v, yi_v in cur.fetchall():
                td_d = td_v if isinstance(td_v, date) else date.fromisoformat(str(td_v)[:10])
                amt_map[td_d] = float(yi_v or 0.0)

        existing_rows = container.lake.get_sentiment_history(limit=max(lookback_days + 20, 80))
        existing_map: dict[date, dict[str, Any]] = {}
        for r in existing_rows:
            td_d = date.fromisoformat(str(r["trade_date"])[:10])
            existing_map[td_d] = r
        return target_dates, sh_pct_map, amt_map, existing_map

    target_dates, sh_pct_map, amt_map, existing_map = await container.lake.run_async(
        _load_index_and_existing
    )
    if not target_dates:
        return {
            "purged_corrupt": purged_corrupt,
            "reconciled_official": 0,
            "reconciled_lake": 0,
            "total_verified": len(existing_map),
        }

    # 读取证券名称映射（用于剔除 ST/退市）与历史复盘快照里保留的真实 up_ratio
    sec_names: dict[str, str] = {}
    snap_up_ratio: dict[date, tuple[float, int]] = {}
    async with container.db.read_session() as sess:
        sec_rows = (await sess.execute(select(Security.symbol, Security.name))).all()
        sec_names = {str(s): str(n or "") for s, n in sec_rows}
        snap_rows = (
            await sess.execute(
                select(DailyReviewSnapshot)
                .where(DailyReviewSnapshot.trade_date >= target_dates[0].isoformat())
                .order_by(DailyReviewSnapshot.trade_date.desc())
            )
        ).scalars().all()
        for sn in snap_rows:
            try:
                sm = json.loads(sn.summary_json or "{}")
                sent_obj = sm.get("sentiment") or {}
                ur = float(sent_obj.get("up_ratio") or -1.0)
                bd = int(sent_obj.get("big_drawdown_count") or 0)
                if 0.0 < ur <= 100.0:
                    snap_up_ratio[date.fromisoformat(str(sn.trade_date)[:10])] = (ur, bd)
            except Exception:  # noqa: BLE001
                continue

    # 3. 二级权威源：从本地 DuckDB 全市场 daily_bars（≥3500 股日）精算真实历史情绪
    lake_reconstructed = await container.lake.run_async(
        lambda: _reconstruct_from_lake_ohlcv(
            container,
            sec_names=sec_names,
            trading_dates=target_dates,
            sh_pct_by_dt=sh_pct_map,
            amt_yi_by_dt=amt_map,
        )
    )

    # 4. 一级权威源：近 18 个已收盘交易日，并发从东财 push2ex 官方四池核验（仅补缺/修复 legacy 或非终盘行）
    today_cn = trading_calendar.today_cn()
    is_post_close_today = trading_calendar.is_post_close_of_day()
    closed_recent_dates = [
        d for d in target_dates[-18:] if (d < today_cn or (d == today_cn and is_post_close_today))
    ]
    need_official_dates: list[date] = []
    for d in closed_recent_dates:
        ex = existing_map.get(d)
        if (
            force
            or ex is None
            or str(ex.get("source") or "legacy") not in ("official_eod",)
            or is_corrupt_sentiment_row(ex)
        ):
            need_official_dates.append(d)

    official_rows: dict[date, dict[str, Any]] = {}
    get_prov = getattr(container.data_router, "get_provider", None)
    em_prov = get_prov("eastmoney") if callable(get_prov) else None
    if need_official_dates and em_prov is not None and hasattr(em_prov, "fetch_four_pools_fast"):
        sem = asyncio.Semaphore(4)

        async def _fetch_one(td: date) -> tuple[date, dict[str, Any] | None]:
            async with sem:
                try:
                    res = await asyncio.wait_for(
                        em_prov.fetch_four_pools_fast(td.strftime("%Y%m%d"), {}),
                        timeout=4.5,
                    )
                    return td, res
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"官方历史四池校准跳过 {td}: {exc}")
                    return td, None

        fetched_pairs = await asyncio.gather(*(_fetch_one(d) for d in need_official_dates))
        for td, res in fetched_pairs:
            if not isinstance(res, dict):
                continue
            lu = [x for x in (res.get("limit_up") or []) if not _is_st_name(str(x.get("name") or ""))]
            zb = [x for x in (res.get("broken") or []) if not _is_st_name(str(x.get("name") or ""))]
            dt_list = [
                x for x in (res.get("limit_down") or []) if not _is_st_name(str(x.get("name") or ""))
            ]
            prev_lu = [
                x
                for x in (res.get("prev_limit_up") or [])
                if not _is_st_name(str(x.get("name") or ""))
            ]
            if not lu and not dt_list:
                # 东财 push2ex 超出保留窗口或当日无数据时绝不写入 0 行，回退二级本地全市场日线源
                continue

            zt_cnt = len(lu)
            zb_cnt = len(zb)
            dt_cnt = len(dt_list)
            broken_rate = round(zb_cnt / max(1, zt_cnt + zb_cnt) * 100.0, 1)
            max_board = max((int(x.get("continuous_boards") or 1) for x in lu), default=0)
            prev_zt_prem = (
                round(sum(float(x.get("current_pct") or 0.0) for x in prev_lu) / len(prev_lu), 2)
                if prev_lu
                else 0.0
            )
            prev_syms = {str(x.get("symbol") or "") for x in prev_lu if x.get("symbol")}
            promoted_syms = {
                str(x.get("symbol") or "")
                for x in lu
                if int(x.get("continuous_boards") or 1) >= 2
            }
            promo_rate = (
                round(len(promoted_syms & prev_syms) / len(prev_syms) * 100.0, 1)
                if prev_syms
                else 0.0
            )

            # 红盘率与大面家数按真实优先级获取（严禁虚构）
            lake_day = lake_reconstructed.get(td)
            ex_day = existing_map.get(td)
            up_ratio_val: float | None = None
            big_dd_val = 0
            if lake_day is not None and float(lake_day["up_ratio"]) >= 0.0:
                up_ratio_val = float(lake_day["up_ratio"])
                big_dd_val = int(lake_day.get("big_drawdown_cnt") or 0)
            elif td in snap_up_ratio:
                up_ratio_val, big_dd_val = snap_up_ratio[td]
            elif (
                ex_day is not None
                and str(ex_day.get("source") or "legacy") != "legacy"
                and not is_corrupt_sentiment_row(ex_day)
                and 0.0 < float(ex_day.get("up_ratio") or -1.0) <= 100.0
            ):
                up_ratio_val = float(ex_day["up_ratio"])

            score, stage = compute_sentiment_score_and_stage(
                zt_cnt=zt_cnt,
                dt_cnt=dt_cnt,
                broken_rate=broken_rate,
                max_board=max_board,
                prev_zt_premium=prev_zt_prem,
                up_ratio=up_ratio_val,
                big_drawdown_cnt=big_dd_val,
            )
            official_rows[td] = {
                "trade_date": td,
                "score": score,
                "stage": stage,
                "limit_up_count": zt_cnt,
                "limit_down_count": dt_cnt,
                "broken_board_rate": broken_rate,
                "max_continuous": max_board,
                "prev_zt_premium": prev_zt_prem,
                "promotion_rate": promo_rate,
                "up_ratio": up_ratio_val if up_ratio_val is not None else -1.0,
                "total_amount_yi": round(amt_map.get(td, 0.0), 2),
                "index_pct_chg": round(sh_pct_map.get(td, 0.0), 2),
                "source": "official_eod",
            }
            # 顺便把完整官方四池同步固化到 SQLite，修复当日残缺天梯记录
            try:
                await _upsert_sqlite_limit_records_if_richer(
                    container, td.isoformat(), lu, zb, dt_list
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"回补 SQLite limit_up_daily_records 跳过 {td}: {exc}")

    # 5. 合并两级真实校准结果（official_eod 优先，其次 lake_ohlcv）
    to_upsert: list[dict[str, Any]] = []
    reconciled_official = 0
    reconciled_lake = 0
    for td in target_dates:
        if td in official_rows:
            to_upsert.append(official_rows[td])
            reconciled_official += 1
            continue
        if td in lake_reconstructed:
            ex = existing_map.get(td)
            if (
                force
                or ex is None
                or str(ex.get("source") or "legacy") in ("legacy", "live", "live_intraday")
                or is_corrupt_sentiment_row(ex)
            ):
                row_clean = {k: v for k, v in lake_reconstructed[td].items() if k != "big_drawdown_cnt"}
                to_upsert.append(row_clean)
                reconciled_lake += 1

    if to_upsert:
        await container.lake.run_async(lambda: container.lake.upsert_sentiment_daily(to_upsert))
        await container.cache.invalidate_prefix("market:deep_insight:")
        await container.cache.invalidate_prefix("short_term:")
        logger.info(
            f"[历史情绪校准] 清洗脏行 {purged_corrupt} 条，校准官方四池 {reconciled_official} 日 + "
            f"本地全市场日线精算 {reconciled_lake} 日"
        )

    final_rows = await container.lake.run_async(
        lambda: container.lake.get_sentiment_history(limit=max(lookback_days + 10, 65))
    )
    return {
        "purged_corrupt": purged_corrupt,
        "reconciled_official": reconciled_official,
        "reconciled_lake": reconciled_lake,
        "total_verified": len(final_rows),
        "latest_date": str(final_rows[-1]["trade_date"])[:10] if final_rows else "",
    }


async def ensure_sentiment_history_fresh(
    container: AppContainer, *, lookback_days: int = 45
) -> None:
    """按需轻量自检：仅在检测到历史缺日、legacy 旧行或全零脏行时触发真实校准（带 10 分钟冷却防重入）。"""
    cooldown_key = "sentiment_reconciler:checked"
    if await container.cache.get(cooldown_key):
        return

    def _needs_reconcile() -> bool:
        sh_df = container.lake.get_daily_bars(
            "000001.SH", limit=max(lookback_days, 30), is_index=True, adjust="none"
        )
        if sh_df.is_empty():
            return False
        today_cn = trading_calendar.today_cn()
        is_post_close = trading_calendar.is_post_close_of_day()
        idx_dates = [
            str(r["trade_date"])[:10]
            for r in sh_df.to_dicts()
            if (
                str(r["trade_date"])[:10] < today_cn.isoformat()
                or (str(r["trade_date"])[:10] == today_cn.isoformat() and is_post_close)
            )
        ]
        sent_rows = container.lake.get_sentiment_history(limit=max(lookback_days + 15, 65))
        sent_by_dt = {str(r["trade_date"])[:10]: r for r in sent_rows}
        # 1) 存在脏行或旧版 legacy 未核验行
        for r in sent_rows:
            if is_corrupt_sentiment_row(r) or str(r.get("source") or "legacy") == "legacy":
                return True
        # 2) 最近 15 个已收盘交易日存在缺失或仍为盘中未终盘行
        for dt_s in idx_dates[-15:]:
            r = sent_by_dt.get(dt_s)
            if r is None or str(r.get("source") or "legacy") == "live_intraday":
                return True
        return False

    needs = await container.lake.run_async(_needs_reconcile)
    await container.cache.set(cooldown_key, True, ttl_seconds=600.0)
    if needs:
        await reconcile_sentiment_history(container, lookback_days=lookback_days, force=False)
