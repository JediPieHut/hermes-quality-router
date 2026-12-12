"""Local, profile-scoped opt-in. Never infer consent from credentials or chat state."""

import os
import stat
from pathlib import Path

MARKER = "quality-router.allow-metered"
TOKEN = b"enabled\n"


def metered_enabled() -> bool:
    """Require the exact token in a regular, non-symlink file under Hermes home."""
    try:
        from hermes_constants import get_hermes_home

        path = Path(get_hermes_home()) / MARKER
        # O_NONBLOCK prevents waiting on a FIFO; fail closed on platforms without O_NOFOLLOW.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            return stat.S_ISREG(os.fstat(fd).st_mode) and os.read(fd, len(TOKEN) + 1) == TOKEN
        finally:
            os.close(fd)
    except Exception:
        return False
