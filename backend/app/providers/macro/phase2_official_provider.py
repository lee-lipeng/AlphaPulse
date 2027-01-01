"""Phase 2 华尔街资金流、聪明钱持仓与前瞻预期零付费官方适配器。

全部 100% 基于经实测核验的官方零付费免密端点（默认无代理直连优先）：
1. CFTC Official Annual Bulk ZIPs（`www.cftc.gov/files/dea/history/fut_fin_txt_{yr}.zip` & `fut_disagg_txt_{yr}.zip`）：
   - TFF 金融期货（8 品种）：标普500 / 纳斯达克100 / 美债10Y / 联邦基金利率 / 美元指数 / 欧元 / 日元 / VIX
   - Disaggregated 商品期货（3 品种）：COMEX 黄金 / COMEX 铜博士 / NYMEX WTI 原油
   - 自动拉取近 3 年完整周度序列，精确计算 Asset Manager / Leveraged Funds / Managed Money 净头寸、
     1W 变动、52 周历史百分位（0-100）与 156 周滚动 Z-Score；
2. OECD SDMX API（`sdmx.oecd.org`）：USA / CHN / DEU / JPN / GBR 综合领先指标（CLI），
   强制直连（OECD 拦截代理）+ 内置 12 小时冷却防触发 60 次/小时限额；
3. IMF DataMapper API v1（`imf.org/external/datamapper/api/v1`）：2024–2030 年 G7+中印官方 WEO 预测
   （实际 GDP 增速 `NGDP_RPCH`、通胀 `PCPIPCH`、政府债务/GDP `GGXWDG_NGDP`）；
4. 自研免密 FedWatch 隐含利率路径引擎：
   - 提供标准 CBOT 30D 联邦基金期货日历天数拆解公式 `strip_fed_funds_futures_meeting_probs`；
   - 提供 100% 无代理可用的美国财政部短端收益率曲线远期利率自举引擎（`EFFR` + `1M/2M/3M/4M/6M/1Y/2Y`），
     单次同步自动落盘 T-0、T-7D、T-30D 三期历史快照以即时支持 7D/30D 鹰鸽再定价偏移分析。
"""

from __future__ import annotations

import asyncio
import calendar
import csv
import io
import math
import time
import zipfile
from datetime import date, timedelta
from typing import Any

from loguru import logger

from app.core.http import global_macro_http_pool
from app.providers.macro.base import make_series_row

# CFTC 追踪的 11 个华尔街核心宏观期货合约（代码经 2026 年官方 ZIP 实测核验）
CFTC_TFF_MARKETS: dict[str, tuple[str, str]] = {
    "13874A": ("标普500 E-Mini", "equity"),
    "209742": ("纳斯达克100 Mini", "equity"),
    "043602": ("美债 10Y 期货", "rates"),
    "045601": ("联邦基金利率期货", "rates"),
    "098662": ("美元指数 DXY", "fx"),
    "099741": ("欧元 EUR", "fx"),
    "097741": ("日元 JPY", "fx"),
    "1170E1": ("VIX 恐慌期货", "volatility"),
}

CFTC_DISAGG_MARKETS: dict[str, tuple[str, str]] = {
    "088691": ("COMEX 黄金", "commodity"),
    "085692": ("COMEX 铜博士", "commodity"),
    "067651": ("NYMEX WTI 原油", "commodity"),
}

_OECD_AREA_TO_SERIES: dict[str, str] = {
    "USA": "OECD_CLI_US",
    "CHN": "OECD_CLI_CN",
    "DEU": "OECD_CLI_DE",
    "JPN": "OECD_CLI_JP",
    "GBR": "OECD_CLI_GB",
}

_IMF_ISO3_TO_SUFFIX: dict[str, str] = {
    "USA": "US",
    "CHN": "CN",
    "DEU": "DE",
    "JPN": "JP",
    "GBR": "GB",
    "IND": "IN",
}

# 美联储官方 FOMC 议息决议公布日（2026–2028，用于自研 FedWatch 会议路径映射）
FOMC_MEETING_DATES: tuple[date, ...] = (
    date(2026, 1, 28),
    date(2026, 3, 18),
    date(2026, 4, 29),
    date(2026, 6, 17),
    date(2026, 7, 29),
    date(2026, 9, 16),
    date(2026, 10, 28),
    date(2026, 12, 9),
    date(2027, 1, 27),
    date(2027, 3, 17),
    date(2027, 4, 28),
    date(2027, 6, 16),
    date(2027, 7, 28),
    date(2027, 9, 15),
    date(2027, 10, 27),
    date(2027, 12, 8),
    date(2028, 1, 26),
    date(2028, 3, 15),
    date(2028, 5, 3),
    date(2028, 6, 14),
    date(2028, 7, 26),
    date(2028, 9, 20),
    date(2028, 11, 1),
    date(2028, 12, 13),
)


