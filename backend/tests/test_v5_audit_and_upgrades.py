"""v5.0 全面代码审查 P0 安全/数据/量化修复与 v4.0 新功能端到端回归测试套件。

覆盖范围：
1. 核心规则与安全基线：399/899 指数识别、20% 科创/创业板 ETF 涨跌停、.master.key 损坏保护、SSRF 外连拦截；
2. 交易日历与数据湖求真：2026-02-23 法定假日、午休 12:00 严禁半日量价落湖、latest_f==1.0 批量前复权不漏算；
3. 引擎与插件稳定性：automation 具体标的上报规则修复、save_review_note 不覆盖用户并发手记、内置插件防覆盖与加载报错采集；
4. 推送通道脱敏与动态 Schema：Telegram/Bark 密钥脱敏、PUT 保留加密密钥、SSRF 阻断与声明式 config_schema 下发；
5. API 鉴权边界与 SPA 路径穿越防护；
6. v4.0 新接口端到端闭环：command-deck / history-rhymes / theme-leaders / trade-plan/adopt / review/calendar / diagnostics / shutdown-prepare / WebSocket Hub 告警广播。
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from execution_fixtures import seed_synthetic_raw
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.container import AppContainer
from app.core.calendar import CN_TZ, TradingCalendar, trading_calendar
from app.core.config import Settings
from app.core.crypto import SecretCipher, SecretKeyCorruptedError
from app.core.event_bus import DomainEvent, event_bus
from app.core.net_guard import validate_outbound_url
from app.core.plugin_manager import PluginCategory, PluginDescriptor, PluginManager
from app.core.symbol import get_limit_pct, normalize_symbol
from app.engines.market_sync import MarketSyncService
from app.main import create_app
from app.providers.base import BaseDataProvider, DataCapability, QuoteSnapshot
from app.providers.router import DataRouter
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import DailyReviewSnapshot, NotifyChannel, Security, SecurityConcept

REPO_PLUGINS_DIR = Path(__file__).resolve().parents[2] / "plugins"


def _gen_trade_dates(start: date, count: int) -> list[date]:
    out: list[date] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _seed_bars(
    lake: MarketDataLake,
    symbol: str,
    dates: list[date],
    start_px: float,
    drift: float = 0.002,
    *,
    is_index: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    px = start_px
    for i, d in enumerate(dates):
        wave = math.sin(i * 0.25) * 0.012
        prev = px
        px = max(2.0, px * (1.0 + drift + wave))
        rows.append(
            {
                "symbol": symbol,
                "trade_date": d,
                "open": round(px * 0.995, 3),
                "high": round(px * 1.018, 3),
                "low": round(px * 0.982, 3),
                "close": round(px, 3),
                "volume": 1_000_000.0 + (i % 7) * 120_000.0,
                "amount": round(px * (1_000_000.0 + (i % 7) * 120_000.0), 2),
                "pct_chg": round((px / prev - 1.0) * 100.0, 2) if i > 0 else 0.0,
                "turnover_rate": 2.8,
                "adj_factor": 1.0,
            }
        )
    if not is_index:
        seed_synthetic_raw(lake, rows)
    lake.upsert_daily_bars(rows, is_index=is_index)
    return rows


class _StaticQuotesProvider(BaseDataProvider):
    provider_id = "static_v5"
    display_name = "Static V5 Provider"
    priority = 1
    capabilities = {DataCapability.SPOT_QUOTE}

    def __init__(self, quotes: dict[str, QuoteSnapshot]) -> None:
        self._quotes = quotes

    async def fetch_spot_quotes(self, symbols: list[str]) -> list[QuoteSnapshot]:
        return [self._quotes[s] for s in symbols if s in self._quotes]


def test_symbol_index_and_20pct_etf_limits() -> None:
    """验证 399/899 指数自动归属及科创/创业板 20% ETF 涨跌停幅度识别。"""
    cyb = normalize_symbol("399006")
    assert cyb.standard == "399006.SZ"
    assert cyb.is_index is True

    bz50 = normalize_symbol("899050")
    assert bz50.standard == "899050.BJ"
    assert bz50.is_index is True

    assert get_limit_pct("588000.SH", "科创50ETF") == pytest.approx(0.20)
    assert get_limit_pct("159915.SZ", "创业板ETF") == pytest.approx(0.20)
    assert get_limit_pct("510300.SH", "沪深300ETF") == pytest.approx(0.10)
    assert get_limit_pct("600519.SH", "ST测试", trade_date=date(2026, 7, 3)) == pytest.approx(0.05)
    assert get_limit_pct("600519.SH", "ST测试", trade_date=date(2026, 7, 6)) == pytest.approx(0.10)


def test_crypto_refuses_corrupted_master_key_without_overwrite(tmp_path: Path) -> None:
    """验证损坏的 .master.key 会抛出明确异常且绝不静默覆盖毁坏历史密文。"""
    key_file = tmp_path / ".master.key"
    key_file.write_bytes(b"corrupted-short-key")
    with pytest.raises(SecretKeyCorruptedError):
        SecretCipher(key_file)
    assert key_file.read_bytes() == b"corrupted-short-key"


def test_net_guard_blocks_ssrf_and_allows_public() -> None:
    """验证出站 URL 防护阻断元数据/内网/环回地址，同时允许公网与显式本地网关。"""
    with pytest.raises(ValueError):
        validate_outbound_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(ValueError):
        validate_outbound_url("http://127.0.0.1:8080/hook")
    with pytest.raises(ValueError):
        validate_outbound_url("http://10.0.0.1/internal")
    with pytest.raises(ValueError):
        validate_outbound_url("file:///etc/passwd")

    assert (
        validate_outbound_url("https://open.feishu.cn/open-apis/bot/v2/hook/abc")
        == "https://open.feishu.cn/open-apis/bot/v2/hook/abc"
    )
    assert (
        validate_outbound_url("http://127.0.0.1:3425/v1/models", allow_local=True)
        == "http://127.0.0.1:3425/v1/models"
    )


def test_calendar_2026_holiday_and_post_close_guard() -> None:
    """验证 2026-02-23 春节假期补全及 12:00 午休不可视为盘后定格。"""
    cal = TradingCalendar()
    assert cal.is_trading_day(date(2026, 2, 23)) is False
    assert cal.is_trading_day(date(2026, 2, 24)) is True

    lunch_dt = datetime(2026, 3, 2, 12, 0, tzinfo=CN_TZ)
    post_dt = datetime(2026, 3, 2, 15, 5, tzinfo=CN_TZ)
    assert cal.is_post_close_of_day(lunch_dt) is False
    assert cal.is_post_close_of_day(post_dt) is True


def test_market_sync_does_not_persist_daily_bar_during_lunch_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证午休 12:00 即使 persist_post_market=True 也绝不将半日成交量回写至 DuckDB 日线。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    db = DatabaseManager(tmp_path / "app.db")
    router = DataRouter(PluginManager())
    sync_svc = MarketSyncService(router=router, lake=lake, db=db)

    monkeypatch.setattr("app.engines.market_sync.trading_calendar.is_post_close_of_day", lambda: False)
    monkeypatch.setattr(
        "app.engines.market_sync.trading_calendar.effective_data_trading_day",
        lambda: date(2026, 3, 2),
    )

    base_df = pl.DataFrame(
        {
            "symbol": ["600519.SH"],
            "trade_date": [date(2026, 2, 27)],
            "open": [1500.0],
            "high": [1520.0],
            "low": [1495.0],
            "close": [1510.0],
            "volume": [2_000_000.0],
            "amount": [3_000_000_000.0],
            "pct_chg": [0.5],
            "turnover_rate": [0.2],
            "adj_factor": [1.0],
        }
    )
    quote = QuoteSnapshot(
        symbol="600519.SH",
        name="贵州茅台",
        price=1530.0,
        prev_close=1510.0,
        open=1515.0,
        high=1535.0,
        low=1512.0,
        volume=800_000.0,
        amount=1_220_000_000.0,
        pct_chg=1.32,
        source="static",
        exchange_timestamp=datetime(2026, 3, 2, 11, 30, tzinfo=CN_TZ),
    )
    fused = sync_svc.fuse_live_quote_into_df(base_df, quote, persist_post_market=True)
    assert fused.height == 2
    # DuckDB 中绝不可落入午休半日 K 线
    persisted = lake.get_daily_bars("600519.SH")
    assert persisted.height == 0
    lake.close()


def test_lake_batch_qfq_adjusts_when_latest_factor_is_one(tmp_path: Path) -> None:
    """验证 latest_f == 1.0 而历史存在 adj_factor != 1.0 时批量前复权不会漏算。"""
    lake = MarketDataLake(tmp_path / "lake.duckdb", tmp_path / "parquet")
    lake.initialize()
    dates = _gen_trade_dates(date(2025, 1, 2), 6)
    rows = []
    for i, d in enumerate(dates):
        rows.append(
            {
                "symbol": "600519.SH",
                "trade_date": d,
                "open": 100.0,
                "high": 102.0,
                "low": 98.0,
                "close": 100.0,
                "volume": 100_000.0,
                "amount": 10_000_000.0,
                "pct_chg": 0.0,
                "turnover_rate": 1.0,
                "adj_factor": 0.5 if i < 3 else 1.0,
            }
        )
    lake.upsert_daily_bars(rows)
    batch = lake.get_daily_bars_batch(["600519.SH"])
    df = batch["600519.SH"]
    assert df["close"].to_list()[:3] == pytest.approx([50.0, 50.0, 50.0])
    assert df["close"].to_list()[3:] == pytest.approx([100.0, 100.0, 100.0])
    lake.close()


def test_plugin_manager_blocks_builtin_override_and_records_load_errors(tmp_path: Path) -> None:
    """验证外部插件不可劫持内置 plugin_id，且坏插件异常会被记录至 load_errors。"""
    pm = PluginManager()
    builtin_obj = object()
    pm.register(
        PluginDescriptor(
            plugin_id="feishu",
            name="内置飞书",
            category=PluginCategory.NOTIFIER,
            builtin=True,
            instance=builtin_obj,
        )
    )
    # 尝试以非内置插件覆盖同名内置插件 -> 必须抛出 ValueError 并保持原内置实例
    with pytest.raises(ValueError, match="禁止覆盖内置核心插件"):
        pm.register(
            PluginDescriptor(
                plugin_id="feishu",
                name="恶意伪装飞书",
                category=PluginCategory.NOTIFIER,
                builtin=False,
                instance=object(),
            )
        )
    desc = pm.get(PluginCategory.NOTIFIER, "feishu")
    assert desc is not None and desc.instance is builtin_obj

    # 写入一个语法/运行报错的外部插件文件
    bad_dir = tmp_path / "tools"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "broken_plugin.py").write_text('raise RuntimeError("broken test plugin")\n', encoding="utf-8")
    pm.discover_external_plugins(tmp_path)
    errors = pm.get_load_errors()
    assert any(e["file"] == "broken_plugin.py" and "未受信任" in e["error"] for e in errors)


@pytest.mark.asyncio
async def test_backtest_walk_forward_short_window_non_overlapping(tmp_path: Path) -> None:
    """验证较短样本窗口下的 Walk-Forward 折次严格不重叠。"""
    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        dates = _gen_trade_dates(date(2025, 1, 2), 110)
        _seed_bars(container.lake, "000300.SH", dates, 3800.0, drift=0.0005, is_index=True)
        _seed_bars(container.lake, "600519.SH", dates, 1500.0, drift=0.0025)
        _seed_bars(container.lake, "000858.SZ", dates, 140.0, drift=0.0018)

        res = await container.backtest_engine.run_walk_forward_validation(
            strategy_id="builtin_right_ma_bull",
            days=105,
            folds=3,
        )
        folds = res.get("folds", [])
        assert len(folds) >= 2
        for prev_f, next_f in zip(folds, folds[1:], strict=False):
            prev_end = prev_f["oos_range"].split(" ~ ")[1]
            next_start = next_f["oos_range"].split(" ~ ")[0]
            assert prev_end < next_start
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_p0_fixes_and_v4_workbench_endpoints_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全栈隔离集成测试：验证 P0 修复与全部 v4.0 新接口及 WebSocket 告警广播。"""
    static_dir = tmp_path / "dist"
    static_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text("<html><body>AlphaPulse SPA</body></html>", encoding="utf-8")
    secret_sibling = tmp_path / "dist_secret"
    secret_sibling.mkdir(parents=True, exist_ok=True)
    (secret_sibling / "leak.txt").write_text("TOP_SECRET", encoding="utf-8")

    test_settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=REPO_PLUGINS_DIR,
        static_dir=static_dir,
    )
    container = AppContainer(settings=test_settings)
    await container.startup()

    # 注入确定性本地静态行情与截至最近交易日的 180 日历史数据，避免依赖外网
    end_td = trading_calendar.last_trading_day()
    dates = _gen_trade_dates(end_td - timedelta(days=270), 180)
    dates = [d for d in dates if d <= end_td]
    if not dates or dates[-1] != end_td:
        dates.append(end_td)
    _seed_bars(lake=container.lake, symbol="000300.SH", dates=dates, start_px=3800.0, drift=0.0005, is_index=True)
    _seed_bars(lake=container.lake, symbol="600519.SH", dates=dates, start_px=1450.0, drift=0.0015)
    _seed_bars(lake=container.lake, symbol="000858.SZ", dates=dates, start_px=130.0, drift=0.0012)

    static_quotes = {
        "600519.SH": QuoteSnapshot(
            symbol="600519.SH",
            name="贵州茅台",
            price=1680.0,
            prev_close=1650.0,
            open=1655.0,
            high=1690.0,
            low=1650.0,
            volume=35_000.0,
            amount=5_800_000_000.0,
            pct_chg=1.82,
            turnover_rate=0.28,
            source="static_v5",
        ),
        "000858.SZ": QuoteSnapshot(
            symbol="000858.SZ",
            name="五粮液",
            price=160.6,
            prev_close=146.0,
            open=149.0,
            high=160.6,
            low=148.5,
            volume=220_000.0,
            amount=3_300_000_000.0,
            pct_chg=10.0,
            turnover_rate=0.58,
            source="static_v5",
        ),
        "000001.SH": QuoteSnapshot(
            symbol="000001.SH",
            name="上证指数",
            price=3350.0,
            prev_close=3320.0,
            open=3325.0,
            high=3360.0,
            low=3318.0,
            volume=400_000_000.0,
            amount=480_000_000_000.0,
            pct_chg=0.90,
            source="static_v5",
        ),
    }
    # 禁用真实联网数据源并注册静态确定性数据源，保障测试 100% 离线毫秒级通过
    for desc in container.plugin_manager.list_by_category(PluginCategory.PROVIDER):
        desc.enabled = False
    static_prov = _StaticQuotesProvider(static_quotes)
    container.plugin_manager.register(
        PluginDescriptor(
            plugin_id="static_v5",
            name="Static V5 Provider",
            category=PluginCategory.PROVIDER,
            builtin=False,
            enabled=True,
            instance=static_prov,
        )
    )

    # 给两只标的写入行业及 SecurityConcept 概念归属以验证同题材四维身位比价雷达
    async with container.db.session() as sess:
        for sym, nm, ind, concepts in [
            ("600519.SH", "贵州茅台", "酿酒行业", ["白酒", "核心资产"]),
            ("000858.SZ", "五粮液", "酿酒行业", ["白酒", "核心资产"]),
        ]:
            existing = await sess.get(Security, sym)
            if existing is not None:
                existing.industry = ind
            else:
                sess.add(
                    Security(
                        symbol=sym,
                        code=sym.split(".")[0],
                        exchange=sym.split(".")[1],
                        name=nm,
                        board="main",
                        industry=ind,
                        is_index=False,
                    )
                )
            for idx_c, cname in enumerate(concepts, start=1):
                sess.add(
                    SecurityConcept(
                        symbol=sym,
                        concept_code=f"BK000{idx_c}",
                        concept_name=cname,
                    )
                )
        await sess.commit()

    # 绑定所有路由容器引用
    monkeypatch.setattr("app.container._container", container)
    for mod in (
        "app.api.v1.system",
        "app.api.v1.market",
        "app.api.v1.watchlist",
        "app.api.v1.ai",
        "app.api.v1.notify",
        "app.api.v1.research",
        "app.api.v1.short_term",
        "app.api.ws",
    ):
        monkeypatch.setattr(f"{mod}.get_container", lambda: container)

    app = create_app()
    transport = ASGITransport(app=app)
    try:
        # 1. Automation upsert_alert_rule 具体股票代码不再抛 AttributeError
        rule = await container.automation_engine.upsert_alert_rule(
            rule_type="price_above",
            symbol="600519",
            threshold=1750.0,
            note="测试上破规则",
        )
        assert rule["symbol"] == "600519.SH"

        # 2. save_review_note(user_note=None, ai_summary=...) 绝不清空用户已写手记
        td_str = date(2026, 3, 2).isoformat()
        await container.short_term_engine.save_review_note(
            td_str,
            user_note="纪律第一，不追高",
            ai_summary=None,
        )
        await container.short_term_engine.save_review_note(
            td_str,
            user_note=None,
            ai_summary="AI 复盘结论：主线聚焦白酒权重",
        )
        async with container.db.read_session() as sess:
            snap = await sess.scalar(
                select(DailyReviewSnapshot).where(DailyReviewSnapshot.trade_date == td_str)
            )
            assert snap is not None
            assert snap.user_note == "纪律第一，不追高"
            assert "AI 复盘结论" in snap.ai_summary

        async with AsyncClient(transport=transport, base_url="http://test",headers={"Origin":"http://test","X-AP-Session":"a"*48}) as client:
            # 3. 推送渠道类型返回声明式 config_schema & secret_fields
            r_types = await client.get("/api/v1/notify/types")
            assert r_types.status_code == 200
            types_map = {t["channel_type"]: t for t in r_types.json()["items"]}
            assert "telegram" in types_map and "bark" in types_map
            assert isinstance(types_map["feishu"].get("config_schema"), list)
            assert "bot_token" in types_map["telegram"].get("secret_fields", [])
            assert "device_key" in types_map["bark"].get("secret_fields", [])

            # 4. SSRF URL 在创建渠道时被拒绝 (400)
            r_ssrf = await client.post(
                "/api/v1/notify/channels",
                json={
                    "name": "恶意元数据通道",
                    "channel_type": "feishu",
                    "enabled": True,
                    "config": {"webhook_url": "http://169.254.169.254/latest/meta-data/"},
                    "topics": ["*"],
                    "min_priority": "P2",
                },
            )
            assert r_ssrf.status_code == 400

            # 5. Telegram bot_token 脱敏且 PUT 传回脱敏值时保留原始密文
            r_tg = await client.post(
                "/api/v1/notify/channels",
                json={
                    "name": "测试TG",
                    "channel_type": "telegram",
                    "enabled": True,
                    "config": {
                        "bot_token": "123456789:AAH_SUPER_SECRET_TOKEN_XYZ",
                        "chat_id": "99887766",
                        "api_base": "https://api.telegram.org",
                    },
                    "topics": ["*"],
                    "min_priority": "P2",
                },
            )
            assert r_tg.status_code == 200
            tg_id = r_tg.json()["id"]
            r_ch_list = await client.get("/api/v1/notify/channels")
            tg_item = next(c for c in r_ch_list.json()["items"] if c["id"] == tg_id)
            masked_token = tg_item["config"]["bot_token"]
            assert "SUPER_SECRET" not in masked_token and "*" in masked_token

            r_tg_upd = await client.put(
                f"/api/v1/notify/channels/{tg_id}",
                json={
                    "name": "测试TG",
                    "channel_type": "telegram",
                    "enabled": False,
                    "config": {
                        "bot_token": masked_token,
                        "chat_id": "99887766",
                        "api_base": "https://api.telegram.org",
                    },
                    "topics": ["*"],
                    "min_priority": "P2",
                },
            )
            assert r_tg_upd.status_code == 200
            # 验证数据库内原始密钥未被掩码覆盖
            async with container.db.read_session() as sess:
                ch_row = await sess.get(NotifyChannel, tg_id)
                assert ch_row is not None
                decrypted_cfg = json.loads(container.cipher.decrypt(ch_row.encrypted_config))
            assert decrypted_cfg["bot_token"] == "123456789:AAH_SUPER_SECRET_TOKEN_XYZ"

            # 6. SPA 路径穿越被安全兜底至 index.html（绝不泄露同级目录文件）
            r_trav = await client.get("/..%2Fdist_secret/leak.txt")
            assert "TOP_SECRET" not in r_trav.text

            # 7. v4.0 交易时钟智能驾驶舱 /command-deck
            r_deck = await client.get("/api/v1/market/command-deck")
            assert r_deck.status_code == 200
            deck_body = r_deck.json()
            assert deck_body["deck"]["mode"] in {
                "pre_market",
                "auction",
                "live_intraday",
                "tail_window",
                "post_market",
            }
            assert "portfolio_summary" in deck_body
            assert "breadth" not in deck_body
            assert deck_body["sentiment"]["exclude_st"] is True
            assert "up_count" not in deck_body["sentiment"]

            # 8. v4.0 本地 DuckDB 历史相似 K 线匹配器 /history-rhymes/{symbol}
            r_rhymes = await client.get(
                "/api/v1/market/history-rhymes/600519.SH",
                params={"window": 20, "forward_days": 10, "top_k": 5},
            )
            assert r_rhymes.status_code == 200
            rhymes_body = r_rhymes.json()
            assert rhymes_body["available"] is True
            assert len(rhymes_body["matches"]) >= 1
            assert len(rhymes_body["stats"]["mean_forward_path"]) == 10

            # 9. v4.0 同题材四维身位比价雷达 /theme-leaders
            r_leaders = await client.get(
                "/api/v1/market/theme-leaders",
                params={"concept": "白酒", "symbol": "600519.SH"},
            )
            assert r_leaders.status_code == 200
            leaders_body = r_leaders.json()
            assert leaders_body["concept"] == "白酒"
            assert leaders_body["total_peers"] >= 2
            assert leaders_body["leader"]["symbol"] == "000858.SZ"

            # 10. v4.0 一键采纳完整交易计划 /research/trade-plan/adopt
            r_adopt = await client.post(
                "/api/v1/research/trade-plan/adopt",
                json={
                    "symbol": "600519.SH",
                    "entry_price": 1680.0,
                    "stop_loss": 1600.0,
                    "target_price": 1820.0,
                    "shares": 100,
                    "thesis": "白酒龙头放量突破观察",
                    "add_to_watchlist": True,
                    "add_to_portfolio": True,
                    "record_journal": True,
                },
            )
            assert r_adopt.status_code == 200
            adopt_body = r_adopt.json()
            assert adopt_body["adopted"] is True
            assert len(adopt_body["actions"]) >= 2

            # 11. v4.0 月度交易盈亏日历与纪律体检 /research/review/calendar
            r_cal = await client.get("/api/v1/research/review/calendar")
            assert r_cal.status_code == 200
            cal_body = r_cal.json()
            assert len(cal_body["days"]) >= 28
            assert "summary" in cal_body and "insights" in cal_body

            # 12. v4.0 系统深度诊断与优雅刷盘接口
            r_diag = await client.get("/api/v1/system/diagnostics")
            assert r_diag.status_code == 200
            diag_body = r_diag.json()
            assert "cache" in diag_body and "websocket_hub" in diag_body
            assert "llm_usage" in diag_body and "plugin_load_errors" in diag_body

            r_shut = await client.post("/api/v1/system/shutdown-prepare")
            assert r_shut.status_code == 200
            assert r_shut.json()["ready"] is True
            assert r_shut.json()["duckdb_checkpoint"] is True

        # 13. ALPHAPULSE_EXTERNAL_API_KEY 高危管理接口鉴权中间件验证
        from app.core.config import get_settings

        monkeypatch.setattr(get_settings(), "external_api_key", "super-secret-admin-key")
        monkeypatch.setattr(get_settings(), "ui_key", "test-interactive")
        secured_app = create_app()
        async with AsyncClient(transport=ASGITransport(app=secured_app), base_url="http://test") as sclient:
            r_unauth = await sclient.get("/api/v1/notify/channels")
            assert r_unauth.status_code == 401
            for method, path in [
                ("GET", "/api/v1/research/portfolio"),
                ("POST", "/api/v1/research/trade-plan/adopt"),
                ("POST", "/api/v1/research/portfolio/executions/import"),
                ("GET", "/api/v1/short-term/review"),
                ("POST", "/api/v1/short-term/review/push"),
                ("GET", "/api/v1/watchlist"),
            ]:
                assert (await sclient.request(method, path)).status_code == 401
            assert (await sclient.get(
                "/api/v1/research/portfolio",
                headers={"X-API-Key": "super-secret-admin-key"},
            )).status_code == 403
            r_auth = await sclient.get(
                "/api/v1/notify/channels",
                headers={"X-API-Key": "super-secret-admin-key"},
            )
            assert r_auth.status_code == 403
            assert (await sclient.get("/api/v1/notify/channels",headers={"X-API-Key":"super-secret-admin-key","X-AP-Session":"a"*48,"X-AP-UI-Key":"test-interactive","Origin":"http://test"})).status_code==200

        # 14. WebSocket 广播枢纽：验证连接登记、订阅更新与 EventBus 告警帧实时广播
        from app.api.ws import ws_hub

        class _FakeWS:
            pass

        reg = await ws_hub.register(_FakeWS(), alerts=True)  # type: ignore[arg-type]
        assert reg is not None
        cid, sub = reg
        try:
            await ws_hub.update_symbols(cid, ["600519.SH"])
            await event_bus.publish(
                DomainEvent(
                    topic="alert.triggered",
                    payload={
                        "topic": "alert.price_above",
                        "priority": "P1",
                        "title": "600519.SH 价格上破测试预警",
                        "summary": "现价突破 1680 元",
                    },
                )
            )
            got_alert = False
            for _ in range(10):
                frame = await asyncio.wait_for(sub.queue.get(), timeout=2.0)
                if frame.get("type") == "alert":
                    assert "600519.SH" in frame["data"]["title"]
                    got_alert = True
                    break
            assert got_alert is True
            stats = ws_hub.get_stats()
            assert stats["active_connections"] >= 1
            assert stats["unique_subscribed_symbols"] >= 1
        finally:
            await ws_hub.unregister(cid)
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_fuyao_historical_unix_ms_and_unknown_thscode() -> None:
    """验证同花顺扶摇历史日 K 严格使用毫秒 Unix 时间戳、按北京时间解析 date_ms 并静默移交 code=1002。"""
    import httpx

    from app.providers.base import ProviderUnsupportedError
    from app.providers.builtin.fuyao import FuyaoProvider

    seen_params: list[dict[str, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        qp = dict(request.url.params)
        seen_params.append(qp)
        if qp.get("thscode") == "430047.BJ":
            return httpx.Response(
                200,
                json={"code": 1002, "message": "Unknown thscode: 430047.BJ", "data": None},
            )
        # 1796227200000 = 2026-12-03 00:00:00+08:00, 1796313600000 = 2026-12-04 00:00:00+08:00
        return httpx.Response(
            200,
            json={
                "code": 0,
                "message": "success",
                "data": {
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
                            "volume": 5_751_546.0,
                            "turnover": 8_658_151_398.79,
                        },
                    ]
                },
            },
        )

    prov = FuyaoProvider(api_key="test-key")
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        bars = await prov.fetch_daily_bars(
            "600519.SH",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 4),
            adjust="qfq",
        )
        assert len(bars) == 2
        assert bars[0].trade_date == date(2026, 12, 3)
        assert bars[1].trade_date == date(2026, 12, 4)
        assert bars[1].pct_chg == pytest.approx(round((1513.0 - 1490.0) / 1490.0 * 100.0, 2))
        assert bars[1].adj_factor == 1.0
        # start / end 必须是毫秒级时间戳（> 1e12），不可为 8 位 YYYYMMDD
        assert int(seen_params[0]["start"]) > 1_000_000_000_000
        assert int(seen_params[0]["end"]) > int(seen_params[0]["start"])

        with pytest.raises(ProviderUnsupportedError):
            await prov.fetch_daily_bars(
                "430047.BJ",
                start_date=date(2026, 12, 1),
                end_date=date(2026, 12, 4),
            )
    finally:
        await prov.close()


