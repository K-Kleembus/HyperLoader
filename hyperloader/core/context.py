"""AppContext: the one object every module gets. Shared services live here."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QObject, Signal

from . import integration
from .components import Component, components, set_restart_after_update
from .history import history
from .jobs import Job, JobQueue, JobState, ThreadJob
from .links import find_links
from .settings import settings
from .theme import ACCENT_BLUE, theme

if TYPE_CHECKING:
    from .module import ToolModule

log = logging.getLogger("hyperloader")


class AppContext(QObject):
    notify = Signal(str, str, str)   # title, message, level (info|success|error|warning)
    undoable = Signal(str, str, object)  # title, message, callback: a toast with "Undo" (instead of "Are you sure?")
    notify_action = Signal(str, str, str, object)  # title, message, button text, callback: a toast with a button
    navigate = Signal(str)           # module id (or "settings[:section]")
    component_jobs_changed = Signal()  # an install/update of a component started or ended
    choose_tool = Signal(list, list)   # files that several tools can take: paths, module ids -> the window asks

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
        found: list[tuple[Path, list[str]]] = []
        for a in args:
            if a.lower().startswith(integration.SCHEME + ":"):  # from the browser: filled in, never started
                link = integration.link_from_arg(a)
                if link:
                    self.offer_link(link)
                continue
            p = Path(a)
            if p.exists():
                targets = [m.id for m in self.modules_accepting(p)]
                if targets:
                    found.append((p, targets))
                continue
            for m in self.modules:
                if m.receive_text(a):  # a site queues it right away; its tab if pinned, else Download opens
                    hub = self.module("download")
                    self.navigate.emit(hub.target_for([a]).id if m.is_site and hub is not None else m.id)
                    break
        if not found:
            return
        # several tools take all of these files (e.g. audio: Instrumentler, Converter, Transcribe): ask which one
        common = [mid for mid in found[0][1] if all(mid in t for _, t in found)]
        if len(common) > 1 and self.window is not None:
            self.choose_tool.emit([p for p, _ in found], common)
            return
        files: dict[str, list[Path]] = {}
        for p, targets in found:
            files.setdefault(common[0] if common else targets[0], []).append(p)
        for mid, paths in files.items():
            self.send_files(mid, paths)

    def route_text(self, text: str) -> list[str]:
        """Links pasted or dropped anywhere in the app: filled in (nothing starts by itself – options stay the user's
        choice) on the Download tab, or on a site's own tab (``DownloadModule.target_for``), which opens.
        Returns the titles of the tabs that got links."""
        urls = find_links(text)  # the same rule as the Download field ("youtu.be/…" without https too)
        hub = self.module("download")
        if not urls or hub is None:
            return []
        target = hub.target_for(urls, self.window.current if self.window is not None else "")
        if target.offer_link(" ".join(urls)):
            self.navigate.emit(target.id)
            return [target.title]
        return []

    def offer_link(self, url: str) -> bool:
        """A link from the browser: filled in on the Download tab (it picks the site), never started."""
        return bool(self.route_text(url))

    # ---------------------------------------------------------------- jobs
    def on_job_finished(self, job: Job) -> None:
        if (job.state in (JobState.DONE, JobState.FAILED) and job.module_id != "system"
                and not getattr(job, "is_maintenance", False) and not job.no_history):
            history.record_job(job)
        if job.quiet:
            return
        from ..ui.job_list import on_screen
        if on_screen(job):  # its card already says it, right where you're looking: no second message on top
            return
        if job.state == JobState.DONE:
            self.notify.emit(*(job.toast or (job.title, job.detail)), "warning" if job.warning else "success")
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
        n = sum(m.busy_jobs() for m in self.modules if not m.is_site)  # site jobs: counted by the Download tab
        return n + len(self.system_queue.active)

    def user_busy(self) -> int:
        """Tasks the user started (downloads, conversions …) – not app or tool updates in the background."""
        queues = {id(m.queue): m.queue for m in self.modules if m.queue is not None}
        return sum(1 for q in queues.values() for j in q.active if not getattr(j, "is_maintenance", False))


ctx: AppContext | None = None
