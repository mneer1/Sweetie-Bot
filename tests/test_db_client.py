import unittest

import _setup  # noqa: F401
from helpers import FakeResp, FakeSession, make_cfg, make_img, no_sleep
from sweetie.database import Database
from sweetie.derpibooru import ApiBlocked, ApiError, DerpiClient
from sweetie.repo import Repo


class RepoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database(make_cfg())
        await self.db.connect()
        self.bot_repo = Repo(self.db)
        self.repo = self.bot_repo.for_guild(1)

    async def asyncTearDown(self):
        await self.db.close()

    async def test_tags_switch_type_and_bulk(self):
        await self.repo.set_tag("a", "include")
        await self.repo.set_tag("a", "exclude")  # switching never duplicates
        await self.repo.set_tags_bulk(["b", "c", "a"], "exclude")
        t = await self.repo.get_tags()
        self.assertEqual(sorted(t["exclude"]), ["a", "b", "c"])
        self.assertEqual(t["include"], [])
        self.assertEqual(await self.repo.delete_tag("b"), 1)
        self.assertEqual(await self.repo.delete_tag("b"), 0)

    async def test_state_words_uploaders(self):
        self.assertIsNone(await self.repo.state_get("k"))
        await self.repo.state_set("k", 5)
        await self.repo.state_set("k", 7)
        self.assertEqual(await self.repo.state_get("k"), "7")
        self.assertTrue(await self.repo.add_word("x"))
        self.assertFalse(await self.repo.add_word("x"))
        self.assertEqual(await self.repo.list_words(), ["x"])
        self.assertTrue(await self.repo.remove_word("x"))
        self.assertTrue(await self.repo.add_uploader("u"))
        self.assertTrue(await self.repo.remove_uploader("u"))

    async def test_stats(self):
        await self.repo.record_decision(1, True)
        await self.repo.record_decision(1, False)
        await self.repo.record_decision(2, True)
        self.assertEqual(await self.repo.get_stats(), {"total": 3, "accepted": 2, "rejected": 1})
        self.assertEqual(await self.repo.get_user_stats(1), {"total": 2, "accepted": 1, "rejected": 1})
        self.assertEqual((await self.repo.top_users(1))[0]["user_id"], 1)

    async def test_review_lifecycle_and_double_click(self):
        kw = dict(image_id=5, uploader="u", description="d", image_url="i", post_url="p", download_url="",
                  thumb_url="", tags=["a", "b"], score=1, risk=0.1)
        self.assertTrue(await self.repo.create_review(**kw))
        self.assertFalse(await self.repo.create_review(**kw))
        await self.repo.attach_message(5, 999)
        self.assertEqual((await self.repo.get_review(999))["status"], "pending")
        self.assertTrue(await self.repo.claim_review(999))
        self.assertFalse(await self.repo.claim_review(999))  # second admin loses the race
        await self.repo.release_review(999)
        self.assertTrue(await self.repo.claim_review(999))
        await self.repo.finish_review(999, "accepted")
        self.assertEqual(await self.repo.pending_count(), 0)

    async def test_recover_after_crash(self):
        kw = dict(uploader="u", description="d", image_url="i", post_url="p", download_url="", thumb_url="",
                  tags=[], score=0, risk=0)
        await self.repo.create_review(image_id=10, **kw)  # stays 'queued' (message never sent)
        await self.repo.create_review(image_id=11, **kw)
        await self.repo.attach_message(11, 77)
        await self.repo.claim_review(77)  # crashed while processing
        await self.repo.state_set("last_id", 12)
        revived, lost = await self.bot_repo.recover_after_crash()
        self.assertEqual((revived, lost), (1, 1))
        self.assertEqual(await self.repo.state_get("last_id"), "9")
        self.assertEqual((await self.repo.get_review(77))["status"], "pending")

    async def test_nb_and_hashes_persist(self):
        await self.repo.nb_learn(["a", "b"], True)
        await self.repo.nb_learn(["a"], False)
        counts, acc, rej = await self.repo.nb_load()
        self.assertEqual(counts["a"], (1, 1))
        self.assertEqual((acc, rej), (1, 1))
        await self.repo.hash_add("00000000000000ff", 1)
        self.assertEqual(await self.repo.hash_all(), [255])

    async def test_transaction_rolls_back(self):
        with self.assertRaises(Exception):
            await self.db.transaction([("INSERT INTO tags (tag_name, tag_type) VALUES (?, ?)", ("z", "include")),
                                       ("INSERT INTO nope VALUES (1)", ())])
        self.assertEqual((await self.repo.get_tags())["include"], [])


def client(responses, **kw):
    s = FakeSession(responses)
    c = DerpiClient(s, user_agent="t", min_interval=0, sleep=no_sleep, **kw)
    return c, s


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_ok_search(self):
        c, s = client([FakeResp(body={"images": [make_img(1)], "total": 1})])
        data = await c.search("safe")
        self.assertEqual(data["total"], 1)
        self.assertEqual(s.calls[0][1]["q"], "safe")

    async def test_403_trips_breaker_and_blocks_further_requests(self):
        c, s = client([FakeResp(403, b"nope", "text/html")])
        with self.assertRaises(ApiBlocked):
            await c.search("safe")
        self.assertFalse(c.available)
        with self.assertRaises(ApiBlocked):
            await c.search("safe")
        self.assertEqual(len(s.calls), 1)  # no hammering while blocked

    async def test_anubis_challenge_with_200_is_detected(self):
        c, _ = client([FakeResp(200, b"<html>Protected by Anubis</html>", "text/html")])
        with self.assertRaises(ApiBlocked) as cm:
            await c.search("safe")
        self.assertIn("Anubis", cm.exception.reason)

    async def test_retry_on_5xx_then_success_and_final_failure(self):
        c, _ = client([FakeResp(502, b"", "text/html"), FakeResp(200, {"images": []})])
        self.assertEqual((await c.search("safe"))["images"], [])
        c, _ = client([FakeResp(500, b"", "text/html")] * 3)
        with self.assertRaises(ApiError):
            await c.search("safe")

    async def test_network_error_and_404_and_bad_shape(self):
        c, _ = client([OSError("boom")] * 3)
        with self.assertRaises(ApiError):
            await c.search("safe")
        c, _ = client([FakeResp(404, b"{}")])
        self.assertIsNone(await c.image(5))
        c, _ = client([FakeResp(200, {"nope": 1})])
        with self.assertRaises(ApiError):
            await c.search("safe")

    async def test_preflight_modes(self):
        newest = make_img(100)
        c, _ = client([FakeResp(body={"images": [newest]}), FakeResp(body={"images": [newest]})])
        pf = await c.preflight()
        self.assertEqual((pf.ok, pf.cursor_mode), (True, "server"))
        c, _ = client([FakeResp(body={"images": [newest]}), FakeResp(body={"images": [make_img(3)]})])
        self.assertEqual((await c.preflight()).cursor_mode, "client")
        c, _ = client([FakeResp(429, b"slow", "text/html", {"Retry-After": "120"})])
        pf = await c.preflight()
        self.assertEqual((pf.ok, pf.state), (False, "blocked"))
        self.assertGreaterEqual(pf.retry_in, 100)

    async def test_key_and_filter_id_are_sent(self):
        c, s = client([FakeResp(body={"images": []})], api_key="K", filter_id="42")
        await c.search("safe")
        self.assertEqual((s.calls[0][1]["key"], s.calls[0][1]["filter_id"]), ("K", "42"))


if __name__ == "__main__":
    unittest.main()
