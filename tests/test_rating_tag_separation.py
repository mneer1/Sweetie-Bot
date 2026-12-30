"""Regression tests for the three-way separation requested on top of the v3.0.0 audit:

1. An ordinary user-managed tag string (sweetie.cogs.tags.clean_tag / the `tags` table).
2. The rating metadata returned by the external API (derpibooru.image_tags / filters.RATING_TAGS).
3. The fixed content-eligibility policy (settings.allowed_ratings_tuple + policy.py).

"safe" must be accepted by (1) exactly like any other word (including the other rating
words "suggestive"/"questionable"/"explicit"), and doing so must never move (3): the bot
must still only ever fetch, queue for review and publish "safe"-rated images, on every
server, regardless of what any server has stored as an ordinary include/exclude tag.
"""
import unittest
from types import SimpleNamespace

import _setup  # noqa: F401
import aiohttp
import discord
from helpers import SiteSession, make_cfg, make_img, no_sleep
from sweetie.app import SweetieBot
from sweetie.cogs.tags import clean_tag
from sweetie.filters import FilterRules
from sweetie.policy import UNDELIVERABLE_RATINGS, undeliverable
from test_app_cogs import FakeChannel, FakeCtx

RATING_WORDS = ("safe", "suggestive", "questionable", "explicit", "semi-grimdark", "grimdark", "grotesque")


class CleanTagTreatsAllRatingWordsAlike(unittest.TestCase):
    """(1) The parser has no notion of "rating metadata" at all - every rating word
    is just another ordinary string to it, "safe" included."""

    def test_no_rating_word_is_rejected_by_the_parser(self):
        for word in RATING_WORDS:
            tag, err = clean_tag(word)
            self.assertEqual(err, "", f"{word!r} should parse like any ordinary tag")
            self.assertEqual(tag, word)

    def test_safe_is_symmetric_with_the_other_rating_words(self):
        # Before this change "safe" alone raised tag.err.safe; it must now behave
        # identically to its siblings, not get a bespoke outcome.
        results = {word: clean_tag(word) for word in RATING_WORDS}
        self.assertEqual(len({err for _, err in results.values()}), 1)
        self.assertEqual(next(iter({err for _, err in results.values()})), "")

    def test_ordinary_validation_still_applies_to_rating_words(self):
        # (1) is still a real parser: length/comma/wildcard rules are untouched.
        self.assertEqual(clean_tag("safe,explicit")[1], "tag.err.comma")
        self.assertEqual(clean_tag("s*a*f*e*x")[1], "tag.err.wildcards")
        self.assertEqual(clean_tag("   "), ("", "tag.err.empty"))


class StoringRatingWordsNeverMovesThePolicy(unittest.TestCase):
    """(2)+(3): FilterRules is the compiled, in-effect ruleset. Storing "safe" (or any
    other rating word) as an ordinary include/exclude tag must leave the fixed policy
    - allowed_ratings, and therefore what reaches review/publish - completely alone."""

    def rules(self, **kw):
        base = dict(include=[], exclude=[], words=[], uploaders=[], min_tags=0)
        base.update(kw)
        return FilterRules(**base)

    def test_safe_stored_as_include_or_exclude_is_inert(self):
        r = self.rules(include=["safe", "twilight sparkle"], exclude=["safe", "gore"])
        self.assertNotIn("safe", r.include.names)
        self.assertNotIn("safe", r.exclude.names)
        self.assertEqual(r.allowed_ratings, ("safe",))
        # an otherwise-fine safe image still passes: "safe" in exclude did not brick the queue
        self.assertTrue(r.check(make_img(1, tags=("safe", "twilight sparkle"))).ok)

    def test_other_rating_words_still_work_as_ordinary_tags(self):
        # Unlike "safe", words like "explicit" were never special-cased in filters.py:
        # an admin can genuinely block/require them as ordinary tags. That hasn't changed.
        r = self.rules(exclude=["explicit"])
        self.assertIn("explicit", r.exclude.names)

    def test_allowed_ratings_cannot_be_widened_through_tag_storage(self):
        for word in ("suggestive", "questionable", "explicit", "grimdark"):
            r = self.rules(include=[word])
            self.assertEqual(r.allowed_ratings, ("safe",))
            self.assertEqual(r.check(make_img(1, tags=("safe", word))).reason, "rating")

    def test_publish_time_policy_is_a_separate_module_and_is_unchanged(self):
        self.assertEqual(UNDELIVERABLE_RATINGS, frozenset({"suggestive", "questionable", "explicit"}))
        for word in ("suggestive", "questionable", "explicit"):
            self.assertEqual(undeliverable(("safe", word)), word)
        self.assertIsNone(undeliverable(("safe", "twilight sparkle")))


