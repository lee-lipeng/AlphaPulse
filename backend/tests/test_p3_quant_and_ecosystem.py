"""P3 阶段（回测防过拟合、单因子 IC 实验室、通知插件与本地加密备份）回归验证测试。

覆盖核心能力：
1. 组合回测引擎新增可选技术指标离场条件、二维参数敏感性热力图与 Walk-Forward 样本外滚动验证；
2. 本地单因子 RankIC / IC_IR 官方工具插件 `evaluate_factor_ic`；
3. Telegram / Discord / Bark 三款官方通知渠道插件的自动发现、配置校验与载荷构造；
4. 基于 PBKDF2-HMAC-SHA256 + AES-256-GCM 的 `.apbak` 加密备份导出、错误口令拒绝、幂等 merge 与 replace 还原。
"""

from __future__ import annotations

import math
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from execution_fixtures import seed_synthetic_raw
from sqlalchemy import select

from app.core.backup import (
    decrypt_backup_bundle,
    export_encrypted_backup,
    restore_encrypted_backup,
)
from app.core.http import shared_http_pool
from app.core.plugin_manager import PluginCategory, PluginManager
from app.engines.backtest import PortfolioBacktestEngine
from app.engines.screener import ScreenerEngine
from app.notifiers.base import MetricItem, NotificationPayload, NotifyPriority
from app.storage.db import DatabaseManager
from app.storage.lake import MarketDataLake
from app.storage.models import (
    AlertRule,
    CustomStrategy,
    DailyReviewSnapshot,
    PortfolioPosition,
    TradeExecution,
    TradeJournalEntry,
    WatchlistItem,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGINS_DIR = REPO_ROOT / "plugins"


@pytest.mark.asyncio
async def test_backtest_heatmap_walk_forward_and_indicator_exit(tmp_path: Path) -> None:
    """验证指标离场条件、二维参数敏感性热力图与多折 Walk-Forward 样本外滚动检验。"""
    db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'p3_bt.db'}")
    await db.initialize()
    lake = MarketDataLake(tmp_path / "p3_lake.duckdb", tmp_path / "parquet")

    # 构造 150 个交易日的 8 只股票与沪深 300 基准（包含震荡波段以触发开仓/止损/MA20离场）
    d0 = date(2025, 6, 2)
    bar_rows: list[dict[str, Any]] = []
    bench_rows: list[dict[str, Any]] = []
    syms = [f"60000{i}.SH" for i in range(1, 9)]

    for i in range(150):
        td = (d0 + timedelta(days=i)).isoformat()
        b_px = 3500.0 + i * 2.5 + 45.0 * math.sin(i / 9.0)
        bench_rows.append(
            {
                "symbol": "000300.SH",
                "trade_date": td,
                "open": b_px * 0.998,
                "high": b_px * 1.006,
                "low": b_px * 0.994,
                "close": b_px,
                "volume": 1e8,
                "amount": 1e11,
                "turnover_rate": 0.5,
                "pct_chg": 0.1,
                "adjust_type": "qfq",
            }
        )
        for s_idx, sym in enumerate(syms):
            drift = 0.0022 + s_idx * 0.0003
            wave = 1.0 + 0.06 * math.sin((i + s_idx * 4) / 7.5)
            px = round(10.0 * ((1.0 + drift) ** i) * wave, 3)
            bar_rows.append(
                {
                    "symbol": sym,
                    "trade_date": td,
                    "open": round(px * 0.995, 3),
                    "high": round(px * 1.022, 3),
                    "low": round(px * 0.978, 3),
                    "close": px,
                    "volume": 200_000.0 * (1.2 if i % 5 == 0 else 1.0),
                    "amount": px * 200_000.0,
                    "turnover_rate": 2.0,
                    "pct_chg": 0.5,
                    "adjust_type": "qfq",
                }
            )
    seed_synthetic_raw(lake, bar_rows)
    lake.upsert_daily_bars(bar_rows)
    lake.upsert_daily_bars(bench_rows, is_index=True)

    try:
        screener = ScreenerEngine(
            router=None,  # type: ignore[arg-type]
            lake=lake,
            db=db,
            market_sync=None,  # type: ignore[arg-type]
            technical_engine=None,  # type: ignore[arg-type]
            plugin_manager=PluginManager(),
            cache=None,  # type: ignore[arg-type]
        )
        bt = PortfolioBacktestEngine(lake=lake, screener=screener)
        simple_dsl = {
            "logic": "AND",
            "rules": [{"field": "above_ma20", "op": "==", "value": 1}],
        }

        single = await bt.run_backtest(
            custom_dsl=simple_dsl,
            days=120,
            max_positions=4,
            stop_loss_pct=-5.0,
            max_hold_days=12,
            use_market_gate=False,
            exit_indicator_rule="close_below_ma20",
            universe_limit=30,
        )
        assert single["status"] == "ok"
        assert single["params"]["exit_indicator_rule"] == "close_below_ma20"
        assert len(single["equity_curve"]) >= 60

        hm = await bt.run_parameter_heatmap(
            custom_dsl=simple_dsl,
            days=120,
            max_positions=4,
            use_market_gate=False,
            stop_loss_values=[-4.0, -8.0],
            hold_days_values=[6, 14],
            universe_limit=30,
        )
        assert hm["status"] == "ok"
        assert len(hm["cells"]) == 4
        assert hm["robustness"] in ("high", "medium", "low")
        assert hm["best_cell"] is not None

        wf = await bt.run_walk_forward_validation(
            custom_dsl=simple_dsl,
            days=130,
            folds=2,
            max_positions=4,
            use_market_gate=False,
            universe_limit=30,
        )
        assert wf["status"] == "ok"
        assert wf["summary"]["folds_completed"] == 2
        assert wf["summary"]["overfit_risk"] in ("low", "medium", "high")
        assert len(wf["oos_equity_curve"]) >= 20
    finally:
        lake.close()
        await db.close()
        await shared_http_pool.close()


