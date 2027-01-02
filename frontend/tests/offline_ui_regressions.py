# Run after npm run build with Python 3.10+ and Playwright Chromium; see tests/README.md.
import asyncio
import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright, expect

DIR = Path(__file__).resolve().parents[1] / "dist"
if not (DIR / "index.html").is_file():
    raise SystemExit(
        "找不到构建产物。先在 frontend 下 npm run build。"
    )
BASE = "http://127.0.0.1:17172"
A, B = "600519.SH", "000001.SZ"
DT1, DT2 = "2026-12-14", "2026-12-11"


def quote(sym, px, vol):
    return {
        "symbol": sym,
        "name": "TEST_A" if sym == A else "TEST_B",
        "price": px,
        "prev_close": px - 1,
        "open": px - 1,
        "high": px,
        "low": px - 2,
        "change": 1,
        "pct_chg": 5.26,
        "volume": 200,
        "amount": 4000,
        "source": "QA",
        "updated_at": "2026-12-14T10:01:00+08:00",
        "bids": [{"price": px, "volume_lots": vol}],
        "asks": [{"price": px + 0.01, "volume_lots": 456}],
        "committee_ratio": 20,
    }


def sec(sym):
    return {
        "symbol": sym,
        "name": "TEST_A" if sym == A else "TEST_B",
        "board": "main",
        "code": sym[:6],
        "exchange": sym[-2:],
        "industry": "test",
        "pinyin_abbr": "T",
        "is_index": False,
    }


class QA:
    def __init__(self):
        self.errors = []
        self.requests = []
        self.ws = None
        self.writes = []
        self.review_status = {}
        self.notes = {DT1: "OLD_A", DT2: "OLD_B"}
        self.gate = None
        self.sizer = None
        self.fail = False
        self.px = 20

    async def req(self, r):
        u = urlparse(r.request.url)
        path = u.path
        q = parse_qs(u.query)
        method = r.request.method
        if f"{u.scheme}://{u.netloc}" != BASE:
            return await r.abort()
        if not path.startswith("/api/"):
            fn = DIR / path.lstrip("/")
            if not fn.resolve().is_relative_to(DIR):
                return await r.abort()
            if not fn.is_file():
                fn = DIR / "index.html"
            return await r.fulfill(path=fn)
        self.requests.append(path)
        if method != "GET":
            self.writes.append((path, r.request.post_data_json))
        if self.fail:
            return await r.fulfill(status=503, json={"detail": "QA503"})
        if path.endswith("/short-term/review"):
            dt = q.get("trade_date", [DT1])[0]
            if dt in self.review_status:
                return await r.fulfill(status=self.review_status[dt], json={"detail": "缺少该日历史快照"})
            d = {
                "available_dates": [DT1, DT2],
                "trade_date": dt,
                "user_note": self.notes[dt],
                "is_historical_replay": dt == DT2,
                "ai_summary": "已保存的完整复盘",
                "next_day_watch_pool": [],
                "journals": [],
                "indices": [],
            }
        elif path.endswith("/review/ai-stream"):
            return await r.fulfill(
                content_type="text/event-stream",
                body=(
                    ': ping\n\n'
                    'data: {"type":"delta","content":"中断的部分复盘"}\n\n'
                    'data: {"type":"error","message":"模型输出未完整结束"}\n\n'
                ),
            )
        elif path.endswith("/review/note"):
            obj = r.request.post_data_json
            self.notes[obj["trade_date"]] = obj["user_note"]
            d = {"saved": True, "trade_date": obj["trade_date"]}
        elif path.endswith("/review/push"):
            d = {"results": [{"channel_id": 1, "status": "success", "error": ""}]}
        elif path.endswith("/ai/config"):
            d = {
                "config": {
                    "gateway_mode": "litellm_direct",
                    "default_model": "deepseek/deepseek-chat",
                    "fast_model": "",
                    "direct_providers": {},
                    "config_path": "QA",
                    "daily_token_budget": 100,
                },
                "presets": [
                    {"id": "magpie", "name": "Magpie 快捷项", "example_models": ["openai/deepseek-chat"]},
                    {"id": "qwen", "name": "Qwen", "example_models": ["qwen/qwen-plus"]},
                    *[{"id": f"direct{i}", "name": f"直连{i}", "example_models": [f"direct{i}/demo"]}
                      for i in range(6)],
                    {"id": "ollama", "name": "本地 Ollama", "example_models": ["ollama/sample"]},
                ],
            }
        elif path.endswith("/market/equity-turnovers"):
            assert q["symbols"] == [A] and method == "GET"
            day = q.get("trade_date", [DT1])[0]
            item = dict(symbol=A, trade_date=DT1, segment="after_hours", source="sina",
                        amount=1607370.96, volume=71886, volume_step=1, amount_step=0.01)
            d = {"trade_date": day, "items": [item] if day == DT1 else [], "note": "", "missing_symbols": []}
        elif "/market/kline/" in path:
            sym = path.split("/")[-1]
            if sym == B and self.gate:
                await self.gate.wait()
            d = {
                **sec(sym),
                "period": "day",
                "adjust": "qfq",
                "bar_source": "QA",
                "quote": quote(sym, self.px if sym == A else 75, 123),
                "bars": [],
                "indicators": {},
                "signals": [],
                "levels": {},
                "chip_summary": None,
            }
        elif "/market/fundamentals/" in path:
            sym = path.split("/")[-1]
            if sym == B and self.gate:
                await self.gate.wait()
            d = {
                "symbol": sym,
                "valuation": {"pe_ttm": 123.45 if sym == A else 78.90, "pb_mrq": 1},
            }
        elif path.endswith("/market/search"):
            d = {"items": [sec(B)]}
        elif path.endswith("/watchlist"):
            d = (
                {"items": [], "quote_source": "QA"}
                if method == "GET"
                else {"id": 1, "symbol": A, "name": "TEST_A"}
            )
        elif path.endswith("/position-sizer"):
            body = r.request.post_data_json
            if self.sizer:
                await self.sizer.wait()
            d = {
                **body,
                "suggested_shares": 1400,
                "suggested_lots": 14,
                "position_weight_pct": 5.6,
                "actual_max_loss_yuan": 1000,
                "actual_risk_pct": 0.2,
                "position_value": 28000,
                "warnings": [],
            }
        elif path.endswith("/trade-plan/adopt"):
            d = {"name": "TEST_B", "actions": []}
        else:
            return await r.fulfill(status=503, json={"detail": "QA503"})
        return await r.fulfill(json=d)

    async def setup(self, b, path, width=1600, *, init_script=None, clock=False):
        self.p = p = await b.new_page(
            viewport={"width": width, "height": 930},
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        p.on("pageerror", lambda e: self.errors.append(str(e)[:160]))
        p.on(
            "console",
            lambda m: (
                self.errors.append(m.text[:160])
                if m.type == "error"
                and "503" not in m.text
                and "Failed to load resource" not in m.text
                else None
            ),
        )
        self.p.set_default_timeout(9000)
        if clock:
            await p.clock.install()
        await p.route("**/*", self.req)
        await p.route_web_socket("**/*", lambda ws: setattr(self, "ws", ws))
        if init_script:
            await p.add_init_script(init_script)
        await p.goto(BASE + path)
        return p

    async def jump(self):
        p = self.p
        await p.keyboard.press("Control+k")
        await p.locator("[role=dialog] [role=combobox]").fill(B[:6])
        await p.get_by_role("option").filter(has_text="TEST_B").first.wait_for()
        await p.keyboard.press("Enter")
        await p.wait_for_url(BASE + "/technical/" + B)
        await expect(p.locator("h1").filter(has_text="TEST_B")).to_be_visible()


    def payloads(self, suffix):
        return [body for path, body in self.writes if path.endswith(suffix)]

    async def send_quote(self, px, vol):
        self.ws.send(json.dumps({
            "type": "quotes", "items": [quote(A, px, vol)], "session": "morning", "source": "QA", "is_live": True,
        }))


async def review(b):
    m = QA()
    p = await m.setup(b, "/review")
    day = p.get_by_label("选择复盘交易日")
    note = p.get_by_role("textbox", name="个人复盘手记", exact=True)
    await expect(note).to_have_value("OLD_A")
    await p.get_by_role("button", name="④ 错题日志与交割").click()
    await expect(p.locator("#review-step-journal .panel-title").first).to_be_in_viewport(ratio=1)
    await note.fill("SAVED_A")
    await p.get_by_role("link", name="宏观资讯", exact=True).click()
    warning = p.get_by_role("alertdialog")
    await expect(warning).to_be_in_viewport(ratio=1)
    await warning.get_by_role("button", name="留在此页").click()
    await expect(note).to_have_value("SAVED_A")
    await p.get_by_role("button", name="生成复盘", exact=True).click()
    await expect(p.get_by_text("模型输出未完整结束", exact=True)).to_be_visible()
    await expect(p.get_by_text("已保存的完整复盘", exact=True)).to_be_visible()
    await expect(p.get_by_text("中断的部分复盘", exact=True)).to_have_count(0)
    await expect(note).to_have_value("SAVED_A")
    assert not m.payloads("/review/note")
    await day.select_option(DT2)
    dialog = p.get_by_role("alertdialog")
    await expect(dialog).to_be_visible()
    await expect(note).to_have_value("SAVED_A")
    await dialog.get_by_text("保存并切换", exact=True).click()
    await expect(note).to_have_value("OLD_B")
    assert m.notes[DT1] == "SAVED_A"
    assert m.payloads("/review/note") == [{"trade_date": DT1, "user_note": "SAVED_A"}]
    await p.get_by_role("button", name="推送复盘至飞书/渠道").click()
    await expect(p.get_by_text(re.compile("复盘简报推送完成"))).to_be_visible()
    assert m.payloads("/review/push") == [{"trade_date": DT2}]
    await day.select_option(DT1)
    await expect(note).to_have_value("SAVED_A")
    assert not m.errors, m.errors
    await p.close()


async def missing_review(b):
    m = QA()
    m.review_status[DT2] = 404
    p = await m.setup(b, "/review")
    await expect(p.get_by_role("textbox", name="个人复盘手记", exact=True)).to_have_value("OLD_A")
    await p.get_by_label("选择复盘交易日").select_option(DT2)
    await expect(p.get_by_role("textbox", name="个人复盘手记", exact=True)).to_have_count(0)
    await expect(p.get_by_role("button", name="推送复盘至飞书/渠道")).to_be_disabled()
    await expect(p.get_by_role("button", name="④ 错题日志与交割")).to_be_disabled()
    await expect(p.get_by_text("缺少该日历史快照", exact=True)).to_be_in_viewport(ratio=1)
    await p.get_by_role("button", name="返回最近已归档交易日").click()
    await expect(p.get_by_role("textbox", name="个人复盘手记", exact=True)).to_have_value("OLD_A")
    assert not m.writes
    await p.close()

    # 休市时默认交易日也可能没有归档，错误与重试入口应直接出现在页首。
    m = QA()
    m.review_status[DT1] = 404
    p = await m.setup(b, "/review", width=1024)
    missing = p.get_by_role("alert").filter(has_text="缺少该日历史快照")
    await expect(missing).to_be_in_viewport(ratio=1)
    await expect(missing.get_by_role("button", name="返回最近已归档交易日")).to_have_count(0)
    m.review_status.clear()
    await missing.get_by_role("button", name="重试").click()
    await expect(p.get_by_role("textbox", name="个人复盘手记", exact=True)).to_have_value("OLD_A")
    await expect(missing).to_have_count(0)
    assert not m.writes
    assert not m.errors, m.errors
    await p.close()


async def switch(b):
    m = QA()
    p = await m.setup(b, "/technical/" + A)
    await expect(p.get_by_text("123.45", exact=True)).to_be_visible()
    m.gate = asyncio.Event()
    await m.jump()
    await expect(p.get_by_text("123.45", exact=True)).to_have_count(0)
    await expect(p.get_by_role("button", name="设预警", exact=True)).to_be_disabled()
    assert not m.writes
    m.gate.set()
    upper = p.get_by_label("盘中上破预警价")
    await upper.fill("100")
    await p.get_by_role("button", name="设预警", exact=True).click()
    await expect(p.get_by_text(re.compile("价格预警（上破 100"))).to_be_visible()
    assert m.payloads("/watchlist")[0]["symbol"] == B
    assert not m.errors, m.errors
    await p.close()


async def sizer(b):
    m = QA()
    p = await m.setup(b, "/technical/" + A)
    m.sizer = asyncio.Event()
    async with p.expect_request(re.compile("/position-sizer$")):
        await p.get_by_role("button", name="测算头寸", exact=True).click()
    await m.jump()
    m.sizer.set()
    # Wait until B is usable, including the asynchronous arrival of A's response.
    await expect(p.get_by_label("计划买入价")).to_have_value("75.00")
    await expect(p.get_by_text("一键保存交易计划", exact=True)).to_have_count(0)
    assert not m.payloads("/trade-plan/adopt")
    await p.get_by_role("button", name="测算头寸", exact=True).click()
    await expect(p.get_by_text("一键保存交易计划", exact=True)).to_be_visible()
    await p.get_by_label("计划买入价").fill("76.00")
    await expect(p.get_by_text("一键保存交易计划", exact=True)).to_have_count(0)
    await p.get_by_role("button", name="测算头寸", exact=True).click()
    await p.get_by_text("一键保存交易计划", exact=True).click()
    await expect(p.get_by_text(re.compile("已一键采纳 TEST_B"))).to_be_visible()
    body, = m.payloads("/trade-plan/adopt")
    assert body["symbol"] == B and body["entry_price"] == 76, body
    assert not m.errors, m.errors
    await p.close()


async def intraday_ticks(b):
    class TapeQA(QA):
        async def req(self, route):
            if urlparse(route.request.url).path == "/api/v1/market/ticks/" + A:
                tick = dict(time="15:05:00", price=24.42, volume_lots=0, side="S", is_after_hours=True,
                            amount=488 if reported else None, is_large=False if reported else None,
                            is_super_large=False if reported else None)
                amount = 0 if reported else None
                return await route.fulfill(json=dict(
                    symbol=A, source="tencent" if reported else "eastmoney", session="closed",
                    trade_date=DT1 if reported else None, data_status="reported" if reported else "price_volume_only",
                    note="分笔披露口径", items=[tick], large_buy_amount=amount, large_sell_amount=amount,
                    large_net_amount=amount, large_flow_curve=[], seal_history=[],
                ))
            await super().req(route)

    for reported in (True, False):
        m = TapeQA()
        p = await m.setup(b, "/technical/" + A)
        await p.get_by_text("分笔成交", exact=True).click()
        await expect(p.get_by_text("不足1手", exact=True)).to_be_visible()
        await expect(p.get_by_text("15:05:00 后", exact=True)).to_be_visible()
        if reported:
            await expect(p.get_by_text(f"腾讯 · {DT1} · 分笔可能合并成交")).to_be_visible()
            await expect(p.get_by_text("单条 ≥100万")).to_be_visible()
        else:
            await expect(p.get_by_text("东财 · 仅供参考，未披露交易日和成交额")).to_be_visible()
            await expect(p.get_by_text("单条 ≥100万")).to_have_count(0)
            await expect(p.get_by_text("大买", exact=False)).to_have_count(0)
        assert not m.errors, m.errors
        await p.close()


async def socket(b):
    m = QA()
    p = await m.setup(b, "/technical/" + A)
    bid = p.get_by_text("买1", exact=True).locator("..")
    await expect(bid).to_contain_text("123")
    for px, vol in [(20, 1111), (20, 2222), (20.01, 3333)]:
        await m.send_quote(px, vol)
        await expect(bid).to_contain_text(str(vol))
    # 价不变时也必须更新成交口径。较晚到达的竞价快照不能覆盖已核实的当日总额。
    async def closing(scope, amount, stamp):
        q = dict(quote(A, 20.01, 3333), exchange_timestamp=f"{DT1}T{stamp}+08:00",
                 amount=amount, turnover_scope=scope)
        if scope == "daily_total":
            q["turnover_published_at"] = f"{DT1}T16:29:06+08:00"
        m.ws.send(json.dumps({"type": "quotes", "items": [q], "session": "closed", "source": "QA"}))

    await closing("auction_only", 13_718_140, "15:00:02")
    await expect(p.get_by_text("竞价额 1371.8万", exact=True)).to_be_visible()
    assert not any(path.endswith("/equity-turnovers") for path in m.requests)
    toggle = p.get_by_role("button", name="查看盘后成交分项")
    await toggle.click()
    panel = p.get_by_role("region", name="盘后成交分项")
    await expect(panel).to_contain_text("1,607,370.96 元")
    await expect(panel).to_contain_text("71,886 股")
    await expect(panel).to_contain_text("披露精度 1 股 / 0.01 元")
    await expect(panel.get_by_text("无独立披露记录")).to_have_count(3)
    await panel.get_by_label("成交分项交易日").fill(DT2)
    await expect(panel).to_contain_text("该日暂无成交分项")
    await expect(panel).not_to_contain_text("1,607,370.96")
    await panel.get_by_role("button", name="最近收盘日").click()
    await expect(panel).to_contain_text("1,607,370.96 元")
    await toggle.click()
    await expect(panel).to_have_count(0)
    await closing("daily_total", 20_277_140, "15:00:02")
    await expect(p.get_by_text("全天额 2027.7万", exact=True)).to_be_visible()
    await closing("auction_only", 13_718_140, "15:01:00")
    await p.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))")
    await expect(p.get_by_text("全天额 2027.7万", exact=True)).to_be_visible()

    # Closing the socket must discard its quote and allow a newly fetched REST quote.
    await m.ws.close()
    m.px = 22
    await p.get_by_role("button", name="同步", exact=True).click()
    await expect(p.get_by_text("22.00", exact=True).first).to_be_visible()
    await expect(p.get_by_text("20.01", exact=True)).to_have_count(0)
    await expect(p.get_by_text(re.compile(r"\d{2}:\d{2}:\d{2} 实时"))).to_have_count(0)
    assert not m.errors, m.errors
    await p.close()


