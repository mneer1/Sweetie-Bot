import json
import unittest
from types import SimpleNamespace

import _setup  # noqa: F401
import discord
from helpers import FakeGuildServices, FakeResp, SiteSession, make_cfg, make_img, no_sleep
from sweetie.bayes import NaiveBayes
from sweetie.database import Database
from sweetie.derpibooru import DerpiClient
from sweetie.filters import RulesStore
from sweetie.imagehash import HashIndex
from sweetie.pipeline import Pipeline
from sweetie.repo import Repo
from sweetie.settings import RuntimeSettings


async def build(images, mode="server", **cfg_over):
    cfg = make_cfg(**cfg_over)
    db = Database(cfg)
    await db.connect()
    repo = Repo(db).for_guild(1)
    settings = RuntimeSettings(cfg, repo)
    rules_store = RulesStore(repo, settings)
    await rules_store.reload()
    site = SiteSession(images)
    client = DerpiClient(site, user_agent="t", min_interval=0, sleep=no_sleep)
    nb, hashes = NaiveBayes(), HashIndex()
    pipe = Pipeline(cfg=cfg, repo=repo, client=client, rules_store=rules_store, settings=settings, nb=nb, hashes=hashes)
    pipe.cursor_mode = mode
    return FakeGuildServices(cfg=cfg, db=db, repo=repo, settings=settings, rules_store=rules_store, site=site,
                           client=client, nb=nb, hashes=hashes, pipe=pipe, session=site, lang="en",
                           reviewer_roles=set())


class Collector:
    def __init__(self, ok=True):
        self.got, self.ok = [], ok

    async def __call__(self, cand):
        self.got.append(int(cand.img["id"]))
        return self.ok


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_cursor_init_filters_age_and_resume(self):
        s = await build([make_img(100)])
        h = Collector()
        st = await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [100])  # first run of a server: the newest existing matches

        await s.repo.set_tag("gore", "exclude")
        s.settings.values["delay_minutes"] = 15
        s.site.add(make_img(101, tags=("safe", "gore", "x")))
        s.site.add(make_img(102, tags=("safe", "x")))  # too few tags? min_tags=2 -> passes
        s.site.add(make_img(103, tags=("explicit", "x", "y")))
        s.site.add(make_img(104))
        s.site.add(make_img(105, age=1))  # too young
        st = await s.pipe.run_cycle(h)
        self.assertEqual(h.got[1:], [102, 104])
        self.assertEqual(st.waiting, 1)
        self.assertEqual(dict(st.filtered), {"blocked_tag": 1, "rating": 1})
        self.assertEqual(await s.repo.state_get("last_id"), "104")

        s.site.images[105]["created_at"] = make_img(105, age=60)["created_at"]  # time passes
        await s.pipe.run_cycle(h)
        self.assertEqual(h.got[1:], [102, 104, 105])

    async def test_long_blocklist_never_breaks_the_url(self):
        s = await build([make_img(1)])
        await s.repo.set_tags_bulk([f"some very long blocked tag name {i}" for i in range(500)], "exclude")
        await s.pipe.run_cycle(Collector())
        s.site.add(make_img(2))
        h = Collector()
        await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [2])
        self.assertTrue(all(len(q) <= s.cfg.query_budget for q in s.site.queries))

    async def test_cap_and_handler_failure_do_not_lose_images(self):
        s = await build([make_img(1)], max_reviews_per_cycle=1)
        await s.pipe.run_cycle(Collector())
        for i in (2, 3, 4):
            s.site.add(make_img(i))
        h = Collector()
        st = await s.pipe.run_cycle(h)
        self.assertEqual((h.got, st.capped), ([2], True))
        await s.pipe.run_cycle(h)
        await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [2, 3, 4])
        s.site.add(make_img(5))
        bad = Collector(ok=False)
        st = await s.pipe.run_cycle(bad)
        self.assertEqual((bad.got, st.errors), ([5], 1))
        good = Collector()
        await s.pipe.run_cycle(good)
        self.assertEqual(good.got, [5])  # retried, not skipped

    async def test_client_cursor_mode(self):
        s = await build([make_img(1)], mode="client")
        await s.pipe.run_cycle(Collector())
        s.site.add(make_img(2))
        s.site.add(make_img(3))
        h = Collector()
        await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [2, 3])
        await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [2, 3])  # nothing repeated

    async def test_blocked_site_skips_cycle(self):
        s = await build([make_img(1)])
        await s.pipe.run_cycle(Collector())
        s.site.block = FakeResp(403, b"x", "text/html")
        from sweetie.derpibooru import ApiBlocked

        with self.assertRaises(ApiBlocked):
            await s.pipe.run_cycle(Collector())
        st = await s.pipe.run_cycle(Collector())  # breaker open: no request is even attempted
        self.assertEqual(st.skipped, "blocked")

    async def test_naive_bayes_auto_reject(self):
        s = await build([make_img(1)], nb_enabled=True)
        await s.pipe.run_cycle(Collector())
        for _ in range(100):
            s.nb.learn(["safe", "pony", "cute"], True)
            s.nb.learn(["safe", "pony", "creepy"], False)
        s.site.add(make_img(2, tags=("safe", "pony", "creepy")))
        s.site.add(make_img(3, tags=("safe", "pony", "cute")))
        h = Collector()
        st = await s.pipe.run_cycle(h)
        self.assertEqual((h.got, st.auto_rejected), ([3], 1))


