"""Background loop that runs a pipeline cycle every few minutes."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from ..derpibooru import ApiBlocked, ApiError, download_url, pick_image_url, post_url, thumb_url
from ..i18n import t
from ..pipeline import Candidate, CycleStats
from ..review import ReviewView, build_review_embed

log = logging.getLogger("sweetie.fetcher")


class Fetcher(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._announced_block = False

    @property
    def sv(self):
        return self.bot.sweetie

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
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("fetch cycle crashed (loop continues)")
            await asyncio.sleep(interval)

    # ----------------------------------------------------------------- cycle
    async def run_once(self) -> CycleStats | None:
        async with self._lock:
            sv = self.sv
            if not (sv.admin_channel_ok and sv.webhook_ok):
                log.warning("fetch skipped: admin channel / webhook not ready")
                return None
            try:
                stats = await sv.pipeline.run_cycle(self._deliver)
            except ApiBlocked as exc:
                log.warning("Derpibooru blocked us: %s (retry in %ds)", exc.reason, exc.retry_in)
                await self._announce(blocked=True, reason=exc.reason, retry_in=exc.retry_in)
                return None
            except ApiError as exc:
                log.warning("Derpibooru API error: %s", exc)
                return None
            log.info("cycle: %s", stats.summary("en"))
            await self._announce(blocked=not sv.client.available, reason=sv.client.last_block_reason,
                                 retry_in=sv.client.retry_in)
            return stats

    async def _announce(self, *, blocked: bool, reason: str, retry_in: float) -> None:
        channel = self.sv.admin_channel
        if channel is None:
            return
        try:
            if blocked and not self._announced_block:
                self._announced_block = True
                await channel.send(t(self.sv.lang, "fetch.blocked_notice", reason=reason,
                                     minutes=int(retry_in // 60) + 1))
            elif not blocked and self._announced_block:
                self._announced_block = False
                await channel.send(t(self.sv.lang, "fetch.resumed"))
        except discord.HTTPException:
            pass

    async def _deliver(self, cand: Candidate) -> bool:
        sv = self.sv
        img = cand.img
        image_id = int(img["id"])
        created = await sv.repo.create_review(
            image_id=image_id,
            uploader=img.get("uploader") or t(sv.lang, "anon"),
            description=(img.get("description") or t(sv.lang, "review.no_desc"))[:1000],
            image_url=pick_image_url(img),
            post_url=post_url(image_id),
            download_url=download_url(img),
            thumb_url=thumb_url(img),
            tags=cand.tags if sv.cfg.nb_enabled else [],  # tags are only kept for the learning feature
            score=int(img.get("score") or 0),
            risk=cand.risk,
        )
        if not created:
            return True
        try:
            embed = build_review_embed(img, cand.risk, sv.nb, sv.cfg, sv.lang)
            view = ReviewView(lang=sv.lang, post_link=post_url(image_id), download_link=download_url(img))
            message = await sv.admin_channel.send(embed=embed, view=view)
        except discord.HTTPException as exc:
            log.warning("could not send review %s: %s", image_id, exc)
            await sv.repo.drop_review(image_id)
            return False
        await sv.repo.attach_message(image_id, message.id)
        return True


async def setup(bot) -> None:
    await bot.add_cog(Fetcher(bot))
