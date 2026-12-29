"""Shared objects, created once at startup and reachable as `bot.sweetie`."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Services:
    cfg: Any
    db: Any
    repo: Any
    session: Any
    client: Any
    settings: Any
    rules_store: Any
    nb: Any
    hashes: Any
    pipeline: Any
    started_at: float = field(default_factory=time.time)
    admin_channel_ok: bool = False
    webhook_ok: bool = False
    admin_channel: Any = None
    reviewer_roles: set = field(default_factory=set)
    topgg: Any = None
    premium: Any = None
    backup: Any = None

    @property
    def lang(self) -> str:
        return self.settings.language