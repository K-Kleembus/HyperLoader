"""Keyboard focus, empty lists, toasts, the site strip, the Updates page, AI engines and sign-in files."""
import os
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication, QPushButton

from conftest import pump


# ---------------------------------------------------------------- focus ring only for the keyboard (#43)
def test_tab_focus_shows_a_ring_and_a_click_doesnt(hl):
    b = QPushButton("x", hl.win)
    try:
        QApplication.sendEvent(b, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
        assert b.property("kbfocus") is True
        QApplication.sendEvent(b, QFocusEvent(QEvent.FocusOut, Qt.TabFocusReason))
        assert not b.property("kbfocus")
        QApplication.sendEvent(b, QFocusEvent(QEvent.FocusIn, Qt.MouseFocusReason))
        assert not b.property("kbfocus")
    finally:
        b.deleteLater()


def test_stylesheet_has_a_focus_ring():
    from hyperloader.core import theme as T
    css = T.build_stylesheet(T.ACCENT_BLUE)
    assert 'QPushButton[kbfocus="true"]' in css and T.FOCUS_RING in css


# ---------------------------------------------------------------- empty lists (#48)
def test_empty_recent_list_is_an_empty_state(hl):
    from hyperloader.ui.widgets import EmptyState
    home = hl.module("home")
    home.page()
    home._show_recent([])
    assert home.recent_card.findChildren(EmptyState)


# ---------------------------------------------------------------- toasts (#67)
def test_toast_waits_while_the_mouse_is_on_it(hl):
    from hyperloader.ui.toasts import Toast
    t = Toast(hl.win, "Something failed", "A long explanation", "error")
    try:
        QApplication.sendEvent(t, QEvent(QEvent.Enter))
        assert not t._life.isActive()
        QApplication.sendEvent(t, QEvent(QEvent.Leave))
        assert t._life.isActive()
    finally:
        t.deleteLater()


# ---------------------------------------------------------------- site strip (#64)
def test_strip_ticks_slowly_while_the_window_is_minimized(hl, monkeypatch):
    from PySide6.QtWidgets import QLabel
    from hyperloader.ui.marquee import Marquee
    m = Marquee(lambda: [QLabel(f"Site {i}") for i in range(4)])
    m.setParent(hl.win)
    m.moving = True  # as with Windows' animation effects on (CI runners have them off)
    m.show()
    try:
        monkeypatch.setattr(type(hl.win), "isMinimized", lambda self: True)
        m._tick()
        assert m._timer.interval() == Marquee.IDLE_MS
        monkeypatch.setattr(type(hl.win), "isMinimized", lambda self: False)
        m._tick()
        assert m._timer.interval() == Marquee.FRAME_MS
    finally:
        m.close()
        m.deleteLater()


# ---------------------------------------------------------------- Updates page (#63)
def test_updates_page_is_not_rebuilt_for_every_signal(hl):
    s = hl.module("settings")
    hl.go("settings")
    s.show_section("components") if hasattr(s, "show_section") else None
    pump(200)
    calls = []
    real = s._fill_components
    s._fill_components = lambda: (calls.append(1), real())
    try:
        for _ in range(10):
            hl.ctx.components.changed.emit()
        pump(300)
        assert len(calls) <= 1
    finally:
        s._fill_components = real


# ---------------------------------------------------------------- AI engines (#51, #52)
def test_gpu_version_only_where_card_and_driver_can_run_it():
    from hyperloader.core.engines import gpu_problem, parse_gpus
    gpus = parse_gpus("576.02, 8.9\n")
    assert gpus == [((576, 2), 8.9)] and gpu_problem(gpus, 570, 7.5) == ""
    assert "driver is too old" in gpu_problem(parse_gpus("535.98, 8.6"), 570, 7.5)
    assert "too old for the GPU version" in gpu_problem(parse_gpus("576.02, 6.1"), 570, 7.5)  # a GTX 1080
    assert gpu_problem([], 570, 7.5)
    assert gpu_problem(parse_gpus("576.02, 6.1"), 525, 5.0) == ""  # faster-whisper runs there


def test_compute_on_cpu_installs_the_cpu_version(hl, monkeypatch):
    from hyperloader.core import engines
    eng = hl.module("transcribe").engine
    monkeypatch.setattr(engines, "nvidia_gpus", lambda: [((576,), 8.9)])
    monkeypatch.setattr(engines.settings, "get", lambda k, d=None: "cpu" if k == "transcribe.device" else d)
    assert not eng.use_gpu() and eng.install_size_hint() == eng.size_cpu


def test_install_refused_when_the_drive_is_too_full(hl, monkeypatch, tmp_path):
    import shutil
    from collections import namedtuple
    import pytest
    eng = hl.module("transcribe").engine
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(10**12, 10**12, 200 * 10**6))
    with pytest.raises(RuntimeError, match="Not enough space"):
        eng.check_space(gpu=False)


