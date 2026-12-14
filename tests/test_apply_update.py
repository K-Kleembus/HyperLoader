"""Applying an app update: a failure halfway leaves the old app working; foreign folders stay; a still running
app is never overwritten."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hyperloader.workers import apply_update as au


def _tree(root: Path, files: dict) -> None:
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)


def _run(monkeypatch, tmp_path, pid=None, extra=()):
    if pid is None:
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        pid = p.pid
    log = tmp_path / "update.log"
    monkeypatch.setattr(sys, "argv", ["apply_update.py", str(pid), str(tmp_path / "new"), str(tmp_path / "inst"),
                                      str(log), *extra])
    monkeypatch.setattr(au.time, "sleep", lambda _s: None)
    au.main()
    return log.read_text(encoding="utf-8")


@pytest.fixture
def install(tmp_path):
    _tree(tmp_path / "inst", {"HyperLoader.exe": "old", "System/app/hyperloader/__init__.py": "old",
                              "System/runtime/python.exe": "old", "System/updating.lock": ""})
    _tree(tmp_path / "new", {"HyperLoader.exe": "new", "System/app/hyperloader/__init__.py": "new",
                             "System/runtime/python.exe": "new"})
    return tmp_path / "inst"


def test_update_replaces_the_code(monkeypatch, tmp_path, install):
    _run(monkeypatch, tmp_path)
    assert (install / "System/app/hyperloader/__init__.py").read_text() == "new"
    assert (install / "System/runtime/python.exe").read_text() == "new"
    assert not (install / "System/updating.lock").exists()
    assert not any(n.endswith((".new", ".old")) for n in os.listdir(install / "System"))


def test_copy_failure_leaves_the_old_app_whole(monkeypatch, tmp_path, install):
    real = au.shutil.copytree

    def broken(s, d, *a, **k):
        if os.path.basename(d).startswith("app"):
            real(s, d, *a, **k)
            raise OSError(28, "No space left on device")
        return real(s, d, *a, **k)
    monkeypatch.setattr(au.shutil, "copytree", broken)
    _run(monkeypatch, tmp_path)
    assert (install / "System/app/hyperloader/__init__.py").read_text() == "old"
    assert not (install / "System/app.new").exists()


def test_running_app_is_not_overwritten(monkeypatch, tmp_path, install):
    monkeypatch.setattr(au, "WAIT_MS", 100)
    log = _run(monkeypatch, tmp_path, pid=os.getpid())
    assert "didn't exit" in log
    assert (install / "System/app/hyperloader/__init__.py").read_text() == "old"
    assert not (install / "System/updating.lock").exists()  # the app can start again


def test_foreign_folders_next_to_the_app_stay(monkeypatch, tmp_path, install):
    _tree(install, {"bin/git.exe": "mine", "app/index.html": "mine", "runtime/node.exe": "mine"})
    _run(monkeypatch, tmp_path)
    for f in ("bin/git.exe", "app/index.html", "runtime/node.exe"):
        assert (install / f).read_text() == "mine", f


def test_runtime_in_use_keeps_app_and_runtime_old(monkeypatch, tmp_path, install):
    real = os.replace

    def locked(a, b):
        if str(a).endswith(os.path.join("System", "runtime")):  # a file in the runtime is still open
            raise PermissionError(32, "The process cannot access the file")
        return real(a, b)
    monkeypatch.setattr(au.os, "replace", locked)
    log = _run(monkeypatch, tmp_path)
    assert "old version stays" in log
    assert (install / "System/app/hyperloader/__init__.py").read_text() == "old"
    assert (install / "System/runtime/python.exe").read_text() == "old"
    assert (install / "HyperLoader.exe").read_text() == "old"
    assert not any(n.endswith((".new", ".old")) for n in os.listdir(install / "System"))


def test_bin_with_yt_dlp_leftover_is_ours(tmp_path):
    (tmp_path / "bin").mkdir()
    for x in ("yt-dlp.exe", "yt-dlp.exe.old", "deno.old.exe"):
        (tmp_path / "bin" / x).write_text("")
    assert au.ours("bin", str(tmp_path / "bin"))
