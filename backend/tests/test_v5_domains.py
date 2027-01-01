"""用隔离行情验证信号时间、按日留出与运行时取消。"""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.macro_ic import GlobalMacroICService
from app.ai.runtime import AgentRuntime, run_analyst
from app.core.calendar import CN_TZ, trading_calendar
from app.core.config_center import runtime_config_center
from app.core.policy_registry import PolicyRegistry
from app.engines.evolution.analyst import EvolutionAnalystAgent, neighbors
from app.engines.evolution.domain_replay import DOMAINS, evaluate
from app.engines.evolution.ledger import DecisionLedger
from app.engines.evolution.replay_evaluator import IntradayReplayEvaluator
from app.storage.lake import MarketDataLake


@pytest.mark.asyncio
async def test_paired_observations(tmp_path):
    lake = MarketDataLake(tmp_path / "test.duckdb", tmp_path / "parquet")
    lake.initialize()
    ledger = DecisionLedger(lake)
    registry = PolicyRegistry(None, ledger=ledger)
    replay = IntradayReplayEvaluator(lake=lake, db=None, policy_registry=registry)
    domain = "news.catalyst_scoring"
    end = trading_calendar.latest_completed_trading_day()
    dates = [trading_calendar.add_trading_days(end, n) for n in range(-20, 1)]
    try:
        with lake.write_connection() as conn:
            conn.executemany(
                "INSERT INTO daily_bars(symbol, trade_date, open,high,low,close,volume) VALUES (?, ?,100,103,99,102,10)",
                [("A", d) for d in dates],
            )
        observations = [
            (
                day,
                domain,
                "ALL",
                "A",
                "k",
                json.dumps({"score": 0.21}),
                datetime.combine(day, datetime.min.time(), CN_TZ),
                *[trading_calendar.add_trading_days(day, n) for n in (1, 3, 5, 10)],
            )
            for day in dates
        ]
        ledger._insert(observations)
        ledger._insert(observations)
        rows = await ledger.load(domain, "ALL", 30)
        assert len(rows) == 20 and rows[0]["t10"] == pytest.approx(2)
        assert rows[-1]["t3"] is None
        assert not await ledger.load(domain, "ALL", 30, end.isoformat())
        result = await replay.simulate_policy_patch(
            domain=domain, regime="ALL", patch={"positive_min": 0.2}
        )
        assert result["evidence_passed"] and len(result["oos_folds"]) == 3
        assert result["requires_manual_approval"]
        reports, candidates = await EvolutionAnalystAgent(registry, replay).analyze("ALL")
        assert len(reports) == len(DOMAINS) and all(r["status"] != "error" for r in reports)
        assert [c["domain"] for c in candidates] == [domain]
        old = registry.get_policy(domain).model_dump()
        new = old | {"positive_min": 0.2}
        assert not evaluate(domain, rows[:10], old, new, 0)["evidence_passed"]
        # 独立观察有 10 胜 2 负，若沿用历史寻优的后半区验证就只剩 4 胜 2 负。
        observed = [dict(r, t1=-0.1 if i in (7, 10) else 2) for i, r in enumerate(rows[:12])]
        assert not evaluate(domain, observed, old, new, 0)["evidence_passed"]
        result = evaluate(domain, observed, old, new, 0, independent=True)
        assert result["evidence_passed"] and result["oos_sign_p"] == pytest.approx(79 / 4096, abs=1e-5)
        for row in rows[10:]:
            row["t1"] = -1
        assert not evaluate(domain, rows, old, new, 0)["evidence_passed"]
        assert not EvolutionAnalystAgent(registry, replay).select(domain, "ALL", rows)[1]
    finally:
        lake.close()


@pytest.mark.parametrize("domain", sorted(DOMAINS))
def test_replay_valid_policy_neighbors(domain):
    data = sample_features()
    policy = PolicyRegistry(None)
    current = policy.get_policy(domain).model_dump()
    rows = [dict(features=data[domain], t1=2, day="2026-12-14")] * 30
    valid = [p for p in neighbors(domain, current) if policy.validate_patch(domain, "ALL", p)["ok"]]
    assert valid
    for patch in valid:
        result = evaluate(domain, rows, current, current | patch, 0.12)
        assert not result["evidence_passed"] and result["champion"]["trading_days"] == 1


