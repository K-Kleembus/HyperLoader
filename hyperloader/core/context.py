"""AppContext: the one object every module gets. Shared services live here."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QObject, Signal

from .components import Component, components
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
            self.notify.emit(job.title, job.error or "Fehlgeschlagen", "error")

    def run_component_job(self, comp: Component, install: bool = False,
                          on_done: Callable[[Job], None] | None = None, queue: JobQueue | None = None) -> Job:
        """Install/update a component as a visible job (system queue unless another queue is given)."""
        queue = queue or self.system_queue
        verb = "Installiere" if install else "Aktualisiere"
        fn = comp.do_install if install else comp.do_update
        job = ThreadJob(queue.module_id, f"{verb} {comp.name}", fn, icon="update")
        job.is_maintenance = True

        def done():
            comp.refresh(online=False)
            if on_done:
                on_done(job)
        job.finished.connect(done)
        return queue.add(job)

    def busy(self) -> int:
        n = sum(m.busy_jobs() for m in self.modules)
        return n + len(self.system_queue.active)


ctx: AppContext | None = None
