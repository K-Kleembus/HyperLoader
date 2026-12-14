"""The plug-in interface every tab implements.

To add a new feature:
  1. create ``hyperloader/modules/<name>.py`` with a ``ToolModule`` subclass
  2. add it to ``MODULES`` in ``hyperloader/modules/__init__.py``
That's it - tab, accent color, settings page, job queue, logs, history and
component updates are wired up automatically.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from .components import Component
from .jobs import JobQueue
from .settings import Field
from .theme import ACCENT_BLUE, Accent, theme

if TYPE_CHECKING:
    from .context import AppContext


class ToolModule(QObject):
    badge_changed = Signal(int)  # number shown on the tab (e.g. running jobs)

    id: str = ""
    title: str = ""
    icon: str = "puzzle"         # glyph name from core.icons
    accent: Accent = ACCENT_BLUE
    description: str = ""
    show_in_tabs: bool = True    # False: not a tool (settings); everything else is listed under "More"
    category: str = "tools"      # section under "More": "video", "music" or "tools"
    # a site the Download tab hands links to (YouTube, Spotify ...). Its own settings, accent, cookies and synced
    # links; it can be pinned as a tab of its own (a Download page for just this site), but isn't by default
    is_site: bool = False

    def __init__(self, ctx: "AppContext") -> None:
        super().__init__()
        self.ctx = ctx
        self.queue: JobQueue | None = None
        self._page: QWidget | None = None

    # ---------------------------------------------------------------- override
    def settings_fields(self) -> list[Field]:
        """Declarative settings; rendered automatically on the settings page."""
        return []

    def settings_header(self) -> QWidget | None:
        """Optional widget above the settings form (e.g. the YouTube account)."""
        return None

    def components(self) -> list[Component]:
        """External tools/runtimes this module brings along (shown under Components)."""
        return []

    def build_page(self) -> QWidget:
        raise NotImplementedError

    def file_extensions(self) -> set[str]:
        """File types this module can take (for drag&drop onto the exe / 'send to')."""
        return set()

    def receive_files(self, paths: list[Path]) -> None:
        pass

    def receive_text(self, text: str) -> bool:
        """Handle a command-line argument / pasted text (e.g. a URL). Return True if handled."""
        return False

    def offer_link(self, url: str) -> bool:
        """A link from the browser/another app: fill it in (never start it) and return True if it belongs here."""
        return False

    def claims_url(self, url: str) -> bool:
        """This tab is the place for this link (the "Other sites" tab leaves such links alone)."""
        return False

    supports_sync = False  # links can be kept in sync (core/sync.py)

    def sync_item(self, item: dict) -> None:
        """Download what's new for one synced link."""

    def sync_all(self) -> None:
        from . import sync
        for it in sync.items(self.id):
            self.sync_item(it)

    def current_accent(self) -> Accent:
        """The accent the window shows while this page is open (the Download tab: the site of the link)."""
        return self.accent

    def on_activated(self) -> None:
        """Tab became visible."""

    def on_app_activated(self) -> None:
        """App window got focus while this tab is visible."""

    def shutdown(self) -> None:
        if self.queue and not self.is_site:  # a site's queue is the Download tab's
            self.queue.cancel_all()

    def lane_jobs(self) -> list:
        """A site's unfinished jobs in the Download tab's shared queue."""
        return [j for j in self.queue.active if j.module_id == self.id] if self.queue else []

    # ---------------------------------------------------------------- helpers
    def page(self) -> QWidget:
        """Build the page once, styled with this module's accent (so tab switches are instant)."""
        if self._page is None:
            prev = theme.accent
            theme.accent = self.accent  # widgets created now pick up the right accent
            try:
                self._page = self.build_page()
            finally:
                theme.accent = prev
            theme.style_page(self._page, self.accent)
        return self._page

    def make_queue(self, max_parallel=lambda: 1, lane_limit=None) -> JobQueue:
        """Create this module's job queue, hooked into history and notifications."""
        q = JobQueue(self.id, max_parallel, lane_limit)
        q.accent = self.accent
        q.activity_changed.connect(self.badge_changed)
        q.job_finished.connect(self.ctx.on_job_finished)
        # "Max parallel …" raised: start waiting tasks now, not when a running one ends
        self.ctx.settings.changed.connect(lambda key, _v, q=q: key.endswith(".parallel") and q._schedule_pump())
        self.queue = q
        return q

    def busy_jobs(self) -> int:
        if self.is_site:
            return len(self.lane_jobs())
        return len(self.queue.active) if self.queue else 0
