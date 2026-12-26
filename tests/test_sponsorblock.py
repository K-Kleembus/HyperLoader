"""SponsorBlock: Off / Mark as chapters / Cut out (1.11; up to 1.10 a checkbox that cut them out)."""
from dataclasses import asdict

from conftest import pump

from hyperloader.modules.ytdlp_options import DownloadOptions

URL = "https://www.youtube.com/watch?v=sponsor001"


def test_the_old_checkbox_keeps_its_meaning():
    assert DownloadOptions(sponsorblock=True).sponsorblock == "remove"
    assert DownloadOptions(sponsorblock=False).sponsorblock == ""
    assert DownloadOptions(sponsorblock="nonsense").sponsorblock == ""
    assert DownloadOptions(**{**asdict(DownloadOptions()), "sponsorblock": "mark"}).sponsorblock == "mark"


def test_arguments(hl, tmp_path):
    yt = hl.module("youtube")
    cut = yt.build_args(URL, DownloadOptions(sponsorblock="remove"), tmp_path)
    assert "--sponsorblock-remove" in cut and "--sponsorblock-mark" not in cut
    mark = yt.build_args(URL, DownloadOptions(sponsorblock="mark", embed_chapters=False), tmp_path)
    assert "--sponsorblock-mark" in mark and "--embed-chapters" in mark and "--sponsorblock-remove" not in mark
    assert mark.count("--embed-chapters") == 1
    off = yt.build_args(URL, DownloadOptions(), tmp_path)
    assert not any(a.startswith("--sponsorblock") for a in off)


def test_sites_without_it_switch_it_off(hl):
    o = hl.module("tiktok").restrict(DownloadOptions(sponsorblock="mark"))
    assert o.sponsorblock == ""


def test_the_choice_is_remembered(hl):
    hl.go("download")
    view = hl.module("download").view
    try:
        view.url_edit.setText(URL)
        view.more_btn.setChecked(True)
        pump(300)
        assert not view.sponsor_box.isHidden() and view.sponsor.accessibleName()
        view.sponsor.setCurrentIndex(view.sponsor.findData("mark"))
        assert view.video_options().sponsorblock == "mark"
        assert hl.settings.get("download.video_options")["sponsorblock"] == "mark"
        view.url_edit.setText("https://www.tiktok.com/@a/video/1")
        pump(300)
        assert view.sponsor_box.isHidden()
    finally:
        view.sponsor.setCurrentIndex(0)
        view.more_btn.setChecked(False)
        view.url_edit.clear()
        pump(100)


def test_without_ffprobe_the_duration_comes_from_ffmpeg():
    """HyperLoader has no ffprobe.exe: yt-dlp needs a file's duration before SponsorBlock changes chapters and
    failed every such download ("ffprobe not found"). The plugin reads it from ffmpeg -i instead."""
    import importlib.util
    from pathlib import Path
    f = Path(__file__).parents[1] / "hyperloader/ytdlp_plugins/hyperloader/yt_dlp_plugins/postprocessor/hl_no_ffprobe.py"
    spec = importlib.util.spec_from_file_location("hl_no_ffprobe", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # without yt-dlp installed: loads, changes nothing
    text = "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':\n  Duration: 00:08:05.44, start: 0.000000, bitrate: 516 kb/s"
    assert abs(mod.duration_from_ffmpeg(text) - 485.44) < 1e-6
    assert mod.duration_from_ffmpeg("  Duration: 01:00:00.00, start") == 3600
    assert mod.duration_from_ffmpeg("  Duration: N/A, bitrate: N/A") is None
    assert mod.duration_from_ffmpeg("") is None
