"""Delivery policy: what may be queued or published.
Tag storage, parsing and management do not depend on this module."""
from __future__ import annotations

from .filters import RATING_ORDER, RATING_TAGS


def undeliverable(tags, allowed_ratings=("safe",)) -> str | None:
    """أول تصنيف (rating) موجود على الصورة *وغير مسموح* به في `allowed_ratings`.

    لم يعد هناك حظر صلب: كل تصنيف موجود في `ALLOWED_RATINGS` يُعتبر مسموحاً،
    بما في ذلك `suggestive`. القيمة الافتراضية `("safe",)` تحافظ على السلوك القديم
    عند عدم تمرير `allowed_ratings` (توافقية عكسية).
    """
    allowed = {str(r).strip().lower() for r in (allowed_ratings or ("safe",))}
    present = {str(t).strip().lower() for t in tags} & RATING_TAGS
    disallowed = present - allowed
    if not disallowed:
        return None
    for r in RATING_ORDER:  # ترتيب ثابت للرسالة
        if r in disallowed:
            return r
    return min(disallowed)