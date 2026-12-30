"""top.gg integration: server count posting, vote webhook, vote check.

All features are optional. If TOPGG_TOKEN is empty, nothing runs.
If TOPGG_WEBHOOK_PORT is set (or PORT from Railway is present), a small aiohttp server
receives top.gg vote webhooks on POST /topgg/webhook and answers GET /healthz."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import aiohttp
from aiohttp import web

log = logging.getLogger("sweetie.topgg")
API = "https://top.gg/api"


@dataclass
class Vote:
    user_id: int
    is_weekend: bool
    raw: dict


class TopGG:
    def __init__(self, *, token: str, bot_id: int, webhook_auth: str = "",
                 webhook_port: int = 0, on_vote=None) -> None:
        self.token = token
        self.bot_id = int(bot_id or 0)
        self.webhook_auth = webhook_auth
        self.webhook_port = int(webhook_port or 0)
        self.on_vote = on_vote
        self._session: aiohttp.ClientSession | None = None
        self._runner: web.AppRunner | None = None
        self._rejected = False

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def start(self) -> None:
        if not self.enabled:
            return
        self._session = aiohttp.ClientSession()
        if self.webhook_port:
            app = web.Application()
            app.router.add_post("/topgg/webhook", self._handle_webhook)
            app.router.add_get("/healthz", self._healthz)
            self._runner = web.AppRunner(app)
            await self._runner.setup()
            site = web.TCPSite(self._runner, "0.0.0.0", self.webhook_port)
            await site.start()
            log.info("top.gg webhook listening on :%s", self.webhook_port)

    async def close(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
        if self._session:
            await self._session.close()
            self._session = None

    async def post_stats(self, server_count: int, shard_count: int | None = None) -> bool:
        if not (self.enabled and self.bot_id and self._session) or self._rejected:
            return False
        payload = {"server_count": int(server_count)}
        if shard_count:
            payload["shard_count"] = int(shard_count)
        headers = {"Authorization": self.token, "Content-Type": "application/json"}
        try:
            async with self._session.post(
                f"{API}/bots/{self.bot_id}/stats", json=payload,
                headers=headers, timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status == 200:
                    log.info("top.gg stats posted: %s servers", server_count)
                    return True
                if r.status in (401, 403, 404):
                    self._rejected = True
                    log.info("top.gg not ready (HTTP %s): stats posting paused until restart", r.status)
                    return False
                log.warning("top.gg stats failed: HTTP %s %s", r.status, (await r.text())[:200])
        except Exception as exc:
            log.warning("top.gg stats post failed: %s", exc)
        return False

    async def has_voted(self, user_id: int) -> bool:
        if not (self.enabled and self.bot_id and self._session):
            return False
        headers = {"Authorization": self.token}
        try:
            async with self._session.get(
                f"{API}/bots/{self.bot_id}/check",
                params={"userId": str(user_id)}, headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                if r.status != 200:
                    return False
                data = await r.json()
                return bool(int(data.get("voted", 0)))
        except Exception:
            return False

    async def _healthz(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def _handle_webhook(self, request: web.Request) -> web.Response:
        auth = request.headers.get("Authorization", "")
        if self.webhook_auth and auth != self.webhook_auth:
            return web.Response(status=401, text="unauthorized")
        try:
            payload = await request.json()
        except Exception:
            return web.Response(status=400, text="bad json")
        if payload.get("type") not in (None, "upvote"):
            return web.Response(status=200, text="ignored")
        try:
            vote = Vote(
                user_id=int(payload.get("user") or 0),
                is_weekend=bool(payload.get("isWeekend")),
                raw=payload,
            )
        except (TypeError, ValueError):
            return web.Response(status=400, text="bad payload")
        if vote.user_id and self.on_vote:
            try:
                await self.on_vote(vote)
            except Exception:
                log.exception("on_vote handler failed")
        return web.Response(status=200, text="ok")