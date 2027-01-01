"""本地隐私数据端到端口令加密备份与一键还原服务（PBKDF2-HMAC-SHA256 + AES-256-GCM）。

仅允许清单中的业务表和字段进入备份。应用密钥、通知凭据、会话和后台任务不在还原范围内。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import zlib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.core.calendar import CN_TZ
from app.storage.db import DatabaseManager
from app.storage.models import (
    COMPARE_GROUPS_KEY,
    PORTFOLIO_CAPITAL_KEY,
    WATCHLIST_GROUPS_SETTING_KEY,
    AlertRule,
    Base,
    CustomStrategy,
    DailyBattlePlanItem,
    DailyReviewSnapshot,
    DynamicWatchlistGroup,
    LhbBranchLabel,
    PortfolioPosition,
    SymbolBlacklistItem,
    SystemSetting,
    TradeExecution,
    TradeJournalEntry,
    UTCDateTime,
    WatchlistItem,
)

BACKUP_MAGIC = "ALPHAPULSE_V1_BACKUP"
BACKUP_VERSION = 1
PBKDF2_ITERATIONS = 200_000
MAX_PAYLOAD_BYTES = 64 * 1024 * 1024


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if len(passphrase.strip()) < 6:
        raise ValueError("加密口令长度至少需要 6 个字符")
    return hashlib.pbkdf2_hmac(
        "sha256",
        passphrase.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
        dklen=32,
    )


def encrypt_backup_bundle(data: dict[str, Any], passphrase: str) -> str:
    """将用户隐私数据字典压缩并用口令派生密钥 AES-256-GCM 加密为 `.apbak` 文本。"""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise ValueError("备份数据超过 64 MB，无法生成可还原的备份")
    raw_bytes = zlib.compress(raw, level=6)
    ct = AESGCM(key).encrypt(nonce, raw_bytes, BACKUP_MAGIC.encode("ascii"))

    counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
    envelope = {
        "magic": BACKUP_MAGIC,
        "version": BACKUP_VERSION,
        "kdf": "pbkdf2_hmac_sha256",
        "iterations": PBKDF2_ITERATIONS,
        "created_at": datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "counts": counts,
        "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
        "ciphertext": base64.urlsafe_b64encode(ct).decode("ascii"),
    }
    return json.dumps(envelope, ensure_ascii=False, indent=2)


def decrypt_backup_bundle(raw_text: str, passphrase: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """校验并解密 `.apbak` 加密备份包，返回 `(payload_data, envelope_meta)`。"""
    try:
        envelope = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError("备份文件不是有效的 AlphaPulse .apbak JSON 格式") from exc

    if (
        not isinstance(envelope, dict)
        or envelope.get("magic") != BACKUP_MAGIC
        or envelope.get("version") != BACKUP_VERSION
    ):
        raise ValueError("备份文件标识不匹配，请确认是 AlphaPulse 导出的 .apbak 文件")

    try:
        salt, nonce, ct = (
            base64.b64decode(envelope[field], altchars=b"-_", validate=True)
            for field in ("salt", "nonce", "ciphertext")
        )
        if (
            len(salt) != 16
            or len(nonce) != 12
            or envelope["iterations"] != PBKDF2_ITERATIONS
            or envelope["kdf"] != "pbkdf2_hmac_sha256"
        ):
            raise ValueError("备份头不符合当前格式")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("备份文件密文头损坏，无法解析") from exc

    key = _derive_key(passphrase, salt)
    try:
        plain_compressed = AESGCM(key).decrypt(nonce, ct, BACKUP_MAGIC.encode("ascii"))
        dobj = zlib.decompressobj()
        raw_bytes = dobj.decompress(plain_compressed, MAX_PAYLOAD_BYTES + 1)
        if len(raw_bytes) > MAX_PAYLOAD_BYTES or not dobj.eof or dobj.unused_data:
            raise ValueError("备份解压体积超过 64 MB 或数据不完整")
        data = json.loads(raw_bytes.decode("utf-8"))
    except (InvalidTag, zlib.error, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("解密失败：口令错误或备份文件已被篡改") from exc

    if not isinstance(data, dict):
        raise ValueError("解密后的备份数据结构无效")
    meta = {
        "version": envelope.get("version"),
        "created_at": envelope.get("created_at"),
        "counts": {k: len(v) for k, v in data.items() if isinstance(v, list)},
    }
    return data, meta


@dataclass(frozen=True)
class BackupTable:
    model: type[Base]
    columns: tuple[str, ...]
    key: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.model.__tablename__

    def query(self):
        query = select(self.model)
        if self.model is SystemSetting:
            query = query.where(SystemSetting.key.in_(SETTING_KEYS))
        return query.order_by(*self.model.__table__.primary_key.columns)

    def encode(self, row: Base) -> dict[str, Any]:
        def value(field):
            v = getattr(row, field)
            return v.isoformat() if isinstance(v, datetime) else v

        return {field: value(field) for field in self.columns}

    def decode(self, record) -> dict[str, Any]:
        if not isinstance(record, dict) or record.keys() != set(self.columns):
            raise ValueError(f"备份字段与 {self.name} 不一致")
        values = record.copy()
        for field in self.columns:
            column = self.model.__table__.c[field]
            value = values[field]
            if value is None and column.nullable:
                continue
            if isinstance(column.type, UTCDateTime):
                if not isinstance(value, str):
                    raise ValueError(f"{self.name}.{field} 时间格式无效")
                values[field] = datetime.fromisoformat(value)
                continue
            expected = column.type.python_type
            if expected is float and type(value) in (int, float) and math.isfinite(value):
                continue
            if type(value) is not expected or expected is float:
                raise ValueError(f"{self.name}.{field} 的值无效")
            if expected is str and column.type.length and len(value) > column.type.length:
                raise ValueError(f"{self.name}.{field} 超出长度限制")
        if self.model is SystemSetting:
            _setting_value(values["key"], values["value"])
        return values


SETTING_KEYS = (WATCHLIST_GROUPS_SETTING_KEY, PORTFOLIO_CAPITAL_KEY, COMPARE_GROUPS_KEY)


# 仅导入业务字段，数据库自增主键由目标库生成。无唯一键的流水和日志须保留同笔多条记录。
TABLES = (
    BackupTable(
        WatchlistItem,
        (
            "symbol",
            "name",
            "group_name",
            "note",
            "alert_above",
            "alert_below",
            "sort_order",
            "created_at",
        ),
        ("symbol", "group_name"),
    ),
    BackupTable(
        PortfolioPosition,
        (
            "symbol",
            "name",
            "theme",
            "shares",
            "avg_cost",
            "stop_loss",
            "target_price",
            "thesis",
            "opened_at",
            "updated_at",
        ),
        ("symbol",),
    ),
    BackupTable(
        TradeExecution,
        (
            "trade_date",
            "symbol",
            "name",
            "side",
            "price",
            "shares",
            "fee_yuan",
            "strategy_tag",
            "market_stage",
            "thesis",
            "cost_basis_before",
            "initial_stop_loss",
            "realized_pnl_yuan",
            "realized_pnl_pct",
            "created_at",
        ),
        (),
    ),
    BackupTable(
        TradeJournalEntry,
        (
            "trade_date",
            "symbol",
            "name",
            "direction",
            "entry_pattern",
            "market_stage",
            "mistake_tag",
            "pnl_pct",
            "reflection",
            "next_plan",
            "created_at",
        ),
        (),
    ),
    BackupTable(
        DailyReviewSnapshot,
        ("trade_date", "summary_json", "watch_pool_json", "user_note", "ai_summary", "updated_at"),
        ("trade_date",),
    ),
    BackupTable(
        CustomStrategy,
        (
            "strategy_id",
            "name",
            "category",
            "description",
            "dsl_json",
            "origin",
            "nl_prompt",
            "backtest_summary_json",
            "enabled",
            "created_at",
            "updated_at",
        ),
        ("strategy_id",),
    ),
    BackupTable(
        AlertRule,
        (
            "symbol",
            "rule_type",
            "threshold",
            "enabled",
            "cooldown_minutes",
            "last_triggered_at",
            "note",
            "created_at",
            "updated_at",
        ),
        ("symbol", "rule_type"),
    ),
    BackupTable(
        DailyBattlePlanItem,
        (
            "trade_date",
            "symbol",
            "name",
            "theme",
            "role",
            "auction_open_min_pct",
            "auction_open_max_pct",
            "auction_min_amount_wan",
            "entry_trigger",
            "entry_price",
            "stop_loss",
            "target_price",
            "position_pct",
            "invalidation_rule",
            "status",
            "notes",
            "sort_order",
            "created_at",
            "updated_at",
        ),
        ("trade_date", "symbol"),
    ),
    BackupTable(
        DynamicWatchlistGroup,
        (
            "group_id",
            "name",
            "strategy_id",
            "strategy_name",
            "strategy_source",
            "universe_scope",
            "exclude_st",
            "exclude_bse",
            "max_items",
            "refresh_interval_sec",
            "last_matches_json",
            "last_matched_count",
            "last_scanned_count",
            "last_refreshed_at",
            "created_at",
            "updated_at",
        ),
        ("group_id",),
    ),
    BackupTable(
        SymbolBlacklistItem, ("symbol", "name", "reason", "expires_date", "created_at"), ("symbol",)
    ),
    BackupTable(
        LhbBranchLabel,
        ("branch_keyword", "seat_category", "seat_label", "note", "source", "updated_at"),
        ("branch_keyword",),
    ),
    BackupTable(SystemSetting, ("key", "value", "updated_at"), ("key",)),
)


def _setting_value(key, value):
    if key not in SETTING_KEYS:
        raise ValueError("备份包含不允许还原的系统设置")
    if key == PORTFOLIO_CAPITAL_KEY:
        capital = float(value)
        if not math.isfinite(capital) or capital <= 0:
            raise ValueError("账户本金无效")
        return capital
    groups = json.loads(value)
    if not isinstance(groups, list):
        raise ValueError("备份中的分组格式无效")
    for group in groups:
        if key == WATCHLIST_GROUPS_SETTING_KEY:
            valid = isinstance(group, str) and group.strip()
        else:
            valid = (
                isinstance(group, dict)
                and isinstance(group.get("id"), str)
                and isinstance(group.get("name"), str)
                and isinstance(group.get("symbols"), list)
                and all(isinstance(symbol, str) for symbol in group["symbols"])
            )
        if not valid:
            raise ValueError("备份中的分组内容无效")
    return groups


def _merge_groups(row: SystemSetting, value: str) -> bool:
    # 初始库也有空分组清单。按名称或联盯编号补入，不覆盖本地同名配置。
    if row.key == PORTFOLIO_CAPITAL_KEY:
        return False
    groups = _setting_value(row.key, row.value)
    seen = {group if isinstance(group, str) else group["id"] for group in groups}
    before = len(groups)
    for group in _setting_value(row.key, value):
        key = group if isinstance(group, str) else group["id"]
        if key not in seen:
            groups.append(group)
            seen.add(key)
    if len(groups) == before:
        return False
    row.value = json.dumps(groups, ensure_ascii=False)
    row.updated_at = datetime.now(CN_TZ)
    return True


async def export_encrypted_backup(db: DatabaseManager, passphrase: str) -> dict[str, Any]:
    """一次读取全部允许迁移的业务数据，退出读事务后再压缩加密。"""
    async with db.read_session() as session:
        payload = {
            table.name: [table.encode(row) for row in await session.scalars(table.query())]
            for table in TABLES
        }
    encrypted_content = await asyncio.to_thread(encrypt_backup_bundle, payload, passphrase)
    ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
    return {
        "filename": f"alphapulse_backup_{ts}.apbak",
        "counts": {name: len(rows) for name, rows in payload.items()},
        "content": encrypted_content,
    }


def _read_backup(raw_text: str, passphrase: str):
    data, meta = decrypt_backup_bundle(raw_text, passphrase)
    if data.keys() != {table.name for table in TABLES} or not all(
        isinstance(rows, list) for rows in data.values()
    ):
        raise ValueError("备份表清单不完整，已停止还原")
    for table in TABLES:
        data[table.name] = [table.decode(record) for record in data[table.name]]
    return data, meta


async def _restore_table(session, table: BackupTable, rows: list[dict], replace: bool) -> int:
    model = table.model
    if replace:
        statement = delete(model)
        if model is SystemSetting:
            statement = statement.where(SystemSetting.key.in_(SETTING_KEYS))
        await session.execute(statement)
        session.add_all(model(**values) for values in rows)
        return len(rows)

    fields = table.key or table.columns
    existing = list(await session.scalars(table.query()))
    seen = Counter(tuple(getattr(obj, k) for k in fields) for obj in existing)
    settings = {obj.key: obj for obj in existing} if model is SystemSetting else {}
    strategies = {obj.strategy_id for obj in existing} if model is DynamicWatchlistGroup else set()
    added = 0
    for values in rows:
        key = tuple(values[k] for k in fields)
        if seen[key]:
            if not table.key:
                seen[key] -= 1
            elif model is SystemSetting:
                added += _merge_groups(settings[values["key"]], values["value"])
            continue
        if model is DynamicWatchlistGroup:
            if values["strategy_id"] in strategies:
                continue
            strategies.add(values["strategy_id"])
        obj = model(**values)
        session.add(obj)
        if model is SystemSetting:
            settings[obj.key] = obj
        if table.key:
            seen[key] += 1
        added += 1
    return added


async def restore_encrypted_backup(
    db: DatabaseManager,
    raw_text: str,
    passphrase: str,
    *,
    mode: str = "merge",
) -> dict[str, Any]:
    """先校验完整清单，再在同一事务中合并或替换。任何表写入出错时全部回滚。"""
    clean_mode = mode.strip().lower()
    if clean_mode not in ("merge", "replace"):
        raise ValueError("mode 必须为 merge 或 replace")
    data, meta = await asyncio.to_thread(_read_backup, raw_text, passphrase)
    restored = {}
    try:
        async with db.session() as session:
            for table in TABLES:
                restored[table.name] = await _restore_table(
                    session, table, data[table.name], clean_mode == "replace"
                )
    except IntegrityError as exc:
        raise ValueError("备份中的记录存在约束冲突，还原已回滚") from exc
    return {
        "restored": True,
        "mode": clean_mode,
        "backup_meta": meta,
        "counts": restored,
        "total_records_added": sum(restored.values()),
    }
