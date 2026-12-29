# Run after npm run build with Python 3.10+ and Playwright Chromium; see tests/README.md.
import asyncio
import json
import os
import re
import sys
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
                "ai_summary": "",
                "next_day_watch_pool": [],
                "journals": [],
                "indices": [],
            }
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
                    "reasoning_model": "",
                    "direct_providers": {},
                    "config_path": "QA",
                    "daily_token_budget": 100,
                },
                "presets": [
                    {"id": "qwen", "name": "Qwen", "example_models": ["qwen/qwen-plus"]}
                ],
            }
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
        if r.request.headers.get("x-api-envelope") == "v2":
            d = {"ok": True, "code": "OK", "data": d, "meta": {"request_id": "fixture"}}
        return await r.fulfill(json=d)

    async def setup(self, b, path, width=1600):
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
        self.ws.send(json.dumps({
            "type": "quotes", "items": [quote(A, px, vol)], "session": "morning", "source": "QA", "is_live": True,
        }))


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
    await expect(p.get_by_text("桌面端程序自动更新", exact=True)).to_have_count(0)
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


async def workspaces(b):
    for path in ("", "battle", "short-term", "stock", "markets", "macro", "screener", "review", "research-ai", "settings"):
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


async def overview_budget(b):
    deck_ready = asyncio.Event()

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
            if path.endswith("/breadth-distribution"):
                self.requests.append(path)
                return await r.fulfill(json={
                    "sample_count": 100, "up_count": 60, "flat_count": 5, "down_count": 35,
                    "total_amount_yi": 12000, "median_pct": 0.8, "buckets": [], "limit_up_count": 2,
                    "limit_down_count": 1, "broken_board_count": 0, "big_drawdown_count": 0,
                    "yellow_white_scissors": {"yellow_line_pct": 1, "white_line_pct": 0.5,
                                               "scissors_diff": 0.5, "structure_label": "样本"},
                    "crowding": {"top5_pct_turnover_share": 12.5},
                })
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
                data = {"macro": {"global_anchors":[],"mapping_hints":[]}, "global_macro": {"lake_stats":{"row_count":0}}, "sync": {"coverage":{},"latest_closed_day":DT1}} if path.endswith("market") else {
                    "logs": {"items":[]}, "plan": {"items":[]}, "portfolio": {"positions":[]}, "watchlist": {"items":[]}, "deck": {"breadth":{"total_amount_yi":0}, "deck":{}, "indices":[], "alerts":[], "top_signals":[], "portfolio_summary":{"stop_warnings":[], "position_ratio_pct":0}, "watchlist_alerts":[]}}
                return await r.fulfill(json={"ok":True, "code":"OK", "data":data, "meta":{"request_id":"fixture"}})
            return await super().req(r)
    m = OverviewQA()
    p = await m.setup(b, "/", width=1280)
    try:
        await expect(p.get_by_text("正在加载驾驶舱…")).to_be_visible()
        await expect(p.get_by_text("样本成交 1.20万亿")).to_be_visible()
    finally:
        deck_ready.set()
    await expect(p.get_by_text("今日涨跌概况")).to_be_visible()
    await p.wait_for_timeout(1700)
    assert m.requests.count("/api/v1/system/health") == 1
    assert m.requests.count("/api/v1/watchlist/dynamic-groups") == 1, m.requests
    assert len(m.requests) <= 6 and sum("/overview/" in path for path in m.requests) == 2, m.requests
    assert not m.errors, m.errors
    await p.close()


async def virtual_screener(b):
    class ScreenerQA(QA):
        async def req(self, route):
            path = urlparse(route.request.url).path
            if path.endswith("/screener/strategies"):
                return await route.fulfill(json={"strategies": []})
            if path.endswith("/screener/run"):
                rows = [{"symbol": f"{600000+i}.SH", "name": f"样本{i}", "price": 10, "pct_chg": 1, "reasons": [],
                             "volume_ratio": 1, "ret_20d": 1, "bias20": 1, "rsi14": 45, "score": 100-i/10} for i in range(500)]
                return await route.fulfill(json={"matches": rows, "matched_count": 500, "scanned_count": 500,
                                                     "strategy_name": "本地测试", "strategy_id": "test", "as_of": DT1})
            return await super().req(route)
    m = ScreenerQA()
    p = await m.setup(b, "/screener", width=1440)
    # 等待模板请求完成和离线状态栏挂载，避免按下与松开鼠标之间按钮被布局位移。
    await expect(p.get_by_text("个人专属 · 0 套", exact=True)).to_be_visible()
    await expect(p.get_by_text("无法连接本地后端 API", exact=False)).to_be_visible()
    async with p.expect_response(lambda r: urlparse(r.url).path.endswith("/screener/run"), timeout=20000) as scan:
        await p.get_by_role("button", name="按当前条件扫描").press("Enter")
    response = await scan.value
    assert response.ok and len((await response.json())["matches"]) == 500
    table = p.locator("table[aria-rowcount='501']")
    await table.wait_for()
    assert 0 < await table.locator("tbody tr[aria-rowindex]").count() < 60
    first = table.locator("tr[aria-rowindex='2']")
    await first.focus()
    await p.keyboard.press("ArrowDown")
    await expect(table.locator("tr[aria-rowindex='3']")).to_be_focused()
    await table.evaluate("el => el.parentElement.scrollTop = el.parentElement.scrollHeight")
    await expect(table.locator("tr[aria-rowindex='501']")).to_be_visible()
    assert not m.errors, m.errors
    await p.close()


TESTS = (workspaces, virtual_screener, overview_budget, review, missing_review, switch, sizer, socket, settings, desktop_updater, mobile, watchlist_search, legacy_routes)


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
