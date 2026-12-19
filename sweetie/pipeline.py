"""One fetch cycle, independent of Discord (so it can be tested offline).

new images (cursor) -> age gate -> FilterRules (tags in memory) -> dedupe ->
Naive-Bayes risk -> perceptual-hash blocklist -> handler (sends to the admin channel)."""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from .derpibooru import build_server_query, image_age_minutes, image_tags, thumb_url
from .imagehash import dhash_bytes


@dataclass
class Candidate:
    img: dict
    tags: list[str]
    risk: float
    hash_value: int | None = None


@dataclass
class CycleStats:
    fetched: int = 0
    delivered: int = 0
    duplicates: int = 0
    waiting: int = 0
    auto_rejected: int = 0
    hash_rejected: int = 0
    errors: int = 0
    capped: bool = False
    initialized: int = 0
    skipped: str = ""
    filtered: Counter = field(default_factory=Counter)

    def summary(self) -> str:
        if self.skipped:
            return f"تخطّي الدورة ({self.skipped})"
        if self.initialized:
            return f"تهيئة المؤشر عند الصورة {self.initialized} (لن تُرسل الصور القديمة)"
        filt = sum(self.filtered.values())
        parts = [f"جُلبت {self.fetched}", f"أُرسلت للمراجعة {self.delivered}", f"فُلترت {filt}"]
        if self.auto_rejected:
            parts.append(f"رفض تلقائي {self.auto_rejected}")
        if self.hash_rejected:
            parts.append(f"مكررة من مرفوضة {self.hash_rejected}")
        if self.waiting:
            parts.append(f"بانتظار النضج {self.waiting}")
        if self.duplicates:
            parts.append(f"مكررة {self.duplicates}")
        if self.capped:
            parts.append("بلغت حد الدورة")
        if self.errors:
            parts.append(f"أخطاء {self.errors}")
        if filt:
            reasons = ", ".join(f"{k}:{v}" for k, v in self.filtered.most_common(4))
            parts.append(f"[{reasons}]")
        return " | ".join(parts)


Handler = Callable[[Candidate], Awaitable[bool]]
FetchBytes = Callable[[str], Awaitable[bytes | None]]


class Pipeline:
    def __init__(self, *, cfg, repo, client, rules_store, settings, nb, hashes,
                 fetch_bytes: FetchBytes | None = None, now=None) -> None:
        self.cfg = cfg
        self.repo = repo
        self.client = client
        self.rules_store = rules_store
        self.settings = settings
        self.nb = nb
        self.hashes = hashes
        self.fetch_bytes = fetch_bytes
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.cursor_mode = "client"
        self.filter_totals: Counter = Counter()
        self.last_stats: CycleStats | None = None
        self.last_run: datetime | None = None

    async def _newest_id(self) -> int:
        data = await self.client.search("safe", per_page=1, sd="desc")
        images = data.get("images") or []
        return int(images[0]["id"]) if images else 0

    async def _hash_check(self, img: dict) -> tuple[int | None, bool]:
        if not (self.fetch_bytes and self.hashes.enabled and len(self.hashes)):
            return None, False
        url = thumb_url(img)
        if not url:
            return None, False
        data = await self.fetch_bytes(url)
        if not data:
            return None, False
        value = await asyncio.to_thread(dhash_bytes, data)
        if value is None:
            return None, False
        return value, self.hashes.find(value, self.cfg.hash_distance) is not None

    def _count(self, st: CycleStats, reason: str) -> None:
        st.filtered[reason] += 1
        self.filter_totals[reason] += 1

    async def run_cycle(self, handler: Handler) -> CycleStats:
        st = CycleStats()
        self.last_stats, self.last_run = st, self._now()
        if not self.client.available:
            st.skipped = f"الموقع يحظر الطلبات، إعادة المحاولة بعد {int(self.client.retry_in)}ث"
            return st

        await self.rules_store.reload()
        rules = self.rules_store.rules
        last_id = int(await self.repo.state_get("last_id", "0") or 0)
        if last_id <= 0:
            newest = await self._newest_id()
            if newest:
                await self.repo.state_set("last_id", newest)
                st.initialized = newest
            return st

        delay = float(self.settings.delay_minutes)
        server = self.cursor_mode == "server"
        persisted = last_id
        stop = False
        try:
            for _ in range(self.cfg.max_pages if server else 1):
                q = build_server_query(
                    rules,
                    last_id=last_id if server else None,
                    budget=self.cfg.query_budget,
                    priority=self.nb.rejected_counts(),
                )
                data = await self.client.search(q, per_page=self.cfg.per_page, sd="asc" if server else "desc")
                raw = data.get("images") or []
                st.fetched += len(raw)
                fresh = sorted(
                    (i for i in raw if isinstance(i, dict) and str(i.get("id", "")).isdigit() and int(i["id"]) > last_id),
                    key=lambda i: int(i["id"]),
                )
                if not fresh:
                    break

                for img in fresh:
                    iid = int(img["id"])
                    age = image_age_minutes(img, self._now())
                    if age is not None and age < delay:
                        st.waiting += 1
                        stop = True
                        break

                    verdict = rules.check(img)
                    if not verdict.ok:
                        self._count(st, verdict.reason)
                        last_id = iid
                        continue

                    if await self.repo.review_exists(iid):
                        st.duplicates += 1
                        last_id = iid
                        continue

                    tags = image_tags(img)
                    risk = self.nb.risk(tags)
                    if (self.settings.nb_auto_reject and self.nb.ready(self.cfg.nb_min_samples)
                            and risk >= self.settings.nb_threshold):
                        st.auto_rejected += 1
                        self.filter_totals["nb_risk"] += 1
                        last_id = iid
                        continue

                    hash_value, similar = await self._hash_check(img)
                    if similar:
                        st.hash_rejected += 1
                        self.filter_totals["hash_match"] += 1
                        last_id = iid
                        continue

                    if st.delivered >= self.cfg.max_reviews_per_cycle:
                        st.capped = True
                        stop = True
                        break

                    if not await handler(Candidate(img, tags, risk, hash_value)):
                        st.errors += 1
                        stop = True
                        break
                    st.delivered += 1
                    last_id = iid
                    await self.repo.state_set("last_id", last_id)
                    persisted = last_id

                if last_id != persisted:
                    await self.repo.state_set("last_id", last_id)
                    persisted = last_id
                if stop or len(raw) < self.cfg.per_page:
                    break
        finally:
            if last_id != persisted:
                await self.repo.state_set("last_id", last_id)
        return st