def sample_features():
    return {
        "intraday.regime_gate": dict(
            timestamp="2026-12-14 10:00:00",
            sentiment_score=65,
            broken_board_rate=20,
            limit_down_count=4,
            up_ratio=55,
            median_pct=0.2,
            yellow_white_diff=0,
            im_basis_annualized_pct=None,
        ),
        "market.cycle_regime": dict(
            index_trend_score=60,
            breadth_ma20_pct=50,
            breadth_ma60_pct=60,
            sentiment_score=50,
            broken_board_rate=20,
            volume_ratio_ma5=1,
        ),
        "screener.factor_weights": dict(factors=[("rps60", 30, 75), ("pb", 20, 20)]),
        "trend.left_right": dict(
            w_left_drawdown=80,
            w_left_shrink=45,
            fixed=False,
            ret=2,
            volume=1,
            slope=0,
            descending=False,
        ),
        "advisor.trade_plan": dict(checks=["pass"], pressure=0.56, toxic=False),
        "automation.alert_thresholds": dict(return_3m=3, amount=19000000),
        "derivatives.signal_thresholds": dict(pcr=92, gex=1),
        "news.catalyst_scoring": dict(score=0.21),
        "fusion.cross_market": dict(w_global_cross_border=80, w_domestic_cycle=50),
    }


@pytest.mark.asyncio
async def test_macro_runtime_and_fallback():
    gateway = SimpleNamespace(
        complete_text=AsyncMock(return_value=dict(content="测试观点", usage=dict(total_tokens=8)))
    )
    runtime = AgentRuntime(gateway, runtime_config_center)
    macro = GlobalMacroICService(runtime, SimpleNamespace(get_overview=AsyncMock(return_value={})))
    events = [e async for e in macro.stream_macro_ic_debate()]
    assert sum(e.get("phase") == "rebuttal" for e in events) == 2
    assert len(runtime.traces) == 9 and all(t.tokens_used == 8 for t in runtime.traces)
    runtime.timeout = lambda _: 0.001

    async def slow(**kwargs):
        await asyncio.sleep(1)

    gateway.complete_text = slow
    assert await run_analyst(
        runtime, "test", system_prompt="", user_content="", fallback="规则", tier="fast"
    ) == ("规则", "quant_fallback")
    assert runtime.traces[-1].error == "TimeoutError"
    closed = asyncio.Event()

    async def stream():
        try:
            yield dict(type="text", content="a")
        finally:
            closed.set()

    gateway.stream_chat_round = stream
    iterator = runtime.stream_chat_round()
    await anext(iterator)
    await iterator.aclose()
    assert closed.is_set()


