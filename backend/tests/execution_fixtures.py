"""Explicit raw counterparts for tests that construct synthetic, action-free prices."""

from app.engines.execution_prices import ExecutionBar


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
