"""Derpibooru API client.

* serialises requests and keeps >= `min_interval` seconds between them,
* recognises blocking (403/429/Anubis challenge page/non-JSON) and opens a circuit breaker
  with exponential back-off instead of crashing or hammering the site,
* `preflight()` checks access (and `id.gt:` support) once, before anything starts.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

try:
    import aiohttp
except ImportError:  # pragma: no cover
    aiohttp = None

from .filters import RATING_ORDER

BASE_URL = "https://derpibooru.org"
SEARCH_PATH = "/api/v1/json/search/images"
IMAGE_PATH = "/api/v1/json/images/{id}"
_MARKERS = ("anubis", "access denied", "just a moment", "cf-chl", "captcha", "<html", "<!doctype")


class ApiBlocked(Exception):
    """The site refused us (blocked / rate-limited / challenge page)."""

    def __init__(self, reason: str, retry_in: float) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_in = retry_in


class ApiError(Exception):
    """Any other API failure (network, 5xx, malformed answer)."""


@dataclass
class Preflight:
    ok: bool
    state: str  # ok | blocked | error
    detail: str
    latency_ms: int
    cursor_mode: str = "client"  # 'server' => id.gt: works on the server
    retry_in: float = 0.0
    note: str = ""


def _network_errors() -> tuple:
    if aiohttp is not None:
        return (aiohttp.ClientError, asyncio.TimeoutError, OSError)
    return (asyncio.TimeoutError, OSError)


def _retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


class DerpiClient:
    def __init__(self, session, *, user_agent: str, api_key: str = "", filter_id: str = "",
                 min_interval: float = 1.1, base_url: str = BASE_URL, timeout: float = 20.0,
                 clock=time.monotonic, sleep=asyncio.sleep) -> None:
        self.session = session
        self.api_key = api_key
        self.filter_id = filter_id
        self.min_interval = min_interval
        self.base_url = base_url
        self.timeout = timeout
        self._clock = clock
        self._sleep = sleep
        self._headers = {"User-Agent": user_agent, "Accept": "application/json"}
        self._lock = asyncio.Lock()
        self._last_request = -1e9
        self.blocked_until = 0.0
        self.consecutive_blocks = 0
        self.last_block_reason = ""

    @property
    def available(self) -> bool:
        return self._clock() >= self.blocked_until

    @property
    def retry_in(self) -> float:
        return max(0.0, self.blocked_until - self._clock())

    def _trip(self, reason: str, retry_after: float | None) -> float:
        self.consecutive_blocks += 1
        delay = retry_after or min(300 * 2 ** (self.consecutive_blocks - 1), 3600)
        delay = max(30.0, min(float(delay), 3600.0))
        self.blocked_until = self._clock() + delay
        self.last_block_reason = reason
        return delay

    def _params(self, params: dict[str, Any]) -> dict[str, Any]:
        out = dict(params)
        if self.api_key:
            out["key"] = self.api_key
        if self.filter_id:
            out["filter_id"] = self.filter_id
        return out

    async def _get_json(self, path: str, params: dict[str, Any], *, allow_404: bool = False):
        if not self.available:
            raise ApiBlocked(self.last_block_reason or "blocked", self.retry_in)
        async with self._lock:
            wait = self._last_request + self.min_interval - self._clock()
            if wait > 0:
                await self._sleep(wait)
            last_err: Exception | None = None
            for attempt in range(3):
                kwargs: dict[str, Any] = {"params": self._params(params), "headers": self._headers}
                if aiohttp is not None:
                    kwargs["timeout"] = aiohttp.ClientTimeout(total=self.timeout)
                try:
                    async with self.session.get(self.base_url + path, **kwargs) as resp:
                        status = resp.status
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        retry_after = _retry_after(resp.headers.get("Retry-After"))
                        body = await resp.read()
                except _network_errors() as exc:
                    last_err = exc
                    self._last_request = self._clock()
                    await self._sleep(1.5 * (attempt + 1))
                    continue
                self._last_request = self._clock()

                head = body[:2048].decode("utf-8", "ignore").lower()
                is_json = "json" in ctype

                if status == 404:
                    if allow_404:
                        return None
                    raise ApiError("HTTP 404")
                challenge = (not is_json) and any(m in head for m in _MARKERS)
                if status in (403, 429) or challenge or (status == 200 and not is_json):
                    why = "صفحة تحقق/حماية (Anubis)" if challenge else f"HTTP {status}"
                    delay = self._trip(why, retry_after)
                    raise ApiBlocked(why, delay)
                if status >= 500:
                    last_err = ApiError(f"HTTP {status}")
                    await self._sleep(1.5 * (attempt + 1))
                    continue
                if status != 200:
                    raise ApiError(f"HTTP {status}: {head[:120]}")
                try:
                    data = json.loads(body)
                except ValueError:
                    raise ApiError("ردّ JSON غير صالح")
                self.consecutive_blocks = 0
                return data
            raise ApiError(f"فشل الاتصال: {last_err}")

    async def search(self, q: str, *, page: int = 1, per_page: int = 50, sf: str = "created_at",
                     sd: str = "desc") -> dict:
        data = await self._get_json(SEARCH_PATH, {"q": q, "page": page, "per_page": per_page, "sf": sf, "sd": sd})
        if not isinstance(data, dict) or "images" not in data:
            raise ApiError("شكل الردّ غير متوقع (لا يوجد images)")
        return data

    async def image(self, image_id: int) -> dict | None:
        data = await self._get_json(IMAGE_PATH.format(id=int(image_id)), {}, allow_404=True)
        if data is None:
            return None
        return data.get("image") if isinstance(data, dict) else None

    async def preflight(self, base_query: str = "safe") -> Preflight:
        t0 = time.perf_counter()

        def ms() -> int:
            return int((time.perf_counter() - t0) * 1000)

        try:
            data = await self.search(base_query, per_page=1, sd="desc")
        except ApiBlocked as exc:
            return Preflight(False, "blocked", exc.reason, ms(), retry_in=exc.retry_in)
        except ApiError as exc:
            return Preflight(False, "error", str(exc), ms())

        images = data.get("images") or []
        mode, note = "client", ""
        if images:
            newest = int(images[0]["id"])
            try:
                probe = await self.search(f"{base_query},id.gt:{newest - 1}", per_page=5, sd="asc")
                ids = [int(i["id"]) for i in probe.get("images", [])]
                if ids and all(i >= newest for i in ids):
                    mode = "server"
                else:
                    note = "الخادم لم يلتزم بـ id.gt - سيُستخدم وضع المؤشر داخل البوت"
            except (ApiBlocked, ApiError) as exc:
                note = f"تعذّر اختبار id.gt ({exc}) - سيُستخدم وضع المؤشر داخل البوت"
        else:
            note = "الجلب نجح لكن بلا نتائج"
        return Preflight(True, "ok", "الـ API متاح", ms(), cursor_mode=mode, note=note)


# --------------------------------------------------------------- image helpers
_FRACTION = re.compile(r"\.\d+")


def image_tags(img: dict) -> list[str]:
    tags = img.get("tags")
    if isinstance(tags, str):
        tags = tags.split(",")
    return [t.strip().lower() for t in (tags or []) if t and t.strip()]


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(_FRACTION.sub("", value).replace("Z", "+00:00"))
    except ValueError:
        return None


def image_age_minutes(img: dict, now: datetime | None = None) -> float | None:
    created = parse_time(img.get("created_at"))
    if created is None:
        return None
    now = now or datetime.now(timezone.utc)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (now - created).total_seconds() / 60.0


def representations(img: dict) -> dict:
    reps = img.get("representations")
    return reps if isinstance(reps, dict) else {}


def pick_image_url(img: dict) -> str:
    reps = representations(img)
    return reps.get("large") or reps.get("medium") or img.get("view_url") or ""


def thumb_url(img: dict) -> str:
    reps = representations(img)
    return reps.get("thumb") or reps.get("small") or ""


def download_url(img: dict) -> str:
    return img.get("view_url") or representations(img).get("full") or ""


def post_url(image_id: int | str) -> str:
    return f"{BASE_URL}/images/{image_id}"


# ------------------------------------------------------------- query builder
_UNSAFE_TERM = re.compile(r'[(),"\\!|&]')


def server_safe(tag: str) -> bool:
    return bool(tag) and not is_wild(tag) and not _UNSAFE_TERM.search(tag) and not tag.startswith(("-", "+"))


def is_wild(tag: str) -> bool:
    return "*" in tag or "?" in tag


def rating_query(allowed_ratings) -> str:
    """Turn a set of allowed ratings into a Derpibooru query fragment.
    Single value -> 'safe'; multiple -> '(safe || suggestive)'."""
    picked = set(allowed_ratings or ())
    ratings = [r for r in RATING_ORDER if r in picked] or ["safe"]
    if len(ratings) == 1:
        return ratings[0]
    return "(" + " || ".join(ratings) + ")"


def build_server_query(rules, *, last_id: int | None = None, budget: int = 180,
                       priority: dict[str, int] | None = None) -> str:
    """A SHORT hint for the server. Starts with the allowed ratings (+ cursor); then as many
    exclusions as fit in `budget` characters, most-rejected first. Everything that did not fit
    is still enforced client-side by FilterRules.check(), so the length limit cannot break
    filtering."""
    parts = [rating_query(getattr(rules, "allowed_ratings", ("safe",)))]
    if last_id:
        parts.append(f"id.gt:{int(last_id)}")
    used = len(",".join(parts))

    include = [t for t in rules.include.names if server_safe(t)]
    if include and not rules.include.patterns and len(include) == len(rules.include.names):
        if rules.include_mode == "any":
            term = "(" + " || ".join(include) + ")"
            terms = [term]
        else:
            terms = include
        extra = sum(len(t) + 1 for t in terms)
        if used + extra <= budget:
            parts.extend(terms)
            used += extra

    priority = priority or {}
    exclude = [t for t in rules.exclude.names if server_safe(t)]
    exclude.sort(key=lambda t: (-priority.get(t, 0), len(t), t))
    for tag in exclude:
        term = f"-{tag}"
        if used + 1 + len(term) > budget:
            continue
        parts.append(term)
        used += 1 + len(term)
    return ",".join(parts)