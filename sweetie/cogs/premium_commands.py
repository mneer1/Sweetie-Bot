"""Commands: /redeem, /premium, /backup, /restore."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..i18n import t


class PremiumCommands(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.hybrid_command(name="redeem", description="Redeem a premium license key")
    @app_commands.describe(key="The license key you received after payment")
    async def redeem(self, ctx: commands.Context, key: str) -> None:
        sv = self.bot.sweetie
        lang = sv.lang
        ok, msg = await sv.premium.redeem(ctx.guild.id, key, ctx.author.id)
        if ok:
            await ctx.send(t(lang, "premium.redeemed"))
        else:
            await ctx.send(t(lang, "premium.failed", reason=msg))

    @commands.hybrid_command(name="premium", description="Show premium status for this server")
    async def premium_info(self, ctx: commands.Context) -> None:
        sv = self.bot.sweetie
        active = await sv.premium.is_premium(ctx.guild.id)
        if active:
            await ctx.send(t(sv.lang, "premium.active"))
        else:
            link = sv.cfg.dodo_product_id
            await ctx.send(t(sv.lang, "premium.inactive", product=link))

    @commands.hybrid_command(name="backup", description="Create a backup and get a temporary link (admin)")
    @commands.has_guild_permissions(manage_guild=True)
    async def backup_now(self, ctx: commands.Context) -> None:
        sv = self.bot.sweetie
        if not sv.backup.enabled:
            await ctx.send(t(sv.lang, "backup.disabled"))
            return
        await ctx.defer(ephemeral=True)
        result = await sv.backup.dump_and_upload(reason="manual")
        if not result:
            await ctx.send(t(sv.lang, "backup.failed"), ephemeral=True)
            return
        fname, url = result
        minutes = sv.cfg.r2_presign_expiry // 60
        await ctx.send(
            t(sv.lang, "backup.link", file=fname, url=url, minutes=minutes),
            ephemeral=True,
        )

    @commands.hybrid_command(name="restore", description="Restore from a backup URL (admin)")
    @commands.has_guild_permissions(manage_guild=True)
    @app_commands.describe(url="Presigned R2 URL of the backup file")
    async def restore(self, ctx: commands.Context, url: str) -> None:
        sv = self.bot.sweetie
        if not sv.backup.enabled:
            await ctx.send(t(sv.lang, "backup.disabled"))
            return
        await ctx.defer(ephemeral=True)
        try:
            data = await sv.backup.download(url)
            report = await sv.backup.restore_from_bytes(data, wipe=True)
        except Exception as exc:
            await ctx.send(t(sv.lang, "restore.failed", error=str(exc)[:200]), ephemeral=True)
            return
        counts = ", ".join(f"{k}:{v}" for k, v in report.get("counts", {}).items())
        await ctx.send(t(sv.lang, "restore.ok", counts=counts), ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PremiumCommands(bot))