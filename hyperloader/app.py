"""Application bootstrap and main window."""
from __future__ import annotations

import hashlib
import logging
import sys
import threading

from PySide6.QtCore import QByteArray, QElapsedTimer, QEvent, Qt, QThread, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMainWindow, QMenu, QStackedWidget, QSystemTrayIcon, QVBoxLayout

from .core import components as comp_mod
from .core import errors, integration, sync, tabs
from .core.auto_sync import AutoSync
from .modules import resume
from .core.context import AppContext
from .core.icons import app_icon, icon
from .core.logs import cleanup_old_logs, setup_logging
from .core.paths import (
    APP_DIR, INSTALLED, MIGRATION_LOG, OLD_INSTALLED_OUTPUT, OUTPUT_KEY, output_root, refresh_uninstaller,
    update_uninstall_entry,
)
from .core.settings import settings
from .core.theme import TEXT_MUTED, theme
from .modules import MODULES
from .ui.after_done import AfterDone
from .ui.backdrop import Backdrop
from .ui import motion
from .ui.header import AccentLine, Header
from .ui.tool_chooser import ToolChooser
from .ui import focus
from .ui.toasts import ToastHost
from .ui.dialogs import confirm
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

        settings_m = ctx.module("settings")
        tab = self.header.add_tab(settings_m.id, settings_m.title, settings_m.icon, settings_m.accent, right=True)
        tab.set_shortcut("Ctrl+,")
        ctx.components.changed.connect(lambda t=tab: t.set_badge(len(ctx.components.updates)))
        self._badges: dict[str, int] = {}
        for m in ctx.modules:
            m.badge_changed.connect(lambda n, mid=m.id: self._on_badge(mid, n))
        self._build_tabs()
        # pages of tools in the tab bar are built now, the rest the first time they're opened
        for m in [ctx.module("home"), *tabs.pinned(ctx.modules), ctx.module("more")]:
            self._page_index(m)
        self.header.tab_clicked.connect(self.show_module)
        self.header.tab_menu.connect(self._tab_menu)
        settings.changed.connect(lambda key, _v: self._build_tabs() if key == tabs.KEY else None)
        ctx.navigate.connect(self.navigate)

        # window / taskbar icon shifts color along with the tabs (throttled: a few updates per shift)
        self._icon_clock = QElapsedTimer()
        self._icon_clock.start()
        self._icon_timer = QTimer(self, singleShot=True, interval=40, timeout=self._apply_icon)
        theme.accent_frame.connect(self._on_accent_frame)

        focus.install(QApplication.instance())  # a focus ring for Tab, none for clicks
        self.toasts = ToastHost(self)
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda *_: self.bring_to_front())
        self.tray.messageClicked.connect(self.bring_to_front)
        ctx.notify.connect(self.notify)
        ctx.undoable.connect(lambda title, text, undo: self.toasts.show(title, text, "info", ("Undo", undo)))
        ctx.notify_action.connect(lambda title, text, btn, cb: self.toasts.show(title, text, "info", (btn, cb)))
        self.after_done = AfterDone(ctx, self)  # "when all tasks are done: sleep / shut down"
        self.header.add_right_widget(self.after_done.button)
        ctx.choose_tool.connect(self._choose_tool)
        settings.changed.connect(self._on_integration_setting)

        # links and files: drop them anywhere, or press Ctrl+V outside a text field
        self.setAcceptDrops(True)
        QShortcut(QKeySequence.Paste, self, activated=self.paste_anywhere)
        # Ctrl+1 … Ctrl+9: the tabs from the left (Home, the pinned tools, More); Ctrl+, : Settings
        for n in range(1, 10):
            QShortcut(QKeySequence(f"Ctrl+{n}"), self, activated=lambda n=n: self._goto_tab(n))
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.navigate("settings"))

        geo = settings.get("general.geometry")
        if isinstance(geo, str) and geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        else:
            self.resize(1180, 780)

    # ---------------------------------------------------------------- links and files from anywhere
    def take_links(self, text: str, files: list[str] | None = None) -> bool:
        """Files go to the tool that takes them (asks when several do), links into their tabs."""
        if files:
            self.ctx.handle_arguments(files)
            return True
        opened = self.ctx.route_text(text)
        if len(opened) > 1:
            self.ctx.notify.emit(f"Links filled in: {', '.join(opened)}", "Press Download in each of these tabs.",
                                 "info")
        return bool(opened)

    def paste_anywhere(self) -> None:
        data = QGuiApplication.clipboard().mimeData()
        files = [u.toLocalFile() for u in data.urls() if u.isLocalFile()] if data.hasUrls() else []
        text = data.text() if data.hasText() else ""
        if not self.take_links(text, files):
            self.ctx.notify.emit("No link in clipboard", "Copy a link first.",
                                 "warning")

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        data = e.mimeData()
        urls = data.urls() if data.hasUrls() else []
        files = [u.toLocalFile() for u in urls if u.isLocalFile()]
        text = "\n".join(u.toString() for u in urls if not u.isLocalFile()) or (data.text() if data.hasText() else "")
        if self.take_links(text, files):
            e.acceptProposedAction()
            self.bring_to_front()
        else:
            self.ctx.notify.emit("Nothing to download", "Drop links or video and audio files.", "warning")

    def _goto_tab(self, n: int) -> None:
        left = self.header._left_tabs()
        if 0 < n <= len(left):
            self.navigate(left[n - 1].mid)

    # ---------------------------------------------------------------- tabs
    def _build_tabs(self) -> None:
        """Home, the pinned tools, More - rebuilt whenever the pinned tools change."""
        h = self.header
        h.clear_tabs()
        for n, m in enumerate([self.ctx.module("home"), *tabs.pinned(self.ctx.modules), self.ctx.module("more")], 1):
            b = h.add_tab(m.id, m.title, m.icon, m.accent)
            if n <= 9:
                b.set_shortcut(f"Ctrl+{n}")
        h.tabs_changed()
        for mid, n in self._badges.items():
            if mid in h.tabs:
                h.tabs[mid].set_badge(n)
        self._update_more_badge()
        if self.current:
            h.set_current(self._tab_for(self.current), False)

    def _tab_for(self, mid: str) -> str:
        """The tab that lights up for a page: its own, or "More" for tools that aren't pinned."""
        return mid if mid in self.header.tabs else "more"

    def _on_badge(self, mid: str, n: int) -> None:
        self._badges[mid] = n
        tab = self.header.tabs.get(mid)
        if tab is not None and mid != "settings":
            tab.set_badge(n)
        self._update_more_badge()

    def _update_more_badge(self) -> None:
        more = self.header.tabs.get("more")
        if more is not None:
            # a site's jobs already light up the Download tab when that one is in the bar
            hub_shown = "download" in self.header.tabs
            more.set_badge(sum(n for mid, n in self._badges.items() if mid not in self.header.tabs
                               and not (hub_shown and (m := self.ctx.module(mid)) is not None and m.is_site)))

    def _tab_menu(self, mid: str, pos) -> None:
        if mid == "settings":
            return
        menu = QMenu(self)
        if mid not in tabs.FIXED:
            menu.addAction(icon("pin", TEXT_MUTED), "Remove from tab bar", lambda: self._unpin(mid))
        menu.addAction(icon("settings", TEXT_MUTED), "Edit tab bar …", lambda: self.navigate("settings:tabbar"))
        menu.exec(pos)

    def _page_index(self, m) -> int:
        if m.id not in self.pages:
            self.pages[m.id] = self.stack.addWidget(m.page())
        return self.pages[m.id]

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
        self.current = mid
        # the page switches at once; then the glow shifts color and the underline slides over (140/150 ms).
        # Page first, so both start with the new page on screen instead of trailing behind its build-up.
        idx = self._page_index(m)
        self.stack.setCurrentIndex(idx)
        animate = self.isVisible() and motion.enabled()
        theme.set_current(m.current_accent(), animate)
        self.header.set_current(self._tab_for(mid), animate)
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

    def _unpin(self, mid: str) -> None:
        before = tabs.pinned_ids(self.ctx.modules)
        tabs.toggle(self.ctx.modules, mid)
        m = self.ctx.module(mid)
        self.ctx.undoable.emit(f"{m.title if m else mid} removed from the tab bar", "", lambda: tabs.set_pinned(before))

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

    def _choose_tool(self, paths: list, module_ids: list) -> None:
        """Files from Explorer ("Send to", dropped on the exe) that several tools can take."""
        dlg = ToolChooser(self.ctx, paths, module_ids, self)
        if dlg.exec() and dlg.chosen:
            self.ctx.send_files(dlg.chosen, paths)

    def _on_integration_setting(self, key: str, value) -> None:
        if key not in (integration.PROTOCOL_KEY, integration.SEND_TO_KEY):
            return
        try:
            integration.apply(key, bool(value))
        except OSError as e:
            log.warning("integration %s failed: %s", key, e)
            self.ctx.notify.emit("Couldn't change the Windows integration", errors.friendly(e), "error")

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
        uninstalling = getattr(self.ctx, "uninstalling", False)  # asked already, see the About page
        if busy and settings.get("general.confirm_close") and not uninstalling:
            if not confirm(self, "Quit?", quit_text(busy, self.ctx), "Quit", "Keep running"):
                e.ignore()
                return
        settings.set("general.geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.hide()  # canceling a long queue takes a moment: not with a frozen window on screen
        for m in self.ctx.modules:
            try:
                m.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("shutdown of %s failed", m.id)
        self.ctx.system_queue.cancel_all()
        settings.flush()
        self.tray.hide()
        for srv in self.findChildren(QLocalServer):  # a start from now on opens a new window, not this closing one
            srv.close()
        _release_instance()
        if not uninstalling:
            comp_mod.launch_pending_update()
        e.accept()


def quit_text(busy: int, ctx) -> str:
    """The question on close: open downloads come back at the next start (modules/resume.py), the rest is canceled."""
    hub = ctx.module("download")
    downloads = bool(hub is not None and hub.queue is not None and resume.collect(hub.queue.jobs))
    text = f"{busy} task{'' if busy == 1 else 's'} still running. "
    if downloads:
        return text + "Open downloads can be continued at the next start; anything else is canceled."
    return text + f"{'It' if busy == 1 else 'They'}'ll be canceled."


# ====================================================================== single instance
_instance_lock = None  # held while this app runs (Windows releases it when the process ends, even on a crash)


def _claim_instance() -> bool:
    """True if this is the only HyperLoader (of this folder). The pipe server below only listens once the window
    is built, a second or so after start: two quick double-clicks used to open two apps. A named mutex is taken
    at once."""
    global _instance_lock
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        h = k32.CreateMutexW(None, False, f"Local\\{SERVER_NAME}")
        if not h:
            return True  # can't tell: better one app too many than none
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(ctypes.c_void_p(h))
            return False
        _instance_lock = h
    except Exception:  # noqa: BLE001
        pass
    return True


def _release_instance() -> None:
    """The window is closing: a start from now on is a new app, even if this process takes a while to end
    (a download thread finishing, a slow taskkill)."""
    global _instance_lock
    if _instance_lock:
        try:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(_instance_lock))
        except Exception:  # noqa: BLE001
            pass
        _instance_lock = None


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
    try:
        days = int(settings.get("general.log_days") or 30)
    except (TypeError, ValueError):  # edited by hand
        days = 30

    def cleanup() -> None:  # file work only (thousands of logs, an applied update's old files): off the UI thread
        cleanup_old_logs(days)
        comp_mod.cleanup_old_update()
        refresh_uninstaller()

    threading.Thread(target=cleanup, name="startup-cleanup", daemon=True).start()
    sync.migrate()  # synced links of 1.9.x get their variant (video/audio ...) written down, once
    update_uninstall_entry(VERSION)
    integration.refresh(settings)  # the portable folder may have moved since the last start
    _announce_output_folder(ctx)
    if settings.restored == "backup":  # settings.json couldn't be read (crash while saving, edited by hand)
        ctx.notify.emit("Settings restored", "The file couldn't be read. Your last saved settings are back.",
                        "warning")
    elif settings.restored == "reset":
        ctx.notify.emit("Settings reset", "The file couldn't be read, so everything is back to standard. "
                        "The old file is kept as settings.broken.json.", "warning")
    if comp_mod.last_update_failed():  # logs/update.log of the last run (the cleanup above keeps it)
        ctx.notify.emit("Update not installed",
                        "The old version stays (details in logs/update.log). Try again under Settings › Updates.",
                        "warning")
    online = bool(settings.get("updates.check_on_start"))

    def after_check():
        busy = ctx.busy()
        for c in ctx.components.updates:
            if c.auto_update and c.id != "app" and not busy:
                log.info("auto-updating %s", c.id)
                ctx.run_component_job(c)
        if settings.get("general.sync_on_start"):
            QTimer.singleShot(1000, lambda: _sync_when_idle(ctx))  # after the automatic updates started
        ctx.module("download").offer_resume()  # downloads still open when the app closed last time
        ctx.auto_sync = AutoSync(ctx)  # "Sync every …": checks every few minutes which links are due
        ctx.auto_sync.start()
        app_c = ctx.components.get("app")
        if app_c and app_c.update_available:
            ctx.notify.emit("HyperLoader update available",
                            f"Install version {app_c.latest_version} under Settings › Updates.", "info")

    ctx.components.refresh_all(online, after_check)


