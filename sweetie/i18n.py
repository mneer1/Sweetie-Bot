"""Tiny translation layer: JSON catalogs in sweetie/locales/, English by default."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

LANGS = ("en", "ar")
DEFAULT = "en"
_DIR = Path(__file__).parent / "locales"


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, str]:
    return json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def t(lang: str, key: str, /, **kw) -> str:
    """Translate `key` into `lang`, falling back to English, then to the key itself."""
    for code in (lang if lang in LANGS else DEFAULT, DEFAULT):
        text = catalog(code).get(key)
        if text is not None:
            try:
                return text.format(**kw)
            except (KeyError, IndexError, ValueError):
                return text
    return key
