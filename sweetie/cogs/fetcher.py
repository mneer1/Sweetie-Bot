"""Background loop: one pass over all configured servers every few minutes."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from ..derpibooru import ApiBlocked, ApiError, download_url, pick_image_url, post_url, thumb_url
from ..pipeline import Candidate, CycleStats
from ..review import ReviewView, build_review_embed
from .base import GuildCog

log = logging.getLogger("sweetie.fetcher")


class CycleCache:
    """Servers that need the same page during one pass share one API request."""

    def __init__(self, client) -> None:
        self.client = client
        self._memo: dict = {}

    @property
    def available(self) -> bool:
        return self.client.available

    @property
    def retry_in(self) -> float:
        return self.client.retry_in

    async def search(self, q: str, **kw) -> dict:
        key = (q, tuple(sorted(kw.items())))
        if key not in self._memo:
            self._memo[key] = await self.client.search(q, **kw)
        return self._memo[key]


class Fetcher(GuildCog):
    def __init__(self, bot) -> None:
        super().__init__(bot)
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._runner(), name="sweetie-fetch")

    async def cog_unload(self) -> None:
        if self._task:
            self._task.cancel()

    async def _runner(self) -> None:
        interval = self.sv.cfg.fetch_interval_min * 60
        while True:
            try:
                await self.run_all()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("fetch pass crashed (loop continues)")
            await asyncio.sleep(interval)

    # ----------------------------------------------------------------- cycles
    async def run_all(self) -> dict[int, CycleStats]:
        cache = CycleCache(self.sv.client)
        results: dict[int, CycleStats] = {}
        for guild_id in await self.sv.repo.configured_guilds():
            if self.bot.get_guild(guild_id) is None:  # the bot was removed from that server
                continue
            try:  # one broken server must not stop the others
                stats = await self.run_guild(await self.sv.guilds.get(guild_id), cache)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("fetch failed for server %s", guild_id)
                continue
            if stats is not None:
                results[guild_id] = stats
        return results

    async def admin_channel(self, g):
        if not g.admin_channel_id:
            return None
        channel = self.bot.get_channel(g.admin_channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(g.admin_channel_id)
            except Exception as exc:
                log.warning("server %s: review channel unreachable: %s", g.guild_id, exc)
                return None
        return channel if channel.guild.id == g.guild_id else None

    async def run_guild(self, g, client=None) -> CycleStats | None:
        async with g.lock:
            channel = await self.admin_channel(g)
            if channel is None:
                return None

            async def deliver(cand: Candidate) -> bool:
                return await self._deliver(g, channel, cand)

            try:
                stats = await g.pipeline.run_cycle(deliver, client=client or self.sv.client)
            except ApiBlocked as exc:
                log.warning("Derpibooru blocked us: %s (retry in %ds)", exc.reason, exc.retry_in)
                await self._announce(g, channel, blocked=True, reason=exc.reason, retry_in=exc.retry_in)
                return None
            except ApiError as exc:
                log.warning("server %s: Derpibooru API error: %s", g.guild_id, exc)
                return None
            log.info("server %s: %s", g.guild_id, stats.summary("en"))
            api = self.sv.client
            await self._announce(g, channel, blocked=not api.available, reason=api.last_block_reason,
                                 retry_in=api.retry_in)
            return stats

    async def _announce(self, g, channel, *, blocked: bool, reason: str, retry_in: float) -> None:
        try:
            if blocked and not g.announced_block:
                g.announced_block = True
                await channel.send(g.t("fetch.blocked_notice", reason=reason, minutes=int(retry_in // 60) + 1))
            elif not blocked and g.announced_block:
                g.announced_block = False
                await channel.send(g.t("fetch.resumed"))
        except discord.HTTPException:
            pass

    async def _deliver(self, g, channel, cand: Candidate) -> bool:
        cfg = self.sv.cfg
        img = cand.img
        image_id = int(img["id"])
        created = await g.repo.create_review(
            image_id=image_id,
            uploader=img.get("uploader") or g.t("anon"),
            description=(img.get("description") or g.t("review.no_desc"))[:1000],
            image_url=pick_image_url(img),
            post_url=post_url(image_id),
            download_url=download_url(img),
            thumb_url=thumb_url(img),
            tags=cand.tags if cfg.nb_enabled else [],  # tags are only kept for the learning feature
            score=int(img.get("score") or 0),
            risk=cand.risk,
        )
        if not created:
            return True
        try:
            embed = build_review_embed(img, cand.risk, g.nb, cfg, g.lang)
            view = ReviewView(lang=g.lang, post_link=post_url(image_id), download_link=download_url(img))
            message = await channel.send(embed=embed, view=view)
        except discord.HTTPException as exc:
            log.warning("server %s: could not send review %s: %s", g.guild_id, image_id, exc)
            await g.repo.drop_review(image_id)
            return False
        await g.repo.attach_message(image_id, message.id)
        return True


async def setup(bot) -> None:
    await bot.add_cog(Fetcher(bot))
