"""技术指标引擎、LLM/Magpie 配置文件协同与飞书 Card 2.0 推送单元测试。"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from app.ai.llm_config import LLMConfig, LLMConfigManager
from app.core.crypto import SecretCipher
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.engines.technical import BaseIndicator, TechnicalEngine
from app.notifiers.base import BaseNotifier, MetricItem, NotificationPayload, NotifyPriority
from app.notifiers.builtin.feishu import FeishuNotifier
from app.notifiers.dispatcher import NotifierDispatcher
from app.storage.db import DatabaseManager
from app.storage.models import NotifyChannel


class _DummyDoubleCloseIndicator(BaseIndicator):
    """用于测试外部技术指标插件热挂载。"""

    indicator_id = "double_close"
    name = "Double Close"

    def compute(self, df: pl.DataFrame) -> dict[str, list[float | None]]:
        return {"val": [round(float(v) * 2.0, 2) for v in df["close"].to_list()]}


def test_technical_engine_indicators_and_plugin() -> None:
    """验证向量化指标计算、筹码近似与外部指标插件挂载。"""
    start = date(2026, 1, 5)
    rows = []
    price = 10.0
    for i in range(90):
        price = round(price * (1.0 + (0.012 if i % 3 != 0 else -0.008)), 3)
        rows.append(
            {
                "trade_date": start + timedelta(days=i),
                "open": round(price * 0.99, 3),
                "high": round(price * 1.02, 3),
                "low": round(price * 0.98, 3),
                "close": price,
                "volume": 1_000_000.0 + i * 15_000.0,
                "amount": price * (1_000_000.0 + i * 15_000.0),
                "turnover_rate": 2.5,
            }
        )
    df = pl.DataFrame(rows)

    pm = PluginManager()
    pm.register(
        PluginDescriptor(
            plugin_id="double_close",
            name="Double Close",
            category=PluginCategory.INDICATOR,
            builtin=False,
            instance=_DummyDoubleCloseIndicator(),
        )
    )

    engine = TechnicalEngine(pm)
    res = engine.analyze(df)

    assert len(res["bars"]) == 90
    ind = res["indicators"]
    assert ind["ma5"][-1] is not None
    assert ind["ma60"][-1] is not None
    assert ind["boll_upper"][-1] > ind["boll_mid"][-1] > ind["boll_lower"][-1]
    assert ind["macd_dif"][-1] is not None
    assert ind["kdj_k"][-1] is not None
    assert ind["rsi6"][-1] is not None
    # 验证自定义插件输出已挂载
    assert ind["ext_double_close_val"][-1] == pytest.approx(round(rows[-1]["close"] * 2.0, 2))
    assert res["chip_summary"] is not None
    assert 0.0 <= res["chip_summary"]["profit_ratio"] <= 100.0
    assert res["levels"]["support_60d"] <= res["levels"]["resistance_60d"]


def test_llm_config_encryption_and_magpie_override(tmp_path: Path) -> None:
    """验证 llm.json 加密存储及兼容 Magpie 插件写入的明文结构热加载。"""
    cipher = SecretCipher(tmp_path / ".master.key")
    cfg_path = tmp_path / "llm.json"
    mgr = LLMConfigManager(cfg_path, cipher)

    saved = LLMConfig(
        gateway_mode="litellm_direct",
        api_key="sk-my-secret-token",
        default_model="deepseek/deepseek-chat",
    )
    mgr.save(saved)
    assert mgr.resolve_model("fast") == saved.default_model

    # 磁盘文件内必须是密文
    raw_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert raw_disk["api_key"].startswith("enc:v1:")

    # 模拟 Magpie 插件外部写入明文连接参数，验证平滑读取
    magpie_written = {
        "gateway_mode": "magpie",
        "api_base": "http://127.0.0.1:3425/v1",
        "api_key": "magpie-local-key",
        "default_model": "openai/claude-sonnet-4",
        "fast_model": "openai/fast",
        "reasoning_model": "legacy/unused",
    }
    cfg_path.write_text(json.dumps(magpie_written), encoding="utf-8")
    reloaded = mgr.load()
    assert reloaded.gateway_mode == "magpie"
    assert reloaded.api_base == "http://127.0.0.1:3425/v1"
    assert reloaded.api_key == "magpie-local-key"
    assert reloaded.default_model == "openai/claude-sonnet-4"
    assert mgr.resolve_model() == reloaded.default_model
    assert mgr.resolve_model("fast") == "openai/fast"
    assert "reasoning_model" not in mgr.to_public_dict()
    mgr.save(reloaded)
    assert "reasoning_model" not in json.loads(cfg_path.read_text(encoding="utf-8"))


def test_feishu_card_v2_and_signature() -> None:
    """验证飞书交互卡片 2.0 结构完整性与加签确定性。"""
    notifier = FeishuNotifier()
    sig1 = notifier.build_signature("test-secret", 1700000000)
    sig2 = notifier.build_signature("test-secret", 1700000000)
    assert sig1 == sig2
    assert len(sig1) > 20

    payload = NotificationPayload(
        topic="auction.radar",
        priority=NotifyPriority.P1,
        title="集合竞价雷达播报",
        summary="早盘主线聚焦 AI 算力与半导体",
        metrics=[
            MetricItem(label="昨日涨停溢价", value="+3.25%", trend="up"),
            MetricItem(label="竞价爆量家数", value="18 家", trend="warn"),
        ],
        markdown_body="- **中芯国际**: 竞价高开 +4.2%",
        tags=["竞价", "主线"],
        action_url="http://localhost:5173/technical/688981.SH",
    )
    card = notifier.build_card_payload(payload)
    assert card["schema"] == "2.0"
    assert card["header"]["template"] == "orange"
    assert "[P1] 集合竞价雷达播报" in card["header"]["title"]["content"]
    assert any(el.get("tag") == "column_set" for el in card["body"]["elements"])
    assert any(el.get("tag") == "button" for el in card["body"]["elements"])


class _RecordingNotifier(BaseNotifier):
    channel_type = "mock_im"
    display_name = "Mock IM"

    def __init__(self) -> None:
        self.sent_titles: list[str] = []

    def validate_config(self, config: dict[str, Any]) -> None:
        return None

    async def send(self, config: dict[str, Any], payload: NotificationPayload) -> None:
        self.sent_titles.append(payload.title)


@pytest.mark.asyncio
async def test_notifier_dispatcher_cooldown_dedup(tmp_path: Path) -> None:
    """验证推送调度器在冷却窗口内自动去重，防止盘中刷屏。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    await db.initialize()
    try:
        cipher = SecretCipher(tmp_path / ".key")
        pm = PluginManager()
        rec = _RecordingNotifier()
        pm.register(PluginDescriptor(plugin_id="mock_im", name="Mock", category=PluginCategory.NOTIFIER, instance=rec))

        dispatcher = NotifierDispatcher(pm, db, cipher)
        async with db.session() as sess:
            ch = NotifyChannel(
                name="测试群",
                channel_type="mock_im",
                enabled=True,
                encrypted_config=dispatcher.encrypt_config({}),
                topics_json='["anomaly.*"]',
                min_priority="P2",
            )
            sess.add(ch)

        evt = NotificationPayload(
            topic="anomaly.rocket",
            priority=NotifyPriority.P1,
            title="火箭发射预警",
            dedup_key="600519.SH:rocket",
            cooldown_seconds=180,
        )
        r1 = await dispatcher.dispatch(evt)
        r2 = await dispatcher.dispatch(evt)
        assert r1[0]["status"] == "success"
        assert r2[0]["status"] == "skipped"
        assert len(rec.sent_titles) == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_notifier_dispatcher_preserves_full_alert_detail_and_migration(tmp_path: Path) -> None:
    """验证告警详情完整广播、NotifyLog.detail_json 落库解析及存量表幂等迁移。"""
    from sqlalchemy import select, text

    from app.api.v1.notify import _parse_notify_log_detail
    from app.core.event_bus import DomainEvent, event_bus
    from app.storage.models import NotifyLog

    db_path = tmp_path / "alert_detail.db"
    db = DatabaseManager(f"sqlite+aiosqlite:///{db_path.as_posix()}")
    await db.initialize()
    received: list[dict[str, Any]] = []

    async def _capture(evt: DomainEvent) -> None:
        received.append(dict(evt.payload))

    event_bus.subscribe("alert.triggered", _capture)
    try:
        cipher = SecretCipher(tmp_path / ".key")
        pm = PluginManager()
        dispatcher = NotifierDispatcher(pm, db, cipher)

        payload = NotificationPayload(
            topic="news.breaking_s",
            priority=NotifyPriority.P0,
            title="突发S级催化：政策催化全文归档测试",
            summary="这是用于列表预览的简要摘要。",
            metrics=[
                MetricItem(label="来源", value="财联社电报", trend="warn"),
                MetricItem(label="题材", value="AI算力", trend="up"),
            ],
            markdown_body="- **关联标的**：600519.SH\n\n### 完整正文标题\n\n这是完整的未截断快讯正文内容。",
            tags=["突发催化", "AI算力"],
            action_url="http://localhost:5173/news",
            action_label="查看突发催化与联动前排",
        )
        await dispatcher.dispatch(payload)

        assert any(
            item.get("title") == payload.title
            and "未截断快讯正文内容" in str(item.get("markdown_body") or "")
            and len(item.get("metrics") or []) == 2
            and item.get("action_label") == "查看突发催化与联动前排"
            for item in received
        )

        async with db.read_session() as sess:
            row = (await sess.execute(select(NotifyLog).order_by(NotifyLog.id.desc()))).scalars().first()
        assert row is not None
        detail = _parse_notify_log_detail(row.detail_json)
        assert detail["summary"] == payload.summary
        assert "未截断快讯正文内容" in detail["markdown_body"]
        assert detail["metrics"][0]["label"] == "来源"
        assert detail["tags"] == ["突发催化", "AI算力"]
        assert detail["action_url"] == "http://localhost:5173/news"
        assert detail["action_label"] == "查看突发催化与联动前排"

        # 兼容旧记录空 detail_json 或损坏 JSON
        legacy = _parse_notify_log_detail("")
        assert legacy == {
            "summary": "",
            "markdown_body": "",
            "metrics": [],
            "tags": [],
            "action_url": "",
            "action_label": "",
        }
        broken = _parse_notify_log_detail("{bad-json")
        assert broken["markdown_body"] == ""

        # 新库直接建立告警明细列，重启后校验同代数据。
        await db.close()
        await db.initialize()
        assert db._engine is not None
        async with db._engine.begin() as conn:
            cols = {r[1] for r in (await conn.execute(text("PRAGMA table_info(notify_logs)"))).fetchall()}
            assert "detail_json" in cols
    finally:
        event_bus.unsubscribe("alert.triggered", _capture)
        await db.close()


