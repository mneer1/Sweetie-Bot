"""Tag / word / uploader management. All of it lives in memory after a reload,
so the number of blocked items is no longer limited by URL length."""
from __future__ import annotations

from typing import Literal

import discord
from discord.ext import commands

from ..i18n import t
from ..settings import SettingError, visible_keys


def clean_tag(raw: str) -> tuple[str, str]:
    """(tag, error_key). Tags are lower-case, may contain spaces and * / ? wildcards, never commas."""
    tag = " ".join((raw or "").strip().lower().split())
    if not tag:
        return "", "tag.err.empty"
    if len(tag) > 255:
        return "", "tag.err.long"
    if "," in tag or "\n" in tag:
        return "", "tag.err.comma"
    if tag == "safe":
        return "", "tag.err.safe"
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


class Tags(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def sv(self):
        return self.bot.sweetie

    def _t(self, key: str, /, **kw) -> str:
        return t(self.sv.lang, key, **kw)

    async def _reload(self) -> None:
        await self.sv.rules_store.reload()

    async def _current(self) -> tuple[set[str], set[str]]:
        tags = await self.sv.repo.get_tags()
        return set(tags["include"]), set(tags["exclude"])

    # ------------------------------------------------------------------ tags
    @commands.hybrid_command(name="add_tag", description="Add a required tag (supports * and ?)")
    @commands.has_permissions(administrator=True)
    async def add_tag(self, ctx, *, tag: str) -> None:
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(self._t(err))
            return
        included, _ = await self._current()
        if tag in included:
            await ctx.send(self._t("tag.exists_include"))
            return
        await self.sv.repo.set_tag(tag, "include")
        await self._reload()
        await ctx.send(self._t("tag.added_include", tag=tag, mode=self.sv.settings.include_mode))

    @commands.hybrid_command(name="block_tag", description="Block a tag")
    @commands.has_permissions(administrator=True)
    async def block_tag(self, ctx, *, tag: str) -> None:
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(self._t(err))
            return
        _, excluded = await self._current()
        if tag in excluded:
            await ctx.send(self._t("tag.exists_exclude"))
            return
        await self.sv.repo.set_tag(tag, "exclude")
        await self._reload()
        await ctx.send(self._t("tag.blocked", tag=tag))

    @commands.hybrid_command(name="remove_tag", description="Remove a tag from the database")
    @commands.has_permissions(administrator=True)
    async def remove_tag(self, ctx, *, tag: str) -> None:
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(self._t(err))
            return
        if await self.sv.repo.delete_tag(tag) <= 0:
            await ctx.send(self._t("tag.not_found"))
            return
        await self._reload()
        await ctx.send(self._t("tag.removed", tag=tag))

    @commands.hybrid_command(name="block_bulk", description="Block several comma-separated tags")
    @commands.has_permissions(administrator=True)
    async def block_bulk(self, ctx, *, tags_input: str) -> None:
        _, excluded = await self._current()
        fresh: list[str] = []
        skipped = 0
        for raw in tags_input.split(","):
            tag, err = clean_tag(raw)
            if err or tag in excluded or tag in fresh:
                skipped += bool(raw.strip())
                continue
            fresh.append(tag)
        if not fresh:
            await ctx.send(self._t("tag.bulk_none"))
            return
        await self.sv.repo.set_tags_bulk(fresh, "exclude")
        await self._reload()
        extra = self._t("tag.bulk_extra", skipped=skipped) if skipped else ""
        await ctx.send(self._t("tag.bulk_done", count=len(fresh), extra=extra))

    @commands.hybrid_command(name="show_tags", description="Show required and blocked tags")
    @commands.has_permissions(administrator=True)
    async def show_tags(self, ctx) -> None:
        rules = self.sv.rules_store.rules
        groups = [
            (self._t("tags.include"), chunk_text(rules.include.names)),
            (self._t("tags.exclude"), chunk_text(rules.exclude.names)),
        ]
        embeds: list[discord.Embed] = []
        embed = discord.Embed(title=self._t("tags.title"), color=discord.Color.blurple())
        fields = 0
        for title, chunks in groups:
            if not chunks:
                embed.add_field(name=title, value=self._t("tags.none"), inline=False)
                fields += 1
                continue
            for i, chunk in enumerate(chunks, 1):
                if fields >= 4:
                    embeds.append(embed)
                    embed = discord.Embed(title=self._t("tags.cont"), color=discord.Color.blurple())
                    fields = 0
                name = title if len(chunks) == 1 else self._t("tags.part", title=title, i=i, n=len(chunks))
                embed.add_field(name=name, value=chunk, inline=False)
                fields += 1
        embeds.append(embed)
        for e in embeds:
            await ctx.send(embed=e)

    @commands.hybrid_command(name="include_mode", description="Required tags logic: any or all")
    @commands.has_permissions(administrator=True)
    async def include_mode(self, ctx, mode: Literal["any", "all"]) -> None:
        try:
            value = await self.sv.settings.set("include_mode", mode)
        except SettingError as exc:
            await ctx.send("⚠️ " + self._t(exc.key, **exc.params))
            return
        await self._reload()
        await ctx.send(self._t("mode.set", value=value, meaning=self._t(f"mode.{value}")))

    # ----------------------------------------------------- words & uploaders
    @commands.hybrid_command(name="block_word", description="Block a word in image descriptions")
    @commands.has_permissions(administrator=True)
    async def block_word(self, ctx, *, word: str) -> None:
        word = " ".join(word.lower().split())
        if not word or len(word) > 255:
            await ctx.send(self._t("word.invalid"))
            return
        if not await self.sv.repo.add_word(word):
            await ctx.send(self._t("word.exists"))
            return
        await self._reload()
        await ctx.send(self._t("word.added", word=word))

    @commands.hybrid_command(name="unblock_word", description="Unblock a word")
    @commands.has_permissions(administrator=True)
    async def unblock_word(self, ctx, *, word: str) -> None:
        word = " ".join(word.lower().split())
        if not await self.sv.repo.remove_word(word):
            await ctx.send(self._t("word.not_found"))
            return
        await self._reload()
        await ctx.send(self._t("word.removed", word=word))

    @commands.hybrid_command(name="block_uploader", description="Block an uploader")
    @commands.has_permissions(administrator=True)
    async def block_uploader(self, ctx, *, name: str) -> None:
        name = name.strip().lower()
        if not name or len(name) > 255:
            await ctx.send(self._t("uploader.invalid"))
            return
        if not await self.sv.repo.add_uploader(name):
            await ctx.send(self._t("uploader.exists"))
            return
        await self._reload()
        await ctx.send(self._t("uploader.added", name=name))

    @commands.hybrid_command(name="unblock_uploader", description="Unblock an uploader")
    @commands.has_permissions(administrator=True)
    async def unblock_uploader(self, ctx, *, name: str) -> None:
        name = name.strip().lower()
        if not await self.sv.repo.remove_uploader(name):
            await ctx.send(self._t("uploader.not_found"))
            return
        await self._reload()
        await ctx.send(self._t("uploader.removed", name=name))

    @commands.hybrid_command(name="show_rules", description="Show filter rules and settings")
    @commands.has_permissions(administrator=True)
    async def show_rules(self, ctx) -> None:
        rules = self.sv.rules_store.rules
        st = self.sv.settings
        c = rules.counts()
        embed = discord.Embed(title=self._t("rules.title"), color=discord.Color.blurple())
        embed.add_field(
            name=self._t("rules.settings"),
            value="\n".join(f"`{k}` = **{st.values[k]}**" for k in visible_keys(self.sv.cfg)),
            inline=False,
        )
        embed.add_field(name=self._t("rules.lists"), value=self._t("rules.lists_value", **c), inline=False)
        words = chunk_text(rules.words, 900)
        if words:
            embed.add_field(name=self._t("rules.words"), value=words[0], inline=False)
        ups = chunk_text(sorted(rules.uploaders), 900)
        if ups:
            embed.add_field(name=self._t("rules.uploaders"), value=ups[0], inline=False)
        await ctx.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(Tags(bot))
