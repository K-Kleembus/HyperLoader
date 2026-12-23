"""Visual list of jobs for any JobQueue."""
from __future__ import annotations

import bisect
import weakref

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QProgressBar, QVBoxLayout, QWidget

from ..core import theme as T
from ..core.icons import icon
from ..core.jobs import Job, JobQueue, JobState
from ..core.paths import open_file, open_in_explorer
from .widgets import EmptyState, GlyphLabel, button, icon_button, label, scroll
from .dialogs import confirm
from . import motion

CHUNK = 25  # cards built per event-loop pass: a 1000-song playlist fills in quickly without freezing the window

STATE_STYLE = {
    JobState.QUEUED: ("clock", T.TEXT_FAINT),
    JobState.RUNNING: (None, None),
    JobState.DONE: ("check", T.SUCCESS),
    JobState.FAILED: ("error", T.DANGER),
    JobState.CANCELED: ("cancel", T.TEXT_FAINT),
}


def fmt_duration(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}" if sec >= 60 else f"{sec}s"


def open_log(job: Job) -> None:
    """Logs are plain files - open them in the default text editor."""
    open_file(job.log.touch())


class JobCard(QFrame):
    HEIGHT = 68
    # while a job runs, its status text gets a fixed-width column and the progress bar a fixed
    # length right after it - same position on every download page, nothing shifts
    DETAIL_W = 330
    BAR_W = 240

    def __init__(self, job: Job, queue: JobQueue, scope=None) -> None:
        super().__init__()
        self.job, self.queue = job, queue
        # the jobs "all" means in the menu (a site's tab: only its own jobs of the shared queue)
        self.scope = scope or (lambda: list(queue.jobs))
        # a job may bring its own color (the Download tab's list: each site's), else the queue's
        self.accent = getattr(job, "accent", None) or getattr(queue, "accent", None) or T.theme.accent
        self.setObjectName("Card")
        self.setFixedHeight(self.HEIGHT)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

        self.glyph = GlyphLabel(job.kind_icon, 20)
        self.glyph.setFixedSize(36, 36)
        self.title = label("", "h3")
        self.title.setMinimumWidth(80)
        self.detail = label("", "muted")
        self.detail.installEventFilter(self)  # it gets wider when a task ends: cut its text to the new width
        self.sub = label("", "faint")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(self.BAR_W)
        if getattr(job, "accent", None) is not None:
            self.bar.setStyleSheet(f"QProgressBar::chunk {{ background: {self.accent.qss_brush()}; border-radius: 2px; }}")
        self._bar_shown: bool | None = None
        self._out_for: JobState | None = None  # state the "has a file to open" answer below was checked for
        self._has_out = False

        self.btn_open = icon_button("play", "Open", self._open)
        self.btn_folder = icon_button("folder", "Show in folder", self._folder)
        self.btn_retry = icon_button("retry", "Try again", lambda: self.queue.retry(self.job))
        self.btn_cancel = icon_button("cancel", "Cancel", self.job.cancel)
        # everything else (log, remove, clear finished, cancel all ...) is in this menu / right-click
        self.btn_more = icon_button("more", "More", lambda: self._menu(None))
        # queue actions that can show up as a labeled button on the card (e.g. "Choose version")
        self.inline_btns = [(a, button(a.inline_label, a.icon, on_click=lambda a=a: a.callback(self.job)))
                            for a in queue.actions if a.can_inline]

        top = QHBoxLayout()
        top.setSpacing(T.GAP)
        top.addWidget(self.title, 1)
        top.addWidget(self.sub)
        text = QVBoxLayout()
        text.setSpacing(4)
        text.addStretch(1)
        text.addLayout(top)
        status = QHBoxLayout()
        status.setSpacing(16)
        status.addWidget(self.detail, 1)
        status.addWidget(self.bar, 0, Qt.AlignVCenter)
        self.status_stretch = QWidget()  # takes the rest of the row while the bar is shown
        self.status_stretch.setObjectName("Transparent")
        status.addWidget(self.status_stretch, 1)
        text.addLayout(status)
        text.addStretch(1)

        # Fixed slots: every card has the same button columns, hidden buttons keep their space,
        # so titles/subtitles/buttons line up across all cards. Cancel (running) and the menu
        # (finished) share the last slot.
        btns = QHBoxLayout()
        btns.setSpacing(4)
        for _a, b in self.inline_btns:  # not size-retaining: they only take space when shown
            btns.addWidget(b)
        # retry (failed) or open + folder (done): right-aligned in a fixed-width area
        area = QWidget()
        area.setFixedWidth(2 * T.ICON_BTN + 4)
        area_lay = QHBoxLayout(area)
        area_lay.setContentsMargins(0, 0, 0, 0)
        area_lay.setSpacing(4)
        area_lay.addStretch(1)
        for b in (self.btn_retry, self.btn_open, self.btn_folder):
            area_lay.addWidget(b)
        btns.addWidget(area)
        self.end_slot = QWidget()
        self.end_slot.setFixedSize(T.ICON_BTN, T.ICON_BTN)
        end_lay = QHBoxLayout(self.end_slot)
        end_lay.setContentsMargins(0, 0, 0, 0)
        end_lay.addWidget(self.btn_cancel)
        end_lay.addWidget(self.btn_more)
        btns.addWidget(self.end_slot)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 12, 0)
        lay.setSpacing(14)
        lay.addWidget(self.glyph, 0, Qt.AlignVCenter)
        lay.addLayout(text, 1)
        lay.addLayout(btns)
        lay.setAlignment(btns, Qt.AlignVCenter)

        job.changed.connect(self.refresh)
        self._timer = QTimer(self, interval=1000, timeout=self.refresh)
        self.refresh()

    def refresh(self) -> None:
        j = self.job
        running = j.state == JobState.RUNNING
        show_bar = running or j.state == JobState.QUEUED
        if show_bar != self._bar_shown:
            self._bar_shown = show_bar
            if show_bar:
                self.detail.setFixedWidth(self.DETAIL_W)
            else:  # finished: the message (e.g. an error) may use the whole row
                self.detail.setMinimumWidth(0)
                self.detail.setMaximumWidth(16777215)
            self.bar.setVisible(show_bar)
            self.status_stretch.setVisible(show_bar)
        self._elide()
        self.title.setToolTip(j.title)
        self.detail.setToolTip(f"{j.detail}\n{j.warning}" if j.warning else j.detail)
        warned = j.state == JobState.DONE and bool(j.warning)
        role = "danger" if j.state == JobState.FAILED else "warning" if warned else "muted"
        if self.detail.property("role") != role:
            self.detail.setProperty("role", role)
            self.detail.style().polish(self.detail)
        info = [j.subtitle] if j.subtitle else []
        if j.started_at and j.duration >= 1:  # "0s" on a task that was skipped or failed at once says nothing
            info.append(fmt_duration(j.duration))
        self.sub.setText("  ·  ".join(info))

        if j.progress is None and running:
            self.bar.setRange(0, 0)
        else:
            if self.bar.maximum() == 0:  # from "busy" to a real value: no glide from 0
                self.bar.setRange(0, 1000)
                self.bar.setValue(int((j.progress or 0) * 10))
            else:
                motion.smooth_value(self.bar, int((j.progress or 0) * 10))

        ic, color = ("warning", T.WARNING) if warned else STATE_STYLE[j.state]
        self.glyph.set_glyph(ic or j.kind_icon, color or self.accent.light())

        if self._out_for != j.state:  # once per state, not per progress line or resize: it asks the disk
            self._out_for = j.state
            out = j.main_output if j.state == JobState.DONE else None
            self._has_out = out is not None and out.exists()
        has_out = self._has_out
        self.btn_open.setVisible(j.state == JobState.DONE and has_out)
        self.btn_folder.setVisible(j.state == JobState.DONE and has_out)
        self.btn_retry.setVisible(j.state in (JobState.FAILED, JobState.CANCELED) and j.retryable)
        self.btn_cancel.setVisible(not j.state.finished)
        self.btn_more.setVisible(j.state.finished)
        for a, b in self.inline_btns:
            b.setVisible(j.state.finished and a.visible(j) and a.inline(j))
        # the clock only ticks for running jobs (queued and finished ones don't change on their own)
        if running and not self._timer.isActive():
            self._timer.start()
        elif not running:
            self._timer.stop()

    def _elide(self) -> None:
        j = self.job
        fm = self.title.fontMetrics()
        self.title.setText(fm.elidedText(j.title, Qt.ElideRight, max(120, self.title.width())))
        detail_w = self.DETAIL_W if self._bar_shown else max(120, self.detail.width())
        self.detail.setText(self.detail.fontMetrics().elidedText(j.detail, Qt.ElideRight, detail_w))

    def eventFilter(self, obj, e) -> bool:  # noqa: N802
        if obj is self.detail and e.type() == QEvent.Resize and e.size().width() != e.oldSize().width():
            self._elide()
        return False

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._elide()  # only the texts depend on the width

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if self.job.state == JobState.DONE and self.job.main_output:
            self._open()  # says so if the file is gone

    def _gone(self) -> bool:
        """The file was moved or deleted since the task ended: say so and drop the buttons."""
        out = self.job.main_output
        if out is not None and out.exists():
            return False
        self._out_for = None  # asked again on the refresh: Open / Show in folder disappear
        self.refresh()
        w = self.window()
        ctx = getattr(w, "ctx", None)
        if ctx is not None:
            ctx.notify.emit("File not found", "It was moved or deleted.", "warning")
        return True

    def _open(self) -> None:
        if not self._gone():
            open_file(self.job.main_output)

    def _folder(self) -> None:
        if not self._gone():
            open_in_explorer(self.job.main_output, select=True)

    def _menu(self, pos) -> None:
        m = QMenu(self)
        j = self.job
        if j.main_output and j.main_output.exists():
            m.addAction(icon("play"), "Open", self._open)
            m.addAction(icon("folder"), "Show in folder", self._folder)
        for a in self.queue.actions:
            if a.visible(j):
                m.addAction(icon(a.icon), a.label, lambda a=a: a.callback(j))
        m.addSeparator()
        m.addAction(icon("log"), "Open log", lambda: open_log(j))
        if j.state.finished:
            if j.retryable:
                m.addAction(icon("retry"), "Run again" if j.state == JobState.DONE else "Try again",
                            lambda: self.queue.retry(j))
            m.addAction(icon("clear"), "Remove from list", lambda: self.queue.remove(j))
        else:
            m.addAction(icon("cancel"), "Cancel", j.cancel)
        # whole list (the list also empties itself on every restart)
        q = self.queue
        jobs = self.scope()
        failed = [x for x in jobs if x.state == JobState.FAILED and x.retryable]
        if len(failed) > 1:  # e.g. a playlist after the connection dropped
            m.addAction(icon("retry"), f"Run all failed again ({len(failed)})", lambda: [q.retry(x) for x in failed])
        finished = [x for x in jobs if x.state.finished]
        if len(finished) > 1:
            m.addAction(icon("clear"), "Clear all finished", lambda: q.remove_many(finished))
        if sum(1 for x in jobs if not x.state.finished) > 1:
            m.addAction(icon("cancel"), "Cancel all", self._cancel_all)
        if pos is None:  # the "…" button: right under it, right edges lined up (as menus open from a button)
            b = self.btn_more
            self._show_menu(m, b.mapToGlobal(QPoint(b.width() - m.sizeHint().width(), b.height() + 2)))
        else:  # right-click: at the mouse
            self._show_menu(m, self.mapToGlobal(pos))

    @staticmethod
    def _show_menu(m: QMenu, at: QPoint) -> None:
        m.exec(at)

    def _cancel_all(self) -> None:
        if confirm(self, "Cancel all", "Cancel all running and queued tasks?", "Cancel all", "Keep running"):
            for j in self.scope():
                if not j.state.finished:
                    j.cancel()


