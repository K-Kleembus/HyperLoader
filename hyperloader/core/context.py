"""AppContext: the one object every module gets. Shared services live here."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QObject, Signal

from .components import Component, components, set_restart_after_update
from .history import history
from .jobs import Job, JobQueue, JobState, ThreadJob
from .settings import settings
from .theme import ACCENT_BLUE, theme

if TYPE_CHECKING:
    from .module import ToolModule

log = logging.getLogger("hyperloader")


class AppContext(QObject):
    notify = Signal(str, str, str)   # title, message, level (info|success|error|warning)
    navigate = Signal(str)           # module id (or "settings[:section]")
    component_jobs_changed = Signal()  # an install/update of a component started or ended

    def __init__(self) -> None:
        super().__init__()
        self.settings = settings
        self.theme = theme
        self.history = history
        self.components = components
        self.modules: list["ToolModule"] = []
        self.window = None  # set by MainWindow
        # A global queue for maintenance work (updates, engine installs ...)
        self.system_queue = JobQueue("system", lambda: 1)
        self.system_queue.accent = ACCENT_BLUE
        self.system_queue.job_finished.connect(self.on_job_finished)
        # install/update jobs per component id, shown as progress right next to the component
        self.component_jobs: dict[str, Job] = {}
        self.component_failures: dict[str, Job] = {}  # last failed job, until the next try

    # ---------------------------------------------------------------- modules
    def module(self, mid: str) -> "ToolModule | None":
        return next((m for m in self.modules if m.id == mid), None)

    def modules_accepting(self, path: Path) -> list["ToolModule"]:
        ext = path.suffix.lower()
        return [m for m in self.modules if ext in m.file_extensions()]

    def send_files(self, module_id: str, paths: list[Path], switch: bool = True) -> None:
        m = self.module(module_id)
        if m:
            m.receive_files(paths)
            if switch:
                self.navigate.emit(module_id)

    def handle_arguments(self, args: list[str]) -> None:
        """Command-line args / second-instance args: files and URLs are routed to the right module."""
        files: dict[str, list[Path]] = {}
        for a in args:
            p = Path(a)
            if p.exists():
                targets = self.modules_accepting(p)
                if targets:
                    files.setdefault(targets[0].id, []).append(p)
                continue
            for m in self.modules:
                if m.receive_text(a):
                    self.navigate.emit(m.id)
                    break
        for mid, paths in files.items():
            self.send_files(mid, paths)

    # ---------------------------------------------------------------- jobs
    def on_job_finished(self, job: Job) -> None:
        if (job.state in (JobState.DONE, JobState.FAILED) and job.module_id != "system"
                and not getattr(job, "is_maintenance", False) and not job.no_history):
            history.record_job(job)
        if job.quiet:
            return
        if job.state == JobState.DONE:
            self.notify.emit(job.title, job.detail, "success")
        elif job.state == JobState.FAILED:
            self.notify.emit(job.title, job.error or "Failed", "error")

    def restart_for_update(self) -> None:
        """Close the app, install the downloaded update and open the new version."""
        set_restart_after_update(True)
        if self.window is None or not self.window.close():  # e.g. "tasks still running" -> No
            set_restart_after_update(False)

    def run_component_job(self, comp: Component, install: bool = False,
                          on_done: Callable[[Job], None] | None = None, queue: JobQueue | None = None) -> Job:
        """Install/update a component as a job (system queue unless another queue is given).

        Its progress shows up next to the component (Settings › Updates, home page)."""
        running = self.component_jobs.get(comp.id)
        if running is not None and not running.state.finished:
            return running
        queue = queue or self.system_queue
        verb = "Installing" if install else "Updating"
        fn = comp.do_install if install else comp.do_update
        job = ThreadJob(queue.module_id, f"{verb} {comp.name}", fn, icon="update")
        job.is_maintenance = True
        job.component_id = comp.id
        self.component_jobs[comp.id] = job
        self.component_failures.pop(comp.id, None)

        def done():
            self.component_jobs.pop(comp.id, None)
            if job.state == JobState.FAILED:
                self.component_failures[comp.id] = job
            comp.refresh(online=False)
            if comp.id == "app" and job.state == JobState.DONE:
                self.notify.emit("HyperLoader update ready", "Restart the app to install it.", "success")
            self.component_jobs_changed.emit()
            if on_done:
                on_done(job)
        job.finished.connect(done)
        queue.add(job)
        self.component_jobs_changed.emit()
        return job

    def busy(self) -> int:
        n = sum(m.busy_jobs() for m in self.modules)
        return n + len(self.system_queue.active)


ctx: AppContext | None = None
