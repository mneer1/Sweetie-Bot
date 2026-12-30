"""Commands: /redeem, /premium (per server) and the bot owner's !backup, !restore, !sync."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from ..i18n import t
from .base import GuildCog


class PremiumCommands(GuildCog):
    @commands.hybrid_command(name="redeem", description="Redeem a premium license key")
    @commands.has_permissions(administrator=True)
    @app_commands.describe(key="The license key you received after payment")
    async def redeem(self, ctx: commands.Context, key: str) -> None:
        g = await self.guild_ctx(ctx)
        ok, msg = await self.sv.premium.redeem(ctx.guild.id, key, ctx.author.id)
        await ctx.send(g.t("premium.redeemed") if ok else g.t("premium.failed", reason=msg), ephemeral=True)

    @commands.hybrid_command(name="premium", description="Show premium status for this server")
    async def premium_info(self, ctx: commands.Context) -> None:
        g = await self.guild_ctx(ctx)
        if await self.sv.premium.is_premium(ctx.guild.id):
            await ctx.send(g.t("premium.active"))
        else:
            await ctx.send(g.t("premium.inactive", product=self.sv.cfg.dodo_product_id))

    # ------------------------------------------------------------ bot owner only
    # A backup holds EVERY server's data, so no server admin may create or restore one.
    # Prefix-only (hidden from the / menu), usable in a DM, and the link is only ever sent by DM.

    async def _lang(self, ctx) -> str:
        return (await self.guild_ctx(ctx)).lang if ctx.guild else self.sv.cfg.default_language

    @commands.command(name="backup", extras={"dm_ok": True})
    @commands.is_owner()
    async def backup_now(self, ctx: commands.Context) -> None:
        sv, lang = self.sv, await self._lang(ctx)
        if not sv.backup.enabled:
            await ctx.send(t(lang, "backup.disabled"))
            return
        result = await sv.backup.dump_and_upload(reason="manual")
        if not result:
            await ctx.send(t(lang, "backup.failed"))
            return
        fname, url = result
        try:
            await ctx.author.send(t(lang, "backup.link", file=fname, url=url,
                                    minutes=sv.cfg.r2_presign_expiry // 60))
        except discord.HTTPException:
            await ctx.send(t(lang, "backup.dm_closed"))
            return
        if ctx.guild:
            await ctx.send(t(lang, "backup.sent_dm"))

    @commands.command(name="restore", extras={"dm_ok": True})
    @commands.is_owner()
    async def restore(self, ctx: commands.Context, url: str) -> None:
        sv, lang = self.sv, await self._lang(ctx)
        if ctx.guild:  # the link gives access to the whole database: never keep it in a channel
            try:
                await ctx.message.delete()
            except discord.HTTPException:
                pass
            await ctx.send(t(lang, "restore.dm_only"))
            return
        if not sv.backup.enabled:
            await ctx.send(t(lang, "backup.disabled"))
            return
        try:
            data = await sv.backup.download(url.strip("<>"))
            report = await sv.backup.restore_from_bytes(data, wipe=True)
        except Exception as exc:
            await ctx.send(t(lang, "restore.failed", error=str(exc)[:200]))
            return
        sv.guilds.clear()  # reload every server from the restored data
        counts = ", ".join(f"{k}:{v}" for k, v in report.get("counts", {}).items())
        await ctx.send(t(lang, "restore.ok", counts=counts))

    @commands.command(name="sync")
    @commands.is_owner()
    async def sync(self, ctx: commands.Context) -> None:
        lang = await self._lang(ctx)
        try:
            synced = await self.bot.sync_slash(force=True)
        except Exception as exc:
            await ctx.send(t(lang, "admin.sync.failed", error=exc))
            return
        await ctx.send(t(lang, "admin.sync.done", count=synced))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PremiumCommands(bot))
