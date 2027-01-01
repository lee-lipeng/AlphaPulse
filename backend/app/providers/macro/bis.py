"""BIS 定向查询与同源批量文件共用序列、单位和日期校验。"""

from __future__ import annotations

import asyncio
import csv
import io
import math
import zipfile
from dataclasses import dataclass
from datetime import date
from typing import Any

from loguru import logger

from app import __version__
from app.core.http import global_macro_http_pool
from app.providers.macro.base import make_series_row

_AREAS = ("US", "CN", "JP", "DE", "GB")


@dataclass(frozen=True)
class BisDataset:
    flow: str
    dimensions: str
    series: dict[str, str]
    decimals: int
    unit_mult: int | None = None

    @property
    def selector(self) -> str:
        """根据完整维度生成 SDMX 查询，返回结果还需与具体组合逐一核对。"""
        keys = [code.split(":") for code in self.series]
        return ".".join("+".join(sorted(set(group))) for group in zip(*keys, strict=True))


POLICY = BisDataset(
    "CBPOL", "FREQ REF_AREA",
    {f"M:{area}": f"CB_RATE_{'EU' if area == 'XM' else area}"
     for area in ("US", "XM", "CN", "JP", "GB", "CH", "AU", "CA", "KR", "IN", "BR")},
    4,
)
ASSETS = BisDataset(
    "CBTA", "FREQ REF_AREA COMP_METHOD UNIT_MEASURE CURRENCY TRANSFORMATION",
    {
        "M:JP:B:XDC:JPY:N": "JP_BOJ_ASSETS",
        "M:XM:B:XDC:EUR:N": "EU_ECB_ASSETS",
        "M:CN:B:USD:_Z:N": "CN_PBOC_ASSETS",
        "M:GB:B:USD:_Z:N": "GB_BOE_ASSETS",
    },
    2, 9,
)
CREDIT = BisDataset(
    "GLI", "FREQ CURR_DENOM BORROWERS_CTY BORROWERS_SECTOR LENDERS_SECTOR L_POS_TYPE L_INSTR UNIT_MEASURE",
    {"Q:USD:3P:N:A:I:B:USD": "BIS_GLI_USD_NONUS"}, 1, 6,
)
GAP = BisDataset(
    "CREDIT_GAP", "FREQ BORROWERS_CTY TC_BORROWERS TC_LENDERS CG_DTYPE",
    {f"Q:{area}:P:A:C": f"BIS_CGAP_{area}" for area in _AREAS}, 2,
)
DEBT = BisDataset(
    "DSR", "FREQ BORROWERS_CTY DSR_BORROWERS",
    {f"Q:{area}:P": f"BIS_DSR_{area}" for area in _AREAS}, 2,
)
EXCHANGE = BisDataset(
    "EER", "FREQ EER_TYPE EER_BASKET REF_AREA",
    {f"D:N:B:{area}": f"{'EU' if area == 'XM' else area}_EER_BROAD" for area in ("US", "CN", "JP", "XM")},
    3,
)


def _observation_date(frequency: str, period: str) -> str | None:
    try:
        if frequency == "Q":
            year, quarter = period.split("-Q")
            end = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}[quarter]
            period = f"{year}-{end}"
        elif frequency == "M" and len(period) == 7:
            period += "-01"
        if len(period) != 10:
            return None
        return date.fromisoformat(period).isoformat()
    except (ValueError, KeyError):
        return None


