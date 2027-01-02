"""替代旧工具名和页面别名快照，验证实际跨入口行为。"""

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.domains.macro import MACRO_SERIES_CATALOG
from app.main import create_app
from app.mcp.server import AlphaPulseMcpServer
from app.operations import Domain, Input, discover
from app.operations.actions import current_owner, decide
from app.operations.discovery import RunTools
from app.storage.db import DatabaseManager
from app.storage.models import WatchlistItem
from app.tools.builtin import register_builtin_tools
from app.tools.registry import AlphaPulseToolRegistry


def registry(c):
    reg = AlphaPulseToolRegistry(c)
    register_builtin_tools(reg)
    return reg


@pytest.mark.asyncio
async def test_new_domain_same_contract_http_search_and_mcp(monkeypatch, tmp_path):
    import sys
    from textwrap import dedent

    from app import domains
    from scripts import check_operation_reads, generate_operations

    # 只投放新业务包，禁止测试手工 bind 或注册工具掩盖发现链路故障。
    source = """
    from pydantic import BaseModel, Field
    from app.operations import Domain, Input

    domain = Domain("demo")

    class Args(Input):
        length: int = Field(10, ge=1, le=100)

    class Output(BaseModel):
        median_turnover: float = Field(description="样本流动性分位数")
        raw: dict
        api_key: str

    @domain.query("measure", "样本换手率中位数", external=True)
    async def measure(ctx, args: Args) -> Output:
        return Output(median_turnover=args.length / 2, raw={"nested": {"secret":"hidden"}}, api_key="hidden")
    """
    (tmp_path / "new_feature.py").write_text(dedent(source), encoding="utf8")
    monkeypatch.setattr(domains, "__path__", [*domains.__path__, str(tmp_path)])
    c = SimpleNamespace()
    monkeypatch.setattr("app.container.get_container", lambda: c)
    app = create_app()
    monkeypatch.setattr(generate_operations, "app", app)
    client_code = generate_operations.generate()
    assert "demo_measure:" in client_code and "median_turnover" in client_code
    specs = discover()
    spec = specs["demo_measure"]
    reads = check_operation_reads.read_routes(specs, app.openapi()["paths"])
    assert spec.name in reads and "watchlist_alerts" not in reads
    sample = {spec.name: reads[spec.name]}
    with pytest.raises(ValueError, match="demo_measure"):
        check_operation_reads.prepare(sample, {"operations": {spec.name: {"length": 0}}})
    reg = registry(c)
    sys.modules.pop("app.domains.new_feature")
    monkeypatch.setattr(domains, "__path__", domains.__path__[:-1])
    assert "/api/v1/operations/demo_measure" in app.openapi()["paths"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        requests = check_operation_reads.prepare(sample, {"operations": {spec.name: {"length": 8}}})
        client.headers.update({"Origin": "http://test", "X-AP-Session": "too-short"})
        public = await check_operation_reads.check(client, sample, requests)
        assert public[spec.name]["status"] == 200 and public[spec.name]["error"] == "missing_reference"
        client.headers["X-AP-Session"] = "c" * 48
        result = await check_operation_reads.check(client, sample, requests)
        assert result[spec.name]["status"] == 200 and result[spec.name]["reference"]
        assert "error" not in result[spec.name] and "hidden" not in str(result)
        r = await client.post("/api/v1/operations/demo_measure", json={"length": 8})
        assert r.json()["median_turnover"] == 4
        assert (
            await client.post("/api/v1/operations/demo_measure", json={"confirm": True})
        ).status_code == 422
        assert (await client.get("/api/v3/system/health")).status_code == 404
    run = RunTools(reg, "换手率中位数", "unknown")
    assert "demo_measure" in run.granted
    assert run.rank("样本流动性分位数")[0].name == "demo_measure"
    assert "api_key" not in spec.tool().tags
    assert (await run.execute("search", {"query": "换手率"})).ok
    result = await run.execute("invoke", {"name": spec.name, "arguments": {"length": 8}})
    assert result.ok and result.data == {"median_turnover": 4, "raw": {}}
    assert not (await run.execute(spec.name, {"length": 0})).ok
    assert not (await run.execute(spec.name, {"confirm": True})).ok
    assert not (await run.execute("invoke", {"name": "unknown", "arguments": {}})).ok
    mcp = AlphaPulseMcpServer(c, registry=reg)
    assert await mcp.call_tool(spec.name, {"length": 8}) == result.data
    assert "watchlist_alerts" not in {t["name"] for t in mcp.list_tools()}
    with pytest.raises(PermissionError):
        await mcp.call_tool("watchlist_alerts", {})
    reg.unregister(spec.name)
    assert not (await run.execute(spec.name, {})).ok


@pytest.mark.asyncio
async def test_macro_coverage_and_input_binding(monkeypatch):
    key = next(iter(MACRO_SERIES_CATALOG))
    fetch = AsyncMock(
        return_value=dict(series_id=key, name="测试", frequency="daily", unit="%", points=[])
    )
    c = SimpleNamespace(global_macro_engine=SimpleNamespace(get_series_history=fetch))
    monkeypatch.setattr("app.container.get_container", lambda: c)
    reg = registry(c)
    catalog = await reg.execute("macro_catalog", {"keyword": key})
    assert catalog.ok and any(row["series_id"] == key for row in catalog.data["items"])
    assert not (await reg.execute("macro_history", {"series_id": key, "limit": 9})).ok
    fetch.assert_not_called()
    actual = await reg.execute("macro_history", {"series_id": key})
    assert actual.data["coverage"] == "cold_empty"
    fetch.assert_awaited_once_with(key, limit=500)
    assert not (await reg.execute("market_search_securities", {"limit": 51})).ok
    assert not (
        await reg.execute("market_kline_with_indicators", {"symbol": "X", "period": "invalid"})
    ).ok
    assert all(spec.name == key for key, spec in discover().items())


@pytest.mark.asyncio
async def test_alert_revision_idempotency_and_isolation(tmp_path):
    db = DatabaseManager("sqlite+aiosqlite:///" + (tmp_path / "v1.db").as_posix())
    await db.initialize()
    token = current_owner.set("first")
    try:
        async with db.session() as s:
            s.add_all(
                [
                    WatchlistItem(symbol="999999.SH", group_name=g, alert_above=10, alert_below=6)
                    for g in ("A", "B")
                ]
            )
        reg = registry(SimpleNamespace(db=db))
        run = RunTools(reg, "调整自选预警", "watchlist")
        body = {"symbol": "999999", "alert_above": 11}
        assert not (await run.execute("watchlist_alerts", body)).ok
        body["group_name"] = "A"
        result = await run.execute("watchlist_alerts", body)
        assert result.ok, result.error
        ident = result.data["action_card"]["card_id"]
        from app.operations.actions import Decision, Revision

        with pytest.raises(HTTPException):
            await decide(db, "second", ident)
        revised = await decide(
            db, "first", ident, "revise", Revision(revision=1, changes={"alert_above": 12})
        )
        assert revised["revision"] == 2
        duplicate = await run.execute(
            "watchlist_alerts", {"symbol": "999999", "group_name": "A", "new_group_name": "B"}
        )
        assert not duplicate.ok
        with pytest.raises(HTTPException):
            await decide(db, "first", ident, "confirm", Decision(revision=1))
        results = await asyncio.gather(
            *[decide(db, "first", ident, "confirm", Decision(revision=2)) for _ in range(2)]
        )
        assert results[0] == results[1] and results[0]["status"] == "committed"
        async with db.read_session() as s:
            rows = (
                await s.scalars(
                    select(WatchlistItem)
                    .where(WatchlistItem.symbol == "999999.SH")
                    .order_by(WatchlistItem.group_name)
                )
            ).all()
            assert [(r.alert_above, r.alert_below) for r in rows] == [(12, 6), (10, 6)]
        args = {"symbol": "999999", "group_name": "A", "alert_below": None}
        cleared = await run.execute("watchlist_alerts", args)
        draft = cleared.data["action_card"]
        assert draft["changes"]["fields"]["alert_below"]["after"] is None
        async with db.session() as s:
            entry = await s.get(WatchlistItem, rows[0].id)
            entry.alert_above = 13
        with pytest.raises(HTTPException, match="409"):
            await decide(db, "first", draft["card_id"], "confirm", Decision(revision=1))
        move = await run.execute(
            "watchlist_alerts",
            {
                "symbol": "999999",
                "group_name": "A",
                "new_group_name": "C",
                "note": "复查",
                "alert_below": None,
            },
        )
        assert move.ok, move.error
        await decide(
            db, "first", move.data["action_card"]["card_id"], "confirm", Decision(revision=1)
        )
        async with db.read_session() as session:
            changed = await session.get(WatchlistItem, rows[0].id)
            assert (changed.group_name, changed.note, changed.alert_above, changed.alert_below) == (
                "C",
                "复查",
                13,
                None,
            )
    finally:
        current_owner.reset(token)
        await db.close()


@pytest.mark.asyncio
async def test_refuse_foreign_store(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE legacy(value INTEGER)")
    db = DatabaseManager("sqlite+aiosqlite:///" + path.as_posix())
    try:
        with pytest.raises(RuntimeError, match="V1"):
            await db.initialize()
        with sqlite3.connect(path) as c:
            assert c.execute("SELECT name FROM sqlite_master").fetchall() == [("legacy",)]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_interactive_approval_and_result_reference(tmp_path, monkeypatch):
    from starlette.requests import Request

    from app.operations.actions import interactive_owner
    from app.operations.results import lookup

    db = DatabaseManager("sqlite+aiosqlite:///" + (tmp_path / "owner.db").as_posix())
    await db.initialize()
    c = SimpleNamespace(db=db)
    monkeypatch.setattr("app.container.get_container", lambda: c)
    headers = {"origin": "http://localhost:5173", "x-ap-session": "a" * 48}
    scope = {
        "type": "http",
        "scheme": "http",
        "client": ("127.0.0.1", 1123),
        "server": ("test", 80),
        "path": "/",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }
    token = current_owner.set(interactive_owner(Request(scope)))
    try:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            r = await client.post(
                "/api/v1/operations/macro_catalog", json={"keyword": "US_10Y"}, headers=headers
            )
            ref = r.headers["x-ap-result"]
            snap = lookup(ref)
            assert snap["data"] == r.json()
            assert snap["filters"]["keyword"] == "US_10Y"
            other = current_owner.set("unrelated")
            assert lookup(ref) is None
            current_owner.reset(other)
            run = RunTools(registry(c), "批量加入自选分组", "watchlist", refs=[ref])
            assert (await run.execute("view_result", {"ref": ref})).ok
            payload = {"symbols": ["600519.SH", "300750.SZ"], "group_name": "QA"}
            assert not (
                await run.execute(
                    "batch", {"calls": [{"name": "watchlist_batch_add", "arguments": payload}]}
                )
            ).ok
            result = await run.execute("watchlist_batch_add", payload)
            assert result.ok
            ident = result.data["action_card"]["card_id"]
            path = f"/api/v1/actions/{ident}"
            assert (await client.get(path)).status_code == 403
            assert (
                await client.get(path, headers={**headers, "x-ap-session": "b" * 48})
            ).status_code == 404
            assert (
                await client.post(
                    path + "/confirm",
                    headers=headers,
                    json={"revision": 1, "arguments": {"group_name": "OTHER"}},
                )
            ).status_code == 422
            assert (
                await client.post(path + "/confirm", headers=headers, json={"revision": 1})
            ).status_code == 403
            headers["X-AP-Approval"] = (await client.get(path, headers=headers)).json()["approval"]
            r = await client.post(path + "/confirm", headers=headers, json={"revision": 1})
            assert r.status_code == 200, r.text
            assert sorted(r.json()["result"]["inserted"]) == sorted(payload["symbols"])
            assert (
                await client.post(path + "/confirm", headers=headers, json={"revision": 1})
            ).json() == r.json()
            async with db.read_session() as session:
                items = (
                    await session.scalars(
                        select(WatchlistItem).where(WatchlistItem.group_name == "QA")
                    )
                ).all()
                assert sorted(row.symbol for row in items) == sorted(payload["symbols"])
    finally:
        current_owner.reset(token)
        await db.close()


async def test_typed_plugin_defaults_projection_readonly_and_rest_catalog(monkeypatch):
    from pydantic import Field

    from app.api.v1 import mcp, tools
    from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
    from app.operations.scope import lake_write, observing
    from app.tools.base import BaseDataTool

    class Request(Input):
        limit: int = 20

    class Result(BaseModel):
        total: int = Field(description="回放样本量")
        api_key: str

    @lake_write
    def write():
        raise AssertionError("只读扩展不应到达写入函数")

    class Example(BaseDataTool):
        tool_name = "typed_example"
        publication = "rest"
        input_model = Request
        result_model = Result
        tags = ("演示",)

        async def execute(self, context, arguments):
            assert observing.get()
            if arguments["limit"] < 0:
                write()
            return {"total": arguments["limit"], "api_key": "hidden"}

    class LocalTool(Example):
        publication = BaseDataTool.publication

    class UnverifiedShared(Example):
        publication = "shared"

    class PersonalTool(Example):
        grants = ("reflection",)

    assert not LocalTool().to_definition().gateway_readable
    assert not UnverifiedShared().to_definition().gateway_readable
    assert not PersonalTool().to_definition(bundled=True).gateway_readable
    plugin = Example()
    app = SimpleNamespace(
        plugin_manager=PluginManager(), data_router=SimpleNamespace(),
        settings=SimpleNamespace(local_api_url="http://test", mcp_rpc_url="http://test/rpc",
                                 external_api_key="fixture"),
        fuyao_mcp=SimpleNamespace(is_configured=False),
    )
    app.tool_registry = reg = registry(app)
    app.mcp_server = AlphaPulseMcpServer(app, registry=reg)
    app.plugin_manager.register(PluginDescriptor(
        plugin_id=plugin.tool_name, instance=plugin, name="样例",
        category=PluginCategory.TOOL, builtin=False, description="测试",
    ))
    monkeypatch.setattr(tools, "get_container", lambda: app)
    monkeypatch.setattr(mcp, "get_container", lambda: app)
    definition = reg.get_definition(plugin.tool_name)
    assert definition.gateway_readable and not definition.external
    assert await definition.handler(app, {}) == {"total": 20}
    with pytest.raises(RuntimeError, match="查询不能写入数据湖"):
        await definition.handler(app, {"limit": -1})
    assert not observing.get() and "api_key" not in definition.tags and "演示" in definition.tags
    run = RunTools(reg, "回放样本量", "")
    assert run.rank("回放样本量")[0].name == plugin.tool_name
    assert plugin.tool_name in run.granted
    with pytest.raises(HTTPException) as exc:
        await definition.handler(app, {"unexpected": True})
    assert exc.value.status_code == 422
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as client:
        path = "/api/v1/mcp/status"
        assert (await client.get(path)).json()["extension_tools"] == []
        client.headers["X-API-Key"] = "fixture"
        directory = (await client.get(path)).json()
        assert all(t["name"] != plugin.tool_name for t in directory["tools"])
        assert [t["name"] for t in directory["extension_tools"]] == [plugin.tool_name]
        assert directory["extension_tools"][0]["mcp_exposed"] is False
        read = "/api/v1/extensions/typed_example/read"
        out = await client.post(read, json={"arguments": {}})
        assert out.status_code == 200 and out.json()["data"] == {"total": 20}
        app.plugin_manager.set_enabled(PluginCategory.TOOL, plugin.tool_name, False)
        assert (await client.get(path)).json()["extension_tools"] == []
        assert (await client.post(read, json={"arguments": {}})).status_code == 403
        assert plugin.tool_name not in {t.name for t in run.rank("回放样本量")}
        assert plugin.tool_name not in run.granted
        app.plugin_manager.set_enabled(PluginCategory.TOOL, plugin.tool_name, True)
        assert run.rank("回放样本量")[0].name == plugin.tool_name
        assert run.options[plugin.tool_name] is not definition
        assert plugin.tool_name not in run.granted


@pytest.mark.asyncio
async def test_bundled_tools_restrict_private_context_and_publish_only_typed_results(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    from app.api.v1 import tools
    from app.core.bundled_plugins import BUNDLED
    from app.core.plugin_manager import PluginCategory, PluginManager
    from app.operations.scope import public_only

    plugins = Path(__file__).resolve().parents[2] / "plugins"
    manager = PluginManager()
    assert manager.discover_external_plugins(tmp_path, fallback_roots=(plugins,)) == len(BUNDLED)
    assert not manager.get_load_errors()
    installed = manager.list_by_category(PluginCategory.TOOL, enabled_only=True)
    assert len(installed) == 5 and all(d.bundled for d in installed)
    recall = AsyncMock(return_value={
        "has_memory": True, "status": "ok", "lessons": ["仅保留本地的复盘记录"],
        "matched_trade_stats": {"sample_count": 2, "win_rate_pct": 50.0, "avg_pnl_pct": 1.2, "amount": 98765},
    })
    app = SimpleNamespace(plugin_manager=manager, memory_service=SimpleNamespace(recall_context=recall))
    app.tool_registry = reg = registry(app)
    from app.api.v1 import mcp

    app.settings = SimpleNamespace(local_api_url="http://test", mcp_rpc_url="http://test/rpc", external_api_key="")
    app.data_router = SimpleNamespace()
    app.fuyao_mcp = SimpleNamespace(is_configured=False)
    app.mcp_server = AlphaPulseMcpServer(app, registry=reg)
    monkeypatch.setattr(mcp, "get_container", lambda: app)
    catalog = await mcp.get_mcp_status()
    shared = {"get_alt_alpha_factors", "get_convertible_bond_radar", "get_etf_momentum_rotation"}
    assert {t["name"] for t in catalog["tools"] if not t["builtin"]} == shared
    assert not catalog["extension_tools"]
    assert "recall_trading_lessons" not in str(catalog) and "evaluate_factor_ic" not in str(catalog)
    name = "recall_trading_lessons"
    for descriptor in installed:
        definition = reg.get_definition(descriptor.plugin_id)
        assert definition.eligible
        assert definition.gateway_readable == definition.mcp_readable == (definition.name in shared)
        assert not descriptor.instance.to_definition().gateway_readable
        if descriptor.instance.grants:
            # 用户单独信任的文件不能继承随包插件的额外授权。
            custom = descriptor.instance.to_definition()
            assert not custom.eligible and not custom.gateway_readable
    assert name not in RunTools(reg, name, "review").options
    token = current_owner.set("local")
    try:
        run = RunTools(reg, name, "review")
        assert name in run.options
        terminal = await mcp.get_mcp_status()
        local = {row["name"] for row in terminal["local_tools"]}
        remote = {row["name"] for row in terminal["tools"]}
        rest = {row["name"] for row in terminal["extension_tools"]}
        assert local.isdisjoint(remote | rest) and remote.isdisjoint(rest) and name in local
        assert "evaluate_factor_ic" in local
        assert remote == {row["name"] for row in app.mcp_server.list_tools()}
        assert remote | rest == {d.name for d in reg.list_definitions() if d.gateway_readable}
        assert local | remote | rest == {d.name for d in run.options.values() if d.read_only}
        assert all(not row["rest_exposed"] and not row["mcp_exposed"] for row in terminal["local_tools"])
        assert not recall.await_count
        assert {d.name for d in reg.list_definitions() if d.access_level == "sandbox_simulate"} <= local
        result = await run.execute(name, {})
        assert result.ok
        assert result.data == {
            "has_memory": True, "status": "ok", "lesson_count": 1,
            "matched_trade_stats": {"sample_count": 2, "win_rate_pct": 50.0, "avg_pnl_pct": 1.2},
        }
        assert "仅保留本地" not in str(result.to_public_dict())
        limited = public_only.set(True)
        try:
            assert name not in RunTools(reg, name, "review").options
            assert "local_tools" not in await mcp.get_mcp_status()
        finally:
            public_only.reset(limited)
    finally:
        current_owner.reset(token)
    monkeypatch.setattr(tools, "get_container", lambda: app)
    monkeypatch.setattr(tools, "verify_external_api_key", lambda *_: None)
    with pytest.raises(HTTPException) as single:
        await tools.invoke_single_tool(name, tools.ToolInvokeRequest())
    batch = tools.ToolBatchInvokeRequest(calls=[{"tool": "macro_catalog"}, {"tool": name}])
    with pytest.raises(HTTPException) as grouped:
        await tools.invoke_tools_batch(batch)
    assert single.value.status_code == grouped.value.status_code == 403
    assert recall.await_count == 1

    bonds = sys.modules["alphapulse_ext_tools_convertible_bond_radar"]
    sample = [
        {"SECURITY_CODE": code, "SECURITY_NAME_ABBR": "转债", "CURRENT_BOND_PRICE": price,
         "TRANSFER_PREMIUM_RATIO": premium}
        for code, price, premium in (("110001", 111, 25), ("110002", 125, 35))
    ]
    parsed = bonds.parse_convertible_bond_rows(sample, max_double_low=135)
    assert parsed["median_price"] == 118 and parsed["median_premium_pct"] == 30
    assert parsed["median_double_low"] == 148 and parsed["double_low_top"] == []


@pytest.mark.asyncio
async def test_plugin_trust_and_atomic_reload(tmp_path):
    import hashlib

    from app.core.plugin_manager import PluginManager

    plugin = tmp_path / "tools" / "custom.py"
    plugin.parent.mkdir()
    example = """
from pydantic import BaseModel
from app.operations import Input
from app.core.plugin_manager import PluginDescriptor, PluginCategory
from app.tools.base import BaseDataTool

class Args(Input):
    value: int

class Result(BaseModel):
    doubled: int

class Double(BaseDataTool):
    input_model = Args
    result_model = Result
    label = "测试翻倍"
    tool_name = "custom_double"
    async def execute(self, context, arguments):
        assert not hasattr(context, "db") and not hasattr(context, "settings")
        return {"doubled": arguments["value"] * 2, "webhook": "hidden"}

def register(manager):
    manager.register(PluginDescriptor(plugin_id="custom_double", name="测试翻倍",
        category=PluginCategory.TOOL, builtin=False, instance=Double()))
"""
    plugin.write_bytes(example.encode())
    manager = PluginManager((hashlib.sha256(example.encode()).hexdigest(),))
    reg = registry(SimpleNamespace(plugin_manager=manager))
    app = create_app()
    paths = set(app.openapi()["paths"])
    assert manager.discover_external_plugins(tmp_path) == 1
    run = RunTools(reg, "测试翻倍", "test")
    assert (await run.execute("custom_double", {"value": 8})).data == {"doubled": 16}
    assert not (await run.execute("custom_double", {"value": 8, "confirm": True})).ok
    plugin.write_text("raise RuntimeError('NEVER_EXECUTE')", encoding="utf8")
    status = manager.reload_external_plugins(tmp_path)
    assert status["loaded"] == 0 and "未受信任" in status["load_errors"][0]["error"]
    assert (await run.execute("custom_double", {"value": 9})).data == {"doubled": 18}
    assert set(app.openapi()["paths"]) == paths
    from app.core.plugin_manager import PluginCategory

    manager.set_enabled(PluginCategory.TOOL, "custom_double", False)
    assert not (await run.execute("custom_double", {"value": 10})).ok


def test_primary_release_and_stdio_target(tmp_path):
    from app.core.instance import primary_instance
    from app.mcp.stdio import validate_endpoint

    with primary_instance(tmp_path), pytest.raises(RuntimeError), primary_instance(tmp_path):
        pytest.fail("第二个主服务不应取得数据目录")
    with primary_instance(tmp_path):
        assert (tmp_path / ".primary.lock").exists()
    validate_endpoint("http://127.0.0.1:18000/api/v1/mcp/rpc")
    for url in (
        "http://localhost/api/v3/mcp/rpc",
        "http://example.com/api/v1/mcp/rpc",
        "http://user@localhost/api/v1/mcp/rpc",
    ):
        with pytest.raises(ValueError):
            validate_endpoint(url)


@pytest.mark.asyncio
async def test_computation_budget_validates_defaults_and_denies_bad_mcp():
    domain = Domain("bench")

    class Request(Input):
        size: int = 50

    class Result(BaseModel):
        score: int

    @domain.compute("score", "计算样本得分", budget=lambda q: q.size <= 20)
    async def score(ctx, args: Request) -> Result:
        return Result(score=args.size)

    reg = registry(SimpleNamespace())
    reg.register(domain.specs[0].tool())
    assert not (await reg.execute("bench_score", {})).ok
    assert (await reg.execute("bench_score", {"size": 5})).data == {"score": 5}
    select_screen = discover()["agents_parse_nl_screen"]
    assert not select_screen.parse({"prompt": "测试"}).use_llm
    assert not (await reg.execute(select_screen.name, {"prompt": "测试", "use_llm": True})).ok
    mcp = AlphaPulseMcpServer(SimpleNamespace(), registry=reg)
    bad = await mcp.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "macro_catalog", "arguments": []},
        }
    )
    assert bad["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_read_only_labels_and_text_command(tmp_path):
    from sqlalchemy import delete

    from app.domains.watchlist import all_watchlist_groups
    from app.engines.sentiment_replay import SentimentReplayEngine
    from app.operations.actions import Decision, Revision
    from app.storage.models import LhbBranchLabel

    db = DatabaseManager("sqlite+aiosqlite:///" + (tmp_path / "typed.db").as_posix())
    await db.initialize()
    token = current_owner.set("alice")
    try:
        async with db.session() as session:
            assert await session.scalar(select(LhbBranchLabel.id).limit(1))
            await session.execute(delete(LhbBranchLabel))
        engine = object.__new__(SentimentReplayEngine)
        engine._db = db
        engine._cache = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
        reg = registry(SimpleNamespace(db=db, sentiment_replay_engine=engine))
        result = await reg.execute("short_term_list_lhb_branch_labels", {})
        assert result.ok and result.data["items"] == []
        result = await reg.execute("watchlist_create_group", {"name": "计划一"})
        assert result.ok, result.error
        draft = result.data["action_card"]
        assert draft["card_id"] not in result.to_llm_message_content()
        assert "计划一" not in result.to_llm_message_content()
        async with db.read_session() as session:
            assert "计划一" not in await all_watchlist_groups(session)
            assert await session.scalar(select(LhbBranchLabel.id).limit(1)) is None
        await decide(
            db,
            "alice",
            draft["card_id"],
            "revise",
            Revision(revision=1, changes={"name": "计划二"}),
        )
        confirmed = await decide(db, "alice", draft["card_id"], "confirm", Decision(revision=2))
        assert "计划二" in confirmed["result"]["groups"]
        assert "计划一" not in confirmed["result"]["groups"]
    finally:
        current_owner.reset(token)
        await db.close()


def test_v1_paths_ignore_legacy_process_environment(tmp_path, monkeypatch):
    from app.core.config import Settings

    paths = ("home_dir", "data_dir", "plugins_dir", "bundled_plugins_dir")
    for field in (*paths, "database_url"):
        monkeypatch.delenv("ALPHAPULSE_V1_" + field.upper(), raising=False)
        monkeypatch.setenv("ALPHAPULSE_" + field.upper(), "legacy")
    default = Settings(_env_file=None)
    assert default.database_url is None
    assert all(str(getattr(default, field)) != "legacy" for field in paths)
    for field in paths:
        monkeypatch.setenv("ALPHAPULSE_V1_" + field.upper(), str(tmp_path / field))
    monkeypatch.setenv("ALPHAPULSE_V1_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    fresh = Settings(_env_file=None)
    assert fresh.database_url == "sqlite+aiosqlite:///:memory:"
    assert all(getattr(fresh, field) == tmp_path / field for field in paths)
    explicit = Settings(_env_file=None, data_dir=tmp_path, database_url=None)
    assert explicit.data_dir == tmp_path and explicit.database_url is None


async def test_read_matrix_rejects_unsafe_routes_and_invalid_responses():
    from scripts import check_operation_reads as matrix

    specs = discover()
    name = "market_search_securities"
    path = "/api/v1/market/lookup"
    for method, effect, operation in (("delete", "query", name), ("post", "query", "watchlist_alerts"),
                                      ("get", "compute", name), ("get", "command", name)):
        with pytest.raises(ValueError, match="只读"):
            matrix.read_routes(specs, {path: {method: {"x-effect": effect, "operationId": operation}}})
    read = {name: (specs[name], "GET", path)}
    with pytest.raises(ValueError, match="非只读"):
        matrix.prepare(read, {"operations": {"watchlist_alerts": {}}})
    query = matrix.prepare(read, {"operations": {name: {"q": "600519"}}})
    replies = iter([httpx.Response(200, json={"items": []}), httpx.Response(200, json={"items": 3}),
                    httpx.Response(503, text="hidden")])

    def reply(request):
        assert request.method == "GET" and request.url.params["q"] == "600519"
        return next(replies)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply), base_url="http://test") as client:
        for expected in ("missing_reference", "ValidationError", "http"):
            result = await matrix.check(client, read, query)
            assert result[name]["error"] == expected and "hidden" not in str(result)