def test_factor_ic_lab_plugin() -> None:
    """验证单因子 RankIC / IC_IR 插件注册与动量强因子识别精度。"""
    pm = PluginManager()
    loaded = pm.discover_external_plugins(PLUGINS_DIR)
    # P0(4) + P1(2) + P2(3) + P3(4: factor_ic + 3 notifiers) = 13 个官方外置插件
    assert loaded >= 13

    desc = pm.get(PluginCategory.TOOL, "evaluate_factor_ic")
    assert desc is not None
    mod = sys.modules[desc.instance.__class__.__module__]

    # 完全单调序列 Spearman RankIC 应为 +1.0 / -1.0
    assert mod.spearman_rank_ic([1, 2, 3, 4, 5, 6], [10, 20, 30, 40, 50, 60]) == pytest.approx(1.0)
    assert mod.spearman_rank_ic([1, 2, 3, 4, 5, 6], [60, 50, 40, 30, 20, 10]) == pytest.approx(-1.0)

    # 构造 12 只不同稳定趋势斜率的股票，未来收益与历史 20 日动量高度正相关
    d0 = date(2025, 8, 1)
    panel: dict[str, list[tuple[str, float, float]]] = {}
    for s_idx in range(12):
        sym = f"6001{s_idx:02d}.SH"
        daily_g = -0.002 + s_idx * 0.0006
        rows = [
            ((d0 + timedelta(days=k)).isoformat(), round(10.0 * ((1.0 + daily_g) ** k), 4), 100_000.0)
            for k in range(80)
        ]
        panel[sym] = rows

    res = mod.evaluate_factors_panel(panel, forward_days=5, step_days=5, lookback_days=80)
    assert res["available"] is True
    by_factor = {r["factor"]: r for r in res["factors"]}
    assert "ret_20d" in by_factor
    assert by_factor["ret_20d"]["mean_rank_ic"] > 0.8
    assert by_factor["ret_20d"]["suggested_direction"] == "desc"

    # 校验全部外置工具插件的 input_schema 与 execute(container, arguments) 签名契约一致
    import inspect

    for t_desc in pm.list_by_category(PluginCategory.TOOL):
        tool_inst = t_desc.instance
        defn = tool_inst.to_definition()
        assert defn.input_schema.get("properties"), f"{t_desc.plugin_id} 缺少 input_schema properties"
        sig_params = list(inspect.signature(tool_inst.execute).parameters.keys())
        assert sig_params[:2] == ["container", "arguments"], (
            f"{t_desc.plugin_id}.execute 参数顺序应为 (container, arguments)，实际为 {sig_params}"
        )


def test_notifier_plugins_telegram_discord_bark() -> None:
    """验证 Telegram / Discord / Bark 三个官方通知插件注册、配置校验与载荷构造。"""
    pm = PluginManager()
    pm.discover_external_plugins(PLUGINS_DIR)

    tg_desc = pm.get(PluginCategory.NOTIFIER, "telegram")
    dc_desc = pm.get(PluginCategory.NOTIFIER, "discord")
    bk_desc = pm.get(PluginCategory.NOTIFIER, "bark")
    assert tg_desc is not None and dc_desc is not None and bk_desc is not None

    payload = NotificationPayload(
        topic="alert.price",
        priority=NotifyPriority.P0,
        title="贵州茅台 <突破预警>",
        summary="现价突破关键阻力位",
        metrics=[MetricItem(label="最新价", value="1688.00", trend="up")],
        markdown_body="量比 2.1x，注意仓位纪律",
        action_url="http://127.0.0.1:5173/technical/600519.SH",
    )

    # 1. Telegram
    tg_inst = tg_desc.instance
    with pytest.raises(ValueError):
        tg_inst.validate_config({"bot_token": "invalid", "chat_id": "123"})
    tg_inst.validate_config({"bot_token": "123456:ABCDEF123456", "chat_id": "-100999"})
    tg_mod = sys.modules[tg_inst.__class__.__module__]
    tg_html = tg_mod.format_telegram_html(payload)
    assert "&lt;突破预警&gt;" in tg_html and "1688.00" in tg_html

    # 2. Discord
    dc_inst = dc_desc.instance
    with pytest.raises(ValueError):
        dc_inst.validate_config({"webhook_url": "http://insecure.local/hook"})
    dc_inst.validate_config({"webhook_url": "https://discord.com/api/webhooks/1/abc"})
    dc_mod = sys.modules[dc_inst.__class__.__module__]
    dc_body = dc_mod.build_discord_embed_payload(payload, username="AlphaBot")
    assert dc_body["username"] == "AlphaBot"
    assert dc_body["embeds"][0]["color"] == 0xEF4444
    assert dc_body["embeds"][0]["fields"][0]["name"] == "最新价"

    # 3. Bark
    bk_inst = bk_desc.instance
    with pytest.raises(ValueError):
        bk_inst.validate_config({"device_key": "123"})
    bk_inst.validate_config({"device_key": "AbCdEf123456", "server_url": "https://api.day.app"})
    bk_mod = sys.modules[bk_inst.__class__.__module__]
    bk_body = bk_mod.build_bark_payload({"device_key": "AbCdEf123456", "group": "预警"}, payload)
    assert bk_body["level"] == "timeSensitive"
    assert bk_body["group"] == "预警"


