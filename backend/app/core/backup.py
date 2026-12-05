"""本地隐私数据端到端口令加密备份与一键还原服务（PBKDF2-HMAC-SHA256 + AES-256-GCM）。

安全设计原则：
1. 仅备份用户核心私有研究与账本数据（自选股、模拟持仓、买卖流水、交易日志错题本、复盘笔记、自定义策略、预警规则），
   刻意排除外部 API Key 与通知凭据表，避免跨机迁移时暴露密钥；
2. 基于用户口令经 200,000 轮 PBKDF2-HMAC-SHA256 派生 256-bit 密钥，使用 zlib 压缩 + AES-256-GCM 认证加密，
   输出带版本校验的 `.apbak` JSON 密文包；口令错误或文件被篡改会立即拒绝解密。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import zlib
from datetime import datetime
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, select

from app.core.calendar import CN_TZ
from app.storage.db import DatabaseManager
from app.storage.models import (
    AlertRule,
    CustomStrategy,
    DailyReviewSnapshot,
    PortfolioPosition,
    TradeExecution,
    TradeJournalEntry,
    WatchlistItem,
)

BACKUP_MAGIC = "ALPHAPULSE_ENC_BACKUP"
BACKUP_VERSION = 1
PBKDF2_ITERATIONS = 200_000


def _derive_key(passphrase: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    if len(passphrase.strip()) < 6:
        raise ValueError("加密口令长度至少需要 6 个字符")
    return hashlib.pbkdf2_hmac(
        "sha256",
        passphrase.encode("utf-8"),
        salt,
        iterations,
        dklen=32,
    )


def encrypt_backup_bundle(data: dict[str, Any], passphrase: str) -> str:
    """将用户隐私数据字典压缩并用口令派生密钥 AES-256-GCM 加密为 `.apbak` 文本。"""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(passphrase, salt)
    raw_bytes = zlib.compress(json.dumps(data, ensure_ascii=False).encode("utf-8"), level=6)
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

    if not isinstance(envelope, dict) or envelope.get("magic") != BACKUP_MAGIC:
        raise ValueError("备份文件标识不匹配，请确认是 AlphaPulse 导出的 .apbak 文件")

    try:
        salt = base64.urlsafe_b64decode(str(envelope["salt"]).encode("ascii"))
        nonce = base64.urlsafe_b64decode(str(envelope["nonce"]).encode("ascii"))
        ct = base64.urlsafe_b64decode(str(envelope["ciphertext"]).encode("ascii"))
        iters = int(envelope.get("iterations") or PBKDF2_ITERATIONS)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("备份文件密文头损坏，无法解析") from exc

    key = _derive_key(passphrase, salt, iterations=max(10_000, min(iters, 500_000)))
    max_decompressed_bytes = 64 * 1024 * 1024
    try:
        plain_compressed = AESGCM(key).decrypt(nonce, ct, BACKUP_MAGIC.encode("ascii"))
        dobj = zlib.decompressobj()
        raw_bytes = dobj.decompress(plain_compressed, max_decompressed_bytes)
        if dobj.unconsumed_tail:
            raise ValueError("备份解压体积超出 64MB 安全上限")
        data = json.loads(raw_bytes.decode("utf-8"))
    except (InvalidTag, zlib.error, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("解密失败：口令错误或备份文件已被篡改") from exc

    if not isinstance(data, dict):
        raise ValueError("解密后的备份数据结构无效")
    meta = {
        "version": envelope.get("version"),
        "created_at": envelope.get("created_at"),
        "counts": envelope.get("counts") or {},
    }
    return data, meta


async def export_encrypted_backup(db: DatabaseManager, passphrase: str) -> dict[str, Any]:
    """从 SQLite 读取 7 张用户核心私有表并生成加密备份文件内容。"""
    async with db.read_session() as sess:
        watchlist = (await sess.execute(select(WatchlistItem))).scalars().all()
        positions = (await sess.execute(select(PortfolioPosition))).scalars().all()
        executions = (await sess.execute(select(TradeExecution))).scalars().all()
        journals = (await sess.execute(select(TradeJournalEntry))).scalars().all()
        reviews = (await sess.execute(select(DailyReviewSnapshot))).scalars().all()
        strategies = (await sess.execute(select(CustomStrategy))).scalars().all()
        alert_rules = (await sess.execute(select(AlertRule))).scalars().all()

    payload: dict[str, Any] = {
        "watchlist_items": [
            {
                "symbol": x.symbol,
                "name": x.name,
                "group_name": x.group_name,
                "note": x.note,
                "alert_above": x.alert_above,
                "alert_below": x.alert_below,
                "sort_order": x.sort_order,
            }
            for x in watchlist
        ],
        "portfolio_positions": [
            {
                "symbol": x.symbol,
                "name": x.name,
                "theme": x.theme,
                "shares": x.shares,
                "avg_cost": x.avg_cost,
                "stop_loss": x.stop_loss,
                "target_price": x.target_price,
                "thesis": x.thesis,
                "opened_at": x.opened_at,
            }
            for x in positions
        ],
        "trade_executions": [
            {
                "trade_date": x.trade_date,
                "symbol": x.symbol,
                "name": x.name,
                "side": x.side,
                "price": x.price,
                "shares": x.shares,
                "fee_yuan": x.fee_yuan,
                "strategy_tag": x.strategy_tag,
                "market_stage": x.market_stage,
                "thesis": x.thesis,
                "cost_basis_before": x.cost_basis_before,
                "initial_stop_loss": x.initial_stop_loss,
                "realized_pnl_yuan": x.realized_pnl_yuan,
                "realized_pnl_pct": x.realized_pnl_pct,
            }
            for x in executions
        ],
        "trade_journal_entries": [
            {
                "trade_date": x.trade_date,
                "symbol": x.symbol,
                "name": x.name,
                "direction": x.direction,
                "mistake_tag": x.mistake_tag,
                "pnl_pct": x.pnl_pct,
                "reflection": x.reflection,
                "next_plan": x.next_plan,
            }
            for x in journals
        ],
        "daily_review_snapshots": [
            {
                "trade_date": x.trade_date,
                "summary_json": x.summary_json,
                "watch_pool_json": x.watch_pool_json,
                "user_note": x.user_note,
                "ai_summary": x.ai_summary,
            }
            for x in reviews
        ],
        "custom_strategies": [
            {
                "strategy_id": x.strategy_id,
                "name": x.name,
                "category": x.category,
                "description": x.description,
                "dsl_json": x.dsl_json,
                "enabled": x.enabled,
            }
            for x in strategies
        ],
        "alert_rules": [
            {
                "symbol": x.symbol,
                "rule_type": x.rule_type,
                "threshold": x.threshold,
                "enabled": x.enabled,
                "cooldown_minutes": x.cooldown_minutes,
                "note": x.note,
            }
            for x in alert_rules
        ],
    }
    encrypted_content = await asyncio.to_thread(encrypt_backup_bundle, payload, passphrase)
    counts = {k: len(v) for k, v in payload.items()}
    ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
    return {
        "filename": f"alphapulse_backup_{ts}.apbak",
        "counts": counts,
        "content": encrypted_content,
    }


async def restore_encrypted_backup(
    db: DatabaseManager,
    raw_text: str,
    passphrase: str,
    *,
    mode: str = "merge",
) -> dict[str, Any]:
    """解密 `.apbak` 备份包并按 `merge`（幂等合并）或 `replace`（覆盖重建）模式还原。"""
    clean_mode = mode.strip().lower()
    if clean_mode not in ("merge", "replace"):
        raise ValueError("mode 必须为 merge 或 replace")

    data, meta = await asyncio.to_thread(decrypt_backup_bundle, raw_text, passphrase)
    restored: dict[str, int] = {}

    async with db.session() as sess:
        if clean_mode == "replace":
            for model in (
                WatchlistItem,
                PortfolioPosition,
                TradeExecution,
                TradeJournalEntry,
                DailyReviewSnapshot,
                CustomStrategy,
                AlertRule,
            ):
                await sess.execute(delete(model))

        # 1. Watchlist
        existing_wl = {
            (r.symbol, r.group_name)
            for r in (await sess.execute(select(WatchlistItem))).scalars().all()
        }
        wl_cnt = 0
        for row in data.get("watchlist_items") or []:
            if not isinstance(row, dict) or not row.get("symbol"):
                continue
            key = (str(row["symbol"]), str(row.get("group_name") or "核心观察"))
            if key in existing_wl:
                continue
            sess.add(
                WatchlistItem(
                    symbol=key[0],
                    name=str(row.get("name") or key[0]),
                    group_name=key[1],
                    note=str(row.get("note") or ""),
                    alert_above=row.get("alert_above"),
                    alert_below=row.get("alert_below"),
                    sort_order=int(row.get("sort_order") or 0),
                )
            )
            existing_wl.add(key)
            wl_cnt += 1
        restored["watchlist_items"] = wl_cnt

        # 2. PortfolioPosition
        existing_pos = {
            r.symbol for r in (await sess.execute(select(PortfolioPosition))).scalars().all()
        }
        pos_cnt = 0
        for row in data.get("portfolio_positions") or []:
            if not isinstance(row, dict) or not row.get("symbol"):
                continue
            sym = str(row["symbol"])
            if sym in existing_pos:
                continue
            sess.add(
                PortfolioPosition(
                    symbol=sym,
                    name=str(row.get("name") or sym),
                    theme=str(row.get("theme") or ""),
                    shares=int(row.get("shares") or 0),
                    avg_cost=float(row.get("avg_cost") or 0.0),
                    stop_loss=row.get("stop_loss"),
                    target_price=row.get("target_price"),
                    thesis=str(row.get("thesis") or ""),
                    opened_at=str(row.get("opened_at") or ""),
                )
            )
            existing_pos.add(sym)
            pos_cnt += 1
        restored["portfolio_positions"] = pos_cnt

        # 3. TradeExecution（replace 模式下保留同日同价同量分批成交，仅 merge 模式按特征键幂等去重）
        existing_ex = (
            set()
            if clean_mode == "replace"
            else {
                (r.trade_date, r.symbol, r.side, round(float(r.price), 3), int(r.shares))
                for r in (await sess.execute(select(TradeExecution))).scalars().all()
            }
        )
        ex_cnt = 0
        for row in data.get("trade_executions") or []:
            if not isinstance(row, dict) or not row.get("symbol") or not row.get("trade_date"):
                continue
            key = (
                str(row["trade_date"]),
                str(row["symbol"]),
                str(row.get("side") or "buy"),
                round(float(row.get("price") or 0.0), 3),
                int(row.get("shares") or 0),
            )
            if clean_mode == "merge" and key in existing_ex:
                continue
            sess.add(
                TradeExecution(
                    trade_date=key[0],
                    symbol=key[1],
                    name=str(row.get("name") or key[1]),
                    side=key[2],
                    price=float(row.get("price") or 0.0),
                    shares=key[4],
                    fee_yuan=float(row.get("fee_yuan") or 0.0),
                    strategy_tag=str(row.get("strategy_tag") or "常规交易"),
                    market_stage=str(row.get("market_stage") or ""),
                    thesis=str(row.get("thesis") or ""),
                    cost_basis_before=row.get("cost_basis_before"),
                    initial_stop_loss=row.get("initial_stop_loss"),
                    realized_pnl_yuan=row.get("realized_pnl_yuan"),
                    realized_pnl_pct=row.get("realized_pnl_pct"),
                )
            )
            if clean_mode == "merge":
                existing_ex.add(key)
            ex_cnt += 1
        restored["trade_executions"] = ex_cnt

        # 4. TradeJournalEntry
        existing_j = {
            (r.trade_date, r.symbol, r.direction, r.mistake_tag, r.reflection[:60])
            for r in (await sess.execute(select(TradeJournalEntry))).scalars().all()
        }
        j_cnt = 0
        for row in data.get("trade_journal_entries") or []:
            ref = str(row.get("reflection") or "")
            key = (
                str(row["trade_date"]),
                str(row.get("symbol") or ""),
                str(row.get("direction") or "observe"),
                str(row.get("mistake_tag") or ""),
                ref[:60],
            )
            if key in existing_j:
                continue
            sess.add(
                TradeJournalEntry(
                    trade_date=key[0],
                    symbol=key[1],
                    name=str(row.get("name") or ""),
                    direction=key[2],
                    mistake_tag=key[3],
                    pnl_pct=row.get("pnl_pct"),
                    reflection=ref,
                    next_plan=str(row.get("next_plan") or ""),
                )
            )
            existing_j.add(key)
            j_cnt += 1
        restored["trade_journal_entries"] = j_cnt

        # 5. DailyReviewSnapshot
        existing_rev = {
            r.trade_date for r in (await sess.execute(select(DailyReviewSnapshot))).scalars().all()
        }
        rev_cnt = 0
        for row in data.get("daily_review_snapshots") or []:
            td = str(row["trade_date"])
            if td in existing_rev:
                continue
            sess.add(
                DailyReviewSnapshot(
                    trade_date=td,
                    summary_json=str(row.get("summary_json") or "{}"),
                    watch_pool_json=str(row.get("watch_pool_json") or "[]"),
                    user_note=str(row.get("user_note") or ""),
                    ai_summary=str(row.get("ai_summary") or ""),
                )
            )
            existing_rev.add(td)
            rev_cnt += 1
        restored["daily_review_snapshots"] = rev_cnt

        # 6. CustomStrategy
        existing_st = {
            r.strategy_id for r in (await sess.execute(select(CustomStrategy))).scalars().all()
        }
        st_cnt = 0
        for row in data.get("custom_strategies") or []:
            sid = str(row["strategy_id"])
            if sid in existing_st:
                continue
            sess.add(
                CustomStrategy(
                    strategy_id=sid,
                    name=str(row.get("name") or sid),
                    category=str(row.get("category") or "自定义策略"),
                    description=str(row.get("description") or ""),
                    dsl_json=str(row.get("dsl_json") or "{}"),
                    enabled=bool(row.get("enabled", True)),
                )
            )
            existing_st.add(sid)
            st_cnt += 1
        restored["custom_strategies"] = st_cnt

        # 7. AlertRule
        existing_ar = {
            (r.symbol, r.rule_type) for r in (await sess.execute(select(AlertRule))).scalars().all()
        }
        ar_cnt = 0
        for row in data.get("alert_rules") or []:
            key = (str(row.get("symbol") or "*"), str(row["rule_type"]))
            if key in existing_ar:
                continue
            sess.add(
                AlertRule(
                    symbol=key[0],
                    rule_type=key[1],
                    threshold=float(row.get("threshold") or 0.0),
                    enabled=bool(row.get("enabled", True)),
                    cooldown_minutes=int(row.get("cooldown_minutes") or 30),
                    note=str(row.get("note") or ""),
                )
            )
            existing_ar.add(key)
            ar_cnt += 1
        restored["alert_rules"] = ar_cnt

    return {
        "restored": True,
        "mode": clean_mode,
        "backup_meta": meta,
        "counts": restored,
        "total_records_added": sum(restored.values()),
    }
