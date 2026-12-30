"""Several servers on one bot: nothing one server does may affect another."""
import unittest
from types import SimpleNamespace

import _setup  # noqa: F401
import aiohttp
import discord
from helpers import SiteSession, make_cfg, make_img, no_sleep
from sweetie.app import SweetieBot
from sweetie.backup import Backup
from sweetie.review import handle_decision
from test_app_cogs import FakeChannel, FakeCtx
from test_pipeline_review import FakeInteraction, FakeMessage


class MultiGuildTests(unittest.IsolatedAsyncioTestCase):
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
        # data left by the old single-server version
        await self.sv.db.execute("INSERT INTO tags (tag_name, tag_type) VALUES ('gore', 'exclude')")
        await self.sv.repo.state_set("setting:language", "ar")
        await self.bot.on_ready()
        self.fetcher = self.bot.get_cog("Fetcher")
        self.fetcher._task.cancel()
        await self.sv.guilds.configure(2, 20, 21)
        self.g1, self.g2 = await self.sv.guilds.get(1), await self.sv.guilds.get(2)

    async def asyncTearDown(self):
        await self.bot.close()

    async def test_old_data_goes_to_the_old_server_only(self):
        self.assertEqual(self.g1.rules_store.rules.exclude.names, ("gore",))
        self.assertEqual((self.g1.lang, self.g1.reviewer_roles), ("ar", {77}))
        self.assertEqual(self.g2.rules_store.rules.exclude.names, ())
        self.assertEqual((self.g2.lang, self.g2.reviewer_roles), ("en", set()))

    async def test_commands_change_only_their_own_server(self):
        tags, admin = self.bot.get_cog("Tags"), self.bot.get_cog("Admin")
        await tags.block_tag(FakeCtx(2), tag="rarity")
        await admin.set_value(FakeCtx(2), "min_tags", "1")
        await admin.reviewer_add(FakeCtx(2), SimpleNamespace(id=555))
        self.sv.guilds.clear()  # as after a restart
        g1, g2 = await self.sv.guilds.get(1), await self.sv.guilds.get(2)
        self.assertEqual(g2.rules_store.rules.exclude.names, ("rarity",))
        self.assertEqual(g1.rules_store.rules.exclude.names, ("gore",))
        self.assertEqual((g1.settings.min_tags, g2.settings.min_tags), (self.cfg.min_tags, 1))
        self.assertEqual((g1.reviewer_roles, g2.reviewer_roles), ({77}, {555}))

    async def test_each_server_gets_its_own_queue_and_shares_requests(self):
        for g in (self.g1, self.g2):
            await self.fetcher.run_guild(g)  # first run
        self.home.sent.clear(), self.review2.sent.clear()
        self.site.add(make_img(101, tags=("safe", "gore", "x")))
        self.site.queries.clear()
        stats = await self.fetcher.run_all()
        self.assertEqual((stats[1].delivered, stats[2].delivered), (0, 1))  # only server 1 blocks gore
        self.assertEqual((len(self.home.sent), len(self.review2.sent)), (0, 1))
        self.assertEqual(len(self.site.queries), 1)  # one request served both servers

    async def test_buttons_stats_and_publishing_stay_inside_the_server(self):
        await self.fetcher.run_guild(self.g2)
        message = FakeMessage(self.review2.sent[-1].id)
        admin = FakeInteraction(self.sv, message)
        admin.client = self.bot
        admin.guild_id = 1  # another server must not be able to touch this review
        await handle_decision(admin, accepted=True)
        self.assertEqual(self.public2.sent, [])
        admin.guild_id = 2
        await handle_decision(admin, accepted=True)
        self.assertEqual(len(self.public2.sent), 1)
        self.assertEqual(discord.Webhook.sent, [])  # never the old server's webhook
        self.assertEqual((await self.g2.repo.get_stats())["accepted"], 1)
        self.assertEqual((await self.g1.repo.get_stats())["accepted"], 0)

    async def test_setup_refuses_public_review_channel(self):
        setup, ctx = self.bot.get_cog("Setup"), FakeCtx(2)
        await setup.setup_server(ctx, self.public2, self.public2)
        await setup.setup_server(ctx, self.home, self.public2)  # channel of another server
        self.assertIn("must be different", ctx.text())
        self.assertIn("must be in this server", ctx.text())
        self.assertEqual((await self.sv.repo.get_guild(2))["admin_channel_id"], 20)

    async def test_backup_round_trip_keeps_servers_separate(self):
        await self.g2.repo.set_tag("rarity", "exclude")
        backup = Backup(db=self.sv.db, cfg=self.cfg)
        data = await backup.dump()
        await self.g2.repo.delete_tag("rarity")
        await backup.restore_from_bytes(data)
        self.assertEqual((await self.g2.repo.get_tags())["exclude"], ["rarity"])
        self.assertEqual((await self.g1.repo.get_tags())["exclude"], ["gore"])


if __name__ == "__main__":
    unittest.main()
