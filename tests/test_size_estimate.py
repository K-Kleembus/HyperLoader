"""Size and resolution before the download (1.11): read from the formats yt-dlp -J lists for the pasted link."""
from dataclasses import replace

from conftest import pump

from hyperloader.modules.ytdlp_info import MediaInfo, estimate, human_size, parse_info
from hyperloader.modules.ytdlp_options import DownloadOptions

MB = 1024 ** 2


def _video(**over):
    d = {
        "title": "Clip", "duration": 100, "language": "en",
        "formats": [
            {"format_id": "sb0", "vcodec": "none", "acodec": "none"},  # storyboard: no stream at all
            {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129, "filesize": 2 * MB},
            {"format_id": "251", "vcodec": "none", "acodec": "opus", "abr": 135, "filesize": 3 * MB},
            {"format_id": "137", "vcodec": "avc1.640028", "acodec": "none", "height": 1080, "fps": 30,
             "tbr": 4000, "filesize": 40 * MB},
            {"format_id": "248", "vcodec": "vp9", "acodec": "none", "height": 1080, "fps": 30, "tbr": 2600,
             "filesize": 30 * MB},
            {"format_id": "136", "vcodec": "avc1.4d401f", "acodec": "none", "height": 720, "fps": 30,
             "tbr": 2000, "filesize_approx": 20 * MB},
            {"format_id": "18", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "height": 360, "fps": 30,
             "tbr": 500},
        ],
    }
    d.update(over)
    return parse_info(d)


def test_best_quality_with_maximum_compatibility_is_h264_plus_m4a():
    assert estimate(_video(), DownloadOptions(compat=True)) == "1080p · 42 MB"


def test_without_compatibility_the_smaller_vp9_and_opus_are_taken():
    assert estimate(_video(), DownloadOptions(compat=False)) == "1080p · 33 MB"


def test_a_site_estimate_is_shown_as_approximate():
    assert estimate(_video(), DownloadOptions(video_quality=720)) == "720p · approx. 22 MB"


def test_a_limit_below_every_format_takes_the_lowest():
    assert estimate(_video(), DownloadOptions(video_quality=240)).startswith("360p")


def test_no_size_from_the_site_shows_only_the_resolution():
    info = parse_info({"duration": 0, "formats": [
        {"format_id": "hls-1080", "vcodec": "avc1", "acodec": "mp4a", "height": 1080}]})
    assert estimate(info, DownloadOptions()) == "1080p"


def test_the_size_follows_the_bitrate_when_no_file_size_is_listed():
    info = parse_info({"duration": 80, "formats": [
        {"format_id": "hls-720", "vcodec": "avc1", "acodec": "mp4a", "height": 720, "tbr": 1000}]})
    assert estimate(info, DownloadOptions()) == "720p · approx. 9.5 MB"


def test_audio_sizes_follow_the_target_format():
    info = _video()
    assert estimate(info, DownloadOptions(mode="audio", audio_format="opus")) == "3.0 MB"  # kept as it is
    assert estimate(info, DownloadOptions(mode="audio", audio_format="mp3", audio_quality="320K")) == "approx. 3.8 MB"
    assert estimate(info, DownloadOptions(mode="audio", audio_format="wav")).startswith("approx. ")
    assert estimate(info, DownloadOptions(mode="audio", audio_format="flac")) == ""  # can't be told in advance


def test_a_clip_scales_the_size_and_makes_it_approximate():
    assert estimate(_video(), DownloadOptions(clip_start="0:00", clip_end="0:50")) == "1080p · approx. 21 MB"


def test_nothing_for_playlists_subtitles_and_pictures():
    pl = parse_info({"_type": "playlist", "title": "List", "entries": [{"title": "One", "formats": []}]})
    assert pl.is_playlist and estimate(pl, DownloadOptions()) == ""
    assert estimate(_video(), DownloadOptions(mode="subtitles")) == ""
    assert estimate(_video(), DownloadOptions(mode="thumbnail")) == ""
    assert estimate(MediaInfo(), DownloadOptions()) == "" and estimate(None, DownloadOptions()) == ""


def test_another_audio_track_counts_its_own_size():
    info = parse_info({"duration": 100, "formats": [
        {"format_id": "a-en", "vcodec": "none", "acodec": "mp4a", "language": "en", "language_preference": 10,
         "filesize": 2 * MB},
        {"format_id": "a-de", "vcodec": "none", "acodec": "mp4a", "language": "de", "language_preference": -1,
         "filesize": 5 * MB},
        {"format_id": "v", "vcodec": "avc1", "acodec": "none", "height": 720, "filesize": 10 * MB}]})
    assert estimate(info, DownloadOptions()) == "720p · 12 MB"  # the original track
    assert estimate(info, DownloadOptions(audio_lang="de")) == "720p · 15 MB"


def test_human_size():
    assert human_size(8.14 * MB) == "8.1 MB" and human_size(245.4 * MB) == "245 MB"
    assert human_size(1.25 * 1024 * MB) == "1.2 GB" or human_size(1.25 * 1024 * MB) == "1.3 GB"


def test_the_line_under_the_link_changes_with_the_quality(hl):
    hl.go("download")
    view = hl.module("download").view
    url = "https://www.youtube.com/watch?v=sizetest001"
    view.url_edit.setText(url)
    pump(50)
    view._probe_timer.stop()
    view._info_cache[url] = _video()
    view._set_info(url, _video())
    pump(300)
    try:
        assert not view.size_lbl.isHidden()
        assert view.size_lbl.text() == estimate(_video(), hl.module("youtube").restrict(view.video_options(url)))
        view.vq.setCurrentIndex(view.vq.findData(720))
        pump(300)
        assert view.size_lbl.text().startswith("720p")
        view.mode.set_value("subtitles")
        view._mode_clicked("subtitles")
        pump(300)
        assert view.size_lbl.isHidden()  # nothing to say about subtitles
        view._mode_clicked("video")
        view.url_edit.clear()
        view._probe_url()
        pump(300)
        assert view.size_lbl.isHidden()
    finally:
        view.vq.setCurrentIndex(0)
        view._mode_clicked("video")
        view.url_edit.clear()
        pump(100)


def test_compat_first_sites_pick_h264_before_resolution():
    info = parse_info({"duration": 10, "formats": [
        {"format_id": "hevc", "vcodec": "hev1", "acodec": "mp4a", "height": 1080, "filesize": 9 * MB},
        {"format_id": "h264", "vcodec": "avc1", "acodec": "mp4a", "height": 720, "filesize": 5 * MB}]})
    o = DownloadOptions()
    assert estimate(info, o, compat_first=True) == "720p · 5.0 MB"
    assert estimate(info, replace(o, compat=False), compat_first=True) == "1080p · 9.0 MB"
