"""Failed downloads say why: yt-dlp's message on the line after "ERROR:" is read, a SoundCloud version that can't
be read is named in the log; the card's "…" menu opens at the button."""
from PySide6.QtCore import QPoint

from conftest import pump, pump_until
from test_music import _job

NETWORK = "Network error. Check your internet connection and try again."
LINES = ["ERROR:", "[download] Got error: HTTPSConnection(host='rr2---sn.googlevideo.com', port=443): Failed to "
         "resolve 'rr2---sn.googlevideo.com' ([Errno 11001] getaddrinfo failed). Giving up after 10 retries"]


def test_music_error_on_the_next_line_is_read(hl, tmp_path):
    from hyperloader.modules.ytdlp_options import friendly_error
    j = _job(hl, tmp_path)
    j.last_error, j._tag = "", "x"
    for line in LINES:
        j._on_line(line)
    assert friendly_error(j.last_error) == NETWORK


def test_video_error_on_the_next_line_is_read(hl):
    from hyperloader.modules.ytdlp_job import YtDlpJob
    from hyperloader.modules.ytdlp_options import DownloadOptions, friendly_error
    j = YtDlpJob(hl.module("youtube"), "https://www.youtube.com/watch?v=abc", DownloadOptions())
    for line in LINES:
        j._on_line(line)
    assert friendly_error(j.last_error) == NETWORK


def test_unreadable_soundcloud_version_is_named_in_the_log(monkeypatch, tmp_path):
    from hyperloader.music import sources
    from hyperloader.music.model import TrackMeta
    meta = TrackMeta(title="Song", artists=["Artist"], duration=200)
    c = sources.Candidate("soundcloud", "https://soundcloud.com/a/song", "Song", ["Artist"], "", 200)
    monkeypatch.setattr(sources, "search_ytmusic", lambda *a, **k: [])
    monkeypatch.setattr(sources, "search_soundcloud", lambda *a, **k: [c])
    monkeypatch.setattr(sources, "_ytdlp_json", lambda *a, **k: None)  # no connection
    said = []
    sources.find(meta, tmp_path / "yt-dlp.exe", sources.SearchSettings(), said.append, exhaustive=True)
    assert any("can't be downloaded" in s and "Song" in s for s in said)


def test_more_menu_opens_at_its_button(hl, monkeypatch):
    from hyperloader.core.jobs import Job
    from hyperloader.ui.job_list import JobCard

    class Fake(Job):
        def _start(self):
            pass

        def _cancel(self):
            pass
    shown = []
    monkeypatch.setattr(JobCard, "_show_menu", staticmethod(lambda m, at: shown.append(at)))
    hl.win.resize(1180, 820)
    hl.go("download")
    q = hl.module("download").queue
    j = q.add(Fake("youtube", "Menu", "MP4"))
    try:
        assert pump_until(lambda: any(c.job is j and c.isVisible() for c in hl.win.findChildren(JobCard)), 5)
        card = next(c for c in hl.win.findChildren(JobCard) if c.job is j and c.isVisible())
        pump(100)
        card.btn_more.click()
        b = card.btn_more
        right = b.mapToGlobal(QPoint(b.width(), b.height()))
        assert shown and abs(shown[0].y() - right.y()) <= 10 and shown[0].x() > card.mapToGlobal(QPoint(card.width() // 2, 0)).x()
    finally:
        j.succeed("ok")
        q.remove_many([j])
        pump(100)


def test_format_on_a_server_that_doesnt_exist_is_skipped(hl, tmp_path):
    """YouTube handed out a server name for format 251 that no DNS knows; 140 of the same song lived elsewhere."""
    from hyperloader.modules.music_jobs import without_formats
    from hyperloader.music.sources import Candidate
    assert without_formats("774/141/251/140/bestaudio/best", {"251"}) == \
        "774/141/140/bestaudio[format_id!=251]/best[format_id!=251]"
    j = _job(hl, tmp_path)
    j.last_error, j._tag, j._tmp, j.used_cookies, j.attempts, j.candidates = "", "x", None, False, [], []
    j.chosen = Candidate("ytmusic", "https://music.youtube.com/watch?v=a", "Song", ["Artist"], "", 200)
    j._fid, j._skip_formats = "", set()
    tries, nexts = [], []
    j._download = lambda c, with_cookies=False: tries.append(set(j._skip_formats))
    j._next_candidate = lambda: nexts.append(1)
    for line in ["[HL:Q]251|opus|129", *LINES]:
        j._on_line(line)
    j._on_finished(1)
    assert tries == [{"251"}] and not nexts  # same song again, without 251
    j._fid = ""  # the next try failed before picking a format (e.g. offline): no endless loop
    j._on_finished(1)
    assert len(tries) == 1 and nexts == [1]


def test_link_moves_to_youtubes_fallback_server():
    """The yt-dlp plugin: a googlevideo server that doesn't answer -> the second node of "mn", number "fvip"."""
    import importlib.util
    from pathlib import Path
    f = Path(__file__).parents[1] / "hyperloader/ytdlp_plugins/hyperloader/yt_dlp_plugins/postprocessor/hl_parallel_http.py"
    spec = importlib.util.spec_from_file_location("hl_parallel_http", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    url = ("https://rr4---sn-2oh0j5-5c.googlevideo.com/videoplayback?expire=1&mn=sn-2oh0j5-5c%2Csn-ajh0j5-5x"
           "&fvip=5&sig=abc")
    assert mod.fallback_url(url, answers=lambda h: "sn-2oh0j5" not in h) == url.replace("rr4---sn-2oh0j5-5c", "rr5---sn-ajh0j5-5x")
    assert mod.fallback_url(url, answers=lambda h: True) is None  # its own server works: untouched
    assert mod.fallback_url("https://example.com/a?mn=sn-a%2Csn-b&fvip=1", answers=lambda h: False) is None
    assert mod.fallback_url(url, answers=lambda h: False) is None  # offline: the fallback is silent too