async def extension_catalog(b):
    """只有 REST 可用的扩展可用默认参数运行，切换到 MCP 后不应再显示该扩展。"""
    class CatalogQA(QA):
        enabled = True

        def __init__(self):
            super().__init__()
            self.calls = []

        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/mcp/status"):
                tool = {
                    "name": "typed_example", "label": "回放样本查询", "category": "samples", "builtin": False,
                    "description": "读取样本数量", "mcp_exposed": False, "read_only": True,
                    "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}},
                }
                return await r.fulfill(json={
                    "tools": [{**tool, "name": "macro_catalog", "label": "指标目录", "category": "macro",
                               "builtin": True, "mcp_exposed": True}],
                    "extension_tools": [tool] if self.enabled else [],
                    "extension_access": True, "auth_required": False,
                    "local_tools": [{**tool, "name": "local_sample", "label": "终端样本", "rest_exposed": False}],
                    "rpc_endpoint": BASE + "/api/v1/mcp/rpc", "resources": [], "prompts": [],
                })
            if path.endswith("/extensions/typed_example/read"):
                self.calls.append(r.request.post_data_json)
                return await r.fulfill(json={"ok": True, "label": "回放样本查询", "duration_ms": 4, "data": {"total": 20}})
            if path.endswith("/mcp/rpc"):
                self.errors.append("只允许 REST 的扩展被误发到 MCP")
            return await super().req(r)

    mock = CatalogQA()
    p = await mock.setup(b, "/settings?tab=openapi")
    search = p.get_by_placeholder("筛选工具名或关键词…")
    await search.fill("typed_example")
    await expect(p.get_by_text("回放样本查询", exact=True)).to_be_visible()
    await p.get_by_role("button", name="调参", exact=True).click()
    await expect(p.get_by_role("button", name="执行 MCP RPC", exact=True)).to_have_count(0)
    await p.get_by_role("button", name="执行 Open REST", exact=True).click()
    await expect(p.get_by_text('"total": 20', exact=False).first).to_be_visible()
    await p.keyboard.press("Escape")
    await p.get_by_text("MCP RPC 试调", exact=True).click()
    await expect(p.get_by_text("回放样本查询", exact=True)).to_have_count(0)
    await search.fill("macro_catalog")
    await p.get_by_role("button", name="调参", exact=True).click()
    await expect(p.get_by_role("button", name="执行 MCP RPC", exact=True)).to_be_visible()
    await p.keyboard.press("Escape")
    await p.get_by_text("仅限终端", exact=True).first.click()
    await search.fill("终端样本")
    await expect(p.get_by_text("终端样本", exact=True)).to_be_visible()
    await expect(p.get_by_role("button", name="调参", exact=True)).to_have_count(0)
    await p.get_by_text("全部工具", exact=True).click()
    await search.fill("typed_example")
    await expect(p.get_by_text("回放样本查询", exact=True)).to_be_visible()
    for enabled in (False, True):
        mock.enabled = enabled
        await p.get_by_role("button", name="刷新状态").click()
        await expect(p.get_by_text("回放样本查询", exact=True)).to_have_count(int(enabled))
    await p.set_viewport_size({"width": 390, "height": 844})
    meta = p.locator(".open-api-center .panel-head .panel-meta")
    await expect(meta).to_contain_text("1 项仅限终端")
    assert await meta.evaluate("e => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1")
    assert mock.calls == [{"arguments": {}}], mock.calls
    assert not mock.errors, mock.errors
    await p.close()


async def settings(b):
    m = QA()
    p = await m.setup(b, "/settings")
    await expect(p.get_by_text("桌面端程序自动更新", exact=True)).to_have_count(0)
    await p.get_by_text("AI 模型设置", exact=True).click()
    await expect(p.get_by_text(re.compile("^主力模型"))).to_be_visible()
    await expect(p.get_by_text("快速模型（可选）", exact=True)).to_be_visible()
    await expect(p.get_by_text(re.compile("推理模型"))).to_have_count(0)
    key = p.get_by_placeholder("Ollama 本地模型可留空")
    await expect(p.get_by_role("button", name="Magpie 快捷项")).to_have_count(0)
    await p.get_by_role("button", name="本地 Ollama", exact=True).click()
    await expect(p.locator('input[value="ollama/sample"]')).to_be_visible()
    await key.fill("FIXTURE_ONLY")
    await p.get_by_text("Qwen", exact=True).click()
    await expect(key).to_have_value("")
    async with p.expect_response(lambda r: r.url.endswith("/ai/config") and r.request.method == "PUT"):
        await p.get_by_role("button", name=re.compile("^保存配置")).click()
    body, = m.payloads("/ai/config")
    assert "reasoning_model" not in body
    assert body["default_model"] == "qwen/qwen-plus" and "api_key" not in body["direct_providers"]["qwen"], body
    assert not m.errors, m.errors
    await p.close()


async def eod_receipt(b):
    """盘后作业回执要区分本次新增、保留已有和暂缓入库的日线。"""
    ticket = {
        "job_id": "close1", "operation": "system_trigger_lake_sync_eod", "created": 1800000000,
        "title": "同步今日收盘快照", "invalidates": [], "status": "queued",
    }
    receipt = {
        "source": "fixture", "trade_date": DT1, "persisted_bars": 1, "persisted_valuations": 5588,
        "existing_bars": 5578, "corrected_turnovers": 38, "no_trade_count": 7, "invalid_bar_count": 0,
        "no_trade_note": "行情中量额均未报正值，无法确认停牌。",
        "rebased_count": 1, "rebased_symbols": ["601918.SH"],
        "reference_mismatch_count": 2, "reference_mismatch_symbols": [A, B],
    }

    class CloseQA(QA):
        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/system/lake-health"):
                return await r.fulfill(json={
                    "mature_symbols_120d": 5300, "total_symbols": 5587, "mature_ratio_pct": 94.9,
                    "gaps": [], "tables": [],
                })
            if path.endswith("/system/lake-sync-eod"):
                assert r.request.method == "POST" and r.request.headers.get("x-ap-session")
                return await r.fulfill(status=202, json=ticket)
            if path.endswith("/jobs/close1"):
                ticket["status"] = "succeeded"
                return await r.fulfill(json={**ticket, "result": {"ok": True, "result": receipt}})
            if path.endswith("/jobs"):
                return await r.fulfill(json={"items": [ticket]})
            return await super().req(r)

    mock = CloseQA()
    page = await mock.setup(b, "/settings")
    await page.get_by_text("数据源与本地数据", exact=True).click()
    await page.get_by_role("button", name="同步今日收盘快照").click()
    await expect(page.get_by_text(
        f"{DT1} 新增 1 条日线，更新 5588 条估值快照，已有 5578 条日线，其中校准 38 条量额，完成分红复权核验 1 只，无成交 7 只，昨收基准待核验 2 只",
        exact=True,
    )).to_be_visible(timeout=10000)
    assert not mock.errors, mock.errors
    await page.close()


