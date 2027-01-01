"""用 Playwright 连接已安装应用的 WebView2，不启动浏览器或开发服务器。"""

import json
import os
import re
import socket
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager, suppress
from http.client import HTTPException
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit
from urllib.request import urlopen

from playwright.sync_api import Error, Page, expect, sync_playwright

TAURI_URL = re.compile(r"^https?://tauri\.localhost(?:/|$)")
API = "/api/v1"
GROUP = "桌面交互验收"


def listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def connect(playwright, process, port: int) -> Page:
    # WebView2 在首个页面创建前就会监听端口，等到应用页面出现后再接入。
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    last_targets = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"桌面进程提前退出 {process.returncode}")
        with suppress(OSError, HTTPException, json.JSONDecodeError):
            with urlopen(url + "/json/list", timeout=1) as response:
                targets = json.load(response)
            origins = [(target["type"], urlsplit(target["url"]).hostname) for target in targets]
            if origins != last_targets:
                print(f"WebView2 targets {origins}", flush=True)
                last_targets = origins
            if any(TAURI_URL.match(target["url"]) for target in targets):
                break
        time.sleep(0.3)
    else:
        raise TimeoutError("未发现 AlphaPulse 的 WebView2 页面")
    browser = playwright.chromium.connect_over_cdp(url, no_defaults=True, timeout=30_000)
    context = browser.contexts[0]
    page = context.pages[0] if context.pages else context.wait_for_event("page")
    page.wait_for_url(TAURI_URL, wait_until="domcontentloaded", timeout=40_000)
    page.set_default_timeout(30_000)
    return page


def wait_for_backend(page: Page) -> str:
    # IPC 调用异步返回，必须逐次检查解析后的状态，不能以页面加载完成代替后端就绪。
    deadline = time.monotonic() + 90
    while True:
        status = page.evaluate("window.__TAURI_INTERNALS__.invoke('backend_status')")
        if status["alive"] and status["phase"] == "ready":
            if not status["managed"] or not status["bundled"]:
                raise RuntimeError("桌面未使用自身托管的内置后端")
            endpoint = status["endpoint"]
            address = urlsplit(endpoint)
            if address.scheme != "http" or address.hostname != "127.0.0.1" or not address.port:
                raise RuntimeError("本地后端地址不符合桌面契约")
            return endpoint
        if time.monotonic() >= deadline:
            raise TimeoutError(f"内置后端未就绪，最后阶段 {status['phase']}")
        time.sleep(0.5)


@contextmanager
def desktop(playwright, exe: Path, version: str, evidence: Path, record, stage: str):
    home = evidence.parent / "profile"
    home.mkdir(exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("ALPHAPULSE_")}
    env.update(
        ALPHAPULSE_V1_HOME_DIR=str(home),
        ALPHAPULSE_V1_DATA_DIR=str(home / "data"),
        ALPHAPULSE_V1_PLUGINS_DIR=str(home / "plugins"),
        ALPHAPULSE_AUTO_SYNC_ENABLED="false",
        WEBVIEW2_USER_DATA_FOLDER=str(evidence.parent / "webview"),
        WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=(
            f"--remote-debugging-port={port} --remote-debugging-address=127.0.0.1 "
            "--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-gpu"
        ),
    )
    start = time.monotonic()
    launcher = env.pop("DESKTOP_LAUNCHER")
    process = subprocess.Popen(
        [launcher, "--integrity", "Medium", "--wait", "--direct", exe], cwd=exe.parent, env=env
    )
    page = None
    errors = []
    try:
        page = connect(playwright, process, port)
        page.on("pageerror", lambda error: errors.append(str(error)[:300]))
        record(f"{stage}_origin", page.evaluate("location.origin"))
        endpoint = wait_for_backend(page)
        response = page.request.get(endpoint + API + "/system/health")
        expect(response).to_be_ok()
        health = response.json()
        if (health["app"], health["status"], health["version"]) != ("AlphaPulse", "ok", version):
            raise RuntimeError("后端健康状态或版本不正确")
        record(f"{stage}_ready_seconds", round(time.monotonic() - start, 2))
        yield page, endpoint
        if errors:
            raise AssertionError(f"WebView2 脚本异常 {errors[:3]}")
    except Exception:
        print(
            f"Desktop exit code {process.poll()}, backend log present {(home / 'logs/backend.log').exists()}",
            flush=True,
        )
        subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-Command",
                "Get-Process alphapulse-desktop,msedgewebview2,python -ErrorAction SilentlyContinue | "
                "Select-Object Id,Name,MainWindowTitle,ProductVersion | Format-Table -AutoSize",
            ],
            check=False,
            timeout=12,
        )
        if page and not page.is_closed():
            with suppress(Error):
                page.screenshot(path=evidence / f"{stage}-failed.png", timeout=6_000)
        raise
    finally:
        if page and process.poll() is None:
            # 标题栏关闭仅隐藏到托盘，必须调用原生退出命令才能验证托管进程回收。
            with suppress(Error):
                page.evaluate("() => { void window.__TAURI_INTERNALS__.invoke('quit_app'); }")
            if process.wait(timeout=45) != 0:
                raise RuntimeError("桌面进程未正常退出")
    if listening(urlsplit(endpoint).port):
        raise RuntimeError("退出后本地后端仍在监听")
    record(f"{stage}_clean_exit")


