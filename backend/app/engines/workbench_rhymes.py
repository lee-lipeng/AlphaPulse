from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.core.calendar import CN_TZ
from app.core.lazy_import import lazy_module

if TYPE_CHECKING:
    import numpy as np
else:
    np = lazy_module("numpy")
from app.core.symbol import (
    CORE_INDICES,
    normalize_symbol,
)
from app.storage.models import (
    Security,
)
from app.tools.facade import (
    resolve_symbol_or_name,
)

if TYPE_CHECKING:
    from app.container import AppContainer

def _zscore_vec(arr: np.ndarray) -> np.ndarray | None:
    std = float(np.std(arr))
    if not np.isfinite(std) or std < 1e-8:
        return None
    return (arr - float(np.mean(arr))) / std


async def match_history_rhymes(
    container: AppContainer,
    raw_symbol: str,
    *,
    window: int = 20,
    forward_days: int = 10,
    top_k: int = 5,
) -> dict[str, Any]:
    """本地 DuckDB「历史相似 K 线与量价形态匹配器（History Rhymes）」。

    100% 离线运行于本地 DuckDB + NumPy 向量化检索，毫秒级返回历史上最相似的 Top-K 真实走势样本
    及其后续 T+3 / T+5 / T+10 真实收益分布，零外部付费接口。
    """
    resolved_sym, resolved_name = await resolve_symbol_or_name(container, raw_symbol)
    norm = normalize_symbol(
        resolved_sym, is_index=(resolved_sym in CORE_INDICES or resolved_sym.startswith("399"))
    )
    win = max(10, min(int(window), 40))
    fwd = max(5, min(int(forward_days), 20))
    k_lim = max(3, min(int(top_k), 8))

    cache_key = f"workbench:history_rhymes:{norm.standard}:{win}:{fwd}:{k_lim}"
    cached = await container.cache.get(cache_key)
    if cached is not None:
        return cached

    # 确保目标标的日线已在本地数据湖就绪
    target_df, _ = await container.market_sync.ensure_daily_bars(
        norm.standard, limit=max(260, win + fwd + 60), adjust="qfq"
    )
    if target_df is None or target_df.is_empty() or len(target_df) < win + 2:
        return {
            "symbol": norm.standard,
            "name": resolved_name,
            "available": False,
            "window": win,
            "message": f"标的 {norm.standard} 有效日线不足 {win} 根，暂无法进行相似形态检索。",
            "current_path": [],
            "matches": [],
            "stats": {},
        }

    # 读取名称映射
    name_map: dict[str, str] = {norm.standard: resolved_name}
    async with container.db.read_session() as sess:
        sec_rows = (await sess.execute(select(Security.symbol, Security.name))).all()
        for s_code, s_name in sec_rows:
            if s_name:
                name_map[str(s_code)] = str(s_name)

    def _compute_rhymes_sync() -> dict[str, Any]:
        t_closes = target_df["close"].to_numpy().astype(np.float64)
        t_vols = target_df["volume"].to_numpy().astype(np.float64)
        t_dates = [str(d)[:10] for d in target_df["trade_date"].to_list()]

        cur_c = t_closes[-win:]
        cur_v = np.log1p(np.maximum(0.0, t_vols[-win:]))
        base_c = float(cur_c[0])
        if base_c <= 0:
            return {"available": False, "message": "目标标的近期基准价异常"}

        cur_ret_path = ((cur_c / base_c) - 1.0) * 100.0
        zc = _zscore_vec(cur_c)
        zv = _zscore_vec(cur_v)
        if zc is None:
            return {"available": False, "message": "目标标的近期价格波动为零，无法匹配"}

        # 从 DuckDB 抽取最多 100 只高成熟度历史池 + 目标自身全历史
        peer_syms = container.lake.list_mature_symbols(min_bars=win + fwd + 40, limit=100)
        scan_syms = list(dict.fromkeys([norm.standard, *peer_syms]))
        bars_map = container.lake.get_daily_bars_batch(scan_syms, limit_per_symbol=360)
        if norm.standard not in bars_map and not norm.is_index:
            bars_map[norm.standard] = target_df
        elif norm.is_index:
            bars_map[norm.standard] = target_df

        candidates: list[dict[str, Any]] = []
        total_windows_scanned = 0

        for sym, df in bars_map.items():
            if df is None or df.is_empty() or len(df) < win + fwd + 5:
                continue
            closes = df["close"].to_numpy().astype(np.float64)
            vols = np.log1p(np.maximum(0.0, df["volume"].to_numpy().astype(np.float64)))
            dates = [str(d)[:10] for d in df["trade_date"].to_list()]
            n = len(closes)
            # 自身排除最近 win+10 根以防与当前窗口重叠
            max_start = n - win - fwd - (win + 10 if sym == norm.standard else 0)
            if max_start <= 0:
                continue

            # 利用 stride_tricks 构造 (M, win) 矩阵做纯 NumPy 批量余弦/相关系数计算
            starts = np.arange(0, max_start + 1, 2)  # 步长 2 兼顾覆盖与毫秒速度
            if len(starts) == 0:
                continue
            total_windows_scanned += len(starts)

            idx_mat = starts[:, None] + np.arange(win)[None, :]
            c_mat = closes[idx_mat]
            c_mean = c_mat.mean(axis=1, keepdims=True)
            c_std = c_mat.std(axis=1, keepdims=True)
            valid_mask = (c_std[:, 0] > 1e-8) & (c_mat[:, 0] > 0)
            if not np.any(valid_mask):
                continue

            c_norm = np.zeros_like(c_mat)
            c_norm[valid_mask] = (c_mat[valid_mask] - c_mean[valid_mask]) / c_std[valid_mask]
            price_corr = (c_norm @ zc) / win

            if zv is not None:
                v_mat = vols[idx_mat]
                v_mean = v_mat.mean(axis=1, keepdims=True)
                v_std = v_mat.std(axis=1, keepdims=True)
                v_valid = valid_mask & (v_std[:, 0] > 1e-8)
                v_norm = np.zeros_like(v_mat)
                v_norm[v_valid] = (v_mat[v_valid] - v_mean[v_valid]) / v_std[v_valid]
                vol_corr = (v_norm @ zv) / win
                score_vec = np.where(v_valid, 0.78 * price_corr + 0.22 * vol_corr, price_corr)
            else:
                score_vec = price_corr

            score_vec = np.where(valid_mask, score_vec, -2.0)
            # 取该标的最优的 1~2 个非重叠窗口
            order = np.argsort(score_vec)[::-1]
            picked_starts: list[int] = []
            for pos in order[:12]:
                sc = float(score_vec[pos])
                if sc < 0.65:
                    break
                st = int(starts[pos])
                if any(abs(st - prev_s) < win for prev_s in picked_starts):
                    continue
                picked_starts.append(st)
                seg_c = closes[st : st + win]
                fwd_c = closes[st + win : st + win + fwd]
                anchor_end = float(seg_c[-1])
                anchor_start = float(seg_c[0])
                if anchor_end <= 0 or anchor_start <= 0:
                    continue
                pat_path = [round(float((x / anchor_start - 1.0) * 100.0), 2) for x in seg_c]
                fwd_path = [round(float((x / anchor_end - 1.0) * 100.0), 2) for x in fwd_c]
                ret_t3 = fwd_path[2] if len(fwd_path) >= 3 else None
                ret_t5 = fwd_path[4] if len(fwd_path) >= 5 else None
                ret_t10 = fwd_path[9] if len(fwd_path) >= 10 else None
                candidates.append(
                    {
                        "symbol": sym,
                        "name": name_map.get(sym, sym),
                        "same_stock": sym == norm.standard,
                        "start_date": dates[st],
                        "end_date": dates[st + win - 1],
                        "similarity_pct": round(min(99.9, max(0.0, sc * 100.0)), 1),
                        "pattern_path": pat_path,
                        "forward_path": fwd_path,
                        "ret_t3": ret_t3,
                        "ret_t5": ret_t5,
                        "ret_t10": ret_t10,
                    }
                )
                if len(picked_starts) >= (2 if sym == norm.standard else 1):
                    break

        # 轻微加权同股历史（+2% 亲和分），保留跨股共性
        candidates.sort(
            key=lambda item: item["similarity_pct"] + (2.0 if item["same_stock"] else 0.0),
            reverse=True,
        )
        top_matches = candidates[:k_lim]

        if not top_matches:
            return {
                "available": False,
                "message": "本地数据湖历史样本量不足以匹配高相似度形态（可在系统配置一键水合更多历史日线）",
                "scanned_windows": total_windows_scanned,
                "current_path": [round(float(x), 2) for x in cur_ret_path],
                "current_dates": t_dates[-win:],
                "matches": [],
                "stats": {},
            }

        def _win_rate_and_median(key: str) -> tuple[float | None, float | None]:
            vals = [float(m[key]) for m in top_matches if m.get(key) is not None]
            if not vals:
                return None, None
            arr = np.asarray(vals, dtype=np.float64)
            return (
                round(float(np.mean(arr > 0) * 100.0), 1),
                round(float(np.median(arr)), 2),
            )

        win_t3, med_t3 = _win_rate_and_median("ret_t3")
        win_t5, med_t5 = _win_rate_and_median("ret_t5")
        win_t10, med_t10 = _win_rate_and_median("ret_t10")
        fwd_matrix = np.array([m["forward_path"] for m in top_matches], dtype=np.float64)
        mean_fwd = [round(float(x), 2) for x in np.mean(fwd_matrix, axis=0)]
        p25_fwd = [round(float(x), 2) for x in np.percentile(fwd_matrix, 25, axis=0)]
        p75_fwd = [round(float(x), 2) for x in np.percentile(fwd_matrix, 75, axis=0)]

        return {
            "available": True,
            "scanned_symbols": len(bars_map),
            "scanned_windows": total_windows_scanned,
            "current_dates": t_dates[-win:],
            "current_path": [round(float(x), 2) for x in cur_ret_path],
            "matches": top_matches,
            "stats": {
                "sample_count": len(top_matches),
                "win_rate_t3_pct": win_t3,
                "win_rate_t5_pct": win_t5,
                "win_rate_t10_pct": win_t10,
                "median_t3_pct": med_t3,
                "median_t5_pct": med_t5,
                "median_t10_pct": med_t10,
                "mean_forward_path": mean_fwd,
                "p25_forward_path": p25_fwd,
                "p75_forward_path": p75_fwd,
            },
        }

    computed = await container.lake.run_async(_compute_rhymes_sync)
    result = {
        "symbol": norm.standard,
        "name": resolved_name,
        "window": win,
        "forward_days": fwd,
        "as_of": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        **computed,
    }
    await container.cache.set(cache_key, result, ttl_seconds=600.0)
    return result
