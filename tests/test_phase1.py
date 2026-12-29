"""Phase 1: translations, English default, learning disabled, reviewer roles, single message."""
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

import _setup  # noqa: F401
import aiohttp
import discord
from helpers import SiteSession, make_cfg, make_img, no_sleep
from sweetie.app import SweetieBot
from sweetie.filters import FilterRules
from sweetie.i18n import catalog, t
from sweetie.settings import NB_KEYS, SPEC
from test_app_cogs import FakeChannel, FakeCtx

ROOT = Path(__file__).resolve().parent.parent
PLACEHOLDER = re.compile(r"\{(\w+)\}")


class CatalogTests(unittest.TestCase):
    def test_catalogs_have_identical_keys_and_placeholders(self):
        en, ar = catalog("en"), catalog("ar")
        self.assertEqual(set(en), set(ar))
        for key in en:
            self.assertEqual(set(PLACEHOLDER.findall(en[key])), set(PLACEHOLDER.findall(ar[key])), key)

    def test_every_key_used_in_code_exists(self):
        en = catalog("en")
        pattern = re.compile(r'(?:\bt\(\s*[\w\.]+\s*,\s*|self\._t\(\s*)"([a-z_]+(?:\.[a-z_]+)*)"')
        used = set()
        for f in (ROOT / "sweetie").rglob("*.py"):
            used |= set(pattern.findall(f.read_text(encoding="utf-8")))
        self.assertGreater(len(used), 80)
        self.assertEqual(sorted(k for k in used if k not in en), [])
        # keys built dynamically
        dynamic = ([f"reason.{r}" for r in ("hidden", "rating", "score", "min_tags", "blocked_tag", "missing_include", "uploader", "word")]
                   + [f"setting.help.{k}" for k in SPEC] + ["mode.any", "mode.all", "review.footer.rejected"])
        self.assertEqual([k for k in dynamic if k not in en], [])

    def test_every_filter_reason_is_translated(self):
        src = (ROOT / "sweetie" / "filters.py").read_text(encoding="utf-8")
        for reason in set(re.findall(r'Verdict\(False, "(\w+)"', src)):
            self.assertIn(f"reason.{reason}", catalog("en"), reason)

    def test_t_fallbacks(self):
        self.assertEqual(t("en", "admin.test"), "✅ The bot is running.")
        self.assertEqual(t("ar", "admin.test"), "✅ البوت يعمل.")
        self.assertEqual(t("fr", "admin.test"), t("en", "admin.test"))  # unknown language -> English
        self.assertEqual(t("en", "no.such.key"), "no.such.key")
        self.assertIn("{", t("en", "tag.added_include"))  # missing params never crash

    def test_command_descriptions_are_english_and_fit_discord_limits(self):
        for f in (ROOT / "sweetie" / "cogs").glob("*.py"):
            for desc in re.findall(r'hybrid_command\(name="\w+", description="([^"]+)"', f.read_text(encoding="utf-8")):
                self.assertTrue(desc.isascii(), desc)  # Discord has no Arabic UI locale; menu text stays English
                self.assertLessEqual(len(desc), 100, desc)


