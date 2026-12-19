"""Runtime settings: defaults from Config, overrides stored in the DB and changed with !set."""
from __future__ import annotations

from typing import Any

# key -> (kind, lo/choices, hi, help)
SPEC: dict[str, tuple] = {
    "min_tags": ("int", 0, 100, "أقل عدد تاغات تقبله الصورة (قلة التاغات = صورة غير مراجَعة)"),
    "min_score": ("int", -1000, 1_000_000, "أقل score مقبول"),
    "delay_minutes": ("int", 0, 1440, "انتظار الصورة هذه المدة قبل عرضها لتصحيح المجتمع تاغاتها"),
    "include_mode": ("choice", ("any", "all"), None, "أي واحد من التاغات المطلوبة (any) أم كلها (all)"),
    "nb_auto_reject": ("bool", None, None, "رفض تلقائي للصور شديدة الخطورة بعد أن يتعلم البوت"),
    "nb_threshold": ("float", 0.5, 0.9999, "عتبة الرفض التلقائي (احتمال الرفض)"),
}


def parse_value(key: str, raw: str) -> Any:
    if key not in SPEC:
        raise ValueError(f"مفتاح غير معروف. المتاح: {', '.join(SPEC)}")
    kind, lo, hi, _ = SPEC[key]
    raw = raw.strip().lower()
    if kind == "int":
        value = int(raw)
        if not lo <= value <= hi:
            raise ValueError(f"القيمة يجب أن تكون بين {lo} و{hi}")
        return value
    if kind == "float":
        value = float(raw)
        if not lo <= value <= hi:
            raise ValueError(f"القيمة يجب أن تكون بين {lo} و{hi}")
        return value
    if kind == "bool":
        if raw in {"1", "true", "on", "yes", "نعم", "تشغيل"}:
            return True
        if raw in {"0", "false", "off", "no", "لا", "ايقاف", "إيقاف"}:
            return False
        raise ValueError("استخدم on أو off")
    if kind == "choice":
        if raw not in lo:
            raise ValueError(f"الخيارات: {', '.join(lo)}")
        return raw
    raise ValueError("نوع غير مدعوم")


class RuntimeSettings:
    def __init__(self, cfg, repo) -> None:
        self._repo = repo
        self.values: dict[str, Any] = {
            "min_tags": cfg.min_tags,
            "min_score": cfg.min_score,
            "delay_minutes": cfg.delay_minutes,
            "include_mode": cfg.include_mode,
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

    def __getattr__(self, name: str) -> Any:
        values = self.__dict__.get("values", {})
        if name in values:
            return values[name]
        raise AttributeError(name)
