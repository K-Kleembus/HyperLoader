"""Cookie settings say what works: YouTube uses its sign-in (no "read from browser"), other sites offer reading
cookies only from Firefox and only when it's installed; clicking the open tab again keeps it selected."""
from conftest import pump


def _fields(m):
    return {f.key: f for f in m.settings_fields()}


def test_youtube_has_no_browser_cookies(hl):
    f = _fields(hl.module("youtube"))
    assert "youtube.cookies_browser" not in f
    assert "browser" not in [v for _t, v in f["youtube.cookies_mode"].choices]


def test_old_browser_setting_falls_back_on_youtube(hl):
    s = hl.settings
    s._data["youtube.cookies_mode"] = "browser"  # chosen with an older version (e.g. Opera, which never worked)
    try:
        assert s.get("youtube.cookies_mode") == "on_error"
        assert "--cookies-from-browser" not in hl.module("youtube").cookie_args(force=True)
    finally:
        s._data.pop("youtube.cookies_mode", None)


def test_other_sites_offer_firefox_only_when_installed(hl, monkeypatch):
    from hyperloader.modules import ytdlp_base
    ig = hl.module("instagram")
    monkeypatch.setattr(ytdlp_base, "firefox_installed", lambda: False)
    f = _fields(ig)
    assert "instagram.cookies_browser" not in f
    assert "browser" not in [v for _t, v in f["instagram.cookies_mode"].choices]
    monkeypatch.setattr(ytdlp_base, "firefox_installed", lambda: True)
    assert "browser" in [v for _t, v in _fields(ig)["instagram.cookies_mode"].choices]
    # registered at start, without Firefox: with it, the field offers "from Firefox"
    monkeypatch.setattr(hl.settings._fields["instagram.cookies_mode"], "choices", ig.cookie_choices())
    hl.settings._data["instagram.cookies_mode"] = "browser"
    try:
        assert ig.cookie_args(force=False) == ["--cookies-from-browser", "firefox"]
    finally:
        hl.settings._data.pop("instagram.cookies_mode", None)


def test_clicking_the_open_tab_again_keeps_it_selected(hl):
    hl.go("download")
    pump(100)
    tab = hl.win.header.tabs["download"]
    assert tab.isChecked()
    tab.click()
    pump(100)
    assert tab.isChecked()  # its icon stays in the theme color


def test_options_open_like_a_curtain(hl, monkeypatch):
    """While the options panel grows, its rows keep their size (only cut off at the bottom) and the row above
    stays where it is. Squeezed into the changing height, rows overlapped and the mode row jumped."""
    import time
    from PySide6.QtWidgets import QApplication, QCheckBox
    from hyperloader.ui import motion
    monkeypatch.setattr(motion, "enabled", lambda: True)
    hl.win.resize(1180, 820)
    hl.go("download")
    v = hl.module("download").view
    v.url_edit.setText("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    pump(600)
    v.more_btn.setChecked(False)
    pump(400)
    y0 = v.mode.mapTo(hl.win, v.mode.rect().topLeft()).y()
    v.more_btn.setChecked(True)
    boxes = [b for b in v.video_more.findChildren(QCheckBox) if not b.isHidden()]
    seen = 0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 0.3:
        QApplication.processEvents()
        if 0 < v.video_more.height() < v.video_more.sizeHint().height():  # mid-animation
            seen += 1
            assert all(b.height() >= b.sizeHint().height() for b in boxes)
            assert v.mode.mapTo(hl.win, v.mode.rect().topLeft()).y() == y0
    assert seen  # the check ran while it moved
    v.more_btn.setChecked(False)
    pump(400)
