"""Moderation / maintenance commands, language and reviewer roles."""
from __future__ import annotations

import time
from typing import Literal

import discord
from discord.ext import commands

from ..i18n import t
from ..permissions import MAX_REVIEWER_ROLES
from ..settings import SettingError, visible_keys
from .base import GuildCog


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    return " ".join(p for p in (f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m") if p)


class Admin(GuildCog):
    @commands.hybrid_command(name="clear", description="Delete 1-100 messages")
    @commands.has_permissions(manage_messages=True)
    async def clear(self, ctx, amount: int) -> None:
        g = await self.guild_ctx(ctx)
        if amount < 1 or amount > 100:
            await ctx.send(g.t("admin.clear.range"))
            return
        await ctx.defer(ephemeral=True)
        # with !clear the command message itself is also deleted; a slash command has no such message
        is_slash = getattr(ctx, "interaction", None) is not None
        try:
            deleted = await ctx.channel.purge(limit=amount if is_slash else amount + 1)
        except discord.Forbidden:
            await ctx.send(g.t("admin.clear.forbidden"))
            return
        removed = len(deleted) - (0 if is_slash else 1)
        await ctx.send(g.t("admin.clear.done", count=max(removed, 0)), delete_after=5)

    @commands.hybrid_command(name="ping", description="Check the bot's latency")
    async def ping(self, ctx) -> None:
        await ctx.send(f"ping: `{round(self.bot.latency * 1000)}ms`")

    @commands.hybrid_command(name="test", description="Check that the bot is running")
    async def test(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        await ctx.send(g.t("admin.test"))

    @commands.hybrid_command(name="test_fetch", description="Run a fetch cycle now")
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 60, commands.BucketType.guild)  # the API is shared by every server
    async def test_fetch(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        fetcher = self.bot.get_cog("Fetcher")
        if fetcher is None:
            await ctx.send(g.t("admin.fetch.missing"))
            return
        if not g.configured:
            await ctx.send(g.t("setup.required", prefix=self.sv.cfg.prefix))
            return
        if not self.sv.client.available:
            await ctx.send(g.t("admin.fetch.blocked", reason=self.sv.client.last_block_reason,
                               seconds=int(self.sv.client.retry_in)))
            return
        await ctx.defer()
        await ctx.send(g.t("admin.fetch.running"))
        stats = await fetcher.run_guild(g)
        if stats is None:
            await ctx.send(g.t("admin.fetch.incomplete"))
        else:
            await ctx.send(g.t("admin.fetch.done", summary=stats.summary(g.lang)))

    @commands.hybrid_command(name="check_db", description="Check the database")
    @commands.has_permissions(administrator=True)
    async def check_db(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        t0 = time.perf_counter()
        try:
            tags = await g.repo.get_tags()
            stats = await g.repo.get_stats()
        except Exception as exc:
            await ctx.send(g.t("admin.db.error", error=exc))
            return
        ms = (time.perf_counter() - t0) * 1000
        await ctx.send(g.t("admin.db.report", backend=self.sv.db.backend_name, ms=f"{ms:.0f}",
                               include=len(tags["include"]), exclude=len(tags["exclude"]),
                               accepted=stats["accepted"], rejected=stats["rejected"], total=stats["total"]))

    @commands.hybrid_command(name="status", description="Bot, API and last-cycle status")
    @commands.has_permissions(administrator=True)
    async def status(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        sv = self.sv
        client, pipe = sv.client, g.pipeline
        embed = discord.Embed(title=g.t("status.title"), color=discord.Color.blurple())
        state = g.t("status.api_ok") if client.available else g.t(
            "status.api_blocked", reason=client.last_block_reason, seconds=int(client.retry_in))
        embed.add_field(name="Derpibooru API", value=g.t("status.api_value", state=state, cursor=pipe.cursor_mode), inline=True)
        embed.add_field(name=g.t("status.uptime"),
                        value=g.t("status.uptime_value", uptime=_fmt_duration(time.time() - sv.started_at),
                                      ping=round(self.bot.latency * 1000)), inline=True)
        embed.add_field(name=g.t("status.db"), value=sv.db.backend_name, inline=True)
        embed.add_field(name=g.t("status.filters"), value=g.t("rules.lists_value", **g.rules_store.rules.counts()), inline=False)
        if sv.cfg.nb_enabled:
            nb = g.nb
            ready = g.t("status.learning_ready") if nb.ready(sv.cfg.nb_min_samples) else g.t("status.learning_training")
            value = g.t("status.learning_value", samples=nb.samples, acc=nb.n_acc, rej=nb.n_rej, state=ready, hashes=len(g.hashes))
        else:
            value = g.t("status.learning_off")
        embed.add_field(name=g.t("status.learning"), value=value, inline=False)
        channels = g.t("status.channels_value", review=f"<#{g.admin_channel_id}>",
                       publish=f"<#{g.publish_channel_id}>" if g.publish_channel_id else
                       ("webhook" if g.webhook_url else "-")) if g.configured else \
            g.t("setup.required", prefix=self.sv.cfg.prefix)
        embed.add_field(name=g.t("status.channels"), value=channels, inline=False)
        embed.add_field(name=g.t("status.pending"), value=str(await g.repo.pending_count()), inline=True)
        embed.add_field(name=g.t("status.reviewers"), value=str(len(g.reviewer_roles)), inline=True)
        if pipe.last_stats is not None:
            embed.add_field(name=g.t("status.last_cycle"), value=pipe.last_stats.summary(g.lang)[:1000], inline=False)
        if pipe.filter_totals:
            top = ", ".join(f"{k}:{v}" for k, v in pipe.filter_totals.most_common(6))
            embed.add_field(name=g.t("status.filter_reasons"), value=top, inline=False)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="settings", description="Show live settings")
    @commands.has_permissions(administrator=True)
    async def settings(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        lines = [f"`{k}` = **{g.settings.values[k]}** - {g.t(f'setting.help.{k}')}"
                 for k in visible_keys(self.sv.cfg)]
        await ctx.send(g.t("admin.settings.header") + "\n" + "\n".join(lines))

    @commands.hybrid_command(name="set", description="Change a setting: set <key> <value>")
    @commands.has_permissions(administrator=True)
    async def set_value(self, ctx, key: str, value: str) -> None:
        g = await self.guild_ctx(ctx)
        try:
            result = await g.settings.set(key.lower(), value)
        except SettingError as exc:
            await ctx.send("⚠️ " + g.t(exc.key, **exc.params))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("admin.set.done", key=key.lower(), value=result))

    @commands.hybrid_command(name="language", description="Set the bot language (en or ar)")
    @commands.has_permissions(administrator=True)
    async def language(self, ctx, language: Literal["en", "ar"]) -> None:
        g = await self.guild_ctx(ctx)
        value = await g.settings.set("language", language)
        await ctx.send(t(value, "language.set", language=value))

    # ------------------------------------------------------- reviewer roles
    async def _apply_roles(self, g, roles: set[int]) -> None:
        await g.repo.set_reviewer_roles(roles)
        g.reviewer_roles = set(roles)

    @commands.hybrid_command(name="reviewer_add", description="Allow a role to approve/reject posts")
    @commands.has_permissions(administrator=True)
    async def reviewer_add(self, ctx, role: discord.Role) -> None:
        g = await self.guild_ctx(ctx)
        roles = set(await g.repo.get_reviewer_roles())
        if role.id in roles:
            await ctx.send(g.t("reviewer.exists"))
            return
        if len(roles) >= MAX_REVIEWER_ROLES:
            await ctx.send(g.t("reviewer.limit", max=MAX_REVIEWER_ROLES))
            return
        roles.add(role.id)
        await self._apply_roles(g, roles)
        await ctx.send(g.t("reviewer.added", role=f"<@&{role.id}>"))

    @commands.hybrid_command(name="reviewer_remove", description="Remove a reviewer role")
    @commands.has_permissions(administrator=True)
    async def reviewer_remove(self, ctx, role: discord.Role) -> None:
        g = await self.guild_ctx(ctx)
        roles = set(await g.repo.get_reviewer_roles())
        if role.id not in roles:
            await ctx.send(g.t("reviewer.not_found"))
            return
        roles.discard(role.id)
        await self._apply_roles(g, roles)
        await ctx.send(g.t("reviewer.removed", role=f"<@&{role.id}>"))

    @commands.hybrid_command(name="reviewers", description="Show reviewer roles")
    @commands.has_permissions(administrator=True)
    async def reviewers(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        roles = sorted(g.reviewer_roles)
        if not roles:
            await ctx.send(g.t("reviewer.none"))
            return
        await ctx.send(g.t("reviewer.list", roles=" ".join(f"<@&{r}>" for r in roles)))


async def setup(bot) -> None:
    await bot.add_cog(Admin(bot))