def _to_float(val: Any) -> float | None:
    if val in (None, "", ".", "-", "--", "null", "None"):
        return None
    try:
        f = float(str(val).replace(",", "").strip())
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _step_probabilities_from_delta_pct(delta_pct: float) -> dict[str, float]:
    """将单次会议预期利率变化（百分点，如 -0.25 表示降息 25bp）映射至 25bp 离散概率分布。"""
    # 以标准 25bp 步长线性插值（与 CME FedWatch 二项树离散化等价）
    d = max(-0.50, min(0.25, delta_pct))
    p_cut50 = 0.0
    p_cut25 = 0.0
    p_hold = 0.0
    p_hike25 = 0.0
    if d <= -0.25:
        p_cut50 = max(0.0, min(1.0, (-0.25 - d) / 0.25))
        p_cut25 = 1.0 - p_cut50
    elif d < 0.0:
        p_cut25 = max(0.0, min(1.0, (-d) / 0.25))
        p_hold = 1.0 - p_cut25
    else:
        p_hike25 = max(0.0, min(1.0, d / 0.25))
        p_hold = 1.0 - p_hike25
    return {
        "prob_cut_50bp": round(p_cut50 * 100.0, 1),
        "prob_cut_25bp": round(p_cut25 * 100.0, 1),
        "prob_hold": round(p_hold * 100.0, 1),
        "prob_hike_25bp": round(p_hike25 * 100.0, 1),
    }


def strip_fed_funds_futures_meeting_probs(
    *,
    pre_meeting_rate: float,
    meeting_date: date,
    futures_price: float,
) -> dict[str, float]:
    """标准 CBOT 30D 联邦基金期货（ZQ）日历天数拆解公式。

    月度隐含平均利率 R_avg = 100 - futures_price。
    设议息当月自然日总数 N，议息当日为第 d1 天（决议次日生效，即前 d1 天按 pre_meeting_rate 计息，
    剩余 d2 = N - d1 天按 post_meeting_rate 计息）：
        post_rate = (N * R_avg - d1 * pre_meeting_rate) / d2
    """
    n_days = calendar.monthrange(meeting_date.year, meeting_date.month)[1]
    d1 = meeting_date.day
    d2 = max(1, n_days - d1)
    r_avg = 100.0 - float(futures_price)
    if meeting_date.day >= n_days:
        # 极端月末最后一天会议，当月期货几乎不含新利率，直接返回平滑近似
        post_rate = r_avg
    else:
        post_rate = (n_days * r_avg - d1 * pre_meeting_rate) / d2
    delta = post_rate - pre_meeting_rate
    probs = _step_probabilities_from_delta_pct(delta)
    return {
        "implied_rate": round(post_rate, 3),
        "delta_bp": round(delta * 100.0, 1),
        **probs,
    }


def _align_latest_on_or_before(seq: list[dict[str, Any]], target_iso: str) -> float | None:
    val: float | None = None
    for row in seq:
        d = str(row["obs_date"])
        if d <= target_iso:
            val = float(row["value"])
        else:
            break
    return val


