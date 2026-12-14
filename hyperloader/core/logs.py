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
    """Plain text log for a single job (download, separation, ...).

    The file is only created with the first line: queuing a 1000-song playlist costs no disk access, and jobs
    canceled before they ran leave no empty logs behind."""

    _claimed: set[Path] = set()   # names handed out in this session (several jobs queued in the same second)
    _folders: set[Path] = set()   # log folders known to exist

    def __init__(self, module_id: str, name: str) -> None:
        self.folder = LOG_DIR / module_id
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        name = re.sub(r"^https?://(www\.)?", "", name)
        base = f"{stamp}_{_slug(name)}"
        self.path: Path = self.folder / f"{base}.log"
        n = 2
        while self.path in JobLog._claimed:
            self.path = self.folder / f"{base}_{n}.log"
            n += 1
        JobLog._claimed.add(self.path)
        self._fh = None
        self._closed = False

    def _open(self):
        if self._fh is None and not self._closed:
            if self.folder not in JobLog._folders:
                self.folder.mkdir(parents=True, exist_ok=True)
                JobLog._folders.add(self.folder)
            self._fh = open(self.path, "a", encoding="utf-8", buffering=1)
        return self._fh

    def write(self, line: str) -> None:
        # a log that can't be written (disk full, folder gone) must never stop the job it belongs to
        try:
            fh = self._open()
            if fh is None or fh.closed:
                return
            fh.write(f"[{time.strftime('%H:%M:%S')}] {line.rstrip()}\n")
        except OSError as e:
            if not self._closed:
                logging.getLogger("hyperloader.jobs").warning("job log not written (%s): %s", self.path, e)
            self._closed = True

    def touch(self) -> Path:
        """Make sure the file exists (to open it in an editor) and return its path."""
        if not self.path.exists():
            self.folder.mkdir(parents=True, exist_ok=True)
            self.path.touch()
        return self.path

    def section(self, title: str) -> None:
        self.write("")
        self.write(f"===== {title} =====")

    def close(self) -> None:
        self._closed = True
        if self._fh is not None and not self._fh.closed:
            try:
                self._fh.close()
            except OSError:
                pass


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