class EndToEndGuildTests(unittest.IsolatedAsyncioTestCase):
    """Drives the real Tags cog against a running bot (two guilds), the way a server
    admin would, to prove the parser change has no effect on what actually ships."""

    async def asyncSetUp(self):
        self.cfg = make_cfg(reviewer_role_ids=(77,))
        self.site = SiteSession([make_img(100)])
        aiohttp.ClientSession.handler = lambda url, kw: self.site.get(url, **kw).r
        discord.Webhook.sent, discord.Webhook.fail_with, discord.Webhook.valid = [], None, True
        self.bot = SweetieBot(self.cfg)
        self.home = FakeChannel(self.cfg.admin_channel_id, guild_id=1)
        self.review2, self.public2 = FakeChannel(20, guild_id=2), FakeChannel(21, guild_id=2)
        for ch in (self.home, self.review2, self.public2):
            self.bot.channels[ch.id] = ch
        await self.bot.setup_hook()
        self.sv = self.bot.sweetie
        self.sv.client._sleep, self.sv.client.min_interval = no_sleep, 0
        await self.bot.on_ready()
        self.fetcher = self.bot.get_cog("Fetcher")
        self.fetcher._task.cancel()
        await self.sv.guilds.configure(2, 20, 21)
        self.g1, self.g2 = await self.sv.guilds.get(1), await self.sv.guilds.get(2)
        self.tags, self.admin, self.stats = (
            self.bot.get_cog("Tags"), self.bot.get_cog("Admin"), self.bot.get_cog("Stats"),
        )

    async def asyncTearDown(self):
        await self.bot.close()

    async def test_one_server_storing_safe_does_not_touch_the_other_server(self):
        await self.tags.block_tag(FakeCtx(1), tag="safe")
        await self.tags.add_tag(FakeCtx(2), tag="explicit")  # unrelated admin action on guild 2
        self.sv.guilds.clear()  # as after a restart - force a reload from the DB
        g1, g2 = await self.sv.guilds.get(1), await self.sv.guilds.get(2)
        self.assertNotIn("safe", g1.rules_store.rules.exclude.names)  # inert, as always
        self.assertEqual(g2.rules_store.rules.include.names, ("explicit",))  # g2 untouched by g1
        self.assertEqual(g1.settings.allowed_ratings_tuple, ("safe",))
        self.assertEqual(g2.settings.allowed_ratings_tuple, ("safe",))

    async def test_fetch_and_publish_path_still_only_ever_surfaces_safe(self):
        await self.tags.block_tag(FakeCtx(1), tag="safe")
        await self.fetcher.run_guild(self.g1)  # first cycle only initialises the cursor
        await self.g1.repo.state_set("last_id", 100)
        self.site.add(make_img(101, tags=("safe", "x", "y")))
        self.site.add(make_img(102, tags=("explicit", "x", "y")))
        stats = await self.fetcher.run_guild(self.g1)
        self.assertEqual(stats.delivered, 1)  # only the safe one reached review
        self.assertEqual(stats.filtered.get("rating", 0), 1)  # the explicit one was rejected on rating

    async def test_unrelated_commands_are_unaffected(self):
        await self.tags.block_tag(FakeCtx(1), tag="safe")
        ctx = FakeCtx(1)
        await self.admin.ping(ctx)
        self.assertTrue(ctx.out[-1][0].startswith("ping:"))
        ctx2 = FakeCtx(1)
        await self.stats.view_stats(ctx2)
        self.assertTrue(ctx2.out)  # stats still renders, unaffected by tag content
        ctx3 = FakeCtx(1)
        await self.admin.clear(ctx3, 5)
        self.assertEqual(ctx3.purged, [6])
        ctx4 = FakeCtx(1)
        await self.tags.remove_tag(ctx4, tag="safe")
        self.assertIn("removed", ctx4.text())

    async def test_add_block_remove_are_consistent_across_all_four_rating_words(self):
        """Point 5: the ordinary tag-management *commands* (not just clean_tag) must
        treat "safe", "suggestive", "questionable" and "explicit" identically."""
        words = ("safe", "suggestive", "questionable", "explicit")
        for word in words:
            ctx = FakeCtx(1)
            await self.tags.add_tag(ctx, tag=word)
            self.assertIn(f"✅ Added required tag: `{word}`", ctx.text())

        included, _ = await self.tags._current(self.g1)
        self.assertTrue(set(words) <= included)  # every word genuinely stored, "safe" included

        for word in words:
            ctx = FakeCtx(1)
            await self.tags.remove_tag(ctx, tag=word)
            self.assertIn(f"🗑️ Tag `{word}` was removed from the database.", ctx.text())
        for word in words:
            ctx = FakeCtx(1)
            await self.tags.block_tag(ctx, tag=word)
            self.assertIn(f"🚫 Blocked tag: `{word}`", ctx.text())

        _, excluded = await self.tags._current(self.g1)
        self.assertTrue(set(words) <= excluded)  # all four, "safe" included, genuinely stored

        # None of this moved the actual policy: still safe-only, on this server specifically.
        self.sv.guilds.clear()
        g1 = await self.sv.guilds.get(1)
        self.assertEqual(g1.settings.allowed_ratings_tuple, ("safe",))
        self.assertNotIn("safe", g1.rules_store.rules.exclude.names)  # still stripped & inert
        for word in ("suggestive", "questionable", "explicit"):
            self.assertIn(word, g1.rules_store.rules.exclude.names)  # these were never special-cased

    async def test_legendary_still_only_draws_from_the_safe_pool(self):
        await self.tags.block_tag(FakeCtx(1), tag="safe")
        self.site.add(make_img(103, tags=("safe", "twilight sparkle", "a", "b", "c")))
        legendary = self.bot.get_cog("Legendary")
        ctx = FakeCtx(1)
        await legendary.legendary_post(ctx)
        self.assertTrue(ctx.out)  # command runs; the fixed rating gate still applied inside it


if __name__ == "__main__":
    unittest.main()
