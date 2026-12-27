from __future__ import annotations

import asyncio
from bisect import bisect_right
from datetime import UTC, date, datetime
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import delete, select

from app.core.symbol import MarketBoard, normalize_symbol
from app.storage.models import NationalTeamHolding, PortfolioPosition, WatchlistItem

from .etf_national_common import (
    _EM_DATACENTER_URL,
    _SHAREHOLDER_SCAN_TARGETS,
    _SSE_HEADERS,
    _classify_national_holder,
    _format_report_period,
    _safe_f,
)


class NationalEtfEngineHoldersMixin:
    async def _sync_real_top10_national_holders(self) -> int:
        """并发直连东财数据中心 `RPT_F10_EH_FREEHOLDERS` 同步近 8 个财报季国家队持仓。"""
        if self._db is None:
            return 0

        scan_map: dict[str, str] = {sym: nm for sym, nm in _SHAREHOLDER_SCAN_TARGETS}
        try:
            async with self._db.session() as sess:
                wl_rows = (await sess.execute(select(WatchlistItem))).scalars().all()
                pf_rows = (await sess.execute(select(PortfolioPosition))).scalars().all()
            for item in [*wl_rows, *pf_rows]:
                try:
                    n_sym = normalize_symbol(item.symbol)
                except ValueError:
                    continue
                if n_sym.is_index or n_sym.board == MarketBoard.ETF:
                    continue
                scan_map.setdefault(n_sym.standard, item.name or n_sym.standard)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"合并自选与持仓至国家队扫描池跳过: {exc}")

        scan_targets = list(scan_map.items())[:36]
        quotes, _ = await self._router.fetch_spot_quotes([s for s, _ in scan_targets])
        px_map = {q.symbol: q.price for q in quotes}

        # W1-15：预载本地数据湖不复权历史日线（单次线程池批量读取）
        hist_close_series: dict[str, tuple[list[str], list[float]]] = {}
        if self._lake is not None:
            target_std_list = [std_s for std_s, _ in scan_targets]

            def _load_hist_closes() -> dict[str, tuple[list[str], list[float]]]:
                res_map: dict[str, tuple[list[str], list[float]]] = {}
                for std_s in target_std_list:
                    try:
                        df_h = self._lake.get_daily_bars(std_s, limit=600, adjust="none")
                        if df_h is not None and not df_h.is_empty():
                            h_dates: list[str] = []
                            h_closes: list[float] = []
                            for row_h in df_h.select(["trade_date", "close"]).to_dicts():
                                c_h = float(row_h.get("close") or 0.0)
                                if c_h > 0:
                                    h_dates.append(str(row_h["trade_date"])[:10])
                                    h_closes.append(c_h)
                            if h_dates:
                                res_map[std_s] = (h_dates, h_closes)
                    except Exception:  # noqa: BLE001
                        continue
                return res_map

            hist_close_series = await self._lake.run_async(_load_hist_closes)

        def _estimate_quarter_price(std_s: str, end_dt_str: str, fallback_px: float) -> float:
            series = hist_close_series.get(std_s)
            if series and end_dt_str:
                h_dates, h_closes = series
                pos = bisect_right(h_dates, end_dt_str) - 1
                if pos >= 0:
                    try:
                        delta_days = (
                            date.fromisoformat(end_dt_str) - date.fromisoformat(h_dates[pos])
                        ).days
                        if 0 <= delta_days <= 20 and h_closes[pos] > 0:
                            return h_closes[pos]
                    except ValueError:
                        pass
            return fallback_px

        sem = asyncio.Semaphore(8)

        try:
            async with httpx.AsyncClient(timeout=12.0, trust_env=False) as client:
                nested = await asyncio.wait_for(
                    asyncio.gather(
                        *[
                            _fetch_stock_quarters(
                                sem, px_map, _estimate_quarter_price, client, sym, nm
                            )
                            for sym, nm in scan_targets
                        ]
                    ),
                    timeout=15.0,
                )
            records = [rec for sub in nested for rec in sub]
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"同步多季度国家队十大流通股东超时或受限: {exc}")
            return 0

        if not records:
            return 0

        now_utc = datetime.now(UTC)
        async with self._db.session() as sess:
            # 清理旧版本残余的错配文案记录及非标准季末临时披露记录
            await sess.execute(
                delete(NationalTeamHolding).where(
                    NationalTeamHolding.change_desc.like("变动股数:%")
                )
            )
            all_existing = (await sess.execute(select(NationalTeamHolding))).scalars().all()
            for old_row in all_existing:
                ann = str(old_row.announce_date or "").strip()
                if len(ann) == 8 and ann[4:8] not in ("0331", "0630", "0930", "1231"):
                    await sess.delete(old_row)
            for rec in records:
                existing = await sess.scalar(
                    select(NationalTeamHolding).where(
                        NationalTeamHolding.symbol == rec["symbol"],
                        NationalTeamHolding.report_period == rec["report_period"],
                        NationalTeamHolding.holder_name == rec["holder_name"],
                    )
                )
                if existing is None:
                    sess.add(NationalTeamHolding(**rec, updated_at=now_utc))
                else:
                    existing.name = rec["name"]
                    existing.announce_date = rec["announce_date"]
                    existing.holding_shares = rec["holding_shares"]
                    existing.holding_ratio_pct = rec["holding_ratio_pct"]
                    existing.est_market_value_yi = rec["est_market_value_yi"]
                    existing.change_type = rec["change_type"]
                    existing.change_desc = rec["change_desc"]
                    existing.updated_at = now_utc

        logger.info(
            f"[国家队持仓同步] 已入库 {len(records)} 条多季度公开持仓（覆盖 {len({r['report_period'] for r in records})} 个报告期）"
        )
        return len(records)


