"""Runtime settings: defaults from Config, overrides stored in the DB and changed with /set."""
from __future__ import annotations

from typing import Any

from .config import RATING_ORDER

# key -> (kind, lo / choices, hi). Help texts live in the locale catalogs: setting.help.<key>
SPEC: dict[str, tuple] = {
    "language": ("choice", ("en", "ar"), None),
    "min_tags": ("int", 0, 100),
    "min_score": ("int", -1000, 1_000_000),
    "delay_minutes": ("int", 0, 1440),
    "include_mode": ("choice", ("any", "all"), None),
    "allowed_ratings": ("csv", RATING_ORDER, None),
    "nb_auto_reject": ("bool", None, None),
    "nb_threshold": ("float", 0.5, 0.9999),
}
NB_KEYS = frozenset({"nb_auto_reject", "nb_threshold"})


class SettingError(ValueError):
    """Carries a translation key + params so the caller can answer in the server's language."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def visible_keys(cfg) -> list[str]:
    """Learning-related settings are hidden while the learning feature is disabled."""
    return [k for k in SPEC if cfg.nb_enabled or k not in NB_KEYS]


def parse_value(key: str, raw: str) -> Any:
    if key not in SPEC:
        raise SettingError("setting.err.unknown", keys=", ".join(SPEC))
    kind, lo, hi = SPEC[key]
    raw = raw.strip().lower()
    try:
        if kind in ("int", "float"):
            value = int(raw) if kind == "int" else float(raw)
            if not lo <= value <= hi:
                raise SettingError("setting.err.range", lo=lo, hi=hi)
            return value
    except ValueError as exc:
        if isinstance(exc, SettingError):
            raise
        raise SettingError("setting.err.number")
    if kind == "bool":
        if raw in {"1", "true", "on", "yes", "نعم", "تشغيل"}:
            return True
        if raw in {"0", "false", "off", "no", "لا", "ايقاف", "إيقاف"}:
            return False
        raise SettingError("setting.err.bool")
    if kind == "csv":
        picked = {v.strip() for v in raw.split(",") if v.strip()}
        if not picked or not picked <= set(lo):
            raise SettingError("setting.err.choice", options=", ".join(lo))
        return ",".join(sorted(picked))
    if kind == "choice":
        if raw not in lo:
            raise SettingError("setting.err.choice", options=", ".join(lo))
        return raw
    raise SettingError("setting.err.unknown", keys=", ".join(SPEC))


class RuntimeSettings:
    def __init__(self, cfg, repo) -> None:
        self._repo = repo
        self.values: dict[str, Any] = {
            "language": cfg.default_language,
            "min_tags": cfg.min_tags,
            "min_score": cfg.min_score,
            "delay_minutes": cfg.delay_minutes,
            "include_mode": cfg.include_mode,
            "allowed_ratings": ",".join(cfg.allowed_ratings),
            "nb_auto_reject": cfg.nb_auto_reject,
            "nb_threshold": cfg.nb_threshold,
        }

    async def load(self) -> None:
        for key in SPEC:
            stored = await self._repo.state_get(f"setting:{key}")
            if stored is None:
                continue
            try:
                self.values[key] = parse_value(key, stored)
            except ValueError:
                pass

    async def set(self, key: str, raw: str) -> Any:
        value = parse_value(key, raw)
        self.values[key] = value
        await self._repo.state_set(f"setting:{key}", "on" if value is True else "off" if value is False else value)
        return value

    @property
    def allowed_ratings_tuple(self) -> tuple:
        raw = self.values.get("allowed_ratings", "safe")
        return tuple(x for x in raw.split(",") if x)

    def __getattr__(self, name: str) -> Any:
        values = self.__dict__.get("values", {})
        if name in values:
            return values[name]
        raise AttributeError(name)