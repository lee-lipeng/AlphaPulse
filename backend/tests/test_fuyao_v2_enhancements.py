"""同花顺扶摇（Hithink-Tech-Org/Financial-API 2026-12）数据增强与提速升级专项回归测试。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.market_sync import MarketSyncService
from app.engines.news_catalyst import NewsCatalystEngine
from app.engines.risk_radar import RiskRadarEngine
from app.engines.short_term import ShortTermEngine
from app.mcp.fuyao_client import FUYAO_MCP_DOMAINS, FuyaoMcpClient
from app.providers.base import ProviderUnsupportedError
from app.providers.builtin.fuyao import FuyaoProvider, parse_fuyao_financial_indicators
from app.providers.router import DataRouter
from app.storage.cache import MemoryTTLCache
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.tools.facade import query_stock_fundamentals


@pytest.mark.asyncio
async def test_fuyao_multi_asset_spot_quotes_and_valuation_enrichment() -> None:
    """验证扶摇行情快照并发分流 A 股、指数、ETF 与 .TI 板块，并自动并行富化中文简称与 PE/PB。"""
    seen_paths: list[tuple[str, dict[str, str]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        qp = dict(request.url.params)
        seen_paths.append((path, qp))
        if path.endswith("/a-share/prices/snapshot"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "timestamp": 1796457600000,
                        "item": [
                            {
                                "thscode": "600519.SH",
                                "last_price": 1520.0,
                                "prev_price": 1500.0,
                                "open_price": 1505.0,
                                "high_price": 1530.0,
                                "low_price": 1501.0,
                                "price_change": 20.0,
                                "price_change_ratio_pct": 1.3333,
                                "volume": 2_000_000,
                                "turnover": 3_040_000_000,
                            }
                        ],
                    },
                },
            )
        if path.endswith("/a-share/valuations/snapshot"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "timestamp": 1796457600000,
                        "item": [
                            {
                                "thscode": "600519.SH",
                                "name": "贵州茅台",
                                "pe_ttm": 21.35,
                                "pe_mrq": 20.88,
                                "pb_mrq": 7.15,
                                "ps_ttm": 10.33,
                                "pcf_ttm": 19.77,
                            }
                        ],
                    },
                },
            )
        if path.endswith("/a-share-index/prices/snapshot"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "timestamp": 1796457600000,
                        "item": [
                            {
                                "thscode": "000001.SH",
                                "last_price": 3400.0,
                                "prev_price": 3380.0,
                                "open_price": 3385.0,
                                "high_price": 3410.0,
                                "low_price": 3375.0,
                                "price_change_ratio_pct": 0.59,
                                "volume": 300_000_000,
                                "turnover": 420_000_000_000,
                            },
                            {
                                "thscode": "886042.TI",
                                "last_price": 1820.5,
                                "prev_price": 1800.0,
                                "open_price": 1805.0,
                                "high_price": 1830.0,
                                "low_price": 1798.0,
                                "price_change_ratio_pct": 1.14,
                                "volume": 12_000_000,
                                "turnover": 18_500_000_000,
                            },
                        ],
                    },
                },
            )
        if path.endswith("/fund/market/snapshot"):
            # 官方协议要求使用单数 thscode 查询参数
            assert "thscode" in qp and "thscodes" not in qp
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "timestamp": 1796457600000,
                        "item": [
                            {
                                "thscode": "510300.SH",
                                "last_price": 4.753,
                                "prev_price": 4.838,
                                "open_price": 4.775,
                                "high_price": 4.825,
                                "low_price": 4.724,
                                "price_change": -0.085,
                                "price_change_ratio_pct": -1.7569,
                                "volume": 1_657_822_800,
                                "turnover": 7_909_234_100,
                                "turnover_ratio_pct": 9.01,
                            }
                        ],
                    },
                },
            )
        return httpx.Response(404, json={"code": 3001, "message": "not found"})

    prov = FuyaoProvider(api_key="test-key")
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        quotes = await prov.fetch_spot_quotes(["600519.SH", "000001.SH", "510300.SH", "886042.TI"])
        by_sym = {q.symbol: q for q in quotes}
        assert set(by_sym.keys()) == {"600519.SH", "000001.SH", "510300.SH", "886042.TI"}
        assert by_sym["600519.SH"].name == "贵州茅台"
        assert by_sym["600519.SH"].pe_ttm == pytest.approx(21.35)
        assert by_sym["600519.SH"].pb == pytest.approx(7.15)
        assert by_sym["510300.SH"].turnover_rate == pytest.approx(9.01)
        assert by_sym["886042.TI"].price == pytest.approx(1820.5)
    finally:
        await prov.close()


@pytest.mark.asyncio
async def test_fuyao_historical_batch_and_period_bars_and_daily_limited() -> None:
    """验证原生批量历史 K 线（10 标/次）、周线支持及 429 daily_limited 当日快速短融。"""
    call_count = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        path = request.url.path
        qp = dict(request.url.params)
        if path.endswith("/a-share/prices/historical-batch"):
            if qp.get("interval") == "1w":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "message": "success",
                        "data": {
                            "interval": "1w",
                            "adjust": "forward",
                            "item": [
                                {
                                    "thscode": "600519.SH",
                                    "timestamp": 1796313600000,
                                    "item": [
                                        {
                                            "date_ms": 1796313600000,
                                            "open_price": 1500.0,
                                            "high_price": 1530.0,
                                            "low_price": 1490.0,
                                            "close_price": 1525.0,
                                            "volume": 12_000_000.0,
                                            "turnover": 18_200_000_000.0,
                                        }
                                    ],
                                }
                            ],
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "interval": "1d",
                        "adjust": "forward",
                        "item": [
                            {
                                "thscode": "600519.SH",
                                "timestamp": 1796313600000,
                                "item": [
                                    {
                                        "date_ms": 1796227200000,
                                        "open_price": 1480.0,
                                        "high_price": 1500.0,
                                        "low_price": 1470.0,
                                        "close_price": 1490.0,
                                        "volume": 5_000_000.0,
                                        "turnover": 7_450_000_000.0,
                                    },
                                    {
                                        "date_ms": 1796313600000,
                                        "open_price": 1492.0,
                                        "high_price": 1520.0,
                                        "low_price": 1485.0,
                                        "close_price": 1513.0,
                                        "volume": 5_500_000.0,
                                        "turnover": 8_300_000_000.0,
                                    },
                                ],
                            },
                            {
                                "thscode": "000001.SZ",
                                "timestamp": None,
                                "item": [],
                            },
                        ],
                    },
                },
            )
        if path.endswith("/a-share-index/prices/historical-batch"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "interval": "1d",
                        "adjust": None,
                        "item": [
                            {
                                "thscode": "000001.SH",
                                "timestamp": 1796313600000,
                                "item": [
                                    {
                                        "date_ms": 1796313600000,
                                        "open_price": 3380.0,
                                        "high_price": 3410.0,
                                        "low_price": 3370.0,
                                        "close_price": 3402.0,
                                        "volume": 310_000_000.0,
                                        "turnover": 420_000_000_000.0,
                                    }
                                ],
                            }
                        ],
                    },
                },
            )
        if path.endswith("/a-share/special-data/limit-up-statistics"):
            return httpx.Response(
                429,
                json={"code": 4001, "message": "daily_limited: quota reached", "data": None},
            )
        return httpx.Response(200, json={"code": 3004, "message": "unsupported", "data": None})

    prov = FuyaoProvider(api_key="test-key")
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        batch = await prov.fetch_daily_bars_batch(
            ["600519.SH", "000001.SZ", "000001.SH"],
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 5),
            adjust="qfq",
        )
        assert "600519.SH" in batch and len(batch["600519.SH"]) == 2
        assert "000001.SH" in batch and len(batch["000001.SH"]) == 1
        assert "000001.SZ" not in batch

        week_rows = await prov.fetch_period_bars("600519.SH", period="week", count=20)
        assert len(week_rows) == 1
        assert week_rows[0]["close"] == pytest.approx(1525.0)

        # 分钟线静默移交备源，不发网络请求
        before_1m = call_count
        with pytest.raises(ProviderUnsupportedError):
            await prov.fetch_period_bars("600519.SH", period="5m", count=60)
        assert call_count == before_1m

        # 3004 资产类型不支持静默抛出 ProviderUnsupportedError
        with pytest.raises(ProviderUnsupportedError):
            await prov._request("/a-share/unsupported", {})

        # 429 daily_limited 立即触发当日短融，不重试、后续 is_available()==False
        before_429 = call_count
        with pytest.raises(RuntimeError, match="daily_limited"):
            await prov.fetch_limit_up_statistics()
        assert call_count == before_429 + 1
        assert prov.is_daily_limited is True
        assert prov.is_available() is False

        # 重新配置 API Key 后立即恢复可用
        prov.configure({"api_key": "new-key"})
        assert prov.is_daily_limited is False
        assert prov.is_available() is True
    finally:
        await prov.close()


@pytest.mark.asyncio
async def test_fuyao_financial_indicators_official_abilities_and_facade() -> None:
    """验证官方 `data.abilities[].indicators[]` 五维财务指标解析与 facade 并发提速。"""
    sample_data = {
        "thscode": "300033.SZ",
        "report": "2026-3",
        "abilities": [
            {
                "ability": "growth",
                "indicators": [
                    {"index_id": "operating_income_yoy_growth_ratio", "value": "18.456"},
                    {"index_id": "net_profit_yoy_growth_ratio", "value": "24.12"},
                ],
            },
            {
                "ability": "profitability",
                "indicators": [
                    {"index_id": "sale_gross_margin", "value": "89.12000000"},
                    {"index_id": "sale_net_interest_ratio", "value": "41.55"},
                    {"index_id": "index_weighted_avg_roe", "value": "22.84"},
                ],
            },
            {
                "ability": "solvency",
                "indicators": [
                    {"index_id": "assets_debt_ratio", "value": "28.60"},
                    {"index_id": "current_ratio", "value": "3.15"},
                ],
            },
            {
                "ability": "cash-flow",
                "indicators": [
                    {"index_id": "cash_operating_index", "value": "1.18"},
                    {"index_id": "net_profit_cash_content", "value": "1.05"},
                ],
            },
        ],
    }
    parsed = parse_fuyao_financial_indicators(sample_data, report="2026-3")
    assert parsed is not None
    assert parsed["report_period"] == "2026-3"
    assert parsed["roe"] == pytest.approx(22.84)
    assert parsed["gross_margin"] == pytest.approx(89.12)
    assert parsed["net_margin"] == pytest.approx(41.55)
    assert parsed["revenue_yoy"] == pytest.approx(18.46)
    assert parsed["net_profit_yoy"] == pytest.approx(24.12)
    assert parsed["debt_to_asset"] == pytest.approx(28.60)
    assert parsed["cash_operating_index"] == pytest.approx(1.18)

    # 通过 query_stock_fundamentals 验证直连 FuyaoProvider 并发拉取估值 + 财务指标
    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/a-share/valuations/snapshot"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "item": [
                            {
                                "thscode": "300033.SZ",
                                "name": "同花顺",
                                "pe_ttm": 38.5,
                                "pe_mrq": 36.2,
                                "pb_mrq": 12.4,
                                "ps_ttm": 15.1,
                                "pcf_ttm": 29.8,
                            }
                        ]
                    },
                },
            )
        if path.endswith("/a-share/financials/indicators"):
            rep = request.url.params.get("report", "")
            return httpx.Response(
                200,
                json={"code": 0, "message": "success", "data": {**sample_data, "report": rep}},
            )
        return httpx.Response(404, json={"code": 3001, "message": "not found"})

    pm = PluginManager()
    prov = FuyaoProvider(api_key="test-key")
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    pm.register(
        PluginDescriptor(
            plugin_id="fuyao",
            name=prov.display_name,
            category=PluginCategory.PROVIDER,
            instance=prov,
        )
    )

    class _DummyContainer:
        def __init__(self) -> None:
            self.data_router = DataRouter(pm)
            self.fuyao_mcp = None
            self.cache = MemoryTTLCache()
            self.lake = None

    try:
        res = await query_stock_fundamentals(_DummyContainer(), "300033.SZ")  # type: ignore[arg-type]
        assert res["source"] == "fuyao_official"
        assert res["financials_source"] == "fuyao_official"
        assert res["valuation"]["pe_ttm"] == pytest.approx(38.5)
        assert res["financials"]["roe"] == pytest.approx(22.84)
        assert res["financials"]["gross_margin"] == pytest.approx(89.12)
    finally:
        await prov.close()


@pytest.mark.asyncio
async def test_fuyao_mcp_six_domains_and_probe_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 FuyaoMcpClient 覆盖全部 6 个公开 MCP 域且具备探测缓存。"""
    assert set(FUYAO_MCP_DOMAINS) == {
        "a-share",
        "a-share-index",
        "fund",
        "meta",
        "futures",
        "options",
    }
    hit_domains: list[str] = []

    class _FakeClient:
        async def post(self, url: str, **_kwargs: Any) -> httpx.Response:
            dom = url.rsplit("/", 1)[-1]
            hit_domains.append(dom)
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"tools": [{"name": f"tool_{dom}", "description": f"desc {dom}"}]},
                },
            )

    from app.core import http as http_mod

    monkeypatch.setattr(http_mod.shared_http_pool, "get_client", lambda: _FakeClient())
    client = FuyaoMcpClient(api_key="test-key")
    p1 = await client.probe()
    assert p1["online"] is True
    assert len(p1["tools"]) == 6
    assert set(p1["domains"].keys()) == set(FUYAO_MCP_DOMAINS)
    assert len(hit_domains) == 6

    # 第二次探测命中 60s 内存缓存，不再发起网络请求
    p2 = await client.probe()
    assert p2["online"] is True
    assert len(hit_domains) == 6


