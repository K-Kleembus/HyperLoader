"""Idea: Home lists the tools only when one needs something; otherwise one line."""
from conftest import pump


def _texts(card):
    from PySide6.QtWidgets import QLabel
    return [w.text() for w in card.findChildren(QLabel) if w.isVisibleTo(card)]


def test_all_fine_is_one_line(hl, monkeypatch):
    home = hl.module("home")
    hl.go("home")
    for c in hl.ctx.components.items:
        monkeypatch.setattr(type(c), "installed", property(lambda self: True), raising=False)
        monkeypatch.setattr(c, "latest_version", None, raising=False)
        monkeypatch.setattr(c, "checking", False, raising=False)
    monkeypatch.setattr(hl.ctx, "component_failures", {})
    home._fill_components()
    pump(100)
    texts = _texts(home.comp_card)
    assert "All up to date" in texts and "FFmpeg" not in texts


def test_a_missing_tool_is_listed(hl, monkeypatch):
    home = hl.module("home")
    hl.go("home")
    ff = hl.ctx.components.get("ffmpeg")
    monkeypatch.setattr(type(ff), "installed", property(lambda self: self.id != "ffmpeg"), raising=False)
    home._fill_components()
    pump(100)
    texts = _texts(home.comp_card)
    assert "FFmpeg" in texts and "All up to date" not in texts