@pytest.mark.asyncio
async def test_intraday_news_sync_includes_full_content_in_markdown() -> None:
    """验证盘中 S 级突发催化推送在 markdown_body 中保留完整快讯正文。"""
    import asyncio
    from collections import OrderedDict
    from datetime import datetime

    from app.core.calendar import CN_TZ
    from app.engines.automation_micro import AutomationAlertEngineMicroMixin

    dispatched: list[NotificationPayload] = []

    class _StubNotifier:
        async def dispatch(self, payload: NotificationPayload) -> list[dict[str, Any]]:
            dispatched.append(payload)
            return []

    class _StubNewsEngine:
        async def get_news_feed(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "items": [
                    {
                        "id": 9001,
                        "importance": "S",
                        "source": "财联社电报",
                        "published_at": "2026-12-30 10:58:05",
                        "title": "【重磅】关于推进算力基础设施高质量发展的行动计划全文发布",
                        "content": "完整正文段落A：" + "超长内容测试" * 40 + "完整正文结尾标记XYZ",
                        "themes": ["AI算力", "数字经济"],
                        "symbols": ["603019.SH", "000977.SZ"],
                    }
                ]
            }

    class _Harness(AutomationAlertEngineMicroMixin):
        def __init__(self) -> None:
            self._news_sync_lock = asyncio.Lock()
            self._seen_s_news_ids: OrderedDict[int, None] = OrderedDict()
            self._web_base = "http://localhost:5173"
            self._notifier = _StubNotifier()

    harness = _Harness()
    res = await harness.run_intraday_news_sync(
        _StubNewsEngine(), now=datetime(2026, 12, 30, 10, 58, 10, tzinfo=CN_TZ)
    )
    assert res["s_pushed"] == 1
    assert len(dispatched) == 1
    sent = dispatched[0]
    assert sent.topic == "news.breaking_s"
    assert "完整正文结尾标记XYZ" in sent.markdown_body
    assert "603019.SH" in sent.markdown_body
    assert sent.action_url == "http://localhost:5173/news"
