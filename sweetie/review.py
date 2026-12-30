"""Admin review: embed, persistent buttons, approve/deny flow.

Pressing a button produces exactly ONE visible result: the review message itself is edited in place
(buttons disabled, status in the footer). No extra reply and no private confirmation message."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass

import discord

from .derpibooru import ApiBlocked, ApiError, image_tags, pick_image_url, post_url
from .i18n import t
from .imagehash import dhash_bytes
from .permissions import can_review
from .policy import undeliverable

log = logging.getLogger("sweetie.review")
APPROVE_ID = "sweetie:approve"
DENY_ID = "sweetie:deny"
_BACKGROUND: set[asyncio.Task] = set()


def clip(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def risk_label(risk: float, nb, cfg, lang: str) -> str:
    if not nb.ready(cfg.nb_min_samples):
        return t(lang, "review.risk.learning", n=nb.samples, total=cfg.nb_min_samples)
    icon = "🟢" if risk < 0.30 else "🟡" if risk < 0.70 else "🔴"
    return f"{icon} {risk * 100:.0f}%"


def build_review_embed(img: dict, risk: float, nb, cfg, lang: str = "en") -> discord.Embed:
    uploader = img.get("uploader") or t(lang, "anon")
    embed = discord.Embed(
        title=clip(t(lang, "review.title", uploader=uploader), 250),
        url=post_url(img["id"]),
        description=clip(img.get("description") or t(lang, "review.no_desc"), 900),
        color=discord.Color.orange(),
    )
    url = pick_image_url(img)
    if url:
        embed.set_image(url=url)
    embed.add_field(
        name=t(lang, "review.field.score"),
        value=f"{img.get('score', 0)}  (👍 {img.get('upvotes', 0)} · ❤️ {img.get('faves', 0)})",
        inline=True,
    )
    embed.add_field(
        name=t(lang, "review.field.file"),
        value=f"{img.get('format', '?')} · {img.get('width', '?')}×{img.get('height', '?')}",
        inline=True,
    )
    if cfg.nb_enabled:  # the learning feature is disabled by default
        embed.add_field(name=t(lang, "review.field.risk"), value=risk_label(risk, nb, cfg, lang), inline=True)
    embed.add_field(name=t(lang, "review.field.tags"), value=clip(", ".join(image_tags(img)) or "-", 1000), inline=False)
    embed.set_footer(text=f"ID: {img['id']}")
    return embed


class ReviewView(discord.ui.View):
    """Persistent: registered once with bot.add_view(ReviewView()), so buttons survive restarts."""

    def __init__(self, *, lang: str = "en", post_link: str = "", download_link: str = "", disabled: bool = False) -> None:
        super().__init__(timeout=None)
        self.approve.label = t(lang, "review.btn.approve")
        self.deny.label = t(lang, "review.btn.reject")
        if disabled:
            for item in self.children:
                item.disabled = True
        if post_link:
            self.add_item(discord.ui.Button(label=t(lang, "review.btn.post"), style=discord.ButtonStyle.link, url=post_link))
        if download_link and len(download_link) <= 512:
            self.add_item(discord.ui.Button(label=t(lang, "review.btn.download"), style=discord.ButtonStyle.link, url=download_link))

    @discord.ui.button(label="Approve ✅", style=discord.ButtonStyle.green, custom_id=APPROVE_ID)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await handle_decision(interaction, accepted=True)

    @discord.ui.button(label="Reject ❌", style=discord.ButtonStyle.red, custom_id=DENY_ID)
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await handle_decision(interaction, accepted=False)


@dataclass
class Outcome:
    status: str  # ok | changed | gone | error
    detail: str = ""


async def publish(bot, g, review: dict) -> Outcome:
    """Re-check the post on the site (tags may have changed since it was queued), then publish to
    the publish channel of the server `g`."""
    sv, lang = bot.sweetie, g.lang
    hit = undeliverable(json.loads(review.get("tags") or "[]"))
    if hit:
        return Outcome("changed", hit)
    if sv.client.available:
        try:
            fresh = await sv.client.image(int(review["image_id"]))
        except (ApiBlocked, ApiError) as exc:
            log.warning("recheck skipped: %s", exc)
        else:
            if fresh is None:
                return Outcome("gone", t(lang, "review.outcome.gone"))
            hit = undeliverable(image_tags(fresh))
            if hit:
                return Outcome("changed", hit)
            verdict = g.rules_store.rules.check(fresh)
            if not verdict.ok:
                return Outcome("changed", t(lang, "review.outcome.changed",
                                            reason=t(lang, f"reason.{verdict.reason}"), detail=verdict.detail or "-"))

    if not g.has_destination:
        return Outcome("error", t(lang, "publish.no_destination"))
    try:
        embed = discord.Embed(
            title=clip(t(lang, "publish.title", uploader=review["uploader"]), 250),
            url=review["post_url"],
            description=clip(review["description"] or "", 1500),
            color=discord.Color.green(),
        )
        embed.set_image(url=review["image_url"])
        links = [f"[{t(lang, 'publish.link_post')}]({review['post_url']})"]
        if review.get("download_url"):
            links.append(f"[{t(lang, 'publish.link_download')}]({review['download_url']})")
        embed.add_field(name="🔗", value=" · ".join(links), inline=False)
        if g.publish_channel_id:
            channel = bot.get_channel(g.publish_channel_id) or await bot.fetch_channel(g.publish_channel_id)
            if channel.guild.id != g.guild_id:
                return Outcome("error", t(lang, "publish.no_destination"))
            await channel.send(embed=embed)
        else:
            await discord.Webhook.from_url(g.webhook_url, session=sv.session).send(embed=embed)
    except (discord.HTTPException, ValueError) as exc:
        return Outcome("error", clip(str(exc), 200))
    return Outcome("ok")


async def finalize_message(interaction, message, review: dict, *, lang: str, color, footer: str) -> None:
    """Edit the review message in place - the one and only visible result of a decision."""
    try:
        embed = message.embeds[0].copy() if message.embeds else discord.Embed(title=f"ID: {review['image_id']}")
        embed.color = color
        embed.set_footer(text=footer)
        view = ReviewView(lang=lang, post_link=review["post_url"], download_link=review.get("download_url") or "",
                          disabled=True)
        await interaction.edit_original_response(embed=embed, view=view)
    except discord.HTTPException as exc:
        log.warning("could not update review message: %s", exc)


async def _remember_hash(sv, g, review: dict) -> None:
    """After a rejection: store the image's perceptual hash so look-alikes are never queued again."""
    try:
        if not (sv.cfg.hash_enabled and g.hashes.enabled and review.get("thumb_url")):
            return
        fetch = g.pipeline.fetch_bytes
        data = await fetch(review["thumb_url"]) if fetch else None
        if not data:
            return
        value = await asyncio.to_thread(dhash_bytes, data)
        if value is None:
            return
        g.hashes.add(value)
        await g.repo.hash_add(f"{value:016x}", int(review["image_id"]))
    except Exception:
        log.exception("hash remember failed")


