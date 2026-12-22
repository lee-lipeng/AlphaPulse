"""海外官方零付费宏观数据源适配器（优先无代理直连，失败自动回退独立海外代理）。

全部接入 2026 年经核验的官方零认证 REST/CSV/SDMX 接口：
1. FRED（圣路易斯联储，`fredgraph.csv` 免密直连，支持可选免费 API Key）：
   - 美联储流动性管道：`WALCL` / `WDTGAL` / `RRPONTSYD` / `WRBWFRBL` / `RPONTSYD` / `WLCFLPCL` / `M2SL`
   - 欧日央行总资产：`ECBASSETSW` / `JPNASSETS`
   - 美债曲线与三因子拆解：`DGS3MO` / `DGS2` / `DGS10` / `DGS30` / `DFII10` / `T10YIE` / `T5YIFR` / `THREEFYTP10` / `DFF` / `SOFR`
   - 信用利差与金融条件：`BAMLH0A0HYM2` / `BAMLC0A0CM` / `BAMLH0A3HYC` / `NFCI` / `STLFSI4` / `VIXCLS` / `DTWEXBGS`
   - 衰退与实体周期：`SAHMREALTIME` / `DRTSCILM` / `IC4WSA` / `UNRATE` / `CPIAUCSL` / `PCEPILFE`
2. NY Fed Markets Data API（免密官方 JSON）：日度 `SOFR` / `EFFR` 与 `ON RRP` 最新结果；
3. US Treasury Fiscal Data API（免密官方 JSON）：每日 `TGA` 现金余额、美债逐日总额与平均付息利率；
4. BIS Data Portal SDMX v2（免密官方 CSV）：`WS_CBPOL` 11 大主要经济体央行政策利率矩阵。
"""

from __future__ import annotations

import asyncio
import csv
import io
import math
from datetime import date, timedelta
from typing import Any

from loguru import logger

from app.core.http import global_macro_http_pool
from app.providers.macro.base import make_series_row

# (FRED_ID, 内部标准 series_id, 缩放系数 -> 规范至标准单位, 是否需按月度指数转 YoY 同比)
_FRED_SPECS: tuple[tuple[str, str, float, bool], ...] = (
    # L1 美联储与欧日央行流动性管道（统一换算为十亿美元 USD_B / 十亿欧元 / 万亿日元）
    ("WALCL", "US_FED_ASSETS", 0.001, False),          # Millions USD -> Billions USD
    ("WDTGAL", "US_TGA_BALANCE", 0.001, False),        # Millions USD -> Billions USD (周三存量)
    ("RRPONTSYD", "US_ON_RRP", 1.0, False),            # Billions USD
    ("WRBWFRBL", "US_BANK_RESERVES", 0.001, False),    # Millions USD -> Billions USD
    ("RPONTSYD", "US_SRF_USAGE", 1.0, False),          # Billions USD
    ("WLCFLPCL", "US_DISCOUNT_WINDOW", 0.001, False),  # Millions USD -> Billions USD
    ("M2SL", "US_M2", 1.0, False),                     # Billions USD
    ("ECBASSETSW", "EU_ECB_ASSETS", 0.001, False),     # Millions EUR -> Billions EUR
    ("JPNASSETS", "JP_BOJ_ASSETS", 0.0001, False),     # 100M JPY -> Trillions JPY
    # L2 美债收益率、实际利率与期限溢价
    ("DGS3MO", "US_3M", 1.0, False),
    ("DGS2", "US_2Y", 1.0, False),
    ("DGS10", "US_10Y", 1.0, False),
    ("DGS30", "US_30Y", 1.0, False),
    ("DFII10", "US_10Y_REAL_TIPS", 1.0, False),
    ("T10YIE", "US_10Y_BREAKEVEN", 1.0, False),
    ("T5YIFR", "US_5Y5Y_INFLATION", 1.0, False),
    ("THREEFYTP10", "US_10Y_TERM_PREMIUM", 1.0, False),
    ("DFF", "US_EFFR", 1.0, False),
    ("SOFR", "US_SOFR", 1.0, False),
    # L3 信用利差、金融条件、波动率与衰退雷达
    ("BAMLH0A0HYM2", "US_HY_OAS", 1.0, False),
    ("BAMLC0A0CM", "US_IG_OAS", 1.0, False),
    ("BAMLH0A3HYC", "US_CCC_OAS", 1.0, False),
    ("NFCI", "US_NFCI", 1.0, False),
    ("STLFSI4", "US_STLFSI", 1.0, False),
    ("VIXCLS", "GLOBAL_VIX", 1.0, False),
    ("DTWEXBGS", "USD_BROAD_INDEX", 1.0, False),
    ("SAHMREALTIME", "US_SAHM_RULE", 1.0, False),
    ("DRTSCILM", "US_SLOOS_CI", 1.0, False),
    ("IC4WSA", "US_INITIAL_CLAIMS_4W", 0.001, False),  # Persons -> Thousands
    ("UNRATE", "US_UNRATE", 1.0, False),
    ("CPIAUCSL", "US_CPI_YOY", 1.0, True),             # 月度指数 -> YoY %
    ("PCEPILFE", "US_CORE_PCE_YOY", 1.0, True),        # 月度指数 -> YoY %
)

