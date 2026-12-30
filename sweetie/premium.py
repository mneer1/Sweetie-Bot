"""Dodo Payments: license key validation and guild premium state.

Secrets never live in this file. Only the product ID (public) is a default.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import logging
import time
from typing import Any

log = logging.getLogger("sweetie.premium")


def key_hash(raw: str) -> str:
    return hashlib.sha256(raw.strip().upper().encode("utf-8")).hexdigest()


class Premium:
    def __init__(self, *, repo, cfg) -> None:
        self.repo = repo
        self.cfg = cfg
        self._client = None

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.dodo_api_key) and importlib.util.find_spec("dodopayments") is not None

    def _get_client(self):
        if self._client is None:
            from dodopayments import DodoPayments  # lazy import
            self._client = DodoPayments(
                bearer_token=self.cfg.dodo_api_key,
                environment=self.cfg.dodo_environment,
            )
        return self._client

    async def validate_with_dodo(self, raw_key: str) -> tuple[bool, str]:
        """Ask Dodo if the key is active and not expired. Returns (ok, detail)."""
        if not self.enabled:
            return False, "dodo_not_configured"
        try:
            client = self._get_client()
            resp = await asyncio.to_thread(client.licenses.validate, license_key=raw_key.strip())
            # SDK يعيد كائنًا فيه valid: bool
            valid = bool(getattr(resp, "valid", False))
            if valid:
                return True, "active"
            return False, "invalid_or_expired"
        except Exception as exc:
            log.warning("dodo validate failed: %s", exc)
            return False, "dodo_error"

    async def redeem(self, guild_id: int, raw_key: str, user_id: int | None = None) -> tuple[bool, str]:
        """Validate a key and bind it to a guild. Returns (ok, message_key)."""
        raw_key = (raw_key or "").strip()
        if not raw_key:
            return False, "empty_key"
        h = key_hash(raw_key)

        # لو سبق تخزينه كملغى/مستخدم
        existing = await self.repo.db.fetchone(
            "SELECT guild_id, redeemed_at FROM licenses WHERE key_hash = ?", (h,)
        )
        if existing and existing.get("guild_id"):
            return False, "already_used"

        ok, detail = await self.validate_with_dodo(raw_key)
        if not ok:
            return False, detail

        now = int(time.time())
        try:
            sql = self.repo.db.upsert(
                "licenses",
                ["key_hash", "guild_id", "plan", "expires_at", "created_at", "redeemed_at", "source"],
                "key_hash",
                "guild_id = VALUES(guild_id), redeemed_at = VALUES(redeemed_at)",
            )
            await self.repo.db.execute(
                sql,
                (h, int(guild_id), "premium", None, now, now, "dodo"),
            )
        except Exception as exc:
            log.exception("license save failed")
            return False, "save_failed"
        return True, "activated"

    async def is_premium(self, guild_id: int | None) -> bool:
        if not guild_id:
            return False
        row = await self.repo.db.fetchone(
            "SELECT expires_at FROM licenses WHERE guild_id = ?", (int(guild_id),)
        )
        if not row:
            return False
        exp = row.get("expires_at")
        return exp is None or int(exp) > int(time.time())

    async def revoke(self, guild_id: int) -> int:
        return await self.repo.db.execute(
            "DELETE FROM licenses WHERE guild_id = ?", (int(guild_id),)
        )