async def desktop_updater(b):
    cors_headers = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "*",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
    }

    class DesktopQA(QA):
        async def req(self, r):
            u = urlparse(r.request.url)
            if u.scheme == "http" and u.netloc == "127.0.0.1:18000":
                if r.request.method == "OPTIONS":
                    return await r.fulfill(status=204, headers=cors_headers)
                if u.path.endswith("/system/health"):
                    return await r.fulfill(
                        headers=cors_headers,
                        json={
                            "status": "ok",
                            "app": "AlphaPulse",
                            "version": "2.0.0",
                            "session": "closed",
                            "is_trading_day": False,
                            "is_market_live": False,
                            "lake_stats": {
                                "covered_symbols": 10,
                                "daily_bar_rows": 100,
                                "index_bar_rows": 10,
                            },
                            "llm_mode": "litellm_direct",
                            "llm_default_model": "deepseek/deepseek-chat",
                            "providers": [],
                        },
                    )
                return await r.fulfill(status=503, headers=cors_headers, json={"detail": "QA503"})
            return await super().req(r)

    m = DesktopQA()
    p = await b.new_page(
        viewport={"width": 1440, "height": 930},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
    )
    m.p = p
    p.on("pageerror", lambda e: m.errors.append(str(e)[:160]))
    p.on(
        "console",
        lambda msg: (
            m.errors.append(msg.text[:160])
            if msg.type == "error"
            and "503" not in msg.text
            and "Failed to load resource" not in msg.text
            and "ERR_CONNECTION_REFUSED" not in msg.text
            else None
        ),
    )
    p.set_default_timeout(9000)
    await p.add_init_script("""
      (() => {
        const calls = [];
        window.__AP_UPD_CALLS__ = calls;
        const state = {
          current_version: "2.0.0",
          releases_url: "https://github.com/lee-lipeng/AlphaPulse/releases",
          config: {
            auto_update_enabled: false,
            skipped_version: null,
            last_checked_at: null,
          },
          phase: "idle",
          message: "",
          latest_release: null,
          downloaded_bytes: 0,
          total_bytes: 0,
          downloaded_file: null,
          sha256_verified: false,
          sha256_expected: null,
          last_error: null,
        };
        const emit = () => {
          window.dispatchEvent(new CustomEvent("alphapulse:update-state", { detail: structuredClone(state) }));
        };
        const releaseObj = {
          version: "2.1.0",
          tag_name: "v2.1.0",
          name: "AlphaPulse v2.1.0",
          body: "- 新增桌面端自动更新设置",
          published_at: "2026-12-28T01:30:00Z",
          html_url: "https://github.com/lee-lipeng/AlphaPulse/releases/tag/v2.1.0",
          asset_name: "AlphaPulse_2.1.0_x64-setup.exe",
          asset_size: 125829120,
          asset_download_url: "https://github.com/lee-lipeng/AlphaPulse/releases/download/v2.1.0/AlphaPulse_2.1.0_x64-setup.exe",
          checksums_url: "https://github.com/lee-lipeng/AlphaPulse/releases/download/v2.1.0/SHA256SUMS.txt",
        };
        window.__TAURI_INTERNALS__ = {
          invoke: async (cmd, args) => {
            calls.push({ cmd, args: args ?? null });
            if (cmd === "backend_status") {
              return { alive: true, managed: true, bundled: true, phase: "ready", message: "", endpoint: "http://127.0.0.1:18000" };
            }
            if (cmd === "window_is_maximized") return false;
            if (cmd === "desktop_update_status") return structuredClone(state);
            if (cmd === "desktop_update_set_config") {
              const turnedOn = !state.config.auto_update_enabled && Boolean(args?.autoUpdateEnabled);
              state.config.auto_update_enabled = Boolean(args?.autoUpdateEnabled);
              emit();
              if (turnedOn) {
                setTimeout(() => {
                  state.config.last_checked_at = "2026-12-28T02:00:00Z";
                  state.latest_release = structuredClone(releaseObj);
                  state.phase = "downloading";
                  state.downloaded_bytes = 62914560;
                  state.total_bytes = 125829120;
                  state.message = "正在下载 AlphaPulse_2.1.0_x64-setup.exe…";
                  emit();
                }, 40);
                setTimeout(() => {
                  state.phase = "ready";
                  state.message = "新版本 v2.1.0 安装包已就绪（SHA-256 校验通过）";
                  state.downloaded_bytes = 125829120;
                  state.total_bytes = 125829120;
                  state.downloaded_file = "C:\\\\Users\\\\Demo\\\\AppData\\\\Local\\\\AlphaPulse\\\\updates\\\\AlphaPulse_2.1.0_x64-setup.exe";
                  state.sha256_verified = true;
                  emit();
                }, 120);
              }
              return structuredClone(state);
            }
            if (cmd === "desktop_update_check") {
              state.config.last_checked_at = "2026-12-28T02:00:00Z";
              state.phase = "available";
              state.message = "发现新版本 v2.1.0";
              state.latest_release = structuredClone(releaseObj);
              emit();
              return structuredClone(state);
            }
            if (cmd === "desktop_update_download") {
              state.phase = "ready";
              state.message = "新版本 v2.1.0 安装包已就绪（SHA-256 校验通过）";
              state.downloaded_bytes = 125829120;
              state.total_bytes = 125829120;
              state.downloaded_file = "C:\\\\Users\\\\Demo\\\\AppData\\\\Local\\\\AlphaPulse\\\\updates\\\\AlphaPulse_2.1.0_x64-setup.exe";
              state.sha256_verified = true;
              emit();
              return structuredClone(state);
            }
            if (cmd === "desktop_update_install") {
              state.phase = "installing";
              state.message = "正在刷盘关闭本地后端并启动覆盖升级程序…";
              emit();
              return null;
            }
            if (cmd === "desktop_open_releases_page") return null;
            return null;
          },
        };
      })();
    """)
    await p.route("**/*", m.req)
    await p.route_web_socket("**/*", lambda ws: setattr(m, "ws", ws))
    await p.goto(BASE + "/settings")

    panel = p.locator("#desktop-update")
    await expect(panel.get_by_text("桌面端程序自动更新", exact=True)).to_be_visible()
    await expect(
        panel.get_by_text("https://github.com/lee-lipeng/AlphaPulse/releases", exact=True)
    ).to_be_visible()
    # 已移除「发现新版本时的处理方式」与「仅提醒」选项
    await expect(panel.get_by_text("发现新版本时的处理方式")).to_have_count(0)
    await expect(panel.get_by_role("radio", name="仅提醒")).to_have_count(0)

    toggle = panel.get_by_role("switch", name="开启桌面端程序自动更新")
    await expect(toggle).to_have_attribute("aria-checked", "false")
    await toggle.click()
    await expect(toggle).to_have_attribute("aria-checked", "true")

    # 开启自动更新后，后台静默检测下载，就绪后右上角提示安装
    await expect(panel.get_by_text("新版本 v2.1.0 安装包已就绪", exact=True)).to_be_visible()
    await expect(panel.get_by_text("SHA-256 校验通过", exact=True)).to_be_visible()
    install_pill = p.locator("header").get_by_role("button", name="安装 v2.1.0", exact=True)
    await expect(install_pill).to_be_visible()

    await panel.get_by_role("button", name="GitHub Releases", exact=True).click()

    # 离开设置页至首页，点击右上角「安装 v2.1.0」应弹出二次确认而不是跳转设置页，确认后直接触发安装
    await p.locator("header").get_by_role("link", name="市场总览").click()
    await expect(p).to_have_url(BASE + "/")
    await install_pill.click()
    await expect(p).to_have_url(BASE + "/")
    dialog = p.get_by_role("alertdialog")
    await expect(dialog.get_by_text("确定安装 AlphaPulse v2.1.0？", exact=True)).to_be_visible()
    await dialog.get_by_role("button", name="确定安装", exact=True).click()

    calls = await p.evaluate("() => window.__AP_UPD_CALLS__")
    open_calls = [c for c in calls if c["cmd"] == "desktop_open_releases_page"]
    assert open_calls and open_calls[-1]["args"]["url"] == "https://github.com/lee-lipeng/AlphaPulse/releases", open_calls
    set_calls = [c for c in calls if c["cmd"] == "desktop_update_set_config"]
    assert set_calls == [{"cmd": "desktop_update_set_config", "args": {"autoUpdateEnabled": True}}], set_calls
    install_calls = [c for c in calls if c["cmd"] == "desktop_update_install"]
    assert len(install_calls) == 1, install_calls
    assert not m.errors, m.errors
    await p.close()


async def mobile(b):
    for path in ["/", "/settings", "/review"]:
        m = QA()
        m.fail = True
        p = await m.setup(b, path, width=390)
        if path == "/":
            await expect(p.get_by_text("暂无法获取交易驾驶舱", exact=False)).to_be_visible()
        elif path == "/settings":
            await expect(p.get_by_role("radio", name="插件与运行状态")).to_be_visible()
        else:
            await expect(p.get_by_text("QA503", exact=True).first).to_be_visible()
        width = await p.locator("main").evaluate("(m)=>[m.clientWidth,m.scrollWidth]")
        assert width[0] == width[1], (path, width)
        assert not m.errors, m.errors
        await p.close()


async def watchlist_first_write(b):
    """首屏快照晚于分组写入返回时，新分组应立即出现且不被旧快照覆盖。"""
    started, release = asyncio.Event(), asyncio.Event()
    group = "首屏新分组"
    groups = ["自选股"]

    class WatchlistQA(QA):
        async def req(self, route):
            path = urlparse(route.request.url).path
            if path.endswith("/overview/personal"):
                snapshot = {"quote_source": "QA", "items": [], "groups": groups.copy()}
                started.set()
                await release.wait()
                return await route.fulfill(json={
                    "watchlist": snapshot, "errors": [], "portfolio": {"positions": []},
                    "logs": {"items": []}, "plan": {"items": []},
                })
            if path.endswith("/operations/watchlist_create_group"):
                groups.append(route.request.post_data_json["name"])
                return await route.fulfill(json={"created": True, "name": groups[-1], "groups": groups})
            if path.endswith("/watchlist"):
                return await route.fulfill(json={"quote_source": "QA", "items": [], "groups": groups})
            if path.endswith("/system/health"):
                return await route.fulfill(json={
                    "status": "ok", "session": "closed", "is_market_live": False, "providers": [], "lake_stats": {},
                })
            return await super().req(route)

    mock = WatchlistQA()
    page = await mock.setup(b, "/")
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        await page.get_by_role("button", name="新建分组", exact=True).click()
        await page.get_by_label("新自选分组名称").fill(group)
        await page.get_by_role("button", name="确认创建分组", exact=True).click()
        tab = page.get_by_role("button", name=f"{group} (0)", exact=True)
        await expect(tab).to_be_visible(timeout=4000)
        async with page.expect_response(lambda r: urlparse(r.url).path.endswith("/overview/personal")) as pending:
            release.set()
        stale = await (await pending.value).json()
        assert group not in stale["watchlist"]["groups"]
        await page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        await expect(tab).to_be_visible()
        assert groups == ["自选股", group]
        assert not mock.errors, mock.errors
    finally:
        release.set()
        await page.close()


async def watchlist_search(b):
    class SearchQA(QA):
        async def req(self, route):
            url = urlparse(route.request.url)
            if url.path.endswith("/watchlist") and route.request.method == "GET":
                return await route.fulfill(json={"quote_source": "QA", "items": [
                    {"id": 81, "symbol": "300750.SZ", "name": "宁德时代", "group_name": "核心观察"},
                    {"id": 82, "symbol": "600036.SH", "name": "招商银行", "group_name": "其他分组"},
                ]})
            if url.path.endswith("/watchlist") and route.request.method == "POST":
                payload = route.request.post_data_json
                self.writes.append((url.path, payload))
                return await route.fulfill(json={"id": 3, "symbol": payload["symbol"], "name": payload["name"]})
            if url.path.endswith("/watchlist/import"):
                return await route.fulfill(json={
                    "group_name": "核心观察", "parsed_count": 1, "added_count": 1, "skipped_count": 0,
                })
            if url.path.endswith("/market/search"):
                key = parse_qs(url.query).get("q", [""])[0]
                a = dict(sec(A), name="贵州茅台", pinyin_abbr="gzmt")
                bank = dict(sec(B), name="平安银行", pinyin_abbr="payh")
                index = dict(sec("000001.SH"), name="上证指数", is_index=True)
                rows = {
                    "茅台": [a], "gzmt": [a], "guizhoumaotai": [a],
                    "600519": [a], "000001": [index, bank],
                }.get(key, [])
                return await route.fulfill(json={"query": key, "items": rows})
            return await super().req(route)

    m = SearchQA()
    p = await m.setup(b, "/")
    search = p.get_by_role("combobox", name="添加自选证券", exact=True)
    add = p.get_by_role("button", name="添加", exact=True)
    await expect(p.get_by_text("自选观察", exact=True)).to_be_visible()
    await expect(p.get_by_role("row", name=re.compile("宁德时代"))).to_be_visible()
    await expect(p.get_by_role("row", name=re.compile("招商银行"))).to_be_visible()
    await expect(p.get_by_role("button", name="其他分组 (1)", exact=True)).to_be_visible()
    await p.get_by_role("button", name="其他分组 (1)", exact=True).click()
    await expect(p.get_by_role("row", name=re.compile("宁德时代"))).to_have_count(0)
    await expect(p.get_by_role("row", name=re.compile("招商银行"))).to_be_visible()
    await p.get_by_role("button", name="全部 (2)", exact=True).click()
    for fmt in ("ebk", "csv"):
        href = await p.get_by_role("link", name="." + fmt, exact=True).get_attribute("href")
        assert parse_qs(urlparse(href).query) == {"fmt": [fmt]}
    await p.get_by_role("button", name="导入", exact=True).click()
    await expect(p.get_by_placeholder("目标分组名")).to_have_count(0)
    await p.get_by_placeholder(re.compile("或直接粘贴")).fill("600519")
    await p.get_by_role("button", name="解析并导入").click()
    await expect(p.get_by_text(re.compile("自选导入完成"))).to_be_visible()
    await expect(p.get_by_role("button", name="其他分组 (1)", exact=True)).to_be_visible()
    for key in ("茅台", "gzmt", "guizhoumaotai", "600519"):
        await search.fill(key)
        await expect(p.get_by_role("option", name=re.compile("贵州茅台.*600519"))).to_be_visible()
        await expect(add).to_be_enabled()
    await search.fill("没有此股")
    await expect(p.get_by_text("没有匹配的证券", exact=True)).to_be_visible()
    await expect(add).to_be_disabled()
    assert not m.payloads("/watchlist")

    await search.fill("000001")
    await expect(p.get_by_role("option", name=re.compile("平安银行"))).to_be_visible()
    await expect(add).to_be_disabled()
    await search.press("ArrowDown")
    await search.press("ArrowDown")
    await search.press("Enter")
    await expect(search).to_have_value("平安银行 · 000001.SZ")
    async with p.expect_response(lambda r: r.url.endswith("/watchlist") and r.request.method == "POST"):
        await add.click()
    await expect(p.get_by_text(re.compile("已将.*平安银行.*加入自选"))).to_be_visible()
    await expect(p.get_by_role("button", name="其他分组 (1)", exact=True)).to_be_visible()
    assert m.payloads("/watchlist")[0] == {
        "symbol": B, "name": "平安银行", "group_name": "自选股",
    }

    await p.keyboard.press("]")
    rail = p.get_by_role("combobox", name="窄栏添加自选证券", exact=True)
    await rail.fill("gzmt")
    await p.get_by_role("option", name=re.compile("贵州茅台")).click()
    async with p.expect_response(lambda r: r.url.endswith("/watchlist") and r.request.method == "POST"):
        await p.get_by_role("button", name="窄栏加入自选").click()
    assert m.payloads("/watchlist")[1]["symbol"] == A

    await p.keyboard.press("Control+k")
    palette = p.get_by_role("dialog").get_by_role("combobox")
    await palette.fill("guizhoumaotai")
    await expect(p.get_by_role("dialog").get_by_role("option", name=re.compile("贵州茅台"))).to_be_visible()
    assert not m.errors, m.errors
    await p.close()


async def legacy_routes(b):
    routes = {
        "intraday": ("battle", "intraday"), "auction": ("battle", "auction"),
        "monitor": ("battle", "monitor"), "sentiment": ("short-term", "sentiment"),
        "linkage": ("short-term", "linkage"), "anomaly": ("short-term", "anomaly"),
        "trend": ("markets", "trend"), "national-etf": ("markets", "etf"),
        "options": ("markets", "options"), "global-macro": ("macro", "global"),
        "news": ("macro", "news"), "evolution": ("review", "evolution"),
        "notifications": ("settings", "notifications"), "agents": ("research-ai", None),
        "technical": ("stock", None), "technical/600519.SH": ("stock/600519.SH", None),
    }
    for old, (target, tab) in routes.items():
        m = QA()
        p = await m.setup(b, f"/{old}?from=bookmark", width=1280)
        await p.wait_for_url(lambda url, expected=target: urlparse(url).path == "/" + expected)
        params = parse_qs(urlparse(p.url).query)
        assert params.get("from") == ["bookmark"], p.url
        if tab:
            assert params.get("tab") == [tab], p.url
            await expect(p.get_by_role("tablist", name="工作台视图切换").get_by_role("tab", selected=True)).to_have_count(1)
        assert not m.errors, (old, m.errors)
        await p.close()


WORKSPACES = ("", "battle", "short-term", "stock", "markets", "macro", "screener", "review", "research-ai", "settings")


