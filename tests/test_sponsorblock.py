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