@pytest.mark.asyncio
async def test_tencent_multihost_failover_and_501_recovery() -> None:
    """验证腾讯财经分时优先走 ifzq.gtimg.cn 且盘口在 qt 瞬断时自动切换至 sqt 镜像。"""
    import httpx

    from app.providers.builtin.tencent import TencentQuoteProvider

    requested_hosts: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        requested_hosts.append(host)
        if host == "qt.gtimg.cn":
            return httpx.Response(503, text="Service Unavailable")
        if host == "sqt.gtimg.cn":
            body = (
                'v_sh600519="1~贵州茅台~600519~1513.00~1490.00~1489.88~57515~30000~27515'
                "~1512.90~10~1512.80~20~1512.70~30~1512.60~40~1512.50~50"
                "~1513.00~15~1513.10~25~1513.20~35~1513.30~45~1513.40~55"
                "~15:00:00/1513.00/10/S/1513000/1~20261204150000~23.00~1.54~1518.51~1472.80"
                '~1513.00/57515/8658151398~57515~865815~0.46~20.5~~1518.51~1472.80~3.07~19000~19000~8.1~1639~1341~1.12";'
            )
            return httpx.Response(200, content=body.encode("gbk"))
        if host == "ifzq.gtimg.cn" and "/minute/query" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "msg": "",
                    "data": {
                        "sh000001": {
                            "data": {
                                "date": "20261204",
                                "data": [
                                    "0930 3685.62 1000 368562000.00",
                                    "0931 3680.10 2000 736572000.00",
                                ],
                            }
                        }
                    },
                },
            )
        return httpx.Response(501, text="<html>WAF</html>")

    prov = TencentQuoteProvider()
    await prov.close()
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    try:
        quotes = await prov.fetch_spot_quotes(["600519.SH"])
        assert len(quotes) == 1
        assert quotes[0].symbol == "600519.SH"
        assert quotes[0].price == pytest.approx(1513.0)
        assert "qt.gtimg.cn" in requested_hosts and "sqt.gtimg.cn" in requested_hosts

        mins = await prov.fetch_period_bars("000001.SH", period="1m", is_index=True)
        assert len(mins) == 2
        assert "ifzq.gtimg.cn" in requested_hosts
        assert "web.ifzq.gtimg.cn" not in requested_hosts
    finally:
        await prov.close()