async def workspace_tabs(b):
    """遍历每个工作台的真实页签，检查任务抽屉打开前后的内容可见性与外层滚动。"""
    for path in WORKSPACES:
        m = QA()
        p = await m.setup(b, "/" + path, width=1440)
        main = p.locator("main").first
        await main.wait_for()
        tabs = p.get_by_role("tablist", name="工作台视图切换").get_by_role("tab")
        if path in {"battle", "short-term", "markets", "macro", "review", "settings"}:
            await tabs.first.wait_for()
        count = await tabs.count()
        trigger = p.get_by_role("button", name="任务与审批中心")
        dialog = p.get_by_role("dialog", name="任务与审批中心")
        for index in range(count or 1):
            if count:
                tab = tabs.nth(index)
                await tab.click()
                await expect(tab).to_have_attribute("aria-selected", "true")
            for opened in (False, True):
                if opened:
                    await trigger.click()
                await expect(dialog).to_be_visible(visible=opened)
                await p.wait_for_timeout(350)
                overflow = await main.evaluate("e => [e, document.documentElement].map(x => x.scrollWidth - x.clientWidth)")
                assert max(overflow) <= 1 and not m.errors, (p.url, opened, overflow, m.errors)
                if count:
                    # 连接提示可能在两次取值之间收起，两条边界需要在同一帧读取。
                    bottom, top = await tab.evaluate("""e => [
                        e.closest('[role="tablist"]').getBoundingClientRect().bottom,
                        document.querySelector('main').getBoundingClientRect().top
                    ]""")
                    assert bottom <= top, (p.url, opened, bottom, top)
                if opened:
                    await dialog.get_by_role("button", name="关闭任务中心").click()
        await p.close()


async def workspace_layers(b):
    """长列表滚动后，工作台页签、顶栏菜单和回顶按钮各自可点，Esc 只关闭最上层。"""
    class NewsQA(QA):
        count = 32

        async def req(self, route):
            path = urlparse(route.request.url).path
            if path.endswith("/system/health"):
                return await route.fulfill(json={
                    "session": "closed", "is_market_live": False, "providers": [], "lake_stats": {},
                })
            if path.endswith("/research/news"):
                return await route.fulfill(json={
                    "items": [
                        {"id": i, "title": f"快讯样本第 {i} 条", "source": "财联社电报",
                         "importance": "B", "sentiment": "neutral", "symbols": [], "themes": []}
                        for i in range(self.count, 0, -1)
                    ],
                    "updated_at": "16:50:00",
                })
            return await super().req(route)

    m = NewsQA()
    p = await m.setup(b, "/macro?tab=news", width=1440)
    main = p.locator("main")
    dock = p.get_by_role("dialog", name="任务与审批中心")
    back = p.get_by_role("button", name="回到页面顶部")
    await p.get_by_text("快讯样本第 1 条", exact=True).wait_for()
    before = await main.bounding_box()
    await main.evaluate("e => e.scrollTop = 800")
    await expect(back).to_be_visible()
    assert (await main.bounding_box())["y"] == before["y"]
    await p.get_by_role("button", name="任务与审批中心").click()
    await expect(dock).to_be_visible()
    assert await back.evaluate("""e => {
        const btn = e.getBoundingClientRect(), area = document.querySelector("main").getBoundingClientRect();
        return btn.bottom <= area.top && btn.right <= area.right;
    }""")

    for width, height in [(1440, 930), (640, 600), (390, 500)]:
        await p.set_viewport_size({"width": width, "height": height})
        if width < 768:
            assert (await dock.bounding_box())["width"] == width
        for trigger, label in [("切换终端主题皮肤与外观", "终端主题调色盘"), ("查看盘中实时预警通知", "盘中实时告警中心")]:
            button = p.get_by_role("button", name=trigger)
            menu = p.get_by_role("dialog", name=label)
            await button.click()
            await expect(menu).to_be_in_viewport(ratio=1)
            # 检查菜单左上角的实际命中元素，单看可见性无法发现被别的层盖住。
            await menu.click(position={"x": 20, "y": 16}, trial=True)
            await menu.get_by_role("button").first.click(trial=True)
            await p.keyboard.press("Escape")
            await expect(menu).to_have_count(0)
            await expect(button).to_be_focused()
            await expect(dock).to_be_visible()
    await p.keyboard.press("Escape")
    await expect(dock).to_have_count(0)
    assert await main.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    m.count += 1
    await p.keyboard.press("r")
    notice = p.get_by_role("button", name=re.compile("收到 1 条新电报"))
    await expect(notice).to_be_visible()
    assert await notice.evaluate("""e => e.getBoundingClientRect().bottom <=
        document.querySelector("main").getBoundingClientRect().top""")
    await back.click()
    await expect(notice).to_have_count(0)
    await expect(back).to_have_count(0)
    assert not m.errors, m.errors
    await p.close()


async def workspace_keyboard(b):
    """键盘切换菜单、窄屏页签和快捷导航时，焦点与浮层状态保持一致。"""
    m = QA()
    p = await m.setup(b, "/settings?tab=openapi", width=320, clock=True)
    tabs = p.get_by_role("tablist", name="工作台视图切换")
    active = tabs.get_by_role("tab", selected=True)
    await active.focus()
    for key, target in [("Home", "终端外观"), ("ArrowLeft", "开放 API"), ("ArrowRight", "终端外观"), ("End", "开放 API")]:
        await p.keyboard.press(key)
        await expect(active).to_contain_text(target)
        await expect(active).to_be_focused()
        # 字体宽度含小数，浏览器的横向滚动位置取整到像素。
        assert await active.evaluate("""e => {
            const tab = e.getBoundingClientRect(), list = e.parentElement.getBoundingClientRect();
            return tab.left >= list.left - 1 && tab.right <= list.right + 1;
        }"""), key

    await p.get_by_role("button", name="切换终端主题皮肤与外观").click()
    await p.get_by_role("button", name="查看盘中实时预警通知").press("Enter")
    await expect(p.get_by_role("dialog", name="盘中实时告警中心")).to_be_visible()
    await expect(p.get_by_role("dialog", name="终端主题调色盘")).to_have_count(0)
    await p.keyboard.press("Escape")
    await p.get_by_role("button", name="任务与审批中心").click()
    dock = p.get_by_role("dialog", name="任务与审批中心")
    await p.get_by_role("button", name="打开导航菜单").click()
    await p.keyboard.press("Escape")
    await expect(p.get_by_role("complementary", name="主工作台导航")).to_have_count(0)
    await expect(dock).to_be_visible()
    hint = p.get_by_text("直达工作台", exact=True)
    await p.keyboard.press("g")
    await expect(hint).to_be_visible()
    await p.clock.fast_forward(2500)
    await expect(hint).to_have_count(0)
    await p.keyboard.press("g")
    await p.keyboard.press("Escape")
    await expect(hint).to_have_count(0)
    await expect(dock).to_be_visible()
    assert not m.errors, m.errors
    await p.close()


async def workspaces(b):
    for path in WORKSPACES:
        m = QA()
        p = await m.setup(b, "/" + path, width=1280)
        rail = p.get_by_role("complementary", name="自选与持仓盯盘窄边栏")
        for width in (1280, 1440):
            await p.set_viewport_size({"width": width, "height": 930})
            await p.locator("main").first.wait_for()
            for opened in (False, True):
                if await rail.is_visible() != opened:
                    await p.keyboard.press("Escape")
                    await p.keyboard.press("]")
                await expect(rail).to_be_visible(visible=opened)
                await p.wait_for_timeout(450)
                overflow = await p.evaluate("() => [document.documentElement,document.querySelector('main')].map(e=>e.scrollWidth-e.clientWidth)")
                assert max(overflow) <= 1 and not m.errors, (path, width, opened, overflow, m.errors)
        await p.close()


async def job_retry_identity(b):
    """回执丢失时重试沿用提交号，服务端确认失败后重试才生成新提交号。"""
    submissions = []

    class RetryQA(QA):
        async def req(self, route):
            if urlparse(route.request.url).path.endswith("/market/auto-sync-now"):
                submissions.append(route.request.headers["x-ap-submission"])
                if len(submissions) == 1:
                    return await route.fulfill(status=503, json={"detail": "回执暂不可达"})
                return await route.fulfill(status=202, json={
                    "job_id": "sync", "operation": "market_trigger_auto_sync_now",
                    "title": "同步", "status": "failed", "error": "同步任务已终止", "invalidates": [],
                })
            return await super().req(route)

    mock = RetryQA()
    page = await mock.setup(b, "/")
    await page.get_by_text("自动补齐待更新", exact=True).first.click()
    await expect(page.get_by_text("回执暂不可达", exact=True)).to_be_visible()
    retry = page.get_by_role("button", name="重试", exact=True)
    await retry.last.click()
    await expect(page.get_by_text("同步任务已终止", exact=True).last).to_be_visible()
    async with page.expect_request("**/market/auto-sync-now*"):
        await retry.last.click()
    assert len(submissions) == 3 and submissions[0] == submissions[1] != submissions[2], submissions
    assert not mock.errors, mock.errors
    await page.close()


async def overview_budget(b):
    deck_ready = asyncio.Event()
    manual_started = asyncio.Event()
    manual_resume = asyncio.Event()
    allow_inclusive = asyncio.Event()
    scopes = []
    references = []

    def deck(max_board):
        return {
            "sentiment": {"exclude_st": True, "max_board": max_board}, "deck": {}, "indices": [],
            "alerts": [], "top_signals": [], "portfolio_summary": {"stop_warnings": [], "position_ratio_pct": 0},
            "watchlist_alerts": [],
        }

    class OverviewQA(QA):
        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/system/health"):
                # 正常首屏的请求预算包含一次健康检查，不能用默认 503 触发离线重连。
                self.requests.append(path)
                return await r.fulfill(json={
                    "status": "ok", "session": "closed", "is_market_live": False, "providers": [],
                    "lake_stats": {"covered_symbols": 100, "daily_bar_rows": 1000, "index_bar_rows": 10},
                })
            if path.endswith("/command-deck"):
                self.requests.append(path)
                if self.requests.count(path) == 1:
                    cold = deck(None)
                    cold["sentiment"]["prev_zt_premium"] = 0.27
                    return await r.fulfill(json=cold)
                manual_started.set()
                await manual_resume.wait()
                return await r.fulfill(headers={"X-AP-Result": "deck-refreshed"}, json=deck(3))
            if path.endswith("/breadth-distribution"):
                self.requests.append(path)
                flag = parse_qs(urlparse(r.request.url).query)["exclude_st"][0]
                filtered = flag == "true"
                scopes.append(flag)
                if not filtered:
                    await allow_inclusive.wait()
                return await r.fulfill(headers={"X-AP-Result": "breadth-" + flag}, json={
                    "source": "tencent", "as_of": f"{DT1} 15:00:00", "data_status": "cached",
                    "snapshot_count": 105, "exclude_st": filtered, "exclude_bse": False,
                    "st_scope": "剔除 ST" if filtered else "含 ST",
                    "excluded_st_count": 4 if filtered else 0, "excluded_bse_count": 0,
                    "no_trade_note": "行情中量额均未报正值，无法确认停牌。",
                    "no_trade_count": 1 if filtered else 2, "limit_pool_matched_count": 3,
                    "invalid_quote_count": 0,
                    "sample_count": 100 if filtered else 103, "up_count": 60 if filtered else 63,
                    "flat_count": 5, "down_count": 35,
                    "total_amount_yi": 12000, "median_pct": 0.8, "buckets": [], "limit_up_count": 2,
                    "limit_down_count": 1, "broken_board_count": 0, "big_drawdown_count": 0,
                    "yellow_white_scissors": {"yellow_line_pct": 1, "white_line_pct": 0 if filtered else None,
                                               "scissors_diff": 1 if filtered else None,
                                               "structure_label": "样本" if filtered else "上证指数行情未核实，无法比较黄白线"},
                    "crowding": {"top5_pct_turnover_share": 12.5 if filtered else None},
                })
            if path.endswith("/agents/copilot/stream"):
                references.append(r.request.post_data_json["page_state"]["result_refs"])
                events = [{"type": "meta", "run_id": "scope"}, {"type": "delta", "content": "口径已核对"},
                          {"type": "done", "mode": "function_call"}]
                return await r.fulfill(content_type="text/event-stream", body="".join(
                    "data: " + json.dumps(e) + "\n\n" for e in events))
            if path.endswith("/indices"):
                self.requests.append(path)
                return await r.fulfill(json={"items": [], "indices": [], "buckets": []})
            if path.endswith("/watchlist/dynamic-groups"):
                self.requests.append(path)
                return await r.fulfill(json={"items": []})
            if path.startswith("/api/v1/overview/"):
                self.requests.append(path)
                if path.endswith("/personal"):
                    await deck_ready.wait()
                data = {
                    "macro": {"global_anchors": [], "mapping_hints": []},
                    "global_macro": {"lake_stats": {"row_count": 0}},
                    "sync": {
                        "latest_closed_day": DT1,
                        "all_fresh": False,
                        "state": "idle",
                        "coverage": {
                            "target_date": DT1, "indices_date": "", "missing_indices": ["000300.SH"],
                            "daily_bars_full_date": DT1, "daily_bars_target_count": 100,
                            "breadth_date": DT1, "sentiment_date": DT1, "etf_date": "",
                            "options_date": "", "macro_date": "",
                        },
                    },
                } if path.endswith("market") else {
                    "logs": {"items": []}, "plan": {"items": []},
                    "portfolio": {"positions": [], "total_unrealized_pnl": 12345.67},
                    "watchlist": {"items": []}, "deck": deck(None),
                }
                return await r.fulfill(json=data)
            return await super().req(r)
    m = OverviewQA()
    p = await m.setup(b, "/", width=1280)
    try:
        await expect(p.get_by_text("正在加载驾驶舱…")).to_be_visible()
        await expect(p.get_by_text("样本成交 1.20万亿")).to_be_visible()
    finally:
        deck_ready.set()
    await expect(p.get_by_text("今日涨跌概况")).to_be_visible()
    await expect(p.locator(f'button[title*="{DT1} 缺少指数：000300.SH"]')).to_be_visible()
    await p.wait_for_timeout(1700)
    assert m.requests.count("/api/v1/system/health") == 1
    assert m.requests.count("/api/v1/watchlist/dynamic-groups") == 1, m.requests
    assert len(m.requests) <= 6 and sum("/overview/" in path for path in m.requests) == 2, m.requests
    scope = p.get_by_role("status", name="涨跌统计口径")
    await expect(scope).to_have_attribute("title", "行情中量额均未报正值，无法确认停牌。")
    await expect(scope).to_have_text("股票快照 105 只 · 剔除 ST 4 只 · 无成交 1 只 · 计入 100 只")
    await expect(p.get_by_text(f"tencent · {DT1} 15:00:00", exact=True)).to_be_visible()
    await expect(p.get_by_text("涨跌样本 100 只（剔除 ST）", exact=True)).to_be_visible()
    await expect(p.locator('button[title*="涨跌家数（剔除 ST） 涨 60"]').first).to_be_attached()
    toggle = p.get_by_role("checkbox", name="剔除 ST", exact=True)
    try:
        await toggle.uncheck()
        await expect(scope).to_contain_text("正在获取股票快照")
        await expect(p.get_by_text("涨 60 家", exact=True)).to_have_count(0)
    finally:
        allow_inclusive.set()
    await expect(scope).to_have_text("股票快照 105 只 · 无成交 2 只 · 计入 103 只")
    await expect(p.get_by_text("涨跌样本 103 只（含 ST）", exact=True)).to_be_visible()
    await expect(p.get_by_text("上证指数行情未核实，无法比较黄白线", exact=True)).to_be_visible()
    await expect(p.get_by_text("前5%拥挤度", exact=True).locator("../..")).to_contain_text("—")
    await expect(p.get_by_text("涨 63 家", exact=True)).to_be_visible()
    await expect(p.locator('button[title*="涨跌家数（含 ST） 涨 63"]').first).to_be_attached()
    await expect(p.locator('button[title*="涨跌家数（剔除 ST）"]')).to_have_count(0)
    composer = p.locator('textarea[placeholder*="可问任意"]')
    if not await composer.is_visible():
        await p.keyboard.press("Control+j")
    await composer.fill("核对含 ST 的当前样本")
    await composer.press("Enter")
    await expect(p.get_by_text("口径已核对", exact=True)).to_be_visible()
    assert references == [["breadth-false"]], references
    assert scopes == ["true", "false"], scopes
    await p.keyboard.press("Control+j")
    await expect(composer).to_be_hidden()
    # 首屏聚合和首次补取均无结果，休市时按钮与 R 仍能取回慢速情绪分项。
    endpoint = "/api/v1/market/command-deck"
    sentiment = p.locator('button[title*="短线情绪剔除 ST"]')
    await expect(sentiment).to_contain_text("+0.27%", timeout=8000)
    assert m.requests.count(endpoint) == 1
    await expect(sentiment).to_contain_text("最高 —")
    refresh = p.locator('button[title^="立即刷新当前页"]')
    try:
        await refresh.click()
        try:
            await asyncio.wait_for(manual_started.wait(), timeout=4)
        except TimeoutError:
            raise AssertionError((m.requests, m.errors)) from None
        await refresh.click()
        await p.keyboard.press("r")
        await p.wait_for_timeout(180)
        assert m.requests.count(endpoint) == 2
        assert scopes == ["true", "false", "false"], scopes
    finally:
        manual_resume.set()
    await expect(sentiment).to_contain_text("3板")
    await expect(p.get_by_text("涨 63 家", exact=True)).to_be_visible()
    await p.keyboard.press("Control+j")
    await composer.fill("核对更新后的驾驶舱与涨跌样本")
    await composer.press("Enter")
    await expect(p.get_by_text("口径已核对", exact=True)).to_have_count(2)
    assert set(references[-1]) == {"deck-refreshed", "breadth-false"}, references
    await p.keyboard.press("Control+j")
    await expect(composer).to_be_hidden()
    await p.set_viewport_size({"width": 390, "height": 800})
    await expect(p.get_by_role("radiogroup", name="首页内容切换")).to_contain_text("12345.67")
    assert await p.locator("main").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    await p.locator("main").evaluate("m => m.scrollTop = m.scrollHeight")
    back = p.get_by_role("button", name="回到页面顶部")
    await expect(back).to_be_visible()
    assert await back.evaluate("""e => {
        const m = document.querySelector("main"), btn = e.getBoundingClientRect();
        return btn.left >= m.firstElementChild.getBoundingClientRect().right &&
            btn.right <= m.getBoundingClientRect().left + m.clientWidth + 1;
    }""")
    await back.click()
    await expect(back).to_have_count(0)
    assert not m.writes, m.writes
    assert not m.errors, m.errors
    await p.close()


