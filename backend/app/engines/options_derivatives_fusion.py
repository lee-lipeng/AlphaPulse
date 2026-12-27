from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.core.calendar import CN_TZ
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.symbol import CORE_INDICES, normalize_symbol

from .options_derivatives_common import (
    _default_expiry_months,
    classify_capital_profile,
    compute_rolling_beta_corr,
    evaluate_stock_derivatives_fusion,
    map_stock_to_derivatives,
)


class OptionsDerivativesEngineFusionMixin:
    # -------------------------------------------------------------------------
    # 公开查询 API 4：单只个股「每日机构/两融多空单 + 锚定股票期权深度融合分析」
    # -------------------------------------------------------------------------
    async def get_stock_derivatives_fusion(self, symbol: str) -> dict[str, Any]:
        """把个股行情、每日融资融券多空单、龙虎榜机构买卖与锚定股票期权/中金所机构多空深度融合。"""
        upper_sym = symbol.strip().upper()
        is_index = upper_sym in CORE_INDICES or upper_sym.startswith("399")
        norm = normalize_symbol(symbol, is_index=is_index)
        std = norm.standard

        cache_key = f"options:stock_fusion:{std}"
        cached = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 1. 拉取个股实时快照（获取名称、流通市值、当日涨跌幅）
        stock_name = CORE_INDICES.get(std, std)
        stock_price = 0.0
        stock_pct = 0.0
        circ_mv_yi: float | None = None
        turnover_rate: float | None = None
        try:
            quotes, _ = await self._router.fetch_spot_quotes([std])
            if quotes:
                q0 = quotes[0]
                stock_name = q0.name or stock_name
                stock_price = float(q0.price)
                stock_pct = float(q0.pct_chg)
                circ_mv_yi = q0.circ_mv
                turnover_rate = q0.turnover_rate
        except Exception:  # noqa: BLE001
            pass

        if circ_mv_yi is None and not norm.is_index:
            try:
                val_map = await self._lake.run_async(self._lake.get_latest_valuations, [std])
                v0 = val_map.get(std)
                if v0 and v0.get("circ_mv"):
                    circ_mv_yi = float(v0["circ_mv"])
            except Exception:  # noqa: BLE001
                pass

        # 2. 映射到最契合的场内股票期权 + 中金所机构持仓品种
        mapping = map_stock_to_derivatives(std, norm.board, circ_mv_yi=circ_mv_yi)
        anchor_etf = mapping["anchor_etf"]
        cffex_fut = mapping["cffex_futures"]
        cffex_opt = mapping["cffex_option"]

        await self._ensure_minimal_lake_hydrated(cffex_fut)

        # 3. 并发采集：个股每日两融多空单 + 龙虎榜机构明细 + 锚定期权链 + 中金所期指/期权机构持仓 + 滚动Beta日线
        async def _safe_bars(sym: str) -> list[tuple[str, float]]:
            if not self._market_sync:
                return []
            try:
                df, _ = await self._market_sync.ensure_daily_bars(sym, limit=80)
                if df.is_empty():
                    return []
                return [
                    (str(r["trade_date"]), float(r["close"]))
                    for r in df.select(["trade_date", "close"]).to_dicts()
                ]
            except Exception:  # noqa: BLE001
                return []

        (
            margin_hist,
            org_lhb,
            anchor_chain,
            fut_inst,
            opt_inst,
            stock_bars,
            bench_bars,
            qvix_map,
        ) = await asyncio.gather(
            self._fetch_stock_margin_history(std, limit=20) if not norm.is_index else asyncio.sleep(0, result=[]),
            self._fetch_stock_org_lhb_recent(std, limit=12) if not norm.is_index else asyncio.sleep(0, result=[]),
            self.get_option_chain(anchor_etf),
            self.get_institution_positions(cffex_fut, window_days=15),
            self.get_institution_positions(cffex_opt, window_days=15),
            _safe_bars(std),
            _safe_bars(anchor_etf),
            self._fetch_qvix_map(),
            return_exceptions=True,
        )

        m_hist = margin_hist if isinstance(margin_hist, list) else []
        lhb_list = org_lhb if isinstance(org_lhb, list) else []
        chain_obj = anchor_chain if isinstance(anchor_chain, dict) else {}
        fut_obj = fut_inst if isinstance(fut_inst, dict) else {}
        opt_obj = opt_inst if isinstance(opt_inst, dict) else {}
        s_bars = stock_bars if isinstance(stock_bars, list) else []
        b_bars = bench_bars if isinstance(bench_bars, list) else []
        q_map = qvix_map if isinstance(qvix_map, dict) else {}

        # 滚动 Beta 与相关性（20日 & 60日）
        beta_20 = compute_rolling_beta_corr(s_bars, b_bars, window=20)
        beta_60 = compute_rolling_beta_corr(s_bars, b_bars, window=60)

        # 锚定 ETF 期权最新日度统计 + V4 本地近 5 日主力资金流（合并单次线程池调用）
        def _load_fusion_lake() -> tuple[Any, Any]:
            _, st_rows = self._lake.get_option_daily_stats_by_date()
            cf_h = self._lake.get_stock_capital_flow_history(std, limit=5) if not norm.is_index else []
            return st_rows, cf_h

        stat_rows, cf_hist = await self._lake.run_async(_load_fusion_lake)
        anchor_stat = next((x for x in stat_rows if x["underlying"] == anchor_etf), None)
        q_pts = q_map.get(anchor_etf) or []
        anchor_qvix = q_pts[-1]["close"] if q_pts else (anchor_stat.get("qvix") if anchor_stat else None)

        # 个股龙虎榜机构汇总
        org_lhb_summary = {
            "appearances": len(lhb_list),
            "total_buy_yi": round(sum(x["buy_amt_wan"] for x in lhb_list) / 1e4, 3),
            "total_sell_yi": round(sum(x["sell_amt_wan"] for x in lhb_list) / 1e4, 3),
            "total_net_buy_yi": round(sum(x["net_buy_wan"] for x in lhb_list) / 1e4, 3),
            "latest_date": lhb_list[0]["trade_date"] if lhb_list else None,
        }

        margin_latest = m_hist[-1] if m_hist else None
        # 若 ETF 等标的东财未给出融资占流通市值比 (0.0)，有流通市值/规模时本地补算
        if (
            margin_latest
            and margin_latest.get("rz_balance_ratio_pct", 0.0) <= 0.0
            and circ_mv_yi
            and circ_mv_yi > 0
        ):
            margin_latest = {
                **margin_latest,
                "rz_balance_ratio_pct": round(
                    float(margin_latest["rz_balance_yi"]) / circ_mv_yi * 100.0, 2
                ),
            }

        fusion = evaluate_stock_derivatives_fusion(
            margin_latest=margin_latest,
            org_lhb_summary=org_lhb_summary,
            anchor_stat=anchor_stat,
            anchor_chain=chain_obj,
            cffex_summary=fut_obj.get("summary") if isinstance(fut_obj, dict) else None,
            stock_pct_chg=stock_pct,
        )

        # V4 四维资金画像：叠加本地落湖近 5 日主力资金流 + 两融 + 机构龙虎榜 + 换手率
        main_net_5d_wan = (
            round(sum(float(x.get("main_net") or 0.0) for x in cf_hist) / 1e4, 2)
            if cf_hist
            else None
        )
        main_net_ratio = (
            round(float(cf_hist[-1].get("main_net_ratio") or 0.0), 2) if cf_hist else None
        )
        capital_profile = classify_capital_profile(
            main_net_5d_wan=main_net_5d_wan,
            main_net_ratio=main_net_ratio,
            margin_latest=margin_latest,
            org_lhb_summary=org_lhb_summary,
            turnover_rate=turnover_rate,
            stock_pct_chg=stock_pct,
        )

        # 精简锚定期权摘要（PCR 优先对齐交易所全月日度统计口径，与 /options 9 大表保持一致）
        anchor_chain_compact = {
            "underlying": anchor_etf,
            "name": mapping["anchor_etf_name"],
            "spot_price": chain_obj.get("spot_price"),
            "spot_pct_chg": chain_obj.get("spot_pct_chg"),
            "selected_expiry_month": chain_obj.get("selected_expiry_month"),
            "days_left": chain_obj.get("days_left"),
            "volume_pcr": (anchor_stat or {}).get("volume_pcr") or chain_obj.get("volume_pcr"),
            "oi_pcr": (anchor_stat or {}).get("oi_pcr") or chain_obj.get("oi_pcr"),
            "total_oi": (anchor_stat or {}).get("total_oi")
            or ((chain_obj.get("total_call_oi") or 0) + (chain_obj.get("total_put_oi") or 0)),
            "atm_iv_pct": chain_obj.get("atm_iv_pct"),
            "iv_skew_pct": chain_obj.get("iv_skew_pct"),
            "qvix": anchor_qvix,
            "max_pain": (chain_obj.get("max_pain") or {}).get("max_pain_price"),
            "max_pain_distance_pct": (chain_obj.get("max_pain") or {}).get("distance_pct"),
            "call_walls": (chain_obj.get("call_walls") or [])[:2],
            "put_walls": (chain_obj.get("put_walls") or [])[:2],
            "net_gex_yi": chain_obj.get("net_gex_yi"),
            "gex_regime": chain_obj.get("gex_regime"),
        }

        payload = {
            "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "symbol": std,
            "name": stock_name,
            "board": norm.board.value,
            "price": round(stock_price, 3),
            "pct_chg": round(stock_pct, 2),
            "circ_mv_yi": round(circ_mv_yi, 2) if circ_mv_yi is not None else None,
            "disclosure": (
                "A 股单只普通股票无场内个股期权；下方展示该股自身每日融资融券多空单与龙虎榜机构买卖，"
                "并按风格/板块自动锚定对应场内 ETF 股票期权与中金所机构多空持仓执行联合研判。"
                if mapping["match_mode"] != "direct_etf_option"
                else "该标的为交易所直接挂牌场内股票期权标的，下方展示自身期权多空指标与机构衍生品持仓。"
            ),
            "mapping": mapping,
            "beta_linkage": {
                "beta_20d": beta_20["beta"],
                "corr_20d": beta_20["correlation"],
                "beta_60d": beta_60["beta"],
                "corr_60d": beta_60["correlation"],
                "sample_days_60d": beta_60["sample_days"],
            },
            "fusion": fusion,
            "capital_profile": capital_profile,
            "stock_margin": {
                "is_margin_eligible": len(m_hist) > 0,
                "latest": margin_latest,
                "history": m_hist,
            },
            "stock_org_lhb": {
                "summary": org_lhb_summary,
                "records": lhb_list[:8],
            },
            "anchor_option": anchor_chain_compact,
            "anchor_cffex_futures": {
                "product": cffex_fut,
                "trade_date": fut_obj.get("trade_date"),
                "summary": fut_obj.get("summary"),
                "key_brokers": (fut_obj.get("key_brokers") or [])[:5],
            },
            "anchor_cffex_option": {
                "product": cffex_opt,
                "trade_date": opt_obj.get("trade_date"),
                "summary": opt_obj.get("summary"),
                "key_brokers": (opt_obj.get("key_brokers") or [])[:5],
            },
        }
        await self._cache.set(cache_key, payload, ttl_seconds=90.0)
        return payload

    async def get_intraday_derivatives_pulse(self) -> dict[str, Any]:
        """毫秒级本地衍生品脉搏快照（供盘中红绿灯总闸门与预警引擎低延迟调用，绝不阻塞主链）。"""
        cached = await self._cache.get("options:intraday_pulse")
        if cached is not None:
            return cached

        def _load_pulse_lake() -> tuple[Any, Any, Any, Any]:
            _, o_r = self._lake.get_option_daily_stats_by_date()
            _, if_r = self._lake.get_cffex_inst_positions_by_date("IF")
            _, im_r = self._lake.get_cffex_inst_positions_by_date("IM")
            q_h = self._lake.get_option_daily_stats_history(underlying="510300.SH", limit=5)
            return o_r, if_r, im_r, q_h

        opt_rows, if_rows, im_rows, qvix_hist = await self._lake.run_async(_load_pulse_lake)
        call_oi = sum(float(r.get("call_oi") or 0.0) for r in opt_rows)
        put_oi = sum(float(r.get("put_oi") or 0.0) for r in opt_rows)
        oi_pcr = round(put_oi / call_oi * 100.0, 2) if call_oi > 0 else None

        if_net_chg = round(sum(float(r.get("net_chg") or 0.0) for r in if_rows), 1) if if_rows else None
        im_net_chg = round(sum(float(r.get("net_chg") or 0.0) for r in im_rows), 1) if im_rows else None

        # 优先读已缓存的 300ETF 近月期权链 Net GEX（不强拉外网阻塞闸门）
        net_gex_yi: float | None = None
        for m in _default_expiry_months(datetime.now(CN_TZ).date())[:2]:
            ch = await self._cache.get(f"options:chain:510300.SH:{m}")
            if isinstance(ch, dict) and ch.get("net_gex_yi") is not None:
                net_gex_yi = float(ch["net_gex_yi"])
                break

        qvix_300 = next(
            (float(r["qvix"]) for r in opt_rows if r.get("underlying") == "510300.SH" and r.get("qvix")),
            None,
        )
        qvix_chg_pct: float | None = None
        try:
            valid_qvix = [
                float(r["qvix"])
                for r in qvix_hist
                if r.get("qvix") is not None and float(r["qvix"]) > 0
            ]
            if valid_qvix:
                if qvix_300 is None:
                    qvix_300 = valid_qvix[-1]
                if len(valid_qvix) >= 2 and valid_qvix[-2] > 0:
                    qvix_chg_pct = round(
                        (valid_qvix[-1] - valid_qvix[-2]) / valid_qvix[-2] * 100.0, 2
                    )
        except Exception:  # noqa: BLE001
            pass

        pulse = {
            "oi_pcr": oi_pcr,
            "net_gex_yi": net_gex_yi,
            "cffex_if_net_chg": if_net_chg,
            "cffex_im_net_chg": im_net_chg,
            "qvix_300": qvix_300,
            "qvix_value": qvix_300,
            "qvix_chg_pct": qvix_chg_pct,
        }
        await self._cache.set("options:intraday_pulse", pulse, ttl_seconds=30.0)
        return pulse
