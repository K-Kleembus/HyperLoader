"""Logging: one rotating app log plus one log file per job.

No console anywhere - everything goes to files under data/logs, which can be
browsed from the Logs page inside the app.
"""
from __future__ import annotations

import logging
import re
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .paths import LOG_DIR

APP_LOG = LOG_DIR / "hyperloader.log"
_FMT = logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s", "%Y-%m-%d %H:%M:%S")


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handler = RotatingFileHandler(APP_LOG, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(_FMT)
    root.addHandler(handler)

    import sys

    def _excepthook(exc_type, exc, tb):
        logging.getLogger("hyperloader").critical("Unhandled exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = _excepthook


def _slug(text: str, maxlen: int = 50) -> str:
    text = re.sub(r"[^\w\- ]+", "", text, flags=re.UNICODE).strip().replace(" ", "_")
    return text[:maxlen] or "job"


class JobLog:
    """Plain text log for a single job (download, separation, ...)."""

    def __init__(self, module_id: str, name: str) -> None:
        folder = LOG_DIR / module_id
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        name = re.sub(r"^https?://(www\.)?", "", name)
        base = folder / f"{stamp}_{_slug(name)}"
        self.path: Path = base.with_suffix(".log")
        n = 2
        while self.path.exists():  # several jobs started in the same second
            self.path = folder / f"{base.name}_{n}.log"
            n += 1
        self._fh = open(self.path, "a", encoding="utf-8", buffering=1)

    def write(self, line: str) -> None:
        if self._fh.closed:
            return
        self._fh.write(f"[{time.strftime('%H:%M:%S')}] {line.rstrip()}\n")

    def section(self, title: str) -> None:
        self.write("")
        self.write(f"===== {title} =====")

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()


def cleanup_old_logs(days: int) -> int:
    """Delete job logs older than ``days``. Returns the number deleted."""
    if days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    n = 0
    for p in LOG_DIR.rglob("*.log*"):
        if p == APP_LOG:
            continue
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n
