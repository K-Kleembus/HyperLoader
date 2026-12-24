"""Sync while open (every 1/6/24 h) and the message after a sync (1.11)."""
import time
from types import SimpleNamespace

from hyperloader.core import sync
from hyperloader.core.auto_sync import INTERVAL_KEY, AutoSync, due


def test_due_links_are_those_synced_longer_ago_than_the_interval():
    now = 100_000.0
    items = [{"id": "a", "last_sync": now - 3700}, {"id": "b", "last_sync": now - 100}, {"id": "c", "last_sync": 0}]
    assert [i["id"] for i in due(items, 3600, now, {})] == ["a", "c"]
    # a link whose sync just failed (last_sync unchanged) waits another interval, not five minutes
    assert [i["id"] for i in due(items, 3600, now, {"c": now - 60})] == ["a"]


def test_interval_sync_queues_due_links_and_respects_off(hl, monkeypatch):
    yt = hl.module("youtube")
    calls = []
    monkeypatch.setattr(yt, "sync_item", lambda item: calls.append(item["id"]))
    old = sync.add("youtube", "https://www.youtube.com/@intervalold", "Old", {"mode": "video"})
    fresh = sync.add("youtube", "https://www.youtube.com/@intervalfresh", "Fresh", {"mode": "video"})
    sync.update(fresh["id"], last_sync=time.time())
    auto = AutoSync(hl.ctx)
    try:
        hl.settings.set(INTERVAL_KEY, 0)
        assert auto.check() == 0 and not calls
        hl.settings.set(INTERVAL_KEY, 6)
        auto.check()
        assert old["id"] in calls and fresh["id"] not in calls
        calls.clear()
        auto.check()  # tried a moment ago: not again until the next interval
        assert old["id"] not in calls
        hl.ctx.component_jobs["ytdlp"] = object()  # yt-dlp is being updated: wait
        auto.tried.clear()
        assert auto.check() == 0
    finally:
        hl.ctx.component_jobs.pop("ytdlp", None)
        hl.settings.reset(INTERVAL_KEY)
        sync.remove(old["id"])
        sync.remove(fresh["id"])


def test_the_sync_bar_says_how_often(hl):
    hl.go("download")
    item = sync.add("youtube", "https://www.youtube.com/@intervalbar", "Bar", {"mode": "video"})
    bar = hl.module("download").view.sync_bar
    try:
        hl.settings.set(INTERVAL_KEY, 24)
        bar.refresh()
        assert "every 24 hours" in bar.text.text()
        hl.settings.reset(INTERVAL_KEY)
        bar.refresh()
        assert "on start" in bar.text.text()
    finally:
        sync.remove(item["id"])


# ---------------------------------------------------------------- "3 new videos from <channel>" (B)
def test_a_sync_with_new_videos_says_how_many_and_from_where(hl, tmp_path, monkeypatch):
    import json
    from test_download_fixes import _job
    item = sync.add("youtube", "https://www.youtube.com/@toasttest", "", {"mode": "video"})
    shown = []
    monkeypatch.setattr("hyperloader.ui.job_list.on_screen", lambda job: False)

    def note(*a):
        shown.append(a)
    hl.ctx.notify.connect(note)
    try:
        job = _job(hl, tmp_path, url="https://www.youtube.com/@toasttest", playlist=True, sync_id=item["id"])
        for i in (1, 2, 3):
            job._on_line("[HL:T]" + json.dumps({"playlist_index": i, "n_entries": 9, "title": f"V{i}",
                                                "playlist_title": "Toast Channel"}))
            f = tmp_path / f"V{i}.mp4"
            f.write_bytes(b"x")
            job._on_line(f"[HL:F]{f}")
        job._on_finished(0)
        hl.ctx.on_job_finished(job)
        assert shown[-1][0] == "3 new videos from Toast Channel"
        shown.clear()
        quiet = _job(hl, tmp_path, url="https://www.youtube.com/@toasttest", playlist=True, sync_id=item["id"])
        quiet._on_finished(0)  # nothing new
        hl.ctx.on_job_finished(quiet)
        assert not shown
    finally:
        hl.ctx.notify.disconnect(note)
        sync.remove(item["id"])


def test_a_music_sync_reports_only_new_songs(hl, monkeypatch, tmp_path):
    from hyperloader.core.jobs import JobState
    from hyperloader.modules.music_jobs import CollectionRun
    mod = hl.module("spotify")
    shown = []

    def note(*a):
        shown.append(a)
    mod.ctx.notify.connect(note)
    monkeypatch.setattr(mod.ctx.history, "record_job", lambda job: None)
    col = SimpleNamespace(kind="playlist", kind_label="Playlist", name="Mix", tracks=[1, 2, 3])

    def run(existed):
        r = CollectionRun(mod, col, tmp_path, False)
        r.synced = True
        r.jobs = [SimpleNamespace(state=JobState.DONE, existed=e, main_output=None, log=None) for e in existed]
        r.job_finished()

    try:
        run([True, True, True])
        assert not shown  # everything was there already: silence
        run([True, False, False])
        assert shown[-1][0] == "2 new songs from Mix"
    finally:
        mod.ctx.notify.disconnect(note)
