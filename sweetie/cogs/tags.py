"""Tag / word / uploader management. All of it lives in memory after a reload,
so the number of blocked items is no longer limited by URL length."""
from __future__ import annotations

import re
from typing import Literal

import discord
from discord.ext import commands

from ..settings import SettingError, visible_keys
from .base import GuildCog


def clean_tag(raw: str) -> tuple[str, str]:
    """(tag, error_key). Tags are lower-case, may contain spaces and * / ? wildcards, never commas.

    This parser only validates an ordinary tag *string*. It has no notion of "rating
    metadata" and no notion of "content eligibility" - those are different concerns,
    owned by other modules (see filters.FilterRules and policy.py). So "safe" is
    accepted here exactly like "suggestive", "questionable", "explicit", or any other
    word: there is nothing for this function to special-case. Whatever ends up stored
    as an ordinary include/exclude tag can never change what rating the bot is allowed
    to fetch, queue or publish - FilterRules strips "safe" back out of include/exclude
    at rule-compile time (it is controlled only via the fixed allowed_ratings policy),
    and policy.undeliverable() re-checks ratings again, independently, at publish time.
    """
    tag = " ".join((raw or "").strip().lower().split())
    if not tag:
        return "", "tag.err.empty"
    if len(tag) > 255:
        return "", "tag.err.long"
    if "," in tag or "\n" in tag:
        return "", "tag.err.comma"
    tag = re.sub(r"\*+", "*", tag)
    if tag.count("*") > 3:
        return "", "tag.err.wildcards"
    return tag, ""


def chunk_text(items, max_len: int = 900) -> list[str]:
    chunks: list[str] = []
    current = ""
    for item in items:
        item = str(item).strip()
        if not item:
            continue
        candidate = item if not current else f"{current}, {item}"
        if len(candidate) > max_len and current:
            chunks.append(current)
            current = item
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


