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
