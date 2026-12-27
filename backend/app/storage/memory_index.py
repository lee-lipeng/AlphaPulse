"""本地交易记忆全文索引。索引只存可检索字段，业务表仍是唯一事实来源。"""

from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

_FIELDS = {
    "trade_executions": ("name", "strategy_tag", "market_stage", "thesis"),
    "trade_journal_entries": ("name", "mistake_tag", "reflection", "next_plan", "market_stage", "entry_pattern"),
    "ai_research_reports": ("name", "dossier_json"),
}


async def ensure_memory_indexes(conn: Any) -> bool:
    """只在首次建表时回填存量。后续增删改由同一 SQLite 事务内的触发器维护。"""
    for table, fields in _FIELDS.items():
        index = table + "_fts"
        exists = await conn.scalar(text("SELECT 1 FROM sqlite_master WHERE name=:name"), {"name": index})
        if exists:
            continue
        columns = ", ".join(fields)
        values = ", ".join("new." + field for field in fields)
        try:
            async with conn.begin_nested():
                await conn.exec_driver_sql(
                    f"CREATE VIRTUAL TABLE {index} USING fts5({columns}, tokenize='trigram')"
                )
                await conn.exec_driver_sql(f"INSERT INTO {index}(rowid,{columns}) SELECT id,{columns} FROM {table}")
                for action in ("insert", "update", "delete"):
                    delete = f"DELETE FROM {index} WHERE rowid=old.id;" if action != "insert" else ""
                    insert = f"INSERT INTO {index}(rowid,{columns}) VALUES(new.id,{values});" if action != "delete" else ""
                    await conn.exec_driver_sql(
                        f"CREATE TRIGGER {index}_{action} AFTER {action} ON {table} BEGIN {delete} {insert} END"
                    )
        except OperationalError as exc:
            if "no such module" in str(exc) or "tokenizer" in str(exc):
                return False
            raise
    return True


async def matching_ids(session: Any, table: str, terms: set[str], indexed: bool) -> list[int]:
    """三字以上使用 FTS5，短中文词保留子串语义，全部查询词参数化。"""
    fields = _FIELDS[table]
    ids: set[int] = set()
    words = {term.strip().lower()[:128] for term in terms if term and term.strip()}
    long_words = {word for word in words if len(word) >= 3} if indexed else set()
    if long_words:
        pattern = " OR ".join('"' + word.replace('"', '""') + '"' for word in sorted(long_words))
        query = text(f"SELECT rowid FROM {table}_fts WHERE {table}_fts MATCH :pattern ORDER BY rank LIMIT 200")
        ids.update((await session.scalars(query, {"pattern": pattern})).all())
    short_words = sorted(words - long_words)
    if short_words:
        params = {f"w{i}": word for i, word in enumerate(short_words)}
        predicates = " OR ".join(
            f"instr(lower({field}), :{key}) > 0" for key in params for field in fields
        ) if indexed else " OR ".join(
            f"lower({field}) LIKE :{key} ESCAPE '!'" for key in params for field in fields
        )
        if not indexed:
            params = {k: "%" + v.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%" for k, v in params.items()}
        query = text(f"SELECT id FROM {table} WHERE {predicates} ORDER BY id DESC LIMIT 200")
        ids.update((await session.scalars(query, params)).all())
    return sorted(ids)
