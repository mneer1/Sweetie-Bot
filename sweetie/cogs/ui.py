"""Clear /help, a readable /stats dashboard and /why (explains why nothing arrives).
Loaded last: it replaces any older `help` and `stats` commands."""
from __future__ import annotations

import discord
from discord.ext import commands

from ..permissions import can_review
from ..filters import RATING_ORDER, RATING_TAGS
# category -> (title_ar, title_en, {command: (ar, en, example)})
HELP = {
    "tags": ("🏷️ التاغات", "🏷️ Tags", {
        "add_tag": ("أضف تاغاً مطلوباً: تصلك الصور التي تحمله", "Require a tag", "add_tag twilight sparkle"),
        "block_tag": ("احظر تاغاً فلا تصلك صوره", "Block a tag", "block_tag grimdark"),
        "remove_tag": ("احذف تاغاً من المطلوبة أو المحظورة", "Remove a tag", "remove_tag rarity"),
        "show_tags": ("اعرض التاغات الحالية", "List tags", "show_tags"),
        "block_bulk": ("احظر عدة تاغات دفعة واحدة", "Block several tags", ""),
        "unblock_bulk": ("ألغ حظر عدة تاغات دفعة واحدة (افصل بينها بفاصلة)", "Unblock several comma-separated tags", "unblock_bulk gore, grimdark"),
        "include_mode": ("any: يكفي تاغ واحد، all: يجب توفر الكل", "any = one tag is enough, all = every tag", "include_mode any"),
    }),
    "filters": ("🚫 فلاتر إضافية", "🚫 Extra filters", {
        "block_word": ("احظر كلمة في وصف الصورة", "Block a word in descriptions", ""),
        "unblock_word": ("ألغ حظر كلمة", "Unblock a word", ""),
        "block_uploader": ("احظر رافعاً", "Block an uploader", ""),
        "unblock_uploader": ("ألغ حظر رافع", "Unblock an uploader", ""),
        "show_rules": ("اعرض كل قواعد الفلترة", "Show all rules", ""),
    }),
    "review": ("👮 المراجعون", "👮 Reviewers", {
        "reviewer_add": ("اسمح لرتبة بالقبول والرفض", "Let a role review", ""),
        "reviewer_remove": ("اسحب صلاحية رتبة", "Remove a reviewer role", ""),
        "reviewers": ("اعرض رتب المراجعة", "List reviewer roles", ""),
    }),
    "admin": ("⚙️ الإدارة", "⚙️ Admin", {
        "setup": ("اختر قناة المراجعة وقناة النشر لهذا السيرفر", "Choose this server's review and publish channels", "setup #review #gallery"),
        "why": ("لماذا لا تصل صور؟ تشخيص آخر دورة جلب", "Why is nothing arriving?", "why"),
        "status": ("حالة البوت", "Bot status", ""),
        "settings": ("اعرض الإعدادات", "Show settings", ""),
        "set": ("غيّر إعداداً", "Change a setting", "set min_tags 3"),
        "language": ("لغة البوت: en أو ar", "Language: en or ar", "language ar"),
        "check_db": ("افحص قاعدة البيانات", "Check the database", ""),
        "test_fetch": ("اختبر الجلب", "Test fetching", ""),
        "clear": ("احذف من 1 إلى 100 رسالة", "Delete 1-100 messages", "clear 10"),
    }),
    "general": ("✨ عام", "✨ General", {
        "stats": ("لوحة الإحصائيات، أو إحصائيات عضو", "Dashboard or member stats", "stats @member"),
        "help": ("هذه القائمة، أو شرح أمر واحد", "This list, or one command", "help add_tag"),
        "legendary": ("أمر Legendary", "Legendary command", ""),
        "ping": ("سرعة استجابة البوت", "Latency", ""),
        "test": ("أمر اختبار", "Test command", ""),
    }),
}


def bar(part: int, whole: int, size: int = 12) -> str:
    filled = round(size * part / whole) if whole else 0
    return "█" * filled + "░" * (size - filled)