async def handle_decision(interaction: discord.Interaction, *, accepted: bool) -> None:
    sv = interaction.client.sweetie
    if interaction.guild_id is None:
        return
    g = await sv.guilds.get(interaction.guild_id)
    lang = g.lang
    if not can_review(interaction.user, g.reviewer_roles):
        await interaction.response.send_message(t(lang, "review.no_permission"), ephemeral=True)
        return

    await interaction.response.defer()  # acknowledge; the message itself is edited at the end
    message = interaction.message
    review = await g.repo.get_review(message.id)
    if review is None:
        await interaction.followup.send(t(lang, "review.not_found"), ephemeral=True)
        return
    if not await g.repo.claim_review(message.id):
        await interaction.followup.send(t(lang, "review.already"), ephemeral=True)
        return

    name = interaction.user.display_name

    if accepted:
        try:
            outcome = await publish(interaction.client, g, review)
        except Exception as exc:  # never leave the request stuck in 'processing'
            log.exception("publish crashed")
            outcome = Outcome("error", clip(str(exc), 200))
        if outcome.status in {"changed", "gone"}:
            await g.repo.finish_review(message.id, "blocked")
            await finalize_message(interaction, message, review, lang=lang, color=discord.Color.dark_grey(),
                                   footer=t(lang, "review.footer.blocked", reason=outcome.detail))
            return
        if outcome.status != "ok":
            await g.repo.release_review(message.id)
            await interaction.followup.send(t(lang, "review.publish_failed", error=outcome.detail), ephemeral=True)
            return

    await g.repo.finish_review(message.id, "accepted" if accepted else "rejected")
    try:
        await g.repo.record_decision(interaction.user.id, accepted)
    except Exception:
        log.exception("stats update failed")
    if sv.cfg.nb_enabled:
        tags = json.loads(review.get("tags") or "[]")
        try:
            await g.repo.nb_learn(tags, accepted)
            g.nb.learn(tags, accepted)
        except Exception:
            log.exception("learning update failed")
    if not accepted and sv.cfg.hash_enabled:
        task = asyncio.create_task(_remember_hash(sv, g, review))
        _BACKGROUND.add(task)
        task.add_done_callback(_BACKGROUND.discard)

    await finalize_message(
        interaction, message, review, lang=lang,
        color=discord.Color.green() if accepted else discord.Color.red(),
        footer=t(lang, "review.footer.approved" if accepted else "review.footer.rejected", name=name),
    )