def test_failed_engine_install_says_why(hl):
    tr = hl.module("transcribe")
    tr.page()
    if tr.engine.installed:
        return
    tr._update_engine_banner("Not enough space on the drive: 0.2 GB free, about 1 GB needed.")
    from PySide6.QtWidgets import QLabel
    assert any("Not enough space" in lb.text() for lb in tr.engine_banner.findChildren(QLabel))


# ---------------------------------------------------------------- sign-in files (#56)
def test_signin_cookies_are_for_the_owner_only(tmp_path):
    from hyperloader.workers.youtube_signin import write_netscape
    out = tmp_path / "youtube_cookies.txt"
    write_netscape([{"name": "SID", "value": "x", "domain": ".youtube.com", "path": "/", "secure": True,
                     "expires": 0}], out)
    if os.name != "nt":
        assert (out.stat().st_mode & 0o077) == 0
    assert "SID" in out.read_text()


def test_file_dialog_starts_in_the_last_folder(hl, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from hyperloader.ui.drop_zone import DropZone
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QPointF
    z = DropZone("Drop", "", {".mp3"}, "convert")
    seen = []
    f = tmp_path / "a.mp3"
    f.write_bytes(b"x")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        staticmethod(lambda parent, title, start, flt: (seen.append(start), ([str(f)], ""))[1]))
    ev = QMouseEvent(QEvent.MouseButtonRelease, QPointF(1, 1), QPointF(1, 1), Qt.LeftButton, Qt.LeftButton,
                     Qt.NoModifier)
    try:
        z.mouseReleaseEvent(ev)
        z.mouseReleaseEvent(ev)
        assert Path(seen[-1]) == tmp_path
    finally:
        z.deleteLater()


# ---------------------------------------------------------------- Undo instead of "Are you sure?" (Lukas)
def _last_undo(hl):
    got = []
    hl.ctx.undoable.connect(lambda title, text, undo: got.append((title, undo)))
    return got


def test_clear_history_can_be_undone(hl):
    from hyperloader.core.history import HistoryEntry
    h = hl.ctx.history
    h.entries.insert(0, HistoryEntry(module_id="youtube", title="Kept", state="done", detail="", outputs=[], log="",
                                     time=1.0))
    got = _last_undo(hl)
    hl.module("settings")._clear_history()  # no dialog
    assert h.entries == [] and got
    got[-1][1]()
    assert h.entries and h.entries[0].title == "Kept"
    h.entries[:] = [e for e in h.entries if e.title != "Kept"]


def test_stop_syncing_can_be_undone():
    from hyperloader.core import sync
    it = sync.add("youtube", "https://www.youtube.com/playlist?list=PLundo", "L", {"mode": "video"})
    sync.archive(it["id"]).write_text("youtube a\n")
    removed = sync.remove(it["id"])
    assert sync.get(it["id"]) is None and not sync.archive(it["id"]).exists()
    sync.restore(removed)
    assert sync.get(it["id"]) and sync.archive(it["id"]).read_text() == "youtube a\n"
    sync.remove(it["id"])


def test_unpin_can_be_undone(hl):
    from hyperloader.core import tabs
    from hyperloader.ui.tab_bar_editor import TabBarEditor
    before = tabs.pinned_ids(hl.ctx.modules)
    ed = TabBarEditor(hl.ctx)
    got = _last_undo(hl)
    try:
        ed.unpin(before[0])
        assert tabs.pinned_ids(hl.ctx.modules) != before and got
        got[-1][1]()
        assert tabs.pinned_ids(hl.ctx.modules) == before
    finally:
        tabs.set_pinned(before)
        ed.deleteLater()


def test_undo_toast_runs_the_undo(hl):
    done = []
    t = hl.win.toasts.show("Removed", "", "info", ("Undo", lambda: done.append(1)))
    t.action_btn.click()
    assert done == [1]
