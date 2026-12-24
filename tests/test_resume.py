"""Downloads still open when the app closed come back on the next start (1.11)."""
import json
import time
from dataclasses import asdict

from conftest import pump

from hyperloader.core import sync
from hyperloader.core.jobs import Job
from hyperloader.modules import resume
from hyperloader.modules.ytdlp_job import YtDlpJob
from hyperloader.modules.ytdlp_options import DownloadOptions

URL = "https://www.youtube.com/watch?v=resume0001"


def _yt_job(hl, url=URL, **opts):
    return YtDlpJob(hl.module("youtube"), url, DownloadOptions(**opts))


def test_open_downloads_are_written_down_once_per_link(hl):
    a, b = _yt_job(hl), _yt_job(hl, mode="audio")
    dup = _yt_job(hl)
    done = _yt_job(hl, url="https://www.youtube.com/watch?v=finished01")
    done.state = done.state.DONE
    other = Job("converter", "x.mkv")  # not a download: starts over from the user's own file
    entries = resume.collect([a, b, dup, done, other])
    assert [(e["kind"], e["opts"]["mode"]) for e in entries] == [("ytdlp", "video"), ("ytdlp", "audio")]
    synced = _yt_job(hl, url="https://www.youtube.com/@resumechan", playlist=True, sync_id="abc123")
    assert resume.collect([synced]) == [{"kind": "sync", "module": "youtube", "item": "abc123",
                                         "title": synced.title}]


def test_save_and_load(tmp_path):
    f = tmp_path / "pending.json"
    resume.save([{"kind": "ytdlp", "module": "youtube", "url": URL, "opts": {}}], f)
    assert resume.load(f)[0]["url"] == URL
    resume.save([], f)
    assert not f.exists()  # nothing open: no file
    f.write_text("{ broken", encoding="utf-8")
    assert resume.load(f) == []
    f.write_text(json.dumps([{"kind": "rm -rf"}, 3, {"kind": "music", "module": "spotify", "url": "u"}]))
    assert [d["kind"] for d in resume.load(f)] == ["music"]


def test_continue_queues_them_again(hl, monkeypatch):
    yt, sp = hl.module("youtube"), hl.module("spotify")
    added, links, synced = [], [], []
    monkeypatch.setattr(yt, "add_urls", lambda urls, o=None: added.append((urls, o)))
    monkeypatch.setattr(yt, "sync_item", lambda item: synced.append(item["id"]))
    monkeypatch.setattr(sp, "add_links", lambda urls, songs_only=False: links.append((urls, songs_only)))
    item = sync.add("youtube", "https://www.youtube.com/@resumesync", "R", {"mode": "video"})
    try:
        o = DownloadOptions(mode="audio", audio_format="flac")
        n = resume.requeue(hl.ctx, [
            {"kind": "ytdlp", "module": "youtube", "url": URL, "opts": {**asdict(o), "unknown_later": 1}},
            {"kind": "sync", "module": "youtube", "item": item["id"]},
            {"kind": "sync", "module": "youtube", "item": "gone"},  # stopped syncing meanwhile
            {"kind": "music", "module": "spotify", "url": "https://open.spotify.com/playlist/x"},
            {"kind": "ytdlp", "module": "no-such-site", "url": URL}])
        assert n == 3
        assert added == [([URL], o)] and synced == [item["id"]]
        assert links == [(["https://open.spotify.com/playlist/x"], True)]  # saved songs are skipped
    finally:
        sync.remove(item["id"])


def test_discard_deletes_only_what_they_half_loaded(hl, tmp_path):
    started = time.time()
    part = tmp_path / "Video.f137.mp4.part"
    unmerged = tmp_path / "Video.f140.m4a"
    old = tmp_path / "Older.mp4.part"  # from long before: not this download's
    for f in (part, unmerged, old):
        f.write_bytes(b"x")
    import os
    os.utime(old, (started - 3600, started - 3600))
    resume.discard(hl.ctx, [{"kind": "ytdlp", "module": "youtube", "url": URL, "started": started,
                             "streams": [str(tmp_path / "Video.f137.mp4"), str(unmerged), str(tmp_path / "Older.mp4")]}])
    assert not part.exists() and not unmerged.exists() and old.exists()
    resume.discard(hl.ctx, [{"kind": "ytdlp", "module": "youtube", "url": URL, "started": 0,
                             "streams": [str(tmp_path / "Older.mp4")]}])  # no start time: never guess
    assert old.exists()


def test_closing_keeps_half_loaded_files(hl, tmp_path):
    job = _yt_job(hl)
    job.started_at = time.time()
    job.streams = [tmp_path / "V.f137.mp4"]
    part = tmp_path / "V.f137.mp4.part"
    part.write_bytes(b"x")
    job.keep_partials = True
    job._cancel()
    assert part.exists()
    job.keep_partials = False
    job._cancel()
    assert not part.exists()


def test_the_download_tab_asks_on_start(hl, monkeypatch, tmp_path):
    monkeypatch.setattr(resume, "PENDING_FILE", tmp_path / "pending.json")
    hub = hl.module("download")
    resume.save([{"kind": "ytdlp", "module": "youtube", "url": URL, "opts": {"mode": "audio"}},
                 {"kind": "ytdlp", "module": "youtube", "url": URL + "2", "opts": {}}])
    added = []
    monkeypatch.setattr(hl.module("youtube"), "add_urls", lambda urls, o=None: added.append(urls))
    toasts = []

    def note(*a):
        toasts.append(a)
    hl.ctx.notify_action.connect(note)
    try:
        assert hub.offer_resume() == 2
        pump(300)
        b = hub.view.resume_banner
        assert not b.isHidden() and "2 downloads were still open" in b.text.text()
        assert toasts and toasts[0][2] == "Show"
        hub._save_pending()  # a change in the queue meanwhile: the unanswered ones stay written down
        assert len(resume.load()) == 2
        from PySide6.QtWidgets import QPushButton
        next(x for x in b.findChildren(QPushButton) if x.text() == "Continue").click()
        pump(300)
        assert added == [[URL], [URL + "2"]] and b.isHidden() and hub._restorable == []
        assert resume.load() == []
    finally:
        hl.ctx.notify_action.disconnect(note)


def test_quit_question_says_downloads_come_back(hl):
    from hyperloader.app import quit_text
    q = hl.module("download").queue
    job = q.add(_yt_job(hl, url="https://www.youtube.com/watch?v=quittext01"))
    try:
        assert "continued at the next start" in quit_text(1, hl.ctx)
    finally:
        job.keep_partials = True
        job.cancel()
        q.remove_many([job])
        pump(100)
    assert "canceled" in quit_text(1, hl.ctx)


def test_after_closing_the_list_is_not_overwritten(hl, monkeypatch, tmp_path):
    monkeypatch.setattr(resume, "PENDING_FILE", tmp_path / "pending.json")
    hub = hl.module("download")
    job = hub.queue.add(_yt_job(hl, url="https://www.youtube.com/watch?v=closing001"))
    monkeypatch.setattr(type(hub).__mro__[1], "shutdown", lambda self: None)  # the queue stays (tests go on)
    try:
        hub.shutdown()
        assert job.keep_partials and len(resume.load()) == 1
        job.cancel()
        hub._save_pending()  # the timer after the cancel
        assert len(resume.load()) == 1
    finally:
        hub._closing = False
        hub.queue.remove_many([job])
        pump(100)
