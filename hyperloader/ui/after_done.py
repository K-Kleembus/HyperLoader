""""When all tasks are done: sleep / shut down" – the power button in the header.

Only visible while tasks of the user run (or an action is chosen) – a tool update in the background doesn't
count. The countdown still waits for everything, updates included. The choice is never saved: it applies to the tasks
running now, so the PC can't shut down by surprise on another day. Before anything happens a 60-second countdown
can be canceled; a task started during the countdown cancels it too (the choice stays).
"""
from __future__ import annotations

import ctypes
import logging
import subprocess

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from ..core import errors
from ..core import theme as T
from ..core.icons import icon
from ..core.paths import CREATE_NO_WINDOW, SYSTEM32
from ..core.settings import settings
from .widgets import icon_button

log = logging.getLogger(__name__)

ACTIONS = {"sleep": ("Sleep", "Going to sleep"), "shutdown": ("Shut down", "Shutting down")}
COUNTDOWN = 60   # seconds
TIP = "Sleep or shut down the PC when all tasks are done"
SETTLE_MS = 3000  # between two tasks the queue is briefly empty: wait a moment before calling it "done"


def do_sleep() -> None:
    # SetSuspendState(hibernate=False, force=False, wakeup_events=False); rundll32 can't pass these correctly
    ctypes.windll.powrprof.SetSuspendState(0, 0, 0)


def do_shutdown() -> None:
    settings.flush()  # the app may be ended without a normal quit
    # no /f: apps with unsaved work may still ask, like a normal shutdown
    subprocess.Popen([str(SYSTEM32 / "shutdown.exe"), "/s", "/t", "0"], creationflags=CREATE_NO_WINDOW)


class AfterDone(QObject):
    def __init__(self, ctx, window) -> None:
        super().__init__(window)
        self.ctx, self.window = ctx, window
        self.action = ""  # "" | "sleep" | "shutdown"
        self.perform = {"sleep": do_sleep, "shutdown": do_shutdown}  # replaceable in tests
        self.button = icon_button("power", TIP, self._menu)
        self.button.setVisible(False)
        self._settle = QTimer(self, singleShot=True, interval=SETTLE_MS, timeout=self._maybe_start)
        self._tick = QTimer(self, interval=1000, timeout=self._count)
        self._left = 0
        self._box: QMessageBox | None = None
        for m in ctx.modules:
            m.badge_changed.connect(lambda *_: self._on_activity())
        ctx.system_queue.activity_changed.connect(lambda *_: self._on_activity())
        ctx.component_jobs_changed.connect(self._on_activity)

    # ---------------------------------------------------------------- state
    def _busy(self) -> bool:
        return self.ctx.busy() > 0

    def _on_activity(self) -> None:
        busy = self._busy()
        if busy and self._box is not None:
            self._cancel_countdown("A new task started. Waiting for it to finish.")
        if self.action and not busy:
            self._settle.start()
        self._refresh()

    def _refresh(self) -> None:
        visible = self.ctx.user_busy() > 0 or bool(self.action)
        if (visible, self.action) == getattr(self, "_shown", None):
            return  # nothing to redo: the header relayout below is not free
        self._shown = (visible, self.action)
        self.button.setVisible(visible)
        if self.action:
            what = ACTIONS[self.action][0]
            self.button.setIcon(icon("power", T.WARNING, 40))  # amber: something is going to happen
            self.button.setToolTip(f"{what} when all tasks are done (click to change)")
        else:
            self.button.setIcon(icon("power", T.TEXT_MUTED, 40))
            self.button.setToolTip(TIP)
        self.window.header.tabs_changed()  # the button takes room from the tabs

    def set_action(self, action: str) -> None:
        self.action = action
        if self._box is not None and not action:
            self._cancel_countdown("")
        if action and not self._busy():
            self._settle.start()
        self._refresh()

    def _menu(self) -> None:
        m = QMenu(self.button)
        m.addSection("When all tasks are done")
        group = QActionGroup(m)
        for key, text in (("", "Do nothing"), ("sleep", "Sleep"), ("shutdown", "Shut down")):
            a = QAction(text, m, checkable=True, checked=self.action == key)
            a.triggered.connect(lambda _=False, k=key: self.set_action(k))
            group.addAction(a)
            m.addAction(a)
        m.exec(self.button.mapToGlobal(self.button.rect().bottomLeft()))

    # ---------------------------------------------------------------- countdown
    def _maybe_start(self) -> None:
        if not self.action or self._busy() or self._box is not None:
            return
        what, doing = ACTIONS[self.action]
        self._left = COUNTDOWN
        box = QMessageBox(QMessageBox.Warning, "All tasks are done", "", parent=self.window)
        self._cancel_btn = box.addButton("Cancel", QMessageBox.RejectRole)
        self._now_btn = box.addButton(f"{what} now", QMessageBox.AcceptRole)
        box.setDefaultButton(self._cancel_btn)
        box.setEscapeButton(self._cancel_btn)
        box.buttonClicked.connect(self._on_box_button)
        self._box = box
        self._update_text()
        box.open()
        self._tick.start()
        log.info("after-done countdown started: %s", self.action)
        # the window may be in the background (e.g. a game in front): Windows notification + taskbar flash
        if not self.window.isActiveWindow():
            tray = self.window.tray
            if not tray.isVisible():
                tray.show()
            tray.showMessage(f"{doing} in {COUNTDOWN} seconds", "All tasks are done. Open HyperLoader to cancel.",
                             QSystemTrayIcon.Warning, 10000)
            QApplication.alert(self.window)

    def _update_text(self) -> None:
        if self._box is not None:
            doing = ACTIONS[self.action][1]
            self._box.setText(f"{doing} in {self._left} seconds.")

    def _count(self) -> None:
        self._left -= 1
        if self._left > 0:
            self._update_text()
            return
        self._run()

    def _on_box_button(self, b) -> None:
        if b is self._now_btn:
            self._run()
        else:
            self._cancel_countdown("")
            self.set_action("")

    def _cancel_countdown(self, reason: str) -> None:
        self._tick.stop()
        box, self._box = self._box, None
        if box is not None:
            box.buttonClicked.disconnect(self._on_box_button)
            box.done(0)
            box.deleteLater()
        if reason:
            self.ctx.notify.emit("Countdown canceled", reason, "info")

    def _run(self) -> None:
        action = self.action
        self._cancel_countdown("")
        self.action = ""  # one time only
        self._refresh()
        log.info("all tasks done -> %s", action)
        try:
            self.perform[action]()
        except Exception as e:  # noqa: BLE001
            log.exception("after-done action failed")
            self.ctx.notify.emit("Couldn't " + ACTIONS[action][0].lower(), errors.friendly(e), "error")
