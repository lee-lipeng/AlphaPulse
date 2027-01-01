"""发行版备份必须保留交易事实、策略来源和分组，不能跨设备带走凭据。"""

import json
from datetime import datetime

import pytest
from sqlalchemy import delete, select

from app.core.backup import (
    TABLES,
    decrypt_backup_bundle,
    encrypt_backup_bundle,
    export_encrypted_backup,
    restore_encrypted_backup,
)
from app.storage.db import DatabaseManager
from app.storage.models import (
    COMPARE_GROUPS_KEY,
    PORTFOLIO_CAPITAL_KEY,
    WATCHLIST_GROUPS_SETTING_KEY,
    AlertRule,
    CustomStrategy,
    DailyBattlePlanItem,
    DynamicWatchlistGroup,
    LhbBranchLabel,
    SymbolBlacklistItem,
    SystemSetting,
    TradeExecution,
    TradeJournalEntry,
)

PASSWORD = "test-backup"


def test_backup_contract_requires_review_for_new_fields():
    for table in TABLES:
        columns = {c.name for c in table.model.__table__.columns if c.name != "id"}
        assert set(table.columns) == columns, table.name
        assert set(table.key) <= columns


@pytest.mark.asyncio
async def test_private_backup_round_trip_and_transaction_rollback(operation_database_url):
    db = DatabaseManager(operation_database_url)
    await db.initialize()
    try:
        day = "2026-12-11"
        stamp = datetime.fromisoformat(day + "T07:08:09.123456")
        symbol = "600519.SH"
        groups = [{"id": "g1", "name": "观察", "symbols": [symbol]}]
        async with db.session() as session:
            setting = await session.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY)
            setting.value = '["盘中"]'
            session.add_all(
                [
                    SystemSetting(key="private_config", value="do-not-copy"),
                    SystemSetting(key=PORTFOLIO_CAPITAL_KEY, value="201234.56"),
                    SystemSetting(key=COMPARE_GROUPS_KEY, value=json.dumps(groups)),
                    CustomStrategy(
                        strategy_id="custom_1",
                        name="策略",
                        origin="nl_screener",
                        nl_prompt="缩量回踩",
                        backtest_summary_json='{"slippage_bps":0}',
                    ),
                    TradeJournalEntry(
                        trade_date=day, symbol=symbol, entry_pattern="回踩", market_stage="企稳"
                    ),
                    DailyBattlePlanItem(
                        trade_date=day, symbol=symbol, entry_trigger="确认", notes="观察"
                    ),
                    SymbolBlacklistItem(symbol=symbol, reason="示例", expires_date="2026-12-15"),
                    LhbBranchLabel(branch_keyword="测试席位", seat_label="分类"),
                    AlertRule(
                        symbol=symbol, rule_type="test", last_triggered_at=stamp, enabled=False
                    ),
                    DynamicWatchlistGroup(
                        group_id="dg1",
                        name="动态",
                        strategy_id="custom_1",
                        strategy_source="custom",
                        exclude_st=False,
                    ),
                    *[
                        TradeExecution(
                            trade_date=day,
                            symbol=symbol,
                            side="buy",
                            price=1234.0,
                            shares=100,
                            created_at=stamp,
                        )
                        for _ in range(2)
                    ],
                ]
            )

        async def export():
            bundle = await export_encrypted_backup(db, PASSWORD)
            return bundle["content"], decrypt_backup_bundle(bundle["content"], PASSWORD)[0]

        content, data = await export()
        assert "do-not-copy" not in str(data)
        assert len(data["trade_executions"]) == 2
        assert data["trade_journal_entries"][0]["market_stage"] == "企稳"
        assert data["custom_strategies"][0]["origin"] == "nl_screener"

        async with db.session() as session:
            await session.execute(delete(TradeExecution))
            await session.execute(delete(TradeJournalEntry))
            await session.execute(delete(DynamicWatchlistGroup))
            (await session.get(SystemSetting, "private_config")).value = "local-only"
            (await session.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY)).value = '["本机"]'
        result = await restore_encrypted_backup(db, content, PASSWORD)
        assert result["counts"]["trade_executions"] == 2
        assert (await restore_encrypted_backup(db, content, PASSWORD))["total_records_added"] == 0
        async with db.read_session() as session:
            assert json.loads(
                (await session.get(SystemSetting, WATCHLIST_GROUPS_SETTING_KEY)).value
            ) == ["本机", "盘中"]

        # 最后一张表触发约束错误，前面已经清过的表和本机修改必须全部回滚。
        async with db.session() as session:
            row = await session.scalar(select(TradeJournalEntry))
            row.reflection = "保留"
        bad = {**data, "system_settings": data["system_settings"] * 2}
        with pytest.raises(ValueError, match="回滚"):
            await restore_encrypted_backup(
                db, encrypt_backup_bundle(bad, PASSWORD), PASSWORD, mode="replace"
            )
        bad = {**data, "system_settings": [{**data["system_settings"][0], "key": "private_config"}]}
        with pytest.raises(ValueError, match="不允许"):
            await restore_encrypted_backup(
                db, encrypt_backup_bundle(bad, PASSWORD), PASSWORD, mode="replace"
            )
        with pytest.raises(ValueError, match="不完整"):
            await restore_encrypted_backup(
                db, encrypt_backup_bundle({}, PASSWORD), PASSWORD, mode="replace"
            )
        async with db.read_session() as session:
            assert (await session.scalar(select(TradeJournalEntry))).reflection == "保留"
        await restore_encrypted_backup(db, content, PASSWORD, mode="replace")
        assert (await export())[1] == data
        async with db.read_session() as session:
            assert (await session.get(SystemSetting, "private_config")).value == "local-only"
    finally:
        await db.close()
