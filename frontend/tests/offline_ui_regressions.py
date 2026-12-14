# Run after npm run build with Python 3.10+ and Playwright Chromium; see tests/README.md.
from playwright.async_api import async_playwright, expect
from urllib.parse import urlparse, parse_qs
from pathlib import Path
import asyncio
import json
import os
import re
import sys

DIR = Path(__file__).resolve().parents[1] / "dist"
if not (DIR / "index.html").is_file():
    raise SystemExit(
        "找不到构建产物。先在 frontend 下 npm run build。"
    )
BASE = "http://127.0.0.1:17172"
A, B = "600519.SH", "000001.SZ"
DT1, DT2 = "2026-12-14", "2026-12-11"


def quote(sym, px, vol):
    return dict(
        symbol=sym,
        name="TEST_A" if sym == A else "TEST_B",
        price=px,
        prev_close=px - 1,
        open=px - 1,
        high=px,
        low=px - 2,
        change=1,
        pct_chg=5.26,
        volume=200,
        amount=4000,
        source="QA",
        updated_at="2026-12-14T10:01:00+08:00",
        bids=[dict(price=px, volume_lots=vol)],
        asks=[dict(price=px + 0.01, volume_lots=456)],
        committee_ratio=20,
    )


def sec(sym):
    return dict(
        symbol=sym,
        name="TEST_A" if sym == A else "TEST_B",
        board="main",
        code=sym[:6],
        exchange=sym[-2:],
        industry="test",
        pinyin_abbr="T",
        is_index=False,
    )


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
            d = dict(
                available_dates=[DT1, DT2],
                trade_date=dt,
                user_note=self.notes[dt],
                is_historical_replay=dt == DT2,
                ai_summary="",
                next_day_watch_pool=[],
                journals=[],
                indices=[],
            )
        elif path.endswith("/review/note"):
            obj = r.request.post_data_json
            self.notes[obj["trade_date"]] = obj["user_note"]
            d = dict(saved=True, trade_date=obj["trade_date"])
        elif path.endswith("/review/push"):
            d = dict(results=[dict(channel_id=1, status="success", error="")])
        elif path.endswith("/ai/config"):
            d = dict(
                config=dict(
                    gateway_mode="litellm_direct",
                    default_model="deepseek/deepseek-chat",
                    fast_model="",
                    reasoning_model="",
                    direct_providers={},
                    config_path="QA",
                    daily_token_budget=100,
                ),
                presets=[
                    dict(id="qwen", name="Qwen", example_models=["qwen/qwen-plus"])
                ],
            )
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
            d = dict(
                symbol=sym,
                valuation=dict(pe_ttm=123.45 if sym == A else 78.90, pb_mrq=1),
            )
        elif path.endswith("/market/search"):
            d = dict(items=[sec(B)])
        elif path.endswith("/watchlist"):
            d = (
                dict(items=[], quote_source="QA")
                if method == "GET"
                else dict(id=1, symbol=A, name="TEST_A")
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
            d = dict(name="TEST_B", actions=[])
        else:
            return await r.fulfill(status=503, json={"detail": "QA503"})
        return await r.fulfill(json=d)

    async def setup(self, b, path, width=1600):
        self.p = p = await b.new_page(
            viewport=dict(width=width, height=930),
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
        await p.route("**/*", self.req)
        await p.route_web_socket("**/*", lambda ws: setattr(self, "ws", ws))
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
        self.ws.send(json.dumps(dict(
            type="quotes", items=[quote(A, px, vol)], session="morning", source="QA", is_live=True,
        )))


async def review(b):
    m = QA()
    p = await m.setup(b, "/review")
    day = p.get_by_label("选择复盘交易日")
    note = p.get_by_role("textbox", name="个人复盘手记", exact=True)
    await expect(note).to_have_value("OLD_A")
    await note.fill("SAVED_A")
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
    await expect(p.get_by_text("缺少该日历史快照", exact=True)).to_be_visible()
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


async def socket(b):
    m = QA()
    p = await m.setup(b, "/technical/" + A)
    bid = p.get_by_text("买1", exact=True).locator("..")
    await expect(bid).to_contain_text("123")
    for px, vol in [(20, 1111), (20, 2222), (20.01, 3333)]:
        await m.send_quote(px, vol)
        await expect(bid).to_contain_text(str(vol))
    # Closing the socket must discard its quote and allow a newly fetched REST quote.
    await m.ws.close()
    m.px = 22
    await p.get_by_role("button", name="同步", exact=True).click()
    await expect(p.get_by_text("22.00", exact=True).first).to_be_visible()
    await expect(p.get_by_text("20.01", exact=True)).to_have_count(0)
    await expect(p.get_by_text(re.compile(r"\d{2}:\d{2}:\d{2} 实时"))).to_have_count(0)
    assert not m.errors, m.errors
    await p.close()


async def settings(b):
    m = QA()
    p = await m.setup(b, "/settings")
    await p.get_by_text("AI 模型设置", exact=True).click()
    key = p.get_by_placeholder("Ollama 本地模型可留空")
    await key.fill("FIXTURE_ONLY")
    await p.get_by_text("Qwen", exact=True).click()
    await expect(key).to_have_value("")
    async with p.expect_response(lambda r: r.url.endswith("/ai/config") and r.request.method == "PUT"):
        await p.get_by_role("button", name=re.compile("^保存配置")).click()
    body, = m.payloads("/ai/config")
    assert body["default_model"] == "qwen/qwen-plus" and "api_key" not in body["direct_providers"]["qwen"], body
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


TESTS = (review, missing_review, switch, sizer, socket, settings, mobile)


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