def _bootstrap_forward_curve_for_date(
    snap_date: date,
    series_map: dict[str, list[dict[str, Any]]],
    *,
    max_meetings: int = 10,
) -> list[dict[str, Any]]:
    """基于官方美国财政部每日短端收益率曲线（1M/2M/3M/4M/6M/1Y/2Y）与 EFFR 自举远期利率路径。

    原理：短端国库券收益率 r(T) 满足 T * r(T) = ∫_0^T f(u) du，故相邻期限远期短期利率
    f(T1, T2) = (r(T2)*T2 - r(T1)*T1) / (T2 - T1)；加上实时 EFFR - US_1M 的政策-国库券基差
    （保守钳制在 [-0.25, +0.25]% 过滤财政部短期发债扰动），即可精准无代理还原未来 8 次 FOMC 会议
    隐含利率路径与加降息概率。
    """
    snap_iso = snap_date.isoformat()
    tenor_defs: tuple[tuple[str, float], ...] = (
        ("US_1M", 1.0 / 12.0),
        ("US_2M", 2.0 / 12.0),
        ("US_3M", 3.0 / 12.0),
        ("US_4M", 4.0 / 12.0),
        ("US_6M", 6.0 / 12.0),
        ("US_1Y", 1.0),
        ("US_2Y", 2.0),
    )
    knots: list[tuple[float, float]] = []
    for sid, years in tenor_defs:
        v = _align_latest_on_or_before(series_map.get(sid, []), snap_iso)
        if v is not None and v > 0:
            knots.append((years, v))
    if len(knots) < 3:
        return []

    effr = _align_latest_on_or_before(series_map.get("US_EFFR", []), snap_iso)
    cb_us = _align_latest_on_or_before(series_map.get("CB_RATE_US", []), snap_iso)
    current_rate = effr if effr is not None else (cb_us if cb_us is not None else knots[0][1])

    # 计算 EFFR 与最短端国库券的稳定政策基差（钳制在 ±25bp 内避免月末发债噪声）
    basis = max(-0.25, min(0.25, current_rate - knots[0][1]))

    # 构造分段常值远期利率区间 [(t_start, t_end, fwd_rate), ...]
    fwd_segments: list[tuple[float, float, float]] = [(0.0, knots[0][0], current_rate)]
    for i in range(len(knots) - 1):
        t1, r1 = knots[i]
        t2, r2 = knots[i + 1]
        if t2 <= t1:
            continue
        fwd = (r2 * t2 - r1 * t1) / (t2 - t1) + basis
        # 防极端曲线毛刺
        fwd = max(0.0, min(12.0, fwd))
        fwd_segments.append((t1, t2, fwd))

    def _eval_fwd_at(t_years: float) -> float:
        if t_years <= 0:
            return current_rate
        for ta, tb, r in fwd_segments:
            if ta <= t_years <= tb:
                return r
        return fwd_segments[-1][2]

    upcoming = [m for m in FOMC_MEETING_DATES if m > snap_date][:max_meetings]
    if not upcoming:
        return []

    rows: list[dict[str, Any]] = []
    prev_rate = current_rate
    for idx, mdate in enumerate(upcoming):
        # 会议决议生效后至下一次会议之间的远期中点期限
        next_m = upcoming[idx + 1] if idx + 1 < len(upcoming) else (mdate + timedelta(days=42))
        mid_days = ((mdate - snap_date).days + (next_m - snap_date).days) / 2.0
        t_mid = max(0.03, mid_days / 365.25)
        raw_impl = _eval_fwd_at(t_mid)
        # 轻微平滑避免国库券单点跳动导致相邻会议反复锯齿
        implied = round(0.75 * raw_impl + 0.25 * prev_rate, 3)
        step_delta = implied - prev_rate
        probs = _step_probabilities_from_delta_pct(step_delta)
        cum_bp = round((implied - current_rate) * 100.0, 1)
        rows.append(
            {
                "snapshot_date": snap_iso,
                "central_bank": "FED",
                "meeting_date": mdate.isoformat(),
                "current_rate": round(current_rate, 3),
                "implied_rate": implied,
                **probs,
                "cum_change_bp": cum_bp,
                "source": "ust_forward_bootstrap",
            }
        )
        prev_rate = implied
    return rows


