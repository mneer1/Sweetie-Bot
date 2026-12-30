"""Delivery policy: what may be queued or published.
Tag storage, parsing and management do not depend on this module."""
from __future__ import annotations

UNDELIVERABLE_RATINGS = frozenset({"suggestive", "questionable", "explicit"})


def undeliverable(tags) -> str | None:
    """The rating that stops delivery, or None."""
    hit = UNDELIVERABLE_RATINGS & {str(t).strip().lower() for t in tags}
    return min(hit) if hit else None
