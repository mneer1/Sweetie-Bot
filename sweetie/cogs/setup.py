"""/setup - a server admin chooses where posts are reviewed and where they are published."""
from __future__ import annotations

import discord
from discord.ext import commands

from .base import GuildCog

NEEDED = ("view_channel", "send_messages", "embed_links")


class Setup(GuildCog):
    @commands.hybrid_command(name="setup", description="Choose the review and publish channels for this server")
    @commands.has_permissions(administrator=True)
    async def setup_server(self, ctx, review_channel: discord.TextChannel,
                           publish_channel: discord.TextChannel) -> None:
        g = await self.guild_ctx(ctx)
        if review_channel.guild.id != ctx.guild.id or publish_channel.guild.id != ctx.guild.id:
            await ctx.send(g.t("setup.other_server"))
            return
        if review_channel.id == publish_channel.id:
            await ctx.send(g.t("setup.same_channel"))  # unapproved posts must not be public
            return
        for channel in (review_channel, publish_channel):
            perms = channel.permissions_for(ctx.guild.me)
            missing = [n for n in NEEDED if not getattr(perms, n)]
            if missing:
                await ctx.send(g.t("setup.missing_perms", channel=f"<#{channel.id}>", perms=", ".join(missing)))
                return
        await self.sv.guilds.configure(ctx.guild.id, review_channel.id, publish_channel.id)
        await ctx.send(g.t("setup.done", review=f"<#{review_channel.id}>", publish=f"<#{publish_channel.id}>"))


async def setup(bot) -> None:
    await bot.add_cog(Setup(bot))
