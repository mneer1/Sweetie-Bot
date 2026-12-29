"""Domain queries on top of Database. Every statement is parameterised."""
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
    def __init__(self, db: Database) -> None:
        self.db = db

    async def ensure_rows(self) -> None:
        if await self.db.fetchone("SELECT id FROM stats WHERE id = 1") is None:
            await self.db.execute(self.db.insert_ignore("stats", ["id", "total", "accepted", "rejected"]), (1, 0, 0, 0))

    # ----------------------------------------------------------------- state
    async def state_get(self, key: str, default: str | None = None) -> str | None:
        row = await self.db.fetchone("SELECT sval FROM state WHERE skey = ?", (key,))
        if row and row["sval"] is not None:
            return row["sval"]
        return default

    async def state_set(self, key: str, value: Any) -> None:
        sql = self.db.upsert("state", ["skey", "sval"], "skey", "sval = ?")
        await self.db.execute(sql, (key, str(value), str(value)))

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
        rows = await self.db.fetchall("SELECT tag_name, tag_type FROM tags")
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
            statements.append(("DELETE FROM tags WHERE tag_name = ?", (name,)))
            statements.append(("INSERT INTO tags (tag_name, tag_type) VALUES (?, ?)", (name, kind)))
        await self.db.transaction(statements)

    async def delete_tag(self, name: str) -> int:
        return await self.db.execute("DELETE FROM tags WHERE tag_name = ?", (name,))

    # ------------------------------------------------------ words / uploaders
    async def list_words(self) -> list[str]:
        return [r["word"].lower() for r in await self.db.fetchall("SELECT word FROM blocked_words") if r["word"]]

    async def add_word(self, word: str) -> bool:
        return await self.db.execute(self.db.insert_ignore("blocked_words", ["word"]), (word,)) == 1

    async def remove_word(self, word: str) -> bool:
        return await self.db.execute("DELETE FROM blocked_words WHERE word = ?", (word,)) > 0

    async def list_uploaders(self) -> list[str]:
        return [r["name"].lower() for r in await self.db.fetchall("SELECT name FROM blocked_uploaders") if r["name"]]

    async def add_uploader(self, name: str) -> bool:
        return await self.db.execute(self.db.insert_ignore("blocked_uploaders", ["name"]), (name,)) == 1

    async def remove_uploader(self, name: str) -> bool:
        return await self.db.execute("DELETE FROM blocked_uploaders WHERE name = ?", (name,)) > 0

    # ----------------------------------------------------------------- stats
    async def get_stats(self) -> dict[str, int]:
        return _counts(await self.db.fetchone("SELECT total, accepted, rejected FROM stats WHERE id = 1"))

    async def get_user_stats(self, user_id: int) -> dict[str, int]:
        return _counts(
            await self.db.fetchone("SELECT total, accepted, rejected FROM stats_user WHERE user_id = ?", (user_id,))
        )

    async def top_users(self, limit: int = 5) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT user_id, total, accepted, rejected FROM stats_user ORDER BY total DESC LIMIT ?", (int(limit),)
        )
        return [{"user_id": int(r["user_id"]), **_counts(r)} for r in rows]

    async def record_decision(self, user_id: int, accepted: bool) -> None:
        field = "accepted" if accepted else "rejected"  # whitelisted literal, never user input
        a, r = (1, 0) if accepted else (0, 1)
        upsert = self.db.upsert(
            "stats_user",
            ["user_id", "total", "accepted", "rejected"],
            "user_id",
            f"total = COALESCE(total, 0) + 1, {field} = COALESCE({field}, 0) + 1",
        )
        await self.db.transaction(
            [
                (f"UPDATE stats SET total = COALESCE(total, 0) + 1, {field} = COALESCE({field}, 0) + 1 WHERE id = 1", ()),
                (upsert, (int(user_id), 1, a, r)),
            ]
        )

    # --------------------------------------------------------------- reviews
    async def create_review(self, *, image_id: int, uploader: str, description: str, image_url: str, post_url: str,
                            download_url: str, thumb_url: str, tags: list[str], score: int, risk: float) -> bool:
        sql = self.db.insert_ignore(
            "reviews",
            ["image_id", "status", "uploader", "description", "image_url", "post_url", "download_url",
             "thumb_url", "tags", "score", "risk", "created_at"],
        )
        n = await self.db.execute(
            sql,
            (int(image_id), "queued", uploader[:255], description, image_url, post_url, download_url or "",
             thumb_url or "", json.dumps(tags, ensure_ascii=False), int(score), float(risk), int(time.time())),
        )
        return n == 1

    async def attach_message(self, image_id: int, message_id: int) -> None:
        await self.db.execute(
            "UPDATE reviews SET message_id = ?, status = 'pending' WHERE image_id = ?", (int(message_id), int(image_id))
        )

    async def drop_review(self, image_id: int) -> None:
        await self.db.execute("DELETE FROM reviews WHERE image_id = ?", (int(image_id),))

    async def review_exists(self, image_id: int) -> bool:
        return await self.db.fetchone("SELECT 1 AS x FROM reviews WHERE image_id = ?", (int(image_id),)) is not None

    async def get_review(self, message_id: int) -> dict | None:
        return await self.db.fetchone("SELECT * FROM reviews WHERE message_id = ?", (int(message_id),))

    async def claim_review(self, message_id: int) -> bool:
        n = await self.db.execute(
            "UPDATE reviews SET status = 'processing' WHERE message_id = ? AND status = 'pending'", (int(message_id),)
        )
        return n == 1

    async def release_review(self, message_id: int) -> None:
        await self.db.execute(
            "UPDATE reviews SET status = 'pending' WHERE message_id = ? AND status = 'processing'", (int(message_id),)
        )

    async def finish_review(self, message_id: int, status: str) -> None:
        await self.db.execute("UPDATE reviews SET status = ? WHERE message_id = ?", (status, int(message_id)))

    async def pending_count(self) -> int:
        row = await self.db.fetchone("SELECT COUNT(*) AS n FROM reviews WHERE status = 'pending'")
        return int(row["n"]) if row else 0

    async def recover_after_crash(self) -> tuple[int, int]:
        """Rows stuck in 'processing' go back to 'pending'; 'queued' rows (message never sent) are dropped
        and the fetch cursor is rewound so those images are fetched again."""
        back = await self.db.execute("UPDATE reviews SET status = 'pending' WHERE status = 'processing'")
        rows = await self.db.fetchall("SELECT image_id FROM reviews WHERE status = 'queued'")
        if rows:
            lowest = min(int(r["image_id"]) for r in rows)
            await self.db.execute("DELETE FROM reviews WHERE status = 'queued'")
            cursor = int(await self.state_get("last_id", "0") or 0)
            if cursor >= lowest:
                await self.state_set("last_id", lowest - 1)
        return max(back, 0), len(rows)

    async def prune(self, days: int = 60) -> int:
        cutoff = int(time.time()) - days * 86400
        return await self.db.execute(
            "DELETE FROM reviews WHERE status NOT IN ('pending', 'queued', 'processing') AND created_at < ?", (cutoff,)
        )

    # ---------------------------------------------------------- naive bayes
    async def nb_load(self) -> tuple[dict[str, tuple[int, int]], int, int]:
        rows = await self.db.fetchall("SELECT tag_name, accepted, rejected FROM nb_tags")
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
            "nb_tags",
            ["tag_name", "accepted", "rejected"],
            "tag_name",
            "accepted = COALESCE(accepted, 0) + ?, rejected = COALESCE(rejected, 0) + ?",
        )
        names = list(dict.fromkeys(tags))[:80] + [NB_TOTAL]
        await self.db.transaction([(sql, (t, a, r, a, r)) for t in names])

    # ---------------------------------------------------------------- hashes
    async def hash_add(self, hex_value: str, image_id: int) -> None:
        await self.db.execute(
            self.db.insert_ignore("hashes", ["hash_hex", "image_id", "ts"]), (hex_value, int(image_id), int(time.time()))
        )

    async def hash_all(self) -> list[int]:
        rows = await self.db.fetchall("SELECT hash_hex FROM hashes")
        out = []
        for r in rows:
            try:
                out.append(int(r["hash_hex"], 16))
            except (TypeError, ValueError):
                continue
        return out
