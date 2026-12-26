"""Downloads: playlists with unavailable videos, synced links per kind of download, the playlist choice from the
link, file names, the yt-dlp plugin's unfinished files, links in odd text."""
import importlib.util
import json
import os
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from hyperloader.modules.ytdlp_job import YtDlpJob
from hyperloader.modules.ytdlp_options import DownloadOptions


def _job(hl, tmp_path, url="https://www.youtube.com/playlist?list=PL1", **opts):
    job = YtDlpJob(hl.module("youtube"), url, DownloadOptions(**opts))
    job._root = Path(os.path.normpath(tmp_path))
    job.started_at = time.time()
    return job


# ---------------------------------------------------------------- partial playlists (#13)
def test_playlist_with_a_private_video_is_done_with_a_warning(hl, tmp_path, monkeypatch):
    monkeypatch.setattr(hl.module("youtube"), "cookies_on_error", lambda: False)
    job = _job(hl, tmp_path, playlist=True)
    for i in (1, 2):
        f = tmp_path / f"{i:02d} - Video.mp4"
        f.write_bytes(b"x")
        job._on_line(f"[HL:F]{f}")
    job._on_line("ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video")
    job._on_finished(1)
    assert job.state.value == "done" and job.warning
    assert "1 not available" in job.detail and "private" in job.warning.lower()


def test_synced_playlist_with_a_removed_video_counts_as_up_to_date(hl, tmp_path, monkeypatch):
    from hyperloader.core import sync
    monkeypatch.setattr(hl.module("youtube"), "cookies_on_error", lambda: False)
    item = sync.add("youtube", "https://www.youtube.com/playlist?list=PLtest13", "List", {"mode": "video"})
    try:
        job = _job(hl, tmp_path, playlist=True, sync_id=item["id"])
        f = tmp_path / "01 - New.mp4"
        f.write_bytes(b"x")
        job._on_line(f"[HL:F]{f}")
        job._on_line("ERROR: [youtube] xyz: Video unavailable")
        job._on_finished(1)
        assert job.state.value == "done" and job.warning
        assert sync.get(item["id"])["last_sync"] > 0
    finally:
        sync.remove(item["id"])


def test_partial_playlist_retries_with_cookies_only_for_sign_in_errors(hl, tmp_path, monkeypatch):
    mod = hl.module("youtube")
    monkeypatch.setattr(mod, "cookies_on_error", lambda: True)
    runs = []
    job = _job(hl, tmp_path, playlist=True)
    monkeypatch.setattr(job, "_run", lambda cookies: runs.append(cookies))
    monkeypatch.setattr(mod, "cookie_args", lambda force: ["--cookies", "c.txt"])
    f = tmp_path / "01 - A.mp4"
    f.write_bytes(b"x")
    job._on_line(f"[HL:F]{f}")
    job._on_line("ERROR: [youtube] abc: Private video")
    job._on_finished(1)
    assert runs == [] and job.state.value == "done"  # cookies don't make a private video public
    job2 = _job(hl, tmp_path, playlist=True)
    monkeypatch.setattr(job2, "_run", lambda cookies: runs.append(cookies))
    job2._on_line(f"[HL:F]{f}")
    job2._on_line("ERROR: [youtube] def: Sign in to confirm your age")
    job2._on_finished(1)
    assert runs == [["--cookies", "c.txt"]]
    job2.cancel()


def test_single_video_error_still_fails(hl, tmp_path, monkeypatch):
    monkeypatch.setattr(hl.module("youtube"), "cookies_on_error", lambda: False)
    job = _job(hl, tmp_path, url="https://www.youtube.com/watch?v=abc")
    job._on_line("ERROR: [youtube] abc: Private video")
    job._on_finished(1)
    assert job.state.value == "failed"


# ---------------------------------------------------------------- synced links per kind (#14)
def test_same_playlist_as_video_and_as_mp3_are_two_synced_links():
    from hyperloader.core import sync
    url = "https://www.youtube.com/playlist?list=PLtest14"
    video = sync.add("youtube", url, "List", asdict(DownloadOptions(mode="video")))
    audio = sync.add("youtube", url, "List", asdict(DownloadOptions(mode="audio", audio_format="mp3")))
    try:
        assert video["id"] != audio["id"]
        assert sync.archive(video["id"]) != sync.archive(audio["id"])
        again = sync.add("youtube", url, "List", asdict(DownloadOptions(mode="video", video_quality=1080)))
        assert again["id"] == video["id"]  # better quality later: still the same videos, same archive
    finally:
        sync.remove(video["id"])
        sync.remove(audio["id"])