@pytest.mark.asyncio
async def test_fuyao_short_term_risk_and_news_enhancements(tmp_path: Path) -> None:
    """端到端验证扶摇最新接口在短线四池/晋级统计/异动监控、排雷公告以及增量快讯专题中的增强。"""
    flash_calls: list[tuple[str, dict[str, str]]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        qp = dict(request.url.params)
        if path.endswith("/a-share/special-data/limit-up-pool"):
            assert qp.get("size") == "200"
            assert qp.get("sort_field") == "continue_day_cnt"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "pagination": {"total": 1, "pages": 1, "size": 200, "page": 1},
                        "item": [
                            {
                                "thscode": "600825.SH",
                                "name": "新华传媒",
                                "last_price": 10.5,
                                "price_change_ratio_pct": 10.0,
                                "limit_up_time": "09:32",
                                "limit_up_reason": "传媒AI",
                                "continue_day_cnt": 3,
                                "continue_day_text": "3连板",
                                "seal_money": 250_000_000.0,
                            }
                        ],
                    },
                },
            )
        if path.endswith("/a-share/special-data/limit-break-pool"):
            return httpx.Response(
                200,
                json={"code": 0, "message": "success", "data": {"pagination": {"total": 0, "pages": 1}, "item": []}},
            )
        if path.endswith("/a-share/special-data/limit-down-pool"):
            return httpx.Response(
                200,
                json={"code": 0, "message": "success", "data": {"pagination": {"total": 0, "pages": 1}, "item": []}},
            )
        if path.endswith("/a-share/special-data/dragon-tiger-list"):
            # 验证已修复不再传无效的 size 参数
            assert "size" not in qp
            assert qp.get("board_type") == "all"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "trade_date": "2026-12-24",
                        "stock_items": [
                            {
                                "thscode": "600825.SH",
                                "name": "新华传媒",
                                "change": 0.1,
                                "buy_value": 150_000_000,
                                "sell_value": 50_000_000,
                                "net_value": 100_000_000,
                                "org_net_value": 45_000_000,
                                "org_buy_num": 2,
                                "org_sell_num": 0,
                                "hot_money_net_value": 30_000_000,
                                "limit_reason": "传媒AI",
                                "range_days": 1,
                                "concept_list": [{"name": "AI语料"}],
                            }
                        ],
                    },
                },
            )
        if path.endswith("/a-share/special-data/limit-up-statistics"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "trade_date": "2026-12-24",
                        "seal_rate": 0.72,
                        "open_stock_count": 14,
                        "limit_up_stock_count": 36,
                        "touched_limit_up_stock_count": 50,
                        "page_boards": [
                            {"board_level": "two", "stock_count": 8, "promotion_rate": 0.25},
                            {"board_level": "three", "stock_count": 2, "promotion_rate": 0.33},
                        ],
                        "exact_boards": [{"board_num": 3, "stock_count": 2}],
                    },
                },
            )
        if path.endswith("/a-share/special-data/abnormal-monitor-list"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "item": [
                            {
                                "thscode": "600825.SH",
                                "name": "新华传媒",
                                "start_date_ms": 1791734400000,
                                "end_date_ms": 1792684800000,
                                "monitor_type": 1,
                                "monitor_label": "严重异动",
                            }
                        ],
                        "pagination": {"page": 1, "size": 30, "total": 1, "has_next": False},
                    },
                },
            )
        if path.endswith("/news/notice/list"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "seq": "60233885",
                                "title": "新华传媒：关于股票交易严重异常波动的公告",
                                "date": "2026-12-24",
                                "pc_url": "http://news.10jqka.com.cn/field/sn/20261224/60233885.shtml",
                            }
                        ],
                        "total": 1,
                    },
                },
            )
        if path.endswith("/news/flash/list"):
            flash_calls.append(("list", qp))
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "id": "5833519",
                                "seq": "682579071",
                                "title": "央行开展逆回购操作维护流动性合理充裕",
                                "summary": "央行今日开展7天期逆回购操作。",
                                "tags": [{"id": 21103, "name": "A股"}],
                                "create_time_ms": 1796471231000,
                            }
                        ]
                    },
                },
            )
        if path.endswith("/news/flash/refresh"):
            flash_calls.append(("refresh", qp))
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "id": "5833520",
                                "seq": "682579099",
                                "title": "算力板块午后持续走强",
                                "summary": "多只算力概念股拉升。",
                                "tags": [{"id": 21103, "name": "A股"}],
                                "create_time_ms": 1796471500000,
                            }
                        ]
                    },
                },
            )
        if path.endswith("/news/topic/hot-list"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "id": "5093",
                                "title": "AI 端侧放量带动存储链景气提升",
                                "propagation_chain": "AI端侧放量->存储扩容->模组毛利上移",
                                "important_flag": 1,
                                "pinned_flag": 1,
                                "pin_label": "产业主线",
                                "source_updated_at": "2026-12-24 10:45:00",
                            }
                        ]
                    },
                },
            )
        if path.endswith("/news/anomaly/analysis"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "analysis_id": "22017513",
                                "tag_name": "大涨",
                                "key_word_list": ["AI算力", "液冷"],
                                "analysis_content": "AI 服务器液冷渗透率提升驱动板块走强。",
                                "last_anomaly_time": 1796471231000,
                            }
                        ]
                    },
                },
            )
        if path.endswith("/a-share/special-data/hot-stock-list") or path.endswith(
            "/a-share/special-data/skyrocket-list"
        ):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {"item": [{"thscode": "600825.SH", "name": "新华传媒", "rank": 1}]},
                },
            )
        return httpx.Response(200, json={"code": 0, "message": "success", "data": {"item": []}})

    pm = PluginManager()
    prov = FuyaoProvider(api_key="test-key")
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    pm.register(
        PluginDescriptor(
            plugin_id="fuyao",
            name=prov.display_name,
            category=PluginCategory.PROVIDER,
            instance=prov,
        )
    )
    router = DataRouter(pm)
    cache = MemoryTTLCache()
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    fuyao_mcp = FuyaoMcpClient(api_key="test-key")

    try:
        # 1. 短线池：验证官方统计、严重异动监控、龙虎榜机构净额字段
        st_eng = ShortTermEngine(router, lake, db, cache, notifier=None, fuyao_mcp=fuyao_mcp)  # type: ignore[arg-type]
        bundle = await st_eng._try_fetch_fuyao_short_term_pools({}, {})
        assert bundle is not None
        assert bundle["limit_up"][0]["symbol"] == "600825.SH"
        assert bundle["dragon_tiger"][0]["org_net_amount"] == pytest.approx(45_000_000.0)
        assert bundle["dragon_tiger"][0]["org_buy_num"] == 2
        assert bundle["limit_up_stats"]["seal_rate_pct"] == pytest.approx(72.0)
        assert bundle["abnormal_monitors"][0]["is_severe"] is True

        # 2. 排雷雷达：验证高速扶摇公告通道与交易所严重异动监控红灯拦截
        risk_eng = RiskRadarEngine(router, lake, db, cache)
        anns, ann_status = await risk_eng.fetch_cninfo_announcements("600825.SH", limit=10)
        assert ann_status == "live"
        assert anns[0]["notice_seq"] == "60233885"
        abn_map = await risk_eng._get_fuyao_abnormal_monitor_map()
        assert "600825.SH" in abn_map and abn_map["600825.SH"]["is_severe"] is True

        # 3. 资讯催化引擎：验证首轮 flash/list 与次轮增量 flash/refresh + 深度专题 + 异动解读
        news_eng = NewsCatalystEngine(router, db, cache, fuyao_mcp=fuyao_mcp)
        first_batch = await news_eng._fetch_fuyao_intelligence()
        sources = {x["source"] for x in first_batch}
        assert {"同花顺快讯", "同花顺专题", "同花顺异动解读", "同花顺扶摇"}.issubset(sources)
        assert any("产业传导链" in x["content"] for x in first_batch if x["source"] == "同花顺专题")
        assert any(kind == "list" for kind, _ in flash_calls)

        second_batch = await news_eng._fetch_fuyao_intelligence()
        assert any(kind == "refresh" for kind, _ in flash_calls)
        assert any("算力板块" in x["title"] for x in second_batch)

        # 4. 批量日线水合加速路径验证
        sync_svc = MarketSyncService(router, lake, db, cache)
        # 无缺口时返回 0，不报错
        assert await sync_svc.hydrate_lake_batch(batch_size=10) == 0
    finally:
        await prov.close()
        await db.close()
        lake.close()


