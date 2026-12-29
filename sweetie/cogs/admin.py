"""Moderation / maintenance commands, language and reviewer roles."""
from __future__ import annotations

import time
from typing import Literal

import discord
from discord.ext import commands

from ..i18n import t
from ..permissions import MAX_REVIEWER_ROLES
from ..settings import SettingError, visible_keys


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    return " ".join(p for p in (f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m") if p)


class Admin(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def sv(self):
        return self.bot.sweetie

    def _t(self, key: str, /, **kw) -> str:
        return t(self.sv.lang, key, **kw)

    @commands.hybrid_command(name="clear", description="Delete 1-100 messages")
    @commands.has_permissions(manage_messages=True)
    async def clear(self, ctx, amount: int) -> None:
        if amount < 1 or amount > 100:
            await ctx.send(self._t("admin.clear.range"))
            return
        await ctx.defer(ephemeral=True)
        # with !clear the command message itself is also deleted; a slash command has no such message
        is_slash = getattr(ctx, "interaction", None) is not None
        try:
            deleted = await ctx.channel.purge(limit=amount if is_slash else amount + 1)
        except discord.Forbidden:
            await ctx.send(self._t("admin.clear.forbidden"))
            return
        removed = len(deleted) - (0 if is_slash else 1)
        await ctx.send(self._t("admin.clear.done", count=max(removed, 0)), delete_after=5)

    @commands.hybrid_command(name="ping", description="Check the bot's latency")
    async def ping(self, ctx) -> None:
        await ctx.send(f"ping: `{round(self.bot.latency * 1000)}ms`")

    @commands.hybrid_command(name="test", description="Check that the bot is running")
    async def test(self, ctx) -> None:
        await ctx.send(self._t("admin.test"))

    @commands.hybrid_command(name="test_fetch", description="Run a fetch cycle now")
    @commands.has_permissions(administrator=True)
    async def test_fetch(self, ctx) -> None:
        fetcher = self.bot.get_cog("Fetcher")
        if fetcher is None:
            await ctx.send(self._t("admin.fetch.missing"))
            return
        if not self.sv.client.available:
            await ctx.send(self._t("admin.fetch.blocked", reason=self.sv.client.last_block_reason,
                                   seconds=int(self.sv.client.retry_in)))
            return
        await ctx.defer()
        await ctx.send(self._t("admin.fetch.running"))
        stats = await fetcher.run_once()
        if stats is None:
            await ctx.send(self._t("admin.fetch.incomplete"))
        else:
            await ctx.send(self._t("admin.fetch.done", summary=stats.summary(self.sv.lang)))

    @commands.hybrid_command(name="check_db", description="Check the database")
    @commands.has_permissions(administrator=True)
    async def check_db(self, ctx) -> None:
        t0 = time.perf_counter()
        try:
            tags = await self.sv.repo.get_tags()
            stats = await self.sv.repo.get_stats()
        except Exception as exc:
            await ctx.send(self._t("admin.db.error", error=exc))
            return
        ms = (time.perf_counter() - t0) * 1000
        await ctx.send(self._t("admin.db.report", backend=self.sv.db.backend_name, ms=f"{ms:.0f}",
                               include=len(tags["include"]), exclude=len(tags["exclude"]),
                               accepted=stats["accepted"], rejected=stats["rejected"], total=stats["total"]))

    @commands.hybrid_command(name="status", description="Bot, API and last-cycle status")
    @commands.has_permissions(administrator=True)
    async def status(self, ctx) -> None:
        sv = self.sv
        client, pipe = sv.client, sv.pipeline
        embed = discord.Embed(title=self._t("status.title"), color=discord.Color.blurple())
        state = self._t("status.api_ok") if client.available else self._t(
            "status.api_blocked", reason=client.last_block_reason, seconds=int(client.retry_in))
        embed.add_field(name="Derpibooru API", value=self._t("status.api_value", state=state, cursor=pipe.cursor_mode), inline=True)
        embed.add_field(name=self._t("status.uptime"),
                        value=self._t("status.uptime_value", uptime=_fmt_duration(time.time() - sv.started_at),
                                      ping=round(self.bot.latency * 1000)), inline=True)
        embed.add_field(name=self._t("status.db"), value=sv.db.backend_name, inline=True)
        embed.add_field(name=self._t("status.filters"), value=self._t("rules.lists_value", **sv.rules_store.rules.counts()), inline=False)
        if sv.cfg.nb_enabled:
            nb = sv.nb
            ready = self._t("status.learning_ready") if nb.ready(sv.cfg.nb_min_samples) else self._t("status.learning_training")
            value = self._t("status.learning_value", samples=nb.samples, acc=nb.n_acc, rej=nb.n_rej, state=ready, hashes=len(sv.hashes))
        else:
            value = self._t("status.learning_off")
        embed.add_field(name=self._t("status.learning"), value=value, inline=False)
        embed.add_field(name=self._t("status.pending"), value=str(await sv.repo.pending_count()), inline=True)
        embed.add_field(name=self._t("status.reviewers"), value=str(len(sv.reviewer_roles)), inline=True)
        if pipe.last_stats is not None:
            embed.add_field(name=self._t("status.last_cycle"), value=pipe.last_stats.summary(sv.lang)[:1000], inline=False)
        if pipe.filter_totals:
            top = ", ".join(f"{k}:{v}" for k, v in pipe.filter_totals.most_common(6))
            embed.add_field(name=self._t("status.filter_reasons"), value=top, inline=False)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="settings", description="Show live settings")
    @commands.has_permissions(administrator=True)
    async def settings(self, ctx) -> None:
        lines = [f"`{k}` = **{self.sv.settings.values[k]}** - {self._t(f'setting.help.{k}')}"
                 for k in visible_keys(self.sv.cfg)]
        await ctx.send(self._t("admin.settings.header") + "\n" + "\n".join(lines))

    @commands.hybrid_command(name="set", description="Change a setting: set <key> <value>")
    @commands.has_permissions(administrator=True)
    async def set_value(self, ctx, key: str, value: str) -> None:
        try:
            result = await self.sv.settings.set(key.lower(), value)
        except SettingError as exc:
            await ctx.send("⚠️ " + self._t(exc.key, **exc.params))
            return
        await self.sv.rules_store.reload()
        await ctx.send(self._t("admin.set.done", key=key.lower(), value=result))

    @commands.hybrid_command(name="language", description="Set the bot language (en or ar)")
    @commands.has_permissions(administrator=True)
    async def language(self, ctx, language: Literal["en", "ar"]) -> None:
        value = await self.sv.settings.set("language", language)
        await ctx.send(t(value, "language.set", language=value))

    @commands.hybrid_command(name="sync", description="Sync the / command menu with Discord")
    @commands.has_permissions(administrator=True)
    async def sync(self, ctx) -> None:
        await ctx.defer()
        try:
            synced = await self.bot.sync_slash(force=True)
        except Exception as exc:
            await ctx.send(self._t("admin.sync.failed", error=exc))
            return
        await ctx.send(self._t("admin.sync.done", count=synced))

    # ------------------------------------------------------- reviewer roles
    async def _apply_roles(self, db_roles: set[int]) -> None:
        await self.sv.repo.set_reviewer_roles(db_roles)
        self.sv.reviewer_roles = set(db_roles) | set(self.sv.cfg.reviewer_role_ids)

    @commands.hybrid_command(name="reviewer_add", description="Allow a role to approve/reject posts")
    @commands.has_permissions(administrator=True)
    async def reviewer_add(self, ctx, role: discord.Role) -> None:
        roles = set(await self.sv.repo.get_reviewer_roles())
        if role.id in roles:
            await ctx.send(self._t("reviewer.exists"))
            return
        if len(roles) >= MAX_REVIEWER_ROLES:
            await ctx.send(self._t("reviewer.limit", max=MAX_REVIEWER_ROLES))
            return
        roles.add(role.id)
        await self._apply_roles(roles)
        await ctx.send(self._t("reviewer.added", role=f"<@&{role.id}>"))

    @commands.hybrid_command(name="reviewer_remove", description="Remove a reviewer role")
    @commands.has_permissions(administrator=True)
    async def reviewer_remove(self, ctx, role: discord.Role) -> None:
        roles = set(await self.sv.repo.get_reviewer_roles())
        if role.id not in roles:
            await ctx.send(self._t("reviewer.not_found"))
            return
        roles.discard(role.id)
        await self._apply_roles(roles)
        await ctx.send(self._t("reviewer.removed", role=f"<@&{role.id}>"))

    @commands.hybrid_command(name="reviewers", description="Show reviewer roles")
    @commands.has_permissions(administrator=True)
    async def reviewers(self, ctx) -> None:
        roles = sorted(self.sv.reviewer_roles)
        if not roles:
            await ctx.send(self._t("reviewer.none"))
            return
        await ctx.send(self._t("reviewer.list", roles=" ".join(f"<@&{r}>" for r in roles)))


async def setup(bot) -> None:
    await bot.add_cog(Admin(bot))
