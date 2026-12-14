"""Music downloads: a new version is in place before the old one goes; same names in one list are both kept;
a canceled song leaves no temp file behind."""
import time

from hyperloader.core.jobs import Job, JobState
from hyperloader.modules.music_base import MusicTrackJob
from hyperloader.music.model import TrackMeta


def _job(hl, folder, replaces=()):
    j = MusicTrackJob.__new__(MusicTrackJob)
    Job.__init__(j, "spotify", "Song", "")
    j.module = hl.module("spotify")
    j.meta = TrackMeta(title="Song", artists=["Artist"])
    j.folder, j.run, j.replaces = folder, None, list(replaces)
    j.cover, j.lyrics, j._ffmpeg = None, ("", ""), None
    j.started_at = time.time()
    return j


def _tmp(folder, name=".hl-x.m4a", data=b"new"):
    t = folder / name
    t.write_bytes(data)
    return t


def test_old_version_stays_when_the_new_one_cant_be_placed(hl, tmp_path, monkeypatch):
    import os
    old = tmp_path / "Artist - Song (old).mp3"
    old.write_bytes(b"old")
    j = _job(hl, tmp_path, [old])
    j._tmp = _tmp(tmp_path)

    def locked(*_a):
        raise PermissionError(32, "being used by another process")
    monkeypatch.setattr(os, "replace", locked)
    try:
        j._finish_file()
    except PermissionError:
        pass
    assert old.exists(), "the old version was deleted although the new one never arrived"


def test_two_songs_with_the_same_name_in_one_list_are_both_kept(hl, tmp_path):
    a = _job(hl, tmp_path)
    a._tmp = _tmp(tmp_path, ".hl-a.m4a", b"first")
    first = a._finish_file()
    b = _job(hl, tmp_path)
    b._tmp = _tmp(tmp_path, ".hl-b.m4a", b"second")
    second = b._finish_file()
    assert first != second and first.read_bytes() == b"first" and second.read_bytes() == b"second"


def test_a_song_from_before_is_still_overwritten(hl, tmp_path):
    import os
    before = tmp_path / "Artist - Song.m4a"
    before.write_bytes(b"last week")
    old = time.time() - 86400
    os.utime(before, (old, old))
    j = _job(hl, tmp_path)
    j._tmp = _tmp(tmp_path)
    assert j._finish_file() == before and before.read_bytes() == b"new"


def test_cancel_removes_the_temp_files(hl, tmp_path):
    j = _job(hl, tmp_path)
    j._tag = "abc-123456"
    for n in (".hl-abc-123456.webm.part", ".hl-abc-123456.opus"):
        (tmp_path / n).write_bytes(b"x")
    other = tmp_path / ".hl-zzz-999999.webm.part"  # another song's
    other.write_bytes(b"x")
    j._delete_temp()
    assert [p.name for p in tmp_path.iterdir()] == [other.name]
