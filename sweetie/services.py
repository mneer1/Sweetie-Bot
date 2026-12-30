"""Objects shared by all servers, reachable as `bot.sweetie`. Per-server state lives in guilds.py."""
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
    guilds: Any
    started_at: float = field(default_factory=time.time)
    topgg: Any = None
    premium: Any = None
    backup: Any = None