def _bulk_values(payload: bytes, dataset: BisDataset):
    """只在内存中流式读取指定 CSV，避免解压非数据文件或把整张宽表载入内存。"""
    if len(payload) > 16 * 1024 * 1024:
        raise ValueError("BIS 压缩文件超过限制")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        info = archive.getinfo(f"WS_{dataset.flow}_csv_col.csv")
        if info.file_size > 48 * 1024 * 1024:
            raise ValueError("BIS CSV 超过限制")
        with archive.open(info) as stream, io.TextIOWrapper(stream, encoding="utf-8-sig") as text:
            rows = csv.reader(text)
            header = next(rows, [])
            series_index = header.index("Series")
            dimension_indices = [header.index(key) for key in dataset.dimensions.split()]
            unit_index = header.index("UNIT_MULT") if dataset.unit_mult is not None else None
            for row in rows:
                if len(row) <= series_index or row[series_index] not in dataset.series:
                    continue
                code = row[series_index]
                if code != ":".join(row[i].strip() for i in dimension_indices):
                    raise ValueError("BIS 序列维度与编码不一致")
                if unit_index is not None and row[unit_index] != str(dataset.unit_mult):
                    raise ValueError("BIS 单位数量级变化")
                for i in range(series_index + 1, min(len(row), len(header))):
                    if row[i]:
                        yield code, header[i], row[i]


def _sdmx_values(payload: bytes, dataset: BisDataset):
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))):
        code = ":".join(row[key].strip() for key in dataset.dimensions.split())
        if code not in dataset.series:
            continue
        if dataset.unit_mult is not None and row.get("UNIT_MULT") != str(dataset.unit_mult):
            raise ValueError("BIS 单位数量级无法确认")
        yield code, row["TIME_PERIOD"], row["OBS_VALUE"]


def parse_bis(dataset: BisDataset, payload: bytes, start: str, *, bulk: bool) -> list[dict[str, Any]]:
    """不同通道的相同观测应映射到相同的业务序列、日期和单位。"""
    values = _bulk_values(payload, dataset) if bulk else _sdmx_values(payload, dataset)
    out = {}
    today = date.today().isoformat()
    for code, period, raw in values:
        if not raw or raw.strip() in {"", ".", "-", "NA"}:
            continue
        obs = _observation_date(code[0], period.strip())
        if not obs or obs < start or obs > today:
            continue
        sid = dataset.series[code]
        value = float(raw)
        if not math.isfinite(value):
            continue
        # 日央行由十亿日元转万亿日元，离岸美元信贷由百万美元转十亿美元。
        if sid in {"JP_BOJ_ASSETS", "BIS_GLI_USD_NONUS"}:
            value /= 1000.0
        value = round(value, dataset.decimals)
        if (sid, obs) in out and out[sid, obs]["value"] != value:
            raise ValueError("BIS 同序列同日出现冲突观测")
        out[sid, obs] = make_series_row(
            sid, obs, value, source="bis_bulk" if bulk else "bis_sdmx"
        )
    return list(out.values())


async def fetch_bis(dataset: BisDataset, start: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    flow = f"WS_{dataset.flow}"
    urls = (
        f"https://stats.bis.org/api/v2/data/dataflow/BIS/{flow}/1.0/{dataset.selector}",
        f"https://data.bis.org/static/bulk/{flow}_csv_col.zip",
    )
    rows = []
    missing = set(dataset.series.values())
    meta = {"transport": "unavailable"}
    for bulk, url in zip((False, True), urls, strict=True):
        try:
            async with asyncio.timeout(180 if bulk else 20):
                resp, transport = await global_macro_http_pool.get(
                    url,
                    params=None if bulk else {"format": "csv", "startPeriod": start},
                    headers={"User-Agent": f"AlphaPulse/{__version__}", "Accept-Language": "en-US,en;q=0.9"},
                    timeout_sec=35 if bulk else 12,
                )
                data = await asyncio.to_thread(parse_bis, dataset, resp.content, start, bulk=bulk)
            # 每条序列只用一个来源，避免混入两个版本的观测。
            extra = [r for r in data if r["series_id"] in missing]
            if extra:
                rows.extend(extra)
                missing.difference_update(r["series_id"] for r in extra)
                meta = {"transport": transport, "bulk": bulk}
            if not missing:
                break
        except Exception as exc:  # noqa: BLE001
            logger.debug("BIS {} {} 未返回有效序列 ({})", flow, "批量" if bulk else "SDMX", type(exc).__name__)
    return rows, {**meta, "ok": not missing, "rows": len(rows), "missing_series": sorted(missing)}
