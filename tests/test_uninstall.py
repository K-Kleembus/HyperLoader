"""Settings › About: uninstall from inside the app; the uninstaller in Settings › Apps is kept current."""
from PySide6.QtWidgets import QPushButton

from conftest import pump


def _about(hl, monkeypatch, exe):
    from hyperloader.modules import settings_page as SP
    monkeypatch.setattr(SP, "UNINSTALLER", exe)
    page = hl.module("settings")._about_page()
    _keep.append(page)  # no parent: else Qt deletes it together with its button
    return [b for b in page.findChildren(QPushButton) if b.text() == "Uninstall"]


_keep = []


def test_no_uninstall_button_without_an_uninstaller(hl, monkeypatch, tmp_path):
    assert _about(hl, monkeypatch, tmp_path / "Uninstall.exe") == []


def test_uninstall_asks_then_hands_over_and_closes(hl, monkeypatch, tmp_path):
    from hyperloader.modules import settings_page as SP
    exe = tmp_path / "Uninstall.exe"
    exe.write_bytes(b"MZ")
    (btn,) = _about(hl, monkeypatch, exe)
    asked, started, closed = [], [], []
    monkeypatch.setattr(SP, "confirm", lambda *a: asked.append(a[1:]) or False)
    monkeypatch.setattr(SP.subprocess, "Popen", lambda args, **k: started.append(args))
    monkeypatch.setattr(hl.ctx.window, "close", lambda: closed.append(1))
    btn.click()
    assert asked and asked[0][2] == "Uninstall" and not started and not closed  # "Cancel": nothing happens
    monkeypatch.setattr(SP, "confirm", lambda *a: True)
    try:
        btn.click()
        assert started == [[str(exe), "/uninstall", str(SP.APP_DIR), "/confirmed"]] and closed
        assert hl.ctx.uninstalling
    finally:
        hl.ctx.uninstalling = False
    pump(50)


def test_installed_copy_gets_the_new_uninstaller(monkeypatch, tmp_path):
    from hyperloader.core import paths
    new = tmp_path / "app" / "Uninstall.exe"
    new.parent.mkdir()
    new.write_bytes(b"new")
    (tmp_path / "Uninstall.exe").write_bytes(b"old, deletes everything")
    monkeypatch.setattr(paths, "INSTALLED", True)
    monkeypatch.setattr(paths, "UNINSTALLER", new)
    monkeypatch.setattr(paths, "SYSTEM_DIR", tmp_path)
    paths.refresh_uninstaller()
    assert (tmp_path / "Uninstall.exe").read_bytes() == b"new"


def test_finished_downloads_just_say_saved():
    import inspect
    from hyperloader.modules import music_base, music_jobs, ytdlp_base, ytdlp_job
    for m in (music_base, music_jobs, ytdlp_base, ytdlp_job):
        assert "Saved to {" not in inspect.getsource(m)  # "Saved to Instagram" read like an upload
