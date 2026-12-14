"""Round 2 re-audit: things the night's fixes got wrong or missed (core)."""
import json

from conftest import pump
from hyperloader.core.jobs import Job, JobState


class Fake(Job):
    def _start(self):
        pass

    def _cancel(self):
        pass


def test_deleted_settings_file_means_defaults_not_the_backup(tmp_path, monkeypatch):
    from hyperloader.core import settings as S
    f = tmp_path / "settings.json"
    (tmp_path / "settings.backup.json").write_text(json.dumps({"general.output_dir": "X:/Old"}), encoding="utf-8")
    monkeypatch.setattr(S, "SETTINGS_FILE", f)
    s = S.Settings()
    assert s._data == {} and not s.restored


def test_infinity_in_a_number_setting_falls_back(hl, monkeypatch):
    s = hl.ctx.settings
    monkeypatch.setitem(s._data, "youtube.parallel", float("inf"))
    assert s.get("youtube.parallel") == 2


def test_raising_max_parallel_starts_waiting_tasks_at_once(hl):
    s = hl.ctx.settings
    old = s.get("converter.parallel")
    s.set("converter.parallel", 1)
    q = hl.module("converter").queue
    jobs = [q.add(Fake("converter", f"F{i}", "MP3")) for i in range(3)]
    pump(200)
    assert [j.state for j in jobs].count(JobState.RUNNING) == 1
    s.set("converter.parallel", 3)
    pump(200)
    assert [j.state for j in jobs].count(JobState.RUNNING) == 3
    for j in jobs:
        j.succeed("ok")
    q.remove_many(jobs)
    s.set("converter.parallel", old)
    pump(100)


def test_site_badges_update_when_the_total_stays(hl):
    q = hl.module("download").queue
    a = q.add(Fake("youtube", "A", "MP4"))
    pump(200)
    rings = []
    q.activity_changed.connect(lambda n: rings.append(n))
    a.succeed("ok")  # youtube 1 -> 0 ...
    b = q.add(Fake("tiktok", "B", "MP4"))  # ... tiktok 0 -> 1 in the same turn: total stays 1
    pump(200)
    assert rings, "badges of both sites changed"
    b.succeed("ok")
    q.remove_many([a, b])
    pump(100)


def test_search_error_that_isnt_offline_stays_no_match(monkeypatch):
    from hyperloader.music import sources
    from hyperloader.music.model import TrackMeta

    def parse_error(*_a, **_k):
        raise KeyError("contents")  # YouTube changed its answer: that's not "you're offline"
    monkeypatch.setattr(sources, "search_ytmusic", parse_error)
    assert sources.find(TrackMeta("Song", ["Artist"], 200), None, sources.SearchSettings(soundcloud="off")) == []
