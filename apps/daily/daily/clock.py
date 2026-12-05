"""The app's clock. Tests set ``NOW`` (a timestamp) to move time; everything in Daily reads it through ``ts()``."""
from __future__ import annotations

import time
from datetime import datetime

NOW: float | None = None


def ts() -> float:
    return NOW if NOW is not None else time.time()


def local(ctx) -> datetime:
    """Now in the person's time zone (``ctx`` with a user)."""
    return datetime.fromtimestamp(ts(), ctx.now().tzinfo)
