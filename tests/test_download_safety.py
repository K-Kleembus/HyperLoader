"""Output lines of yt-dlp name the files a download deletes, converts and opens: a crafted page title must not
be able to forge them (line break in a title), and no path outside the job's own folder is ever accepted."""
import json
import os
from pathlib import Path

from hyperloader.modules.ytdlp_options import DownloadOptions
from hyperloader.modules.ytdlp_job import YtDlpJob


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
    dl = hl.module("download")
    hl.go("download")
    view = dl.view
    q = dl.queue
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    yt = hl.module("youtube")
    started = []
    yt_start = type(yt).add_urls

    def fake_add(self, urls, o=None):  # queue only, never run yt-dlp
        from hyperloader.modules.ytdlp_job import YtDlpJob
        for u in urls:
            j = YtDlpJob(self, u, o)
            j._start = lambda u=u: started.append(u)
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


def test_m3u_names_stay_on_one_line(hl, tmp_path):
    from types import SimpleNamespace
    from hyperloader.modules.music_jobs import CollectionRun
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    meta = SimpleNamespace(duration=200, artist="Band\n\\\\evil.test\\share\\x.exe", title="T")
    job = SimpleNamespace(main_output=song, meta=meta)
    run = CollectionRun.__new__(CollectionRun)
    run.col, run.folder, run.jobs = SimpleNamespace(name="List\r\nC:\\x.exe"), tmp_path, [job]
    run._write_m3u([song])
    text = next(tmp_path.glob("*.m3u8")).read_text(encoding="utf-8").splitlines()
    assert text == ["#EXTM3U", "#PLAYLIST:List C:\\x.exe", "#EXTINF:200,Band \\\\evil.test\\share\\x.exe - T", "a.mp3"]


def test_covers_only_from_web_addresses():
    from hyperloader.modules.music_jobs import full_size
    assert full_size("file:///C:/Users/me/secret.jpg") == []
    assert full_size("https://i.scdn.co/image/ab67616d0000b273abc")[0].endswith("ab67616d000082c1abc")


def test_windows_tools_by_full_path():
    import inspect
    from hyperloader.core import paths, process
    from hyperloader.ui import after_done
    src = inspect.getsource(process) + inspect.getsource(paths) + inspect.getsource(after_done)
    for bare in ('["taskkill"', '["explorer"', '["shutdown"'):
        assert bare not in src


def test_kill_ends_the_whole_process_tree(hl):
    import subprocess
    from conftest import pump_until
    from hyperloader.core.paths import SYSTEM32
    from hyperloader.core.process import ProcessRunner

    def pings() -> int:
        out = subprocess.run([str(SYSTEM32 / "tasklist.exe"), "/FI", "IMAGENAME eq PING.EXE", "/NH"],
                             capture_output=True, text=True).stdout
        return out.upper().count("PING.EXE")
    before = pings()
    # cmd starts ping as a child: like yt-dlp.exe, whose real work runs in a child process
    r = ProcessRunner(str(SYSTEM32 / "cmd.exe"), ["/c", str(SYSTEM32 / "PING.EXE"), "-n", "60", "127.0.0.1"])
    gone = []
    r.start()
    assert pump_until(lambda: pings() > before, 10)
    r.kill(then=lambda: gone.append(True))
    assert pump_until(lambda: gone, 10)
    assert pings() == before  # the child is gone too, not orphaned


def test_timed_out_tool_does_not_leave_children_or_hang():
    import subprocess
    import time
    from hyperloader.core.paths import SYSTEM32
    from hyperloader.core.process import run_capture

    def pings() -> int:
        out = subprocess.run([str(SYSTEM32 / "tasklist.exe"), "/FI", "IMAGENAME eq PING.EXE", "/NH"],
                             capture_output=True, text=True).stdout
        return out.upper().count("PING.EXE")
    before = pings()
    t = time.monotonic()
    # a child (ping) keeps the output pipe open after its parent (cmd) is killed: the wait used to hang here
    code, out = run_capture([SYSTEM32 / "cmd.exe", "/c", SYSTEM32 / "PING.EXE", "-n", "30", "127.0.0.1"], timeout=1)
    assert (code, out) == (-1, "Timed out")
    assert time.monotonic() - t < 15
    assert pings() == before


def test_cancel_stops_a_silent_tool():
    import subprocess
    import time
    from hyperloader.core.paths import SYSTEM32
    from hyperloader.core.process import run_streaming

    def pings() -> int:
        out = subprocess.run([str(SYSTEM32 / "tasklist.exe"), "/FI", "IMAGENAME eq PING.EXE", "/NH"],
                             capture_output=True, text=True).stdout
        return out.upper().count("PING.EXE")
    before = pings()
    t = time.monotonic()
    # prints nothing for 30 s (like uv resolving packages): a cancel must still end it
    code = run_streaming([SYSTEM32 / "cmd.exe", "/c", f"{SYSTEM32 / 'PING.EXE'} -n 30 127.0.0.1 >NUL"], lambda _l: None,
                         should_cancel=lambda: time.monotonic() - t > 1)
    assert code == -1 and time.monotonic() - t < 10
    assert pings() == before
