"""Test setup: the real app, offscreen, in a test installation of its own (build/test-home).

HYPERLOADER_HOME points at a fake portable install, so settings, history, logs and downloads of the tests never
touch the developer's own data/ and Output/. The tools in bin/ are hard-linked in (same drive, no copy).
Every test also checks that no widget opened as a window of its own (a parentless widget made visible flashes
up as a tiny separate window – the bug users saw as "a small rectangle popping up").
"""
from __future__ import annotations

import os
import shutil
import sys
import time
import traceback
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "build" / "test-home"

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ["HYPERLOADER_HOME"] = str(HOME)


def _prepare_home() -> None:
    shutil.rmtree(HOME, ignore_errors=True)
    (HOME / "System" / "bin").mkdir(parents=True, exist_ok=True)  # a virus scanner may hold a file a moment
    (HOME / "HyperLoader.exe").write_bytes(b"")  # marks a portable install (core/paths.py)
    for exe in (ROOT / "bin").glob("*.exe"):
        if (HOME / "System" / "bin" / exe.name).exists():  # left from the last run (couldn't be deleted)
            continue
        try:
            os.link(exe, HOME / "System" / "bin" / exe.name)
        except OSError:
            shutil.copy2(exe, HOME / "System" / "bin" / exe.name)


_prepare_home()
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

_app = QApplication.instance() or QApplication([sys.argv[0]])
_app.setFont(QFont("Segoe UI Variable Text", 10))


def pump(ms: int = 200) -> None:
    """Let Qt run (events, timers, animations) for a while."""
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        _app.processEvents()
        time.sleep(0.003)


def pump_until(cond, timeout: float = 30.0, step: int = 50) -> bool:
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        if cond():
            return True
        pump(step)
    return cond()


class _WindowWatch(QObject):
    """Records every widget that is shown as a top-level window besides the main window."""

    def __init__(self) -> None:
        super().__init__()
        self.main: QWidget | None = None
        self.stray: list[str] = []

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow() and obj is not self.main:
            kind = obj.windowType()
            if kind not in (Qt.Popup, Qt.ToolTip, Qt.Dialog, Qt.Sheet, Qt.Drawer, Qt.SplashScreen):
                stack = "".join(l for l in traceback.format_stack()[:-1] if "hyperloader" in l)
                self.stray.append(f"{type(obj).__name__} {obj.geometry().getRect()}\n{stack[-1500:]}")
        return False


_watch = _WindowWatch()
_app.installEventFilter(_watch)


class HL:
    """The running app: context, window and a few helpers."""

    def __init__(self) -> None:
        from hyperloader.app import MainWindow
        from hyperloader.core import theme as T
        from hyperloader.core.context import AppContext
        from hyperloader.core.settings import settings
        from hyperloader.modules import MODULES
        self.settings = settings
        self.ctx = AppContext()
        for cls in MODULES:
            m = cls(self.ctx)
            self.ctx.modules.append(m)
            settings.register(m.settings_fields())
        T.theme.apply_app(self.ctx.module("home").accent)
        self.win = MainWindow(self.ctx)
        self.win.resize(1180, 820)
        _watch.main = self.win
        self.win.show()
        pump(400)

    def module(self, mid: str):
        return self.ctx.module(mid)

    def go(self, target: str) -> None:
        self.win.navigate(target)
        pump(250)


@pytest.fixture(scope="session")
def hl() -> HL:
    return HL()


@pytest.fixture(autouse=True)
def no_stray_windows():
    _watch.stray.clear()
    yield
    pump(50)
    assert not _watch.stray, "widget(s) opened as a window of their own:\n" + "\n".join(_watch.stray)
