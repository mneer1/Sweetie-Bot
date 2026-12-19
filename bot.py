"""Sweetie Bot v2 - entry point.   python bot.py"""
import logging
import sys

from sweetie import __version__
from sweetie.config import Config
from sweetie.console import console


def main() -> None:
    console.banner(__version__)

    console.step("قراءة الإعدادات والمتغيرات")
    cfg = Config.load()
    fatal = False
    for level, message in cfg.problems():
        if level == "fatal":
            fatal = True
            console.fail(message)
        else:
            console.warn(message)
    if fatal:
        sys.exit(1)
    console.ok(f"قاعدة البيانات: {cfg.db_backend} · البادئة: {cfg.prefix} · الجلب كل {cfg.fetch_interval_min:g} دقيقة")

    console.step("فحص المكتبات (تثبيت تلقائي عند الحاجة)")
    from sweetie.bootstrap import ensure_dependencies

    ensure_dependencies(console, needs_mysql=cfg.db_backend == "mysql")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("discord.http").setLevel(logging.WARNING)

    from sweetie.app import run

    run(cfg)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nتم الإيقاف.")