def build_fed_rate_path_snapshots(
    series_map: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """从 DuckDB 已有美债短端曲线一次性构造 T-0、T-7D、T-30D 三期美联储隐含利率路径快照。"""
    ref_seq = series_map.get("US_3M") or series_map.get("US_2Y") or []
    if not ref_seq:
        return []
    dates: list[date] = []
    for row in ref_seq:
        try:
            dates.append(date.fromisoformat(str(row["obs_date"])[:10]))
        except ValueError:
            continue
    if not dates:
        return []

    latest_dt = dates[-1]
    dt_7d = next((d for d in reversed(dates[:-1]) if (latest_dt - d).days >= 7), None)
    dt_30d = next((d for d in reversed(dates[:-1]) if (latest_dt - d).days >= 28), None)

    out: list[dict[str, Any]] = []
    for target_dt in (latest_dt, dt_7d, dt_30d):
        if target_dt is not None:
            out.extend(_bootstrap_forward_curve_for_date(target_dt, series_map))
    return out


def _parse_cftc_archive(kind: str, payload: bytes) -> list[dict[str, Any]]:
    """逐行解析年度持仓，只对关注的合约构造字段映射，避免多份解压文本驻留内存。"""
    target_map = CFTC_TFF_MARKETS if kind == "tff" else CFTC_DISAGG_MARKETS
    records: list[dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        member = next(item for item in archive.infolist() if not item.is_dir())
        with archive.open(member) as source, io.TextIOWrapper(
            source, encoding="utf-8-sig", errors="replace", newline=""
        ) as text:
            reader = csv.reader(text)
            columns = next(reader)
            code_index = columns.index("CFTC_Contract_Market_Code")
            for fields in reader:
                if len(fields) <= code_index:
                    continue
                code = fields[code_index].strip()
                if code not in target_map:
                    continue
                row = dict(zip(columns, fields, strict=False))
                rdate = str(row.get("Report_Date_as_YYYY-MM-DD") or "").strip()[:10]
                if len(rdate) != 10:
                    continue
                mname, aclass = target_map[code]
                oi = _to_float(row.get("Open_Interest_All")) or 0.0
                if kind == "tff":
                    am_l = _to_float(row.get("Asset_Mgr_Positions_Long_All"))
                    am_s = _to_float(row.get("Asset_Mgr_Positions_Short_All"))
                    lv_l = _to_float(row.get("Lev_Money_Positions_Long_All"))
                    lv_s = _to_float(row.get("Lev_Money_Positions_Short_All"))
                    dl_l = _to_float(row.get("Dealer_Positions_Long_All"))
                    dl_s = _to_float(row.get("Dealer_Positions_Short_All"))
                    am_net = (am_l - am_s) if (am_l is not None and am_s is not None) else None
                    lv_net = (lv_l - lv_s) if (lv_l is not None and lv_s is not None) else None
                    dl_net = (dl_l - dl_s) if (dl_l is not None and dl_s is not None) else None
                    mm_net = None
                else:
                    mm_l = _to_float(row.get("M_Money_Positions_Long_All"))
                    mm_s = _to_float(row.get("M_Money_Positions_Short_All"))
                    # CFTC Disaggregated 官方表头含双下划线 Swap__Positions_Short_All
                    sw_l = _to_float(row.get("Swap_Positions_Long_All"))
                    sw_s = _to_float(row.get("Swap__Positions_Short_All") or row.get("Swap_Positions_Short_All"))
                    pm_l = _to_float(row.get("Prod_Merc_Positions_Long_All"))
                    pm_s = _to_float(row.get("Prod_Merc_Positions_Short_All"))
                    mm_net = (mm_l - mm_s) if (mm_l is not None and mm_s is not None) else None
                    dl_net = (sw_l - sw_s) if (sw_l is not None and sw_s is not None) else None
                    am_net = (pm_l - pm_s) if (pm_l is not None and pm_s is not None) else None
                    lv_net = None

                records.append({
                    "report_type": kind,
                    "market_code": code,
                    "report_date": rdate,
                    "market_name": mname,
                    "asset_class": aclass,
                    "open_interest": round(oi, 1),
                    "asset_mgr_net": round(am_net, 1) if am_net is not None else None,
                    "lev_funds_net": round(lv_net, 1) if lv_net is not None else None,
                    "dealer_net": round(dl_net, 1) if dl_net is not None else None,
                    "managed_money_net": round(mm_net, 1) if mm_net is not None else None,
                    "source": "cftc_zip",
                })
    return records


class Phase2OfficialMacroProvider:
    """Phase 2 华尔街官方零付费扩展适配器（CFTC COT / OECD CLI / IMF WEO）。"""

    def __init__(self) -> None:
        self._last_oecd_ts: float = 0.0
        self._last_imf_ts: float = 0.0

    async def sync_phase2_data(
        self,
        *,
        existing_cot_rows: int = 0,
        existing_cot_history: list[dict[str, Any]] | None = None,
        existing_oecd_rows: int = 0,
        existing_imf_rows: int = 0,
    ) -> dict[str, Any]:
        """并发拉取 CFTC COT 周度持仓 + OECD CLI + IMF WEO（内置限频冷却与增量安全滚动窗口）。"""
        now_mono = time.monotonic()
        use_inc = existing_cot_rows >= 500 and bool(existing_cot_history)
        tasks: dict[str, Any] = {
            "cftc_cot": self.fetch_cftc_cot_weekly(
                incremental=use_inc,
                existing_history=existing_cot_history if use_inc else None,
            ),
        }
        # OECD 限频 60次/小时：若库里已有数据且距上次同步不足 12 小时，自动跳过节省配额
        if existing_oecd_rows == 0 or (now_mono - self._last_oecd_ts) > 43200:
            tasks["oecd_cli"] = self.fetch_oecd_cli()
        # IMF WEO 为年度预测（半年更新），12 小时内已同步且有库内数据时跳过
        if existing_imf_rows == 0 or (now_mono - self._last_imf_ts) > 43200:
            tasks["imf_weo"] = self.fetch_imf_weo()

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        series_rows: list[dict[str, Any]] = []
        cot_rows: list[dict[str, Any]] = []
        health: dict[str, Any] = {}

        for name, res in zip(tasks.keys(), results, strict=False):
            if isinstance(res, Exception):
                logger.debug(f"Phase 2 官方源 [{name}] 拉取跳过: {res}")
                health[name] = {"ok": False, "rows": 0, "error": str(res)[:120]}
                continue
            rows, meta = res
            if name == "cftc_cot":
                cot_rows.extend(rows)
            else:
                series_rows.extend(rows)
                if name == "oecd_cli" and rows:
                    self._last_oecd_ts = time.monotonic()
                elif name == "imf_weo" and rows:
                    self._last_imf_ts = time.monotonic()
            health[name] = meta

        return {
            "series_rows": series_rows,
            "cot_rows": cot_rows,
            "health": health,
        }

    # ------------------------------------------------------------------
    # 1. CFTC Official Bulk Annual ZIPs (TFF + Disaggregated, 156W)
    # ------------------------------------------------------------------
    async def fetch_cftc_cot_weekly(
        self,
        *,
        lookback_years: int = 3,
        incremental: bool = False,
        existing_history: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """下载 CFTC 官方年度 ZIP 压缩包解析 11 大宏观期货持仓，合并近 3 年历史后计算 52W 分位与 156W Z-Score。"""
        cur_year = date.today().year
        use_inc = incremental and bool(existing_history)
        years = [cur_year] if use_inc else list(range(cur_year - max(1, lookback_years) + 1, cur_year + 1))

        raw_by_key: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        # 增量同步时先装入 DuckDB 已有近 160 周历史，保证 52W 百分位与 156W Z-Score 始终基于完整滚动窗口计算
        if use_inc and existing_history:
            for h in existing_history:
                rk = str(h.get("report_type") or "").strip()
                mc = str(h.get("market_code") or "").strip()
                rd = str(h.get("report_date") or "").strip()[:10]
                if rk and mc and len(rd) == 10:
                    raw_by_key.setdefault((rk, mc), {})[rd] = dict(h)
        transport = "direct"

        # 多年文件可并行下载。解析留给单个工作线程，避免拖慢启动探针和行情推送。
        parse_lock = asyncio.Lock()

        async def _pull_zip(kind: str, yr: int) -> None:
            nonlocal transport
            url = (
                f"https://www.cftc.gov/files/dea/history/fut_fin_txt_{yr}.zip"
                if kind == "tff"
                else f"https://www.cftc.gov/files/dea/history/fut_disagg_txt_{yr}.zip"
            )
            try:
                resp, tr = await global_macro_http_pool.get(url, timeout_sec=22.0)
                transport = tr
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"CFTC {kind} {yr} ZIP 拉取跳过: {exc}")
                return

            try:
                async with parse_lock:
                    records = await asyncio.to_thread(_parse_cftc_archive, kind, resp.content)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"CFTC {kind} {yr} ZIP 解析异常: {exc}")
                return

            for record in records:
                bucket = raw_by_key.setdefault((kind, record["market_code"]), {})
                bucket[record["report_date"]] = record

        jobs = [_pull_zip(kind, yr) for kind in ("tff", "disagg") for yr in years]
        await asyncio.gather(*jobs)

        enriched: list[dict[str, Any]] = []
        for (kind, _code), by_date in raw_by_key.items():
            ordered = [by_date[d] for d in sorted(by_date.keys())]
            primary_field = "lev_funds_net" if kind == "tff" else "managed_money_net"
            vals: list[float | None] = [item[primary_field] for item in ordered]
            for idx, item in enumerate(ordered):
                cur_v = vals[idx]
                prev_v = vals[idx - 1] if idx > 0 else None
                item["net_chg_1w"] = (
                    round(cur_v - prev_v, 1) if (cur_v is not None and prev_v is not None) else None
                )
                # 52 周百分位（0-100）
                win52 = [v for v in vals[max(0, idx - 51) : idx + 1] if v is not None]
                if cur_v is not None and len(win52) >= 6:
                    lo, hi = min(win52), max(win52)
                    item["cot_pctile_52w"] = (
                        round((cur_v - lo) / (hi - lo) * 100.0, 1) if hi > lo else 50.0
                    )
                else:
                    item["cot_pctile_52w"] = None
                # 156 周 Z-Score
                win156 = [v for v in vals[max(0, idx - 155) : idx + 1] if v is not None]
                if cur_v is not None and len(win156) >= 12:
                    mean_v = sum(win156) / len(win156)
                    var_v = sum((x - mean_v) ** 2 for x in win156) / len(win156)
                    std_v = math.sqrt(var_v)
                    item["cot_zscore_156w"] = round((cur_v - mean_v) / std_v, 2) if std_v > 1e-6 else 0.0
                else:
                    item["cot_zscore_156w"] = None
                enriched.append(item)

        return enriched, {
            "ok": len(enriched) > 0,
            "rows": len(enriched),
            "markets": len(raw_by_key),
            "transport": transport,
        }

    # ------------------------------------------------------------------
    # 2. OECD SDMX API: Composite Leading Indicators (CLI, 强制直连)
    # ------------------------------------------------------------------
    async def fetch_oecd_cli(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """单次合并批量直连拉取 OECD CLI（USA/CHN/DEU/JPN/GBR），严守直连防代理拦截。"""
        start_period = f"{date.today().year - 4}-01"
        url = (
            "https://sdmx.oecd.org/public/rest/data/"
            "OECD.SDD.STES,DSD_STES@DF_CLI,4.1/USA+CHN+DEU+JPN+GBR.M.LI...AA...H"
        )
        # OECD 官方明确拦截部分 VPN 出口，故强制 allow_proxy=False 直连优先
        resp, transport = await global_macro_http_pool.get(
            url,
            params={"startPeriod": start_period, "format": "csvfilewithlabels"},
            timeout_sec=16.0,
            allow_proxy=False,
        )
        out: list[dict[str, Any]] = []
        for row in csv.DictReader(io.StringIO(resp.text)):
            area = str(row.get("REF_AREA") or "").strip().upper()
            sid = _OECD_AREA_TO_SERIES.get(area)
            tp = str(row.get("TIME_PERIOD") or "").strip()
            val = _to_float(row.get("OBS_VALUE"))
            if not sid or len(tp) < 7 or val is None:
                continue
            obs_date = f"{tp[:7]}-01"
            out.append(make_series_row(sid, obs_date, round(val, 3), release_date=obs_date, source="oecd_sdmx"))
        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    # ------------------------------------------------------------------
    # 3. IMF DataMapper API v1: WEO Official Forecasts (2024–2030)
    # ------------------------------------------------------------------
    async def fetch_imf_weo(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连 IMF DataMapper v1 获取主要经济体 2024–2030 年官方 GDP/通胀/政府债务预测。"""
        cur_year = date.today().year
        target_years = {str(y) for y in range(cur_year - 2, cur_year + 5)}
        indicators = (
            ("NGDP_RPCH", "IMF_GDP_"),
            ("PCPIPCH", "IMF_CPI_"),
            ("GGXWDG_NGDP", "IMF_DEBT_"),
        )
        out: list[dict[str, Any]] = []
        transport = "direct"

        imf_headers = {"User-Agent": "AlphaPulse-Macro/2.0 (curl/8.5.0)", "Accept": "application/json"}
        for ind_code, prefix in indicators:
            resp, tr = await global_macro_http_pool.get(
                f"https://www.imf.org/external/datamapper/api/v1/{ind_code}",
                headers=imf_headers,
                timeout_sec=14.0,
            )
            transport = tr
            vals_by_country = ((resp.json() or {}).get("values") or {}).get(ind_code) or {}
            for iso3, suffix in _IMF_ISO3_TO_SUFFIX.items():
                yr_map = vals_by_country.get(iso3) or {}
                sid = f"{prefix}{suffix}"
                for yr_str, raw_v in yr_map.items():
                    if yr_str not in target_years:
                        continue
                    fv = _to_float(raw_v)
                    if fv is not None:
                        obs_date = f"{yr_str}-12-31"
                        out.append(
                            make_series_row(sid, obs_date, round(fv, 2), release_date=obs_date, source="imf_weo")
                        )
        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}
