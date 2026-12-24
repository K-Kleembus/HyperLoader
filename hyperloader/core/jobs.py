"""Generic job system shared by every module.

A ``Job`` is one unit of work (a download, a separation, an update ...).
A ``JobQueue`` runs jobs with a parallelism limit. The UI (``ui/job_list.py``)
renders any job, so new modules get queue, progress, logs, retry and history
for free.
"""
from __future__ import annotations

import logging
import time
import traceback
from enum import Enum
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from . import errors
from .logs import JobLog
from .tasks import run_in_thread

log = logging.getLogger("hyperloader.jobs")


class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELED = "canceled"

    @property
    def finished(self) -> bool:
        return self in (JobState.DONE, JobState.FAILED, JobState.CANCELED)

    @property
    def label(self) -> str:
        return {"queued": "Queued", "running": "Running", "done": "Done",
                "failed": "Failed", "canceled": "Canceled"}[self.value]


class JobAction:
    """An extra action shown in a job's context menu (e.g. 'Send to Instrumentler').

    When ``inline`` returns True for a job, the action is also shown as a button right on the job card
    (``inline_label``), for cases where the user most likely wants it next.
    """

    def __init__(self, label: str, icon: str, callback: Callable[["Job"], None],
                 visible: Callable[["Job"], bool] = lambda j: True,
                 inline: Callable[["Job"], bool] | None = None, inline_label: str = "") -> None:
        self.label, self.icon, self.callback, self.visible = label, icon, callback, visible
        self.can_inline = inline is not None  # only these get a (hidden) button on every card
        self.inline, self.inline_label = inline or (lambda j: False), inline_label or label


