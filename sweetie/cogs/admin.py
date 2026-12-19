"""Moderation / maintenance commands."""
from __future__ import annotations

import time

import discord
from discord.ext import commands

from ..settings import SPEC


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    return " ".join(p for p in (f"{d}ي" if d else "", f"{h}س" if h else "", f"{m}د") if p)


class Admin(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def sv(self):
        return self.bot.sweetie

    @commands.command(name="clear")
    @commands.has_permissions(manage_messages=True)
    async def clear(self, ctx, amount: int) -> None:
        if amount < 1 or amount > 100:
            await ctx.send("❌ عذراً، يمكنك مسح عدد رسائل بين 1 و 100 فقط في المرة الواحدة.")
            return
        try:
            deleted = await ctx.channel.purge(limit=amount + 1)
        except discord.Forbidden:
            await ctx.send("❌ ليس لدي صلاحية حذف الرسائل في هذه القناة.")
            return
        await ctx.send(f"🧹 تم تنظيف وإزالة {max(len(deleted) - 1, 0)} رسالة بنجاح.", delete_after=5)

    @commands.command(name="ping")
    async def ping(self, ctx) -> None:
        await ctx.send(f"ping: `{round(self.bot.latency * 1000)}ms`")

    @commands.command(name="test")
    async def test(self, ctx) -> None:
        await ctx.send("✅ البوت يعمل.")

    @commands.command(name="test_fetch")
    @commands.has_permissions(administrator=True)
    async def test_fetch(self, ctx) -> None:
        fetcher = self.bot.get_cog("Fetcher")
        if fetcher is None:
            await ctx.send("⚠️ وحدة الجلب غير محمّلة.")
            return
        if not self.sv.client.available:
            await ctx.send(f"⛔ الموقع يحظر الطلبات حالياً ({self.sv.client.last_block_reason}). "
                           f"إعادة المحاولة بعد {int(self.sv.client.retry_in)} ثانية.")
            return
        await ctx.send("🔄 جاري تشغيل دورة جلب الآن...")
        stats = await fetcher.run_once()
        if stats is None:
            await ctx.send("⚠️ لم تكتمل الدورة (راجع سجل الـ Console).")
        else:
            await ctx.send(f"✅ {stats.summary()}")

    @commands.command(name="check_db")
    @commands.has_permissions(administrator=True)
    async def check_db(self, ctx) -> None:
        t0 = time.perf_counter()
        try:
            tags = await self.sv.repo.get_tags()
            stats = await self.sv.repo.get_stats()
        except Exception as exc:
            await ctx.send(f"❌ خطأ أثناء قراءة القاعدة: {exc}")
            return
        ms = (time.perf_counter() - t0) * 1000
        await ctx.send(
            f"🗄️ {self.sv.db.backend_name} · الاستجابة {ms:.0f}ms\n"
            f"التاغات: مطلوبة **{len(tags['include'])}** · محظورة **{len(tags['exclude'])}**\n"
            f"الإحصائيات: {stats['accepted']} مقبول / {stats['rejected']} مرفوض / {stats['total']} إجمالي"
        )

    @commands.command(name="status")
    @commands.has_permissions(administrator=True)
    async def status(self, ctx) -> None:
        sv = self.sv
        client, pipe = sv.client, sv.pipeline
        embed = discord.Embed(title="📡 حالة البوت", color=discord.Color.blurple())
        api = "🟢 متاح" if client.available else f"🔴 محظور ({client.last_block_reason}) - بعد {int(client.retry_in)}ث"
        embed.add_field(name="Derpibooru API", value=f"{api}\nمؤشر: `{pipe.cursor_mode}`", inline=True)
        embed.add_field(name="التشغيل", value=f"{_fmt_duration(time.time() - sv.started_at)}\nping {round(self.bot.latency * 1000)}ms", inline=True)
        embed.add_field(name="القاعدة", value=sv.db.backend_name, inline=True)
        c = sv.rules_store.rules.counts()
        embed.add_field(
            name="الفلاتر",
            value=f"محظورة {c['exclude']} · مطلوبة {c['include']} · كلمات {c['words']} · رافعون {c['uploaders']}",
            inline=False,
        )
        nb = sv.nb
        ready = nb.ready(sv.cfg.nb_min_samples)
        embed.add_field(
            name="🧠 التعلّم",
            value=f"{nb.samples} قرار ({nb.n_acc}✅/{nb.n_rej}❌) · {'جاهز' if ready else 'يتعلّم'} · بصمات: {len(sv.hashes)}"
            + ("" if sv.hashes.enabled else " (Pillow غير مثبت)"),
            inline=False,
        )
        embed.add_field(name="قيد المراجعة", value=str(await sv.repo.pending_count()), inline=True)
        if pipe.last_stats is not None:
            embed.add_field(name="آخر دورة", value=pipe.last_stats.summary()[:1000], inline=False)
        if pipe.filter_totals:
            top = ", ".join(f"{k}:{v}" for k, v in pipe.filter_totals.most_common(6))
            embed.add_field(name="أسباب الفلترة منذ التشغيل", value=top, inline=False)
        await ctx.send(embed=embed)

    @commands.command(name="settings")
    @commands.has_permissions(administrator=True)
    async def settings(self, ctx) -> None:
        lines = [f"`{k}` = **{self.sv.settings.values[k]}** - {SPEC[k][3]}" for k in SPEC]
        await ctx.send("⚙️ **الإعدادات** (غيّرها بـ `!set <مفتاح> <قيمة>`)\n" + "\n".join(lines))

    @commands.command(name="set")
    @commands.has_permissions(administrator=True)
    async def set_value(self, ctx, key: str, value: str) -> None:
        try:
            result = await self.sv.settings.set(key.lower(), value)
        except ValueError as exc:
            await ctx.send(f"⚠️ {exc}")
            return
        await self.sv.rules_store.reload()
        await ctx.send(f"✅ `{key.lower()}` = **{result}**")


async def setup(bot) -> None:
    await bot.add_cog(Admin(bot))
