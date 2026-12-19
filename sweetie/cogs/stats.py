"""Review statistics (global, per admin) and what the Naive Bayes model learned."""
from __future__ import annotations

import discord
from discord.ext import commands


def _pct(part: int, whole: int) -> str:
    return f"{part / whole * 100:.0f}%" if whole else "-"


class Stats(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def sv(self):
        return self.bot.sweetie

    @commands.command(name="stats")
    @commands.has_permissions(administrator=True)
    async def view_stats(self, ctx, member: discord.Member = None) -> None:
        try:
            if member is None:
                data = await self.sv.repo.get_stats()
                title = "📊 الإحصائيات العامة للبوت"
            else:
                data = await self.sv.repo.get_user_stats(member.id)
                title = f"📊 إحصائيات {member.display_name}"
            embed = discord.Embed(title=title, color=discord.Color.blue())
            embed.add_field(name="إجمالي", value=data["total"], inline=True)
            embed.add_field(name="✅ مقبول", value=f"{data['accepted']} ({_pct(data['accepted'], data['total'])})", inline=True)
            embed.add_field(name="❌ مرفوض", value=f"{data['rejected']} ({_pct(data['rejected'], data['total'])})", inline=True)
            if member is None:
                top = await self.sv.repo.top_users(5)
                lines = []
                for row in top:
                    who = ctx.guild.get_member(row["user_id"]) if ctx.guild else None
                    name = who.display_name if who else f"<{row['user_id']}>"
                    lines.append(f"**{name}**: ✅ {row['accepted']} | ❌ {row['rejected']}")
                if lines:
                    embed.add_field(name="👥 أداء الإدارة", value="\n".join(lines), inline=False)
            await ctx.send(embed=embed)
        except Exception as exc:
            await ctx.send(f"حدث خطأ أثناء جلب الإحصائيات: {exc}")

    @commands.command(name="risky_tags")
    @commands.has_permissions(administrator=True)
    async def risky_tags(self, ctx) -> None:
        nb = self.sv.nb
        rows = nb.top_risky(15)
        if not rows:
            await ctx.send(f"🧠 لم يتعلّم البوت ما يكفي بعد ({nb.samples} قرار). كل قبول/رفض يعلّمه.")
            return
        lines = [f"`{tag}` - مرفوض {r} / مقبول {a}" for tag, _, a, r in rows]
        await ctx.send("🧠 **أكثر التاغات ارتباطاً بالرفض** (فكّر بحظرها):\n" + "\n".join(lines))


async def setup(bot) -> None:
    await bot.add_cog(Stats(bot))
