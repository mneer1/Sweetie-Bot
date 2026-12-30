"""Domain queries on top of Database. Every statement is parameterised.

Repo = bot-wide data.  GuildRepo = one server's data (repo.for_guild(id))."""
from __future__ import annotations

import json
import time
from typing import Any

from .database import Database

NB_TOTAL = "__total__"


def _counts(row: dict | None) -> dict[str, int]:
    row = row or {}
    return {k: int(row.get(k) or 0) for k in ("total", "accepted", "rejected")}


class Repo:
    """Bot-wide data: global state, the list of servers, start-up recovery and migration."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def for_guild(self, guild_id: int) -> "GuildRepo":
        return GuildRepo(self.db, guild_id)

    async def state_get(self, key: str, default: str | None = None) -> str | None:
        row = await self.db.fetchone("SELECT sval FROM state WHERE skey = ?", (key,))
        if row and row["sval"] is not None:
            return row["sval"]
        return default

    async def state_set(self, key: str, value: Any) -> None:
        sql = self.db.upsert("state", ["skey", "sval"], "skey", "sval = ?")
        await self.db.execute(sql, (key, str(value), str(value)))

    # --------------------------------------------------------------- servers
    async def get_guild(self, guild_id: int) -> dict | None:
        return await self.db.fetchone("SELECT * FROM guilds WHERE guild_id = ?", (int(guild_id),))

    async def configured_guilds(self) -> list[int]:
        rows = await self.db.fetchall("SELECT guild_id FROM guilds WHERE admin_channel_id IS NOT NULL")
        return [int(r["guild_id"]) for r in rows]

    async def save_guild(self, guild_id: int, admin_channel_id: int, publish_channel_id: int | None,
                         webhook_url: str | None = None) -> None:
        sql = self.db.upsert(
            "guilds", ["guild_id", "admin_channel_id", "publish_channel_id", "webhook_url"], "guild_id",
            "admin_channel_id = VALUES(admin_channel_id), publish_channel_id = VALUES(publish_channel_id), "
            "webhook_url = VALUES(webhook_url)",
        )
        await self.db.execute(sql, (int(guild_id), int(admin_channel_id), publish_channel_id, webhook_url))

    async def migrate_legacy(self, guild_id: int, admin_channel_id: int, webhook_url: str,
                             reviewer_role_ids=()) -> bool:
        """Give the old single-server data to the server that owns ADMIN_CHANNEL_ID. Runs once."""
        if await self.state_get("legacy_migrated") is not None:
            return False
        g = int(guild_id)
        copy = self.db.insert_ignore_select
        statements = [(
            self.db.insert_ignore("guilds", ["guild_id", "admin_channel_id", "publish_channel_id", "webhook_url"]),
            (g, int(admin_channel_id), None, webhook_url or None),
        )]
        for new, old, cols in (
            ("g_tags", "tags", "tag_name, tag_type"),
            ("g_words", "blocked_words", "word"),
            ("g_uploaders", "blocked_uploaders", "name"),
            ("g_stats_user", "stats_user", "user_id, total, accepted, rejected"),
            ("g_nb_tags", "nb_tags", "tag_name, accepted, rejected"),
            ("g_hashes", "hashes", "hash_hex, image_id, ts"),
            ("g_reviews", "reviews", "image_id, message_id, status, uploader, description, image_url, post_url, "
                                     "download_url, thumb_url, tags, score, risk, created_at"),
        ):
            statements.append((copy(new, ["guild_id", *cols.split(", ")], f"SELECT ?, {cols} FROM {old}"), (g,)))
        statements.append((copy("g_stats", ["guild_id", "total", "accepted", "rejected"],
                                "SELECT ?, total, accepted, rejected FROM stats WHERE id = 1"), (g,)))
        statements.append((copy("g_state", ["guild_id", "skey", "sval"],
                                "SELECT ?, skey, sval FROM state WHERE skey LIKE ? OR skey IN (?, ?, ?)"),
                           (g, "setting:%", "reviewer_roles", "last_id", "rules_sig")))
        statements.append((self.db.insert_ignore("state", ["skey", "sval"]), ("legacy_migrated", str(g))))
        await self.db.transaction(statements)
        if reviewer_role_ids:
            repo = self.for_guild(g)
            await repo.set_reviewer_roles(set(await repo.get_reviewer_roles()) | set(reviewer_role_ids))
        return True

    # ----------------------------------------------------------- maintenance
    async def recover_after_crash(self) -> tuple[int, int]:
        """Rows stuck in 'processing' go back to 'pending'; 'queued' rows (message never sent) are dropped
        and that server's fetch cursor is rewound so those images are fetched again."""
        back = await self.db.execute("UPDATE g_reviews SET status = 'pending' WHERE status = 'processing'")
        rows = await self.db.fetchall(
            "SELECT guild_id, MIN(image_id) AS lowest, COUNT(*) AS n FROM g_reviews "
            "WHERE status = 'queued' GROUP BY guild_id"
        )
        if rows:
            await self.db.execute("DELETE FROM g_reviews WHERE status = 'queued'")
        for row in rows:
            repo, lowest = self.for_guild(row["guild_id"]), int(row["lowest"])
            if int(await repo.state_get("last_id", "0") or 0) >= lowest:
                await repo.state_set("last_id", lowest - 1)
        return max(back, 0), sum(int(r["n"]) for r in rows)

    async def prune(self, days: int = 60) -> int:
        cutoff = int(time.time()) - days * 86400
        return await self.db.execute(
            "DELETE FROM g_reviews WHERE status NOT IN ('pending', 'queued', 'processing') AND created_at < ?",
            (cutoff,),
        )


