import json
import unittest
from types import SimpleNamespace

import _setup  # noqa: F401
import discord
from helpers import FakeResp, SiteSession, make_cfg, make_img, no_sleep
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
    repo = Repo(db)
    await repo.ensure_rows()
    settings = RuntimeSettings(cfg, repo)
    rules_store = RulesStore(repo, settings)
    await rules_store.reload()
    site = SiteSession(images)
    client = DerpiClient(site, user_agent="t", min_interval=0, sleep=no_sleep)
    nb, hashes = NaiveBayes(), HashIndex()
    pipe = Pipeline(cfg=cfg, repo=repo, client=client, rules_store=rules_store, settings=settings, nb=nb, hashes=hashes)
    pipe.cursor_mode = mode
    return SimpleNamespace(cfg=cfg, db=db, repo=repo, settings=settings, rules_store=rules_store, site=site,
                           client=client, nb=nb, hashes=hashes, pipe=pipe, session=site)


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
        self.assertEqual((st.initialized, h.got), (100, []))  # old images are never flooded into the queue

        await s.repo.set_tag("gore", "exclude")
        s.settings.values["delay_minutes"] = 15
        s.site.add(make_img(101, tags=("safe", "gore", "x")))
        s.site.add(make_img(102, tags=("safe", "x")))  # too few tags? min_tags=2 -> passes
        s.site.add(make_img(103, tags=("explicit", "x", "y")))
        s.site.add(make_img(104))
        s.site.add(make_img(105, age=1))  # too young
        st = await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [102, 104])
        self.assertEqual(st.waiting, 1)
        self.assertEqual(dict(st.filtered), {"blocked_tag": 1, "rating": 1})
        self.assertEqual(await s.repo.state_get("last_id"), "104")

        s.site.images[105]["created_at"] = make_img(105, age=60)["created_at"]  # time passes
        await s.pipe.run_cycle(h)
        self.assertEqual(h.got, [102, 104, 105])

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
        self.assertIn("يحظر", st.skipped)

    async def test_naive_bayes_auto_reject(self):
        s = await build([make_img(1)])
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
        self.edits, self.replies = [], []

    async def edit(self, **kw):
        self.edits.append(kw)

    async def reply(self, text, **kw):
        self.replies.append(text)


class FakeInteraction:
    def __init__(self, sv, message, perms=True, uid=7):
        self.client = SimpleNamespace(sweetie=sv)
        p = SimpleNamespace(manage_messages=perms, administrator=False)
        self.user = SimpleNamespace(id=uid, display_name="Admin", guild_permissions=p)
        self.message = message
        self.said = []
        self.response = SimpleNamespace(defer=self._noop, send_message=self._say)
        self.followup = SimpleNamespace(send=self._say)

    async def _noop(self, **kw):
        pass

    async def _say(self, text, **kw):
        self.said.append(text)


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

    async def test_approve_publishes_once_and_learns(self):
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)
        self.assertEqual((await self.s.repo.get_review(900))["status"], "accepted")
        self.assertEqual((await self.s.repo.get_stats())["accepted"], 1)
        self.assertEqual(self.s.nb.n_acc, 1)
        self.assertTrue(all(b.disabled for b in self.msg.edits[0]["view"].children[:2]))
        self.assertEqual(self.msg.edits[0]["embed"].color.value, 2)
        # second admin clicking the same (now stale) button
        b = FakeInteraction(self.s, self.msg, uid=8)
        await self.handle(b, accepted=True)
        self.assertEqual(len(discord.Webhook.sent), 1)
        self.assertIn("بالفعل", b.said[0])
        self.assertEqual((await self.s.repo.get_stats())["total"], 1)

    async def test_deny_records_and_learns(self):
        await self.handle(FakeInteraction(self.s, self.msg), accepted=False)
        self.assertEqual(discord.Webhook.sent, [])
        self.assertEqual((await self.s.repo.get_review(900))["status"], "rejected")
        self.assertEqual((await self.s.repo.get_stats())["rejected"], 1)
        self.assertEqual(self.s.nb.n_rej, 1)

    async def test_permission_denied(self):
        a = FakeInteraction(self.s, self.msg, perms=False)
        await self.handle(a, accepted=True)
        self.assertEqual((await self.s.repo.get_review(900))["status"], "pending")
        self.assertIn("للإدارة", a.said[0])

    async def test_webhook_failure_releases_for_retry_without_stats(self):
        discord.Webhook.fail_with = discord.HTTPException("boom")
        a = FakeInteraction(self.s, self.msg)
        await self.handle(a, accepted=True)
        self.assertEqual((await self.s.repo.get_review(900))["status"], "pending")
        self.assertEqual((await self.s.repo.get_stats())["total"], 0)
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

    async def test_unknown_message(self):
        a = FakeInteraction(self.s, FakeMessage(12345))
        await self.handle(a, accepted=True)
        self.assertIn("لا توجد بيانات", a.said[0])


if __name__ == "__main__":
    unittest.main()