_BIS_COUNTRY_TO_SERIES: dict[str, str] = {
    "US": "CB_RATE_US",
    "XM": "CB_RATE_EU",
    "CN": "CB_RATE_CN",
    "JP": "CB_RATE_JP",
    "GB": "CB_RATE_GB",
    "CH": "CB_RATE_CH",
    "AU": "CB_RATE_AU",
    "CA": "CB_RATE_CA",
    "KR": "CB_RATE_KR",
    "IN": "CB_RATE_IN",
    "BR": "CB_RATE_BR",
}


def _to_float(val: Any) -> float | None:
    if val in (None, "", ".", "-", "--", "null", "None"):
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def compute_monthly_yoy(points: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """将月度物价指数序列精准转换为同比百分比（YoY %），按 YYYY-MM 精确对齐去年同月。"""
    if len(points) < 13:
        return []
    by_ym: dict[tuple[int, int], float] = {}
    for dt_s, v in points:
        try:
            y, m = int(dt_s[:4]), int(dt_s[5:7])
            by_ym[(y, m)] = v
        except (ValueError, IndexError):
            continue
    out: list[tuple[str, float]] = []
    for dt_s, v in points:
        try:
            y, m = int(dt_s[:4]), int(dt_s[5:7])
        except (ValueError, IndexError):
            continue
        prev = by_ym.get((y - 1, m))
        if prev is not None and prev > 0:
            out.append((dt_s, round((v / prev - 1.0) * 100.0, 2)))
    return out


class OverseasOfficialMacroProvider:
    """海外官方免密宏观众数适配器（FRED / NY Fed / US Treasury / BIS）。"""

    def __init__(self, *, fred_api_key: str | None = None) -> None:
        self._fred_api_key = (fred_api_key or "").strip()

    def configure(self, *, fred_api_key: str | None = None) -> None:
        if fred_api_key is not None:
            self._fred_api_key = fred_api_key.strip()

    async def sync_all_series(
        self, *, lookback_years: int = 5
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """并发同步 FRED + NY Fed + US Treasury(财政+实/名义曲线) + CBOE VIX + ECB + BIS，返回 `(rows, health)`。"""
        start_d = (date.today() - timedelta(days=365 * max(2, lookback_years) + 400)).isoformat()

        fred_task = self._fetch_fred_batch(start_date=start_d)
        nyfed_task = self._fetch_nyfed_daily()
        treasury_task = self._fetch_us_treasury_fiscal(start_date=(date.today() - timedelta(days=540)).isoformat())
        ust_yc_task = self._fetch_us_treasury_yield_curves()
        cboe_vix_task = self._fetch_cboe_vix(lookback_years=lookback_years)
        ecb_task = self._fetch_ecb_sdmx()
        bis_task = self._fetch_bis_policy_rates(start_period=f"{date.today().year - 5}-01")
        bis_p2_task = self._fetch_bis_phase2_flows()

        results = await asyncio.gather(
            fred_task,
            nyfed_task,
            treasury_task,
            ust_yc_task,
            cboe_vix_task,
            ecb_task,
            bis_task,
            bis_p2_task,
            return_exceptions=True,
        )
        names = (
            "fred",
            "nyfed",
            "us_treasury",
            "us_treasury_yc",
            "cboe_vix",
            "ecb_sdmx",
            "bis_cbpol",
            "bis_phase2",
        )

        all_rows: list[dict[str, Any]] = []
        health: dict[str, Any] = {}
        # 先写入免代理直连官方源（NY Fed / Treasury / CBOE / ECB / BIS），最后写入 FRED，
        # 确保无代理环境由直连官方源完整提供，配置代理后 FRED 精准数据可平滑升级覆盖
        ordered_pairs = list(zip(names, results, strict=False))
        fred_rows_buf: list[dict[str, Any]] = []
        for name, res in ordered_pairs:
            if isinstance(res, Exception):
                logger.debug(f"海外官方宏观源 [{name}] 暂不可达（将保留本地缓存/国内镜像）: {res}")
                health[name] = {"ok": False, "rows": 0, "transport": "unavailable", "error": str(res)[:120]}
            else:
                rows, meta = res
                if name == "fred":
                    fred_rows_buf = rows
                else:
                    all_rows.extend(rows)
                health[name] = meta
        all_rows.extend(fred_rows_buf)
        return all_rows, health

    async def _fetch_fred_one(
        self,
        fred_id: str,
        series_id: str,
        scale: float,
        as_yoy: bool,
        start_date: str,
    ) -> tuple[list[dict[str, Any]], str]:
        """拉取单条 FRED 序列（优先免密 `fredgraph.csv`，若已配置免费 Key 且 CSV 失败则回退官方 JSON API）。"""
        points: list[tuple[str, float]] = []
        transport = "direct"

        csv_url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={fred_id}&cosd={start_date}"
        try:
            resp, transport = await global_macro_http_pool.get(csv_url, timeout_sec=11.0)
            reader = csv.reader(io.StringIO(resp.text))
            header = next(reader, None)
            if header and len(header) >= 2:
                for row in reader:
                    if len(row) < 2:
                        continue
                    dt_s = row[0].strip()
                    val = _to_float(row[1].strip())
                    if len(dt_s) >= 10 and val is not None:
                        points.append((dt_s[:10], val * scale))
        except Exception:  # noqa: BLE001
            if not self._fred_api_key:
                raise
            # 可选免费 API Key JSON 通道回退
            resp, transport = await global_macro_http_pool.get(
                "https://api.stlouisfed.org/fred/series/observations",
                params={
                    "series_id": fred_id,
                    "api_key": self._fred_api_key,
                    "file_type": "json",
                    "observation_start": start_date,
                },
                timeout_sec=11.0,
            )
            obs_list = (resp.json() or {}).get("observations") or []
            for item in obs_list:
                dt_s = str(item.get("date") or "").strip()
                val = _to_float(item.get("value"))
                if len(dt_s) >= 10 and val is not None:
                    points.append((dt_s[:10], val * scale))

        if as_yoy:
            points = compute_monthly_yoy(points)

        out = [
            make_series_row(series_id, dt_s, round(v, 4), release_date=dt_s, source="fred")
            for dt_s, v in points
        ]
        return out, transport

    async def _fetch_fred_batch(self, *, start_date: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """受控并发拉取 FRED 核心华尔街序列（带早期快速失败探针，断网时不浪费 30 次等待）。"""
        # 1. 先用单条探针 WALCL 验证 FRED 连通性，若无代理且被阻断则立即快速降级
        probe_spec = _FRED_SPECS[0]
        try:
            probe_rows, transport = await self._fetch_fred_one(
                probe_spec[0], probe_spec[1], probe_spec[2], probe_spec[3], start_date
            )
        except Exception as exc:  # noqa: BLE001
            import re

            safe_err = re.sub(r"(api_key=)[^&\s'\"]+", r"\1***", str(exc), flags=re.IGNORECASE)
            safe_err = re.sub(r"(://)[^/@\s]+@", r"\1***:***@", safe_err)
            return [], {
                "ok": False,
                "rows": 0,
                "series_ok": 0,
                "series_total": len(_FRED_SPECS),
                "transport": "blocked_or_offline",
                "error": f"FRED 直连暂不可达（可在网络设置配置独立海外代理）: {safe_err[:80]}",
            }

        sem = asyncio.Semaphore(6)

        async def _worker(spec: tuple[str, str, float, bool]) -> list[dict[str, Any]]:
            async with sem:
                try:
                    rows, _ = await self._fetch_fred_one(spec[0], spec[1], spec[2], spec[3], start_date)
                    return rows
                except Exception:  # noqa: BLE001
                    return []

        rest_batches = await asyncio.gather(*[_worker(s) for s in _FRED_SPECS[1:]])
        all_rows = list(probe_rows)
        ok_cnt = 1 if probe_rows else 0
        for b in rest_batches:
            if b:
                ok_cnt += 1
                all_rows.extend(b)
        return all_rows, {
            "ok": ok_cnt > 0,
            "rows": len(all_rows),
            "series_ok": ok_cnt,
            "series_total": len(_FRED_SPECS),
            "transport": transport,
        }

    async def _fetch_nyfed_daily(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连纽约联储 Markets Data API（免密 JSON）获取最新 SOFR / EFFR 与近 30 次 ON RRP。"""
        out: list[dict[str, Any]] = []
        transport = "direct"

        resp_rates, transport = await global_macro_http_pool.get(
            "https://markets.newyorkfed.org/api/rates/all/latest.json",
            timeout_sec=10.0,
        )
        for item in (resp_rates.json() or {}).get("refRates") or []:
            rtype = str(item.get("type") or "").upper()
            dt_s = str(item.get("effectiveDate") or "")[:10]
            val = _to_float(item.get("percentRate"))
            if not dt_s or val is None:
                continue
            if rtype == "SOFR":
                out.append(make_series_row("US_SOFR", dt_s, val, release_date=dt_s, source="nyfed"))
            elif rtype == "EFFR":
                out.append(make_series_row("US_EFFR", dt_s, val, release_date=dt_s, source="nyfed"))

        try:
            resp_rrp, _ = await global_macro_http_pool.get(
                "https://markets.newyorkfed.org/api/rp/reverserepo/all/results/last/30.json",
                timeout_sec=10.0,
            )
            ops = ((resp_rrp.json() or {}).get("repo") or {}).get("operations") or []
            for op in ops:
                if str(op.get("operationType") or "").lower() != "reverse repo":
                    continue
                if "overnight" not in str(op.get("term") or "").lower():
                    continue
                dt_s = str(op.get("operationDate") or "")[:10]
                amt = _to_float(op.get("totalAmtAccepted"))
                if dt_s and amt is not None:
                    # NY Fed 返回原始美元金额，统一换算至 USD Billions（若已为十亿美元级则保持）
                    amt_b = amt / 1e9 if amt > 1e6 else amt
                    out.append(make_series_row("US_ON_RRP", dt_s, round(amt_b, 3), release_date=dt_s, source="nyfed"))
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取 NY Fed RRP 跳过: {exc}")

        # 3. 纽约联储 SOMA 证券投资组合周度总持仓（100% 免密且大陆直连可用，作无 FRED 时联储总资产官方代理）
        try:
            resp_soma, _ = await global_macro_http_pool.get(
                "https://markets.newyorkfed.org/api/soma/summary.json",
                timeout_sec=12.0,
            )
            soma_json = resp_soma.json() or {}
            summary_list = (
                (soma_json.get("soma") or {}).get("summary")
                if isinstance(soma_json, dict)
                else soma_json
            ) or []
            cutoff = (date.today() - timedelta(days=365 * 4)).isoformat()
            for row in summary_list:
                if not isinstance(row, dict):
                    continue
                dt_s = str(row.get("asOfDate") or "")[:10]
                tot = _to_float(row.get("total"))
                if dt_s >= cutoff and tot is not None and tot > 1e11:
                    out.append(
                        make_series_row(
                            "US_FED_ASSETS",
                            dt_s,
                            round(tot / 1e9, 2),
                            release_date=dt_s,
                            source="nyfed_soma",
                        )
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取 NY Fed SOMA 持仓汇总跳过: {exc}")

        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    async def _fetch_us_treasury_fiscal(self, *, start_date: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连美国财政部 Fiscal Data API（免密 JSON）获取每日 TGA 现金余额、公共债务与平均发债利率。"""
        base = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
        out: list[dict[str, Any]] = []
        transport = "direct"

        # 1. Daily Treasury Statement TGA Closing Balance (单位：$1,000,000 -> 除以 1000 得 USD_B)
        resp_tga, transport = await global_macro_http_pool.get(
            f"{base}/v1/accounting/dts/operating_cash_balance",
            params={
                "fields": "record_date,account_type,open_today_bal,close_today_bal",
                "filter": f"record_date:gte:{start_date},account_type:eq:Treasury General Account (TGA) Closing Balance",
                "sort": "-record_date",
                "page[size]": "400",
            },
            timeout_sec=11.0,
        )
        for r in (resp_tga.json() or {}).get("data") or []:
            dt_s = str(r.get("record_date") or "")[:10]
            # 注意 DTS 中 "TGA Closing Balance" 行的数值落在 open_today_bal 字段（百万美元）
            val_m = _to_float(r.get("close_today_bal")) or _to_float(r.get("open_today_bal"))
            if dt_s and val_m is not None and val_m > 0:
                out.append(
                    make_series_row("US_TGA_BALANCE", dt_s, round(val_m / 1000.0, 3), release_date=dt_s, source="us_treasury")
                )

        # 2. Debt to the Penny (USD -> Trillions USD)
        try:
            resp_debt, _ = await global_macro_http_pool.get(
                f"{base}/v2/accounting/od/debt_to_penny",
                params={
                    "fields": "record_date,tot_pub_debt_out_amt",
                    "filter": f"record_date:gte:{start_date}",
                    "sort": "-record_date",
                    "page[size]": "120",
                },
                timeout_sec=10.0,
            )
            for r in (resp_debt.json() or {}).get("data") or []:
                dt_s = str(r.get("record_date") or "")[:10]
                amt = _to_float(r.get("tot_pub_debt_out_amt"))
                if dt_s and amt is not None and amt > 1e12:
                    out.append(
                        make_series_row("US_DEBT_TOTAL", dt_s, round(amt / 1e12, 4), release_date=dt_s, source="us_treasury")
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取美债逐日总额跳过: {exc}")

        # 3. Average Interest Rates on U.S. Treasury Securities (Total Interest-bearing Debt)
        try:
            resp_rate, _ = await global_macro_http_pool.get(
                f"{base}/v2/accounting/od/avg_interest_rates",
                params={
                    "fields": "record_date,security_desc,avg_interest_rate_amt",
                    "filter": "security_desc:eq:Total Interest-bearing Debt",
                    "sort": "-record_date",
                    "page[size]": "60",
                },
                timeout_sec=10.0,
            )
            for r in (resp_rate.json() or {}).get("data") or []:
                dt_s = str(r.get("record_date") or "")[:10]
                rate = _to_float(r.get("avg_interest_rate_amt"))
                if dt_s and rate is not None:
                    out.append(
                        make_series_row("US_DEBT_AVG_RATE", dt_s, round(rate, 3), release_date=dt_s, source="us_treasury")
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"拉取美债平均付息利率跳过: {exc}")

        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    async def _fetch_bis_policy_rates(self, *, start_period: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连 BIS SDMX REST v2 `WS_CBPOL` 一次批量获取全球 11 大主要经济体央行政策利率。"""
        codes = "+".join(_BIS_COUNTRY_TO_SERIES.keys())
        url = f"https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/M.{codes}"
        resp, transport = await global_macro_http_pool.get(
            url,
            params={"format": "csv", "startPeriod": start_period},
            timeout_sec=12.0,
        )
        reader = csv.DictReader(io.StringIO(resp.text))
        out: list[dict[str, Any]] = []
        for row in reader:
            area = str(row.get("REF_AREA") or "").strip().upper()
            sid = _BIS_COUNTRY_TO_SERIES.get(area)
            period = str(row.get("TIME_PERIOD") or "").strip()
            val = _to_float(row.get("OBS_VALUE"))
            if not sid or not period or val is None:
                continue
            obs_date = f"{period[:7]}-01" if len(period) == 7 else period[:10]
            out.append(make_series_row(sid, obs_date, round(val, 4), release_date=obs_date, source="bis_sdmx"))
        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    @staticmethod
    def _parse_us_mmddyyyy(raw: str) -> str | None:
        parts = raw.strip().split("/")
        if len(parts) != 3:
            return None
        try:
            m, d, y = int(parts[0]), int(parts[1]), int(parts[2])
            return f"{y:04d}-{m:02d}-{d:02d}"
        except ValueError:
            return None

    async def _fetch_us_treasury_yield_curves(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连美国财政部官方每日名义/实际(TIPS)收益率曲线 CSV（100% 免代理直连）。

        解锁完整短端 1M/2M/3M/4M/6M/1Y/2Y（用于无代理自举 FedWatch）及
        10Y TIPS 实际利率、10Y 盈亏平衡通胀预期与 5Y5Y 远期通胀。
        """
        cur_yr = date.today().year
        years = (cur_yr - 1, cur_yr)
        nom_by_date: dict[str, dict[str, float]] = {}
        real_by_date: dict[str, dict[str, float]] = {}
        transport = "direct"

        nom_cols = {
            "1 Mo": "US_1M",
            "2 Mo": "US_2M",
            "3 Mo": "US_3M",
            "4 Mo": "US_4M",
            "6 Mo": "US_6M",
            "1 Yr": "US_1Y",
            "2 Yr": "US_2Y",
            "5 Yr": "US_5Y",
            "10 Yr": "US_10Y",
            "30 Yr": "US_30Y",
        }

        async def _pull_one(curve_type: str, yr: int) -> None:
            nonlocal transport
            url = (
                f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                f"daily-treasury-rates.csv/{yr}/all"
            )
            try:
                resp, tr = await global_macro_http_pool.get(
                    url,
                    params={"type": curve_type, "field_tdr_date_value": str(yr), "_format": "csv"},
                    timeout_sec=14.0,
                )
                transport = tr
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"美国财政部 {curve_type} {yr} 拉取跳过: {exc}")
                return
            for row in csv.DictReader(io.StringIO(resp.text)):
                dt_iso = self._parse_us_mmddyyyy(str(row.get("Date") or ""))
                if not dt_iso:
                    continue
                if curve_type == "daily_treasury_yield_curve":
                    bucket = nom_by_date.setdefault(dt_iso, {})
                    for col, sid in nom_cols.items():
                        fv = _to_float(row.get(col))
                        if fv is not None:
                            bucket[sid] = fv
                else:
                    bucket = real_by_date.setdefault(dt_iso, {})
                    r5 = _to_float(row.get("5 YR"))
                    r10 = _to_float(row.get("10 YR"))
                    if r5 is not None:
                        bucket["R5"] = r5
                    if r10 is not None:
                        bucket["R10"] = r10

        await asyncio.gather(
            *(_pull_one(ct, yr) for ct in ("daily_treasury_yield_curve", "daily_treasury_real_yield_curve") for yr in years)
        )

        out: list[dict[str, Any]] = []
        for dt_iso, vals in nom_by_date.items():
            for sid, fv in vals.items():
                out.append(make_series_row(sid, dt_iso, round(fv, 3), release_date=dt_iso, source="us_treasury_yc"))
        for dt_iso, rvals in real_by_date.items():
            r10 = rvals.get("R10")
            r5 = rvals.get("R5")
            if r10 is not None:
                out.append(make_series_row("US_10Y_REAL_TIPS", dt_iso, round(r10, 3), release_date=dt_iso, source="us_treasury_yc"))
                n10 = (nom_by_date.get(dt_iso) or {}).get("US_10Y")
                if n10 is not None:
                    be10 = round(n10 - r10, 3)
                    out.append(make_series_row("US_10Y_BREAKEVEN", dt_iso, be10, release_date=dt_iso, source="us_treasury_yc"))
                    n5 = (nom_by_date.get(dt_iso) or {}).get("US_5Y")
                    if n5 is not None and r5 is not None:
                        be5 = n5 - r5
                        fwd_5y5y = round(2.0 * be10 - be5, 3)
                        out.append(make_series_row("US_5Y5Y_INFLATION", dt_iso, fwd_5y5y, release_date=dt_iso, source="us_treasury_yc"))

        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    async def _fetch_cboe_vix(self, *, lookback_years: int = 5) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连 CBOE 官方 VIX 历史日线 CSV（100% 免代理直连，覆盖 1990 至今）。"""
        resp, transport = await global_macro_http_pool.get(
            "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
            timeout_sec=14.0,
        )
        cutoff = (date.today() - timedelta(days=365 * max(2, lookback_years))).isoformat()
        out: list[dict[str, Any]] = []
        for row in csv.DictReader(io.StringIO(resp.text)):
            dt_iso = self._parse_us_mmddyyyy(str(row.get("DATE") or ""))
            v = _to_float(row.get("CLOSE"))
            if dt_iso and dt_iso >= cutoff and v is not None and v > 0:
                out.append(make_series_row("GLOBAL_VIX", dt_iso, round(v, 2), release_date=dt_iso, source="cboe_vix"))
        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    async def _fetch_ecb_sdmx(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连欧洲央行 ECB Data Portal SDMX API 获取周度资产负债表、欧元区 10Y 收益率与 HICP 通胀。"""
        cur_yr = date.today().year
        out: list[dict[str, Any]] = []
        transport = "direct"

        async def _pull_assets() -> None:
            nonlocal transport
            resp, tr = await global_macro_http_pool.get(
                "https://data-api.ecb.europa.eu/service/data/ILM/W.U2.C.T000000.Z5.Z01",
                params={"format": "csvdata", "lastNObservations": "160"},
                timeout_sec=12.0,
            )
            transport = tr
            for row in csv.DictReader(io.StringIO(resp.text)):
                tp = str(row.get("TIME_PERIOD") or "").strip()
                val = _to_float(row.get("OBS_VALUE"))
                if not tp or val is None or "-W" not in tp:
                    continue
                try:
                    yr_s, wk_s = tp.split("-W", 1)
                    obs_d = date.fromisocalendar(int(yr_s), int(wk_s), 5).isoformat()
                except ValueError:
                    continue
                # EUR Millions -> EUR Billions
                out.append(make_series_row("EU_ECB_ASSETS", obs_d, round(val / 1000.0, 2), release_date=obs_d, source="ecb_sdmx"))

        async def _pull_yc10y() -> None:
            resp, _ = await global_macro_http_pool.get(
                "https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y",
                params={"format": "csvdata", "startPeriod": f"{cur_yr - 2}-01"},
                timeout_sec=12.0,
            )
            for row in csv.DictReader(io.StringIO(resp.text)):
                tp = str(row.get("TIME_PERIOD") or "").strip()[:10]
                val = _to_float(row.get("OBS_VALUE"))
                if len(tp) == 10 and val is not None:
                    out.append(make_series_row("EU_10Y", tp, round(val, 3), release_date=tp, source="ecb_sdmx"))

        async def _pull_hicp() -> None:
            resp, _ = await global_macro_http_pool.get(
                "https://data-api.ecb.europa.eu/service/data/ICP/M.U2.N.000000.4.ANR",
                params={"format": "csvdata", "startPeriod": f"{cur_yr - 4}-01"},
                timeout_sec=12.0,
            )
            for row in csv.DictReader(io.StringIO(resp.text)):
                tp = str(row.get("TIME_PERIOD") or "").strip()
                val = _to_float(row.get("OBS_VALUE"))
                if len(tp) >= 7 and val is not None:
                    obs_d = f"{tp[:7]}-01"
                    out.append(make_series_row("EU_HICP_YOY", obs_d, round(val, 2), release_date=obs_d, source="ecb_sdmx"))

        await asyncio.gather(_pull_assets(), _pull_yc10y(), _pull_hicp(), return_exceptions=True)
        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}

    @staticmethod
    def _quarter_to_date(tp: str) -> str | None:
        if "-Q" not in tp:
            return None
        try:
            yr, q = tp.split("-Q", 1)
            q_end = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}.get(q.strip())
            return f"{int(yr):04d}-{q_end}" if q_end else None
        except ValueError:
            return None

    async def _fetch_bis_phase2_flows(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """直连 BIS SDMX v2 扩展数据集：WS_CBTA(G5央行资产) / WS_GLI(离岸美元信贷) / WS_CREDIT_GAP / WS_DSR / WS_EER。"""
        cur_yr = date.today().year
        out: list[dict[str, Any]] = []
        transport = "direct"

        async def _pull_cbta() -> None:
            nonlocal transport
            resp, tr = await global_macro_http_pool.get(
                "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBTA/1.0/M.US+XM+JP+CN+GB..",
                params={"format": "csv", "startPeriod": f"{cur_yr - 4}-01"},
                timeout_sec=16.0,
            )
            transport = tr
            for row in csv.DictReader(io.StringIO(resp.text)):
                area = str(row.get("REF_AREA") or "").strip().upper()
                um = str(row.get("UNIT_MEASURE") or "").strip().upper()
                cur = str(row.get("CURRENCY") or "").strip().upper()
                tp = str(row.get("TIME_PERIOD") or "").strip()
                val = _to_float(row.get("OBS_VALUE"))
                if len(tp) < 7 or val is None:
                    continue
                obs_d = f"{tp[:7]}-01"
                if area == "JP" and um == "XDC" and cur == "JPY":
                    # Billions JPY -> Trillions JPY
                    out.append(make_series_row("JP_BOJ_ASSETS", obs_d, round(val / 1000.0, 2), release_date=obs_d, source="bis_cbta"))
                elif area == "XM" and um == "XDC" and cur == "EUR":
                    # Billions EUR（作为 ECB ILM 周频资产的月频双源兜底）
                    out.append(make_series_row("EU_ECB_ASSETS", obs_d, round(val, 2), release_date=obs_d, source="bis_cbta"))
                elif area == "CN" and um == "USD":
                    out.append(make_series_row("CN_PBOC_ASSETS", obs_d, round(val, 2), release_date=obs_d, source="bis_cbta"))
                elif area == "GB" and um == "USD":
                    out.append(make_series_row("GB_BOE_ASSETS", obs_d, round(val, 2), release_date=obs_d, source="bis_cbta"))

        async def _pull_gli() -> None:
            resp, _ = await global_macro_http_pool.get(
                "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_GLI/1.0/Q.USD.3P.N.A.I.B.USD",
                params={"format": "csv", "startPeriod": f"{cur_yr - 5}-01"},
                timeout_sec=12.0,
            )
            for row in csv.DictReader(io.StringIO(resp.text)):
                obs_d = self._quarter_to_date(str(row.get("TIME_PERIOD") or "").strip())
                val = _to_float(row.get("OBS_VALUE"))
                if obs_d and val is not None:
                    # UNIT_MULT=6 (USD Millions) -> USD Billions
                    out.append(make_series_row("BIS_GLI_USD_NONUS", obs_d, round(val / 1000.0, 1), release_date=obs_d, source="bis_gli"))

        async def _pull_cgap() -> None:
            resp, _ = await global_macro_http_pool.get(
                "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CREDIT_GAP/1.0/Q.US+CN+JP+DE+GB.P.A.C",
                params={"format": "csv", "startPeriod": f"{cur_yr - 5}-01"},
                timeout_sec=12.0,
            )
            for row in csv.DictReader(io.StringIO(resp.text)):
                cty = str(row.get("BORROWERS_CTY") or "").strip().upper()
                obs_d = self._quarter_to_date(str(row.get("TIME_PERIOD") or "").strip())
                val = _to_float(row.get("OBS_VALUE"))
                if cty in ("US", "CN", "JP", "DE", "GB") and obs_d and val is not None:
                    out.append(make_series_row(f"BIS_CGAP_{cty}", obs_d, round(val, 2), release_date=obs_d, source="bis_cgap"))

        async def _pull_dsr() -> None:
            resp, _ = await global_macro_http_pool.get(
                "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_DSR/1.0/Q.US+CN+JP+DE+GB.P",
                params={"format": "csv", "startPeriod": f"{cur_yr - 5}-01"},
                timeout_sec=12.0,
            )
            for row in csv.DictReader(io.StringIO(resp.text)):
                cty = str(row.get("BORROWERS_CTY") or "").strip().upper()
                obs_d = self._quarter_to_date(str(row.get("TIME_PERIOD") or "").strip())
                val = _to_float(row.get("OBS_VALUE"))
                if cty in ("US", "CN", "JP", "DE", "GB") and obs_d and val is not None:
                    out.append(make_series_row(f"BIS_DSR_{cty}", obs_d, round(val, 2), release_date=obs_d, source="bis_dsr"))

        async def _pull_eer() -> None:
            start_d = (date.today() - timedelta(days=400)).isoformat()
            resp, _ = await global_macro_http_pool.get(
                "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_EER/1.0/D.N.B.US+CN+JP+XM",
                params={"format": "csv", "startPeriod": start_d},
                timeout_sec=14.0,
            )
            # 拆出 US_EER_BROAD 独立存储 BIS 有效汇率（2020=100），避免与 FRED DTWEXBGS（2006=100）混写同一序列造成基期阶跃
            eer_map = {"US": "US_EER_BROAD", "CN": "CN_EER_BROAD", "JP": "JP_EER_BROAD", "XM": "EU_EER_BROAD"}
            for row in csv.DictReader(io.StringIO(resp.text)):
                area = str(row.get("REF_AREA") or "").strip().upper()
                sid = eer_map.get(area)
                tp = str(row.get("TIME_PERIOD") or "").strip()[:10]
                val = _to_float(row.get("OBS_VALUE"))
                if sid and len(tp) == 10 and val is not None:
                    out.append(make_series_row(sid, tp, round(val, 3), release_date=tp, source="bis_eer"))

        await asyncio.gather(_pull_cbta(), _pull_gli(), _pull_cgap(), _pull_dsr(), _pull_eer(), return_exceptions=True)
        return out, {"ok": len(out) > 0, "rows": len(out), "transport": transport}