@pytest.mark.asyncio
async def test_encrypted_local_backup_and_restore(tmp_path: Path) -> None:
    """验证 PBKDF2 + AES-256-GCM 加密备份导出、错误口令拦截及跨库 merge/replace 还原。"""
    src_db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'src.db'}")
    dst_db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'dst.db'}")
    await src_db.initialize()
    await dst_db.initialize()

    try:
        async with src_db.session() as sess:
            sess.add(WatchlistItem(symbol="300308.SZ", name="中际旭创", group_name="AI算力", note="核心观察"))
            sess.add(
                PortfolioPosition(
                    symbol="300308.SZ",
                    name="中际旭创",
                    theme="光模块",
                    shares=500,
                    avg_cost=120.5,
                    stop_loss=112.0,
                    thesis="主升回踩",
                )
            )
            sess.add(
                TradeExecution(
                    trade_date="2026-02-10",
                    symbol="300308.SZ",
                    name="中际旭创",
                    side="buy",
                    price=120.5,
                    shares=500,
                    fee_yuan=15.06,
                    strategy_tag="VCP收缩",
                    initial_stop_loss=112.0,
                )
            )
            sess.add(
                TradeJournalEntry(
                    trade_date="2026-02-10",
                    symbol="300308.SZ",
                    name="中际旭创",
                    direction="buy",
                    mistake_tag="严守纪律",
                    pnl_pct=6.5,
                    reflection="缩量回踩均线低吸",
                    next_plan="守住112止损",
                )
            )
            sess.add(
                DailyReviewSnapshot(
                    trade_date="2026-02-10",
                    user_note="市场缩量修复，聚焦核心算力",
                )
            )
            sess.add(
                CustomStrategy(
                    strategy_id="user_test_strat",
                    name="自研低吸模型",
                    dsl_json='{"logic":"AND","conditions":[]}',
                )
            )
            sess.add(
                AlertRule(
                    symbol="300308.SZ",
                    rule_type="price_break_high",
                    threshold=135.0,
                )
            )

        exported = await export_encrypted_backup(src_db, "AlphaPulse#2026")
        assert exported["filename"].endswith(".apbak")
        # 密文中不应出现明文敏感笔记内容
        assert "缩量回踩均线低吸" not in exported["content"]

        # 错误口令必须被 AES-GCM 认证拒绝
        with pytest.raises(ValueError, match="解密失败"):
            decrypt_backup_bundle(exported["content"], "WrongPass#999")

        # 合并还原至目标数据库
        r1 = await restore_encrypted_backup(
            dst_db, exported["content"], "AlphaPulse#2026", mode="merge"
        )
        assert r1["restored"] is True
        assert r1["counts"]["portfolio_positions"] == 1
        assert r1["counts"]["trade_executions"] == 1
        assert r1["counts"]["trade_journal_entries"] == 1
        assert r1["counts"]["daily_review_snapshots"] == 1
        assert r1["counts"]["custom_strategies"] == 1
        assert r1["counts"]["alert_rules"] == 1

        # 再次 merge 应完全幂等，不再重复插入
        r2 = await restore_encrypted_backup(
            dst_db, exported["content"], "AlphaPulse#2026", mode="merge"
        )
        assert r2["total_records_added"] == 0

        # 校验字段完整还原（含 initial_stop_loss）
        async with dst_db.session() as sess:
            ex_row = await sess.scalar(
                select(TradeExecution).where(TradeExecution.symbol == "300308.SZ")
            )
            assert ex_row is not None and ex_row.initial_stop_loss == 112.0

        # 验证 replace 模式重建
        r3 = await restore_encrypted_backup(
            dst_db, exported["content"], "AlphaPulse#2026", mode="replace"
        )
        assert r3["mode"] == "replace" and r3["counts"]["portfolio_positions"] == 1
    finally:
        await src_db.close()
        await dst_db.close()
        await shared_http_pool.close()
