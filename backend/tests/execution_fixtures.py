"""Explicit raw counterparts for tests that construct synthetic, action-free prices."""

from contextlib import asynccontextmanager

import httpx

from app.engines.execution_prices import ExecutionBar
from app.main import create_app
from app.operations.jobs import Worker


@asynccontextmanager
async def job_client(container, monkeypatch):
    """通过正式 HTTP 接口提交任务并执行一次工作循环，验证回执及实际结果。"""
    monkeypatch.setattr("app.container._container", container)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test",
        headers={"Origin": "http://test", "X-AP-Session": "a" * 48},
    ) as client:
        async def submit(path, **kwargs):
            response = await client.post(path, **kwargs)
            assert response.status_code == 202, response.text
            assert await Worker(container).step()
            receipt = await client.get("/api/v1/jobs/" + response.json()["job_id"])
            assert receipt.status_code == 200, receipt.text
            assert receipt.json()["status"] == "succeeded", receipt.text
            return receipt.json()["result"]

        yield client, submit


def seed_synthetic_raw(lake, rows):
    last = {}
    raw = []
    for r in sorted(rows, key=lambda r: (r["symbol"], r["trade_date"])):
        s = r["symbol"]
        raw.append({**r, "reference": last.get(s, r["open"]), "suspended": False})
        last[s] = r["close"]
    lake.upsert_execution_bars(raw, source="synthetic-action-free-fixture")


def synthetic_execution(days, ops, his, los, cls):
    return {
        str(d): ExecutionBar(op, hi, lo, cl, cls[max(0, i - 1)], False)
        for i, (d, op, hi, lo, cl) in enumerate(zip(days, ops, his, los, cls, strict=True))
    }