def test_synced_links_of_1_9_keep_their_archive(monkeypatch, tmp_path):
    from hyperloader.core import sync
    monkeypatch.setattr(sync, "SYNC_DIR", tmp_path)
    old = {"id": "abc123", "module_id": "youtube", "url": "https://www.youtube.com/playlist?list=PLold",
           "key": "youtube:list:PLold", "title": "Old", "options": {"mode": "audio", "audio_format": "mp3"},
           "added": 1.0, "last_sync": 2.0}
    (tmp_path / "abc123.txt").write_text("youtube v1\nyoutube v2\n")
    store = {sync.KEY: [old]}
    monkeypatch.setattr(sync.settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(sync.settings, "set", lambda k, v: store.__setitem__(k, v))
    sync.migrate()
    assert store[sync.KEY][0]["variant"] == "audio mp3" and store[sync.KEY][0]["id"] == "abc123"
    assert (tmp_path / "abc123.txt").read_text() == "youtube v1\nyoutube v2\n"
    backup = tmp_path / "backup-1.9"
    assert json.loads((backup / "sync.items.json").read_text())[0]["id"] == "abc123"
    assert (backup / "abc123.txt").exists()
    # the same link as MP3 again: the migrated entry with its archive, not a new one
    monkeypatch.setattr(sync, "url_key", lambda u: "youtube:list:PLold")
    assert sync.add("youtube", old["url"], "Old", {"mode": "audio", "audio_format": "mp3"})["id"] == "abc123"


def test_variant_label():
    from hyperloader.core.sync import variant_label
    assert variant_label("audio mp3") == "Audio · MP3"
    assert variant_label("video") == "Video" and variant_label("") == ""


# ---------------------------------------------------------------- music sync (#15)
def test_music_sync_skips_existing_songs_even_with_the_setting_off(hl, monkeypatch):
    from hyperloader.modules.music_jobs import MusicTrackJob
    mod = hl.module("spotify")
    monkeypatch.setattr(mod, "s", lambda k: False if k == "skip_existing" else mod.ctx.settings.get(f"spotify.{k}"))
    queued = []
    hub = mod.hub
    hub.page()
    monkeypatch.setattr(hub.queue, "add", lambda job, *a: queued.append(job))
    mod.add_links(["https://open.spotify.com/playlist/x"], songs_only=True)
    assert queued and queued[0].opts.sync

    fake = MusicTrackJob.__new__(MusicTrackJob)
    fake.module, fake.forced, fake.replaces = mod, None, []
    fake.opts = queued[0].opts
    assert fake.skips_existing()
    fake.opts = type(fake.opts)(fmt="best")
    assert not fake.skips_existing()


# ---------------------------------------------------------------- playlist from the link (#16, #17)
@pytest.mark.parametrize("url,kind", [
    ("https://www.youtube.com/watch?v=abc", "single"),
    ("https://youtu.be/abc", "single"),
    ("https://www.youtube.com/shorts/abc", "single"),
    ("https://www.youtube.com/playlist?list=PL123", "list"),
    ("https://music.youtube.com/playlist?list=OLAK5", "list"),
    ("https://www.youtube.com/watch?v=abc&list=PL123&index=3", "both"),
    ("https://youtu.be/abc?list=PL123", "both"),
    ("https://www.youtube.com/watch?v=abc&list=RDabc", "single"),  # a mix: endless, made up by YouTube
    ("https://www.youtube.com/@SomeChannel", "list"),
    ("https://www.youtube.com/@SomeChannel/videos", "list"),
    ("https://www.youtube.com/channel/UC123", "list"),
    ("youtube.com/watch?v=abc", "single"),
])
def test_youtube_link_says_whether_its_a_playlist(url, kind):
    from hyperloader.modules.youtube import youtube_playlist_kind
    assert youtube_playlist_kind(url) == kind


def test_links_get_the_playlist_choice_they_need(hl):
    yt = hl.module("youtube")
    o = DownloadOptions(playlist=True)  # the box was ticked once, long ago
    asked = []
    groups = yt.split_by_playlist(["https://www.youtube.com/watch?v=a", "https://www.youtube.com/playlist?list=PL1",
                                   "https://www.youtube.com/watch?v=b&list=PL2"], o,
                                  lambda n: asked.append(n) or False)
    got = {u: so.playlist for so, us in groups for u in us}
    assert got == {"https://www.youtube.com/watch?v=a": False, "https://www.youtube.com/playlist?list=PL1": True,
                   "https://www.youtube.com/watch?v=b&list=PL2": False}
    assert asked == [1]
    # canceled: that link isn't downloaded
    groups = yt.split_by_playlist(["https://www.youtube.com/watch?v=b&list=PL2"], o, lambda n: None)
    assert groups == []


def test_other_sites_keep_the_checkbox(hl):
    site = hl.module("soundcloud")
    groups = site.split_by_playlist(["https://soundcloud.com/a/sets/b"], DownloadOptions(playlist=True), None)
    assert [so.playlist for so, _ in groups] == [True]


def test_synced_channel_names_files_by_date(hl, tmp_path):
    yt = hl.module("youtube")
    args = yt.build_args("https://www.youtube.com/@Chan", DownloadOptions(playlist=True, sync_id="x"), tmp_path)
    template = args[args.index("-o") + 1]
    assert "upload_date" in template and "playlist_index" not in template
    args = yt.build_args("https://www.youtube.com/playlist?list=PL1", DownloadOptions(playlist=True), tmp_path)
    assert "playlist_index" in args[args.index("-o") + 1]


# ---------------------------------------------------------------- extra arguments, file names (#18, #23, #24)
def test_extra_arguments_lose_their_quotes():
    from hyperloader.modules.ytdlp_options import split_args
    assert split_args('--user-agent "Mozilla 5.0" -o "C:\\My Videos\\%(title)s.%(ext)s"') == \
        ["--user-agent", "Mozilla 5.0", "-o", "C:\\My Videos\\%(title)s.%(ext)s"]
    assert split_args('--referer="https://a.b/c d"') == ["--referer=https://a.b/c d"]
    assert split_args("--no-part  -N 4") == ["--no-part", "-N", "4"]


def test_file_names_fit_windows_path_limit(hl, tmp_path):
    deep = tmp_path / ("x" * 100)
    args = hl.module("web").build_args("https://example.com/v", DownloadOptions(), deep)
    n = int(args[args.index("--trim-filenames") + 1])
    assert 40 <= n and len(str(deep)) + n <= 245


def test_music_names_fit_windows_path_limit(tmp_path):
    from hyperloader.modules.music_jobs import name_limit
    assert name_limit(Path("C:/Music")) == 150
    deep = Path("C:/" + "a" * 180)
    assert len(str(deep)) + name_limit(deep) <= 250 and name_limit(Path("C:/" + "a" * 240)) == 40


def test_mp3_and_flac_of_one_video_are_different_downloads():
    from hyperloader.modules.ytdlp_options import download_variant
    mp3 = DownloadOptions(mode="audio", audio_format="mp3")
    assert download_variant(mp3) != download_variant(DownloadOptions(mode="audio", audio_format="flac"))
    assert download_variant(mp3) != download_variant(DownloadOptions(mode="audio", audio_format="mp3", audio_lang="de"))
    assert download_variant(DownloadOptions()) == download_variant(DownloadOptions())


# ---------------------------------------------------------------- progress, cleanup (#19, #20, #12)
def test_subtitle_file_is_no_stream(hl, tmp_path):
    job = _job(hl, tmp_path, url="https://www.youtube.com/watch?v=abc", embed_subs=True)
    job._on_line("[HL:T]" + json.dumps({"format_id": "137+140", "title": "T"}))
    job._on_line(f"[download] Destination: {tmp_path / 'T.en.vtt'}")
    job._on_line(f"[download] Destination: {tmp_path / 'T.f137.mp4'}")
    job._on_progress("10%|1MiB/s|00:10")
    assert "Downloading video" in job.detail and job.progress < 50


def test_cancel_removes_a_cut_off_merge(hl, tmp_path):
    job = _job(hl, tmp_path, url="https://www.youtube.com/watch?v=abc")
    job.streams = [tmp_path / "T.f137.mp4", tmp_path / "T.f140.m4a"]
    temp = tmp_path / "T.temp.mp4"
    marker = tmp_path / "T.f137.mp4.part.hlparallel"
    for p in (*job.streams, temp, marker):
        p.write_bytes(b"x")
    job._delete_partials()
    assert not temp.exists() and not marker.exists()


def _plugin():
    f = Path(__file__).parents[1] / "hyperloader/ytdlp_plugins/hyperloader/yt_dlp_plugins/postprocessor/hl_parallel_http.py"
    spec = importlib.util.spec_from_file_location("hl_parallel_http", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_unfinished_parallel_download_is_never_resumed(tmp_path):
    mod = _plugin()

    class FD:
        @staticmethod
        def temp_name(name):
            return name + ".part"
    target = str(tmp_path / "Song.webm")
    part = Path(target + ".part")
    part.write_bytes(b"\0" * 1000)  # full size from the start, filled in any order: has gaps
    Path(target + ".part" + mod.MARK).write_bytes(b"")
    assert mod._drop_unfinished(FD, target)
    assert not part.exists() and not Path(target + ".part" + mod.MARK).exists()
    part.write_bytes(b"started by yt-dlp itself")  # no marker: yt-dlp's own, resumed as usual
    assert not mod._drop_unfinished(FD, target) and part.exists()


def test_parallel_download_writes_every_piece(tmp_path):
    """Seen with a real 1080p video: bytes 4 MiB-4.25 MiB were zeros in every parallel download (the first batch
    was taken with zip(todo, range(16)), which pulls a 17th piece and drops it) - a broken picture for a moment."""
    mod = _plugin()
    size = mod.PIECE * 40 + 123
    data = bytes((i * 7 + i // 997) % 251 for i in range(size))
    mod.update_url_query = lambda url, q: q["range"]
    mod.Request = lambda url, headers=None, extensions=None: url

    class Resp:
        def __init__(self, rng):
            a, b = map(int, rng.split("-"))
            self.body, self.headers = data[a:b + 1], {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return self.body

    class FD:
        params = {}

        class ydl:  # noqa: N801
            urlopen = staticmethod(Resp)

        @staticmethod
        def temp_name(name):
            return name + ".part"

        def report_destination(self, name):
            pass

        def _get_impersonate_target(self, info):
            return None

        def _hook_progress(self, status, info):
            pass

        def try_rename(self, a, b):
            os.replace(a, b)
    target = str(tmp_path / "Video.mp4")
    assert mod._parallel(FD(), target, {"filesize": size, "url": "https://x.googlevideo.com/v"})
    assert Path(target).read_bytes() == data and not Path(target + ".part" + mod.MARK).exists()


# ---------------------------------------------------------------- links (#25), messages (#26), artists (#22)
@pytest.mark.parametrize("text,links", [
    ("https://youtu.be/a,https://youtu.be/b", ["https://youtu.be/a", "https://youtu.be/b"]),
    ("https://en.wikipedia.org/wiki/Foo_(bar)", ["https://en.wikipedia.org/wiki/Foo_(bar)"]),
    ("(see https://youtu.be/a)", ["https://youtu.be/a"]),
    ("看这个https://youtu.be/abc。", ["https://youtu.be/abc"]),
    ("spotify:track:4uLU6hMCjMI75M1A2tKUQC", ["https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"]),
])
def test_links_in_odd_text(text, links):
    from hyperloader.core.links import find_links
    assert find_links(text) == links


@pytest.mark.parametrize("url", ["https://music.apple.com/album/x/123", "https://embed.music.apple.com/us/album/x/123"])
def test_apple_music_links_without_country(url):
    from hyperloader.music import apple_music
    assert apple_music.URL_RE.search(url) and apple_music.parse_link(url)[1] == "123"


def test_soundcloud_error_names_soundcloud(hl):
    from hyperloader.modules.music_jobs import MusicTrackJob
    from hyperloader.music.sources import Candidate
    j = MusicTrackJob.__new__(MusicTrackJob)
    j.chosen = Candidate("soundcloud", "https://soundcloud.com/a/b", "B", ["A"], "", 200)
    assert j._site() == "SoundCloud"


def test_spotify_album_gets_the_exact_artist_list(hl, monkeypatch):
    from hyperloader.music import spotify
    from hyperloader.music.model import TrackMeta
    m = TrackMeta(title="Song", artists=["Tyler", "The Creator"], album_exact=True, date="2019", source_id="x",
                  artists_exact=False)
    monkeypatch.setattr(spotify, "track_details", lambda sid: TrackMeta(title="Song", artists=["Tyler, The Creator"]))
    hl.module("spotify").refine(m)
    assert m.artists == ["Tyler, The Creator"]


# ---------------------------------------------------------------- Spotify with an own access key (#21)
def _fake_spotify(monkeypatch, routes):
    import urllib.error
    from hyperloader.music import spotify
    calls = []

    def get(url, headers=None, data=None, timeout=20):
        calls.append(url)
        if "accounts.spotify.com" in url:
            return url, json.dumps({"access_token": "t", "expires_in": 3600})
        for part, answer in routes.items():
            if part in url:
                if isinstance(answer, int):
                    raise urllib.error.HTTPError(url, answer, "x", {}, None)
                return url, json.dumps(answer)
        raise urllib.error.HTTPError(url, 404, "x", {}, None)
    monkeypatch.setattr(spotify, "_get", get)
    return spotify, calls


def _api_track(i):
    return {"id": f"{i:022d}", "name": f"Song {i}", "artists": [{"name": "A"}], "duration_ms": 1000, "type": "track"}


def test_spotify_playlist_reads_the_2026_items_list(monkeypatch):
    spotify, calls = _fake_spotify(monkeypatch, {
        "/items?": {"items": [{"item": _api_track(1)}, {"item": _api_track(2), "track": True}], "next": None},
        "playlists/PL": {"name": "Mine", "owner": {"display_name": "me"}, "items": {"total": 2}},
    })
    col = spotify.SpotifyApi("id", "secret").collection("playlist", "PL")
    assert [t.title for t in col.tracks] == ["Song 1", "Song 2"] and col.total == 2
    assert not any("/tracks?" in c for c in calls)


def test_spotify_playlist_falls_back_to_the_old_tracks_list(monkeypatch):
    spotify, _calls = _fake_spotify(monkeypatch, {
        "/items?": 403,
        "/tracks?": {"items": [{"track": _api_track(1)}], "next": None},
        "playlists/PL": {"name": "Old", "tracks": {"total": 1}},
    })
    col = spotify.SpotifyApi("id", "secret").collection("playlist", "PL")
    assert [t.title for t in col.tracks] == ["Song 1"]


def test_spotify_album_without_batch_lookup_still_works(monkeypatch):
    spotify, _calls = _fake_spotify(monkeypatch, {
        "tracks?ids=": 403,
        "albums/AL": {"name": "Album", "artists": [{"name": "A"}], "tracks": {"items": [_api_track(1)], "next": None}},
    })
    col = spotify.SpotifyApi("id", "secret").collection("album", "AL")
    assert [t.title for t in col.tracks] == ["Song 1"]


def test_failing_spotify_key_is_said_not_hidden(monkeypatch):
    from hyperloader.music.model import Collection
    spotify, _calls = _fake_spotify(monkeypatch, {"playlists/": 403})
    monkeypatch.setattr(spotify, "_embed_collection",
                        lambda kind, sid: Collection("playlist", "Public", tracks=[], truncated=True))
    col = spotify.read("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M", "id", "secret")
    assert "rules for developer apps" in col.notice and "100 songs" in col.notice
    assert not col.truncated  # no second message saying "add an access key" while one is set


def test_spotify_offline_is_a_readable_error(monkeypatch):
    import urllib.error
    from hyperloader.music import spotify

    def offline(*_a, **_k):
        raise urllib.error.URLError("getaddrinfo failed")
    monkeypatch.setattr(spotify, "_get", offline)
    with pytest.raises(spotify.SpotifyError, match="can't be reached"):
        spotify.SpotifyApi("id", "secret").get("playlists/x")
