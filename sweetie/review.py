"""Admin review: embed, persistent buttons, approve/deny flow."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass

import discord

from .derpibooru import ApiBlocked, ApiError, image_tags, pick_image_url, post_url
from .imagehash import dhash_bytes

log = logging.getLogger("sweetie.review")
APPROVE_ID = "sweetie:approve"
DENY_ID = "sweetie:deny"
_BACKGROUND: set[asyncio.Task] = set()


def clip(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def risk_label(risk: float, nb, cfg) -> str:
    if not nb.ready(cfg.nb_min_samples):
        return f"⏳ يتعلّم ({nb.samples}/{cfg.nb_min_samples})"
    icon = "🟢" if risk < 0.30 else "🟡" if risk < 0.70 else "🔴"
    return f"{icon} {risk * 100:.0f}%"


def build_review_embed(img: dict, risk: float, nb, cfg) -> discord.Embed:
    uploader = img.get("uploader") or "مجهول"
    embed = discord.Embed(
        title=clip(f"مراجعة: {uploader}", 250),
        url=post_url(img["id"]),
        description=clip(img.get("description") or "لا يوجد وصف.", 900),
        color=discord.Color.orange(),
    )
    url = pick_image_url(img)
    if url:
        embed.set_image(url=url)
    embed.add_field(
        name="⭐ Score",
        value=f"{img.get('score', 0)}  (👍 {img.get('upvotes', 0)} · ❤️ {img.get('faves', 0)})",
        inline=True,
    )
    embed.add_field(name="📐 الملف", value=f"{img.get('format', '?')} · {img.get('width', '?')}×{img.get('height', '?')}", inline=True)
    embed.add_field(name="🧠 الخطورة", value=risk_label(risk, nb, cfg), inline=True)
    embed.add_field(name="🏷️ التاغات", value=clip(", ".join(image_tags(img)) or "-", 1000), inline=False)
    embed.set_footer(text=f"ID: {img['id']}")
    return embed


class ReviewView(discord.ui.View):
    """Persistent: registered once with bot.add_view(ReviewView()), so buttons survive restarts."""

    def __init__(self, *, post_link: str = "", download_link: str = "", disabled: bool = False) -> None:
        super().__init__(timeout=None)
        if disabled:
            for item in self.children:
                item.disabled = True
        if post_link:
            self.add_item(discord.ui.Button(label="🔗 المنشور", style=discord.ButtonStyle.link, url=post_link))
        if download_link and len(download_link) <= 512:
            self.add_item(discord.ui.Button(label="📥 تحميل", style=discord.ButtonStyle.link, url=download_link))

    @discord.ui.button(label="قبول ✅", style=discord.ButtonStyle.green, custom_id=APPROVE_ID)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await handle_decision(interaction, accepted=True)

    @discord.ui.button(label="رفض ❌", style=discord.ButtonStyle.red, custom_id=DENY_ID)
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await handle_decision(interaction, accepted=False)


@dataclass
class Outcome:
    status: str  # ok | changed | gone | error
    detail: str = ""


async def publish(sv, review: dict) -> Outcome:
    """Re-check the post on the site (tags may have changed since it was queued), then publish."""
    if sv.client.available:
        try:
            fresh = await sv.client.image(int(review["image_id"]))
        except (ApiBlocked, ApiError) as exc:
            log.warning("recheck skipped: %s", exc)
        else:
            if fresh is None:
                return Outcome("gone", "الصورة لم تعد موجودة على الموقع")
            verdict = sv.rules_store.rules.check(fresh)
            if not verdict.ok:
                return Outcome("changed", f"أصبحت تخالف الفلاتر ({verdict.reason}: {verdict.detail})")

    try:
        webhook = discord.Webhook.from_url(sv.cfg.webhook_url, session=sv.session)
        embed = discord.Embed(
            title=clip(f"منشور بواسطة: {review['uploader']}", 250),
            url=review["post_url"],
            description=clip(review["description"] or "", 1500),
            color=discord.Color.green(),
        )
        embed.set_image(url=review["image_url"])
        links = [f"[المنشور الأصلي]({review['post_url']})"]
        if review.get("download_url"):
            links.append(f"[📥 تحميل الصورة]({review['download_url']})")
        embed.add_field(name="🔗", value=" · ".join(links), inline=False)
        await webhook.send(embed=embed)
    except (discord.HTTPException, ValueError) as exc:
        return Outcome("error", clip(str(exc), 200))
    return Outcome("ok")


async def finalize_message(message: discord.Message, review: dict, *, color, footer: str, public_text: str) -> None:
    try:
        if message.embeds:
            embed = message.embeds[0].copy()
            embed.color = color
            embed.set_footer(text=footer)
            view = ReviewView(post_link=review["post_url"], download_link=review.get("download_url") or "", disabled=True)
            await message.edit(embed=embed, view=view)
        await message.reply(public_text, mention_author=False)
    except discord.HTTPException as exc:
        log.warning("could not update review message: %s", exc)


async def _remember_hash(sv, review: dict) -> None:
    """After a rejection: store the image's perceptual hash so look-alikes are never queued again."""
    try:
        if not (sv.hashes.enabled and review.get("thumb_url")):
            return
        data = await sv.pipeline.fetch_bytes(review["thumb_url"]) if sv.pipeline.fetch_bytes else None
        if not data:
            return
        value = await asyncio.to_thread(dhash_bytes, data)
        if value is None:
            return
        sv.hashes.add(value)
        await sv.repo.hash_add(f"{value:016x}", int(review["image_id"]))
    except Exception:
        log.exception("hash remember failed")