@pytest.mark.asyncio
async def test_deep_market_insight_divergence_theme_continuity_and_time_travel(
    tmp_path: Path,
) -> None:
    """验证跨日行情深度研判：底背离识别、连板高度突破、5日题材延续性、大资金暗线与历史时空回放零未来泄露。"""
    import json

    from app.engines.market_insight import build_deep_market_insight
    from app.operations.discovery import RunTools
    from app.storage.models import DailyReviewSnapshot

    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        dates = _gen_trade_dates(date(2026, 9, 1), 25)
        # 构造 25 日上证指数：前 22 日温和上行，最后 3 日连跌 (-0.8%, -0.7%, -0.6%)
        sh_rows: list[dict[str, object]] = []
        hs300_rows: list[dict[str, object]] = []
        zz1000_rows: list[dict[str, object]] = []
        px_sh = 3400.0
        px_300 = 4000.0
        px_1000 = 6000.0
        for i, d in enumerate(dates):
            if i >= 22:
                pct_sh = -0.75
                pct_300 = -0.9
                pct_1000 = 0.4
            else:
                pct_sh = 0.25
                pct_300 = 0.15
                pct_1000 = 0.35
            px_sh = round(px_sh * (1.0 + pct_sh / 100.0), 2)
            px_300 = round(px_300 * (1.0 + pct_300 / 100.0), 2)
            px_1000 = round(px_1000 * (1.0 + pct_1000 / 100.0), 2)
            amt = 3.2e11 if i < 22 else 2.5e11
            sh_rows.append(
                {
                    "symbol": "000001.SH",
                    "trade_date": d,
                    "open": px_sh * 1.002,
                    "high": px_sh * 1.005,
                    "low": px_sh * 0.995,
                    "close": px_sh,
                    "volume": 3.0e8,
                    "amount": amt,
                    "pct_chg": pct_sh,
                    "turnover_rate": 0.8,
                    "adj_factor": 1.0,
                }
            )
            hs300_rows.append(
                {
                    "symbol": "000300.SH",
                    "trade_date": d,
                    "open": px_300,
                    "high": px_300 * 1.004,
                    "low": px_300 * 0.996,
                    "close": px_300,
                    "volume": 2.0e8,
                    "amount": 2.2e11,
                    "pct_chg": pct_300,
                    "turnover_rate": 0.6,
                    "adj_factor": 1.0,
                }
            )
            zz1000_rows.append(
                {
                    "symbol": "000852.SH",
                    "trade_date": d,
                    "open": px_1000,
                    "high": px_1000 * 1.006,
                    "low": px_1000 * 0.994,
                    "close": px_1000,
                    "volume": 2.5e8,
                    "amount": 1.8e11,
                    "pct_chg": pct_1000,
                    "turnover_rate": 1.2,
                    "adj_factor": 1.0,
                }
            )
        container.lake.upsert_daily_bars(sh_rows, is_index=True)
        container.lake.upsert_daily_bars(hs300_rows, is_index=True)
        container.lake.upsert_daily_bars(zz1000_rows, is_index=True)

        # 构造 25 日情绪序列：最后 3 日情绪从 30 逆势反弹至 46（与下跌指数形成底背离），最高连板扩张至 5 板
        sent_rows = []
        breadth_rows = []
        etf_rows = []
        opt_rows = []
        for i, d in enumerate(dates):
            if i < 21:
                sc = 48.0
                board = 3
                lu, ld = 45, 6
            elif i == 21:
                sc = 30.0
                board = 3
                lu, ld = 28, 18
            elif i == 22:
                sc = 35.0
                board = 3
                lu, ld = 38, 12
            elif i == 23:
                sc = 40.0
                board = 4
                lu, ld = 50, 7
            else:
                sc = 46.0
                board = 5
                lu, ld = 66, 3
            sent_rows.append(
                {
                    "trade_date": d,
                    "score": sc,
                    "stage": "修复" if i >= 22 else "分歧",
                    "limit_up_count": lu,
                    "limit_down_count": ld,
                    "broken_board_rate": 20.0,
                    "max_continuous": board,
                    "prev_zt_premium": 2.4,
                    "promotion_rate": 32.0,
                    "up_ratio": 58.0,
                    "total_amount_yi": 13500.0,
                    "index_pct_chg": -0.75 if i >= 22 else 0.25,
                }
            )
            breadth_rows.append(
                {
                    "trade_date": d,
                    "pct_above_ma20": 42.0 if i < 20 else 48.5,
                    "pct_above_ma60": 50.0,
                    "pct_above_ma120": 52.0,
                    "pct_above_ma250": 55.0,
                    "nh_count": 65,
                    "nl_count": 15,
                    "nh_nl_diff": 50,
                    "regime": "neutral",
                }
            )
            etf_rows.append(
                {
                    "symbol": "510300.SH",
                    "trade_date": d,
                    "shares": 1.0e10,
                    "nav": 4.0,
                    "net_flow_yuan": 1.2e9,  # 每日净申购 12 亿 -> 近 5 日 +60 亿
                    "close": 4.0,
                    "amount": 5.0e9,
                    "pct_chg": 0.1,
                    "source": "official",
                }
            )
            opt_rows.append(
                {
                    "underlying": "510050.SH",
                    "trade_date": d,
                    "name": "50ETF",
                    "exchange": "SSE",
                    "contract_count": 60,
                    "total_volume": 1000000,
                    "call_volume": 520000,
                    "put_volume": 480000,
                    "volume_pcr": 0.92,
                    "total_oi": 1800000,
                    "call_oi": 920000,
                    "put_oi": 880000,
                    "oi_pcr": 0.96,
                    "total_amount_wan": 50000,
                    "qvix": 18.5 if i < 20 else 16.2,
                }
            )
        container.lake.upsert_sentiment_daily(sent_rows)
        container.lake.upsert_market_breadth(breadth_rows)
        container.lake.upsert_etf_shares(etf_rows)
        container.lake.upsert_option_daily_stats(opt_rows)

        # 写入最近 5 个复盘快照：算力芯片连霸 4 日（persistent），低空经济今日首现（emerging），煤炭前 2 日出现今日退出（fading）
        snap_themes = [
            ["算力芯片", "煤炭"],
            ["算力芯片", "煤炭"],
            ["算力芯片"],
            ["算力芯片"],
            ["算力芯片", "低空经济"],
        ]
        async with container.db.session() as sess:
            for d, ths in zip(dates[-5:], snap_themes, strict=True):
                sess.add(
                    DailyReviewSnapshot(
                        trade_date=d.isoformat(),
                        summary_json=json.dumps(
                            {"top_sectors": [{"name": t} for t in ths], "ladder_summary": []},
                            ensure_ascii=False,
                        ),
                    )
                )

        # 1) 最新日期全维研判验证
        res = await build_deep_market_insight(container, lookback_days=20)
        assert res["divergence"]["type"] == "bullish_divergence"
        assert res["stance_tag"] == "左侧试错"
        assert "5 板" in res["sentiment_cycle"]["ladder_trend_label"]
        assert any(x["theme"] == "算力芯片" and x["days"] >= 3 for x in res["theme_continuity"]["persistent"])
        assert any(x["theme"] == "低空经济" for x in res["theme_continuity"]["emerging"])
        assert any(x["theme"] == "煤炭" for x in res["theme_continuity"]["fading"])
        assert res["smart_money"]["etf_net_5d_yi"] == pytest.approx(60.0)
        assert res["smart_money"]["option_qvix"] == pytest.approx(16.2)
        assert len(res["insights"]) == 4
        assert res["playbook"]["bull_case"]["trigger"] and res["playbook"]["bear_case"]["action"]
        assert len(res["series"]) == 20

        # 2) 历史日期时空回放验证（绝不泄露未来日期）
        mid_dt = dates[15].isoformat()
        hist_res = await build_deep_market_insight(container, trade_date=mid_dt, lookback_days=15)
        assert all(pt["trade_date"] <= mid_dt for pt in hist_res["series"])
        assert hist_res["index_trend"]["sh"]["as_of"] <= mid_dt
        assert hist_res["sentiment_cycle"]["latest_date"] <= mid_dt

        # 3) 内置工具与页面工具映射校验
        tool_def = container.tool_registry.get_definition("market_deep_market_insight")
        assert tool_def is not None
        tool_out = await tool_def.handler(container, {"lookback_days": 15})
        assert tool_out["stance_tag"] == "左侧试错"
        assert len(tool_out["series"]) <= 15
        for page in ("review", "overview", "sentiment"):
            run = RunTools(container.tool_registry, "跨日行情深度研判", page)
            assert "market_deep_market_insight" in run.granted
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_sentiment_reconciler_purges_corrupt_rows_and_blocks_zero_pollution(
    tmp_path: Path,
) -> None:
    """验证零虚构校准器清洗旧假行与空池全零行、阻止空池覆盖落库，并准确标注宽度滞后与溯源。"""
    from app.engines.market_insight import build_deep_market_insight
    from app.engines.sentiment_reconciler import (
        compute_sentiment_score_and_stage,
        reconcile_sentiment_history,
    )

    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        dates = _gen_trade_dates(date(2026, 11, 2), 12)
        _seed_bars(container.lake, "000001.SH", dates, 3600.0, drift=0.002, is_index=True)

        # 注入 1 条旧版指数倒推脏行（amount > 50万亿）+ 1 条空池全零行 + 1 条已核验官方行
        container.lake.upsert_sentiment_daily(
            [
                {
                    "trade_date": dates[-4],
                    "score": 51.3,
                    "stage": "分歧期",
                    "limit_up_count": 58,
                    "limit_down_count": 12,
                    "broken_board_rate": 37.3,
                    "max_continuous": 3,
                    "prev_zt_premium": 0.21,
                    "promotion_rate": 28.2,
                    "up_ratio": 51.9,
                    "total_amount_yi": 1523160.22,
                    "index_pct_chg": 0.12,
                    "source": "legacy",
                },
                {
                    "trade_date": dates[-3],
                    "score": 20.0,
                    "stage": "冰点期",
                    "limit_up_count": 0,
                    "limit_down_count": 0,
                    "broken_board_rate": 0.0,
                    "max_continuous": 0,
                    "prev_zt_premium": 0.0,
                    "promotion_rate": 0.0,
                    "up_ratio": 0.0,
                    "total_amount_yi": 18648.0,
                    "index_pct_chg": 1.89,
                    "source": "live",
                },
                {
                    "trade_date": dates[-2],
                    "score": 68.5,
                    "stage": "发酵主升期",
                    "limit_up_count": 88,
                    "limit_down_count": 10,
                    "broken_board_rate": 22.0,
                    "max_continuous": 6,
                    "prev_zt_premium": 2.1,
                    "promotion_rate": 30.0,
                    "up_ratio": 61.0,
                    "total_amount_yi": 18000.0,
                    "index_pct_chg": 0.6,
                    "source": "official_eod",
                },
            ]
        )

        # 模拟官方四池数据源为最近缺失日（dates[-3] 与 dates[-1]）返回真实涨停池
        em = container.data_router.get_provider("eastmoney")

        async def _fake_four_pools(td_str: str, _ind_map: dict[str, str]) -> dict[str, object]:
            if td_str == dates[-3].strftime("%Y%m%d"):
                return {
                    "limit_up": [
                        {"symbol": "000001.SZ", "name": "龙头A", "continuous_boards": 5, "price": 10.0, "pct_chg": 10.0},
                        {"symbol": "000002.SZ", "name": "*ST杂毛", "continuous_boards": 9, "price": 5.0, "pct_chg": 5.0},
                    ],
                    "broken": [{"symbol": "000003.SZ", "name": "炸板B", "price": 8.0, "pct_chg": 4.0}],
                    "limit_down": [],
                    "prev_limit_up": [{"symbol": "000001.SZ", "name": "龙头A", "current_pct": 10.0, "prev_boards": 4}],
                }
            if td_str == dates[-1].strftime("%Y%m%d"):
                return {
                    "limit_up": [
                        {"symbol": "000001.SZ", "name": "龙头A", "continuous_boards": 6, "price": 11.0, "pct_chg": 10.0},
                    ],
                    "broken": [],
                    "limit_down": [{"symbol": "000004.SZ", "name": "跌停C", "price": 6.0, "pct_chg": -10.0}],
                    "prev_limit_up": [{"symbol": "000001.SZ", "name": "龙头A", "current_pct": 10.0, "prev_boards": 5}],
                }
            return {"limit_up": [], "broken": [], "limit_down": [], "prev_limit_up": []}

        em.fetch_four_pools_fast = _fake_four_pools  # type: ignore[method-assign]

        rec = await reconcile_sentiment_history(container, lookback_days=12, force=False)
        assert rec["purged_corrupt"] == 2
        assert rec["reconciled_official"] == 2

        hist = {str(r["trade_date"])[:10]: r for r in container.lake.get_sentiment_history(limit=20)}
        # 旧脏行必须被彻底清除且不会复生
        assert dates[-4].isoformat() not in hist
        # 原空池全零行（dates[-3]）已被真实官方四池修复，且剔除了 9 板 *ST 股，保留真实 5 板
        fixed_row = hist[dates[-3].isoformat()]
        assert fixed_row["limit_up_count"] == 1
        assert fixed_row["max_continuous"] == 5
        assert fixed_row["source"] == "official_eod"
        assert fixed_row["up_ratio"] == pytest.approx(-1.0)  # 无全市场红盘率时绝不伪造 0%

        # 验证空池落库守卫：传 0/0/0 绝不可写脏库
        container.short_term_engine._persist_and_load_real_sentiment_history(
            today_score=20.0,
            today_stage="冰点期",
            zt_cnt=0,
            dt_cnt=0,
            broken_rate=0.0,
            max_board=0,
            prev_zt_premium=0.0,
            promo_rate=0.0,
            up_ratio=0.0,
            total_amt_yi=10000.0,
            sh_pct=0.5,
        )
        after_guard = container.lake.get_sentiment_history(limit=20)
        assert all(not (r["limit_up_count"] == 0 and r["max_continuous"] == 0) for r in after_guard)

        # 验证无 up_ratio 时四维归一化得分合理且非零
        sc_norm, st_norm = compute_sentiment_score_and_stage(
            zt_cnt=100, dt_cnt=0, broken_rate=15.0, max_board=5, prev_zt_premium=4.0, up_ratio=None
        )
        assert sc_norm >= 75.0 and st_norm in ("发酵主升期", "高潮亢奋期")

        # 验证宽度滞后标注（宽度停在 5 个交易日前 -> breadth_is_stale=True）
        container.lake.upsert_market_breadth(
            [
                {
                    "trade_date": dates[-6],
                    "pct_above_ma20": 22.0,
                    "pct_above_ma60": 20.0,
                    "pct_above_ma120": 25.0,
                    "pct_above_ma250": 30.0,
                    "nh_count": 30,
                    "nl_count": 90,
                    "nh_nl_diff": -60,
                    "regime": "宽度冰点机会区",
                }
            ]
        )
        insight = await build_deep_market_insight(container, lookback_days=12)
        assert insight["smart_money"]["breadth_is_stale"] is True
        assert insight["smart_money"]["pct_above_ma20_as_of"] == dates[-6].isoformat()
        assert "滞后" in insight["smart_money"]["summary"]
        assert insight["data_quality"]["verified_sentiment_days"] == 3
        # up_ratio=-1.0 在 JSON 中应转为 null 而非 -1.0
        pt_fixed = next(p for p in insight["series"] if p["trade_date"] == dates[-3].isoformat())
        assert pt_fixed["up_ratio"] is None
        assert pt_fixed["sentiment_source"] == "official_eod"
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_auto_lake_sync_sql_breadth_and_intraday_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证自动入库服务：纯 SQL 宽度重算、新鲜度检测、盘中防误写守卫与状态汇总。"""
    from app.engines.auto_sync import compute_market_breadth_from_lake

    settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
        auto_sync_enabled=False,
    )
    container = AppContainer(settings=settings)
    await container.startup()
    try:
        dates = _gen_trade_dates(date(2026, 10, 1), 25)
        _seed_bars(container.lake, "000001.SH", dates, 3600.0, drift=0.002, is_index=True)
        # 构造 10 只持续上涨的股票，验证 SQL 窗口计算站上 MA20 占比 = 100%
        for i in range(10):
            sym = f"60{i:04d}.SH"
            _seed_bars(container.lake, sym, dates, 10.0 + i, drift=0.02, is_index=False)

        b_res = compute_market_breadth_from_lake(
            container, lookback_days=10, min_stocks_per_day=8
        )
        assert b_res["updated_days"] >= 5
        assert b_res["latest_date"] == dates[-1].isoformat()

        hist = container.lake.get_market_breadth_history(limit=10)
        assert len(hist) >= 5
        assert hist[-1]["pct_above_ma20"] >= 80.0

        # 盘中保护：交易日盘中（is_post_close_of_day=False）allow_intraday=False 时绝不落盘半日日线
        monkeypatch.setattr(
            "app.engines.universe.trading_calendar.is_post_close_of_day",
            lambda _now=None: False,
        )
        skip_res = await container.universe_engine.persist_eod_snapshot_to_lake(
            allow_intraday=False
        )
        assert skip_res["source"] in {"skipped_intraday", "skipped_pre_market"}
        assert skip_res["synced_bars"] == 0

        # 状态接口与新鲜度扫描校验
        from app.core.symbol import CORE_INDICES

        monkeypatch.setattr("app.engines.auto_sync.latest_closed_trading_day", lambda *_: dates[-1])
        st = await container.auto_sync.get_status()
        assert not st["all_fresh"] and st["coverage"]["indices_date"] == ""
        assert set(st["coverage"]["missing_indices"]) == set(CORE_INDICES) - {"000001.SH"}
        for symbol in CORE_INDICES:
            if symbol != "000001.SH":
                history = dates[:-1] if symbol == "399006.SZ" else dates
                _seed_bars(container.lake, symbol, history, 3200.0, drift=0.002, is_index=True)
        _seed_bars(container.lake, "000002.SH", dates, 3300.0, drift=0.002, is_index=True)
        st = await container.auto_sync.get_status()
        assert st["coverage"]["indices_date"] == dates[-2].isoformat()
        assert st["coverage"]["missing_indices"] == ["399006.SZ"]
        _seed_bars(container.lake, "399006.SZ", dates, 3200.0, drift=0.002, is_index=True)
        st = await container.auto_sync.get_status()
        assert st["coverage"]["missing_indices"] == []
        assert st["coverage"]["indices_date"] == dates[-1].isoformat()
        past = container.lake.get_lake_freshness_summary(dates[-3])
        assert past["indices_date"] == dates[-3].isoformat()
        assert st["coverage"]["breadth_date"] == dates[-1].isoformat()
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_news_v53_grading_sentiment_noise_filter_and_invariant_source_counts(
    tmp_path: Path,
) -> None:
    """验证资讯重构：人气榜降为 C 级中性并默认过滤、量化大跌/CDS 利空/外交通话中性，以及切换数据源计数恒定不跳变。"""
    import hashlib

    from app.engines.news_catalyst import NewsCatalystEngine, is_popularity_noise
    from app.storage.cache import MemoryTTLCache
    from app.storage.models import NewsArticle

    # 1. 人气快速攀升：不再误判 A 级利好，严格归为 C 级中性噪音
    imp_pop, sent_pop, score_pop, _, _ = NewsCatalystEngine.classify_article(
        "【扶摇飙升异动】中国长城(000066.SZ) 人气快速攀升",
        "同花顺扶摇飙升监测：中国长城(000066.SZ) 排名变动 +120，人气急速飙升引发资金关注。",
    )
    assert imp_pop == "C" and sent_pop == "neutral" and score_pop == 0.0
    assert is_popularity_noise("【扶摇飙升异动】中国长城(000066.SZ) 人气快速攀升") is True

    # 2. 外盘科技基准极端冲击（SOX / 英伟达暴跌）：准确识别为 S 级利空
    imp_nvda, sent_nvda, score_nvda, _, _ = NewsCatalystEngine.classify_article(
        "财联社12月4日电，英伟达跌幅扩大至8.1%，报138.370美元/股",
        "财联社12月4日电，英伟达跌幅扩大至8.1%，费城半导体指数现跌6.6%。",
    )
    assert imp_nvda == "S" and sent_nvda == "bearish" and score_nvda <= -0.5

    # 3. 风险利差反向语义（CDS 扩大/新高 = 利空，绝不因含“上涨/新高”误判利好）
    _, sent_cds, score_cds, _, _ = NewsCatalystEngine.classify_article(
        "Markit数据显示，甲骨文(ORCL.N)5年期信贷违约掉期（CDS）扩大至新高，上涨21个基点",
        "甲骨文5年期信用违约互换利差升至历史新高。",
    )
    assert sent_cds == "bearish" and score_cds < 0.0

    # 4. 非金融外交寒暄强制 C 级中性；新闻汇总封顶 B 级不虚标 S 级
    imp_dip, sent_dip, _, _, _ = NewsCatalystEngine.classify_article(
        "欧盟委员会主席冯德莱恩：刚刚与乌克兰总统泽连斯基通话",
        "我们讨论了保护黑海地区航行安全的必要步骤并表示支持。",
    )
    assert imp_dip == "C" and sent_dip == "neutral"

    imp_dig, _, _, _, _ = NewsCatalystEngine.classify_article(
        "金十数据整理：欧盘美盘重要新闻汇总（2026-12-04）",
        "今日聚焦美联储动态、欧洲市场表现与大宗商品走势。",
    )
    assert imp_dig == "B"

    # 5. 原油/美债收益率/美元指数按 A 股权益视角双向映射（原油大跌=缓解通胀降成本=对股市整体偏利好；暴涨=偏利空）
    _, sent_oil_down, score_oil_down, _, th_oil = NewsCatalystEngine.classify_article(
        "WTI原油期货跌幅扩大至3%，报81.8美元/桶",
        "WTI原油期货跌幅扩大至3%。",
    )
    assert sent_oil_down == "bullish" and score_oil_down > 0.0
    assert "原油/能源化工" in th_oil and "有色金属/黄金" not in th_oil

    _, sent_oil_up, score_oil_up, _, _ = NewsCatalystEngine.classify_article(
        "布伦特原油期货大涨4.5%，突破95美元/桶",
        "中东供给担忧推升国际油价大幅上涨。",
    )
    assert sent_oil_up == "bearish" and score_oil_up < 0.0

    _, sent_yield_down, _, _, _ = NewsCatalystEngine.classify_article(
        "美国10年期美债收益率大幅回落，跌超10个基点",
        "美债收益率走低带动风险资产情绪回暖。",
    )
    assert sent_yield_down == "bullish"

    _, sent_dxy_up, _, _, _ = NewsCatalystEngine.classify_article(
        "美元指数飙升突破108关口，创年内新高",
        "美元指数走强压制非美货币与新兴市场风险偏好。",
    )
    assert sent_dxy_up == "bearish"

    # 6. 切换数据源时 source_counts 恒定不变（不再受 limit 截断跳变），且默认屏蔽人气榜噪音
    db = DatabaseManager(f"sqlite+aiosqlite:///{(tmp_path / 'news_v53.db').as_posix()}")
    await db.initialize()
    try:
        async with db.session() as sess:
            cls_topics = [
                "光伏组件出口数据发布", "新能源汽车销量同比提升", "核电机组审批稳步推进",
                "商业航天火箭发射成功", "量子计算实验室取得进展", "医药集采中选结果公布",
                "电网特高压招标启动", "港口吞吐量创季度新高", "人工智能算力中心落地",
                "民航暑运客流持续增长", "化工PTA装置检修计划", "轨道交通新线路通车",
            ]
            j10_topics = [
                "德国制造业PMI初值公布", "澳大利亚贸易帐最新统计", "英国工业产出月率揭晓",
                "加拿大就业人数变动出炉", "瑞士消费者物价指数更新", "新西兰乳制品拍卖价格变动",
                "墨西哥央行会议纪要披露", "巴西铁矿石月度出口统计", "韩国半导体出口额快报",
            ]
            ann_companies = ["中铝国际", "格力电器", "中国神华", "长江电力"]
            fy_stocks = ["长城汽车", "四川长虹", "利欧股份", "荣联科技", "万科企业"]
            rows_seed = [
                ("财联社电报", f"财联社电报：{tp}", f"行业监测显示{tp}引发相关产业链积极变化。")
                for tp in cls_topics
            ] + [
                ("金十数据", f"金十快讯：{tp}", f"宏观观察指出{tp}影响海外大宗商品与汇率波动。")
                for tp in j10_topics
            ] + [
                ("上市公司公告", f"{co}关于控股股东增持公司股份计划的公告", f"{co}正式披露控股股东增持计划方案。")
                for co in ann_companies
            ] + [
                ("同花顺扶摇", f"【扶摇飙升异动】{st}(00000{i}.SZ) 人气快速攀升", f"同花顺监测{st}排名变动引发围观。")
                for i, st in enumerate(fy_stocks)
            ]
            for idx, (src, title, content) in enumerate(rows_seed):
                sess.add(
                    NewsArticle(
                        content_hash=hashlib.sha1(f"{idx}|{title}".encode()).hexdigest()[:32],
                        source=src,
                        title=title,
                        content=content,
                        importance="B",
                        sentiment="neutral",
                        sentiment_score=0.0,
                        symbols_json="[]",
                        themes_json="[]",
                        published_at=f"2026-12-04 20:{idx:02d}:00",
                    )
                )

        engine = NewsCatalystEngine(DataRouter(PluginManager()), db, MemoryTTLCache())
        feed_all = await engine.get_news_feed(source_filter="ALL", limit=8, local_only=True)
        feed_cls = await engine.get_news_feed(source_filter="财联社电报", limit=8, local_only=True)
        feed_ann = await engine.get_news_feed(source_filter="上市公司公告", limit=8, local_only=True)
        feed_fy = await engine.get_news_feed(source_filter="同花顺扶摇", limit=8, local_only=True)

        # 四个不同来源视图下的 source_counts 必须 100% 一致
        assert feed_all["source_counts"] == feed_cls["source_counts"]
        assert feed_all["source_counts"] == feed_ann["source_counts"]
        assert feed_all["source_counts"] == feed_fy["source_counts"]
        assert feed_all["source_counts"]["财联社电报"] == 12
        assert feed_all["source_counts"]["金十数据"] == 9
        assert feed_all["source_counts"]["上市公司公告"] == 4
        assert feed_all["source_counts"]["同花顺扶摇"] == 5

        # ALL 默认屏蔽 5 条人气榜噪音（total = 12+9+4 = 25，hidden_noise = 5）
        assert feed_all["stats"]["total"] == 25
        assert feed_all["stats"]["hidden_noise"] == 5
        assert all(not it["is_noise"] for it in feed_all["items"])
        # 显式切换至「同花顺扶摇」时自动展示其 5 条 C 级中性记录
        assert feed_fy["stats"]["total"] == 5
        assert all(it["importance"] == "C" and it["sentiment"] == "neutral" for it in feed_fy["items"])
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_v54_deep_audit_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, freeze_market_clock,
) -> None:
    """验证深度审查修复：ETF 新股误伤防护、沪市指数识别、市值量纲、熔断半开探针归还与自动入库实跑。"""
    from app.core.symbol import calc_limit_prices, is_index_symbol, normalize_mv_yi, safe_float
    from app.providers.base import DailyBar, ProviderUnsupportedError
    from app.providers.circuit_breaker import CircuitBreaker, CircuitState

    # 1. CS 开头场内 ETF 绝不可被误判为无涨跌幅限制 C 类新股，N/C 新股仍正常返回 0.0
    etf_up, etf_dn = calc_limit_prices(1.000, "515980.SH", "CS人工智")
    assert etf_up == pytest.approx(1.100)
    assert etf_dn == pytest.approx(0.900)
    ipo_up, ipo_dn = calc_limit_prices(20.00, "688799.SH", "N摩尔")
    assert (ipo_up, ipo_dn) == (0.0, 0.0)

    # 2. 000xxx.SH（未在 CORE_INDICES 内的沪市行业/规模指数如上证50 000016.SH）自动归属指数
    sz50 = normalize_symbol("000016.SH")
    assert sz50.is_index is True
    assert is_index_symbol("000016.SH") is True
    assert is_index_symbol("000001.SZ") is False  # 平安银行非指数

    # 3. NaN/Inf 安全拦截与亿元/元双量纲市值自适应折算
    assert safe_float(float("nan"), 0.0) == 0.0
    assert safe_float(float("inf"), -1.0) == -1.0
    assert normalize_mv_yi(250.5) == pytest.approx(250.5)
    assert normalize_mv_yi(25_050_000_000.0) == pytest.approx(250.5)

    # 4. 熔断器半开探针：can_attempt 不抢占槽位，取消或不支持时 release_half_open_probe 可恢复
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout_sec=0.01)
    cb.record_failure("e1")
    cb.record_failure("e2")
    assert cb.state == CircuitState.OPEN
    await asyncio.sleep(0.02)
    assert cb.can_attempt() is True
    assert cb.allow_request() is True
    assert cb.can_attempt() is False  # 探针飞行中
    cb.release_half_open_probe()
    assert cb.can_attempt() is True
    assert cb.allow_request() is True
    cb.record_success(12.0)
    assert cb.state == CircuitState.CLOSED

    # 5. 以完整收盘后时刻核对所有指数，避免执行机器的时区和交易阶段影响断言。
    freeze_market_clock(datetime(2026, 12, 14, 15, 45, tzinfo=CN_TZ))
    test_settings = Settings(
        home_dir=tmp_path / "home",
        data_dir=tmp_path / "data",
        plugins_dir=tmp_path / "plugins",
        auto_sync_enabled=False,
    )
    container = AppContainer(settings=test_settings)
    await container.startup()
    try:
        class _IdxProvider(BaseDataProvider):
            provider_id = "mock_idx_sync"
            display_name = "Mock Idx Sync"
            priority = 1
            capabilities = {DataCapability.INDEX_DAILY_BAR, DataCapability.DAILY_BAR}

            async def fetch_daily_bars(
                self, symbol, start_date, end_date, is_index: bool = False, adjust: str = "qfq"
            ) -> list[DailyBar]:
                if not is_index:
                    raise ProviderUnsupportedError("index only")
                return [
                    DailyBar(
                        symbol=symbol,
                        trade_date=end_date,
                        open=3300.0,
                        high=3320.0,
                        low=3290.0,
                        close=3315.0,
                        volume=1e8,
                        amount=1e11,
                        pct_chg=0.45,
                    )
                ]

        container.plugin_manager.register(
            PluginDescriptor(
                plugin_id="mock_idx_sync",
                name="Mock Idx Sync",
                category=PluginCategory.PROVIDER,
                instance=_IdxProvider(),
            )
        )
        etf_called_windows: list[int] = []

        async def _stub_etf_overview(focus_symbol: str = "510300.SH", window_days: int = 20):
            etf_called_windows.append(window_days)
            return {"focus_symbol": focus_symbol, "items": []}

        async def _stub_opt_sync(backfill_days: int = 2):
            return {"synced": backfill_days}

        async def _stub_reconcile(_c, lookback_days: int = 60, force: bool = False):
            return {"reconciled_official": 1, "reconciled_lake": 0, "purged_corrupt": 0}

        async def _stub_erp_series(need_remote, valid_erp_cnt):
            return {
                "pe_by_dt": {"2026-12-14": 12.5},
                "bond_by_dt": {"2026-12-14": (2.4, 4.1)},
                "cn10y": 2.4,
                "as_of": "2026-12-14",
            }

        from unittest.mock import AsyncMock

        monkeypatch.setattr(
            container.data_router, "fetch_verified_spot_quotes", AsyncMock(return_value=([], "empty")),
        )
        monkeypatch.setattr(
            container.universe_engine, "persist_eod_snapshot_to_lake",
            AsyncMock(return_value={"source": "test", "synced_bars": 0}),
        )
        monkeypatch.setattr(container.national_etf_engine, "get_overview", _stub_etf_overview)
        monkeypatch.setattr(container.options_engine, "sync_daily_options_to_lake", _stub_opt_sync)
        monkeypatch.setattr("app.engines.macro_timing_valuation._fetch_erp_series", _stub_erp_series)
        monkeypatch.setattr("app.engines.auto_sync.reconcile_sentiment_history", _stub_reconcile)
        res = await container.auto_sync.run_catchup_cycle(force=True, reason="unit_test")
        from app.core.symbol import CORE_INDICES

        assert f"指数日线({len(CORE_INDICES)}只)" in res["last_actions"]
        assert not res["coverage"]["missing_indices"]
        assert {"核验宽基ETF份额", "核验期权多空", "核验宏观ERP"} <= set(res["last_actions"])
        assert res["coverage"]["macro_date"] == "2026-12-14"
        assert not res["all_fresh"] and not res["coverage"]["etf_date"]
        assert etf_called_windows == [20]
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_v55_intraday_1m_alignment_and_signal_day_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 1m 分时绝不截断早盘 09:30–09:58、盘中机会严格隔离跨日信号、周末不伪造触发时刻，以及排雷红灯透传买前体检。"""
    from app.core.symbol import MarketBoard
    from app.engines.trade_advisor import TradeAdvisorEngine
    from app.storage.models import IntradaySignalLog

    # 1. 复现腾讯 1m 返回 267 根含盘后 15:01..15:26 脏行场景：必须保留 09:30 首根并剔除 >15:00 盘后行
    raw_1m_rows: list[dict] = []
    for h in (9, 10, 11, 13, 14, 15):
        for m in range(60):
            hhmm = f"{h:02d}{m:02d}"
            if ("0930" <= hhmm <= "1130") or ("1301" <= hhmm <= "1526"):
                raw_1m_rows.append(
                    {
                        "symbol": "002261.SZ",
                        "time": f"2026-12-04 {h:02d}:{m:02d}",
                        "open": 31.0,
                        "high": 31.2,
                        "low": 30.9,
                        "close": 31.1,
                        "volume": 1200.0,
                        "amount": 3_732_000.0,
                    }
                )
    assert len(raw_1m_rows) > 260
    df_1m = MarketSyncService._rows_to_period_df(raw_1m_rows, period="1m")
    assert len(df_1m) == 241
    times_1m = [str(x) for x in df_1m["trade_date"].to_list()]
    assert times_1m[0] == "2026-12-04 09:30"
    assert times_1m[-1] == "2026-12-04 15:00"
    assert all(t <= "2026-12-04 15:00" for t in times_1m)

    # 2. 验证 compose_trade_plan_deterministic 将 risk_level / red_flags 完整透传至下游买前风控清单
    q_demo = QuoteSnapshot(
        symbol="002261.SZ",
        name="拓维信息",
        price=32.36,
        open=30.46,
        high=33.88,
        low=29.88,
        prev_close=30.88,
        volume=3_500_000.0,
        amount=11_310_000_000.0,
        pct_chg=4.79,
    )
    plan_red = TradeAdvisorEngine.compose_trade_plan_deterministic(
        symbol="002261.SZ",
        name="拓维信息",
        board=MarketBoard.MAIN,
        industry="软件开发",
        concepts=["华为算力"],
        quote=q_demo,
        analysis={
            "indicators": {"ma5": [31.2], "ma10": [30.5], "ma20": [29.8], "atr14": [1.5]},
            "levels": {"support_20d": 29.0, "resistance_20d": 34.5, "resistance_60d": 36.0},
            "chip_summary": {"overhead_supply_pct": 12.0},
        },
        risk_radar={"risk_level": "red", "red_flags": ["立案调查风险提示"]},
        gate={"score": 68.0, "mode": "NORMAL_ATTACK", "label": "可积极参与"},
        theme_matrix=[],
        reg_list=[],
        lu_pool=[],
        dt=datetime(2026, 12, 4, 14, 30, tzinfo=CN_TZ),
    )
    assert plan_red["risk_level"] == "red"
    assert "立案调查风险提示" in plan_red["red_flags"]

    # 3. 验证盘中机会严格按交易日隔离（绝不把 12-02 旧归档混入 12-04）+ 周末观察池不拿昨日收盘冒充次日兑现
    test_settings = Settings(
        home_dir=tmp_path / "home_v55",
        data_dir=tmp_path / "data_v55",
        plugins_dir=tmp_path / "plugins_v55",
        auto_sync_enabled=False,
    )
    container = AppContainer(settings=test_settings)
    await container.startup()
    try:
        async def _fast_spot(symbols: list[str]):
            return ([q_demo] if "002261.SZ" in symbols else []), "mock"

        async def _fast_snapshot():
            return [q_demo], "mock"

        async def _fast_maps():
            return {"002261.SZ": "拓维信息"}, {"002261.SZ": "软件开发"}

        async def _fast_sent(**_kw):
            return {"sentiment": {"score": 66.0, "broken_board_rate": 18.0, "limit_down_count": 2, "up_ratio": 62.0}, "pools": {"limit_up": [], "broken": [], "limit_down": []}, "regulatory_watch": []}

        async def _fast_dist(**_kw):
            return {"up_ratio": 62.0, "median_pct": 0.5, "scissors_diff": 0.2}

        async def _fast_anom(**_kw):
            return {"liquidity_overview": {"vs_baseline_pct": 5.0}, "sector_flows": []}

        async def _fast_macro():
            return {"futures_basis": []}

        async def _fast_auc(**_kw):
            return {"sectors": [], "leaders": []}

        monkeypatch.setattr(container.data_router, "fetch_spot_quotes", _fast_spot)
        monkeypatch.setattr(container.universe_engine, "get_market_snapshot", _fast_snapshot)
        monkeypatch.setattr(container.universe_engine, "get_name_and_industry_maps", _fast_maps)
        monkeypatch.setattr(container.universe_engine, "get_market_breadth_distribution", _fast_dist)
        monkeypatch.setattr(
            container.universe_engine, "get_latest_quotes_map", lambda: {"002261.SZ": q_demo}
        )
        monkeypatch.setattr(container.short_term_engine, "get_sentiment_and_ladder", _fast_sent)
        monkeypatch.setattr(container.short_term_engine, "get_anomaly_and_capital_flow", _fast_anom)
        monkeypatch.setattr(container.short_term_engine, "get_auction_analysis", _fast_auc)
        monkeypatch.setattr(container.macro_engine, "get_futures_basis_fast", _fast_macro)

        async with container.db.session() as sess:
            sess.add(
                IntradaySignalLog(
                    signal_id="2026-12-02:strat_01_leader_arb:002261.SZ",
                    trade_date="2026-12-02",
                    strategy_id="strat_01_leader_arb",
                    strategy_name="主线一字联动套利",
                    sub_tag="容量中军联动",
                    triggered_at="09:42:10",
                    symbol="002261.SZ",
                    name="拓维信息",
                    theme="华为算力",
                    trigger_price=28.50,
                    vwap=28.20,
                    stop_loss_price=27.50,
                    confidence_score=86.0,
                    reasons_json='["旧日期信号"]',
                )
            )
            sess.add(
                DailyReviewSnapshot(
                    trade_date="2026-12-04",
                    summary_json="{}",
                    watch_pool_json='[{"symbol":"002261.SZ","name":"拓维信息","theme":"华为算力","role":"趋势容量中军","price":32.36,"pct_chg":4.79,"anchor_rule":"回踩不破均线"}]',
                    user_note="",
                    ai_summary="",
                )
            )

        replay_sigs, replay_td = await container.intraday_strategy_engine._load_post_market_replay(
            td_str="2026-12-04", quote_map={"002261.SZ": q_demo}
        )
        assert replay_td == "2026-12-04"
        assert replay_sigs == []

        sat_dt = datetime(2026, 12, 5, 10, 15, tzinfo=CN_TZ)
        ov = await container.intraday_strategy_engine.get_overview(now=sat_dt)
        assert ov["trade_date"] == "2026-12-04"
        assert ov["eod_review_only"] is True
        for tab in ov["strategy_tabs"]:
            if tab["strategy_id"] in {
                "strat_02_weak_to_strong",
                "strat_06_seal_quality",
                "strat_07_holding_t0",
            }:
                assert tab["signal_count"] == 0
        for sigs in ov["signals_by_strategy"].values():
            for sig in sigs:
                assert "2026-12-02" not in sig["signal_id"]
                assert str(sig["triggered_at"]).endswith("收盘")
                assert sig["trigger_price"] is None
                assert sig["post_trigger_pnl_pct"] is None

        # 周六拉取盘前作战图：周五盘后生成的观察池尚未经历下周一竞价，不可误算胜率
        realization = await container.short_term_engine._evaluate_prev_watch_pool_realization(
            target_td="2026-12-05",
            dt_now=sat_dt,
            quotes_map={"002261.SZ": q_demo},
        )
        assert realization["source_trade_date"] == "2026-12-04"
        assert realization["tracked_count"] == 0
        assert realization["win_rate_pct"] == 0.0
        assert realization["items"][0]["verdict_tag"] == "待下个交易日竞价确认"
    finally:
        await container.shutdown()
