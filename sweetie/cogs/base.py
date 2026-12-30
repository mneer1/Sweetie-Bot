"""Shared base for command files: every command works on the server it was typed in."""
from __future__ import annotations

from discord.ext import commands


class GuildCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def sv(self):
        return self.bot.sweetie

    async def guild_ctx(self, ctx):
        return await self.sv.guilds.get(ctx.guild.id)