async def handle_decision(interaction: discord.Interaction, *, accepted: bool) -> None:
    sv = interaction.client.sweetie
    perms = getattr(interaction.user, "guild_permissions", None)
    if perms is None or not (perms.manage_messages or perms.administrator):
        await interaction.response.send_message("⛔ هذه الأزرار للإدارة فقط.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)
    message = interaction.message
    review = await sv.repo.get_review(message.id)
    if review is None:
        await interaction.followup.send("⚠️ لا توجد بيانات لهذا الطلب في قاعدة البيانات (طلب قديم جداً؟).", ephemeral=True)
        return
    if not await sv.repo.claim_review(message.id):
        await interaction.followup.send("⚠️ تمت معالجة هذا الطلب بالفعل بواسطة شخص آخر.", ephemeral=True)
        return

    admin = interaction.user
    tags = json.loads(review.get("tags") or "[]")

    if accepted:
        try:
            outcome = await publish(sv, review)
        except Exception as exc:  # never leave the request stuck in 'processing'
            log.exception("publish crashed")
            outcome = Outcome("error", clip(str(exc), 200))
        if outcome.status in {"changed", "gone"}:
            await sv.repo.finish_review(message.id, "blocked")
            await finalize_message(
                message, review, color=discord.Color.dark_grey(),
                footer=f"⛔ أُلغي النشر تلقائياً: {outcome.detail}",
                public_text=f"⛔ لم يُنشر: {outcome.detail}",
            )
            await interaction.followup.send(f"⛔ لم يُنشر: {outcome.detail}", ephemeral=True)
            return
        if outcome.status != "ok":
            await sv.repo.release_review(message.id)
            await interaction.followup.send(f"❌ فشل النشر: {outcome.detail}\nيمكنك الضغط على قبول مرة أخرى.", ephemeral=True)
            return

    await sv.repo.finish_review(message.id, "accepted" if accepted else "rejected")
    for label, job in (
        ("stats", sv.repo.record_decision(admin.id, accepted)),
        ("nb", sv.repo.nb_learn(tags, accepted)),
    ):
        try:
            await job
        except Exception:
            log.exception("post-decision step failed: %s", label)
    sv.nb.learn(tags, accepted)
    if not accepted:
        task = asyncio.create_task(_remember_hash(sv, review))
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)

    name = admin.display_name
    await finalize_message(
        message, review,
        color=discord.Color.green() if accepted else discord.Color.red(),
        footer=f"{'✅ تم القبول' if accepted else '❌ تم الرفض'} بواسطة: {name}",
        public_text=f"{'✅ تم قبول' if accepted else '❌ تم رفض'} هذا المنشور بواسطة {name}",
    )
    await interaction.followup.send("✅ تم نشر الصورة." if accepted else "✅ تم الرفض وتسجيله.", ephemeral=True)
