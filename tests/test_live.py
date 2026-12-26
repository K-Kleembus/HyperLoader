"""Live streams (1.11): from the start, waiting for a scheduled one, time and size instead of a percent bar."""
import json
import time

from conftest import pump

from hyperloader.modules.ytdlp_info import estimate, live_text, parse_info
from hyperloader.modules.ytdlp_options import DownloadOptions

LIVE = {"title": "Launch", "live_status": "is_live", "formats": [
    {"format_id": "301", "vcodec": "avc1", "acodec": "mp4a", "height": 1080, "tbr": 6000}]}
UPCOMING = {"title": "Premiere", "live_status": "is_upcoming", "release_timestamp": 4_102_444_800, "formats": []}


def test_a_live_link_says_so_instead_of_a_size():
    info = parse_info(LIVE)
    assert info.live and estimate(info, DownloadOptions()) == "Live stream · recorded until it ends"
    up = parse_info(UPCOMING)
    assert up.live and estimate(up, DownloadOptions(mode="audio")).startswith("Live stream, starts ")
    assert live_text(parse_info({**UPCOMING, "release_timestamp": None})) == "Live stream, not started yet"
    assert not parse_info({**LIVE, "live_status": "was_live"}).live


def test_live_arguments(hl, tmp_path):
    yt = hl.module("youtube")
    a = yt.build_args("https://www.youtube.com/watch?v=live1", DownloadOptions(), tmp_path)
    assert "--live-from-start" in a and "--wait-for-video" in a
    off = yt.build_args("https://www.youtube.com/watch?v=live1",
                        DownloadOptions(live_from_start=False, live_wait=False), tmp_path)
    assert "--live-from-start" not in off and "--wait-for-video" not in off
    pl = yt.build_args("https://www.youtube.com/@chan", DownloadOptions(playlist=True), tmp_path)
    assert "--wait-for-video" not in pl and "--live-from-start" in pl  # one premiere mustn't hold up a channel
    subs = yt.build_args("https://www.youtube.com/watch?v=live1", DownloadOptions(mode="subtitles"), tmp_path)
    assert "--live-from-start" not in subs


def _job(hl, tmp_path):
    from test_download_fixes import _job as make
    return make(hl, tmp_path, url="https://www.youtube.com/watch?v=live1")


def test_waiting_for_a_scheduled_stream_shows_the_time_left(hl, tmp_path):
    job = _job(hl, tmp_path)
    job._on_line("[wait] Waiting for 01:23:45 - Press Ctrl+C to try now")
    assert job.detail == "Waiting for the live stream to start · 01:23:45 left" and job.progress is None
    job._on_line("[wait] Remaining time until next attempt: 04:59")
    assert "04:59 left" in job.detail


def test_a_recording_shows_time_and_size_not_percent(hl, tmp_path):
    job = _job(hl, tmp_path)
    job._on_line("[HL:T]" + json.dumps({"format_id": "301", "title": "Launch", "live_status": "is_live"}))
    job._on_progress("  N/A%|2.0MiB/s|Unknown|52428800|3725.4")
    assert job.detail == "Recording live · 1:02:05 · 50 MB · 2.0MiB/s" and job.progress is None
    normal = _job(hl, tmp_path)
    normal._on_progress("Unknown%|NA|NA|1048576|5")  # a site without a size: what's there so far
    assert normal.detail == "Downloading · 1.0 MB"
    normal._on_progress(" 50.0%|1MiB/s|00:10|NA|NA")  # old-style lines still work
    assert normal.detail.startswith("Downloading · 50%")


def test_from_the_start_video_and_audio_count_together(hl, tmp_path):
    """--live-from-start loads video and audio side by side and puts "1: " / "2: " before each progress line (seen
    with a real stream): the card showed "Starting download …" for the whole recording."""
    job = _job(hl, tmp_path)
    job._on_line("[HL:T]" + json.dumps({"format_id": "134+140", "title": "Radio", "live_status": "is_live"}))
    job._on_line("1: [HL:P]  0.0%| 364.61KiB/s|00:00|11084881|21.7")
    assert job.detail.startswith("Recording live · 0:21 · 11 MB")
    job._on_line("2: [HL:P]  0.0%| 314.14KiB/s|00:00|6474518|22.06")
    assert job.detail.startswith("Recording live · 0:22 · 17 MB")  # both streams, the longer time
    assert "KiB/s" not in job.detail and job.progress is None


def test_cancel_while_recording_removes_the_fragments(hl, tmp_path):
    job = _job(hl, tmp_path)
    job.started_at = time.time()
    dest = tmp_path / "Launch.f301.mp4"
    job.streams = [dest]
    frags = [tmp_path / "Launch.f301.mp4.part", tmp_path / "Launch.f301.mp4.part-Frag12",
             tmp_path / "Launch.f301.mp4.ytdl"]
    for f in frags:
        f.write_bytes(b"x")
    job._delete_partials()
    assert not any(f.exists() for f in frags)


def test_the_live_boxes_show_only_for_live_links(hl):
    hl.go("download")
    view = hl.module("download").view
    url = "https://www.youtube.com/watch?v=live1"
    try:
        view.url_edit.setText(url)
        pump(50)
        view._probe_timer.stop()
        view.more_btn.setChecked(True)
        view._set_info(url, parse_info({"title": "Normal", "formats": []}))
        pump(300)
        assert view.cb_live_start.isHidden() and view.cb_live_wait.isHidden()
        view._set_info(url, parse_info(UPCOMING))
        pump(300)
        assert not view.cb_live_start.isHidden() and not view.cb_live_wait.isHidden()
        assert view.size_lbl.text().startswith("Live stream, starts")
        view._set_info(url, parse_info(LIVE))
        pump(300)
        assert not view.cb_live_start.isHidden() and view.cb_live_wait.isHidden()
        view.cb_live_start.setChecked(False)
        assert not view.video_options(url).live_from_start
    finally:
        view.cb_live_start.setChecked(True)
        view.more_btn.setChecked(False)
        view.url_edit.clear()
        pump(100)


def test_only_a_scheduled_stream_waits(hl):
    """--wait-for-video makes yt-dlp retry a deleted, private or ended video forever ("Waiting for the live stream
    to start"): only a link known to be a scheduled stream gets it, the box itself stays as chosen."""
    hl.go("download")
    view = hl.module("download").view
    url = "https://www.youtube.com/watch?v=livewait01"
    try:
        assert view.cb_live_wait.isChecked()
        view.url_edit.setText(url)
        pump(50)
        view._probe_timer.stop()
        assert not view.video_options(url).live_wait  # not looked at (yet): a normal or a dead link
        assert not view.video_options().live_wait  # several links, the clipboard, links from the browser
        view._info_url = url
        view._set_info(url, parse_info({"title": "Normal", "formats": []}))
        pump(100)
        assert not view.video_options(url).live_wait
        view._set_info(url, parse_info(UPCOMING))
        pump(100)
        assert view.video_options(url).live_wait
        view._save_options()
        assert hl.settings.get("download.video_options")["live_wait"] is True  # the choice is kept
    finally:
        view.url_edit.clear()
        pump(100)
