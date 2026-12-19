"""Configuration: environment variables (optionally from a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

# القيمة القديمة المكتوبة في config.py - تبقى كافتراضي، ويمكن تغييرها بالمتغير ADMIN_CHANNEL_ID
DEFAULT_ADMIN_CHANNEL_ID = 1516219570694652006


def load_dotenv(path: str = ".env") -> None:
    """Tiny .env loader (no dependency). Never overrides real environment variables."""
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, default=str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(_env(name, default=str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    raw = _env(name, default="1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on", "y"}


@dataclass(frozen=True)
class Config:
    # Discord
    token: str
    webhook_url: str
    admin_channel_id: int
    prefix: str
    # Database
    mysql_host: str
    mysql_port: int
    mysql_user: str
    mysql_password: str
    mysql_db: str
    sqlite_path: str
    # Derpibooru
    contact: str
    api_key: str
    filter_id: str
    # Fetch loop
    fetch_interval_min: float
    per_page: int
    max_pages: int
    max_reviews_per_cycle: int
    query_budget: int
    # Default filter settings (can be changed live with !set)
    min_tags: int
    min_score: int
    delay_minutes: int
    include_mode: str
    nb_auto_reject: bool
    nb_threshold: float
    # Learning / hashing
    nb_min_samples: int
    hash_distance: int
    # Legendary
    legendary_max_rank: int

    @property
    def db_backend(self) -> str:
        return "mysql" if (self.mysql_host and self.mysql_user and self.mysql_db) else "sqlite"

    @property
    def on_railway(self) -> bool:
        return bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_PROJECT_ID"))

    @property
    def user_agent(self) -> str:
        from . import __version__

        return f"SweetieBot/{__version__} (Discord review bot; contact: {self.contact})"

    @classmethod
    def load(cls) -> "Config":
        load_dotenv()
        host = _env("MYSQLHOST")
        port = _int("MYSQLPORT", 3306)
        user = _env("MYSQLUSER")
        password = _env("MYSQLPASSWORD")
        db = _env("MYSQLDATABASE")
        url = _env("MYSQL_URL", "DATABASE_URL")
        if url.startswith("mysql") and not (host and user and db):
            u = urlparse(url)
            host, port = u.hostname or "", u.port or 3306
            user, password = unquote(u.username or ""), unquote(u.password or "")
            db = (u.path or "").lstrip("/")

        include_mode = _env("INCLUDE_MODE", default="any").lower()
        if include_mode not in {"any", "all"}:
            include_mode = "any"

        return cls(
            token=_env("DISCORD_BOT_TOKEN", "DISCORD_TOKEN", "TOKEN"),
            webhook_url=_env("WEBHOOK_URL"),
            admin_channel_id=_int("ADMIN_CHANNEL_ID", DEFAULT_ADMIN_CHANNEL_ID),
            prefix=_env("COMMAND_PREFIX", default="!"),
            mysql_host=host,
            mysql_port=port,
            mysql_user=user,
            mysql_password=password,
            mysql_db=db,
            sqlite_path=_env("SQLITE_PATH", default="data/sweetie.db"),
            contact=_env("BOT_CONTACT", default="unknown"),
            api_key=_env("DERPIBOORU_API_KEY"),
            filter_id=_env("DERPIBOORU_FILTER_ID"),
            fetch_interval_min=max(1.0, _float("FETCH_INTERVAL_MIN", 5.0)),
            per_page=min(50, max(5, _int("FETCH_PER_PAGE", 50))),
            max_pages=min(10, max(1, _int("FETCH_MAX_PAGES", 3))),
            max_reviews_per_cycle=max(1, _int("MAX_REVIEWS_PER_CYCLE", 10)),
            query_budget=min(240, max(60, _int("QUERY_BUDGET", 180))),
            min_tags=max(0, _int("MIN_TAGS", 6)),
            min_score=_int("MIN_SCORE", 0),
            delay_minutes=max(0, _int("DELAY_MINUTES", 15)),
            include_mode=include_mode,
            nb_auto_reject=_bool("NB_AUTO_REJECT", True),
            nb_threshold=min(0.9999, max(0.5, _float("NB_THRESHOLD", 0.985))),
            nb_min_samples=max(20, _int("NB_MIN_SAMPLES", 100)),
            hash_distance=min(16, max(0, _int("HASH_DISTANCE", 4))),
            legendary_max_rank=min(10000, max(50, _int("LEGENDARY_MAX_RANK", 5000))),
        )

    def problems(self) -> list[tuple[str, str]]:
        """(level, message) pairs - level is 'fatal' or 'warn'."""
        out: list[tuple[str, str]] = []
        if not self.token:
            out.append(("fatal", "متغير DISCORD_BOT_TOKEN غير موجود. أضفه في Railway (Variables) أو في ملف .env"))
        if not self.webhook_url:
            out.append(("warn", "WEBHOOK_URL غير موجود: لن يستطيع البوت نشر الصور المقبولة، وسيتوقف الجلب"))
        elif "/api/webhooks/" not in self.webhook_url:
            out.append(("warn", "WEBHOOK_URL لا يبدو رابط Webhook صحيحاً من Discord"))
        if self.admin_channel_id <= 0:
            out.append(("warn", "ADMIN_CHANNEL_ID غير صالح"))
        if self.contact == "unknown":
            out.append(("warn", "BOT_CONTACT غير مضبوط (بريد/اسم للتواصل داخل User-Agent). يُنصح به لتقليل احتمال الحظر"))
        return out