async def desktop_deferred_home(b):
    """桌面端延迟启动、单项重试和带缓存的断线重连。"""
    class DesktopHomeQA(QA):
        async def req(self, r):
            u = urlparse(r.request.url)
            if u.netloc != "127.0.0.1:18000":
                return await super().req(r)
            headers = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"}
            if r.request.method == "OPTIONS":
                return await r.fulfill(status=204, headers=headers)
            self.requests.append(u.path)
            if u.path.endswith("/system/health"):
                if self.fail:
                    return await r.fulfill(status=503, headers=headers, json={"detail": "重启中"})
                data = {
                    "status": "ok", "session": "closed", "is_market_live": False,
                    "providers": [], "lake_stats": {"covered_symbols": 10, "daily_bar_rows": 10},
                }
            elif u.path.endswith("/overview/personal"):
                data = {
                    "errors": ["watchlist"], "logs": {"items": []}, "plan": {"items": []},
                    "portfolio": {"positions": []},
                }
            elif u.path.endswith("/watchlist"):
                if self.requests.count(u.path) == 1:
                    return await r.fulfill(status=408, headers=headers, json={"detail": "自选查询超时"})
                data = {
                    "quote_source": "QA", "groups": ["自选股"],
                    "items": [{"id": 1, "symbol": A, "name": "TEST_A", "group_name": "自选股", "quote": quote(A, 100, 123)}],
                }
            elif u.path.endswith(("/overview/market", "/dynamic-groups", "/indices")):
                data = {"items": []}
            else:
                return await r.fulfill(status=503, headers=headers, json={"detail": "QA503"})
            return await r.fulfill(headers=headers, json=data)

    mock = DesktopHomeQA()
    page = await mock.setup(b, "/", width=1024, clock=True, init_script="""
        const started = Date.now;
        window.__TAURI_INTERNALS__ = {
          async invoke(cmd) {
            if (cmd === "backend_status") {
              if (window.restarting) return { alive: false, phase: "starting", message: "服务重启中" };
              Date.now = () => started() + 10000;
              return { alive: true, managed: true, bundled: true, phase: "ready" };
            }
            return null;
          }
        };
    """)
    try:
        failed = page.get_by_role("alert").filter(has_text="自选查询超时")
        await expect(failed).to_be_visible()
        await expect(page.get_by_text("当前分组暂无自选标的", exact=False)).to_have_count(0)
        await failed.get_by_role("button", name="重试加载").click()
        await expect(page.get_by_text(A, exact=True).first).to_be_visible()
        assert mock.requests.count("/api/v1/overview/personal") == 1, mock.requests
        assert mock.requests.count("/api/v1/watchlist") == 2, mock.requests
        # 健康查询有上次成功的缓存。再次失败时应重新探测宿主，恢复后主动刷新无轮询的分组。
        groups = "/api/v1/watchlist/dynamic-groups"
        initial = mock.requests.count(groups)
        assert initial >= 1
        mock.fail = True
        await page.evaluate("window.restarting = true")
        await page.clock.fast_forward(61_000)
        banner = page.get_by_role("status").filter(has_text="服务重启中")
        await expect(banner).to_be_visible()
        mock.fail = False
        await page.evaluate("window.restarting = false")
        async with page.expect_response(lambda r: r.request.method == "GET" and r.url.endswith(groups)):
            await page.clock.fast_forward(2_000)
        await expect(banner).to_be_hidden()
        assert mock.requests.count(groups) == initial + 1
        # 桌面最小窗口需要给原生窗口按钮留位，打开侧栏也应能完整读取自选行情。
        nav = page.locator("header nav a")
        await expect(nav).to_have_count(9)
        assert await nav.first.evaluate("a => a.parentElement.scrollWidth <= a.parentElement.clientWidth + 1")
        await page.get_by_role("button", name="任务与审批中心").click()
        await expect(page.get_by_role("dialog", name="任务与审批中心")).to_be_visible()
        table = page.locator("main table").filter(has_text="快捷操作")
        await expect(table.get_by_text(A, exact=True)).to_be_visible()
        assert await table.evaluate("""t => {
            const area = t.parentElement;
            const cells = [...t.tBodies[0].rows[0].cells].filter(c => c.offsetWidth);
            return area.scrollWidth <= area.clientWidth + 1 && cells.every((c, i) =>
                i === 0 || c.getBoundingClientRect().left >= cells[i-1].getBoundingClientRect().right - 1);
        }""")
        await check_quick_alert_keyboard(page, table)
        assert not mock.errors, mock.errors
    finally:
        await page.close()


async def check_quick_alert_keyboard(page, table):
    """键盘激活预设只填价，取消新分组和预警时依次退出，保留任务中心。"""
    writes = []
    page.on("request", lambda r: writes.append(r.method) if "/watchlist" in r.url and r.method not in ("GET", "OPTIONS") else None)
    trigger = table.get_by_role("button", name=f"快捷设预警 {A}")
    await trigger.click()
    popup = page.get_by_role("dialog", name=f"快捷设预警 {A}")
    await expect(popup).to_be_in_viewport(ratio=1)
    await popup.get_by_role("button", name="+3%", exact=True).press("Enter")
    await expect(popup.get_by_role("spinbutton").first).to_have_value("103.00")
    await popup.get_by_role("button", name="新分组").press("Enter")
    group = popup.get_by_placeholder("新分组名")
    await expect(group).to_be_focused()
    await page.keyboard.press("Escape")
    await expect(group).to_have_count(0)
    await expect(popup).to_be_visible()
    await page.keyboard.press("Escape")
    await expect(popup).to_have_count(0)
    await expect(trigger).to_be_focused()
    await expect(page.get_by_role("dialog", name="任务与审批中心")).to_be_visible()
    assert not writes, writes


async def dynamic_submission(b):
    """入队拒绝不显示已保存，落库成功之后的扫描失败也不要求用户重复订阅。"""
    class DynamicQA(QA):
        posts = 0
        details = 0
        tracked = False

        async def req(self, route):
            url = urlparse(route.request.url)
            path = url.path
            strategy = {"strategy_id": "builtin_qa", "name": "量能测试", "source": "builtin",
                        "category": "趋势", "description": "动态分组测试", "dsl": {"logic": "AND", "rules": []}}
            group = {**strategy, "group_id": "dyn_qa", "strategy_name": "量能测试",
                     "last_matched_count": 0, "last_refreshed_at": "", "universe_scope": "core"}
            ticket = {"job_id": "retry-scan", "operation": "watchlist_refresh_dynamic_group", "title": "动态分组刷新",
                      "created": 1800000000, "status": "queued", "invalidates": ["dynamic-watchlist-groups"]}
            failed = {**ticket, "status": "failed", "error": "扫描行情源暂不可用"}
            if path.endswith("/screener/strategies"):
                return await route.fulfill(json={"strategies": [strategy]})
            if path.endswith("/watchlist/dynamic-groups"):
                if route.request.method == "POST":
                    self.posts += 1
                    assert route.request.post_data_json["strategy_id"] == "builtin_qa"
                    if self.posts == 1:
                        return await route.fulfill(status=429, json={"detail": "后台队列已满，请稍后提交"})
                    return await route.fulfill(json={"group": group, "items": [], "pending_job": ticket})
                return await route.fulfill(json={"items": [group] if self.posts >= 2 else []})
            if path.endswith("/jobs/retry-scan"):
                self.details += 1
                return await route.fulfill(json=failed)
            if path.endswith("/jobs"):
                self.tracked |= "retry-scan" in parse_qs(url.query).get("tracked", [])
                return await route.fulfill(json={"items": [failed] if self.tracked else []})
            return await super().req(route)

    mock = DynamicQA()
    p = await mock.setup(b, "/screener", width=1440)
    add = p.get_by_title("将此系统模块策略添加到自选动态分组实时跟踪")
    await expect(add).to_be_attached(timeout=7000)
    if await p.get_by_role("button", name="展开模块库").is_visible():
        await p.get_by_role("button", name="展开模块库").click()
    await add.press("Enter")
    await expect(p.get_by_text("后台队列已满，请稍后提交", exact=False)).to_be_visible()
    await expect(p.get_by_text("已保存动态分组", exact=False)).to_have_count(0)
    await add.click()
    await expect(p.get_by_text("已保存动态分组「量能测试」", exact=False)).to_be_visible()
    await expect(p.get_by_text("扫描行情源暂不可用", exact=False)).to_be_visible()
    await expect(p.get_by_text("当前命中 0 只", exact=False)).to_have_count(0)
    assert mock.posts == 2 and mock.details == 0 and mock.tracked and not mock.errors, mock.errors
    await p.close()


