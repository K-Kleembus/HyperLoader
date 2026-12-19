"""A version picked under "Choose version" gets downloaded, even when it's a weak match."""
from hyperloader.modules import music_jobs
from hyperloader.modules.music_jobs import MusicOptions, MusicTrackJob
from hyperloader.music.model import TrackMeta
from hyperloader.music.sources import Candidate, SearchSettings


def _weak(n):
    return Candidate("youtube", f"https://www.youtube.com/watch?v={n}", "Song", ["Artist"], "", 200, score=0.4)


def test_picked_weak_version_is_downloaded(hl, tmp_path, monkeypatch):
    mod = hl.module("spotify")
    monkeypatch.setattr(mod, "refine", lambda m: None)
    monkeypatch.setattr(music_jobs.enrich, "enrich", lambda *a, **k: None)
    monkeypatch.setattr(music_jobs, "find", lambda *a, **k: [])  # no wider search should be needed
    meta = TrackMeta(title="Song", artists=["Artist"], duration=200)
    opts = MusicOptions("best", SearchSettings())
    first = MusicTrackJob(mod, meta, opts, tmp_path)
    first.candidates = [_weak("a"), _weak("b")]
    monkeypatch.setattr(mod, "s", lambda key: "off" if key == "lyrics" else None)
    assert first._prepare() == "nomatch"  # nothing good enough on its own

    picked = first.candidates[1]
    job = first.clone(forced=picked)  # what choose_version does
    job.candidates = [picked] + [c for c in first.candidates if c is not picked]
    assert job._prepare() == "ok"
    tried = []
    job._download = lambda c, with_cookies=False: tried.append(c)
    job._next_candidate()
    assert tried == [picked]
