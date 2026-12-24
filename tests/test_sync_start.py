"""Keep in sync with a start (1.11): everything, only the newest N, or only new ones from today on."""
import json

from conftest import pump

from hyperloader.core import sync
from hyperloader.modules.sync_start import (
    ALL, ENTRY_TAG, FROM_NOW, LATEST, Entry, SyncStart, SyncStartJob, archive_lines, parse_entry,
)
from hyperloader.modules.ytdlp_options import DownloadOptions

CHANNEL = "https://www.youtube.com/@synctest"


def _line(**d) -> str:
    return ENTRY_TAG + json.dumps(d)


def test_flat_entries_become_archive_lines():
    e = parse_entry(_line(id="abc", ie_key="Youtube", url="https://www.youtube.com/watch?v=abc"))
    assert e == Entry("abc", "Youtube", "https://www.youtube.com/watch?v=abc", False)
    tab = parse_entry(_line(id="UC1", ie_key="YoutubeTab", url="https://www.youtube.com/@x/videos"))
    assert tab.nested
    assert parse_entry("[youtube:tab] Downloading page 1") is None and parse_entry(ENTRY_TAG + "{broken") is None
    entries = [Entry(str(i), "Youtube", "", False) for i in range(5)] + [Entry("", "", "u", False)]
    assert archive_lines(entries, 2) == (["youtube 2", "youtube 3", "youtube 4"], 1)
    assert archive_lines(entries, 0)[0][0] == "youtube 0"


def _job(hl, start, monkeypatch):
    yt = hl.module("youtube")
    calls = []
    monkeypatch.setattr(yt, "sync_item", lambda item: calls.append(item["id"]))
    item = sync.add("youtube", CHANNEL, "Sync test", {"mode": "video"})
    job = SyncStartJob(yt, item, start)
    return job, item, calls


def test_only_the_newest_marks_the_rest_and_starts_the_sync(hl, monkeypatch):
    job, item, calls = _job(hl, SyncStart(LATEST, 2), monkeypatch)
    try:
        job._on_line(_line(id="tab", ie_key="YoutubeTab", url=CHANNEL + "/videos"))
        assert job.pending == [CHANNEL + "/videos"]  # a channel's tabs are listed in turn
        job.pending = []
        for i in range(5):
            job._on_line(_line(id=f"v{i}", ie_key="Youtube", url=f"https://youtu.be/v{i}"))
        job._write()
        lines = sync.archive(item["id"]).read_text(encoding="utf-8").split()
        assert "v0" not in lines and "v1" not in lines and lines.count("youtube") == 3
        assert calls == [item["id"]] and job.state.value == "done"
    finally:
        sync.remove(item["id"])


def test_only_new_ones_from_today_downloads_nothing(hl, monkeypatch):
    job, item, calls = _job(hl, SyncStart(FROM_NOW), monkeypatch)
    try:
        for i in range(3):
            job._on_line(_line(id=f"n{i}", ie_key="Youtube", url=""))
        job._write()
        assert sync.archive(item["id"]).read_text(encoding="utf-8").count("youtube n") == 3
        assert not calls and sync.get(item["id"])["last_sync"] > 0
        assert "3 older skipped" in job.detail
    finally:
        sync.remove(item["id"])


def test_a_list_that_cant_be_read_is_not_kept_in_sync(hl, monkeypatch):
    job, item, _calls = _job(hl, SyncStart(FROM_NOW), monkeypatch)
    monkeypatch.setattr(job.module, "cookies_on_error", lambda: False)
    job.state = job.state.RUNNING
    job._on_line("ERROR: [youtube:tab] This channel does not exist.")
    job._on_finished(CHANNEL, 1)
    assert job.state.value == "failed" and sync.get(item["id"]) is None
    assert "not kept in sync" in job.error


def test_marking_twice_keeps_one_line_each(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "SYNC_DIR", tmp_path)
    sync.mark_downloaded("x", ["youtube a", "youtube b", "youtube a"])
    sync.mark_downloaded("x", ["youtube b", "youtube c"])
    assert (tmp_path / "x.txt").read_text(encoding="utf-8").split("\n") == ["youtube a", "youtube b", "youtube c", ""]


def test_an_already_synced_link_just_syncs(hl, monkeypatch):
    yt = hl.module("youtube")
    calls = []
    monkeypatch.setattr(yt, "sync_item", lambda item: calls.append(item["id"]))
    o = yt.restrict(DownloadOptions(mode="video", playlist=True))
    item = sync.add("youtube", CHANNEL, "Sync test", yt.sync_options(o))
    try:
        assert yt.is_synced(CHANNEL, o)
        before = len(hl.module("download").queue.active)
        yt.keep_in_sync(CHANNEL, o, "", SyncStart(FROM_NOW))
        assert calls == [item["id"]] and len(hl.module("download").queue.active) == before
    finally:
        sync.remove(item["id"])