def watchlist_group(page: Page, endpoint: str, *, create: bool):
    """从首页创建空分组，重启后仅清理本次在隔离库创建的分组。"""
    button = page.get_by_role("button", name=f"{GROUP} (0)", exact=True)
    if create:
        page.get_by_role("button", name="新建分组", exact=True).click()
        page.get_by_label("新自选分组名称").fill(GROUP)
        path = "/operations/watchlist_create_group"
        action = "确认创建分组"
    else:
        expect(button).to_be_visible(timeout=30_000)
        page.get_by_role("button", name=f"删除分组 {GROUP}", exact=True).click()
        path = "/watchlist/groups/" + quote(GROUP)
        action = "确认删除"
    with page.expect_response(
        lambda r: (
            r.url.split("?")[0] == endpoint + API + path
            and r.request.method == ("POST" if create else "DELETE")
        )
    ) as captured:
        page.get_by_role("button", name=action, exact=True).click()
    response = captured.value
    if not response.ok:
        raise RuntimeError(f"分组操作失败，HTTP {response.status}")
    result = response.json()
    if not result["created" if create else "deleted"] or (GROUP in result["groups"]) != create:
        raise RuntimeError("分组变更与接口响应不一致")
    expect(button).to_have_count(1 if create else 0, timeout=30_000)


def open_form(page: Page):
    page.locator('a[href="/review"]:visible').first.click()
    page.get_by_role("tab", name="AI 自进化中心").click()
    page.get_by_role("button", name="自适应设置").click(timeout=60_000)
    form = page.locator("#evolution-settings")
    expect(form).to_be_visible()
    return form


def saved_days(profile: Path) -> int:
    # 即使 mode=ro 也可能创建 WAL 辅助文件。管理员测试进程不能在普通用户的库旁留下这些文件。
    database = profile / "data" / "alphapulse-v1.db"
    with TemporaryDirectory() as directory:
        snapshot = Path(directory) / database.name
        copyfile(database, snapshot)
        # 仅在宿主和后端退出后复制，保留已提交但尚未合并到主文件的事务。
        wal = database.with_name(database.name + "-wal")
        if wal.exists():
            copyfile(wal, snapshot.with_name(wal.name))
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT value FROM system_settings WHERE key = ?", ("evolution_adaptation",)
            ).fetchone()
    if not row:
        raise RuntimeError("未找到保存的自适应参数")
    return json.loads(row[0])["lookback_days"]


def exercise(exe: Path, version: str, evidence: Path, record):
    with sync_playwright() as playwright:
        with desktop(playwright, exe, version, evidence, record, "first") as (page, endpoint):
            settings = page.get_by_role("button", name="系统与集成中心", exact=True)
            expect(settings).to_be_visible(timeout=45_000)
            watchlist_group(page, endpoint, create=True)
            record("watchlist_group_created")
            page.screenshot(path=evidence / "01-home.png")
            settings.click()
            panel = page.locator("#desktop-update")
            expect(panel).to_contain_text(f"当前版本 v{version}", timeout=30_000)
            panel.scroll_into_view_if_needed()
            page.screenshot(path=evidence / "02-desktop-version.png")
            record("desktop_version", version)

            form = open_form(page)
            save = form.get_by_role("button", name="保存参数")
            expect(save).to_be_disabled()
            window_label = "反馈窗口（交易日）"
            days = form.get_by_label(window_label)
            before = int(days.input_value())
            after = 21 if before != 21 else 22
            form.get_by_label("忽略涨跌幅（%）").fill("0.9")
            form.get_by_label("达到修正上限的涨跌幅（%）").fill("1")
            expect(save).to_be_disabled()
            expect(form.get_by_role("status")).to_contain_text("至少高 0.5")
            save.scroll_into_view_if_needed()
            page.screenshot(path=evidence / "03-invalid.png")
            record("invalid_change_blocked")
            form.get_by_role("button", name="填入自适应默认值").click()
            expect(save).to_be_disabled()
            days.fill(str(after))
            expect(save).to_be_enabled()
            with page.expect_response(
                lambda r: (
                    r.url == endpoint + API + "/evolution/governance" and r.request.method == "PUT"
                )
            ) as captured:
                save.click()
            response = captured.value
            if response.status != 200 or response.json()["adaptation"]["lookback_days"] != after:
                raise RuntimeError(f"实际保存接口未确认新值，HTTP {response.status}")
            expect(form).to_have_count(0, timeout=60_000)
            record("saved_lookback_days", f"{before} → {after}")

        if saved_days(evidence.parent / "profile") != after:
            raise RuntimeError("退出后业务库中的参数与页面提交结果不一致")
        record("sqlite_lookback_days", after)

        with desktop(playwright, exe, version, evidence, record, "restart") as (page, endpoint):
            watchlist_group(page, endpoint, create=False)
            record("watchlist_group_restored_and_removed")
            url = endpoint + API + "/evolution/overview"
            # 私有查询必须由页面会话发起。独立的无会话请求应被拒绝。
            if page.request.get(url).status != 403:
                raise RuntimeError("未携带页面会话的请求未被正确拒绝")
            record("anonymous_overview_status", 403)
            with page.expect_response(
                lambda r: r.url.split("?")[0] == url and r.request.method == "GET",
                timeout=60_000,
            ) as captured:
                form = open_form(page)
            days = form.get_by_label(window_label)
            expect(days).to_have_value(str(after))
            response = captured.value
            if response.status != 200 or response.from_service_worker:
                raise RuntimeError(f"工作台未收到有效后端答复，HTTP {response.status}")
            overview = response.json()
            if overview["governance"]["adaptation"]["lookback_days"] != after:
                raise RuntimeError("重启后后端回读不一致")
            days.scroll_into_view_if_needed()
            page.screenshot(path=evidence / "04-restarted.png")
            record("restored_lookback_days", after)