class JobList(QWidget):
    """Scrollable list of all jobs of a queue (newest on top) with an empty state.

    ``only``: show just the jobs it accepts (a site's tab shows its own jobs of the Download tab's queue)."""

    lists: "weakref.WeakSet[JobList]" = weakref.WeakSet()

    def __init__(self, queue: JobQueue, empty_icon: str, empty_title: str, empty_text: str, only=None,
                 empty_extra: QWidget | None = None) -> None:
        super().__init__()
        JobList.lists.add(self)
        self.queue = queue
        self.only = only or (lambda j: True)
        self.cards: dict[int, JobCard] = {}
        self._pending: list[Job] = []  # added, card not built yet
        self._burst = motion.Burst()
        self._flush_scheduled = False
        self.inner = QWidget()
        self.inner.setObjectName("Transparent")
        self.list_lay = QVBoxLayout(self.inner)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(T.GAP)
        self.list_lay.addStretch(1)
        self.empty = EmptyState(empty_icon, empty_title, empty_text, empty_extra)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.empty)
        self.area = scroll(self.inner)
        lay.addWidget(self.area)
        queue.job_added.connect(self._add)
        queue.job_removed.connect(self._remove)
        for j in queue.jobs:
            self._add(j)
        self._update_empty()

    def _order(self) -> dict[int, tuple[int, int]]:
        """Visual order: newest first, but jobs of one group (a playlist) in their own order."""
        first: dict[int, int] = {}
        keys = {}
        for i, j in enumerate(j for j in self.queue.jobs if self.only(j)):
            g = id(j.group) if j.group is not None else None
            start = first.setdefault(g, i) if g is not None else i
            keys[id(j)] = (-start, i)
        return keys

    def _scope(self) -> list[Job]:
        return [j for j in self.queue.jobs if self.only(j)]

    def _add(self, job: Job) -> None:
        if not self.only(job):
            return
        self._pending.append(job)
        if not self._flush_scheduled:
            self._flush_scheduled = True
            QTimer.singleShot(0, self._flush)
        self._update_empty()

    def _flush(self) -> None:
        """Build the cards of jobs added since the last pass, a chunk at a time, each at its place in the order."""
        self._flush_scheduled = False
        batch, self._pending = self._pending[:CHUNK], self._pending[CHUNK:]
        if batch:
            keys = self._order()
            n = self.list_lay.count() - 1  # last item is the stretch
            placed = [keys.get(id(self.list_lay.itemAt(k).widget().job), (1, 0)) for k in range(n)]
            for job in batch:
                if id(job) not in keys or id(job) in self.cards:  # removed again meanwhile / already shown
                    continue
                card = JobCard(job, self.queue, self._scope)
                self.cards[id(job)] = card
                mine = keys[id(job)]
                pos = bisect.bisect_left(placed, mine)
                placed.insert(pos, mine)
                card.setVisible(False)
                self.list_lay.insertWidget(pos, card)
                if self._burst.allow():
                    motion.reveal(card, True)  # a new job glides in
                else:
                    card.setVisible(True)
        if self._pending:
            self._flush_scheduled = True
            QTimer.singleShot(0, self._flush)
        self._update_empty()

    def _remove(self, job: Job) -> None:
        if job in self._pending:
            self._pending.remove(job)
        card = self.cards.pop(id(job), None)
        if card:
            def drop(visible: bool, card=card) -> None:
                if not visible:
                    card.hide()  # (setParent(None) costs a relayout of the whole list per card)
                    self.list_lay.removeWidget(card)
                    card.deleteLater()
            if self._burst.allow() and card.isVisible():
                motion.reveal(card, False, apply=drop)  # folds away; "Clear all" just clears
            else:
                drop(False)
        self._update_empty()

    def _update_empty(self) -> None:
        has = bool(self.cards or self._pending)
        self.empty.setVisible(not has)
        self.area.setVisible(has)


def on_screen(job: Job) -> bool:
    """Is this task's card visible right now (window in front, its page shown, the card scrolled into view)?"""
    for lst in list(JobList.lists):
        card = lst.cards.get(id(job))
        if card is not None and card.isVisible() and not card.visibleRegion().isEmpty():
            w = card.window()
            return w.isActiveWindow() and not w.isMinimized()
    return False