@pytest.mark.asyncio
async def test_fuyao_batch_index_sync_and_stock_intel_tool(tmp_path: Path) -> None:
    """验证指数原生批量日线同步写入数据湖与 AI 工具 `get_fuyao_stock_intel` 并发聚合。"""
    from app.core.calendar import trading_calendar
    from app.tools.builtin import register_builtin_tools
    from app.tools.registry import AlphaPulseToolRegistry

    target_td = trading_calendar.latest_completed_trading_day()
    target_ms = int(
        date_to_cn_midnight_ms(target_td)
    )
    batch_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal batch_calls
        path = request.url.path
        if path.endswith("/a-share-index/prices/historical-batch"):
            batch_calls += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "interval": "1d",
                        "adjust": None,
                        "item": [
                            {
                                "thscode": "000001.SH",
                                "timestamp": target_ms,
                                "item": [
                                    {
                                        "date_ms": target_ms,
                                        "open_price": 3380.0,
                                        "high_price": 3410.0,
                                        "low_price": 3375.0,
                                        "close_price": 3405.0,
                                        "volume": 310_000_000.0,
                                        "turnover": 420_000_000_000.0,
                                    }
                                ],
                            },
                            {
                                "thscode": "399006.SZ",
                                "timestamp": target_ms,
                                "item": [
                                    {
                                        "date_ms": target_ms,
                                        "open_price": 2180.0,
                                        "high_price": 2215.0,
                                        "low_price": 2170.0,
                                        "close_price": 2208.0,
                                        "volume": 150_000_000.0,
                                        "turnover": 210_000_000_000.0,
                                    }
                                ],
                            },
                        ],
                    },
                },
            )
        if path.endswith("/news/notice/list"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "seq": "60233885",
                                "title": "贵州茅台：2026年三季度报告",
                                "date": "2026-10-23",
                                "pc_url": "http://news.10jqka.com.cn/field/sn/20261023/60233885.shtml",
                            }
                        ]
                    },
                },
            )
        if path.endswith("/news/notice/detail"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "seq": "60233885",
                        "title": "贵州茅台：2026年三季度报告",
                        "report_period": "2026Q3",
                        "summary": {
                            "notice_type": "FINANCIAL_REPORT",
                            "items": [{"title": "营收稳增", "content": "核心产品稳健放量。" * 20,
                                       "api_key": "hidden"}],
                        },
                    },
                },
            )
        if path.endswith("/news/stock/timeline-list"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {
                        "items": [
                            {
                                "id": "1_999",
                                "title": "白酒龙头获机构调研关注",
                                "source": "同花顺iNews",
                                "summary": "多家机构调研渠道动销情况。" * 15,
                                "jump_url": "https://news.10jqka.com.cn/test.shtml",
                            }
                        ]
                    },
                },
            )
        if path.endswith("/a-share/special-data/dragon-tiger-stock-institution"):
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "message": "success",
                    "data": {"thscode": "600519.SH", "trade_date": "2026-12-24", "item": []},
                },
            )
        if path.endswith("/a-share/special-data/anomaly-analysis-stock"):
            return httpx.Response(200, json={"code": 0, "message": "success", "data": {"item": []}})
        if path.endswith("/a-share/special-data/abnormal-monitor-list"):
            return httpx.Response(200, json={"code": 0, "message": "success", "data": {"item": []}})
        return httpx.Response(200, json={"code": 0, "message": "success", "data": {"item": []}})

    pm = PluginManager()
    prov = FuyaoProvider(api_key="test-key")
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    pm.register(
        PluginDescriptor(
            plugin_id="fuyao",
            name=prov.display_name,
            category=PluginCategory.PROVIDER,
            instance=prov,
        )
    )
    router = DataRouter(pm)
    cache = MemoryTTLCache()
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'test2.db'}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "lake2.duckdb", tmp_path / "parquet2")

    class _MiniContainer:
        def __init__(self) -> None:
            self.data_router = router
            self.db = db
            self.lake = lake
            self.cache = cache

    try:
        # 1. 验证 2 只指数仅用 1 次 batch 请求同步写入 DuckDB
        sync_svc = MarketSyncService(router, lake, db, cache)
        synced, src = await sync_svc.ensure_daily_bars_batch(
            ["000001.SH", "399006.SZ"], lookback_days=30, is_index=True, adjust="none"
        )
        assert src == "fuyao"
        assert synced == {"000001.SH", "399006.SZ"}
        assert batch_calls == 1

        # 2. 验证 AI 工具 `get_fuyao_stock_intel` 并发拉取公告解读与分时新闻
        registry = AlphaPulseToolRegistry(_MiniContainer())  # type: ignore[arg-type]
        register_builtin_tools(registry)
        res = await registry.execute("analysis_intel", {"symbol": "600519.SH"})
        assert res.ok is True
        assert res.data["configured"] is True
        assert res.data["notices"][0]["seq"] == "60233885"
        assert res.data["latest_notice_interpretation"]["report_period"] == "2026Q3"
        assert res.data["symbol"] == "600519.SH"
        assert res.data["latest_notice_interpretation"]["summary"]["items"][0]["content"] == "核心产品稳健放量。" * 20
        assert res.data["timeline_news"][0]["summary"] == "多家机构调研渠道动销情况。" * 15
        assert res.data["dragon_tiger_institution"]["trade_date"] == "2026-12-24"
        assert "hidden" not in str(res.data) and "http" not in str(res.data)
    finally:
        await prov.close()
        await db.close()
        lake.close()


def date_to_cn_midnight_ms(d: date) -> int:
    from datetime import datetime

    from app.core.calendar import CN_TZ

    return int(datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=CN_TZ).timestamp() * 1000)