# ----------------------------------------------------------------- review flow
class FakeMessage:
    def __init__(self, mid):
        self.id = mid
        self.embeds = [discord.Embed(title="t", color=discord.Color.orange())]
        self.replies = []

    async def reply(self, text, **kw):  # the new flow must never call this
        self.replies.append(text)


class FakeMember:
    def __init__(self, uid=7, admin=False, manage_guild=False, manage_messages=False, roles=()):
        self.id, self.display_name = uid, "Admin"
        self.guild_permissions = SimpleNamespace(administrator=admin, manage_guild=manage_guild,
                                                 manage_messages=manage_messages)
        self.roles = [SimpleNamespace(id=r) for r in roles]


class FakeInteraction:
    guild_id = 1

    def __init__(self, sv, message, user=None):
        self.client = SimpleNamespace(sweetie=sv)
        self.user = user or FakeMember(admin=True)
        self.message = message
        self.deferred = False
        self.private, self.edited = [], []
        self.response = SimpleNamespace(defer=self._defer, send_message=self._private)
        self.followup = SimpleNamespace(send=self._private)

    async def _defer(self, **kw):
        self.deferred = True

    async def _private(self, text, **kw):
        assert kw.get("ephemeral") is True  # anything extra we say must be private
        self.private.append(text)

    async def edit_original_response(self, **kw):
        self.edited.append(kw)


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from sweetie.review import handle_decision

        self.handle = handle_decision
        img = make_img(50, tags=("safe", "pony", "cute"))
        self.s = await build([img])
        self.s.pipeline = self.s.pipe
        self.s.webhook_ok = True
        discord.Webhook.sent, discord.Webhook.fail_with = [], None
        await self.s.repo.create_review(
            image_id=50, uploader="bob", description="d", image_url="https://x/l50.png",
            post_url="https://derpibooru.org/images/50", download_url="https://x/50.png", thumb_url="",
            tags=["safe", "pony", "cute"], score=3, risk=0.1)
        await self.s.repo.attach_message(50, 900)
        self.msg = FakeMessage(900)

    async def asyncTearDown(self):
        await self.s.db.close()

    async def test_approve_is_one_single_message_edit(self):
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)
        self.assertEqual((await self.s.repo.get_review(900))["status"], "accepted")
        self.assertEqual((await self.s.repo.get_stats())["accepted"], 1)
        # exactly one visible result: the review message edited in place; nothing else was said
        self.assertEqual((a.private, self.msg.replies, len(a.edited)), ([], [], 1))
        self.assertTrue(a.deferred)
        edit = a.edited[0]
        self.assertTrue(all(b.disabled for b in edit["view"].children[:2]))
        self.assertEqual(edit["embed"].footer, "✅ Approved by Admin")
        self.assertEqual(edit["embed"].color.value, 2)
        # a second reviewer pressing the same (stale) button gets a private notice only
        b = FakeInteraction(self.s, self.msg, FakeMember(uid=8, admin=True))
        await self.handle(b, accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)
        self.assertIn("already handled", b.private[0])
        self.assertEqual((await self.s.repo.get_stats())["total"], 1)

    async def test_reject_single_message_and_learning_off_by_default(self):
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=False)
        self.assertEqual(discord.Webhook.sent, [])
        self.assertEqual((await self.s.repo.get_review(900))["status"], "rejected")
        self.assertEqual((await self.s.repo.get_stats())["rejected"], 1)
        self.assertEqual((a.private, self.msg.replies), ([], []))
        self.assertEqual(a.edited[0]["embed"].footer, "❌ Rejected by Admin")
        self.assertEqual(self.s.nb.samples, 0)  # learning feature disabled: nothing learned
        self.assertEqual((await self.s.repo.nb_load())[1:], (0, 0))

    async def test_learning_when_enabled(self):
        from dataclasses import replace

        self.s.cfg = replace(self.s.cfg, nb_enabled=True)
        await self.handle(FakeInteraction(self.s, self.msg), accepted=False)
        self.assertEqual(self.s.nb.n_rej, 1)

    async def test_who_may_review(self):
        from sweetie.permissions import can_review

        cases = [
            (FakeMember(manage_messages=True), set(), False),  # moderators alone are no longer enough
            (FakeMember(manage_guild=True), set(), True),
            (FakeMember(admin=True), set(), True),
            (FakeMember(roles=[11]), set(), False),            # no reviewer role configured
            (FakeMember(roles=[11]), {11}, True),              # configured reviewer role
            (FakeMember(roles=[12]), {11}, False),
            (FakeMember(admin=True), {11}, True),
        ]
        for user, roles, allowed in cases:
            self.assertEqual(can_review(user, roles), allowed)
            if not allowed:  # the button handler refuses privately and leaves the request untouched
                self.s.reviewer_roles = roles
                a = FakeInteraction(self.s, self.msg, user)
                await self.handle(a, accepted=False)
                self.assertIn("Only reviewers", a.private[0])
                self.assertEqual(a.edited, [])
                self.assertEqual((await self.s.repo.get_review(900))["status"], "pending")
        self.s.reviewer_roles = {11}  # a member holding the reviewer role can really decide
        a = FakeInteraction(self.s, self.msg, FakeMember(roles=[11]))
        await self.handle(a, accepted=False)
        self.assertEqual((await self.s.repo.get_review(900))["status"], "rejected")

    async def test_webhook_failure_releases_for_retry_without_stats(self):
        discord.Webhook.fail_with = discord.HTTPException("boom")
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=True)
        self.assertEqual((await self.s.repo.get_review(900))["status"], "pending")
        self.assertEqual((await self.s.repo.get_stats())["total"], 0)
        self.assertIn("Publishing failed", a.private[0])
        self.assertEqual(a.edited, [])
        discord.Webhook.fail_with = None
        await self.handle(FakeInteraction(self.s, self.msg), accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)

    async def test_recheck_blocks_post_whose_tags_changed(self):
        self.s.site.images[50]["tags"] = ["safe", "pony", "gore"]
        await self.s.repo.set_tag("gore", "exclude")
        await self.s.rules_store.reload()
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=True)
        self.assertEqual(discord.Webhook.sent, [])
        self.assertEqual((await self.s.repo.get_review(900))["status"], "blocked")
        self.assertEqual((await self.s.repo.get_stats())["total"], 0)
        self.assertEqual(a.private, [])
        self.assertIn("Not published", a.edited[0]["embed"].footer)
        self.assertIn("blocked tag", a.edited[0]["embed"].footer)

    async def test_arabic_language(self):
        self.s.lang = "ar"
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=True)
        self.assertEqual(a.edited[0]["embed"].footer, "✅ تم القبول بواسطة: Admin")
        self.assertEqual(a.edited[0]["view"].children[0].label, "قبول ✅")

    async def test_unknown_message(self):
        a = FakeInteraction(self.s, FakeMessage(12345))
        await self.handle(a, accepted=True)
        self.assertIn("No data found", a.private[0])


if __name__ == "__main__":
    unittest.main()
