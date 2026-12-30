"""Review statistics (global, per reviewer) and what the learning feature found."""
from __future__ import annotations

import discord
from discord.ext import commands

from .base import GuildCog


def _pct(part: int, whole: int) -> str:
    return f"{part / whole * 100:.0f}%" if whole else "-"


class Stats(GuildCog):
    @commands.hybrid_command(name="stats", description="Review statistics (global or per member)")
    @commands.has_permissions(administrator=True)
    async def view_stats(self, ctx, member: discord.Member = None) -> None:
        g = await self.guild_ctx(ctx)
        try:
            if member is None:
                data = await g.repo.get_stats()
                title = g.t("stats.title_global")
            else:
                data = await g.repo.get_user_stats(member.id)
                title = g.t("stats.title_user", name=member.display_name)
            embed = discord.Embed(title=title, color=discord.Color.blue())
            embed.add_field(name=g.t("stats.total"), value=data["total"], inline=True)
            embed.add_field(name=g.t("stats.accepted"), value=f"{data['accepted']} ({_pct(data['accepted'], data['total'])})", inline=True)
            embed.add_field(name=g.t("stats.rejected"), value=f"{data['rejected']} ({_pct(data['rejected'], data['total'])})", inline=True)
            if member is None:
                lines = []
                for row in await g.repo.top_users(5):
                    who = ctx.guild.get_member(row["user_id"]) if ctx.guild else None
                    name = who.display_name if who else f"<{row['user_id']}>"
                    lines.append(g.t("stats.top_line", name=name, accepted=row["accepted"], rejected=row["rejected"]))
                if lines:
                    embed.add_field(name=g.t("stats.top"), value="\n".join(lines), inline=False)
            await ctx.send(embed=embed)
        except Exception as exc:
            await ctx.send(g.t("stats.error", error=exc))

    @commands.hybrid_command(name="risky_tags", description="Tags most associated with rejection")
    @commands.has_permissions(administrator=True)
    async def risky_tags(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        if not self.sv.cfg.nb_enabled:
            await ctx.send(g.t("risky.disabled"))
            return
        nb = g.nb
        rows = nb.top_risky(15)
        if not rows:
            await ctx.send(g.t("risky.not_enough", samples=nb.samples))
            return
        lines = [g.t("risky.line", tag=tag, rejected=r, accepted=a) for tag, _, a, r in rows]
        await ctx.send(g.t("risky.header") + "\n" + "\n".join(lines))


async def setup(bot) -> None:
    await bot.add_cog(Stats(bot))