@pytest.mark.asyncio
async def test_catalog_rebuilds_examples_resources_and_permissions_after_change(monkeypatch):
    """运行时卸载、撤销授权后，示例与各发布入口按同一份目录变化。"""
    from dataclasses import replace

    from app.api.v1 import mcp

    app = SimpleNamespace(
        data_router=SimpleNamespace(), fuyao_mcp=SimpleNamespace(is_configured=False),
        settings=SimpleNamespace(local_api_url="http://test", mcp_rpc_url="http://test/rpc", external_api_key=""),
    )
    app.tool_registry = reg = registry(app)
    app.mcp_server = AlphaPulseMcpServer(app, registry=reg)
    monkeypatch.setattr(mcp, "get_container", lambda: app)
    for key in ["market_batch_quotes", "macro_catalog", "market_core_indices"]:
        assert reg.unregister(key)
    base = reg.get_definition("global_macro_calendar")
    for key, attrs in {
        "denied_tool": {"eligible": False},
        "private_tool": {"private_context": True},
        "preview_tool": {"read_only": False},
        "compute_tool": {"access_level": "sandbox_simulate"},
    }.items():
        reg.register(replace(base, name=key, **attrs))
        with pytest.raises(PermissionError):
            await app.mcp_server.call_tool(key)
    directory = await mcp.get_mcp_status()
    public = {row["name"] for row in directory["tools"]}
    assert not public.intersection({"denied_tool", "private_tool", "preview_tool", "compute_tool"})
    assert directory["resources"] == app.mcp_server.list_resources()
    assert "macro_catalog" not in str(directory["resources"])
    assert "market_batch_quotes" not in str(directory["rest_examples"])
    assert all(row["tool"] in public for row in directory["rest_examples"]["batch"]["body"]["calls"])
    for key in public:
        reg.unregister(key)
    directory = await mcp.get_mcp_status()
    assert not directory["resources"] and not directory["tools"]
    assert set(directory["rest_examples"]) == {"directory"}