class Tags(GuildCog):
    async def _current(self, g) -> tuple[set[str], set[str]]:
        tags = await g.repo.get_tags()
        return set(tags["include"]), set(tags["exclude"])

    # ------------------------------------------------------------------ tags
    @commands.hybrid_command(name="add_tag", description="Add a required tag (supports * and ?)")
    @commands.has_permissions(administrator=True)
    async def add_tag(self, ctx, *, tag: str) -> None:
        g = await self.guild_ctx(ctx)
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(g.t(err))
            return
        included, _ = await self._current(g)
        if tag in included:
            await ctx.send(g.t("tag.exists_include"))
            return
        await g.repo.set_tag(tag, "include")
        await g.rules_store.reload()
        await ctx.send(g.t("tag.added_include", tag=tag, mode=g.settings.include_mode))

    @commands.hybrid_command(name="block_tag", description="Block a tag")
    @commands.has_permissions(administrator=True)
    async def block_tag(self, ctx, *, tag: str) -> None:
        g = await self.guild_ctx(ctx)
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(g.t(err))
            return
        _, excluded = await self._current(g)
        if tag in excluded:
            await ctx.send(g.t("tag.exists_exclude"))
            return
        await g.repo.set_tag(tag, "exclude")
        await g.rules_store.reload()
        await ctx.send(g.t("tag.blocked", tag=tag))

    @commands.hybrid_command(name="remove_tag", description="Remove a tag from the database")
    @commands.has_permissions(administrator=True)
    async def remove_tag(self, ctx, *, tag: str) -> None:
        g = await self.guild_ctx(ctx)
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(g.t(err))
            return
        if await g.repo.delete_tag(tag) <= 0:
            await ctx.send(g.t("tag.not_found"))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("tag.removed", tag=tag))

    @commands.hybrid_command(name="block_bulk", description="Block several comma-separated tags")
    @commands.has_permissions(administrator=True)
    async def block_bulk(self, ctx, *, tags_input: str) -> None:
        g = await self.guild_ctx(ctx)
        _, excluded = await self._current(g)
        fresh: list[str] = []
        skipped = 0
        for raw in tags_input.split(","):
            tag, err = clean_tag(raw)
            if err or tag in excluded or tag in fresh:
                skipped += bool(raw.strip())
                continue
            fresh.append(tag)
        if not fresh:
            await ctx.send(g.t("tag.bulk_none"))
            return
        await g.repo.set_tags_bulk(fresh, "exclude")
        await g.rules_store.reload()
        extra = g.t("tag.bulk_extra", skipped=skipped) if skipped else ""
        await ctx.send(g.t("tag.bulk_done", count=len(fresh), extra=extra))

    @commands.hybrid_command(name="unblock_bulk", description="Unblock several comma-separated tags")
    @commands.has_permissions(administrator=True)
    async def unblock_bulk(self, ctx, *, tags_input: str) -> None:
        g = await self.guild_ctx(ctx)
        _, excluded = await self._current(g)
        found: list[str] = []
        missing: list[str] = []
        for raw in tags_input.split(","):
            tag, err = clean_tag(raw)
            if err:
                tag = raw.strip()  # report invalid entries back instead of dropping them silently
            if not tag or tag in found or tag in missing:
                continue
            (found if not err and tag in excluded else missing).append(tag)
        if found:
            await g.repo.unblock_tags_bulk(found)
            await g.rules_store.reload()
            await ctx.send(g.t("tag.unbulk_done", count=len(found)))
        else:
            await ctx.send(g.t("tag.unbulk_none"))
        # Long lists are split so no message exceeds Discord's 2000 characters.
        for key, names in (("tag.unbulk_removed", found), ("tag.unbulk_missing", missing)):
            for chunk in chunk_text(names, 1800):
                await ctx.send(g.t(key, tags=chunk[:1800]))

    @commands.hybrid_command(name="show_tags", description="Show required and blocked tags")
    @commands.has_permissions(administrator=True)
    async def show_tags(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        rules = g.rules_store.rules
        groups = [
            (g.t("tags.include"), chunk_text(rules.include.names)),
            (g.t("tags.exclude"), chunk_text(rules.exclude.names)),
        ]
        embeds: list[discord.Embed] = []
        embed = discord.Embed(title=g.t("tags.title"), color=discord.Color.blurple())
        fields = 0
        for title, chunks in groups:
            if not chunks:
                embed.add_field(name=title, value=g.t("tags.none"), inline=False)
                fields += 1
                continue
            for i, chunk in enumerate(chunks, 1):
                if fields >= 4:
                    embeds.append(embed)
                    embed = discord.Embed(title=g.t("tags.cont"), color=discord.Color.blurple())
                    fields = 0
                name = title if len(chunks) == 1 else g.t("tags.part", title=title, i=i, n=len(chunks))
                embed.add_field(name=name, value=chunk, inline=False)
                fields += 1
        embeds.append(embed)
        for e in embeds:
            await ctx.send(embed=e)

    @commands.hybrid_command(name="include_mode", description="Required tags logic: any or all")
    @commands.has_permissions(administrator=True)
    async def include_mode(self, ctx, mode: Literal["any", "all"]) -> None:
        g = await self.guild_ctx(ctx)
        try:
            value = await g.settings.set("include_mode", mode)
        except SettingError as exc:
            await ctx.send("⚠️ " + g.t(exc.key, **exc.params))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("mode.set", value=value, meaning=g.t(f"mode.{value}")))

    # ----------------------------------------------------- words & uploaders
    @commands.hybrid_command(name="block_word", description="Block a word in image descriptions")
    @commands.has_permissions(administrator=True)
    async def block_word(self, ctx, *, word: str) -> None:
        g = await self.guild_ctx(ctx)
        word = " ".join(word.lower().split())
        if not word or len(word) > 255:
            await ctx.send(g.t("word.invalid"))
            return
        if not await g.repo.add_word(word):
            await ctx.send(g.t("word.exists"))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("word.added", word=word))

    @commands.hybrid_command(name="unblock_word", description="Unblock a word")
    @commands.has_permissions(administrator=True)
    async def unblock_word(self, ctx, *, word: str) -> None:
        g = await self.guild_ctx(ctx)
        word = " ".join(word.lower().split())
        if not await g.repo.remove_word(word):
            await ctx.send(g.t("word.not_found"))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("word.removed", word=word))

    @commands.hybrid_command(name="block_uploader", description="Block an uploader")
    @commands.has_permissions(administrator=True)
    async def block_uploader(self, ctx, *, name: str) -> None:
        g = await self.guild_ctx(ctx)
        name = name.strip().lower()
        if not name or len(name) > 255:
            await ctx.send(g.t("uploader.invalid"))
            return
        if not await g.repo.add_uploader(name):
            await ctx.send(g.t("uploader.exists"))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("uploader.added", name=name))

    @commands.hybrid_command(name="unblock_uploader", description="Unblock an uploader")
    @commands.has_permissions(administrator=True)
    async def unblock_uploader(self, ctx, *, name: str) -> None:
        g = await self.guild_ctx(ctx)
        name = name.strip().lower()
        if not await g.repo.remove_uploader(name):
            await ctx.send(g.t("uploader.not_found"))
            return
        await g.rules_store.reload()
        await ctx.send(g.t("uploader.removed", name=name))

    @commands.hybrid_command(name="show_rules", description="Show filter rules and settings")
    @commands.has_permissions(administrator=True)
    async def show_rules(self, ctx) -> None:
        g = await self.guild_ctx(ctx)
        rules = g.rules_store.rules
        st = g.settings
        c = rules.counts()
        embed = discord.Embed(title=g.t("rules.title"), color=discord.Color.blurple())
        embed.add_field(
            name=g.t("rules.settings"),
            value="\n".join(f"`{k}` = **{st.values[k]}**" for k in visible_keys(self.sv.cfg)),
            inline=False,
        )
        embed.add_field(name=g.t("rules.lists"), value=g.t("rules.lists_value", **c), inline=False)
        words = chunk_text(rules.words, 900)
        if words:
            embed.add_field(name=g.t("rules.words"), value=words[0], inline=False)
        ups = chunk_text(sorted(rules.uploaders), 900)
        if ups:
            embed.add_field(name=g.t("rules.uploaders"), value=ups[0], inline=False)
        await ctx.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(Tags(bot))
