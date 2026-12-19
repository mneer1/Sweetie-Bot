import time
import unittest

import _setup  # noqa: F401
from helpers import make_img
from sweetie.bayes import NaiveBayes
from sweetie.derpibooru import build_server_query, image_age_minutes
from sweetie.filters import FilterRules


class FilterTests(unittest.TestCase):
    def rules(self, **kw):
        base = dict(include=[], exclude=[], words=[], uploaders=[], min_tags=2)
        base.update(kw)
        return FilterRules(**base)

    def test_basic_pass_and_rating(self):
        r = self.rules()
        self.assertTrue(r.check(make_img(1)).ok)
        self.assertEqual(r.check(make_img(1, tags=("explicit", "a", "b"))).reason, "rating")
        self.assertEqual(r.check(make_img(1, tags=("safe", "grimdark", "b"))).reason, "rating")

    def test_blocked_exact_and_wildcard(self):
        r = self.rules(exclude=["gore", "blood*", "artist:bad?"])
        self.assertEqual(r.check(make_img(1, tags=("safe", "gore", "x"))).detail, "gore")
        self.assertEqual(r.check(make_img(1, tags=("safe", "bloodshed", "x"))).reason, "blocked_tag")
        self.assertEqual(r.check(make_img(1, tags=("safe", "artist:bad1", "x"))).reason, "blocked_tag")
        self.assertTrue(r.check(make_img(1, tags=("safe", "flood", "x"))).ok)

    def test_safe_cannot_be_excluded_or_optional(self):
        r = self.rules(include=["safe", "twilight sparkle"], exclude=["safe"])
        self.assertEqual(r.counts()["include"], 1)
        self.assertEqual(r.counts()["exclude"], 0)
        self.assertTrue(r.check(make_img(1)).ok)

    def test_include_modes(self):
        any_r = self.rules(include=["a", "b"], include_mode="any")
        all_r = self.rules(include=["a", "b"], include_mode="all")
        t = ("safe", "a", "zz")
        self.assertTrue(any_r.check(make_img(1, tags=t)).ok)
        self.assertEqual(all_r.check(make_img(1, tags=t)).reason, "missing_include")
        self.assertTrue(all_r.check(make_img(1, tags=("safe", "a", "b"))).ok)

    def test_min_tags_score_words_uploader_hidden(self):
        r = self.rules(min_tags=5, words=["nsfw"], uploaders=["Bob"], min_score=5)
        self.assertEqual(r.check(make_img(1)).reason, "min_tags")
        r = self.rules(words=["nsfw"], uploaders=["bad"], min_score=5)
        self.assertEqual(r.check(make_img(1, description="very NSFW")).reason, "word")
        self.assertEqual(r.check(make_img(1, uploader="BAD")).reason, "uploader")
        self.assertEqual(r.check(make_img(1, score=1)).reason, "score")
        self.assertEqual(r.check(make_img(1, duplicate_of=5)).reason, "hidden")

    def test_huge_blocklist_is_fast(self):
        r = self.rules(exclude=[f"tag{i}" for i in range(5000)] + ["bl*"])
        imgs = [make_img(i, tags=("safe",) + tuple(f"ok{j}" for j in range(30))) for i in range(500)]
        t = time.perf_counter()
        ok = sum(r.check(i).ok for i in imgs)
        self.assertEqual(ok, 500)
        self.assertLess(time.perf_counter() - t, 0.5)


class QueryTests(unittest.TestCase):
    def test_query_never_exceeds_budget_and_is_prioritised(self):
        names = [f"blocked tag number {i}" for i in range(2000)] + ["gore"]
        r = FilterRules(exclude=names)
        q = build_server_query(r, last_id=123, budget=180, priority={"gore": 50})
        self.assertLessEqual(len(q), 180)
        self.assertTrue(q.startswith("safe,id.gt:123"))
        self.assertIn("-gore", q)

    def test_unsafe_and_wildcard_tags_stay_client_side(self):
        r = FilterRules(exclude=["a,b", "x*", "(weird)", "fine"])
        q = build_server_query(r)
        self.assertEqual(q, "safe,-fine")

    def test_include_any_group(self):
        r = FilterRules(include=["a", "b"], include_mode="any")
        self.assertIn("(a || b)", build_server_query(r))
        r = FilterRules(include=["a", "b"], include_mode="all")
        self.assertIn("a,b", build_server_query(r))

    def test_age(self):
        self.assertAlmostEqual(image_age_minutes(make_img(1, age=30)), 30, delta=1)
        self.assertIsNone(image_age_minutes({"created_at": "garbage"}))


class BayesTests(unittest.TestCase):
    def test_learns_to_flag_risky_tag(self):
        nb = NaiveBayes()
        for _ in range(30):
            nb.learn(["safe", "pony", "cute"], True)
        for _ in range(30):
            nb.learn(["safe", "pony", "spooky"], False)
        self.assertTrue(nb.ready(50))
        self.assertGreater(nb.risk(["safe", "pony", "spooky"]), 0.95)
        self.assertLess(nb.risk(["safe", "pony", "cute"]), 0.05)
        self.assertEqual(nb.top_risky(1)[0][0], "spooky")

    def test_unknown_tags_are_neutral_and_empty_model_is_zero(self):
        nb = NaiveBayes()
        self.assertEqual(nb.risk(["x"]), 0.0)
        nb.learn(["a"], True)
        nb.learn(["b"], False)
        self.assertAlmostEqual(nb.risk(["never-seen"]), 0.5, delta=0.01)
        self.assertFalse(nb.ready(100))


if __name__ == "__main__":
    unittest.main()
