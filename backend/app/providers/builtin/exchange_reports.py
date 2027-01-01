"""交易所公开报表的完整性检查与只读解码。"""

from __future__ import annotations

import zipfile
from io import BytesIO


async def report_pages(load, first: int) -> list[dict]:
    """页码、总数在一轮内必须一致。不能把漏页的明细当作完整统计。"""
    max_pages = 50
    rows = []
    expected = None
    for offset in range(max_pages):
        page, pages, total, items = await load(first + offset)
        if (
            page != first + offset or not 0 <= pages <= max_pages or not isinstance(items, list)
            or (expected is not None and expected != (pages, total))
            or (not items and total) or (not pages and total)
        ):
            raise ValueError("交易所披露页码或总数异常")
        expected = pages, total
        rows.extend(items)
        if offset + 1 >= pages:
            if len(rows) != total:
                raise ValueError("交易所披露记录数不符")
            return rows
    raise ValueError("交易所披露超出页数上限")


def xlsx_table(raw: bytes) -> list[tuple]:
    """读取交易所导出的单表，忽略宏、外链和可能标错的工作表维度。"""
    from openpyxl import load_workbook

    data = BytesIO(raw)
    with zipfile.ZipFile(data) as book:
        if sum(f.file_size for f in book.infolist()) > 32 * 1024 * 1024:
            raise ValueError("交易所报表大小异常")
    data.seek(0)
    workbook = load_workbook(data, read_only=True, data_only=True, keep_links=False)
    try:
        sheet = workbook.active
        # 官方导出文件的工作表维度可能误写成 A1。
        sheet.reset_dimensions()
        return list(sheet.values)
    finally:
        workbook.close()
