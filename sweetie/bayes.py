"""A tiny Naive Bayes over tags, learned from the admins' accept/reject decisions.
Pure Python, a few KB of RAM, no libraries - so nothing to download."""
from __future__ import annotations

import math


class NaiveBayes:
    def __init__(self, alpha: float = 1.0, top_k: int = 6, min_evidence: int = 3) -> None:
        self.alpha = alpha
        self.top_k = top_k
        self.min_evidence = min_evidence
        self.counts: dict[str, list[int]] = {}  # tag -> [accepted, rejected]
        self.n_acc = 0
        self.n_rej = 0

    # --------------------------------------------------------------- loading
    def load(self, counts: dict[str, tuple[int, int]], n_acc: int, n_rej: int) -> None:
        self.counts = {t: [a, r] for t, (a, r) in counts.items()}
        self.n_acc, self.n_rej = n_acc, n_rej

    def learn(self, tags, accepted: bool) -> None:
        for tag in set(tags):
            slot = self.counts.setdefault(tag, [0, 0])
            slot[0 if accepted else 1] += 1
        if accepted:
            self.n_acc += 1
        else:
            self.n_rej += 1

    # ------------------------------------------------------------- inference
    @property
    def samples(self) -> int:
        return self.n_acc + self.n_rej

    def ready(self, min_samples: int, min_per_class: int = 15) -> bool:
        return self.samples >= min_samples and self.n_acc >= min_per_class and self.n_rej >= min_per_class

    def _llr(self, tag: str) -> float | None:
        slot = self.counts.get(tag)
        if not slot or slot[0] + slot[1] < self.min_evidence:
            return None
        a, r = slot
        p_rej = (r + self.alpha) / (self.n_rej + 2 * self.alpha)
        p_acc = (a + self.alpha) / (self.n_acc + 2 * self.alpha)
        return math.log(p_rej) - math.log(p_acc)

    def risk(self, tags) -> float:
        """Probability (0..1) that admins would reject a post with these tags.
        Only the `top_k` most informative tags vote, which keeps Naive Bayes from becoming overconfident."""
        if self.samples == 0:
            return 0.0
        prior = math.log((self.n_rej + self.alpha) / (self.n_acc + self.alpha))
        votes = [v for v in (self._llr(t) for t in set(tags)) if v is not None]
        votes.sort(key=abs, reverse=True)
        score = max(-50.0, min(50.0, prior + sum(votes[: self.top_k])))
        return 1.0 / (1.0 + math.exp(-score))

    def rejected_counts(self) -> dict[str, int]:
        return {t: v[1] for t, v in self.counts.items() if v[1]}

    def top_risky(self, n: int = 15) -> list[tuple[str, float, int, int]]:
        rows = []
        for tag in self.counts:
            llr = self._llr(tag)
            if llr is not None and llr > 0:
                a, r = self.counts[tag]
                rows.append((tag, llr, a, r))
        rows.sort(key=lambda x: x[1], reverse=True)
        return rows[:n]
