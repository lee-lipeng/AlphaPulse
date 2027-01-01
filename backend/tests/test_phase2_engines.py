"""Phase 2 短线竞价、盘中异动、主力资金、连板天梯、情绪周期与每日复盘引擎测试。"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.container import AppContainer
from app.core.calendar import CN_TZ
from app.core.config import Settings
from app.core.plugin_manager import PluginCategory, PluginDescriptor
from app.main import create_app
from app.providers.base import (
    BaseDataProvider,
    DailyBar,
    DataCapability,
    QuoteSnapshot,
    SecurityInfo,
)


class _MockShortTermQuoteProvider(BaseDataProvider):
    """提供确定性行情的测试数据源，确保离线环境下完整覆盖 Phase 2 六大模块。"""

    provider_id = "mock_st"
    display_name = "Mock ShortTerm Provider"
    priority = 5
    capabilities = {
        DataCapability.SPOT_QUOTE,
        DataCapability.DAILY_BAR,
        DataCapability.INDEX_DAILY_BAR,
        DataCapability.SECURITY_LIST,
    }

    async def fetch_security_list(self) -> list[SecurityInfo]:
        themes = ["半导体/芯片", "人工智能", "人形机器人"]
        out: list[SecurityInfo] = []
        # 离线行情源也要达到全市场目录的最小覆盖要求。
        codes = [
            *((f"{600000+i:06d}", "SH") for i in range(1700)),
            *((f"{i+1:06d}", "SZ") for i in range(2200)),
            *((f"{920000+i:06d}", "BJ") for i in range(300)),
        ]
        codes[1] = ("688981", "SH")
        for idx, (code, exchange) in enumerate(codes):
            out.append(
                SecurityInfo(
                    symbol=f"{code}.{exchange}",
                    code=code,
                    name=f"测试{idx:03d}",
                    exchange=exchange,
                    board="star" if code == "688981" else "bse" if exchange == "BJ" else "main",
                    industry=themes[idx % len(themes)],
                    is_st=False,
                    is_index=False,
                )
            )
        return out

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        out: list[QuoteSnapshot] = []
        for i, s in enumerate(symbols):
            # 用固定证券构造主板炸板与科创板封板，目录排序和请求分批不影响断言。
            idx = {"600000.SH": 0, "688981.SH": 1}.get(s, i + 2)
            limit_pct = 20.0 if s.startswith(("30", "688", "689")) else 10.0
            pct = (9.98, limit_pct)[idx] if idx < 2 else round(4.2 - (idx % 9) * 0.9, 2)
            prev = 50.0 + idx
            price = round(prev * (1.0 + pct / 100.0), 2)
            open_p = round(prev * (1.0 + (pct * 0.45) / 100.0), 2)
            out.append(
                QuoteSnapshot(
                    symbol=s,
                    name=f"测试{idx:02d}",
                    price=price,
                    prev_close=prev,
                    open=open_p,
                    high=round(prev * (1 + limit_pct / 100), 2) if idx < 2 else round(max(price, open_p) * 1.015, 2),
                    low=round(min(price, open_p) * 0.985, 2),
                    change=round(price - prev, 2),
                    pct_chg=pct,
                    volume=2_500_000.0 * (idx + 1),
                    amount=4_500_000_000.0 if idx < 5 else 850_000_000.0,
                    turnover_rate=5.8,
                    volume_ratio=2.4,
                    source=self.provider_id,
                )
            )
        return out

    async def fetch_daily_bars(
        self, symbol, start_date, end_date, is_index: bool = False, adjust: str = "qfq"
    ) -> list[DailyBar]:
        if not is_index:
            return []
        return [
            DailyBar(
                symbol=symbol, trade_date=day, open=close, high=close + 10,
                low=close - 10, close=close, volume=100_000_000, amount=close * 100_000_000,
            )
            for day, close in [(date(2026, 11, 23), 3300.0), (date(2026, 11, 24), 3310.0)]
            if start_date <= day <= end_date
        ]


@pytest.mark.asyncio
async def test_phase2_short_term_endpoints_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, freeze_market_clock
) -> None:
    """验证集合竞价、异动资金、连板情绪、每日复盘与交易日志错题本端到端流程。"""
    freeze_market_clock(datetime(2026, 11, 24, 15, 35, tzinfo=CN_TZ))
    test_settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=test_settings)
    await container.startup()

    # 行情与指数历史只走 Mock 源，缺失数据也不能悄悄回退到真实网络。
    for provider in container.plugin_manager.list_by_category(PluginCategory.PROVIDER):
        container.plugin_manager.set_enabled(PluginCategory.PROVIDER, provider.plugin_id, False)
    monkeypatch.setattr(container.short_term_engine, "_fuyao_mcp", None)
    container.plugin_manager.register(
        PluginDescriptor(
            plugin_id="mock_st",
            name="Mock ST",
            category=PluginCategory.PROVIDER,
            instance=_MockShortTermQuoteProvider(),
        )
    )

    async def _no_ak_four_pools(_ind_map):
        return {
            "limit_up": [],
            "broken": [],
            "limit_down": [],
            "prev_limit_up": [],
            "prev_board_counts": {},
        }

    async def _stub_lhb(_ind_map):
        return (
            [
                {
                    "symbol": "688981.SH",
                    "name": "中芯国际",
                    "theme": "半导体/芯片",
                    "price": 92.5,
                    "pct_chg": 9.98,
                    "reason": "日涨幅偏离值达7% (2026-11-23)",
                    "buy_amount": 320_000_000.0,
                    "sell_amount": 180_000_000.0,
                    "net_amount": 140_000_000.0,
                    "top_seats": ["上榜日 2026-11-23"],
                    "seat_tag": "净买主导",
                    "summary": "龙虎榜净买额 +1.40 亿",
                }
            ],
            "2026-11-23",
        )

    async def _stub_cap_flows(_ind_map):
        return (
            [
                {
                    "theme": "半导体/芯片",
                    "avg_pct_chg": 3.5,
                    "main_net_inflow": 520_000_000.0,
                    "main_net_ratio": 8.6,
                    "total_amount": 6_000_000_000.0,
                    "leader_name": "中芯国际",
                    "leader_pct": 9.98,
                }
            ],
            [
                {
                    "symbol": "688981.SH",
                    "name": "中芯国际",
                    "theme": "半导体/芯片",
                    "price": 92.5,
                    "pct_chg": 9.98,
                    "amount": 4_500_000_000.0,
                    "main_net_inflow": 360_000_000.0,
                    "main_net_ratio": 8.0,
                    "super_large_net": 240_000_000.0,
                    "large_net": 120_000_000.0,
                    "retail_net": -360_000_000.0,
                    "divergence_tag": "",
                }
            ],
            [],
            [],
            "live",
            "stub_flow",
        )

    async def _stub_macro(_cur_amt):
        return {
            "margin_balance_yi": 18200.0,
            "margin_net_buy_yi": 45.0,
            "margin_as_of": "2026-11-23",
            "hsgt_share_pct": 12.5,
            "usd_cnh": "7.2100",
            "status": "live",
        }

    monkeypatch.setattr(container.short_term_engine, "_try_fetch_akshare_four_pools", _no_ak_four_pools)
    monkeypatch.setattr(container.short_term_engine, "_try_fetch_akshare_lhb", _stub_lhb)
    monkeypatch.setattr(container.short_term_engine, "_fetch_real_capital_flows", _stub_cap_flows)
    monkeypatch.setattr(container.short_term_engine, "_fetch_real_post_northbound_macro", _stub_macro)
    monkeypatch.setattr("app.container._container", container)
    monkeypatch.setattr("app.api.v1.short_term.get_container", lambda: container)

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
            # 1. FR-01 集合竞价两阶段雷达
            r_auc = await client.get("/api/v1/short-term/auction")
            assert r_auc.status_code == 200
            auc = r_auc.json()
            assert "benchmark" in auc
            assert len(auc["tabs"]["volume_burst"]) > 0
            assert len(auc["sectors"]) > 0

            # 2. FR-02 & FR-03 盘中异动与主力资金全景
            r_anom = await client.get("/api/v1/short-term/anomaly-capital")
            assert r_anom.status_code == 200, r_anom.text
            anom = r_anom.json()
            assert anom["liquidity_overview"]["predicted_full_day_amount"] > 0
            assert anom["post_northbound_macro"]["offshore_rmb_ref"] == "7.2100"
            assert len(anom["sector_flows"]) > 0
            assert len(anom["anomalies"]) > 0

            # 3. FR-04 & FR-05 连板天梯与情绪周期状态机
            r_sent = await client.get("/api/v1/short-term/sentiment-ladder")
            assert r_sent.status_code == 200
            sent = r_sent.json()
            assert 0 <= sent["sentiment"]["score"] <= 100
            assert sent["sentiment"]["stage"] in {
                "冰点期",
                "启动试错期",
                "发酵主升期",
                "高潮亢奋期",
                "分歧期",
                "退潮期",
                "混沌轮动期",
            }
            assert len(sent["ladder"]) > 0
            assert [(row["symbol"], row["price"]) for row in sent["pools"]["limit_up"]] == [("688981.SH", 61.20)]
            assert [(row["symbol"], row["price"]) for row in sent["pools"]["broken"]] == [("600000.SH", 54.99)]
            assert len(sent["dragon_tiger"]) > 0
            assert sent["history"]==[]
            assert container.lake.get_sentiment_by_date(date(2026,11,24)) is None
            from app.operations.jobs import Worker
            ticket=await client.post("/api/v1/short-term/sentiment-ladder/refresh")
            assert ticket.status_code==202
            assert await Worker(container).step()
            job=(await client.get("/api/v1/jobs/"+ticket.json()["job_id"])).json()
            assert job["status"]=="succeeded",job
            sent=job["result"]
            assert (await client.get("/api/v1/short-term/sentiment-ladder")).json()["history"]==sent["history"]
            assert [(row["trade_date"], row["source"]) for row in sent["history"]] == [
                ("2026-11-24", "live_eod")
            ]
            history = container.lake.get_sentiment_by_date(date(2026, 11, 24))
            assert history is not None
            assert history["score"] == sent["sentiment"]["score"]

            # 4. FR-12 每日复盘、笔记保存与交易日志错题本 CRUD
            r_note = await client.put(
                "/api/v1/short-term/review/note",
                json={
                    "trade_date": "2026-11-23",
                    "user_note": "主线聚焦半导体与AI算力，严控追高。",
                },
            )
            assert r_note.status_code == 200

            r_j = await client.post(
                "/api/v1/short-term/journal",
                json={
                    "trade_date": "2026-11-23",
                    "symbol": "688981.SH",
                    "name": "中芯国际",
                    "direction": "buy",
                    "mistake_tag": "严守纪律",
                    "pnl_pct": 3.85,
                    "reflection": "分歧回踩均线低吸",
                    "next_plan": "冲高不封板减半",
                },
            )
            assert r_j.status_code == 200
            j_id = r_j.json()["id"]

            review_url = "/api/v1/short-term/review"
            date_params = {"trade_date": "2026-11-23"}
            assert (await client.get(review_url, params=date_params)).status_code == 404
            await container.short_term_engine._upsert_review_snapshot(
                date_params["trade_date"],
                {**date_params, "indices": [], "liquidity": anom["liquidity_overview"], "sentiment": sent["sentiment"]},
                [],
            )
            r_rev = await client.get(review_url, params=date_params)
            assert r_rev.status_code == 200
            assert r_rev.json()["is_historical_replay"] is True
            rev = r_rev.json()
            assert rev["user_note"] == "主线聚焦半导体与AI算力，严控追高。"
            assert len(rev["journals"]) == 1
            assert rev["journals"][0]["symbol"] == "688981.SH"

            r_del = await client.delete(f"/api/v1/short-term/journal/{j_id}")
            assert r_del.status_code == 200
    finally:
        await container.shutdown()
