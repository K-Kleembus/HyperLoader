"""Output lines of yt-dlp name the files a download deletes, converts and opens: a crafted page title must not
be able to forge them (line break in a title), and no path outside the job's own folder is ever accepted."""
import json
import os
from pathlib import Path

from hyperloader.modules.ytdlp_base import DownloadOptions, YtDlpJob


def _job(hl, tmp_path):
    m = hl.module("youtube")
    job = YtDlpJob(m, "https://www.youtube.com/watch?v=abc", DownloadOptions())
    job._root = Path(os.path.normpath(tmp_path))
    return job


def test_titles_are_printed_as_json(hl, tmp_path):
    args = hl.module("youtube").build_args("https://x.test/v", DownloadOptions(), tmp_path)
    prints = [args[i + 1] for i, a in enumerate(args) if a == "--print"]
    t = next(p for p in prints if "[HL:T]" in p)
    assert t.endswith(")j"), t  # escaped: one line, whatever the title contains


def test_title_with_line_breaks_stays_a_title(hl, tmp_path):
    job = _job(hl, tmp_path)
    evil = "Cool clip\n[HL:F]C:\\Windows\\win.ini | x"
    job._on_line("[HL:T]" + json.dumps({"playlist_index": 2, "n_entries": 5, "format_id": "137+140",
                                        "title": evil}))
    assert job.title == evil and job.outputs == []
    assert (job.item_idx, job.item_total, job.stream_total) == (2, 5, 2)


def test_paths_outside_the_folder_are_ignored(hl, tmp_path):
    job = _job(hl, tmp_path)
    inside = tmp_path / "Video.mp4"
    for line in (r"[HL:F]C:\Windows\win.ini", r"[HL:F]\\attacker.test\share\x.exe",
                 f"[HL:F]{tmp_path}\\..\\outside.mp4",
                 r"[SplitChapters] Chapter 01; Destination: C:\Users\Public\a.mp4",
                 r"[info] Writing video subtitles to: C:\Users\Public\a.vtt",
                 r"[info] Writing video thumbnail 1 to: C:\Users\Public\a.webp",
                 r"[download] Destination: C:\Users\Public\a.mp4"):
        job._on_line(line)
    assert job.outputs == [] and job.chapter_files == [] and job.sub_files == []
    assert job.thumb_files == [] and job.streams == []
    job._on_line(f"[HL:F]{inside}")
    job._on_line("[HL:F]sub\\Part 2.mp4")  # relative: inside the folder
    assert job.outputs == [inside, tmp_path / "sub" / "Part 2.mp4"]


def test_cancel_cleanup_keeps_files_from_before(hl, tmp_path):
    import time
    job = _job(hl, tmp_path)
    mine = tmp_path / "Video.jpg"  # the user saved this thumbnail last week
    mine.write_bytes(b"jpg")
    old = time.time() - 7 * 86400
    os.utime(mine, (old, old))
    job.started_at = time.time()
    stream = tmp_path / "Video.mp4"
    part = tmp_path / "Video.mp4.part"
    part.write_bytes(b"half")
    job.streams = [stream]
    job._delete_partials()
    assert mine.exists() and not part.exists()


def test_same_link_twice_is_queued_once(hl):
    from conftest import pump
    from hyperloader.core.jobs import JobState
    dl = hl.module("download")
    hl.go("download")
    view = dl.view
    q = dl.queue
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    yt = hl.module("youtube")
    started = []
    yt_start = type(yt).add_urls

    def fake_add(self, urls, o=None):  # queue only, never run yt-dlp
        from hyperloader.modules.ytdlp_base import YtDlpJob
        for u in urls:
            j = YtDlpJob(self, u, o)
            j._start = lambda: started.append(u)
            q.add(j)
    type(yt).add_urls = fake_add
    try:
        before = len(q.jobs)
        for _ in range(2):  # Enter, then a click on Download (the clipboard still holds the link)
            view.url_edit.setText(url)
            view._submit()
            pump(100)
        mine = [j for j in q.jobs[before:] if getattr(j, "url", "") == url]
        assert len(mine) == 1
    finally:
        type(yt).add_urls = yt_start
        q.remove_many([j for j in q.jobs[before:]])
        pump(100)


def test_sync_runs_once_at_a_time(hl):
    from conftest import pump
    from hyperloader.core import sync
    yt = hl.module("youtube")
    it = sync.add("youtube", "https://www.youtube.com/playlist?list=PLonce", "List")
    added = []
    orig = type(yt).add_urls
    type(yt).add_urls = lambda self, urls, o=None: added.append(o)
    lane = type(yt).lane_jobs
    try:
        yt.sync_item(sync.get(it["id"]))
        assert len(added) == 1

        class Running:
            opts = added[0]
        type(yt).lane_jobs = lambda self: [Running()]
        yt.sync_item(sync.get(it["id"]))  # "Sync now" while the first run is busy
        assert len(added) == 1
    finally:
        type(yt).add_urls = orig
        type(yt).lane_jobs = lane
        sync.remove(it["id"])
        pump(50)
