"""Everything that belongs to ONE server: settings, rules, cursor, reviewers, channels.

Commands, buttons and the fetch loop all go through `sv.guilds.get(guild_id)`, so a server
can only ever read or change its own data."""
from __future__ import annotations

import asyncio

from .bayes import NaiveBayes
from .filters import RulesStore
from .i18n import t
from .imagehash import HashIndex
from .pipeline import Pipeline
from .settings import RuntimeSettings


class GuildContext:
    def __init__(self, guild_id: int, *, cfg, repo, client, fetch_bytes, cursor_mode: str) -> None:
        self.guild_id = int(guild_id)
        self.repo = repo.for_guild(guild_id)
        self.settings = RuntimeSettings(cfg, self.repo)
        self.rules_store = RulesStore(self.repo, self.settings)
        self.nb = NaiveBayes()
        self.hashes = HashIndex()
        self.pipeline = Pipeline(cfg=cfg, repo=self.repo, client=client, rules_store=self.rules_store,
                                 settings=self.settings, nb=self.nb, hashes=self.hashes, fetch_bytes=fetch_bytes)
        self.pipeline.cursor_mode = cursor_mode
        self.reviewer_roles: set[int] = set()
        self.admin_channel_id: int | None = None
        self.publish_channel_id: int | None = None
        self.webhook_url: str = ""  # only the server migrated from the single-server version has one
        self.lock = asyncio.Lock()  # one fetch cycle at a time per server
        self.announced_block = False

    @property
    def lang(self) -> str:
        return self.settings.language

    def t(self, key: str, /, **kw) -> str:
        return t(self.lang, key, **kw)

    @property
    def configured(self) -> bool:
        return bool(self.admin_channel_id)

    @property
    def has_destination(self) -> bool:
        return bool(self.publish_channel_id or self.webhook_url)


class GuildManager:
    def __init__(self, *, cfg, repo, client, fetch_bytes=None, cursor_mode: str = "client") -> None:
        self.cfg = cfg
        self.repo = repo
        self.client = client
        self.fetch_bytes = fetch_bytes
        self.cursor_mode = cursor_mode
        self._cache: dict[int, GuildContext] = {}
        self._lock = asyncio.Lock()

    async def get(self, guild_id: int) -> GuildContext:
        guild_id = int(guild_id)
        ctx = self._cache.get(guild_id)
        if ctx is not None:
            return ctx
        async with self._lock:  # two callers must not build two copies of the same server
            ctx = self._cache.get(guild_id)
            if ctx is None:
                ctx = self._cache[guild_id] = await self._load(guild_id)
        return ctx

    async def _load(self, guild_id: int) -> GuildContext:
        g = GuildContext(guild_id, cfg=self.cfg, repo=self.repo, client=self.client,
                         fetch_bytes=self.fetch_bytes, cursor_mode=self.cursor_mode)
        await g.settings.load()
        await g.rules_store.reload()
        g.reviewer_roles = set(await g.repo.get_reviewer_roles())
        if self.cfg.nb_enabled:
            g.nb.load(*await g.repo.nb_load())
        if self.cfg.hash_enabled:
            g.hashes.load(await g.repo.hash_all())
        row = await self.repo.get_guild(guild_id)
        if row:
            g.admin_channel_id = row.get("admin_channel_id")
            g.publish_channel_id = row.get("publish_channel_id")
            g.webhook_url = row.get("webhook_url") or ""
        return g

    async def configure(self, guild_id: int, admin_channel_id: int, publish_channel_id: int) -> GuildContext:
        g = await self.get(guild_id)
        await self.repo.save_guild(guild_id, admin_channel_id, publish_channel_id)
        g.admin_channel_id, g.publish_channel_id, g.webhook_url = admin_channel_id, publish_channel_id, ""
        return g

    def drop(self, guild_id: int) -> None:
        self._cache.pop(int(guild_id), None)

    def clear(self) -> None:
        self._cache.clear()