def test_the_dialog_names_a_playlist_honestly(hl):
    from hyperloader.ui.sync_start_dialog import SyncStartDialog
    d = SyncStartDialog(1, channels=True, last=SyncStart(LATEST, 5), parent=hl.win)
    assert d.rb_latest.text() == "Only the newest" and d.choice() == SyncStart(LATEST, 5)
    d.rb_new.setChecked(True)
    assert d.choice().mode == FROM_NOW
    d.deleteLater()
    p = SyncStartDialog(2, channels=False, last=SyncStart(), parent=hl.win)
    assert p.rb_latest.text() == "Only the first" and p.choice().mode == ALL
    assert p.count.accessibleName()
    p.count.setValue(7)  # typing a number picks that choice
    assert p.choice() == SyncStart(LATEST, 7)
    p.deleteLater()


def test_keep_in_sync_asks_once_and_cancel_queues_nothing(hl, monkeypatch):
    hl.go("download")
    view = hl.module("download").view
    asked = []
    monkeypatch.setattr(view, "ask_sync_start", lambda n, channels, latest=0: asked.append((n, channels)))  # returns None
    links = f"{CHANNEL} https://www.youtube.com/@synctest2"
    view.url_edit.setText(links)
    pump(50)
    view.more_btn.setChecked(True)
    view.cb_sync.setChecked(True)
    before = len(hl.module("download").queue.active)
    try:
        view._submit()
        assert asked == [(2, True)]
        assert len(hl.module("download").queue.active) == before
        assert view.url_edit.text() == links and view.cb_sync.isChecked()  # nothing lost
        assert not sync.find("youtube", CHANNEL, {"mode": "video"})
    finally:
        view.cb_sync.setChecked(False)
        view.more_btn.setChecked(False)
        view.url_edit.clear()
        pump(100)


def test_canceling_while_waiting_drops_the_link(hl, monkeypatch):
    job, item, _calls = _job(hl, SyncStart(LATEST, 3), monkeypatch)
    job.cancel()
    assert sync.get(item["id"]) is None and job.state.value == "canceled"


# ---------------------------------------------------------------- only the newest N of a playlist/channel (#1)
def test_only_the_newest_n_stops_yt_dlp_after_n(hl, tmp_path):
    yt = hl.module("youtube")
    a = yt.build_args(CHANNEL, DownloadOptions(playlist=True, latest=5), tmp_path)
    assert a[a.index("--max-downloads") + 1] == "5"
    single = yt.build_args("https://www.youtube.com/watch?v=x", DownloadOptions(latest=5), tmp_path)
    assert "--max-downloads" not in single  # one video: nothing to limit
    thumbs = yt.build_args(CHANNEL, DownloadOptions(mode="thumbnail", playlist=True, latest=3), tmp_path)
    assert "--max-downloads" in thumbs
    synced = yt.build_args(CHANNEL, DownloadOptions(playlist=True, latest=5, sync_id="abc"), tmp_path)
    assert "--max-downloads" not in synced  # a sync takes what's new, however much


def test_stopping_after_n_is_done_not_failed(hl, tmp_path, monkeypatch):
    from test_download_fixes import _job
    monkeypatch.setattr(hl.module("youtube"), "cookies_on_error", lambda: False)
    job = _job(hl, tmp_path, url=CHANNEL, playlist=True, latest=2)
    for i in (1, 2):
        job._on_line("[HL:T]" + json.dumps({"playlist_index": i + 3, "n_entries": 300, "title": f"V{i}",
                                            "playlist_title": "Chan"}))
        assert job.item_total == 2 and job.item_idx == i  # "(1/2)", not "(4/300)"
        f = tmp_path / f"V{i}.mp4"
        f.write_bytes(b"x")
        job._on_line(f"[HL:F]{f}")
    job._on_finished(101)
    assert job.state.value == "done" and not job.warning and "2 files" in job.detail


def test_the_newest_n_box_is_named_honestly(hl):
    hl.go("download")
    view = hl.module("download").view
    try:
        view.url_edit.setText(CHANNEL)
        pump(50)
        assert view.cb_latest.text() == "Only the newest"
        view.url_edit.setText("https://www.youtube.com/playlist?list=PLabc")
        pump(50)
        assert view.cb_latest.text() == "Only the first"
        view.more_btn.setChecked(True)
        pump(300)
        assert not view.latest_box.isHidden()
        view.sp_latest.setValue(4)  # typing a number ticks the box
        assert view.cb_latest.isChecked() and view.video_options().latest == 4
        assert "only 4" in view.video_options().summary() or not view.video_options().playlist
        view.url_edit.setText("https://www.youtube.com/watch?v=single1")  # one video: nothing to limit
        pump(300)
        assert view.latest_box.isHidden() and view.video_options().latest == 0
    finally:
        view.cb_latest.setChecked(False)
        view.more_btn.setChecked(False)
        view.url_edit.clear()
        pump(100)