class GuildRepo:
    """One server's data. Every statement is bound to self.gid, so servers cannot see each other."""

    def __init__(self, db: Database, guild_id: int) -> None:
        self.db = db
        self.gid = int(guild_id)

    # ----------------------------------------------------------------- state
    async def state_get(self, key: str, default: str | None = None) -> str | None:
        row = await self.db.fetchone("SELECT sval FROM g_state WHERE guild_id = ? AND skey = ?", (self.gid, key))
        if row and row["sval"] is not None:
            return row["sval"]
        return default

    async def state_set(self, key: str, value: Any) -> None:
        sql = self.db.upsert("g_state", ["guild_id", "skey", "sval"], "guild_id, skey", "sval = ?")
        await self.db.execute(sql, (self.gid, key, str(value), str(value)))

    # ------------------------------------------------------------ reviewer roles
    async def get_reviewer_roles(self) -> list[int]:
        try:
            return [int(x) for x in json.loads(await self.state_get("reviewer_roles", "[]") or "[]")]
        except (ValueError, TypeError):
            return []

    async def set_reviewer_roles(self, role_ids) -> None:
        await self.state_set("reviewer_roles", json.dumps(sorted({int(x) for x in role_ids})))

    # ------------------------------------------------------------------ tags
    async def get_tags(self) -> dict[str, list[str]]:
        rows = await self.db.fetchall("SELECT tag_name, tag_type FROM g_tags WHERE guild_id = ?", (self.gid,))
        out: dict[str, list[str]] = {"include": [], "exclude": []}
        for row in rows:
            name = (row.get("tag_name") or "").strip().lower()
            kind = (row.get("tag_type") or "").strip().lower()
            if name and kind in out:
                out[kind].append(name)
        return out

    async def set_tag(self, name: str, kind: str) -> None:
        await self.set_tags_bulk([name], kind)

    async def set_tags_bulk(self, names: list[str], kind: str) -> None:
        statements = []
        for name in names:
            statements.append(("DELETE FROM g_tags WHERE guild_id = ? AND tag_name = ?", (self.gid, name)))
            statements.append(("INSERT INTO g_tags (guild_id, tag_name, tag_type) VALUES (?, ?, ?)", (self.gid, name, kind)))
        await self.db.transaction(statements)

    async def delete_tag(self, name: str) -> int:
        return await self.db.execute("DELETE FROM g_tags WHERE guild_id = ? AND tag_name = ?", (self.gid, name))

    async def unblock_tags_bulk(self, names: list[str]) -> None:
        """Delete several tags from the blocked list only; required tags are never touched."""
        sql = "DELETE FROM g_tags WHERE guild_id = ? AND tag_name = ? AND tag_type = 'exclude'"
        await self.db.transaction([(sql, (self.gid, name)) for name in names])

    # ------------------------------------------------------ words / uploaders
    async def list_words(self) -> list[str]:
        return [r["word"].lower() for r in await self.db.fetchall("SELECT word FROM g_words WHERE guild_id = ?", (self.gid,)) if r["word"]]

    async def add_word(self, word: str) -> bool:
        return await self.db.execute(self.db.insert_ignore("g_words", ["guild_id", "word"]), (self.gid, word)) == 1

    async def remove_word(self, word: str) -> bool:
        return await self.db.execute("DELETE FROM g_words WHERE guild_id = ? AND word = ?", (self.gid, word)) > 0

    async def list_uploaders(self) -> list[str]:
        return [r["name"].lower() for r in await self.db.fetchall("SELECT name FROM g_uploaders WHERE guild_id = ?", (self.gid,)) if r["name"]]

    async def add_uploader(self, name: str) -> bool:
        return await self.db.execute(self.db.insert_ignore("g_uploaders", ["guild_id", "name"]), (self.gid, name)) == 1

    async def remove_uploader(self, name: str) -> bool:
        return await self.db.execute("DELETE FROM g_uploaders WHERE guild_id = ? AND name = ?", (self.gid, name)) > 0

    # ----------------------------------------------------------------- stats
    async def get_stats(self) -> dict[str, int]:
        return _counts(await self.db.fetchone("SELECT total, accepted, rejected FROM g_stats WHERE guild_id = ?", (self.gid,)))

    async def get_user_stats(self, user_id: int) -> dict[str, int]:
        return _counts(
            await self.db.fetchone("SELECT total, accepted, rejected FROM g_stats_user WHERE guild_id = ? AND user_id = ?",
                                   (self.gid, user_id))
        )

    async def top_users(self, limit: int = 5) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT user_id, total, accepted, rejected FROM g_stats_user WHERE guild_id = ? "
            "ORDER BY total DESC LIMIT ?", (self.gid, int(limit))
        )
        return [{"user_id": int(r["user_id"]), **_counts(r)} for r in rows]

    async def record_decision(self, user_id: int, accepted: bool) -> None:
        field = "accepted" if accepted else "rejected"  # whitelisted literal, never user input
        a, r = (1, 0) if accepted else (0, 1)
        upsert = self.db.upsert(
            "g_stats_user",
            ["guild_id", "user_id", "total", "accepted", "rejected"],
            "guild_id, user_id",
            f"total = COALESCE(total, 0) + 1, {field} = COALESCE({field}, 0) + 1",
        )
        overall = self.db.upsert(
            "g_stats",
            ["guild_id", "total", "accepted", "rejected"],
            "guild_id",
            f"total = COALESCE(total, 0) + 1, {field} = COALESCE({field}, 0) + 1",
        )
        await self.db.transaction([(overall, (self.gid, 1, a, r)), (upsert, (self.gid, int(user_id), 1, a, r))])

    # --------------------------------------------------------------- reviews
    async def create_review(self, *, image_id: int, uploader: str, description: str, image_url: str, post_url: str,
                            download_url: str, thumb_url: str, tags: list[str], score: int, risk: float) -> bool:
        sql = self.db.insert_ignore(
            "g_reviews",
            ["guild_id", "image_id", "status", "uploader", "description", "image_url", "post_url", "download_url",
             "thumb_url", "tags", "score", "risk", "created_at"],
        )
        n = await self.db.execute(
            sql,
            (self.gid, int(image_id), "queued", uploader[:255], description, image_url, post_url, download_url or "",
             thumb_url or "", json.dumps(tags, ensure_ascii=False), int(score), float(risk), int(time.time())),
        )
        return n == 1

    async def attach_message(self, image_id: int, message_id: int) -> None:
        await self.db.execute(
            "UPDATE g_reviews SET message_id = ?, status = 'pending' WHERE guild_id = ? AND image_id = ?",
            (int(message_id), self.gid, int(image_id))
        )

    async def drop_review(self, image_id: int) -> None:
        await self.db.execute("DELETE FROM g_reviews WHERE guild_id = ? AND image_id = ?", (self.gid, int(image_id)))

    async def review_exists(self, image_id: int) -> bool:
        return await self.db.fetchone("SELECT 1 AS x FROM g_reviews WHERE guild_id = ? AND image_id = ?",
                                      (self.gid, int(image_id))) is not None

    async def get_review(self, message_id: int) -> dict | None:
        return await self.db.fetchone("SELECT * FROM g_reviews WHERE guild_id = ? AND message_id = ?",
                                      (self.gid, int(message_id)))

    async def claim_review(self, message_id: int) -> bool:
        n = await self.db.execute(
            "UPDATE g_reviews SET status = 'processing' WHERE guild_id = ? AND message_id = ? AND status = 'pending'",
            (self.gid, int(message_id))
        )
        return n == 1

    async def release_review(self, message_id: int) -> None:
        await self.db.execute(
            "UPDATE g_reviews SET status = 'pending' WHERE guild_id = ? AND message_id = ? AND status = 'processing'",
            (self.gid, int(message_id))
        )

    async def finish_review(self, message_id: int, status: str) -> None:
        await self.db.execute("UPDATE g_reviews SET status = ? WHERE guild_id = ? AND message_id = ?",
                              (status, self.gid, int(message_id)))

    async def pending_count(self) -> int:
        row = await self.db.fetchone("SELECT COUNT(*) AS n FROM g_reviews WHERE guild_id = ? AND status = 'pending'",
                                     (self.gid,))
        return int(row["n"]) if row else 0

    # ---------------------------------------------------------- naive bayes
    async def nb_load(self) -> tuple[dict[str, tuple[int, int]], int, int]:
        rows = await self.db.fetchall("SELECT tag_name, accepted, rejected FROM g_nb_tags WHERE guild_id = ?", (self.gid,))
        counts: dict[str, tuple[int, int]] = {}
        n_acc = n_rej = 0
        for r in rows:
            a, rj = int(r["accepted"] or 0), int(r["rejected"] or 0)
            if r["tag_name"] == NB_TOTAL:
                n_acc, n_rej = a, rj
            else:
                counts[r["tag_name"]] = (a, rj)
        return counts, n_acc, n_rej

    async def nb_learn(self, tags: list[str], accepted: bool) -> None:
        a, r = (1, 0) if accepted else (0, 1)
        sql = self.db.upsert(
            "g_nb_tags",
            ["guild_id", "tag_name", "accepted", "rejected"],
            "guild_id, tag_name",
            "accepted = COALESCE(accepted, 0) + ?, rejected = COALESCE(rejected, 0) + ?",
        )
        names = list(dict.fromkeys(tags))[:80] + [NB_TOTAL]
        await self.db.transaction([(sql, (self.gid, t, a, r, a, r)) for t in names])

    # ---------------------------------------------------------------- hashes
    async def hash_add(self, hex_value: str, image_id: int) -> None:
        await self.db.execute(
            self.db.insert_ignore("g_hashes", ["guild_id", "hash_hex", "image_id", "ts"]), (self.gid, hex_value, int(image_id), int(time.time()))
        )

    async def hash_all(self) -> list[int]:
        rows = await self.db.fetchall("SELECT hash_hex FROM g_hashes WHERE guild_id = ?", (self.gid,))
        out = []
        for r in rows:
            try:
                out.append(int(r["hash_hex"], 16))
            except (TypeError, ValueError):
                continue
        return out