def _announce_output_folder(ctx: AppContext) -> None:
    """Installed copies up to 1.5.x saved to Downloads/HyperLoader – say once where things go now."""
    if not INSTALLED or settings.get("general.output_notice_shown") or not settings.is_default(OUTPUT_KEY):
        return
    settings.set("general.output_notice_shown", True)
    if OLD_INSTALLED_OUTPUT.is_dir():
        ctx.notify.emit("New download folder",
                        f"Downloads now go to {output_root()}. Older ones stay in {OLD_INSTALLED_OUTPUT}. "
                        "Change it under Settings › General.", "info")


def _sync_when_idle(ctx: AppContext, tries: int = 0) -> None:
    """Synced links: wait until yt-dlp & co. are updated, then fetch what's new."""
    if ctx.component_jobs and tries < 60:
        QTimer.singleShot(5000, lambda: _sync_when_idle(ctx, tries + 1))
        return
    for m in ctx.modules:
        if m.supports_sync and sync.items(m.id):
            log.info("syncing %d link(s) of %s", len(sync.items(m.id)), m.id)
            m.sync_all()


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
    if not _claim_instance():  # another one is starting right now: hand over as soon as its window listens
        timer = QElapsedTimer()
        timer.start()
        while timer.elapsed() < 15_000:
            if _send_to_running_instance(args):
                log.info("other instance was starting - handed over %d argument(s)", len(args))
                return 0
            QThread.msleep(200)
        log.warning("another instance holds the lock but doesn't answer in 15 s - starting anyway")

    # taskbar groups under our own icon instead of python's
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HyperLoader.App")
    except Exception:  # noqa: BLE001
        pass

    tabs.migrate()  # tab bar / start tab from before the Download tab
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