async def _fetch_stock_quarters(
    sem, px_map, _estimate_quarter_price, client: httpx.AsyncClient, std_sym: str, cn_name: str
) -> list[dict[str, Any]]:
    async with sem:
        try:
            resp = await client.get(
                _EM_DATACENTER_URL,
                params={
                    "reportName": "RPT_F10_EH_FREEHOLDERS",
                    "columns": (
                        "SECUCODE,SECURITY_NAME_ABBR,END_DATE,HOLDER_RANK,HOLDER_NAME,"
                        "HOLD_NUM,FREE_HOLDNUM_RATIO,HOLD_NUM_CHANGE,CHANGE_RATIO"
                    ),
                    "filter": f'(SECUCODE="{std_sym}")',
                    "sortColumns": "END_DATE,HOLDER_RANK",
                    "sortTypes": "-1,1",
                    "pageNumber": "1",
                    "pageSize": "80",
                },
                headers={"User-Agent": _SSE_HEADERS["User-Agent"]},
            )
            if resp.status_code != 200:
                return []
            rows = ((resp.json().get("result") or {}).get("data")) or []
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"东财数据中心拉取 {std_sym} 十大流通股东跳过: {exc}")
            return []

    px = px_map.get(std_sym, 0.0)
    discovered: list[dict[str, Any]] = []
    seen_periods: set[str] = set()
    # 仅保留标准定期报告期（一季报0331/中报0630/三季报0930/年报1231），剔除个股回购/可转债临时披露日干扰
    standard_q_ends = {"0331", "0630", "0930", "1231"}
    for r in rows:
        end_dt_raw = str(r.get("END_DATE") or "")[:10]
        if not end_dt_raw:
            continue
        period_label, ann_code = _format_report_period(end_dt_raw)
        if len(ann_code) != 8 or ann_code[4:8] not in standard_q_ends:
            continue
        seen_periods.add(ann_code)
        # 每只标的最多保留近 8 个标准财报季（约 2 年）
        if len(seen_periods) > 8 and ann_code not in sorted(seen_periods, reverse=True)[:8]:
            continue

        h_name = str(r.get("HOLDER_NAME") or "").strip()
        cat = _classify_national_holder(h_name)
        if not cat:
            continue

        shares = _safe_f(r.get("HOLD_NUM"))
        ratio = _safe_f(r.get("FREE_HOLDNUM_RATIO"))
        raw_chg = r.get("HOLD_NUM_CHANGE")
        raw_chg_str = str(raw_chg or "").strip()
        chg_ratio = r.get("CHANGE_RATIO")
        chg_ratio_val = _safe_f(chg_ratio) if chg_ratio not in (None, "", "-", "--") else None

        if "新进" in raw_chg_str:
            chg_type = "新进"
            change_desc = "本期新进"
        elif "不变" in raw_chg_str or raw_chg_str in ("", "-", "--", "0"):
            chg_type = "不变"
            change_desc = "持股不变"
        else:
            chg_num = _safe_f(raw_chg_str)
            if chg_num > 0:
                chg_type = "增持"
            elif chg_num < 0:
                chg_type = "减持"
            else:
                chg_type = "不变"
            if chg_type == "不变":
                change_desc = "持股不变"
            else:
                val_txt = (
                    f"{chg_num / 1e4:+.2f}万股" if abs(chg_num) >= 1e4 else f"{chg_num:+.0f}股"
                )
                ratio_txt = f" ({chg_ratio_val:+.2f}%)" if chg_ratio_val is not None else ""
                change_desc = f"{chg_type} {val_txt}{ratio_txt}"

        est_px = _estimate_quarter_price(std_sym, end_dt_raw, px)
        mv_yi = round((shares * est_px) / 1e8, 2) if (shares > 0 and est_px > 0) else 0.0
        discovered.append(
            {
                "symbol": std_sym,
                "name": str(r.get("SECURITY_NAME_ABBR") or cn_name).strip(),
                "report_period": period_label,
                "announce_date": ann_code,
                "holder_name": h_name,
                "holder_category": cat,
                "holding_shares": shares,
                "holding_ratio_pct": ratio,
                "est_market_value_yi": mv_yi,
                "change_type": chg_type,
                "change_desc": change_desc,
            }
        )
    return discovered
