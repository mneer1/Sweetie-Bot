"""Review statistics (global, per reviewer) and what the learning feature found."""
from __future__ import annotations

import discord
from discord.ext import commands

from ..i18n import t


def _pct(part: int, whole: int) -> str:
    return f"{part / whole * 100:.0f}%" if whole else "-"


class Stats(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def sv(self):
        return self.bot.sweetie

    def _t(self, key: str, /, **kw) -> str:
        return t(self.sv.lang, key, **kw)

    @commands.hybrid_command(name="stats", description="Review statistics (global or per member)")
    @commands.has_permissions(administrator=True)
    async def view_stats(self, ctx, member: discord.Member = None) -> None:
        try:
            if member is None:
                data = await self.sv.repo.get_stats()
                title = self._t("stats.title_global")
            else:
                data = await self.sv.repo.get_user_stats(member.id)
                title = self._t("stats.title_user", name=member.display_name)
            embed = discord.Embed(title=title, color=discord.Color.blue())
            embed.add_field(name=self._t("stats.total"), value=data["total"], inline=True)
            embed.add_field(name=self._t("stats.accepted"), value=f"{data['accepted']} ({_pct(data['accepted'], data['total'])})", inline=True)
            embed.add_field(name=self._t("stats.rejected"), value=f"{data['rejected']} ({_pct(data['rejected'], data['total'])})", inline=True)
            if member is None:
                lines = []
                for row in await self.sv.repo.top_users(5):
                    who = ctx.guild.get_member(row["user_id"]) if ctx.guild else None
                    name = who.display_name if who else f"<{row['user_id']}>"
                    lines.append(self._t("stats.top_line", name=name, accepted=row["accepted"], rejected=row["rejected"]))
                if lines:
                    embed.add_field(name=self._t("stats.top"), value="\n".join(lines), inline=False)
            await ctx.send(embed=embed)
        except Exception as exc:
            await ctx.send(self._t("stats.error", error=exc))

    @commands.hybrid_command(name="risky_tags", description="Tags most associated with rejection")
    @commands.has_permissions(administrator=True)
    async def risky_tags(self, ctx) -> None:
        if not self.sv.cfg.nb_enabled:
            await ctx.send(self._t("risky.disabled"))
            return
        nb = self.sv.nb
        rows = nb.top_risky(15)
        if not rows:
            await ctx.send(self._t("risky.not_enough", samples=nb.samples))
            return
        lines = [self._t("risky.line", tag=tag, rejected=r, accepted=a) for tag, _, a, r in rows]
        await ctx.send(self._t("risky.header") + "\n" + "\n".join(lines))


async def setup(bot) -> None:
    await bot.add_cog(Stats(bot))
