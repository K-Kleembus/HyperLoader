"""Application bootstrap and main window."""
from __future__ import annotations

import hashlib
import logging
import sys

from PySide6.QtCore import QByteArray, QElapsedTimer, QEvent, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QMessageBox, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
)

from .core import components as comp_mod
from .core.context import AppContext
from .core.icons import app_icon
from .core.logs import cleanup_old_logs, setup_logging
from .core.paths import APP_DIR, MIGRATION_LOG
from .core.settings import settings
from .core.theme import theme
from .modules import MODULES
from .ui.backdrop import Backdrop
from .ui.header import AccentLine, Header
from .ui.widgets import PageHeader, ToastHost
from .version import APP_NAME, VERSION

log = logging.getLogger("hyperloader")
SERVER_NAME = "HyperLoader-" + hashlib.md5(str(APP_DIR).lower().encode()).hexdigest()[:10]


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        ctx.window = self
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(940, 640)
        self.current = ""

        self.header = Header()
        self.stack = QStackedWidget()
        self.pages: dict[str, int] = {}
        central = Backdrop()  # paints the background + accent glow behind every page
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(AccentLine())
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        for m in ctx.modules:
            if m.id == "settings":
                tab = self.header.add_tab(m.id, m.title, m.icon, m.accent, right=True)
                ctx.components.changed.connect(lambda t=tab: t.set_badge(len(ctx.components.updates)))
            elif m.show_in_tabs:
                tab = self.header.add_tab(m.id, m.title, m.icon, m.accent)
                m.badge_changed.connect(tab.set_badge)
            self.pages[m.id] = self.stack.addWidget(m.page())
        self.header.tab_clicked.connect(self.show_module)
        ctx.navigate.connect(self.navigate)

        # window / taskbar icon shifts color along with the tabs (throttled: a few updates per shift)
        self._icon_clock = QElapsedTimer()
        self._icon_clock.start()
        self._icon_timer = QTimer(self, singleShot=True, interval=40, timeout=self._apply_icon)
        theme.accent_frame.connect(self._on_accent_frame)

        self.toasts = ToastHost(self)
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda *_: self.bring_to_front())
        ctx.notify.connect(self.notify)

        geo = settings.get("general.geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        else:
            self.resize(1180, 780)

    # ---------------------------------------------------------------- navigation
    def navigate(self, target: str) -> None:
        mid, _, section = target.partition(":")
        self.show_module(mid)
        if section and mid == "settings":
            self.ctx.module("settings").show_section(section)

    def show_module(self, mid: str) -> None:
        m = self.ctx.module(mid)
        if not m or mid == self.current:
            return
        prev = self.ctx.module(self.current)
        self.current = mid
        animate = self.isVisible()
        theme.set_current(m.accent, animate)  # page carries its own stylesheet -> instant; the frame shifts
        self.header.set_current(mid, animate)
        self.stack.setCurrentIndex(self.pages[mid])
        head = self.stack.widget(self.pages[mid]).findChild(PageHeader)
        if head is not None and animate:  # title swaps with the slash sweep
            old = self.stack.widget(self.pages[prev.id]).findChild(PageHeader) if prev else None
            head.play_from(old.state if old is not None else None)
        settings.set("general.last_tab", mid)
        m.on_activated()

    def _on_accent_frame(self, _a) -> None:
        if self._icon_clock.elapsed() >= 40:
            self._apply_icon()
        elif not self._icon_timer.isActive():
            self._icon_timer.start()  # makes sure the last frame lands

    def _apply_icon(self) -> None:
        self._icon_clock.restart()
        a = theme.shown
        self.setWindowIcon(app_icon(a.start, a.stop, a.mid, sizes=(16, 24, 32, 48, 64)))

    # ---------------------------------------------------------------- notifications
    def notify(self, title: str, text: str, level: str) -> None:
        mode = settings.get("general.notifications")
        if mode == "off":
            return
        if mode == "smart" and not self.isActiveWindow() and level in ("success", "error"):
            if not self.tray.isVisible():
                self.tray.show()
            icon = QSystemTrayIcon.Critical if level == "error" else QSystemTrayIcon.Information
            self.tray.showMessage(title, text, icon, 5000)
            QApplication.alert(self)
        self.toasts.show(title, text, level)

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    # ---------------------------------------------------------------- events
    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.toasts.relayout()

    def changeEvent(self, e) -> None:  # noqa: N802
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            m = self.ctx.module(self.current)
            if m:
                m.on_app_activated()
        super().changeEvent(e)

    def closeEvent(self, e) -> None:  # noqa: N802
        busy = self.ctx.busy()
        if busy and settings.get("general.confirm_close"):
            r = QMessageBox.question(self, "Quit?",
                                     f"{busy} task{'' if busy == 1 else 's'} still running. "
                                     "Quit anyway? Running tasks will be canceled.")
            if r != QMessageBox.Yes:
                e.ignore()
                return
        settings.set("general.geometry", bytes(self.saveGeometry().toBase64()).decode())
        for m in self.ctx.modules:
            try:
                m.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("shutdown of %s failed", m.id)
        self.ctx.system_queue.cancel_all()
        self.tray.hide()
        comp_mod.launch_pending_update()
        e.accept()


# ====================================================================== single instance
def _send_to_running_instance(args: list[str]) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if not sock.waitForConnected(400):
        return False
    sock.write("\n".join(["__activate__", *args]).encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _start_server(window: MainWindow, ctx: AppContext) -> QLocalServer:
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer(window)

    def on_conn():
        s = server.nextPendingConnection()

        def read():
            data = bytes(s.readAll()).decode("utf-8", "replace").split("\n")
            window.bring_to_front()
            args = [a for a in data if a and a != "__activate__"]
            if args:
                ctx.handle_arguments(args)
        s.readyRead.connect(read)

    server.newConnection.connect(on_conn)
    server.listen(SERVER_NAME)
    return server


# ====================================================================== startup tasks
def _startup_checks(ctx: AppContext) -> None:
    cleanup_old_logs(int(settings.get("general.log_days") or 30))
    comp_mod.cleanup_old_update()
    online = bool(settings.get("updates.check_on_start"))

    def after_check():
        busy = ctx.busy()
        for c in ctx.components.updates:
            if c.auto_update and c.id != "app" and not busy:
                log.info("auto-updating %s", c.id)
                ctx.run_component_job(c)
        app_c = ctx.components.get("app")
        if app_c and app_c.update_available:
            ctx.notify.emit("HyperLoader update available",
                            f"Version {app_c.latest_version} – install it under Settings › Updates.", "info")

    ctx.components.refresh_all(online, after_check)


def run() -> int:
    setup_logging()
    log.info("===== %s %s starting (%s) =====", APP_NAME, VERSION, APP_DIR)
    for line in MIGRATION_LOG:
        log.info("folder layout: %s", line)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(app_icon())
    app.setFont(QFont("Segoe UI Variable Text", 10))
    app.setQuitOnLastWindowClosed(True)

    args = sys.argv[1:]
    if _send_to_running_instance(args):
        log.info("already running - handed over %d argument(s)", len(args))
        return 0

    # taskbar groups under our own icon instead of python's
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HyperLoader.App")
    except Exception:  # noqa: BLE001
        pass

    ctx = AppContext()
    for cls in MODULES:
        m = cls(ctx)
        ctx.modules.append(m)
        settings.register(m.settings_fields())
        for c in m.components():
            ctx.components.add(c)
    theme.apply_app(ctx.module("home").accent)

    win = MainWindow(ctx)
    _server = _start_server(win, ctx)  # noqa: F841
    start = settings.get("general.start_tab") or "home"
    if start == "last":
        start = settings.get("general.last_tab") or "home"
    win.show_module(start if ctx.module(start) and start != "settings" else "home")
    win.show()
    if args:
        QTimer.singleShot(300, lambda: ctx.handle_arguments(args))
    QTimer.singleShot(800, lambda: _startup_checks(ctx))
    code = app.exec()
    log.info("exit %s", code)
    return code
