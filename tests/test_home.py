"""Home › Recent: redone once after a burst of finished tasks, only while Home is shown, files checked off
the UI thread."""
from conftest import pump, pump_until


def test_recent_waits_while_home_is_hidden_and_batches(hl, monkeypatch):
    home = hl.module("home")
    hl.go("converter")
    fills = []
    orig = type(home)._fill_recent
    monkeypatch.setattr(type(home), "_fill_recent", lambda self: (fills.append(1), orig(self)))
    for _ in range(10):
        hl.ctx.history.changed.emit()
    pump(400)
    assert fills == []  # Home isn't on screen: nothing done yet
    hl.go("home")
    assert pump_until(lambda: fills, 3) and len(fills) == 1
    for _ in range(10):  # ten tasks finish within a moment
        hl.ctx.history.changed.emit()
    pump(500)
    assert len(fills) == 2


def test_recent_does_not_touch_the_disk_on_the_ui_thread(hl, monkeypatch, tmp_path):
    import threading
    from pathlib import Path
    from hyperloader.core.history import HistoryEntry
    song = tmp_path / "song.mp3"
    song.write_bytes(b"x")
    monkeypatch.setattr(hl.ctx.history, "entries", [HistoryEntry("youtube", "Song", "done", "", [str(song)],
                                                                 str(tmp_path / "log.txt"), 1.0)])
    home = hl.module("home")
    hl.go("home")
    main = threading.main_thread()
    on_ui = []
    real = Path.exists

    def spy(self, *a, **k):
        if threading.current_thread() is main:
            on_ui.append(str(self))
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "exists", spy)
    home._fill_recent()
    pump(400)
    monkeypatch.setattr(Path, "exists", real)
    assert str(song) not in on_ui, on_ui
    from PySide6.QtWidgets import QAbstractButton
    assert any(b.toolTip() == "Show in folder" for b in home.recent_card.findChildren(QAbstractButton))


def test_components_card_is_redone_once_per_burst(hl, monkeypatch):
    home = hl.module("home")
    hl.go("home")
    pump(300)
    fills = []
    orig = type(home)._fill_components
    monkeypatch.setattr(type(home), "_fill_components", lambda self: (fills.append(1), orig(self)))
    for _ in range(14):  # every tool reports version and update check on its own
        hl.ctx.components.changed.emit()
    pump(400)
    assert len(fills) == 1
    hl.go("converter")
    for _ in range(5):
        hl.ctx.components.changed.emit()
    pump(400)
    assert len(fills) == 1  # Home isn't shown
    hl.go("home")
    pump(200)
    assert len(fills) == 2
