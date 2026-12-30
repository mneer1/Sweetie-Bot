"""!legendary - a random highly-upvoted post, passed through the SAME filters as the review queue."""
from __future__ import annotations

import math
import random
import time
from collections import OrderedDict, deque

import discord
from discord.ext import commands

from ..derpibooru import (ApiBlocked, ApiError, build_server_query, download_url, pick_image_url, post_url)
from .base import GuildCog

PAGE_TTL = 600  # seconds a fetched result page stays cached
PAGE_CACHE_MAX = 24


class Legendary(GuildCog):
    def __init__(self, bot) -> None:
        super().__init__(bot)
        self._pages: OrderedDict[tuple[str, int], tuple[float, dict]] = OrderedDict()
        self._recent: dict[int, deque[int]] = {}

    async def _page(self, query: str, page: int) -> dict:
        key = (query, page)
        now = time.monotonic()
        hit = self._pages.get(key)
        if hit and now - hit[0] < PAGE_TTL:
            self._pages.move_to_end(key)
            return hit[1]
        data = await self.sv.client.search(query, page=page, per_page=50, sf="upvotes", sd="desc")
        self._pages[key] = (now, data)
        while len(self._pages) > PAGE_CACHE_MAX:
            self._pages.popitem(last=False)
        return data

    @commands.hybrid_command(name="legendary", description="A random highly-upvoted image")
    @commands.cooldown(1, 8, commands.BucketType.user)
    async def legendary_post(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        sv = self.sv
        rules = g.rules_store.rules
        recent = self._recent.setdefault(ctx.guild.id, deque(maxlen=200))
        query = build_server_query(rules, budget=sv.cfg.query_budget, priority=g.nb.rejected_counts())
        async with ctx.typing():
            try:
                first = await self._page(query, 1)
                total = int(first.get("total") or 0)
                if total == 0 or not first.get("images"):
                    await ctx.send(g.t("legendary.none"))
                    return
                pages = max(1, math.ceil(min(total, sv.cfg.legendary_max_rank) / 50))
                img = None
                for _ in range(4):
                    page = random.randint(1, pages)
                    data = first if page == 1 else await self._page(query, page)
                    pool = [i for i in data.get("images", []) if i.get("id") not in recent and rules.check(i).ok]
                    if pool:
                        img = random.choice(pool)
                        break
            except ApiBlocked as exc:
                await ctx.send(g.t("legendary.blocked", minutes=int(exc.retry_in // 60) + 1))
                return
            except ApiError as exc:
                await ctx.send(g.t("legendary.error", error=exc))
                return

        if img is None:
            await ctx.send(g.t("legendary.notfound"))
            return
        recent.append(img["id"])

        image_url = pick_image_url(img)
        uploader = img.get("uploader") or g.t("anon")
        embed = discord.Embed(
            title=g.t("legendary.title", uploader=uploader),
            url=post_url(img["id"]),
            description=g.t("legendary.desc", upvotes=img.get("upvotes", 0), score=img.get("score", 0)),
            color=discord.Color.gold(),
        )
        if image_url:
            embed.set_image(url=image_url)
        view = discord.ui.View()
        link = download_url(img)
        if link and len(link) <= 512:
            view.add_item(discord.ui.Button(label=g.t("legendary.download"), style=discord.ButtonStyle.link, url=link))
        await ctx.send(embed=embed, view=view)


async def setup(bot) -> None:
    await bot.add_cog(Legendary(bot))
