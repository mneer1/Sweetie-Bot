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
    id = 1
    name = "admin-review"

    def __init__(self):
        self.guild = SimpleNamespace(me=object())
        self.sent = []

    def permissions_for(self, me):
        return SimpleNamespace(view_channel=True, send_messages=True, embed_links=True)

    async def send(self, content=None, **kw):
        m = FakeMsg(content, **kw)
        self.sent.append(m)
        return m


class FakeCtx:
    def __init__(self):
        self.out = []
        self.guild = SimpleNamespace(get_member=lambda i: None)
        self.command = "x"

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
        self.channel = FakeChannel()
        self.bot.channels[self.cfg.admin_channel_id] = self.channel
        console._n = 0
        await self.bot.setup_hook()
        self.sv = self.bot.sweetie
        self.sv.client._sleep = no_sleep
        self.sv.client.min_interval = 0
        await self.bot.on_ready()
        self.fetcher = self.bot.get_cog("Fetcher")
        self.fetcher._task.cancel()  # tests drive cycles by hand; no background race

    async def asyncTearDown(self):
        self.fetcher._task.cancel()
        await self.bot.close()

    async def test_startup_state(self):
        sv = self.sv
        self.assertTrue(sv.admin_channel_ok and sv.webhook_ok)
        self.assertEqual(sv.pipeline.cursor_mode, "server")
        self.assertEqual(sorted(self.bot.cogs), ["Admin", "Fetcher", "Legendary", "Stats", "Tags"])
        self.assertEqual(len(self.bot.views), 1)
        self.assertEqual(console._n, 10 - 2)  # steps 1-2 belong to bot.py

    async def test_full_flow_fetch_then_buttons(self):
        from sweetie.review import handle_decision
        from test_pipeline_review import FakeInteraction, FakeMessage

        await self.fetcher.run_once()  # first cycle may initialise the cursor
        await self.sv.repo.state_set("last_id", 100)
        self.site.add(make_img(101))
        self.site.add(make_img(102, tags=("safe", "x", "y"), description="sorry"))
        await self.sv.repo.add_word("sorry")
        stats = await self.fetcher.run_once()
        self.assertEqual(stats.delivered, 1)
        msg = self.channel.sent[-1]
        self.assertEqual(len(msg.kw["view"].children), 4)  # approve, deny, post link, download
        review = await self.sv.repo.get_review(msg.id)
        self.assertEqual(review["image_id"], 101)
        await handle_decision(FakeInteraction(self.sv, FakeMessage(msg.id)), accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)

    async def test_blocked_site_is_announced_once_and_loop_survives(self):
        from helpers import FakeResp

        await self.sv.repo.state_set("last_id", 100)
        self.site.block = FakeResp(403, b"x", "text/html")
        self.assertIsNone(await self.fetcher.run_once())
        n = len(self.channel.sent)
        await self.fetcher.run_once()
        self.assertEqual(len(self.channel.sent), n)  # announced only once
        self.assertIn("يحظر", self.channel.sent[-1].content)
        self.site.block = None
        self.sv.client.blocked_until = 0
        await self.fetcher.run_once()
        self.assertIn("استؤنف", self.channel.sent[-1].content)

    async def test_tag_commands(self):
        tags, ctx = self.bot.get_cog("Tags"), FakeCtx()
        await tags.add_tag(ctx, tag="Twilight Sparkle")
        await tags.add_tag(ctx, tag="twilight sparkle")
        await tags.block_tag(ctx, tag="gore")
        await tags.block_tag(ctx, tag="safe")
        await tags.block_tag(ctx, tag="a,b")
        await tags.block_bulk(ctx, tags_input="x, y, gore, z*,  ")
        await tags.add_tag(ctx, tag="gore")  # moves from blocked to required
        await tags.remove_tag(ctx, tag="nothing")
        await tags.remove_tag(ctx, tag="y")
        t = ctx.text()
        self.assertIn("✅ تمت إضافة التاغ المطلوب: `twilight sparkle`", t)
        self.assertIn("موجود بالفعل", t)
        self.assertIn("safe مطلوب دائماً", t)
        self.assertIn("فاصلة", t)
        self.assertIn("حظر 3 تاغ", t)
        rules = self.sv.rules_store.rules
        self.assertEqual(rules.exclude.names, ("x", "z*"))
        self.assertEqual(rules.include.names, ("gore", "twilight sparkle"))
        ctx2 = FakeCtx()
        await tags.show_tags(ctx2)
        self.assertIn("twilight sparkle", ctx2.text())
        await tags.include_mode(ctx2, "all")
        await tags.include_mode(ctx2, "bogus")
        await tags.block_word(ctx2, word="Spoiler")
        await tags.block_uploader(ctx2, name="Evil")
        await tags.show_rules(ctx2)
        self.assertEqual(self.sv.rules_store.rules.include_mode, "all")
        self.assertIn("spoiler", self.sv.rules_store.rules.words)

    async def test_admin_stats_and_status_commands(self):
        admin, stats, ctx = self.bot.get_cog("Admin"), self.bot.get_cog("Stats"), FakeCtx()
        await self.sv.repo.record_decision(5, True)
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
        self.assertEqual(self.sv.rules_store.rules.min_tags, 9)
        self.assertIn("✅ مقبول=1 (100%)", t)
        self.assertNotIn("Traceback", t)

    async def test_test_fetch_command(self):
        admin, ctx = self.bot.get_cog("Admin"), FakeCtx()
        await self.sv.repo.state_set("last_id", 100)
        self.site.add(make_img(101))
        await admin.test_fetch(ctx)
        self.assertIn("أُرسلت للمراجعة 1", ctx.text())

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
        await self.sv.repo.set_tag("gore", "exclude")
        await self.sv.rules_store.reload()
        await leg.legendary_post(ctx)
        self.assertNotIn("embed", ctx.out[-1][1])  # every candidate was filtered out


if __name__ == "__main__":
    unittest.main()
