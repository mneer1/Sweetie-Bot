"""Terminal checkpoints: a numbered line for every startup step, then a cheat sheet."""
from __future__ import annotations

import sys
import time

COMMAND_SHEET = """\
  (كل أمر يعمل بـ ! وبـ / معاً)
  أول خطوة لكل سيرفر  setup #قناة-المراجعة #قناة-النشر (أدمن السيرفر)
  مالك البوت فقط      !backup  !restore  !sync
  مراجعة المحتوى     يتم تلقائياً كل بضع دقائق (أزرار قبول/رفض في قناة الإدارة)
  التاغات            add_tag  block_tag  remove_tag  show_tags  block_bulk  unblock_bulk  include_mode
  فلاتر إضافية       block_word  unblock_word  block_uploader  unblock_uploader  show_rules
  المراجعون          reviewer_add  reviewer_remove  reviewers
  الإحصائيات         stats [@عضو]   risky_tags (يتطلب NB_ENABLED=1)
  الإدارة            status  settings  set <مفتاح> <قيمة>  language en|ar  check_db  test_fetch  clear <1-100>
  عام                legendary  ping  test
"""


class _Console:
    def __init__(self) -> None:
        self.total = 10
        self._n = 0
        self._t0 = time.monotonic()
        self._step_t = self._t0
        self.warnings = 0
        self._utf8 = self._detect_utf8()

    @staticmethod
    def _detect_utf8() -> bool:
        try:
            enc = (getattr(sys.stdout, "encoding", "") or "").lower()
            if "utf" in enc:
                return True
            reconfigure = getattr(sys.stdout, "reconfigure", None)
            if reconfigure:
                reconfigure(encoding="utf-8", errors="replace")
                return True
        except Exception:
            pass
        return False

    def _icon(self, emoji: str, plain: str) -> str:
        return emoji if self._utf8 else plain

    @staticmethod
    def _p(text: str = "") -> None:
        try:
            print(text, flush=True)
        except Exception:
            print(text.encode("ascii", "replace").decode(), flush=True)

    # ------------------------------------------------------------------ API
    def banner(self, version: str) -> None:
        line = "=" * 56
        self._p(line)
        self._p(f"  Sweetie Bot v{version}")
        self._p(line)

    def step(self, title: str) -> None:
        self._n += 1
        self._step_t = time.monotonic()
        self._p(f"\n[{self._n:>2}/{self.total}] {self._icon('⏳', '..')} {title}")

    def ok(self, msg: str = "") -> None:
        took = time.monotonic() - self._step_t
        suffix = f" ({took:.1f}s)" if took >= 0.05 else ""
        self._p(f"       {self._icon('✅', 'OK')} {msg or 'تم'}{suffix}")

    def info(self, msg: str) -> None:
        self._p(f"       {self._icon('•', '-')} {msg}")

    def warn(self, msg: str) -> None:
        self.warnings += 1
        self._p(f"       {self._icon('⚠️', '!!')}  {msg}")

    def fail(self, msg: str) -> None:
        self._p(f"       {self._icon('❌', 'XX')} {msg}")

    def done(self) -> None:
        took = time.monotonic() - self._t0
        line = "=" * 56
        self._p(f"\n{line}")
        state = "جاهز بدون تحذيرات" if not self.warnings else f"جاهز مع {self.warnings} تحذير"
        self._p(f"  {self._icon('🚀', '>>')} Sweetie Bot {state} - استغرق التشغيل {took:.1f}s")
        self._p(line)
        self._p("  ورقة الأوامر السريعة:")
        self._p(COMMAND_SHEET)


console = _Console()
