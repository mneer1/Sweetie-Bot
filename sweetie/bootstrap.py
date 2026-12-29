"""First-boot dependency installer. Uses only the standard library."""
from __future__ import annotations

import importlib
import importlib.util
import os
import subprocess
import sys

# module name -> (pip spec, required?)
_PACKAGES = {
    "discord": ("discord.py>=2.3", True),
    "aiohttp": ("aiohttp>=3.9", True),
    "aiomysql": ("aiomysql>=0.2.0", None),  # required only when MySQL is configured
    "PIL": ("Pillow>=10.0", False),  # optional: image-hash blocklist
}


def _missing(needs_mysql: bool) -> list[tuple[str, str, bool]]:
    out = []
    for module, (spec, required) in _PACKAGES.items():
        if importlib.util.find_spec(module) is not None:
            continue
        if required is None:
            required = needs_mysql
            if not needs_mysql:
                continue
        out.append((module, spec, bool(required)))
    return out


def _pip_install(specs: list[str]) -> bool:
    base = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q"]
    for extra in ([], ["--break-system-packages"]):
        try:
            result = subprocess.run(base + extra + specs, capture_output=True, text=True, timeout=600)
        except Exception:
            continue
        if result.returncode == 0:
            return True
    return False


def ensure_dependencies(console, needs_mysql: bool) -> None:
    missing = _missing(needs_mysql)
    if not missing:
        console.ok("كل المكتبات موجودة")
        return

    if os.getenv("SWEETIE_NO_AUTOINSTALL") == "1":
        console.warn("التثبيت التلقائي معطّل (SWEETIE_NO_AUTOINSTALL=1)")
    else:
        names = ", ".join(spec for _, spec, _ in missing)
        console.info(f"مكتبات ناقصة، جاري تثبيتها تلقائياً: {names}")
        # try one by one-batch first, then individually so one failure doesn't block the rest
        if not _pip_install([spec for _, spec, _ in missing]):
            for _, spec, _ in missing:
                _pip_install([spec])
        importlib.invalidate_caches()

    still = _missing(needs_mysql)
    fatal = [m for m in still if m[2]]
    for module, spec, required in still:
        if not required:
            console.warn(f"المكتبة الاختيارية {spec} غير متاحة - سيتم تعطيل الميزة المرتبطة بها فقط")
    if fatal:
        for module, spec, _ in fatal:
            console.fail(f"تعذّر تثبيت {spec}")
        console.info("ثبّتها يدوياً:  pip install -r requirements.txt")
        raise SystemExit(1)
    console.ok("تم تثبيت/التحقق من المكتبات")