async def factor_picker(b):
    """按代码和分组搜索，取消不改变条件，两处编排器独立使用。"""
    class PickerQA(QA):
        async def req(self, route):
            if "/research/backtest/" in urlparse(route.request.url).path:
                return await route.fulfill(json={
                    "status": "insufficient_data", "message": "离线验证请求参数",
                    "strategy_name": "试算", "cells": [], "folds": [], "equity_curve": [],
                    "trades": [], "oos_equity_curve": [],
                })
            if urlparse(route.request.url).path.endswith("/screener/strategies"):
                return await route.fulfill(json={"strategies": [], "field_catalog": [
                    {"field": "macd_hist", "label": "MACD 柱状值"},
                    {"field": "boll_v2_buy", "label": "布林顶底 2.0 · B 点 (1/0)",
                     "group": "布林顶底 2.0", "binary": True},
                    {"field": "limit_up_streak", "label": "连续收盘涨停天数", "group": "涨停与连板"},
                    {"field": "market_regime", "label": "大盘阶段", "group": "沪深 300 环境"},
                    {"field": "is_main_board", "label": "沪深主板", "binary": True},
                    {"field": "bar_count", "label": "日线根数"},
                    {"field": "amount_ma20_yi", "label": "20日均成交额"},
                ]})
            return await super().req(route)

    mock = PickerQA()
    p = await mock.setup(b, "/screener", width=1440)
    field = p.get_by_label("条件 3 因子字段", exact=True)
    await expect(field.locator("optgroup")).to_have_count(4)
    search = p.get_by_role("button", name="搜索条件 3 因子字段")
    await search.click()
    keyword = p.get_by_label("条件 3 因子字段关键词")
    await keyword.fill("不存在")
    await keyword.press("Escape")
    await expect(field).to_have_value("macd_hist")
    await search.click()
    await keyword.fill("BOLL v2 buy")
    await keyword.press("Enter")
    await expect(field).to_have_value("boll_v2_buy")
    await expect(p.get_by_label("条件 3 比较符")).to_have_value("==")
    await expect(p.get_by_label("条件 3 阈值")).to_have_value("1")
    await expect(p.get_by_text("B 点要求红柱增强", exact=False)).to_be_visible()
    await field.select_option("market_regime")
    await expect(p.get_by_label("条件 3 阈值")).to_have_value("0")
    await p.get_by_text("历史策略回测", exact=True).click()
    await expect(p.get_by_text("当前条件筛选震荡市", exact=False)).to_be_visible()
    await p.get_by_text("条件与 AI 选股", exact=True).click()
    threshold = p.get_by_label("条件 3 阈值")
    await threshold.clear()
    await expect(threshold).to_have_value("")
    await threshold.press_sequentially("-1")
    await expect(threshold).to_have_value("-1")
    await p.get_by_text("历史策略回测", exact=True).click()
    await expect(p.get_by_text("当前条件筛选弱市", exact=False)).to_be_visible()
    await p.get_by_label("指标退出条件", exact=True).select_option("boll_v2_sell")
    await expect(p.get_by_text("S 点在收盘确认", exact=False)).to_be_visible()
    await p.get_by_text("多指标综合打分", exact=True).click()
    await p.get_by_role("button", name="搜索因子字段").first.click()
    await p.get_by_label("因子字段关键词", exact=True).fill("连板")
    factor = p.get_by_label("因子字段", exact=True).first
    await factor.select_option("limit_up_streak")
    await expect(factor).to_have_value("limit_up_streak")
    await p.get_by_text("条件与 AI 选股", exact=True).click()
    await p.locator("summary").filter(has_text="历史研究案例").click()
    study = p.get_by_label("选择历史研究案例")
    load = p.get_by_role("button", name="载入条件到草稿")
    await study.select_option("D10")
    await expect(load).to_be_disabled()
    # 研究清单会随成交模型重算。逐段核对页面与同次生成的证据，避免展示其他时段的警示。
    cases = json.loads((Path(__file__).resolve().parents[1] / "src/lib/screenerStudy.json").read_text(encoding="utf-8"))
    periods = {(item["id"], row["period"]): row for item in cases for row in item["periods"]}
    async def check_period(case, key):
        current = periods[case, key]
        await expect(p.get_by_text(f"所选时段 {current['wins']}/{current['events']} 笔事件盈利", exact=False)).to_be_visible()
        await expect(p.locator("details").filter(has_text="历史研究案例").locator("dd").nth(1)).to_have_text(
            f"{current['eventWin']:.2f}%"
        )

    period = p.get_by_label("研究数据时段")
    await check_period("D10", "pit_holdout")
    await period.select_option("ths_recent")
    await check_period("D10", "ths_recent")
    await study.select_option("S_pull")
    await expect(p.get_by_text("所选时段没有平仓事件", exact=False)).to_be_visible()
    await period.select_option("pit_holdout")
    await study.select_option("B_second")
    await check_period("B_second", "pit_holdout")
    await expect(load).to_be_enabled()
    await load.click()
    await expect(p.get_by_label("条件 4 因子字段", exact=True)).to_have_value("limit_up_streak")
    await expect(p.get_by_label("条件 4 阈值", exact=True)).to_have_value("2")
    await expect(p.get_by_label("自定义策略名称", exact=True)).to_have_value("短线 · 二连板")
    await p.get_by_label("条件 4 阈值", exact=True).fill("5")
    await load.click()
    await expect(p.get_by_label("条件 4 阈值", exact=True)).to_have_value("2")
    await p.get_by_text("历史策略回测", exact=True).click()
    await p.get_by_label("开启全球 VIX 与情绪跨市场宏观闸门").click()
    async with p.expect_request("**/backtest/run") as req:
        await p.get_by_role("button", name="本地固定持有试算").click()
    fixed = (await req.value).post_data_json
    assert fixed["fixed_horizon_only"] and fixed["max_hold_days"] == 2 and fixed["max_positions"] == 10
    assert not fixed["use_market_gate"] and not fixed["use_macro_vix_gate"]
    for tab, endpoint, action in (
        (None, "run", "运行回测"),
        ("参数热力图", "heatmap", "扫描网格"),
        ("Walk-Forward", "walk-forward", "样本外验证"),
    ):
        if tab:
            await p.get_by_text(tab, exact=True).click()
        async with p.expect_request("**/backtest/" + endpoint) as req:
            await p.get_by_role("button", name=action, exact=True).click()
        payload = (await req.value).post_data_json
        assert payload["use_market_gate"] and payload["use_macro_vix_gate"]
        assert not payload.get("fixed_horizon_only")
    assert not mock.errors, mock.errors
    await p.close()


async def plugin_rescan(b):
    """插件重复扫描不能带入旧草稿，切回条件后不沿用插件结果。"""
    class PluginQA(QA):
        async def req(self, route):
            path = urlparse(route.request.url).path
            if path.endswith("/screener/strategies"):
                return await route.fulfill(json={
                    "strategies": [
                        {"strategy_id": "builtin_right_ma_bull", "source": "builtin", "name": "默认选股",
                         "category": "测试", "description": "参考", "dsl": {"logic": "AND", "rules": [
                             {"field": "macd_hist", "op": ">", "value": 0},
                         ]}},
                        {"strategy_id": "plugin_bb", "source": "plugin", "name": "测试策略插件",
                         "category": "测试", "description": "插件扫描", "dsl": None},
                    ],
                    "field_catalog": [{"field": "macd_hist", "label": "MACD 柱状值"}],
                })
            if path.endswith("/screener/run"):
                sid = route.request.post_data_json.get("strategy_id")
                plugin = sid == "plugin_bb"
                return await route.fulfill(json={
                    "strategy_id": sid or "adhoc_dsl", "matches": [],
                    "strategy_name": "测试策略插件" if plugin else "普通条件",
                    "scanned_count": 33, "matched_count": 0, "as_of": DT1 if plugin else DT2,
                })
            return await super().req(route)

    mock = PluginQA()
    page = await mock.setup(b, "/screener", width=1440)
    # 页面首次挂载会自动请求默认策略，先等它完成，再监听两次插件请求。
    await expect(page.get_by_text(f"行情日 {DT2}", exact=True)).to_be_visible()
    await page.get_by_label("条件 1 阈值", exact=True).fill("3")
    await expect(page.get_by_text(f"行情日 {DT2}", exact=True)).to_have_count(0)
    for button in (page.get_by_text("测试策略插件", exact=True).first,
                   page.get_by_role("button", name="立即扫描", exact=True)):
        async with page.expect_request("**/screener/run") as request:
            await button.click()
        body = (await request.value).post_data_json
        assert body.get("strategy_id") == "plugin_bb" and not body.get("dsl")
        await expect(page.get_by_text(f"行情日 {DT1}", exact=True)).to_be_visible()
    await page.get_by_role("button", name="返回条件草稿", exact=True).click()
    await expect(page.get_by_text(f"行情日 {DT1}", exact=True)).to_have_count(0)
    await expect(page.get_by_label("条件 1 阈值", exact=True)).to_have_value("3")
    async with page.expect_request("**/screener/run") as request:
        await page.get_by_role("button", name="立即扫描", exact=True).click()
    body = (await request.value).post_data_json
    assert not body.get("strategy_id") and body["dsl"]["rules"][0]["value"] == 3
    await expect(page.get_by_text(f"行情日 {DT2}", exact=True)).to_be_visible()
    assert not mock.errors, mock.errors
    await page.close()


async def virtual_screener(b):
    class ScreenerQA(QA):
        async def req(self, route):
            path = urlparse(route.request.url).path
            if path.endswith("/screener/strategies"):
                return await route.fulfill(json={"strategies": []})
            ticket = {"job_id": "scan", "operation": "research_run_screener", "status": "queued", "invalidates":["screener"],"title":"选股扫描"}
            if path.endswith("/screener/run"):
                assert route.request.method == "POST" and route.request.headers["x-ap-submission"]
                return await route.fulfill(status=202,json=ticket)
            if path.endswith("/jobs/scan"):
                rows = [{"symbol": f"{600000+i}.SH", "name": f"样本{i}", "price": 10, "pct_chg": 1, "reasons": [],
                             "volume_ratio": 1, "ret_20d": 1, "bias20": 1, "rsi14": 45, "score": 100-i/10} for i in range(500)]
                return await route.fulfill(json={**ticket,"status":"succeeded","result":{"matches": rows, "matched_count": 500, "scanned_count": 500,
                                                     "strategy_name": "本地测试", "strategy_id": "test", "as_of": DT1}})
            return await super().req(route)
    m = ScreenerQA()
    p = await m.setup(b, "/screener", width=1440)
    # 等待模板请求完成和离线状态栏挂载，避免按下与松开鼠标之间按钮被布局位移。
    await expect(p.get_by_text("个人专属 · 0 套", exact=True)).to_be_visible()
    await expect(p.get_by_text("无法连接本地后端 API", exact=False)).to_be_visible()
    async with p.expect_response(lambda r: urlparse(r.url).path.endswith("/screener/run"), timeout=20000) as scan:
        await p.get_by_role("button", name="按当前条件扫描").press("Enter")
    response = await scan.value
    assert response.status == 202 and (await response.json())["job_id"] == "scan"
    table = p.locator("table[aria-rowcount='501']")
    await table.wait_for()
    await expect(p.get_by_text(f"行情日 {DT1}", exact=True)).to_be_visible()
    assert 0 < await table.locator("tbody tr[aria-rowindex]").count() < 60
    first = table.locator("tr[aria-rowindex='2']")
    await first.focus()
    await p.keyboard.press("ArrowDown")
    await expect(table.locator("tr[aria-rowindex='3']")).to_be_focused()
    await table.evaluate("el => el.parentElement.scrollTop = el.parentElement.scrollHeight")
    await expect(table.locator("tr[aria-rowindex='501']")).to_be_visible()
    assert not m.errors, m.errors
    await p.close()


async def live_alerts_detail(b):
    cn_now = datetime.now(timezone(timedelta(hours=8))).replace(hour=10, minute=58, second=5, microsecond=0)
    t1 = cn_now.astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
    t2 = (cn_now - timedelta(minutes=3)).astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
    t3 = (cn_now - timedelta(minutes=7)).astimezone(UTC).replace(tzinfo=None).isoformat(timespec="seconds")

    class AlertsQA(QA):
        async def req(self, route):
            path = urlparse(route.request.url).path
            if path.endswith("/notify/logs"):
                return await route.fulfill(
                    json={
                        "items": [
                            {
                                "id": 103,
                                "channel_name": "站内实时提醒",
                                "channel_type": "in_app",
                                "topic": "news.breaking_s",
                                "priority": "P0",
                                "title": "突发S级催化：期货盯盘神器专属文章（第一条极长标题测试截断后弹窗显示全文）",
                                "summary": "第一条摘要内容预览……",
                                "markdown_body": "- **来源**：财联社电报\n- **关联标的**：600519.SH\n\n### 第一条完整标题\n\n第一条完整未截断正文标记 ALPHA_FULL_BODY_1",
                                "metrics": [
                                    {"label": "来源", "value": "财联社电报", "trend": "warn"},
                                    {"label": "题材", "value": "宏观利率", "trend": "up"},
                                ],
                                "tags": ["突发催化", "宏观利率"],
                                "action_url": "http://localhost:5173/news",
                                "action_label": "查看突发催化与联动前排",
                                "status": "success",
                                "error_message": "",
                                "created_at": t1,
                            },
                            {
                                "id": 102,
                                "channel_name": "站内实时提醒",
                                "channel_type": "in_app",
                                "topic": "news.breaking_s",
                                "priority": "P0",
                                "title": "突发S级催化：期货盯盘神器专属文章（第二条同组折叠告警测试）",
                                "summary": "第二条摘要内容预览……",
                                "markdown_body": "第二条完整未截断正文标记 BETA_FULL_BODY_2",
                                "metrics": [{"label": "来源", "value": "金十数据", "trend": "warn"}],
                                "tags": ["突发催化"],
                                "action_url": "http://localhost:5173/news",
                                "action_label": "查看突发催化与联动前排",
                                "status": "success",
                                "error_message": "",
                                "created_at": t2,
                            },
                            {
                                "id": 101,
                                "channel_name": "站内实时提醒",
                                "channel_type": "in_app",
                                "topic": "macro.black_swan",
                                "priority": "P0",
                                "title": "🌍 全球宏观黑天鹅预警：全链路跨市场系统性避险",
                                "summary": "跨层系统性避险（红线：多维跨层复合红线）",
                                "markdown_body": "**跨市场影响与应对**：建议收紧高 Beta 敞口 GAMMA_MACRO_BODY",
                                "metrics": [{"label": "全球风险温度", "value": "82/100", "trend": "down"}],
                                "tags": ["全球宏观", "黑天鹅预警"],
                                "action_url": "http://localhost:5173/global-macro",
                                "action_label": "打开全球宏观分析驾驶舱",
                                "status": "success",
                                "error_message": "",
                                "created_at": t3,
                            },
                        ]
                    }
                )
            return await super().req(route)

    m = AlertsQA()
    p = await m.setup(b, "/", width=1440)
    bell = p.get_by_role("button", name="查看盘中实时预警通知")
    await bell.click()
    pop = p.get_by_role("dialog", name="盘中实时告警中心")
    await expect(pop).to_be_visible()
    await expect(pop.get_by_text("实时告警流 (3)")).to_be_visible()
    await expect(pop.get_by_text("×2")).to_be_visible()

    # 点击折叠告警项，弹出完整详情弹窗（且不被 TopBar 裁切）
    await pop.get_by_role("button", name=re.compile("期货盯盘神器专属文章")).click()
    modal = p.get_by_role("dialog", name="实时告警完整详情")
    await expect(modal).to_be_visible()
    box = await modal.bounding_box()
    assert box is not None and box["height"] > 240, box
    await expect(modal.get_by_text("ALPHA_FULL_BODY_1", exact=False)).to_be_visible()
    await expect(modal.get_by_text("同组共 2 条")).to_be_visible()

    # 切换至同组第 2 条告警
    await modal.get_by_role("button", name=re.compile(r"^#2")).click()
    await expect(modal.get_by_text("BETA_FULL_BODY_2", exact=False)).to_be_visible()

    # Esc 关闭详情弹窗
    await p.keyboard.press("Escape")
    await expect(modal).to_be_hidden()

    # 点击另一条宏观黑天鹅告警并通过底栏按钮跳转
    await bell.click()
    await pop.get_by_role("button", name=re.compile("全球宏观黑天鹅预警")).click()
    await expect(modal).to_be_visible()
    await expect(modal.get_by_text("GAMMA_MACRO_BODY", exact=False)).to_be_visible()
    await modal.get_by_role("button", name="打开全球宏观分析驾驶舱").click()
    await expect(modal).to_be_hidden()
    await expect(p).to_have_url(re.compile(r"/macro\?tab=global"))
    assert not m.errors, m.errors
    await p.close()


