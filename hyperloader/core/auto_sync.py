"""Synced links checked again every 1, 6 or 24 hours while HyperLoader is open (Settings › General, "Sync every").

A link is due when its last sync is older than the interval. Due links are queued like any download: they wait
behind what is already in the queue and never push in front of the user's own downloads. While tools are being
updated nothing is started (the next check is a few minutes later). A link whose sync failed is tried again only
after another interval, not every few minutes.
"""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QTimer

from . import sync
from .settings import Field, settings

log = logging.getLogger("hyperloader.sync")

INTERVAL_KEY = "general.sync_interval"
INTERVAL_FIELD = Field(INTERVAL_KEY, "Sync while open", "choice", 0, section="App",
                       choices=[("Off", 0), ("Every hour", 1), ("Every 6 hours", 6), ("Every 24 hours", 24)],
                       help="Checks synced links again while HyperLoader is open. New videos wait in the queue behind your "
                            "own downloads.")


def interval_hours() -> int:
    try:
        return max(0, int(settings.get(INTERVAL_KEY) or 0))
    except (TypeError, ValueError):
        return 0


def due(items: list[dict], interval_s: float, now: float, tried: dict[str, float]) -> list[dict]:
    """The synced links whose last sync (or last try) is at least ``interval_s`` ago."""
    return [i for i in items
            if now - max(float(i.get("last_sync") or 0), tried.get(i["id"], 0.0)) >= interval_s]


class AutoSync(QObject):
    CHECK_MS = 5 * 60 * 1000

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.ctx = ctx
        self.tried: dict[str, float] = {}
        self.timer = QTimer(self, interval=self.CHECK_MS, timeout=self.check)

    def start(self) -> None:
        self.timer.start()

    def check(self, now: float | None = None) -> int:
        """Queues the due links; returns how many."""
        hours = interval_hours()
        if hours <= 0 or self.ctx.component_jobs:  # off, or yt-dlp & co. are being updated right now
            return 0
        now = time.time() if now is None else now
        started = 0
        for item in due(sync.items(), hours * 3600, now, self.tried):
            m = self.ctx.module(item.get("module_id", ""))
            if m is None or not m.supports_sync:
                continue
            self.tried[item["id"]] = now
            m.sync_item(item)
            started += 1
        if started:
            log.info("interval sync: %d link(s) due", started)
        return started
