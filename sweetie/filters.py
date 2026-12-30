"""Filtering: every blocked tag is compared against each post's tag set *in memory*.
Nothing here is limited by URL length - the server query only carries a short hint."""
from __future__ import annotations

import re
from dataclasses import dataclass

RATING_ORDER = ("safe", "suggestive", "questionable", "explicit",
                "semi-grimdark", "grimdark", "grotesque")
RATING_TAGS = frozenset(RATING_ORDER)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str = ""
    detail: str = ""


OK = Verdict(True)


def is_wildcard(name: str) -> bool:
    return "*" in name or "?" in name


def _wild_regex(pattern: str) -> re.Pattern:
    return re.compile(re.escape(pattern).replace(r"\*", ".*").replace(r"\?", "."))


def normalize_tags(names) -> list[str]:
    """'Twilight_Sparkle, rarity' -> ['twilight sparkle', 'rarity'] (Derpibooru tags use spaces)."""
    out = []
    for raw in names:
        for part in str(raw or "").split(","):
            tag = " ".join(part.split()).lower()
            if ":" not in tag:
                tag = " ".join(tag.replace("_", " ").split())
            if tag:
                out.append(tag)
    return out


class TagMatcher:
    """Exact names go in a frozenset (O(1)); wildcard names (e.g. 'gore*') become regexes."""

    __slots__ = ("exact", "patterns", "names")

    def __init__(self, names) -> None:
        names = sorted({n for n in names if n})
        self.names = tuple(names)
        self.exact = frozenset(n for n in names if not is_wildcard(n))
        self.patterns = tuple((n, _wild_regex(n)) for n in names if is_wildcard(n))

    def __bool__(self) -> bool:
        return bool(self.exact or self.patterns)

    def first_match(self, tags: frozenset[str]) -> str | None:
        hit = self.exact & tags
        if hit:
            return min(hit)
        for _, rx in self.patterns:
            for tag in tags:
                if rx.fullmatch(tag):
                    return tag
        return None


class FilterRules:
    """Immutable snapshot of all rules. `check()` is pure CPU and takes microseconds."""

    def __init__(self, include=(), exclude=(), words=(), uploaders=(), *,
                 include_mode: str = "any", min_tags: int = 0, min_score: int = 0,
                 allowed_ratings=("safe",)) -> None:
        include = [t for t in normalize_tags(include) if t != "safe"]  # safe is controlled via allowed_ratings
        exclude = [t for t in normalize_tags(exclude) if t != "safe"]
        self.include = TagMatcher(include)
        self.exclude = TagMatcher(exclude)
        self.include_mode = include_mode if include_mode in {"any", "all"} else "any"
        self.min_tags = int(min_tags)
        self.min_score = int(min_score)
        picked = {r for r in (allowed_ratings or ()) if r in RATING_TAGS}
        self.allowed_ratings = tuple(r for r in RATING_ORDER if r in picked) or ("safe",)
        self.uploaders = frozenset(u.lower() for u in uploaders if u)
        self.words = tuple(sorted({w.lower() for w in words if w}))
        self._words_rx = (
            re.compile("|".join(re.escape(w) for w in sorted(self.words, key=len, reverse=True)), re.IGNORECASE)
            if self.words
            else None
        )
        self._include_all = [(n, _wild_regex(n) if is_wildcard(n) else None) for n in self.include.names]

    def counts(self) -> dict[str, int]:
        return {
            "include": len(self.include.names),
            "exclude": len(self.exclude.names),
            "words": len(self.words),
            "uploaders": len(self.uploaders),
        }

    def check(self, img: dict) -> Verdict:
        if img.get("hidden_from_users") or img.get("deletion_reason") or img.get("duplicate_of"):
            return Verdict(False, "hidden")

        tags = _tag_set(img)

        ratings = tags & RATING_TAGS
        if not ratings:
            return Verdict(False, "rating", "no rating tag")
        disallowed = ratings - set(self.allowed_ratings)
        if disallowed:
            return Verdict(False, "rating", min(disallowed))

        score = img.get("score")
        if isinstance(score, (int, float)) and score < self.min_score:
            return Verdict(False, "score", str(score))

        if len(tags) < self.min_tags:
            return Verdict(False, "min_tags", str(len(tags)))

        hit = self.exclude.first_match(tags)
        if hit:
            return Verdict(False, "blocked_tag", hit)

        if self.include:
            if self.include_mode == "any":
                if self.include.first_match(tags) is None:
                    return Verdict(False, "missing_include")
            else:
                for name, rx in self._include_all:
                    present = any(rx.fullmatch(t) for t in tags) if rx else name in tags
                    if not present:
                        return Verdict(False, "missing_include", name)

        uploader = (img.get("uploader") or "").lower()
        if uploader and uploader in self.uploaders:
            return Verdict(False, "uploader", uploader)

        if self._words_rx is not None:
            desc = img.get("description") or ""
            m = self._words_rx.search(desc)
            if m:
                return Verdict(False, "word", m.group(0).lower())

        return OK


def _tag_set(img: dict) -> frozenset[str]:
    tags = img.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    return frozenset(t.strip().lower() for t in (tags or []) if t and t.strip())


class RulesStore:
    """Holds the current FilterRules; reloaded from the DB (cheap) before every fetch cycle
    and right after any tag command, so the website and the bot always agree."""

    def __init__(self, repo, settings) -> None:
        self._repo = repo
        self._settings = settings
        self.rules = FilterRules()
        self.version = 0

    async def reload(self) -> FilterRules:
        tags = await self._repo.get_tags()
        words = await self._repo.list_words()
        uploaders = await self._repo.list_uploaders()
        self.rules = FilterRules(
            tags["include"],
            tags["exclude"],
            words,
            uploaders,
            include_mode=self._settings.include_mode,
            min_tags=self._settings.min_tags,
            min_score=self._settings.min_score,
            allowed_ratings=self._settings.allowed_ratings_tuple,
        )
        self.version += 1
        return self.rules