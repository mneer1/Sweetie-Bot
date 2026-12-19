"""Tag / word / uploader management. All of it lives in memory after a reload,
so the number of blocked items is no longer limited by URL length."""
from __future__ import annotations

import discord
from discord.ext import commands

from ..settings import SPEC


def clean_tag(raw: str) -> tuple[str, str]:
    """(tag, error). Tags are lower-case, may contain spaces and * / ? wildcards, never commas."""
    tag = " ".join((raw or "").strip().lower().split())
    if not tag:
        return "", "⚠️ يجب كتابة التاغ أولاً."
    if len(tag) > 255:
        return "", "⚠️ التاغ طويل جداً (الحد 255 حرفاً)."
    if "," in tag or "\n" in tag:
        return "", "⚠️ التاغ لا يجوز أن يحتوي فاصلة. لإضافة عدة تاغات استخدم !block_bulk"
    if tag == "safe":
        return "", "⚠️ التاغ safe مطلوب دائماً ولا يمكن حظره أو إضافته كخيار."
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

    async def _reload(self) -> None:
        await self.sv.rules_store.reload()

    async def _current(self) -> tuple[set[str], set[str]]:
        tags = await self.sv.repo.get_tags()
        return set(tags["include"]), set(tags["exclude"])

    # ------------------------------------------------------------------ tags
    @commands.command(name="add_tag")
    @commands.has_permissions(administrator=True)
    async def add_tag(self, ctx, *, tag: str) -> None:
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(err)
            return
        included, _ = await self._current()
        if tag in included:
            await ctx.send("❌ هذا التاغ موجود بالفعل في قائمة المطلوب.")
            return
        await self.sv.repo.set_tag(tag, "include")
        await self._reload()
        await ctx.send(f"✅ تمت إضافة التاغ المطلوب: `{tag}` (الوضع الحالي: {self.sv.settings.include_mode})")

    @commands.command(name="block_tag")
    @commands.has_permissions(administrator=True)
    async def block_tag(self, ctx, *, tag: str) -> None:
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(err)
            return
        _, excluded = await self._current()
        if tag in excluded:
            await ctx.send("❌ هذا التاغ محظور بالفعل.")
            return
        await self.sv.repo.set_tag(tag, "exclude")
        await self._reload()
        await ctx.send(f"🚫 تم حظر التاغ: `{tag}`")

    @commands.command(name="remove_tag")
    @commands.has_permissions(administrator=True)
    async def remove_tag(self, ctx, *, tag: str) -> None:
        tag, err = clean_tag(tag)
        if err:
            await ctx.send(err)
            return
        if await self.sv.repo.delete_tag(tag) <= 0:
            await ctx.send("⚠️ هذا التاغ غير موجود في قاعدة البيانات أصلاً.")
            return
        await self._reload()
        await ctx.send(f"🗑️ تم مسح التاغ `{tag}` نهائياً من قاعدة البيانات.")

    @commands.command(name="block_bulk")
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
            await ctx.send("⚠️ لم يتم العثور على تاغات جديدة صالحة.")
            return
        await self.sv.repo.set_tags_bulk(fresh, "exclude")
        await self._reload()
        extra = f" (تم تجاهل {skipped} مكرر/غير صالح)" if skipped else ""
        await ctx.send(f"🚫 تم حظر {len(fresh)} تاغ دفعة واحدة{extra}.")

    @commands.command(name="show_tags")
    @commands.has_permissions(administrator=True)
    async def show_tags(self, ctx) -> None:
        rules = self.sv.rules_store.rules
        groups = [
            ("✅ التاغات المطلوبة", chunk_text(rules.include.names)),
            ("🚫 التاغات المحظورة", chunk_text(rules.exclude.names)),
        ]
        embeds: list[discord.Embed] = []
        embed = discord.Embed(title="🏷️ قائمة التاغات الحالية", color=discord.Color.blurple())
        fields = 0
        for title, chunks in groups:
            if not chunks:
                embed.add_field(name=title, value="لا يوجد", inline=False)
                fields += 1
                continue
            for i, chunk in enumerate(chunks, 1):
                if fields >= 4:
                    embeds.append(embed)
                    embed = discord.Embed(title="🏷️ تابع القائمة", color=discord.Color.blurple())
                    fields = 0
                embed.add_field(name=title if len(chunks) == 1 else f"{title} ({i}/{len(chunks)})", value=chunk, inline=False)
                fields += 1
        embeds.append(embed)
        for e in embeds:
            await ctx.send(embed=e)

    @commands.command(name="include_mode")
    @commands.has_permissions(administrator=True)
    async def include_mode(self, ctx, mode: str) -> None:
        try:
            value = await self.sv.settings.set("include_mode", mode)
        except ValueError as exc:
            await ctx.send(f"⚠️ {exc}")
            return
        await self._reload()
        meaning = "يكفي أن تحتوي الصورة أي تاغ مطلوب" if value == "any" else "يجب أن تحتوي الصورة كل التاغات المطلوبة"
        await ctx.send(f"✅ وضع التاغات المطلوبة: `{value}` - {meaning}")

    # ----------------------------------------------------- words & uploaders
    @commands.command(name="block_word")
    @commands.has_permissions(administrator=True)
    async def block_word(self, ctx, *, word: str) -> None:
        word = " ".join(word.lower().split())
        if not word or len(word) > 255:
            await ctx.send("⚠️ كلمة غير صالحة.")
            return
        if not await self.sv.repo.add_word(word):
            await ctx.send("❌ هذه الكلمة محظورة بالفعل.")
            return
        await self._reload()
        await ctx.send(f"🚫 سيتم رفض أي صورة يحتوي وصفها على: `{word}`")

    @commands.command(name="unblock_word")
    @commands.has_permissions(administrator=True)
    async def unblock_word(self, ctx, *, word: str) -> None:
        word = " ".join(word.lower().split())
        if not await self.sv.repo.remove_word(word):
            await ctx.send("⚠️ هذه الكلمة غير موجودة في القائمة.")
            return
        await self._reload()
        await ctx.send(f"🗑️ تم رفع حظر الكلمة `{word}`")

    @commands.command(name="block_uploader")
    @commands.has_permissions(administrator=True)
    async def block_uploader(self, ctx, *, name: str) -> None:
        name = name.strip().lower()
        if not name or len(name) > 255:
            await ctx.send("⚠️ اسم غير صالح.")
            return
        if not await self.sv.repo.add_uploader(name):
            await ctx.send("❌ هذا الرافع محظور بالفعل.")
            return
        await self._reload()
        await ctx.send(f"🚫 تم حظر الرافع: `{name}`")

    @commands.command(name="unblock_uploader")
    @commands.has_permissions(administrator=True)
    async def unblock_uploader(self, ctx, *, name: str) -> None:
        if not await self.sv.repo.remove_uploader(name.strip().lower()):
            await ctx.send("⚠️ هذا الرافع غير موجود في القائمة.")
            return
        await self._reload()
        await ctx.send(f"🗑️ تم رفع الحظر عن `{name.strip()}`")

    @commands.command(name="show_rules")
    @commands.has_permissions(administrator=True)
    async def show_rules(self, ctx) -> None:
        rules = self.sv.rules_store.rules
        st = self.sv.settings
        c = rules.counts()
        embed = discord.Embed(title="🧪 قواعد الفلترة الحالية", color=discord.Color.blurple())
        embed.add_field(
            name="الإعدادات",
            value="\n".join(f"`{k}` = **{st.values[k]}**" for k in SPEC),
            inline=False,
        )
        embed.add_field(
            name="القوائم",
            value=f"مطلوبة: {c['include']} · محظورة: {c['exclude']} · كلمات: {c['words']} · رافعون: {c['uploaders']}",
            inline=False,
        )
        words = chunk_text(rules.words, 900)
        if words:
            embed.add_field(name="🔤 كلمات الوصف المحظورة", value=words[0], inline=False)
        ups = chunk_text(sorted(rules.uploaders), 900)
        if ups:
            embed.add_field(name="👤 رافعون محظورون", value=ups[0], inline=False)
        await ctx.send(embed=embed)


async def setup(bot) -> None:
    await bot.add_cog(Tags(bot))
