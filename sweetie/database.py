"""Async DB layer. MySQL/TiDB through an aiomysql pool with SSL, or local SQLite."""
from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Sequence

Row = dict[str, Any]
Statement = tuple[str, Sequence[Any]]


class Database:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.mysql = cfg.db_backend == "mysql"
        self.backend_name = "MySQL" if self.mysql else "SQLite"
        self._pool = None
        self._aiomysql = None
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    async def connect(self, attempts: int = 5) -> None:
        if self.mysql:
            import aiomysql
            import ssl as _ssl

            self._aiomysql = aiomysql
            ssl_ctx = None
            if getattr(self.cfg, "mysql_ssl", True):
                ssl_ctx = _ssl.create_default_context()
                ssl_ctx.check_hostname = False
                ssl_ctx.verify_mode = _ssl.CERT_NONE  # TiDB: SSL إجباري لكن بدون تحقق صارم
            last: Exception | None = None
            for n in range(1, attempts + 1):
                try:
                    self._pool = await aiomysql.create_pool(
                        host=self.cfg.mysql_host,
                        port=self.cfg.mysql_port,
                        user=self.cfg.mysql_user,
                        password=self.cfg.mysql_password,
                        db=self.cfg.mysql_db,
                        charset="utf8mb4",
                        autocommit=True,
                        minsize=1,
                        maxsize=5,
                        pool_recycle=240,
                        connect_timeout=15,
                        ssl=ssl_ctx,
                    )
                    break
                except Exception as exc:
                    last = exc
                    await asyncio.sleep(min(2 * n, 10))
            else:
                raise ConnectionError(f"TiDB/MySQL غير متاح بعد {attempts} محاولات: {last}")
        else:
            path = Path(self.cfg.sqlite_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._conn = conn
        await self.init_schema()

    async def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            await self._pool.wait_closed()
            self._pool = None
        if self._conn is not None:
            with self._lock:
                self._conn.close()
            self._conn = None

    def q(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.mysql else sql

    def upsert(self, table: str, cols: list[str], key: str, update_expr: str) -> str:
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        if self.mysql:
            return f"INSERT INTO {table} ({names}) VALUES ({marks}) ON DUPLICATE KEY UPDATE {update_expr}"
        update_expr = re.sub(r"VALUES\((\w+)\)", r"excluded.\1", update_expr)
        return f"INSERT INTO {table} ({names}) VALUES ({marks}) ON CONFLICT({key}) DO UPDATE SET {update_expr}"

    def insert_ignore(self, table: str, cols: list[str]) -> str:
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        verb = "INSERT IGNORE" if self.mysql else "INSERT OR IGNORE"
        return f"{verb} INTO {table} ({names}) VALUES ({marks})"

    def insert_ignore_select(self, table: str, cols: list[str], select_sql: str) -> str:
        verb = "INSERT IGNORE" if self.mysql else "INSERT OR IGNORE"
        return f"{verb} INTO {table} ({', '.join(cols)}) {select_sql}"

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        return await self._run(sql, params, "exec")

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> Row | None:
        return await self._run(sql, params, "one")

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        return await self._run(sql, params, "all")

    async def transaction(self, statements: list[Statement]) -> None:
        if not statements:
            return
        if self.mysql:
            async with self._pool.acquire() as conn:
                try:
                    await conn.begin()
                    async with conn.cursor() as cur:
                        for sql, params in statements:
                            await cur.execute(self.q(sql), tuple(params) or None)
                    await conn.commit()
                except Exception:
                    await conn.rollback()
                    raise
        else:
            await asyncio.to_thread(self._sqlite_tx, statements)

    async def _run(self, sql: str, params: Sequence[Any], mode: str):
        params = tuple(params)
        if not self.mysql:
            return await asyncio.to_thread(self._sqlite_run, sql, params, mode)
        sql = self.q(sql)
        retryable = (self._aiomysql.OperationalError, ConnectionError, OSError)
        for attempt in (1, 2):
            try:
                async with self._pool.acquire() as conn:
                    async with conn.cursor(self._aiomysql.DictCursor) as cur:
                        await cur.execute(sql, params or None)
                        if mode == "one":
                            return await cur.fetchone()
                        if mode == "all":
                            return list(await cur.fetchall())
                        return cur.rowcount
            except retryable:
                if attempt == 2:
                    raise
                await asyncio.sleep(0.3)

    def _sqlite_run(self, sql: str, params: tuple, mode: str):
        with self._lock:
            cur = self._conn.execute(sql, params)
            if mode == "one":
                row = cur.fetchone()
                return dict(row) if row else None
            if mode == "all":
                return [dict(r) for r in cur.fetchall()]
            return cur.rowcount

    def _sqlite_tx(self, statements: list[Statement]) -> None:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                for sql, params in statements:
                    self._conn.execute(sql, tuple(params))
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    async def init_schema(self) -> None:
        tail = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4" if self.mysql else ""
        tables = [
            f"CREATE TABLE IF NOT EXISTS tags (tag_name VARCHAR(255) NOT NULL PRIMARY KEY, tag_type VARCHAR(16) NOT NULL){tail}",
            f"CREATE TABLE IF NOT EXISTS stats (id INT NOT NULL PRIMARY KEY, total INT DEFAULT 0, accepted INT DEFAULT 0, rejected INT DEFAULT 0){tail}",
            f"CREATE TABLE IF NOT EXISTS stats_user (user_id BIGINT NOT NULL PRIMARY KEY, total INT DEFAULT 0, accepted INT DEFAULT 0, rejected INT DEFAULT 0){tail}",
            f"CREATE TABLE IF NOT EXISTS state (skey VARCHAR(64) NOT NULL PRIMARY KEY, sval TEXT){tail}",
            f"CREATE TABLE IF NOT EXISTS blocked_words (word VARCHAR(255) NOT NULL PRIMARY KEY){tail}",
            f"CREATE TABLE IF NOT EXISTS blocked_uploaders (name VARCHAR(255) NOT NULL PRIMARY KEY){tail}",
            f"CREATE TABLE IF NOT EXISTS nb_tags (tag_name VARCHAR(255) NOT NULL PRIMARY KEY, accepted INT NOT NULL DEFAULT 0, rejected INT NOT NULL DEFAULT 0){tail}",
            f"CREATE TABLE IF NOT EXISTS hashes (hash_hex VARCHAR(16) NOT NULL PRIMARY KEY, image_id BIGINT, ts BIGINT){tail}",
            (
                "CREATE TABLE IF NOT EXISTS reviews ("
                "image_id BIGINT NOT NULL PRIMARY KEY, message_id BIGINT NULL UNIQUE, status VARCHAR(16) NOT NULL, "
                "uploader VARCHAR(255), description TEXT, image_url TEXT, post_url VARCHAR(255), download_url TEXT, "
                "thumb_url TEXT, tags TEXT, score INT DEFAULT 0, risk DOUBLE DEFAULT 0, created_at BIGINT NOT NULL"
                f"){tail}"
            ),
            # جدول التفعيل (جديد) - يُخزَّن فيه تجزئة المفتاح فقط
            (
                "CREATE TABLE IF NOT EXISTS licenses ("
                "key_hash VARCHAR(64) NOT NULL PRIMARY KEY, "
                "guild_id BIGINT NULL, "
                "plan VARCHAR(32) NOT NULL DEFAULT 'premium', "
                "expires_at BIGINT NULL, "
                "created_at BIGINT NOT NULL, "
                "redeemed_at BIGINT NULL, "
                "source VARCHAR(32) NOT NULL DEFAULT 'dodo'"
                f"){tail}"
            ),
        ]
        tables += _guild_tables(tail)
        for sql in tables:
            await self.execute(sql)


def _guild_tables(tail: str) -> list[str]:
    """Multi-server tables: every row belongs to exactly one server (guild_id is part of the key).
    The old single-server tables stay untouched; their data is copied once (Repo.migrate_legacy)."""
    gid = "guild_id BIGINT NOT NULL"
    counters = "total INT DEFAULT 0, accepted INT DEFAULT 0, rejected INT DEFAULT 0"
    specs = {
        "guilds": "guild_id BIGINT NOT NULL PRIMARY KEY, admin_channel_id BIGINT NULL, "
                  "publish_channel_id BIGINT NULL, webhook_url TEXT NULL",
        "g_state": f"{gid}, skey VARCHAR(64) NOT NULL, sval TEXT, PRIMARY KEY (guild_id, skey)",
        "g_tags": f"{gid}, tag_name VARCHAR(255) NOT NULL, tag_type VARCHAR(16) NOT NULL, PRIMARY KEY (guild_id, tag_name)",
        "g_words": f"{gid}, word VARCHAR(255) NOT NULL, PRIMARY KEY (guild_id, word)",
        "g_uploaders": f"{gid}, name VARCHAR(255) NOT NULL, PRIMARY KEY (guild_id, name)",
        "g_stats": f"guild_id BIGINT NOT NULL PRIMARY KEY, {counters}",
        "g_stats_user": f"{gid}, user_id BIGINT NOT NULL, {counters}, PRIMARY KEY (guild_id, user_id)",
        "g_nb_tags": f"{gid}, tag_name VARCHAR(255) NOT NULL, accepted INT NOT NULL DEFAULT 0, "
                     "rejected INT NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, tag_name)",
        "g_hashes": f"{gid}, hash_hex VARCHAR(16) NOT NULL, image_id BIGINT, ts BIGINT, PRIMARY KEY (guild_id, hash_hex)",
        "g_reviews": f"{gid}, image_id BIGINT NOT NULL, message_id BIGINT NULL UNIQUE, status VARCHAR(16) NOT NULL, "
                     "uploader VARCHAR(255), description TEXT, image_url TEXT, post_url VARCHAR(255), "
                     "download_url TEXT, thumb_url TEXT, tags TEXT, score INT DEFAULT 0, risk DOUBLE DEFAULT 0, "
                     "created_at BIGINT NOT NULL, PRIMARY KEY (guild_id, image_id)",
    }
    return [f"CREATE TABLE IF NOT EXISTS {name} ({cols}){tail}" for name, cols in specs.items()]