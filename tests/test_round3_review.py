"""Round 3: what an independent review of the round 2 fixes found."""
import json
import os
from dataclasses import replace

from conftest import pump


def test_settings_restored_from_the_backup_survive_the_next_start(tmp_path, monkeypatch):
    from hyperloader.core import settings as S
    f = tmp_path / "settings.json"
    f.write_text("{ broken", encoding="utf-8")
    (tmp_path / "settings.backup.json").write_text(json.dumps({"general.output_dir": "X:/Mine"}), encoding="utf-8")
    monkeypatch.setattr(S, "SETTINGS_FILE", f)
    assert S.Settings().restored == "backup"
    again = S.Settings()  # closed without changing anything, started again
    assert again._data == {"general.output_dir": "X:/Mine"}


def test_retried_swap_never_deletes_the_only_old_copy(monkeypatch, tmp_path):
    from test_apply_update import _run, _tree
    from hyperloader.workers import apply_update as au
    _tree(tmp_path / "inst", {"HyperLoader.exe": "old", "System/app/hyperloader/__init__.py": "old",
                              "System/runtime/python.exe": "old", "System/updating.lock": ""})
    _tree(tmp_path / "new", {"HyperLoader.exe": "new", "System/app/hyperloader/__init__.py": "new",
                             "System/runtime/python.exe": "new"})
    real, calls = os.replace, []

    def flaky(src, dst):
        src = str(src)
        calls.append(src)
        if src.endswith("runtime.new") and calls.count(src) == 1:
            raise OSError(32, "in use")  # a virus scanner reads a fresh DLL ...
        if src.endswith("runtime.old") and calls.count(src) == 1:
            raise OSError(32, "in use")  # ... and the undo fails once too
        if src.endswith("app.new"):
            raise OSError(32, "in use")  # app/ can't be swapped at all: everything must go back
        return real(src, dst)
    monkeypatch.setattr(au.os, "replace", flaky)
    _run(monkeypatch, tmp_path)
    inst = tmp_path / "inst" / "System"
    assert (inst / "runtime/python.exe").read_text() == "old"
    assert (inst / "app/hyperloader/__init__.py").read_text() == "old"


def test_a_running_sync_counts_as_in_the_queue(hl):
    from hyperloader.core.jobs import Job
    from hyperloader.modules.ytdlp_options import DownloadOptions
    from hyperloader.modules.ytdlp_base import url_key

    class Fake(Job):
        def _start(self):
            pass

        def _cancel(self):
            pass
    yt = hl.module("youtube")
    url = "https://www.youtube.com/playlist?list=PL1"
    o = DownloadOptions(mode="audio", playlist=True)
    j = hl.module("download").queue.add(Fake("youtube", "List", "MP3"))
    j.source, j.opts = url_key(url), replace(o, sync_id="abc", audio_name="English")
    try:
        assert yt.in_queue(url, o)
    finally:
        j.succeed("ok")
        hl.module("download").queue.remove_many([j])
        pump(100)


def test_a_template_with_a_field_in_the_folder_name_doesnt_claim_the_drive(tmp_path):
    from hyperloader.modules.ytdlp_options import output_roots
    assert output_roots(["-o", "D:/Vids-%(uploader)s/%(title)s.%(ext)s"], tmp_path) == []


def test_exactly_the_limit_isnt_called_capped(hl, tmp_path):
    from hyperloader.ui.drop_zone import DropZone
    zone = DropZone("Drop songs here", "", {".mp3"}, "music")
    zone.LIMIT = 3
    d = tmp_path / "songs"
    d.mkdir()
    for i in range(3):
        (d / f"{i}.mp3").write_bytes(b"")
    assert len(zone.collect([d])) == 3 and not zone.capped
    (d / "3.mp3").write_bytes(b"")
    assert len(zone.collect([d])) == 3 and zone.capped