@pytest.mark.asyncio
async def test_nine_domain_lifecycle(tmp_path, monkeypatch):
    from datetime import UTC

    from sqlalchemy import select

    from app.engines.evolution import ledger as ledger_module
    from app.engines.evolution.engine import EvolutionEngine
    from app.storage.db import DatabaseManager
    from app.storage.models import EvolutionProposal, PolicyVersion

    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'life.db').as_posix()}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "life.duckdb", tmp_path / "parquet")
    lake.initialize()
    ledger = DecisionLedger(lake)
    registry = PolicyRegistry(db, ledger=ledger)
    replay = IntradayReplayEvaluator(lake=lake, db=db, policy_registry=registry)
    runtime = AgentRuntime(None, runtime_config_center)
    engine = EvolutionEngine(
        db=db,
        lake=lake,
        policy_registry=registry,
        regime_detector=None,
        replay_evaluator=replay,
        lhb_dynamics=None,
        llm_gateway=runtime,
    )
    end = trading_calendar.latest_completed_trading_day()
    days = [trading_calendar.add_trading_days(end, k) for k in range(-42, 1)]
    samples = sample_features()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(cls.trading_day, datetime.min.time(), CN_TZ)

    monkeypatch.setattr(ledger_module, "datetime", Clock)
    try:
        for day in days[:-1]:
            Clock.trading_day = day
            for domain, features in samples.items():
                await ledger.observe(domain, "ALL", [("A", "case", features)])
        with lake.write_connection() as conn:
            for table in ("daily_bars", "index_daily_bars"):
                conn.executemany(
                    f"INSERT INTO {table}(symbol,trade_date,open,high,low,close,volume) VALUES ('A',?,100,103,97,?,10)",
                    [(day, 102 if i <= 28 else 98) for i, day in enumerate(days)],
                )
        monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: days[14])
        reports, proposals = await EvolutionAnalystAgent(registry, replay, runtime).analyze("ALL")
        assert {p["domain"] for p in proposals} == DOMAINS, [
            r for r in reports if r["status"] != "validated"
        ]
        assert len(runtime.traces) == 9
        ids = []
        for p in proposals:
            prop = await engine.create_proposal(
                domain=p["domain"],
                regime="ALL",
                patch=p["patch"],
                title=p["title"],
                diagnosis_md=p["rationale"],
            )
            pid = prop["proposal_id"]
            ids.append(pid)
            with pytest.raises(ValueError, match="影子"):
                await engine.decide_proposal(proposal_id=pid, decision="approve")
            await engine.decide_proposal(proposal_id=pid, decision="start_shadow")
            async with db.session() as session:
                row = await session.get(EvolutionProposal, pid)
                assert row.shadow_target_days == 12
                row.shadow_start_date = days[13].isoformat()
        monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: days[28])
        result = await engine.evaluate_running_shadows()
        assert set(result["promoted_to_approval"]) == set(ids)
        for pid in ids:
            await engine.decide_proposal(proposal_id=pid, decision="approve")
        async with db.session() as session:
            for version in (await session.scalars(select(PolicyVersion))).all():
                activation = version.activated_at.replace(tzinfo=UTC).astimezone(CN_TZ).date()
                assert version.canary_until_date == trading_calendar.add_trading_days(activation, 13).isoformat()
                version.activated_at = datetime.combine(days[27], datetime.min.time(), UTC)
                version.canary_until_date = days[35].isoformat()
        await registry.hydrate_from_db()
        monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: days[36])
        assert not (await engine.run_canary_watchdog())["graduated"]
        monkeypatch.setattr(trading_calendar, "latest_completed_trading_day", lambda: end)
        wd = await engine.run_canary_watchdog()
        assert len(wd["rolled_back"]) == 9
        for domain in DOMAINS:
            assert registry.get_policy(domain).model_dump() == registry.default_payload(
                domain, "ALL"
            )
        first = await engine.list_proposals(limit=4)
        second = await engine.list_proposals(limit=4, page=2)
        assert len({p["proposal_id"] for p in first + second}) == 8
    finally:
        lake.close()
        await db.close()


@pytest.mark.asyncio
async def test_ttl_override_and_validation(monkeypatch):
    from app.core.config_center import RuntimeProfilesConfig
    from app.storage import cache as module
    from app.storage.cache import MemoryTTLCache

    with pytest.raises(ValueError):
        RuntimeProfilesConfig(cache_ttl_seconds={"": 1})
    config = RuntimeProfilesConfig(cache_ttl_seconds={"quotes:": 5, "quotes:live:": 1})
    cache = MemoryTTLCache(ttl_provider=lambda: config.cache_ttl_seconds)
    clock = SimpleNamespace(monotonic=lambda: 100)
    monkeypatch.setattr(module, "time", clock)
    await cache.set("quotes:live:a", "a")
    await cache.set("quotes:b", "b")
    clock.monotonic = lambda: 102
    assert await cache.get("quotes:live:a") is None
    assert await cache.get("quotes:b") == "b"
    config.cache_ttl_seconds.clear()
    await cache.set("quotes:live:a", "a", ttl_seconds=10)
    clock.monotonic = lambda: 107
    assert await cache.get("quotes:b") is None
    assert await cache.get("quotes:live:a") == "a"


def test_declared_policy_consumers():
    """仅扫描声明的实际消费模块，避免注册、回放或文档中的同名字段掩盖漏接。"""
    import ast
    from pathlib import Path

    from app.core.policy_bindings import CONSUMERS, missing_consumers
    from app.core.policy_models import POLICY_SCHEMAS

    assert not missing_consumers()
    base = Path(__file__).parents[1] / "app" / "engines"
    for domain, (owners, fields) in CONSUMERS.items():
        assert fields == set(POLICY_SCHEMAS[domain]["model"].model_fields)
        references = set()
        for owner in owners:
            tree = ast.parse((base / (owner + ".py")).read_text("utf8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                    references.add(node.attr)
                if (
                    domain == "screener.factor_weights"
                    and isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                ):
                    references.add(node.value)
        assert not fields - references, (domain, fields - references)