async def assistant_operations(b):
    """覆盖指标历史、草案改参、确认与客户端刷新。"""
    class OperationsQA(QA):
        def __init__(self):
            super().__init__()
            self.decisions = []
            self.card_reads = 0
            self.session = ""
            self.card = {"card_id": "draft1", "title": "调整自选证券价格预警", "status": "pending",
                         "expires": 4102444800, "revision": 1, "invalidates": ["watchlist"],
                         "changes": {"target": "成长组 · 600519.SH", "fields": {
                             "alert_above": {"label": "预警上限", "before": None, "after": 11, "changed": True,
                                             "editable": True, "kind": "number", "nullable": True},
                             "note": {"label": "备注", "before": "原文", "after": "待清空", "changed": True,
                                      "editable": True, "kind": "text", "nullable": False},
                             "scope": {"label": "股票池", "before": "core", "after": "lake", "changed": True,
                                       "editable": True, "kind": "text", "nullable": True, "allow_blank": False,
                                       "choices": ["core", "watchlist", "lake"]},
                             "symbol": {"label": "证券", "before": None, "after": A, "changed": True,
                                        "editable": False, "kind": "text", "nullable": False},
                         }}}

        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/operations/macro_catalog"):
                return await r.fulfill(json={"count": 1, "items": [{"series_id": "DEMO", "name": "样例指标"}]})
            if path.endswith("/operations/macro_history"):
                assert r.request.post_data_json == {"series_id": "DEMO", "limit": 100}
                return await r.fulfill(json={"series_id": "DEMO", "name": "样例指标", "frequency": "daily",
                    "unit": "%", "coverage": "partial", "sample_count": 1,
                    "points": [{"obs_date": "2026-12-21", "release_date": "2026-12-23", "source": "样例来源", "value": 3.2}]})
            if path.endswith("/agents/copilot/stream"):
                self.session = r.request.headers["x-ap-session"]
                events = [{"type": "meta", "run_id": "test"}, {"type": "delta", "content": "请核对差异"},
                          {"type":"view.suggested","view":"review","expires":4102444800},{"type": "action.pending", "card_id": self.card["card_id"], "expires": self.card["expires"]}, {"type": "done", "mode": "function_call"}]
                return await r.fulfill(content_type="text/event-stream", body="".join(
                    "data: " + json.dumps(e) + "\n\n" for e in events))
            if "/actions/draft1" in path:
                self.card_reads += 1
                assert r.request.headers["x-ap-session"] == self.session
                if r.request.method == "POST":
                    data = r.request.post_data_json
                    self.decisions.append(data)
                    if path.endswith("/revise"):
                        self.card["revision"] += 1
                        for key, value in data["changes"].items():
                            self.card["changes"]["fields"][key]["after"] = value
                    elif path.endswith("/confirm"):
                        assert r.request.headers["x-ap-approval"] == "approval-3"
                        self.card["status"] = "committed"
                return await r.fulfill(json={**self.card,"approval": "approval-"+str(self.card["revision"])})
            return await super().req(r)

    mock = OperationsQA()
    p = await mock.setup(b, "/macro")
    await p.get_by_text("指标历史与发布日期", exact=True).click()
    await expect(p.get_by_text("样例来源", exact=True)).to_be_visible()
    composer = p.locator('textarea[placeholder*="可问任意"]')
    if not await composer.is_visible():
        await p.keyboard.press("Control+j")
    await composer.fill("调整成长组预警上限")
    await composer.press("Enter")
    await expect(p.get_by_role("button",name="前往复盘与进化")).to_be_visible()
    await expect(p.get_by_label("证券", exact=True)).to_have_count(0)
    scope = p.get_by_role("combobox", name="股票池")
    await expect(scope).to_have_value("lake")
    await scope.select_option("watchlist")
    await p.get_by_label("预警上限", exact=True).fill("")
    await p.get_by_label("备注", exact=True).fill("")
    await p.get_by_role("button", name="更新预览", exact=True).click()
    await expect(p.get_by_text("版本 2", exact=True)).to_be_visible()
    await p.get_by_label("预警上限", exact=True).fill("12")
    await p.get_by_role("button", name="更新预览", exact=True).click()
    await p.get_by_role("button", name="确认提交", exact=True).click()
    await expect(p.get_by_text("已提交", exact=True)).to_be_visible()
    assert mock.decisions == [
        {"revision": 1, "changes": {"alert_above": None, "note": "", "scope": "watchlist"}},
        {"revision": 2, "changes": {"alert_above": 12}}, {"revision": 3},
    ]
    await p.wait_for_function("""() => sessionStorage.getItem("alphapulse.v1.copilot.drafts")?.includes("draft1")""")
    persisted = await p.evaluate("""() => localStorage.getItem("alphapulse.v1.copilot.sessions.v1")""")
    assert mock.session not in persisted and "draft1" not in persisted and "approval-3" not in persisted
    await p.reload()
    await expect(p.get_by_text("指标历史与发布日期", exact=True)).to_be_visible()
    if not await composer.is_visible():
        await p.keyboard.press("Control+j")
    await expect(p.get_by_text("已提交", exact=True)).to_be_visible()
    reads = mock.card_reads
    await p.evaluate("sessionStorage.clear()")
    await p.reload()
    await expect(p.get_by_text("指标历史与发布日期", exact=True)).to_be_visible()
    if not await composer.is_visible():
        await p.keyboard.press("Control+j")
    await expect(p.get_by_text("历史草案已过期或属于其他会话", exact=False)).to_be_visible()
    assert mock.card_reads == reads
    await expect(p.get_by_role("button", name="确认提交", exact=True)).to_have_count(0)
    assert not mock.errors, mock.errors
    await p.close()


async def assistant_reference_refresh(b):
    """页面连续刷新后，问答只使用最近一次响应授权的引用，包括值未改变的情况。"""
    class RefQA(QA):
        def __init__(self):
            super().__init__()
            self.reads = 0
            self.refs = []

        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/operations/macro_catalog"):
                return await r.fulfill(json={"count": 1, "items": [{"series_id": "DEMO", "name": "样例"}]})
            if path.endswith("/operations/macro_history"):
                self.reads += 1
                headers = {"X-AP-Result": f"snapshot-{self.reads}"} if self.reads <= 3 else {}
                return await r.fulfill(headers=headers, json={
                    "series_id": "DEMO", "name": "样例", "frequency": "daily", "unit": "%",
                    "coverage": "partial", "sample_count": 1, "points": [{
                        "obs_date": DT1, "release_date": DT1, "source": "初值" if self.reads < 3 else "修正值",
                        "value": 2 if self.reads < 3 else 3,
                    }],
                })
            if path.endswith("/agents/copilot/stream"):
                self.refs.append(r.request.post_data_json["page_state"]["result_refs"])
                events = [{"type": "meta", "run_id": f"ref-{self.reads}"},
                          {"type": "delta", "content": f"回读完成第{self.reads}次"},
                          {"type": "done", "mode": "function_call"}]
                return await r.fulfill(content_type="text/event-stream", body="".join(
                    "data: " + json.dumps(e) + "\n\n" for e in events))
            return await super().req(r)

    mock = RefQA()
    p = await mock.setup(b, "/macro", clock=True)
    toggle = p.get_by_text("指标历史与发布日期", exact=True)
    for attempt in range(1, 5):
        if attempt > 1:
            await toggle.click()
            await expect(p.get_by_label("宏观指标", exact=True)).to_be_hidden()
            await p.clock.fast_forward(31_000)
        async with p.expect_response(lambda r: r.url.endswith("/operations/macro_history")):
            await toggle.click()
        await expect(p.get_by_text("初值" if attempt < 3 else "修正值", exact=True)).to_be_visible()
        composer = p.locator('textarea[placeholder*="可问任意"]')
        if not await composer.is_visible():
            await p.keyboard.press("Control+j")
        await composer.fill(f"读取样例第{attempt}次")
        await composer.press("Enter")
        await expect(p.get_by_text(f"回读完成第{attempt}次", exact=True)).to_be_visible()
        await p.keyboard.press("Control+j")
    assert mock.refs == [["snapshot-1"], ["snapshot-2"], ["snapshot-3"], []], mock.refs
    assert not mock.errors, mock.errors
    await p.close()


async def operation_center(b):
    class JobQA(QA):
        def __init__(self):
            super().__init__()
            self.first = {"job_id": "ticket1", "operation": "example", "title": "批量扫描",
                          "created": 1800000000, "status": "queued", "invalidates": []}
            self.second = {**self.first, "job_id": "ticket2", "title": "策略回测", "status": "succeeded"}

        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/actions"):
                return await r.fulfill(json={"items": [], "events": []})
            if path.endswith("/jobs"):
                return await r.fulfill(json={"items": [self.first, self.second]})
            if path.endswith("/jobs/ticket1/cancel"):
                assert r.request.method == "POST" and r.request.headers.get("x-ap-session")
                self.first["status"] = "cancelled"
                return await r.fulfill(json=self.first)
            if path.endswith("/jobs/ticket2"):
                return await r.fulfill(json={
                    **self.second, "result": {"样本数": 628, "updated": 99, "result": {"updated": 6}},
                })
            return await super().req(r)

    mock = JobQA()
    p = await mock.setup(b, "/")
    await p.get_by_role("button",name="任务与审批中心").click()
    dialog = p.get_by_role("dialog",name="任务与审批中心")
    await dialog.get_by_role("button", name="取消排队").click()
    await expect(dialog.get_by_text("已取消",exact=True)).to_be_visible()
    await dialog.get_by_role("button",name="查看结果").click()
    await expect(dialog.get_by_text("样本数",exact=False)).to_be_visible()
    await expect(dialog.get_by_text("更新数量", exact=True)).to_have_count(1)
    await expect(dialog.get_by_text("更新数量", exact=True).locator("..")).to_contain_text("6")
    await expect(dialog.get_by_text("99", exact=True)).to_have_count(0)
    await p.keyboard.press("Escape")
    await expect(dialog).to_be_hidden()
    assert not mock.errors, mock.errors
    await p.close()


async def operation_resume(b):
    """重载前的后台任务离开最近一页，仍要回读一次终态，处理已经失效的编号并停止轮询。"""
    class ResumeQA(QA):
        def __init__(self):
            super().__init__()
            self.resumed = False
            self.polls = []

        async def req(self, r):
            url = urlparse(r.request.url)
            if url.path.endswith("/actions"):
                return await r.fulfill(json={"items": [], "events": []})
            if url.path.endswith("/jobs"):
                tracked = parse_qs(url.query).get("tracked", [])
                self.polls.append(tracked)
                item = {"job_id": "long-task", "operation": "example", "title": "批量扫描",
                        "created": 1800000000, "status": "running", "invalidates": ["watchlist"]}
                if not self.resumed:
                    return await r.fulfill(json={"items": [item, {**item, "job_id": "gone"}]})
                rows = [{**item, "status": "failed", "error": "扫描未完成，请核实数据源"}] if "long-task" in tracked else []
                return await r.fulfill(json={"items": rows})
            return await super().req(r)

    mock = ResumeQA()
    p = await mock.setup(b, "/", clock=True)
    await p.get_by_role("button", name="任务与审批中心").click()
    dialog = p.get_by_role("dialog", name="任务与审批中心")
    await expect(dialog.get_by_text("后台任务 · 2 项进行中", exact=True)).to_be_visible()
    await p.keyboard.press("Escape")
    await expect(dialog).to_be_hidden()
    mock.resumed = True
    await p.reload()
    await expect(p.get_by_text("扫描未完成，请核实数据源", exact=True)).to_be_visible(timeout=4500)
    assert set(mock.polls[-1]) == {"long-task", "gone"}, mock.polls
    assert await p.evaluate("sessionStorage.getItem('alphapulse.v1.pendingJobs')") is None
    n = len(mock.polls)
    await p.clock.fast_forward(8_000)
    await p.wait_for_timeout(150)
    assert len(mock.polls) == n, mock.polls
    assert not mock.errors, mock.errors
    await p.close()


