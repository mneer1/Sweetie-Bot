"""End-to-end simulation of the startup sequence and of every command (stubbed discord/aiohttp)."""
import unittest
from types import SimpleNamespace

import _setup  # noqa: F401
import aiohttp
import discord
from helpers import SiteSession, make_cfg, make_img, no_sleep
from sweetie.app import SweetieBot
from sweetie.console import console


class FakeMsg:
    _n = 1000

    def __init__(self, content=None, **kw):
        FakeMsg._n += 1
        self.id, self.content, self.kw = FakeMsg._n, content, kw


class FakeChannel:
    name = "admin-review"

    def __init__(self, cid=1, guild_id=1):
        self.id = cid
        self.guild = SimpleNamespace(id=guild_id, me=object(), get_member=lambda i: None, system_channel=None)
        self.sent = []

    def permissions_for(self, me):
        return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)

    async def send(self, content=None, **kw):
        m = FakeMsg(content, **kw)
        self.sent.append(m)
        return m


class FakeCtx:
    def __init__(self, guild_id=1):
        self.out = []
        self.guild = SimpleNamespace(id=guild_id, get_member=lambda i: None, me=object())
        self.author = SimpleNamespace(id=2)
        self.command = "x"
        self.interaction = None
        self.purged = []
        self.channel = SimpleNamespace(purge=self._purge)

    async def _purge(self, limit):
        self.purged.append(limit)
        return [object()] * limit

    async def defer(self, **kw):
        pass

    async def send(self, content=None, **kw):
        self.out.append((content, kw))

    def typing(self):
        outer = self

        class _T:
            async def __aenter__(self):
                return outer

            async def __aexit__(self, *a):
                return False

        return _T()

    def text(self):
        parts = []
        for c, kw in self.out:
            if c:
                parts.append(c)
            e = kw.get("embed")
            if e:
                parts.append(f"{e.title} | {e.description} | " + " ; ".join(f"{n}={v}" for n, v, _ in e.fields))
        return "\n".join(parts)


class AppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cfg = make_cfg()
        self.site = SiteSession([make_img(100)])
        aiohttp.ClientSession.handler = lambda url, kw: self.site.get(url, **kw).r
        import sweetie.derpibooru as d

        self._sleep = d.asyncio.sleep
        discord.Webhook.sent, discord.Webhook.fail_with, discord.Webhook.valid = [], None, True
        self.bot = SweetieBot(self.cfg)
        self.channel = FakeChannel(self.cfg.admin_channel_id)
        self.bot.channels[self.cfg.admin_channel_id] = self.channel
        console._n = 0
        await self.bot.setup_hook()
        self.sv = self.bot.sweetie
        self.sv.client._sleep = no_sleep
        self.sv.client.min_interval = 0
        await self.bot.on_ready()  # migrates the single-server install into guild 1
        self.g = await self.sv.guilds.get(1)
        self.fetcher = self.bot.get_cog("Fetcher")
        self.fetcher._task.cancel()  # tests drive cycles by hand; no background race

    async def asyncTearDown(self):
        self.fetcher._task.cancel()
        await self.bot.close()

    async def test_startup_state(self):
        self.assertTrue(self.g.configured and self.g.has_destination)
        self.assertEqual(self.g.pipeline.cursor_mode, "server")
        self.assertEqual(sorted(self.bot.cogs),
                         ["Admin", "Fetcher", "Legendary", "PremiumCommands", "Setup", "Stats", "Tags", "UI"])
        self.assertEqual(len(self.bot.views), 1)
        self.assertEqual(console._n, 10 - 2)  # steps 1-2 belong to bot.py

    async def test_full_flow_fetch_then_buttons(self):
        from sweetie.review import handle_decision
        from test_pipeline_review import FakeInteraction, FakeMessage

        await self.fetcher.run_guild(self.g)  # first cycle may initialise the cursor
        await self.g.repo.state_set("last_id", 100)
        self.site.add(make_img(101))
        self.site.add(make_img(102, tags=("safe", "x", "y"), description="sorry"))
        await self.g.repo.add_word("sorry")
        stats = await self.fetcher.run_guild(self.g)
        self.assertEqual(stats.delivered, 1)
        msg = self.channel.sent[-1]
        self.assertEqual(len(msg.kw["view"].children), 4)  # approve, deny, post link, download
        review = await self.g.repo.get_review(msg.id)
        self.assertEqual(review["image_id"], 101)
        await handle_decision(FakeInteraction(self.sv, FakeMessage(msg.id)), accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)
        self.assertFalse(any("Risk" in f[0] for f in msg.kw["embed"].fields))  # learning feature is off

    async def test_blocked_site_is_announced_once_and_loop_survives(self):
        from helpers import FakeResp

        await self.g.repo.state_set("last_id", 100)
        self.site.block = FakeResp(403, b"x", "text/html")
        self.assertIsNone(await self.fetcher.run_guild(self.g))
        n = len(self.channel.sent)
        await self.fetcher.run_guild(self.g)
        self.assertEqual(len(self.channel.sent), n)  # announced only once
        self.assertIn("blocking", self.channel.sent[-1].content)
        self.site.block = None
        self.sv.client.blocked_until = 0
        await self.fetcher.run_guild(self.g)
        self.assertIn("resumed", self.channel.sent[-1].content)

    async def test_tag_commands(self):
        tags, ctx = self.bot.get_cog("Tags"), FakeCtx()
        await tags.add_tag(ctx, tag="Twilight Sparkle")
        await tags.add_tag(ctx, tag="twilight sparkle")
        await tags.block_tag(ctx, tag="gore")
        await tags.block_tag(ctx, tag="safe")  # ordinary tag string now, like any other word
        await tags.block_tag(ctx, tag="explicit")  # already worked like this before this change
        await tags.block_tag(ctx, tag="a,b")
        await tags.block_bulk(ctx, tags_input="x, y, gore, z*,  ")
        await tags.add_tag(ctx, tag="gore")  # moves from blocked to required
        await tags.remove_tag(ctx, tag="nothing")
        await tags.remove_tag(ctx, tag="y")
        t = ctx.text()
        self.assertIn("✅ Added required tag: `twilight sparkle`", t)
        self.assertIn("already in the required list", t)
        self.assertIn("🚫 Blocked tag: `safe`", t)  # accepted and stored like any ordinary tag
        self.assertIn("🚫 Blocked tag: `explicit`", t)
        self.assertIn("cannot contain a comma", t)
        self.assertIn("Blocked 3 tags", t)
        rules = self.g.rules_store.rules
        # The compiled, in-effect rules never contain "safe" as an include/exclude tag,
        # no matter what was stored: the fixed rating policy is a separate module from
        # tag storage/parsing, and strips "safe" back out at rule-compile time.
        self.assertEqual(rules.exclude.names, ("explicit", "x", "z*"))
        self.assertEqual(rules.include.names, ("gore", "twilight sparkle"))
        self.assertNotIn("safe", rules.exclude.names)
        self.assertNotIn("safe", rules.include.names)
        # ... yet it was genuinely stored as an ordinary tag, not silently dropped.
        _, excluded_in_db = await tags._current(self.g)
        self.assertIn("safe", excluded_in_db)
        ctx2 = FakeCtx()
        await tags.show_tags(ctx2)
        self.assertIn("twilight sparkle", ctx2.text())
        await tags.include_mode(ctx2, "all")
        await tags.include_mode(ctx2, "bogus")
        await tags.block_word(ctx2, word="Spoiler")
        await tags.block_uploader(ctx2, name="Evil")
        await tags.show_rules(ctx2)
        self.assertEqual(self.g.rules_store.rules.include_mode, "all")
        self.assertIn("spoiler", self.g.rules_store.rules.words)

    async def test_admin_stats_and_status_commands(self):
        admin, stats, ctx = self.bot.get_cog("Admin"), self.bot.get_cog("Stats"), FakeCtx()
        await self.g.repo.record_decision(5, True)
        await admin.ping(ctx)
        await admin.test(ctx)
        await admin.check_db(ctx)
        await admin.status(ctx)
        await admin.settings(ctx)
        await admin.set_value(ctx, "min_tags", "9")
        await admin.set_value(ctx, "min_tags", "abc")
        await admin.set_value(ctx, "nope", "1")
        await stats.view_stats(ctx)
        await stats.risky_tags(ctx)
        t = ctx.text()
        self.assertIn("ping:", t)
        self.assertIn("SQLite", t)
        self.assertIn("Derpibooru API", t)
        self.assertIn("`min_tags` = **9**", t)
        self.assertEqual(self.g.rules_store.rules.min_tags, 9)
        self.assertIn("✅ Accepted=1 (100%)", t)
        self.assertNotIn("Traceback", t)

    async def test_slash_menu_and_synced_once(self):
        names = {c.name for c in self.bot.tree.get_commands()}
        self.assertTrue({"setup", "add_tag", "redeem", "why"} <= names)
        self.assertFalse(names & {"backup", "restore", "sync"})  # owner tools are not in the / menu
        self.assertTrue(all(2 <= len(n) <= 32 and n == n.lower() for n in names))
        self.assertEqual(await self.bot.sync_slash(), 0)  # unchanged list -> no new sync (rate limits)

    async def test_clear_prefix_vs_slash(self):
        admin = self.bot.get_cog("Admin")
        ctx = FakeCtx()
        await admin.clear(ctx, 5)
        self.assertEqual(ctx.purged, [6])  # + the "!clear 5" message itself
        self.assertIn("5 messages", ctx.text())
        slash = FakeCtx()
        slash.interaction = object()
        await admin.clear(slash, 5)
        self.assertEqual(slash.purged, [5])
        self.assertIn("5 messages", slash.text())
        await admin.clear(slash, 500)
        self.assertEqual(slash.purged, [5])

    async def test_test_fetch_command(self):
        admin, ctx = self.bot.get_cog("Admin"), FakeCtx()
        await self.g.repo.state_set("last_id", 100)
        self.site.add(make_img(101))
        await admin.test_fetch(ctx)
        self.assertIn("queued for review 2", ctx.text())

    async def test_legendary(self):
        leg, ctx = self.bot.get_cog("Legendary"), FakeCtx()
        for i in range(1, 80):
            self.site.add(make_img(i))
        await leg.legendary_post(ctx)
        embed = ctx.out[-1][1]["embed"]
        self.assertIn("Legendary", embed.title)
        self.assertEqual(len(ctx.out[-1][1]["view"].children), 1)
        n = len(self.site.queries)
        await leg.legendary_post(ctx)  # page cache: second call costs at most one new page
        self.assertLessEqual(len(self.site.queries) - n, 1)

    async def test_legendary_respects_blocked_tags(self):
        leg, ctx = self.bot.get_cog("Legendary"), FakeCtx()
        self.site.images.clear()
        for i in range(1, 30):
            self.site.add(make_img(i, tags=("safe", "gore", "x")))
        await self.g.repo.set_tag("gore", "exclude")
        await self.g.rules_store.reload()
        await leg.legendary_post(ctx)
        self.assertNotIn("embed", ctx.out[-1][1])  # every candidate was filtered out


if __name__ == "__main__":
    unittest.main()