class Job(QObject):
    changed = Signal()
    finished = Signal()
    _thread_update = Signal(object, object)  # (progress, detail) from worker threads

    kind_icon = "file"  # icon shown in the list
    retryable = False   # set True when clone() is implemented
    group = None        # jobs sharing a group (e.g. one playlist) stay together, in order, in the list
    quiet = False       # no toast when finished (e.g. a summary is shown instead)
    no_history = False  # don't record in the history (e.g. one entry per playlist instead)
    toast: tuple[str, str] | None = None  # done: (title, text) of the message instead of the card's title/detail

    def __init__(self, module_id: str, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.module_id = module_id
        self.title = title
        self.subtitle = subtitle
        self.detail = "Queued"
        self.progress: float | None = 0.0  # 0..100, None = indeterminate
        self.state = JobState.QUEUED
        self.outputs: list[Path] = []
        self.error: str = ""
        self.warning: str = ""  # done, but not everything worked (e.g. 3 videos of a playlist were private)
        self.created = time.time()
        self.started_at: float | None = None
        self.ended_at: float | None = None
        self.log = JobLog(module_id, title)
        self._thread_update.connect(self._apply_thread_update)

    # ---------------------------------------------------------------- to implement
    def _start(self) -> None:
        raise NotImplementedError

    def _cancel(self) -> None:
        pass

    def clone(self) -> "Job | None":
        """Return a fresh copy with the same parameters (for 'retry'). None = not retryable."""
        return None

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.state = JobState.RUNNING
        self.started_at = time.time()
        self.detail = "Starting …"
        self.progress = None
        self.changed.emit()
        try:
            self._start()
        except Exception as e:  # noqa: BLE001
            log.exception("job start failed")
            self.fail_error(e)

    def cancel(self) -> None:
        if self.state.finished:
            return
        was_running = self.state == JobState.RUNNING
        self.state = JobState.CANCELED
        self.detail = "Canceled"
        if was_running:
            try:
                self._cancel()
            except Exception:  # noqa: BLE001
                log.exception("cancel failed")
        self.log.write("Canceled by the user.")
        self._end()

    def succeed(self, detail: str = "Done", warning: str = "") -> None:
        """Done. With ``warning``: done, but not everything worked - the card turns yellow ("done with warnings")."""
        if self.state.finished:
            return
        self.state = JobState.DONE
        self.progress = 100.0
        self.detail = detail
        self.warning = warning
        self.log.write(f"SUCCESS: {detail}")
        if warning:
            self.log.write(f"WARNING: {warning}")
        for o in self.outputs:
            self.log.write(f"Output: {o}")
        self._end()

    def fail(self, message: str) -> None:
        if self.state.finished:
            return
        self.state = JobState.FAILED
        self.error = message
        self.detail = message
        self.log.write(f"ERROR: {message}")
        self._end()

    def fail_error(self, e: BaseException, what: str = "") -> None:
        """Fail with a readable sentence (core/errors.py); the full error with traceback goes into the job's log.
        ``what`` names the step, e.g. "Couldn't finish the file"."""
        if self.state.finished:
            return
        self.log.write("".join(traceback.format_exception(e)).rstrip())
        msg = errors.friendly(e)
        self.fail(f"{what}: {msg}" if what else msg)

    def guarded(self, fn: Callable, what: str = "") -> Callable:
        """For the job's own slots (process output/exit, thread results): an error in one fails the job with a
        readable message instead of leaving it "Running" forever."""
        def run(*args):
            try:
                return fn(*args)
            except Exception as e:  # noqa: BLE001
                log.exception("job step failed")
                self.fail_error(e, what)
        return run

    def _end(self) -> None:
        self.ended_at = time.time()
        self.log.close()
        self.changed.emit()
        self.finished.emit()

    # ---------------------------------------------------------------- helpers
    def update(self, progress: float | None = ..., detail: str | None = None) -> None:  # type: ignore[assignment]
        if self.state.finished:
            return
        if progress is not ...:
            self.progress = progress
        if detail is not None:
            self.detail = detail
        self.changed.emit()

    def update_from_thread(self, progress: float | None, detail: str | None) -> None:
        self._thread_update.emit(progress, detail)

    def _apply_thread_update(self, progress, detail) -> None:
        self.update(progress, detail)

    @property
    def main_output(self) -> Path | None:
        existing = [o for o in self.outputs if o.exists()]
        return existing[-1] if existing else (self.outputs[-1] if self.outputs else None)

    @property
    def duration(self) -> float:
        if not self.started_at:
            return 0.0
        return (self.ended_at or time.time()) - self.started_at


class ThreadJob(Job):
    """A job that runs a blocking python function in a background thread.

    The function receives the job and can call ``job.update_from_thread(...)``,
    ``job.log.write(...)`` and check ``job.cancel_requested``.
    It returns a short success text or raises an exception.
    """

    def __init__(self, module_id: str, title: str, fn: Callable[["ThreadJob"], str | None],
                 subtitle: str = "", icon: str = "update") -> None:
        super().__init__(module_id, title, subtitle)
        self.fn = fn
        self.kind_icon = icon
        self.cancel_requested = False
        self.retryable = True

    def _start(self) -> None:
        run_in_thread(lambda: self.fn(self),
                      on_done=lambda msg: self.succeed(msg or "Done"),
                      on_error=self.fail_error)

    def _cancel(self) -> None:
        self.cancel_requested = True

    def clone(self) -> "Job | None":
        return ThreadJob(self.module_id, self.title, self.fn, self.subtitle, self.kind_icon)


class JobQueue(QObject):
    job_added = Signal(object)
    job_removed = Signal(object)
    job_finished = Signal(object)
    activity_changed = Signal(int)  # number of running + queued jobs

    def __init__(self, module_id: str, max_parallel: Callable[[], int] = lambda: 1,
                 lane_limit: Callable[[str], int] | None = None) -> None:
        super().__init__()
        self.module_id = module_id
        self.max_parallel = max_parallel
        # one queue for several sites (the Download tab): each job's module_id is its own lane with its own
        # limit, so a 300-song playlist never holds up a single video of another site
        self.lane_limit = lane_limit
        self.jobs: list[Job] = []
        self.actions: list[JobAction] = []  # extra context-menu actions for jobs of this queue
        self._pump_timer = QTimer(self, singleShot=True, interval=0)
        self._pump_timer.timeout.connect(self._pump)
        self._activity: tuple = ()  # active jobs per site, as last sent with activity_changed

    def add(self, job: Job, index: int | None = None) -> Job:
        if index is None:
            self.jobs.append(job)
        else:
            self.jobs.insert(index, job)
        # no pump on job.changed: progress lines come many times a second and never free a slot
        job.finished.connect(lambda j=job: self._on_finished(j))
        self.job_added.emit(job)
        self._schedule_pump()
        return job

    def retry(self, job: Job) -> Job | None:
        new = job.clone()
        if new is None:
            return None
        return self.replace(job, new)

    def replace(self, old: Job, new: Job) -> Job:
        """Swap a job for a new one at the same place in the list."""
        idx = self.jobs.index(old) if old in self.jobs else None
        self.remove(old)
        return self.add(new, idx)

    def remove(self, job: Job) -> None:
        if job in self.jobs:
            if not job.state.finished:
                job.cancel()
            self.jobs.remove(job)
            self.job_removed.emit(job)
            self._emit_activity()

    def remove_many(self, jobs: list[Job]) -> None:
        """Remove a whole batch (e.g. "Clear all finished" after a 1000-song playlist) in one pass."""
        gone = {id(j) for j in jobs}
        removed = [j for j in self.jobs if id(j) in gone]
        for j in removed:
            if not j.state.finished:
                j.cancel()
        self.jobs = [j for j in self.jobs if id(j) not in gone]
        for j in removed:
            self.job_removed.emit(j)
        self._emit_activity()

    def cancel_all(self) -> None:
        for j in list(self.jobs):
            if not j.state.finished:
                j.cancel()

    @property
    def active(self) -> list[Job]:
        return [j for j in self.jobs if not j.state.finished]

    @property
    def running(self) -> list[Job]:
        return [j for j in self.jobs if j.state == JobState.RUNNING]

    def _schedule_pump(self) -> None:
        self._pump_timer.start()

    def _pump(self) -> None:
        if self.lane_limit is not None:
            self._pump_lanes()
            return
        limit = max(1, int(self.max_parallel()))
        running = len(self.running)
        for j in self.jobs:
            if running >= limit:
                break
            if j.state == JobState.QUEUED:
                running += 1
                j.start()
        self._emit_activity()

    def _pump_lanes(self) -> None:
        running: dict[str, int] = {}
        for j in self.running:
            running[j.module_id] = running.get(j.module_id, 0) + 1
        limits: dict[str, int] = {}
        for j in self.jobs:
            if j.state != JobState.QUEUED:
                continue
            lane = j.module_id
            if lane not in limits:
                limits[lane] = max(1, int(self.lane_limit(lane) or 1))
            if running.get(lane, 0) < limits[lane]:
                running[lane] = running.get(lane, 0) + 1
                j.start()
        self._emit_activity()

    def _on_finished(self, job: Job) -> None:
        self.job_finished.emit(job)
        self._schedule_pump()

    def _emit_activity(self) -> None:
        active = self.active
        lanes: dict[str, int] = {}
        for j in active:
            lanes[j.module_id] = lanes.get(j.module_id, 0) + 1
        sig = tuple(sorted(lanes.items()))
        # listeners care about counts (badges per site, "x active"): one site's task ending while another site's
        # is added keeps the total but changes two badges
        if sig != self._activity:
            self._activity = sig
            self.activity_changed.emit(len(active))
