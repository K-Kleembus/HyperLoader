"""Settings, history and synced links survive crashes, odd files and full disks; job steps never hang."""
import json

from conftest import pump


def test_sync_update_is_saved(hl):
    from hyperloader.core import sync
    from hyperloader.core.paths import SETTINGS_FILE
    it = sync.add("youtube", "https://www.youtube.com/playlist?list=PLtest", "Test list")
    seen = []
    hl.settings.changed.connect(lambda k, v: seen.append(k))
    sync.update(it["id"], last_sync=12345.0, title="New title")
    hl.settings.flush()
    on_disk = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))[sync.KEY]
    saved = next(i for i in on_disk if i["id"] == it["id"])
    assert saved["last_sync"] == 12345.0 and saved["title"] == "New title"
    assert sync.KEY in seen  # the sync bar ("last synced …") hears about it
    sync.remove(it["id"])


def test_history_keeps_good_entries(tmp_path, monkeypatch):
    from hyperloader.core import history as H
    f = tmp_path / "history.json"
    good = {"module_id": "youtube", "title": "Kept", "state": "done", "detail": "", "outputs": [], "time": 1.0}
    newer = dict(good, title="From a newer version", rating=5)
    f.write_text(json.dumps([good, newer, "junk"]), encoding="utf-8")
    monkeypatch.setattr(H, "HISTORY_FILE", f)
    h = H.History()
    assert [e.title for e in h.entries] == ["Kept", "From a newer version"]


def test_history_unreadable_file_is_kept(tmp_path, monkeypatch):
    from hyperloader.core import history as H
    f = tmp_path / "history.json"
    f.write_text('[{"module_id": "youtube", "tit', encoding="utf-8")  # cut off mid-write
    monkeypatch.setattr(H, "HISTORY_FILE", f)
    h = H.History()
    assert h.entries == [] and (tmp_path / "history.broken.json").exists()


def test_broken_settings_come_back_from_the_backup(tmp_path, monkeypatch):
    from hyperloader.core import settings as S
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"general.output_dir": "X:/Mine"}), encoding="utf-8")
    monkeypatch.setattr(S, "SETTINGS_FILE", f)
    assert S.Settings().get("general.output_dir") == "X:/Mine"  # read fine: kept as the backup
    f.write_text("", encoding="utf-8")  # e.g. power loss while saving
    s = S.Settings()
    assert s.get("general.output_dir") == "X:/Mine" and s.restored == "backup"
    f.write_text("null", encoding="utf-8")
    (tmp_path / "settings.backup.json").unlink()
    s = S.Settings()
    assert s.restored == "reset" and s.get("general.output_dir") is None  # no crash on a non-object


def test_settings_save_failure_does_not_raise(tmp_path, monkeypatch):
    from hyperloader.core import settings as S
    monkeypatch.setattr(S, "SETTINGS_FILE", tmp_path / "missing-folder" / "settings.json")
    s = S.Settings()
    s.set("general.whatever", 1)  # can't be written: logged, the value still applies
    assert s.get("general.whatever") == 1


def test_job_log_that_cant_be_written_never_stops_a_job(tmp_path):
    from hyperloader.core.jobs import Job, JobState
    killed = []

    class J(Job):
        def _start(self):
            pass

        def _cancel(self):
            killed.append(True)

    j = J("converter", "Test", "")
    j.log.path = tmp_path / "no" / "such" / ("x" * 300) / "log.txt"
    j.log.folder = j.log.path.parent
    j.start()
    j.cancel()
    assert killed and j.state == JobState.CANCELED


def test_error_in_a_job_step_fails_the_job(hl):
    from hyperloader.core.jobs import Job, JobState

    class J(Job):
        def _start(self):
            pass

    j = J("converter", "Test", "")
    j.start()
    j.guarded(lambda code: 1 / 0, "Couldn't finish the file")(0)
    pump(50)
    assert j.state == JobState.FAILED and j.error.startswith("Couldn't finish the file")


def test_hand_edited_values_of_the_wrong_type_count_as_default(hl):
    s = hl.settings
    s._data.update({"youtube.parallel": "abc", "general.log_days": 9999, "general.warn_duplicates": "yes",
                    "general.notifications": "loud", "youtube.cookies_file": 5})
    try:
        assert s.get("youtube.parallel") == s.field("youtube.parallel").default
        assert s.get("general.log_days") == s.field("general.log_days").maximum
        assert s.get("general.warn_duplicates") == s.field("general.warn_duplicates").default
        assert s.get("general.notifications") == s.field("general.notifications").default
        assert s.get("youtube.cookies_file") == s.field("youtube.cookies_file").resolve_default()
    finally:
        for k in ("youtube.parallel", "general.log_days", "general.warn_duplicates", "general.notifications",
                  "youtube.cookies_file"):
            s._data.pop(k, None)


def test_many_changes_are_one_write(hl, monkeypatch):
    from hyperloader.core import settings as S
    writes = []
    monkeypatch.setattr(S, "write_atomic", lambda path, text: writes.append(path))
    for n in range(10):  # e.g. a spin box held down, or quick tab switches
        hl.settings.set("general.last_tab", f"t{n}")
    assert writes == []
    pump(600)
    assert len(writes) == 1
    hl.settings.set("general.last_tab", "home")
    hl.settings.flush()
    assert len(writes) == 2
