"""Test bootstrap: repo root + lightweight stubs of discord.py / aiohttp (tests need no network or installs)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUBS = Path(__file__).resolve().parent / "stubs"
for p in (str(STUBS), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