async def operation_pagination(b):
    """三块列表各自翻页，刷新总数后自动归位。切换停靠栏时不丢失调宽设置。"""
    class HistoryQA(QA):
        job_total = 8
        expires = datetime.now(UTC).timestamp() + 900

        def card(self, i):
            return {
                "card_id": f"draft{i}", "revision": 1, "title": f"修改自选 {i}",
                "operation": "watchlist_change", "status": "pending", "expires": self.expires,
                "changes": {"target": "自选分组", "fields": {"name": {
                    "label": f"分组名称{i}", "before": "旧分组", "after": "新分组",
                    "kind": "text", "editable": True, "changed": True,
                }}}, "invalidates": ["watchlist"],
            }

        async def req(self, r):
            url = urlparse(r.request.url)
            qs = parse_qs(url.query)

            def section(total, prefix=""):
                size = int(qs.get(prefix + "size" if prefix else "page_size", ["20"])[0])
                start = (int(qs.get(prefix + "page", ["1"])[0]) - 1) * size
                return range(start + 1, min(start + size, total) + 1)

            row = {"operation": "internal_update", "created": 1800000000, "invalidates": ["watchlist"]}
            if url.path.endswith("/actions"):
                return await r.fulfill(json={
                    "items": [self.card(i) for i in section(5, "approval_")], "approval_total": 5,
                    "events": [{**row, "id": i, "title": "internal_update" if i == 2 else f"更新记录 {i}",
                                "status": "committed"} for i in section(15, "event_")], "event_total": 15,
                })
            if "/actions/draft" in url.path:
                return await r.fulfill(json=self.card(int(url.path.split("draft")[-1])))
            if url.path.endswith("/jobs"):
                return await r.fulfill(json={
                    "items": [{**row, "job_id": f"job{i}", "title": f"任务示例 {i}", "status": "succeeded"}
                              for i in section(self.job_total)], "total": self.job_total, "tracking": [],
                })
            return await super().req(r)

    m = HistoryQA()
    p = await m.setup(b, "/settings")
    trigger = p.get_by_role("button", name="任务与审批中心")
    await trigger.click()
    dialog = p.get_by_role("dialog", name="任务与审批中心")
    handle = p.get_by_role("separator", name="拖拽调节任务与审批中心宽度")
    before = await handle.bounding_box()
    x, y = before["x"] + before["width"] / 2, before["y"] + 100
    await p.mouse.move(x, y)
    await p.mouse.down()
    await p.mouse.move(x - 55, y, steps=6)
    await p.mouse.up()
    after = await handle.bounding_box()
    assert after["x"] < before["x"] - 40, (before, after)

    draft = dialog.get_by_label("分组名称1")
    await draft.fill("未提交的修改")
    await expect(dialog.get_by_text("更新记录 1", exact=True)).to_be_visible()
    await expect(dialog).not_to_contain_text("internal_update")
    await dialog.get_by_role("button", name="操作记录下一页").click()
    await expect(dialog.get_by_text("更新记录 6", exact=True)).to_be_visible()
    await expect(draft).to_have_value("未提交的修改")
    await dialog.get_by_role("button", name="后台任务下一页").click()
    await expect(dialog.get_by_text("任务示例 4", exact=True)).to_be_visible()
    await dialog.get_by_role("button", name="待审批下一页").click()
    await expect(dialog.get_by_label("分组名称3")).to_be_visible()
    await expect(dialog.get_by_text("更新记录 6", exact=True)).to_be_visible()
    m.job_total = 2
    await dialog.get_by_role("button", name="刷新任务").click()
    await expect(dialog.get_by_text("任务示例 1", exact=True)).to_be_visible()
    await expect(dialog.get_by_role("navigation", name="后台任务分页")).to_have_count(0)
    for tab, target in (("待审批", "修改自选 5"), ("操作记录", "更新记录 13")):
        await dialog.get_by_role("tab", name=re.compile("^" + tab)).click()
        await dialog.get_by_role("button", name=tab + "下一页").click()
        await expect(dialog.get_by_text(target, exact=True)).to_be_visible()

    watch = p.get_by_role("separator", name="拖拽调节自选个股栏宽度")
    await p.get_by_role("button", name="展开/收起自选与持仓").click()
    await expect(watch).to_be_visible()
    await expect(dialog).to_be_hidden()
    await trigger.click()
    await expect(watch).to_be_hidden()
    await expect(handle).to_be_visible()
    assert abs((await handle.bounding_box())["x"] - after["x"]) < 2
    await handle.press("ArrowRight")
    assert (await handle.bounding_box())["x"] > after["x"]
    await handle.dblclick()
    assert abs((await handle.bounding_box())["x"] - before["x"]) < 2
    await p.set_viewport_size({"width": 390, "height": 844})
    await expect(handle).to_be_hidden()
    assert (await dialog.bounding_box())["width"] >= 388
    await p.keyboard.press("Escape")
    await expect(dialog).to_be_hidden()
    await expect(watch).to_be_hidden()
    assert not m.errors, m.errors
    await p.close()


async def sector_timeline(b):
    """首次分钟源空响应、手动补取、两个分时页签和跨日失效。"""
    class TimelineQA(QA):
        day = DT1
        calls = 0

        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/intraday/sector-radar"):
                return await r.fulfill(json={
                    "trade_date": self.day, "session": "closed", "flow_source": "sina_industry",
                    "timeline_points_count": 1, "attack_sectors": [], "retreat_sectors": [],
                    "hot_rank_top": [], "hot_rank_surges": [], "auction_sector_matrix": [], "seesaw_pairs": [],
                    "sector_race_series": [{
                        "theme": theme, "side": "attack" if i < 5 else "retreat",
                        "latest_pct": 1.5, "latest_net_yi": 2.4,
                        "points": [{"tick_time": "15:00", "avg_pct": 1.5, "main_net_yi": 2.4, "limit_up_count": 0}],
                    } for i, theme in enumerate(
                        ["电子信息", "国防军工", "军工航天", "新能源装备", "计算机", "通信", "金融行业", "农林牧渔"]
                    )],
                    "sentiment_intraday_curve": [{
                        "trade_date": self.day, "tick_time": "15:00", "stage": "震荡", "score": 46,
                        "limit_up_count": 5, "limit_down_count": 2, "broken_rate": 12, "up_ratio": 50,
                    }],
                })
            if path.endswith("/intraday/sector-minute-samples"):
                self.calls += 1
                if self.calls == 1:
                    return await r.fulfill(json={"trade_date": DT1, "sectors": [], "breadth": []})
                # 换日后有意返回旧日样本，防止界面把昨天的数据接到今日实采上。
                times = ["11:30", "13:00", "13:01"]
                return await r.fulfill(json={
                    "trade_date": DT1,
                    "sectors": [{"theme": "电子信息", "source": "members", "symbols": [A, B],
                                 "points": [{"tick_time": t, "avg_pct": i} for i, t in enumerate(times)]}],
                    "breadth": [{"tick_time": t, "up_ratio": 50, "median_pct": i, "count": 2}
                                for i, t in enumerate(times)],
                })
            if path.endswith("/intraday/batch-1m"):
                return await r.fulfill(json={"series": {}, "index_curve": []})
            if path.endswith("/intraday/compare-groups"):
                return await r.fulfill(json={"groups": []})
            return await super().req(r)

    m = TimelineQA()
    p = await m.setup(b, "/short-term?tab=linkage", width=1920)
    await expect(p.get_by_text("当前只有板块快照", exact=False)).to_be_visible()
    refresh = p.get_by_role("button", name="刷新", exact=True)
    await refresh.click()
    await expect(p.get_by_text("等权涨跌幅", exact=False)).to_be_visible()
    await expect(p.get_by_role("img", name="板块分时涨跌幅").locator("canvas").first).to_be_visible()
    legend = p.get_by_role("group", name="板块分时图例")
    await expect(legend.get_by_role("button")).to_have_count(8)
    for width in (1920, 390):
        await p.set_viewport_size({"width": width, "height": 900})
        assert await legend.evaluate("""e => Array.from(e.children).every(b =>
            b.scrollWidth <= b.clientWidth + 1 && b.scrollHeight <= b.clientHeight + 1 &&
            b.getBoundingClientRect().right <= e.getBoundingClientRect().right + 1)""")
    toggle = legend.get_by_role("button", name=re.compile("国防军工"))
    await toggle.click()
    await expect(toggle).to_have_attribute("aria-pressed", "false")
    await toggle.click()
    await expect(toggle).to_have_attribute("aria-pressed", "true")
    await p.set_viewport_size({"width": 1920, "height": 930})
    await p.get_by_text("盘中情绪微观轨", exact=True).click()
    await expect(p.get_by_role("img", name="盘中情绪分时走势").locator("canvas").first).to_be_visible()
    await expect(p.get_by_text("去重后的 2 只成分股样本", exact=False)).to_be_visible()
    await expect(p.get_by_text("全市场实采 15:00", exact=True)).to_be_visible()
    m.day = DT2
    await refresh.click()
    await expect(p.get_by_text("当前只有一次情绪实采", exact=False)).to_be_visible()
    await expect(p.get_by_text("去重后的 2 只成分股样本", exact=False)).to_have_count(0)
    await p.get_by_text("板块分时赛跑", exact=True).click()
    await expect(p.get_by_text("当前只有板块快照", exact=False)).to_be_visible()
    assert m.calls >= 3 and not m.errors, (m.calls, m.errors)
    await p.close()


async def provider_layout(b):
    """密钥输入区在宽屏集中排列、窄屏保持可见，任务内容及周期使用中文。"""
    class ConfigQA(QA):
        provider = {
            "provider_id": "sample", "name": "示例数据源", "priority": 10, "enabled": True,
            "requires_api_key": True, "available": False, "has_api_key": False,
            "capabilities": ["intraday_ticks", "historical_minutes", "close_disclosure"],
            "health": {"state": "closed", "total_calls": 0, "success_rate": 100, "avg_latency_ms": 10},
        }

        async def req(self, r):
            path = urlparse(r.request.url).path
            if path.endswith("/system/providers"):
                return await r.fulfill(json={"items": [self.provider]})
            if path.endswith("/system/providers/sample") and r.request.method == "PUT":
                self.writes.append((path, r.request.post_data_json))
                self.provider = {**self.provider, "has_api_key": True, "api_key_masked": "示例****"}
                return await r.fulfill(json={"saved": True, "providers": [self.provider]})
            if path.endswith("/system/diagnostics"):
                return await r.fulfill(json={
                    "cache": {"hit_rate_pct": 0}, "websocket_hub": {}, "version": "1.0.0",
                    "llm_usage": {"tokens_used": 0, "utilization_pct": 0}, "today_cn": DT1,
                    "lake_stats": {"covered_symbols": 0, "daily_bar_rows": 0}, "scheduler_running": True,
                    "scheduler_jobs": [
                        {"id": "hidden_poll", "description": "检查自选价格", "interval_seconds": 15,
                         "next_run_time": "2026-12-14T10:30:15.126+08:00"},
                        {"id": "hidden_cron", "description": "盘后归档", "cron_expr": "15:08"},
                    ],
                })
            return await super().req(r)

    m = ConfigQA()
    p = await m.setup(b, "/settings", width=2560)
    await p.get_by_text("数据源与本地数据", exact=True).click()
    await p.get_by_role("button", name="配置 示例数据源 API Key").click()
    form = p.locator("form").filter(has_text="保存 Key")
    key = form.locator("input")
    await key.fill("  FIXTURE_ONLY  ")
    await expect(key).to_have_attribute("type", "password")
    await expect(p.locator("main")).not_to_contain_text(re.compile("intraday_ticks|historical_minutes|close_disclosure"))
    for width in (2560, 390, 1280):
        await p.set_viewport_size({"width": width, "height": 844})
        rect = await form.locator("..").bounding_box()
        assert 0 <= rect["x"] and rect["x"] + rect["width"] <= width, (width, rect)
        assert rect["width"] <= 1250, rect
    await form.get_by_role("button", name="保存 Key").click()
    await expect(form).to_be_hidden()
    assert m.payloads("/system/providers/sample") == [{"enabled": True, "priority": 10, "api_key": "FIXTURE_ONLY"}]
    await p.get_by_role("button", name="修改 示例数据源 API Key").click()
    await expect(key).to_have_value("")
    await p.get_by_text("插件与运行状态", exact=True).click()
    jobs = p.locator("table").filter(has_text="任务内容")
    for label in ("检查自选价格", "每 15 秒", "12-14 10:30:15", "盘后归档", "每天 15:08"):
        await expect(jobs).to_contain_text(label)
    await expect(jobs).not_to_contain_text(re.compile("hidden_|T10:30"))
    assert not m.errors, m.errors
    await p.close()


async def delayed_panels(b):
    """真实请求仍未返回时，两个工作台也要有可见的加载反馈。"""
    class DelayedQA(QA):
        def __init__(self):
            super().__init__()
            self.waiting = asyncio.Event()
            self.release = asyncio.Event()

        async def req(self, r):
            if urlparse(r.request.url).path.endswith(("/system/runtime-config", "/evolution/overview")):
                self.waiting.set()
                await self.release.wait()
            return await super().req(r)

    for path, message in (
        ("/settings?tab=runtime", "正在读取配置…"),
        ("/review?tab=evolution", "正在读取进化数据…"),
    ):
        m = DelayedQA()
        p = await m.setup(b, path)
        try:
            await asyncio.wait_for(m.waiting.wait(), timeout=8)
            await expect(p.get_by_text(message, exact=True)).to_be_visible()
            await expect(p.locator('main [aria-busy="true"] .skeleton-block').first).to_be_visible()
        finally:
            m.release.set()
            await p.close()
        assert not m.errors, m.errors


TESTS = (dynamic_submission, delayed_panels, provider_layout, sector_timeline, operation_pagination, extension_catalog, operation_center, operation_resume, assistant_operations, assistant_reference_refresh, workspaces, workspace_tabs, workspace_layers, workspace_keyboard, factor_picker, plugin_rescan, virtual_screener, job_retry_identity, overview_budget, desktop_deferred_home, review, missing_review, switch, sizer, socket, intraday_ticks, settings, eod_receipt, desktop_updater, mobile, watchlist_first_write, watchlist_search, legacy_routes, live_alerts_detail)


async def run():
    async with async_playwright() as a:
        browser = await a.chromium.launch(headless=True, executable_path=os.getenv("CHROME_PATH"))
        try:
            for test in TESTS:
                if not sys.argv[1:] or test.__name__ in sys.argv[1:]:
                    await test(browser)
                    print(f"PASS {test.__name__}", flush=True)
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