class Phase1Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cfg = make_cfg()
        self.site = SiteSession([make_img(100)])
        aiohttp.ClientSession.handler = lambda url, kw: self.site.get(url, **kw).r
        discord.Webhook.sent, discord.Webhook.fail_with, discord.Webhook.valid = [], None, True
        self.bot = SweetieBot(self.cfg)
        self.bot.channels[self.cfg.admin_channel_id] = FakeChannel()
        await self.bot.setup_hook()
        self.sv = self.bot.sweetie
        self.sv.client._sleep, self.sv.client.min_interval = no_sleep, 0
        await self.bot.on_ready()
        self.bot.get_cog("Fetcher")._task.cancel()

    async def asyncTearDown(self):
        await self.bot.close()

    def test_defaults(self):
        self.assertEqual(self.cfg.default_language, "en")
        self.assertFalse(self.cfg.nb_enabled)
        self.assertFalse(self.cfg.hash_enabled)
        self.assertEqual(self.sv.lang, "en")

    async def test_language_command_switches_every_reply(self):
        admin, tags, ctx = self.bot.get_cog("Admin"), self.bot.get_cog("Tags"), FakeCtx()
        await tags.block_tag(ctx, tag="gore")
        await admin.language(ctx, "ar")
        await tags.block_tag(ctx, tag="spooky")
        await admin.test(ctx)
        await admin.language(ctx, "en")
        await admin.test(ctx)
        out = [c for c, _ in ctx.out]
        self.assertEqual(out[0], "🚫 Blocked tag: `gore`")
        self.assertEqual(out[1], "✅ تم ضبط اللغة على **ar**.")
        self.assertEqual(out[2], "🚫 تم حظر التاغ: `spooky`")
        self.assertEqual(out[3], "✅ البوت يعمل.")
        self.assertEqual(out[5], "✅ The bot is running.")
        # the choice survives a restart (stored in the DB)
        await self.sv.settings.load()
        self.assertEqual(self.sv.settings.language, "en")
        await self.sv.settings.set("language", "ar")
        self.sv.settings.values["language"] = "en"
        await self.sv.settings.load()
        self.assertEqual(self.sv.lang, "ar")

    async def test_learning_settings_hidden_while_disabled(self):
        admin, ctx = self.bot.get_cog("Admin"), FakeCtx()
        await admin.settings(ctx)
        text = ctx.text()
        self.assertIn("`language`", text)
        self.assertTrue(all(f"`{k}`" not in text for k in NB_KEYS))
        ctx2 = FakeCtx()
        await self.bot.get_cog("Stats").risky_tags(ctx2)
        self.assertIn("disabled", ctx2.text())
        ctx3 = FakeCtx()
        await admin.status(ctx3)
        self.assertIn("Learning=Disabled", ctx3.text())

    async def test_reviewer_role_commands_and_persistence(self):
        admin, ctx = self.bot.get_cog("Admin"), FakeCtx()
        role = SimpleNamespace(id=555)
        await admin.reviewers(ctx)
        await admin.reviewer_add(ctx, role)
        await admin.reviewer_add(ctx, role)
        await admin.reviewers(ctx)
        self.assertEqual(self.sv.reviewer_roles, {555})
        self.assertEqual(await self.sv.repo.get_reviewer_roles(), [555])
        await admin.reviewer_remove(ctx, role)
        await admin.reviewer_remove(ctx, role)
        text = ctx.text()
        self.assertIn("No reviewer role is set", text)
        self.assertIn("<@&555> can now approve", text)
        self.assertIn("already a reviewer role", text)
        self.assertIn("can no longer review", text)
        self.assertIn("not a reviewer role", text)
        self.assertEqual(self.sv.reviewer_roles, set())
        for i in range(10):
            await admin.reviewer_add(ctx, SimpleNamespace(id=1000 + i))
        ctx2 = FakeCtx()
        await admin.reviewer_add(ctx2, SimpleNamespace(id=2000))
        self.assertIn("At most 10", ctx2.text())

    async def test_env_reviewer_roles_are_always_included(self):
        from dataclasses import replace

        self.sv.cfg = replace(self.sv.cfg, reviewer_role_ids=(77,))
        admin = self.bot.get_cog("Admin")
        await admin.reviewer_add(FakeCtx(), SimpleNamespace(id=1))
        self.assertEqual(self.sv.reviewer_roles, {1, 77})

    async def test_review_message_has_no_risk_field_and_is_english(self):
        from sweetie.review import build_review_embed

        e = build_review_embed(make_img(5), 0.0, self.sv.nb, self.sv.cfg, "en")
        self.assertEqual(e.title, "Review: bob")
        self.assertEqual([f[0] for f in e.fields], ["⭐ Score", "📐 File", "🏷️ Tags"])
        e = build_review_embed(make_img(5), 0.0, self.sv.nb, self.sv.cfg, "ar")
        self.assertEqual(e.title, "مراجعة: bob")

    async def test_cycle_summary_languages(self):
        from sweetie.pipeline import CycleStats

        st = CycleStats(fetched=3, delivered=1)
        self.assertEqual(st.summary("en"), "fetched 3 | queued for review 1 | filtered 0")
        self.assertEqual(st.summary("ar"), "جُلبت 3 | أُرسلت للمراجعة 1 | فُلترت 0")
        self.assertIn("blocking", CycleStats(skipped="blocked", skipped_secs=30).summary("en"))


if __name__ == "__main__":
    unittest.main()
