"""FastAPI 端到端集成测试（验证路由装配、依赖容器、插件注册与 API 契约）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.container import AppContainer
from app.core.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_api_core_endpoints_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """使用隔离临时目录验证核心 REST API 完整生命周期。"""
    test_settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=test_settings)
    await container.startup()

    # 将全局容器指向隔离测试实例
    monkeypatch.setattr("app.container._container", container)
    monkeypatch.setattr("app.api.v1.system.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.market.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.watchlist.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.ai.get_container", lambda: container)
    monkeypatch.setattr("app.api.v1.notify.get_container", lambda: container)

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. 健康探针与数据源列表
            r_health = await client.get("/api/v1/system/health")
            assert r_health.status_code == 200
            body = r_health.json()
            assert body["status"] == "ok"
            provider_ids = {p["provider_id"] for p in body["providers"]}
            assert {"fuyao", "tencent", "akshare", "baostock", "sse", "szse", "bse"}.issubset(provider_ids)

            # 2. 拼音首字母证券检索（种子数据：gzmt -> 贵州茅台）
            for keyword in ("600519", "茅台", "GZMT", "guizhoumaotai", "gui zhou mao tai", "maotai"):
                r_search = await client.get("/api/v1/market/search", params={"q": keyword})
                assert r_search.status_code == 200
                assert any(item["symbol"] == "600519.SH" for item in r_search.json()["items"]), keyword
            literal = await client.get("/api/v1/market/search", params={"q": "%"})
            assert literal.json()["items"] == []

            # 3. 推送渠道类型列表（飞书排第一位）
            r_types = await client.get("/api/v1/notify/types")
            assert r_types.status_code == 200
            types = [t["channel_type"] for t in r_types.json()["items"]]
            assert types[0] == "feishu"
            assert {"feishu", "wechat", "dingtalk", "email"}.issubset(set(types))

            # 4. 飞书推送渠道创建与敏感字段脱敏检查
            r_ch = await client.post(
                "/api/v1/notify/channels",
                json={
                    "name": "测试飞书群",
                    "channel_type": "feishu",
                    "enabled": True,
                    "config": {
                        "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/test-secret-1234",
                        "secret": "my-feishu-sign-secret",
                    },
                    "topics": ["*"],
                    "min_priority": "P2",
                },
            )
            assert r_ch.status_code == 200
            r_list = await client.get("/api/v1/notify/channels")
            assert r_list.status_code == 200
            ch_cfg = r_list.json()["items"][0]["config"]
            assert "*" in ch_cfg["webhook_url"]
            assert "test-secret" not in ch_cfg["webhook_url"]

            # 5. AI 网关配置查询与切换
            r_ai = await client.get("/api/v1/ai/config")
            assert r_ai.status_code == 200
            assert "presets" in r_ai.json()

            # 6. 插件注册表
            r_plg = await client.get("/api/v1/system/plugins")
            assert r_plg.status_code == 200
            assert len(r_plg.json()["items"]) >= 8

            # 7. 手动补齐历史日K（验证响应契约与结构化 result，杜绝 ResponseValidationError 500）
            async def _fake_hydrate(batch_size: int = 60) -> int:
                return min(3, batch_size)

            monkeypatch.setattr(container.market_sync, "hydrate_lake_batch", _fake_hydrate)
            r_hyd = await client.post("/api/v1/system/lake-hydrate", params={"batch_size": 20})
            assert r_hyd.status_code == 200, r_hyd.text
            hyd_body = r_hyd.json()
            assert hyd_body["ok"] is True
            assert hyd_body["result"] == {"hydrated_count": 3, "batch_size": 20}
            assert "tables" in hyd_body["health"]
    finally:
        await container.shutdown()