class UI(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def _guild(self, ctx):
        return await self.bot.sweetie.guilds.get(ctx.guild.id)

    def _line(self, name: str, info, ar: bool) -> str:
        cmd = self.bot.get_command(name)
        p = self.bot.cfg.prefix
        usage = f"{p}{name} {cmd.signature}".strip()
        text = f"`{usage}`\n{info[0] if ar else info[1]}"
        if info[2]:
            text += f"\n↳ `{p}{info[2]}`"
        return text

    def category_embed(self, key: str, is_ar: bool) -> discord.Embed:
        ar, en, items = HELP[key]
        lines = [self._line(n, i, is_ar) for n, i in items.items() if self.bot.get_command(n)]
        return discord.Embed(title=ar if is_ar else en, description="\n\n".join(lines)[:4000] or "-",
                             color=discord.Color.blurple())

    @commands.hybrid_command(name="help", description="Commands and how to use them")
    async def help_command(self, ctx, command: str = "") -> None:
        ar = (await self._guild(ctx)).lang == "ar"
        name = command.lstrip("/" + self.bot.cfg.prefix).strip().lower()
        if name:
            for _, _, items in HELP.values():
                if name in items and self.bot.get_command(name):
                    await ctx.send(embed=discord.Embed(description=self._line(name, items[name], ar),
                                                       color=discord.Color.blurple()))
                    return
        view = discord.ui.View(timeout=300)
        select = discord.ui.Select(
            placeholder="اختر قسماً" if ar else "Pick a category",
            options=[discord.SelectOption(label=v[0] if ar else v[1], value=k) for k, v in HELP.items()])

        async def picked(interaction: discord.Interaction) -> None:
            await interaction.response.edit_message(embed=self.category_embed(select.values[0], ar), view=view)

        select.callback = picked
        view.add_item(select)
        await ctx.send(embed=self.category_embed("tags", ar), view=view)

    @commands.hybrid_command(name="stats", description="Review statistics")
    async def stats_command(self, ctx, member: discord.Member | None = None) -> None:
        g = await self._guild(ctx)
        repo, ar = g.repo, g.lang == "ar"
        s = await (repo.get_user_stats(member.id) if member else repo.get_stats())
        total, acc, rej = s["total"], s["accepted"], s["rejected"]
        title = ("📊 لوحة الإحصائيات" if ar else "📊 Dashboard") + (f" · {member.display_name}" if member else "")
        e = discord.Embed(title=title, color=discord.Color.blurple())
        e.add_field(name="المجموع" if ar else "Total", value=f"**{total}**")
        e.add_field(name="✅ مقبول" if ar else "✅ Accepted", value=f"**{acc}**")
        e.add_field(name="❌ مرفوض" if ar else "❌ Rejected", value=f"**{rej}**")
        rate = f"`{bar(acc, total)}` {acc * 100 // total if total else 0}%"
        e.add_field(name="نسبة القبول" if ar else "Acceptance", value=rate, inline=False)
        if not member:
            e.add_field(name="⏳ بانتظار المراجعة" if ar else "⏳ Pending", value=str(await repo.pending_count()), inline=False)
            top = await repo.top_users(5)
            if top:
                medals = ("🥇", "🥈", "🥉", "4.", "5.")
                e.add_field(name="أنشط المراجعين" if ar else "Top reviewers", inline=False,
                            value="\n".join(f"{medals[i]} <@{u['user_id']}> · {u['total']}" for i, u in enumerate(top)))
        await ctx.send(embed=e)

    @commands.hybrid_command(name="why", description="Why is nothing arriving?")
    async def why_command(self, ctx) -> None:
        sv = self.bot.sweetie
        g = await self._guild(ctx)
        if not can_review(ctx.author, g.reviewer_roles):
            await ctx.send("⛔")
            return
        ar = g.lang == "ar"
        rules = await g.rules_store.reload()
        yes = lambda ok: "✅" if ok else "❌"
        fetcher = self.bot.get_cog("Fetcher")
        review_ok = fetcher is not None and await fetcher.admin_channel(g) is not None
        lines = [f"{yes(review_ok)} " + ("قناة المراجعة (/setup)" if ar else "Review channel (/setup)"),
                 f"{yes(g.has_destination)} " + ("قناة النشر" if ar else "Publish channel"),
                 f"{yes(sv.client.available)} Derpibooru API",
                 ("المطلوبة: " if ar else "Required: ") + (", ".join(rules.include.names) or "-"),
                 ("التصنيف: " if ar else "Ratings: ") + ", ".join(rules.allowed_ratings)]
                # تحذير فقط من التصنيفات التي دخلت قوائم include/exclude ولم تُضَف إلى allowed_ratings.
        # مع ALLOWED_RATINGS=suggestive، لن يظهر أي تحذير عن "suggestive".
        allowed = set(rules.allowed_ratings)
        dead = (RATING_TAGS & (set(rules.include.names) | set(rules.exclude.names))) - allowed
        if dead:
            lines.append(("⚠️ محفوظ لكن لا يُرسل: " if ar else "⚠️ Stored but never delivered: ") + ", ".join(sorted(dead)))
        last = g.pipeline.last_stats
        lines.append(("آخر دورة: " if ar else "Last cycle: ") + (last.summary(g.lang) if last else "-"))
        await ctx.send("\n".join(lines)[:1900])


async def setup(bot) -> None:
    for name in ("help", "stats", "why"):
        bot.remove_command(name)
        bot.tree.remove_command(name)
    await bot.add_cog(UI(bot))
