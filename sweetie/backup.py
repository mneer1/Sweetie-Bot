"""Continuous backup to Cloudflare R2 with short-lived presigned URLs.

The database is the source of truth (TiDB). R2 holds downloadable snapshots;
the bot only posts a temporary link, never the file itself.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import importlib.util
import io
import json
import logging
from datetime import datetime, timezone

log = logging.getLogger("sweetie.backup")

TABLES = ("tags", "stats", "stats_user", "state", "blocked_words",
          "blocked_uploaders", "nb_tags", "hashes", "reviews", "licenses",
          "guilds", "g_state", "g_tags", "g_words", "g_uploaders", "g_stats", "g_stats_user",
          "g_nb_tags", "g_hashes", "g_reviews")

COLUMNS = {
    "tags": ["tag_name", "tag_type"],
    "stats": ["id", "total", "accepted", "rejected"],
    "stats_user": ["user_id", "total", "accepted", "rejected"],
    "state": ["skey", "sval"],
    "blocked_words": ["word"],
    "blocked_uploaders": ["name"],
    "nb_tags": ["tag_name", "accepted", "rejected"],
    "hashes": ["hash_hex", "image_id", "ts"],
    "reviews": ["image_id", "message_id", "status", "uploader", "description",
                "image_url", "post_url", "download_url", "thumb_url", "tags",
                "score", "risk", "created_at"],
    "licenses": ["key_hash", "guild_id", "plan", "expires_at", "created_at",
                 "redeemed_at", "source"],
}

COLUMNS["guilds"] = ["guild_id", "admin_channel_id", "publish_channel_id", "webhook_url"]
COLUMNS["g_state"] = ["guild_id"] + COLUMNS["state"]
COLUMNS["g_tags"] = ["guild_id"] + COLUMNS["tags"]
COLUMNS["g_words"] = ["guild_id"] + COLUMNS["blocked_words"]
COLUMNS["g_uploaders"] = ["guild_id"] + COLUMNS["blocked_uploaders"]
COLUMNS["g_stats"] = ["guild_id", "total", "accepted", "rejected"]
COLUMNS["g_stats_user"] = ["guild_id"] + COLUMNS["stats_user"]
COLUMNS["g_nb_tags"] = ["guild_id"] + COLUMNS["nb_tags"]
COLUMNS["g_hashes"] = ["guild_id"] + COLUMNS["hashes"]
COLUMNS["g_reviews"] = ["guild_id"] + COLUMNS["reviews"]


class Backup:
    def __init__(self, *, db, cfg, notice_channel=None) -> None:
        self.db = db
        self.cfg = cfg
        self.notice_channel = notice_channel  # قناة إدارية اختيارية لإرسال الرابط
        self._client = None
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        if getattr(self, "_disabled", False) or importlib.util.find_spec("boto3") is None:
            return False
        return bool(
            self.cfg.r2_access_key_id
            and self.cfg.r2_secret_access_key
            and self.cfg.r2_endpoint_url
            and self.cfg.r2_bucket
        )

    def _r2(self):
        if self._client is None:
            import boto3
            from botocore.config import Config as BotoConfig
            self._client = boto3.client(
                "s3",
                endpoint_url=self.cfg.r2_endpoint_url,
                aws_access_key_id=self.cfg.r2_access_key_id,
                aws_secret_access_key=self.cfg.r2_secret_access_key,
                config=BotoConfig(signature_version="s3v4", region_name="auto"),
            )
        return self._client

    async def dump(self) -> bytes:
        data = {"version": 1, "ts": datetime.now(timezone.utc).isoformat(), "tables": {}}
        for tbl in TABLES:
            rows = await self.db.fetchall(f"SELECT * FROM {tbl}")
            data["tables"][tbl] = [
                {c: _jsonable(r.get(c)) for c in COLUMNS[tbl]} for r in rows
            ]
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
            gz.write(raw)
        return buf.getvalue()

    async def dump_and_upload(self, *, reason: str = "manual") -> tuple[str, str] | None:
        """Returns (filename, presigned_url). None if R2 is not configured."""
        if not self.enabled:
            log.warning("backup skipped: R2 not configured")
            return None
        async with self._lock:
            try:
                data = await self.dump()
                ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                fname = f"sweetie-backup-{ts}-{reason}.json.gz"
                client = self._r2()
                await asyncio.to_thread(
                    client.put_object,
                    Bucket=self.cfg.r2_bucket,
                    Key=fname,
                    Body=data,
                    ContentType="application/gzip",
                )
                url = await asyncio.to_thread(
                    client.generate_presigned_url,
                    "get_object",
                    Params={"Bucket": self.cfg.r2_bucket, "Key": fname},
                    ExpiresIn=self.cfg.r2_presign_expiry,
                )
                log.info("backup uploaded: %s (%d bytes)", fname, len(data))
                return fname, url
            except Exception as exc:
                if any(k in str(exc) for k in ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch",
                                               "Unauthorized", "NoSuchBucket", "Invalid endpoint")):
                    self._disabled = True
                    log.warning("R2 backup disabled until restart: %s", exc)
                else:
                    log.warning("backup failed (%s): %s", reason, exc)
                return None

    async def restore_from_bytes(self, data: bytes, *, wipe: bool = True) -> dict:
        payload = json.loads(gzip.decompress(data).decode("utf-8"))
        tables = payload.get("tables") or {}
        counts: dict[str, int] = {}
        statements = []
        for tbl in TABLES:
            if tbl not in tables:  # an older backup must not wipe tables it does not know about
                continue
            rows, cols = tables[tbl] or [], COLUMNS[tbl]
            if wipe:
                statements.append((f"DELETE FROM {tbl}", ()))
            sql = f"INSERT INTO {tbl} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
            statements += [(sql, tuple(row.get(c) for c in cols)) for row in rows]
            counts[tbl] = len(rows)
        await self.db.transaction(statements)  # all or nothing
        return {"ts": payload.get("ts"), "counts": counts}

    async def download(self, url: str) -> bytes:
        import aiohttp
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                resp.raise_for_status()
                return await resp.read()

    def start(self) -> None:
        if self._task is None and self.enabled:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.cfg.backup_interval_min * 60)
                await self.dump_and_upload(reason="interval")
        except asyncio.CancelledError:
            return

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        if self.enabled:
            await self.dump_and_upload(reason="shutdown")


def _jsonable(v):
    if isinstance(v, (bytes, bytearray)):
        return v.decode("utf-8", "replace")
    return v