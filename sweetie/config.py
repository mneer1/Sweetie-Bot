"""Configuration: environment variables (optionally from a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from .filters import RATING_ORDER

DEFAULT_ADMIN_CHANNEL_ID = 1516219570694652006
# Product ID الخاص بك في Dodo (ليس سرًا - يمكن أن يظهر في الكود)
DEFAULT_DODO_PRODUCT_ID = "pdt_0Nv8iuGNa4wXs939j12D3"


def load_dotenv(path: str = ".env") -> None:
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


def _ratings(raw: str) -> tuple:
    vals = tuple(dict.fromkeys(
        v.strip().lower() for v in raw.split(",")
        if v.strip().lower() in RATING_ORDER
    ))
    return vals or ("safe",)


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
    mysql_ssl: bool          # TiDB يتطلب SSL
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
    # Default filter settings
    min_tags: int
    min_score: int
    delay_minutes: int
    include_mode: str
    allowed_ratings: tuple
    nb_auto_reject: bool
    nb_threshold: float
    # Learning / hashing
    nb_enabled: bool
    nb_min_samples: int
    hash_enabled: bool
    hash_distance: int
    # Language and reviewers
    default_language: str
    reviewer_role_ids: tuple
    # Legendary
    legendary_max_rank: int
    # top.gg
    topgg_token: str
    topgg_bot_id: int
    topgg_webhook_auth: str
    topgg_webhook_port: int
    # Dodo Payments
    dodo_api_key: str
    dodo_webhook_key: str
    dodo_product_id: str
    dodo_environment: str       # test_mode | live_mode
    # Cloudflare R2
    r2_account_id: str
    r2_access_key_id: str
    r2_secret_access_key: str
    r2_bucket: str
    r2_endpoint_url: str        # optional override
    r2_presign_expiry: int      # seconds (default 86400)
    # Backup
    backup_interval_min: int
    backup_keep: int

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
        port = _int("MYSQLPORT", 4000)  # TiDB الافتراضي 4000
        user = _env("MYSQLUSER")
        password = _env("MYSQLPASSWORD")
        db = _env("MYSQLDATABASE")
        url = _env("MYSQL_URL", "DATABASE_URL")
        if url.startswith("mysql") and not (host and user and db):
            u = urlparse(url)
            host, port = u.hostname or "", u.port or 4000
            user, password = unquote(u.username or ""), unquote(u.password or "")
            db = (u.path or "").lstrip("/")

        include_mode = _env("INCLUDE_MODE", default="any").lower()
        if include_mode not in {"any", "all"}:
            include_mode = "any"

        default_language = _env("DEFAULT_LANGUAGE", default="en").lower()
        if default_language not in {"en", "ar"}:
            default_language = "en"
        reviewer_roles = tuple(
            int(x) for x in _env("REVIEWER_ROLE_IDS").replace(" ", "").split(",") if x.isdigit()
        )

        r2_account = _env("R2_ACCOUNT_ID")
        r2_endpoint = _env("R2_ENDPOINT_URL") or (
            f"https://{r2_account}.r2.cloudflarestorage.com" if r2_account else ""
        )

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
            mysql_ssl=_bool("MYSQL_SSL", True),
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
            allowed_ratings=_ratings(_env("ALLOWED_RATINGS", default="safe")),
            nb_auto_reject=_bool("NB_AUTO_REJECT", True),
            nb_threshold=min(0.9999, max(0.5, _float("NB_THRESHOLD", 0.985))),
            nb_enabled=_bool("NB_ENABLED", False),
            nb_min_samples=max(20, _int("NB_MIN_SAMPLES", 100)),
            hash_enabled=_bool("HASH_ENABLED", False),
            hash_distance=min(16, max(0, _int("HASH_DISTANCE", 4))),
            default_language=default_language,
            reviewer_role_ids=reviewer_roles,
            legendary_max_rank=min(10000, max(50, _int("LEGENDARY_MAX_RANK", 5000))),
            topgg_token=_env("TOPGG_TOKEN"),
            topgg_bot_id=_int("TOPGG_BOT_ID", 0),
            topgg_webhook_auth=_env("TOPGG_WEBHOOK_AUTH"),
            topgg_webhook_port=_int("TOPGG_WEBHOOK_PORT", _int("PORT", 0)),
            dodo_api_key=_env("DODO_API_KEY"),
            dodo_webhook_key=_env("DODO_WEBHOOK_KEY"),
            dodo_product_id=_env("DODO_PRODUCT_ID", default=DEFAULT_DODO_PRODUCT_ID),
            dodo_environment=_env("DODO_ENVIRONMENT", default="test_mode").lower(),
            r2_account_id=r2_account,
            r2_access_key_id=_env("R2_ACCESS_KEY_ID"),
            r2_secret_access_key=_env("R2_SECRET_ACCESS_KEY"),
            r2_bucket=_env("R2_BUCKET", default="sweetie-backups"),
            r2_endpoint_url=r2_endpoint,
            r2_presign_expiry=max(300, _int("R2_PRESIGN_EXPIRY", 86400)),
            backup_interval_min=max(5, _int("BACKUP_INTERVAL_MIN", 15)),
            backup_keep=max(5, _int("BACKUP_KEEP", 30)),
        )

    def problems(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        if not self.token:
            out.append(("fatal", "DISCORD_BOT_TOKEN غير موجود"))
        if self.contact == "unknown":
            out.append(("warn", "BOT_CONTACT غير مضبوط: أضفه لتقليل احتمال حظر Derpibooru للبوت"))
        if not self.dodo_api_key:
            out.append(("warn", "DODO_API_KEY غير مضبوط: ميزة الاشتراك معطّلة"))
        if not (self.r2_access_key_id and self.r2_secret_access_key):
            out.append(("warn", "R2 غير مضبوط: النسخ الاحتياطي معطّل"))
        return out