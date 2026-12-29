"""阶段 2 审计修复专项测试（F2：后端 API 路由、WS/SSE、工具层与外部工具插件）。

覆盖修复项：
- W2-02: 推送渠道 1~2 位 / 9~10 位密钥脱敏保活、configured_secrets 顶层输出与 has_* 污染清理
- W2-03: get_sentiment_cycle 连板天梯 board_level/min_boards 对齐与四池压缩字段白名单补全
- W2-04: get_national_etf_flow 1e8 量纲修正及 get_news_catalyst / get_stock_trade_plan / get_anomaly_and_capital 字段对齐
- W2-05: /ws/market 半开连接单侧协程退出后立即取消对侧协程并注销连接槽位
- W2-06: async 路径统一通过 lake.run_async 卸载 DuckDB 同步读写
- W2-07: safe_json_dumps 递归清洗 NaN/Inf/numpy 标量并覆盖 4 条 SSE 流式接口
- W2-09: AutomationConfigPatch 定时字段与 APScheduler 联动、页面新旧中文名与 national_etf 别名、新闻工具公告源/分类参数、自选分组 strip 判重
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.sse_utils import safe_json_dumps, sanitize_json_value
from app.api.ws import market_websocket, ws_hub
from app.container import AppContainer
from app.core.calendar import CN_TZ
from app.core.config import Settings
from app.core.plugin_manager import PluginCategory, PluginManager
from app.main import create_app
from app.providers.base import QuoteSnapshot
from app.storage.models import NotifyChannel
from app.tools.facade import query_kline_with_indicators, query_stock_fundamentals
from app.tools.registry import PAGE_TOOL_MAPPING, resolve_page_id

REPO_PLUGINS_DIR = Path(__file__).resolve().parents[2] / "plugins"


def _strict_json_loads(raw: str) -> Any:
    """严格遵循 RFC 8259 解析 JSON，若出现 NaN / Infinity 则立即抛错。"""

    def _forbid_non_finite(token: str) -> Any:
        raise ValueError(f"非法非标准 JSON 常量: {token}")

    return json.loads(raw, parse_constant=_forbid_non_finite)


def _bind_test_container(container: AppContainer, monkeypatch: pytest.MonkeyPatch) -> None:
    """将各路由模块的 get_container 指向隔离测试容器。"""
    monkeypatch.setattr("app.container._container", container)
    for mod in (
        "app.api.ws",
        "app.api.v1.notify",
        "app.api.v1.watchlist",
        "app.api.v1.agents",
        "app.api.v1.ai",
        "app.api.v1.short_term",
        "app.api.v1.tools",
    ):
        monkeypatch.setattr(f"{mod}.get_container", lambda: container)


def test_w2_07_safe_json_dumps_nan_inf_and_numpy() -> None:
    """验证 safe_json_dumps 递归将 NaN/Inf/-Inf 及 numpy 标量清洗为合法 RFC 8259 JSON。"""
    payload = {
        "symbol": "600519.SH",
        "valid_float": 12.34,
        "nan_val": float("nan"),
        "pos_inf": float("inf"),
        "neg_inf": float("-inf"),
        "np_nan": np.float64(np.nan),
        "np_inf": np.float32(np.inf),
        "np_int": np.int64(42),
        "np_bool": np.bool_(True),
        "nested": (1, [float("nan"), {"arr": np.array([1.5, np.nan, np.inf])}]),
    }
    cleaned = sanitize_json_value(payload)
    assert cleaned["nan_val"] is None
    assert cleaned["pos_inf"] is None
    assert cleaned["neg_inf"] is None
    assert cleaned["np_nan"] is None
    assert cleaned["np_inf"] is None
    assert cleaned["np_int"] == 42 and isinstance(cleaned["np_int"], int)
    assert cleaned["np_bool"] is True

    dumped = safe_json_dumps(payload)
    parsed = _strict_json_loads(dumped)
    assert parsed["valid_float"] == 12.34
    assert parsed["nan_val"] is None
    assert parsed["nested"][1][0] is None
    assert parsed["nested"][1][1]["arr"] == [1.5, None, None]


def test_w2_09_page_mapping_labels_aliases_and_plugins() -> None:
    """验证 12 个升级版工作台标题、旧版中文标题、national_etf 别名与插件 pages 一致性。"""
    new_label_expectations = {
        "行情首页": "overview",
        "盘中机会": "intraday",
        "集合竞价": "auction",
        "资金异动": "anomaly",
        "涨停连板": "sentiment",
        "趋势与板块": "trend",
        "ETF与国家队": "national",
        "期权与期指": "options",
        "资讯与公告": "news",
        "个股分析": "technical",
        "条件选股": "screener",
        "AI 深度研报": "agents",
        "每日复盘": "review",
        "预警与推送": "notifications",
        "系统设置": "settings",
    }
    for label, expected_pid in new_label_expectations.items():
        assert PAGE_TOOL_MAPPING[expected_pid]["label"] == label
        assert resolve_page_id(label) == expected_pid

    legacy_expectations = {
        "市场全景": "overview",
        "盘中实战策略": "intraday",
        "异动与资金": "anomaly",
        "连板与情绪": "sentiment",
        "趋势与左右侧": "trend",
        "国家队与宽基": "national",
        "national_etf": "national",
        "NATIONAL_ETF": "national",
        "期权与机构多空": "options",
        "消息与公告": "news",
        "策略选股工厂": "screener",
        "多角色投研": "agents",
        "推送通道": "notifications",
        "系统配置": "settings",
    }
    for alias, expected_pid in legacy_expectations.items():
        assert resolve_page_id(alias) == expected_pid

    pm = PluginManager()
    pm.discover_external_plugins(REPO_PLUGINS_DIR)
    etf_desc = pm.get(PluginCategory.TOOL, "get_etf_momentum_rotation")
    cb_desc = pm.get(PluginCategory.TOOL, "get_convertible_bond_radar")
    assert etf_desc is not None and "national" in etf_desc.instance.pages
    assert "national_etf" not in etf_desc.instance.pages
    assert cb_desc is not None and "national" in cb_desc.instance.pages
    assert "national_etf" not in cb_desc.instance.pages


@pytest.mark.asyncio
async def test_w2_02_and_w2_09_notify_secrets_automation_and_watchlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 2/10 位敏感密钥脱敏回传不损毁、has_* 清理、定时任务重排与自选 strip 判重。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    _bind_test_container(container, monkeypatch)

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # --- 1. W2-02: 10 位与 2 位密钥脱敏保活 + has_* 污染清理 ---
            ten_char_secret = "1234567890"  # SecretCipher.mask -> "1234**7890" (仅 2 个 *)
            webhook_url = "https://open.feishu.cn/open-apis/bot/v2/hook/abcdef123456"
            r_create = await client.post(
                "/api/v1/notify/channels",
                json={
                    "name": "十位密钥飞书群",
                    "channel_type": "feishu",
                    "enabled": True,
                    "config": {"webhook_url": webhook_url, "secret": ten_char_secret},
                    "topics": ["*"],
                    "min_priority": "P2",
                },
            )
            assert r_create.status_code == 200
            cid = r_create.json()["id"]

            # 模拟历史遗留库中已被污染写入了 has_secret / has_webhook_url，且含 2 位短口令
            async with container.db.session() as sess:
                ch_row = await sess.scalar(select(NotifyChannel).where(NotifyChannel.id == cid))
                assert ch_row is not None
                polluted = {
                    "webhook_url": webhook_url,
                    "secret": ten_char_secret,
                    "token": "ab",
                    "has_secret": True,
                    "has_webhook_url": True,
                }
                ch_row.encrypted_config = container.notifier_dispatcher.encrypt_config(polluted)

            r_list = await client.get("/api/v1/notify/channels")
            assert r_list.status_code == 200
            ch_item = r_list.json()["items"][0]
            masked_cfg = ch_item["config"]
            assert masked_cfg["secret"] == "1234**7890"
            assert masked_cfg["token"] == "**"
            assert not any(k.startswith("has_") for k in masked_cfg)
            assert ch_item["configured_secrets"] == ["secret", "token", "webhook_url"]

            # 前端切换启停原样回传脱敏 config（并夹带历史 has_*），真实密钥必须无损保留且清理 has_*
            r_upd = await client.put(
                f"/api/v1/notify/channels/{cid}",
                json={
                    "name": "十位密钥飞书群",
                    "channel_type": "feishu",
                    "enabled": False,
                    "config": {**masked_cfg, "has_secret": True, "has_token": True},
                    "topics": ["*"],
                    "min_priority": "P2",
                },
            )
            assert r_upd.status_code == 200

            async with container.db.session() as sess:
                ch_after = await sess.scalar(select(NotifyChannel).where(NotifyChannel.id == cid))
                assert ch_after is not None
                saved_plain = json.loads(container.cipher.decrypt(ch_after.encrypted_config))
                assert saved_plain["secret"] == ten_char_secret
                assert saved_plain["token"] == "ab"
                assert saved_plain["webhook_url"] == webhook_url
                assert not any(k.startswith("has_") for k in saved_plain)

            # --- 2. W2-09: PUT /api/v1/notify/automation 时间字段校验与 APScheduler 重排 ---
            r_bad_time = await client.put(
                "/api/v1/notify/automation",
                json={"auction_brief_time": "25:00"},
            )
            assert r_bad_time.status_code == 422

            r_auto = await client.put(
                "/api/v1/notify/automation",
                json={
                    "auction_brief_time": "09:27",
                    "personal_brief_time": "08:50",
                    "daily_review_time": "16:10",
                },
            )
            assert r_auto.status_code == 200
            auto_cfg = r_auto.json()["config"]
            assert auto_cfg["auction_brief_time"] == "09:27"
            assert auto_cfg["personal_brief_time"] == "08:50"
            assert auto_cfg["daily_review_time"] == "16:10"

            job_auction = container.scheduler.get_job("auto_auction_brief_push")
            job_personal = container.scheduler.get_job("auto_personal_tactical_brief_push")
            job_review = container.scheduler.get_job("auto_daily_review_push")
            assert job_auction is not None and "hour='9'" in str(job_auction.trigger) and "minute='27'" in str(job_auction.trigger)
            assert job_personal is not None and "hour='8'" in str(job_personal.trigger) and "minute='50'" in str(job_personal.trigger)
            assert job_review is not None and "hour='16'" in str(job_review.trigger) and "minute='10'" in str(job_review.trigger)

            # --- 3. W2-09: POST /api/v1/watchlist 分组名 strip() 判重 & 自定义分组增删 ---
            r_w1 = await client.post(
                "/api/v1/watchlist",
                json={"symbol": "601899.SH", "name": "紫金矿业", "group_name": "自选股"},
            )
            assert r_w1.status_code == 200

            for dup_group in ("", "   ", "  自选股  "):
                r_dup = await client.post(
                    "/api/v1/watchlist",
                    json={"symbol": "601899.SH", "name": "紫金矿业", "group_name": dup_group},
                )
                assert r_dup.status_code == 409
                assert "601899.SH 已在分组 [自选股] 中" in r_dup.json()["detail"]

            # 自定义自选分组创建、放入标的、删除后标的自动归入默认「自选股」且默认分组不可删除
            r_grp_new = await client.post("/api/v1/watchlist/groups", json={"name": "AI算力"})
            assert r_grp_new.status_code == 200
            assert "AI算力" in r_grp_new.json()["groups"]
            assert r_grp_new.json()["groups"][0] == "自选股"

            r_grp_item = await client.post(
                "/api/v1/watchlist",
                json={"symbol": "300502.SZ", "name": "新易盛", "group_name": "AI算力"},
            )
            assert r_grp_item.status_code == 200

            r_del_default = await client.delete("/api/v1/watchlist/groups/自选股")
            assert r_del_default.status_code == 400

            r_del_custom = await client.delete("/api/v1/watchlist/groups/AI算力")
            assert r_del_custom.status_code == 200
            del_body = r_del_custom.json()
            assert del_body["moved_count"] == 1
            assert "AI算力" not in del_body["groups"]

            r_wl_after = await client.get("/api/v1/watchlist")
            assert r_wl_after.status_code == 200
            wl_after = r_wl_after.json()
            assert any(
                it["symbol"] == "300502.SZ" and it["group_name"] == "自选股"
                for it in wl_after["items"]
            )

            # --- 4. W2-07: SSE 路由遇到 NaN/Inf 时输出合法 JSON 帧 ---
            async def _nan_debate_stream(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
                yield {
                    "type": "dossier",
                    "symbol": "600519.SH",
                    "left_score": float("nan"),
                    "right_score": float("inf"),
                    "np_metric": np.float64(np.nan),
                }
                yield {"type": "done"}

            async def _nan_copilot_stream(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
                yield {
                    "type": "tool_result",
                    "tool": "get_spot_quote",
                    "ok": True,
                    "data": {"pe": float("nan"), "pb": float("-inf")},
                }
                yield {"type": "done"}

            monkeypatch.setattr(
                container.agent_service, "stream_multi_agent_debate", _nan_debate_stream
            )
            monkeypatch.setattr(
                container.copilot_service, "stream_chat_events", _nan_copilot_stream
            )
            r_sse = await client.post(
                "/api/v1/agents/debate/stream",
                json={"symbol": "600519.SH", "use_llm": False},
            )
            assert r_sse.status_code == 200
            frames = [
                _strict_json_loads(line[5:].strip())
                for line in r_sse.text.splitlines()
                if line.startswith("data:")
            ]
            assert frames[0]["type"] == "dossier"
            assert frames[0]["left_score"] is None
            assert frames[0]["right_score"] is None
            assert frames[0]["np_metric"] is None
            assert frames[-1]["type"] == "done"

            r_cop = await client.post(
                "/api/v1/agents/copilot/stream",
                json={"question": "测试 NaN 清洗", "page_context": "行情首页"},
            )
            assert r_cop.status_code == 200
            cop_frames = [
                _strict_json_loads(line[5:].strip())
                for line in r_cop.text.splitlines()
                if line.startswith("data:")
            ]
            assert cop_frames[0]["data"] == {"pe": None, "pb": None}
            assert cop_frames[-1]["type"] == "done"
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_w2_03_w2_04_and_w2_09_builtin_tools_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证连板天梯 board_level/min_boards、四池字段保留、1e8 净申赎量纲、3 工具摘要及新闻公告枚举透传。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=REPO_PLUGINS_DIR,
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        # 挂载国家队页面外部插件验证 page="national" 可直接检索到两个官方工具插件
        nat_tools = {t.name for t in container.tool_registry.list_definitions(page="national")}
        assert {"get_national_etf_flow", "get_etf_momentum_rotation", "get_convertible_bond_radar"}.issubset(
            nat_tools
        )

        # --- W2-03: get_sentiment_cycle 真实引擎 board_level 与四池字段 ---
        async def _stub_sentiment_ladder(exclude_st: bool = True) -> dict[str, Any]:
            return {
                "data_status": "live",
                "session": "trading",
                "source": "stub",
                "exclude_st": exclude_st,
                "sentiment": {"score": 72.0, "stage": "主升期"},
                "ladder": [
                    {
                        "board_level": 4,
                        "label": "4连板",
                        "count": 1,
                        "promotion_rate": 50.0,
                        "stocks": [
                            {
                                "symbol": "002261.SZ",
                                "name": "拓维信息",
                                "price": 32.5,
                                "pct_chg": 10.02,
                                "continuous_boards": 4,
                                "theme": "AI算力",
                                "broken_count": 1,
                                "board_type": "换手板",
                                "dev_10d_pct": 36.8,
                            }
                        ],
                    },
                    {
                        "board_level": 2,
                        "label": "2连板",
                        "count": 1,
                        "promotion_rate": 25.0,
                        "stocks": [
                            {
                                "symbol": "300474.SZ",
                                "name": "景嘉微",
                                "price": 88.2,
                                "pct_chg": 20.0,
                                "continuous_boards": 2,
                                "theme": "算力芯片",
                            }
                        ],
                    },
                ],
                "pools": {
                    "limit_up": [
                        {
                            "symbol": "002261.SZ",
                            "name": "拓维信息",
                            "price": 32.5,
                            "pct_chg": 10.02,
                            "continuous_boards": 4,
                            "theme": "AI算力",
                            "broken_count": 2,
                            "board_type": "烂板回封",
                            "dev_10d_pct": 36.8,
                        }
                    ],
                    "broken": [
                        {
                            "symbol": "000977.SZ",
                            "name": "浪潮信息",
                            "price": 51.0,
                            "pct_chg": 4.2,
                            "high_pct": 10.0,
                            "pullback_pct": -5.27,
                        }
                    ],
                    "limit_down": [],
                    "prev_limit_up": [
                        {
                            "symbol": "603019.SH",
                            "name": "中科曙光",
                            "price": 68.5,
                            "prev_boards": 2,
                            "open_premium_pct": 3.45,
                            "current_pct": 6.12,
                        }
                    ],
                },
            }

        monkeypatch.setattr(
            container.short_term_engine, "get_sentiment_and_ladder", _stub_sentiment_ladder
        )
        sent_res = await container.tool_registry.execute(
            "get_sentiment_cycle", {"min_boards": 3, "include_pools": True}
        )
        assert sent_res.ok and sent_res.data is not None
        assert len(sent_res.data["ladder"]) == 1
        top_grp = sent_res.data["ladder"][0]
        assert top_grp["board_level"] == 4 and top_grp["boards"] == 4
        lu_item = sent_res.data["pools"]["limit_up"][0]
        assert lu_item["broken_count"] == 2 and lu_item["board_type"] == "烂板回封"
        assert lu_item["dev_10d_pct"] == 36.8
        zb_item = sent_res.data["pools"]["broken"][0]
        assert zb_item["high_pct"] == 10.0 and zb_item["pullback_pct"] == -5.27
        prev_item = sent_res.data["pools"]["prev_limit_up"][0]
        assert prev_item["open_premium_pct"] == 3.45 and prev_item["current_pct"] == 6.12

        # --- W2-04: get_national_etf_flow 1e8 单位换算 ---
        async def _stub_etf_overview(**kwargs: Any) -> dict[str, Any]:
            return {
                "summary": {"total_net_flow_5d": 1_250_000_000.0},
                "intervention_monitor": {"overall_score": 76.5, "alert_level": "疑似护盘"},
            }

        monkeypatch.setattr(container.national_etf_engine, "get_overview", _stub_etf_overview)
        etf_res = await container.tool_registry.execute("get_national_etf_flow", {})
        assert etf_res.ok
        assert "+12.50亿" in etf_res.summary
        assert "1250000000" not in etf_res.summary

        # --- W2-04 + W2-09: get_news_catalyst S 级摘要、上市公司公告枚举与 category/hide_noise 透传 ---
        news_defn = container.tool_registry.get_definition("get_news_catalyst")
        assert news_defn is not None
        props = news_defn.input_schema["properties"]
        assert "上市公司公告" in props["source"]["enum"]
        assert "公司公告" in props["category"]["enum"]
        assert props["hide_noise"]["default"] is True

        captured_news_kwargs: dict[str, Any] = {}

        async def _stub_news_feed(**kwargs: Any) -> dict[str, Any]:
            captured_news_kwargs.update(kwargs)
            return {
                "items": [{"id": 1, "title": "重大合同中标公告", "importance": "S", "sentiment": "bullish"}],
                "stats": {"total": 1, "S": 1, "bullish": 1},
            }

        monkeypatch.setattr(container.news_engine, "get_news_feed", _stub_news_feed)
        news_res = await container.tool_registry.execute(
            "get_news_catalyst",
            {"source": "上市公司公告", "category": "公司公告", "hide_noise": False},
        )
        assert news_res.ok
        assert captured_news_kwargs["source_filter"] == "上市公司公告"
        assert captured_news_kwargs["category"] == "公司公告"
        assert captured_news_kwargs["hide_noise"] is False
        assert "S级 1 / 利好 1" in news_res.summary

        # --- W2-04: get_stock_trade_plan verdict_label 摘要 ---
        async def _stub_trade_plan(symbol: str) -> dict[str, Any]:
            return {
                "symbol": symbol,
                "name": "贵州茅台",
                "verdict_label": "分歧回踩低吸",
                "verdict_code": "BUY_DIP",
            }

        monkeypatch.setattr(container.trade_advisor, "build_stock_trade_plan", _stub_trade_plan)
        plan_res = await container.tool_registry.execute("get_stock_trade_plan", {"symbol": "600519.SH"})
        assert plan_res.ok
        assert "分歧回踩低吸" in plan_res.summary

        # --- W2-04: get_anomaly_and_capital 按异动 type 关键词过滤 ---
        async def _stub_anomaly_flow() -> dict[str, Any]:
            return {
                "data_status": "live",
                "anomalies": [
                    {"symbol": "002261.SZ", "name": "拓维信息", "theme": "算力", "type": "火箭发射"},
                    {"symbol": "600001.SH", "name": "其他样本", "theme": "消费", "type": "大笔卖出"},
                ],
                "sector_flows": [],
                "stock_inflow_top": [],
                "stock_outflow_top": [],
            }

        monkeypatch.setattr(
            container.short_term_engine, "get_anomaly_and_capital_flow", _stub_anomaly_flow
        )
        anom_res = await container.tool_registry.execute(
            "get_anomaly_and_capital", {"theme": "火箭发射"}
        )
        assert anom_res.ok and anom_res.data is not None
        assert len(anom_res.data["anomalies"]) == 1
        assert anom_res.data["anomalies"][0]["symbol"] == "002261.SZ"
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_w2_05_ws_half_open_writer_exit_cleans_up_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证半开连接下 _writer 发送抛错退出时，立即取消无限阻塞的 _receiver 并释放连接槽位。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    _bind_test_container(container, monkeypatch)

    async def _stub_spot_quotes(
        symbols: list[str], **_kwargs: Any
    ) -> tuple[list[QuoteSnapshot], str]:
        return [
            QuoteSnapshot(
                symbol=symbols[0],
                name="上证指数",
                price=3350.0,
                prev_close=3330.0,
                open=3335.0,
                high=3360.0,
                low=3325.0,
                pct_chg=0.6,
                volume=100_000_000.0,
                amount=500_000_000_000.0,
            )
        ], "stub"

    monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _stub_spot_quotes)

    send_attempted = asyncio.Event()

    class _HalfOpenWebSocket:
        def __init__(self) -> None:
            self.accepted = False
            self.recv_cancelled = False

        async def accept(self) -> None:
            self.accepted = True

        async def close(self, code: int = 1000, reason: str = "") -> None:
            return None

        async def receive_text(self) -> str:
            try:
                # 模拟半开 TCP 连接：客户端早已断网，receive_text 永不返回
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.recv_cancelled = True
                raise
            return ""

        async def send_json(self, payload: dict[str, Any]) -> None:
            send_attempted.set()
            raise ConnectionResetError("half-open broken pipe")

    fake_ws = _HalfOpenWebSocket()
    try:
        await asyncio.wait_for(market_websocket(fake_ws), timeout=2.0)  # type: ignore[arg-type]
        assert fake_ws.accepted is True
        assert send_attempted.is_set() is True
        assert fake_ws.recv_cancelled is True
        assert ws_hub.get_stats()["active_connections"] == 0
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_w2_06_async_paths_offload_duckdb_via_run_async(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证内置工具、facade 与 ETF 轮动插件均通过 lake.run_async 卸载 DuckDB 同步读写。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=REPO_PLUGINS_DIR,
    )
    container = AppContainer(settings=settings)
    await container.startup()

    dispatched_fns: list[str] = []
    orig_run_async = container.lake.run_async

    async def _tracked_run_async(fn: Any, *args: Any, **kwargs: Any) -> Any:
        dispatched_fns.append(getattr(fn, "__name__", str(fn)))
        return await orig_run_async(fn, *args, **kwargs)

    monkeypatch.setattr(container.lake, "run_async", _tracked_run_async)

    try:
        # 1. builtin: get_data_lake_health & get_system_overview
        r_health = await container.tool_registry.execute("get_data_lake_health", {})
        assert r_health.ok
        assert "get_health_dashboard" in dispatched_fns

        r_sys = await container.tool_registry.execute("get_system_overview", {})
        assert r_sys.ok
        assert "get_stats_cached" in dispatched_fns

        # 2. facade: query_kline_with_indicators 盘后融合和落湖在数据湖工作线程中执行。
        eff_td = date(2026, 12, 8)
        monkeypatch.setattr("app.tools.facade.trading_calendar.effective_data_trading_day", lambda: eff_td)
        monkeypatch.setattr("app.tools.facade.trading_calendar.is_post_close_of_day", lambda: True)
        monkeypatch.setattr("app.engines.market_sync.trading_calendar.effective_data_trading_day", lambda: eff_td)
        monkeypatch.setattr("app.engines.market_sync.trading_calendar.is_post_close_of_day", lambda: True)

        base_d = eff_td - timedelta(days=40)
        hist_rows = [
            {
                "symbol": "600519.SH",
                "trade_date": base_d + timedelta(days=i),
                "open": 1500.0 + i,
                "high": 1510.0 + i,
                "low": 1495.0 + i,
                "close": 1505.0 + i,
                "volume": 100_000.0,
                "amount": 150_500_000.0,
                "pct_chg": 0.5,
                "turnover_rate": 1.1,
                "adj_factor": 1.0,
            }
            for i in range(30)
        ]

        async def _stub_ensure_period_bars(*args: Any, **kwargs: Any) -> tuple[pl.DataFrame, str]:
            return pl.DataFrame(hist_rows), "stub_lake"

        async def _stub_ensure_daily_bars(*args: Any, **kwargs: Any) -> tuple[pl.DataFrame, str]:
            return pl.DataFrame(hist_rows), "stub_lake"

        async def _stub_spot_quotes(symbols: list[str], *, require_orderbook: bool) -> tuple[list[QuoteSnapshot], str]:
            assert require_orderbook
            return [
                QuoteSnapshot(
                    symbol=symbols[0],
                    name="贵州茅台",
                    price=1600.0,
                    prev_close=1534.0,
                    exchange_timestamp=datetime(2026, 12, 8, 15, 30, tzinfo=CN_TZ),
                    open=1570.0,
                    high=1608.0,
                    low=1565.0,
                    pct_chg=2.56,
                    volume=120_000.0,
                    amount=192_000_000.0,
                    turnover_rate=1.25,
                )
            ], "stub_live"

        fuse_persist_flags: list[bool] = []
        orig_fuse = container.market_sync.fuse_live_quote_into_df

        def _spy_fuse(*args: Any, **kwargs: Any) -> pl.DataFrame:
            fuse_persist_flags.append(bool(kwargs.get("persist_post_market", False)))
            return orig_fuse(*args, **kwargs)

        monkeypatch.setattr(container.market_sync, "ensure_period_bars", _stub_ensure_period_bars)
        monkeypatch.setattr(container.market_sync, "ensure_daily_bars", _stub_ensure_daily_bars)
        monkeypatch.setattr(container.market_sync, "fuse_live_quote_into_df", _spy_fuse)
        monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _stub_spot_quotes)

        dispatched_fns.clear()
        kline_res = await query_kline_with_indicators(container, "600519.SH", period="day", limit=60)
        assert kline_res["symbol"] == "600519.SH"
        assert fuse_persist_flags == [True]
        assert "_spy_fuse" in dispatched_fns
        assert container.lake.get_latest_trade_date("600519.SH") == eff_td
        assert "get_daily_bars" in dispatched_fns

        # 3. facade: query_stock_fundamentals 缺失实时 PE 时通过 run_async 查 get_latest_valuations
        async def _stub_no_pe_quotes(symbols: list[str]) -> tuple[list[QuoteSnapshot], str]:
            return [
                QuoteSnapshot(
                    symbol=symbols[0],
                    name="宁德时代",
                    price=220.0,
                    prev_close=215.0,
                    open=216.0,
                    high=222.0,
                    low=214.0,
                    pct_chg=2.33,
                    volume=300_000.0,
                    amount=66_000_000.0,
                    pe_ttm=None,
                    pb=None,
                )
            ], "spot_fallback"

        async def _stub_empty_f10(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            return []

        monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _stub_no_pe_quotes)
        monkeypatch.setattr("app.tools.facade._fetch_eastmoney_f10_financials", _stub_empty_f10)
        dispatched_fns.clear()
        await query_stock_fundamentals(container, "300750.SZ")
        assert "get_latest_valuations" in dispatched_fns

        # 4. plugin: EtfMomentumRotationTool.execute 通过 run_async 查 get_daily_bars_batch
        async def _stub_fetch_daily_bars(*args: Any, **kwargs: Any) -> tuple[list[Any], str]:
            return [], "stub"

        monkeypatch.setattr(container.data_router, "fetch_daily_bars", _stub_fetch_daily_bars)
        etf_desc = container.plugin_manager.get(PluginCategory.TOOL, "get_etf_momentum_rotation")
        assert etf_desc is not None
        dispatched_fns.clear()
        await etf_desc.instance.execute(container, {"lookback_days": 15, "top_n": 2})
        assert "get_daily_bars_batch" in dispatched_fns
    finally:
        await container.shutdown()