@pytest.mark.asyncio
async def test_queued_tool_cannot_inherit_access_after_hot_replacement(monkeypatch):
    """排队期间同名工具被替换，旧请求不得调用替换后的实现。"""
    from app.api.v1 import tools
    from app.tools.base import ToolDefinition

    app = SimpleNamespace(settings=SimpleNamespace(external_api_key=""))
    app.tool_registry = reg = AlphaPulseToolRegistry(app)
    monkeypatch.setattr(tools, "get_container", lambda: app)
    replacement = AsyncMock(return_value={"private": True})

    def register(name, handler, external=True):
        reg.register(ToolDefinition(
            name=name, label="样例", category="sample", description="演示查询",
            input_schema={}, handler=handler, external=external,
        ))

    def replace():
        reg.unregister("target")
        register("target", replacement, external=False)

    async def change(*_):
        replace()
        return {"ok": True}

    register("target", AsyncMock(return_value={}))
    register("change", change)
    req = tools.ToolBatchInvokeRequest(calls=[{"tool": "change"}, {"tool": "target"}], max_concurrency=1)
    out = await tools.invoke_tools_batch(req, authorization=None, x_api_key=None)
    assert out["ok_count"] == 1 and out["failed_count"] == 1
    replacement.assert_not_awaited()

    reg.unregister("target")
    register("target", AsyncMock(return_value={}))
    run = RunTools(reg, "target", "")
    asyncio.get_running_loop().call_soon(replace)
    assert not (await run.execute("target", {})).ok
    replacement.assert_not_awaited()
