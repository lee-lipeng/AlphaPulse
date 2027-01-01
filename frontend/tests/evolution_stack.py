"""Chrome 通过 V1 实测盘中行情刷新、参数校验、保存和冷启动回读，全程使用临时库。"""

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

import offline_ui_regressions as offline
from operation_stack import serve
from playwright.async_api import async_playwright, expect


class EvolutionBrowser(offline.QA):
    async def req(self, route):
        if urlparse(route.request.url).path.startswith(("/api/v1/evolution/", "/api/v1/jobs")):
            return await route.continue_()
        return await super().req(route)


async def run(root):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    os.environ.update(
        ALPHAPULSE_ENV="test",
        ALPHAPULSE_AUTO_SYNC_ENABLED="false",
        ALPHAPULSE_V1_HOME_DIR=str(root),
        ALPHAPULSE_V1_DATA_DIR=str(root / "data"),
        ALPHAPULSE_V1_PLUGINS_DIR=str(root / "plugins"),
        ALPHAPULSE_V1_DATABASE_URL="",
        ALPHAPULSE_EXTERNAL_API_KEY="",
        ALPHAPULSE_UI_KEY="",
    )
    from app.container import get_container
    from app.core.calendar import CN_TZ, trading_calendar
    from app.core.policy_registry import PolicyRegistry
    from app.engines.evolution.market_pulse import CORE_REGIME_INDICES
    from app.main import app
    from app.providers.base import QuoteSnapshot
    from app.storage.models import PolicyVersion

    async with (
        app.router.lifespan_context(app),
        serve(app) as origin,
        async_playwright() as playwright,
    ):
        offline.BASE = origin
        container = get_container()
        snapshot = container.market_pulse.snapshot
        now = datetime(2026, 12, 29, 10, tzinfo=CN_TZ)
        price = 98
        calls = 0

        async def quotes(symbols, accept, *, min_verified):
            nonlocal calls
            assert min_verified == 3
            calls += 1
            rows = [
                QuoteSnapshot(
                    symbol=symbol, name=name, price=price, prev_close=100, exchange_timestamp=now
                )
                for symbol, name, _ in CORE_REGIME_INDICES
            ]
            return [q for q in rows if accept(q)], "测试行情"

        container.market_pulse.snapshot = lambda: snapshot(now)
        container.data_router.fetch_verified_spot_quotes = quotes
        browser = await playwright.chromium.launch(
            headless=True, executable_path=os.getenv("CHROME_PATH")
        )
        try:
            qa = EvolutionBrowser()
            page = await qa.setup(browser, "/review?tab=evolution", width=1600)
            page.set_default_timeout(15000)
            try:
                await expect(page.get_by_text("4 只指数同向走弱")).to_be_visible(timeout=15000)
                await expect(page.get_by_text("策略参数矩阵 (12域)")).to_be_visible()
                settings = page.get_by_role("button", name="自适应设置")
                await settings.click()
                form = page.locator("#evolution-settings")
                await expect(form.locator("input")).to_have_count(18)
                save = form.get_by_role("button", name="保存参数")
                await expect(save).to_be_disabled()
                band = form.get_by_label("忽略涨跌幅（%）")
                full = form.get_by_label("达到修正上限的涨跌幅（%）")
                await band.fill("0.9")
                await full.fill("1")
                await expect(save).to_be_disabled()
                await expect(form.get_by_role("status")).to_contain_text("至少高 0.5")
                await form.get_by_role("button", name="填入自适应默认值").click()
                await expect(save).to_be_disabled()
                limit = form.get_by_label("总闸门最多加减（分）")
                await limit.fill("1.5")
                await form.get_by_label("反馈窗口（交易日）").fill("21")
                price = 102
                await expect(page.get_by_text("4 只指数同向走强")).to_be_visible(timeout=22000)
                await expect(limit).to_have_value("1.5")
                for width in (1600, 1280, 390):
                    await page.set_viewport_size({"width": width, "height": 950})
                    await form.scroll_into_view_if_needed()
                    if os.getenv("EVOLUTION_SCREENSHOTS"):
                        await page.screenshot(
                            path=Path(os.environ["EVOLUTION_SCREENSHOTS"]) / f"settings-{width}.png"
                        )
                    assert await form.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
                await page.set_viewport_size({"width": 1600, "height": 950})
                await save.click()
                await expect(form).to_have_count(0, timeout=10000)
                await expect(page.get_by_text("+1.5", exact=True)).to_be_visible()
                restored = PolicyRegistry(container.db)
                await restored.hydrate_from_db()
                assert restored.adaptation.max_gate_adjustment == 1.5
                assert restored.adaptation.lookback_days == 21
                await page.reload()
                await page.get_by_text("Lv1 仅建议", exact=True).click()
                await expect(page.get_by_text("4 只指数同向走强，Lv1 仅展示建议")).to_be_visible(
                    timeout=10000
                )
                await settings.click()
                await expect(limit).to_have_value("1.5")
                await form.get_by_label("启用盘中大盘修正").uncheck()
                await save.click()
                await expect(page.get_by_text("已关闭盘中修正")).to_be_visible(timeout=10000)
                before = calls
                await page.reload()
                await expect(page.get_by_text("已关闭盘中修正")).to_be_visible(timeout=10000)
                assert calls == before and calls >= 2
                await page.get_by_text("策略参数矩阵 (12域)").click()
                await page.get_by_text("顺指数周期识别与风格配置", exact=True).click()
                for field in (
                    "hysteresis_points",
                    "bear_sentiment_max",
                    "bear_broken_rate_min",
                    "hot_index_score_min",
                    "hot_min_boards",
                    "hot_volume_ratio_min",
                ):
                    await expect(page.get_by_title(field, exact=True)).to_be_visible()
                hysteresis = page.get_by_label("原周期退出缓冲分，降低日间反复切换")
                await hysteresis.fill("2")
                await page.get_by_role("button", name="Gate 1+2 沙箱盲测").click()
                await expect(page.get_by_text("沙箱拦截", exact=True)).to_be_visible(timeout=15000)
                await expect(page.get_by_text("超过单次上限 25%").first).to_be_visible()
                await hysteresis.fill("3")
                await expect(page.get_by_text("沙箱拦截", exact=True)).to_have_count(0)
                await page.get_by_role("button", name="Gate 1+2 沙箱盲测").click()
                await expect(
                    page.get_by_text("仅通过安全检查，等待验证", exact=True)
                ).to_be_visible(timeout=15000)
                await page.get_by_text("指数趋势牛", exact=True).click()
                await expect(
                    page.get_by_title("regime_position_multiplier", exact=True)
                ).to_be_visible()
                await expect(hysteresis).to_have_count(0)
                await expect(page.get_by_label("优先主线龙头联动套利")).to_be_checked()
                await page.get_by_text("七大盘中实战策略矩阵", exact=True).click()
                multiplier = page.get_by_label("主线龙头联动套利倍率")
                cooling = page.get_by_label("冷却主线龙头联动套利")
                sandbox = page.get_by_role("button", name="Gate 1+2 沙箱盲测")
                await expect(multiplier).to_have_value("1.05")
                await expect(sandbox).to_be_disabled()
                await multiplier.fill("1.1")
                await cooling.check()
                await page.get_by_text("指数趋势牛", exact=True).click()
                await expect(cooling).to_be_checked()
                for width in (390, 1280, 1600):
                    await page.set_viewport_size({"width": width, "height": 950})
                    assert await multiplier.evaluate(
                        "el => { const f = el.closest('fieldset'); return f.scrollWidth <= f.clientWidth + 1; }"
                    ), width
                if os.getenv("EVOLUTION_SCREENSHOTS"):
                    await multiplier.scroll_into_view_if_needed()
                    await page.screenshot(
                        path=Path(os.environ["EVOLUTION_SCREENSHOTS"]) / "matrix.png"
                    )
                async with page.expect_request(
                    "**/api/v1/evolution/policies/intraday.strategy_matrix/simulate"
                ) as sent:
                    await sandbox.click()
                body = (await sent.value).post_data_json
                assert body["regime"] == "TREND_BULL"
                assert body["patch"] == {
                    "multipliers": {"strat_01_leader_arb": 1.1},
                    "cooled_strategies": ["strat_01_leader_arb"],
                }, body
                await expect(
                    page.get_by_text("仅通过安全检查，等待验证", exact=True)
                ).to_be_visible()
                await cooling.uncheck()
                await multiplier.fill("1.05")
                await expect(sandbox).to_be_disabled()
                assert not await container.evolution_engine.list_proposals()
                await page.get_by_text("AI 多智能体辩论与 Text-Policy", exact=True).click()
                hint = page.get_by_label("当前周期AI行动纲领")
                rules = page.get_by_label("历史错题演化审校准则")
                submit = page.get_by_role("button", name="生成进化提案", exact=True)
                old_hint = await hint.input_value()
                new_hint = "核验趋势中军的日线量价与盘中承接。"
                await hint.fill(new_hint)
                await rules.fill("\n".join(str(i) for i in range(13)))
                await expect(submit).to_be_disabled()
                await rules.fill("先检查市场宽度。\n\n  核验同周期样本。 \n")
                await submit.click()
                await expect(
                    page.get_by_text("手动调优 [ai.debate_policy / TREND_BULL]")
                ).to_be_visible(timeout=15000)
                proposals = await container.evolution_engine.list_proposals()
                assert len(proposals) == 1 and proposals[0]["status"] == "awaiting_approval"
                assert proposals[0]["candidate_patch"] == {
                    "regime_playbook_hint": new_hint,
                    "evolution_guidelines": ["先检查市场宽度。", "核验同周期样本。"],
                }
                await restored.hydrate_from_db()
                assert (
                    restored.get_policy("ai.debate_policy", "TREND_BULL").regime_playbook_hint
                    == old_hint
                )
                await expect(page.get_by_text(new_hint, exact=False).first).to_be_visible()
                await expect(page.get_by_text("核验同周期样本。", exact=False).first).to_be_visible()
                if os.getenv("EVOLUTION_SCREENSHOTS"):
                    await page.get_by_text(new_hint, exact=False).first.scroll_into_view_if_needed()
                    await page.screenshot(
                        path=Path(os.environ["EVOLUTION_SCREENSHOTS"]) / "proposal.png"
                    )
                approve = page.get_by_role("button", name="批准生效 (进观察期)")
                await approve.click()
                await expect(approve).to_have_count(0)
                await restored.hydrate_from_db()
                assert (
                    restored.get_policy("ai.debate_policy", "TREND_BULL").regime_playbook_hint
                    == new_hint
                )
                assert (
                    restored.get_policy("ai.debate_policy", "ALL").regime_playbook_hint != new_hint
                )
                await expect(page.get_by_text("观察期生效", exact=True)).to_be_visible()
                engine = container.evolution_engine
                approved, = await engine.list_proposals()
                matrix = await engine.create_proposal(
                    domain="intraday.strategy_matrix", regime="ALL", title="验证冷却后无成交证据",
                    patch={"cooled_strategies": ["strat_02_weak_to_strong"]}, diagnosis_md="观察无成交样本",
                )
                activated = await engine.decide_proposal(proposal_id=matrix["proposal_id"], decision="approve")
                async with container.db.session() as session:
                    for vid in (approved["activated_version_id"], activated["activated_version"]["version_id"]):
                        version = await session.get(PolicyVersion, vid)
                        version.canary_until_date = trading_calendar.latest_completed_trading_day().isoformat()
                result = await engine.run_canary_watchdog()
                assert result["graduated"] == [approved["activated_version_id"]]
                await page.reload()
                await page.get_by_text("提案审批与影子赛马 (0)", exact=True).click()
                await expect(page.get_by_text("人工生效 · 未实证", exact=True)).to_be_visible()
                await expect(page.get_by_text("灰度待复核", exact=True)).to_be_visible()
                await expect(page.get_by_text("灰度 1 个，其中待复核 1 个")).to_be_visible()
                assert not qa.errors, qa.errors
                print(
                    "PASS 盘中涨跌切换、参数限幅、三种宽度、保存、冷启动、Lv1、停用、周期沙箱、策略名单、审批与灰度到期状态"
                )
            except Exception:
                print((await page.locator("body").inner_text())[:1100], qa.errors)
                raise
        finally:
            await browser.close()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="alphapulse-evolution-") as directory:
        asyncio.run(run(Path(directory)))
