"""App and tool updates: cancel means cancel, a failed check never blocks the start, a failed install says so,
bundled tools are only ever replaced by newer ones."""
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from conftest import pump_until
from hyperloader.core import components
from hyperloader.workers import apply_update as au


class Job:
    def __init__(self):
        self.cancel_requested = False
        self.lines = []

        class L:
            write = self.lines.append
        self.log = L()

    def update_from_thread(self, *_a):
        pass


def _release_zip(tmp_path: Path) -> Path:
    z = tmp_path / "src.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("HyperLoader/HyperLoader.exe", b"exe")
        f.writestr("HyperLoader/System/app/hyperloader/__init__.py", b"")
    return z


def _app_component(monkeypatch, tmp_path, on_download):
    monkeypatch.setattr(components, "CACHE_DIR", tmp_path / "cache")
    installed = []
    monkeypatch.setattr(components, "prepare_restart_update", lambda *a: installed.append(a))
    src = _release_zip(tmp_path)

    def download(url, dest, *_a, **_k):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())
        on_download()
        return dest
    monkeypatch.setattr(components.net, "download", download)
    upd = components.AppComponent.__new__(components.AppComponent)
    upd.token = lambda: None
    upd._release = {"tag_name": "v9.9.9", "assets": [{"name": "HyperLoader.zip", "url": "x"}]}
    upd._release_at = time.monotonic()
    return upd, installed


def test_update_canceled_after_the_download_is_not_installed(monkeypatch, tmp_path):
    job = Job()

    def cancel_now():
        job.cancel_requested = True  # the user clicks Cancel while "Extracting …" / checking the file
    upd, installed = _app_component(monkeypatch, tmp_path, cancel_now)
    with pytest.raises(RuntimeError, match="Canceled"):
        upd.do_update(job)
    assert installed == []


def test_update_not_canceled_is_installed(monkeypatch, tmp_path):
    job = Job()
    upd, installed = _app_component(monkeypatch, tmp_path, lambda: None)
    assert upd.do_update(job) == "Restart required"
    assert installed and installed[0][1] == "9.9.9"


def test_an_old_release_answer_is_asked_again_before_installing(monkeypatch):
    upd = components.AppComponent.__new__(components.AppComponent)
    asked = []
    monkeypatch.setattr(components.net, "github_latest", lambda *a: asked.append(a) or {"tag_name": "v2.0.0"})
    upd._release, upd._release_at = {"tag_name": "v1.0.0"}, time.monotonic() - 3600
    assert upd._fresh_release(None)["tag_name"] == "v2.0.0" and asked
    asked.clear()
    assert upd._fresh_release(None)["tag_name"] == "v2.0.0" and not asked  # fresh now: not asked again


def test_the_github_cli_login_is_never_read(monkeypatch):
    calls = []
    monkeypatch.setattr(components.shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(components, "run_capture", lambda args, **k: calls.append(args) or (0, "ghp_personal\n"))
    monkeypatch.setattr(components.settings, "get", lambda key, default=None: "" if key == "updates.token" else default)
    upd = components.AppComponent.__new__(components.AppComponent)
    assert upd.token() is None
    assert calls == []


def test_a_component_whose_check_crashes_still_reports_done():
    class Broken(components.Component):
        id = "broken"

        def locate(self):
            return Path("x.exe")

        def read_version(self):
            raise PermissionError(13, "Access is denied")  # a virus scanner holds yt-dlp.exe
    c = Broken()
    done = []
    c.refresh(False, done.append)
    assert pump_until(lambda: done, 5)
    assert c.error and not c.checking


@pytest.mark.parametrize("tool", ["ytdlp", "deno"])
def test_tool_self_update_can_be_canceled(monkeypatch, tool):
    seen = {}

    def fake(args, on_line, **k):
        seen.update(k)
        return 0
    monkeypatch.setattr(components, "run_streaming", fake)
    c = components.components.get(tool)
    monkeypatch.setattr(c, "locate", lambda: Path("tool.exe"))
    monkeypatch.setattr(c, "read_version", lambda: "1")
    job = Job()
    c.do_update(job)
    stop = seen.get("should_cancel")
    assert stop is not None and not stop()
    job.cancel_requested = True
    assert stop()


def test_tool_update_gives_up_after_the_timeout():
    job = Job()
    stop = components._cancel_or_timeout(job, timeout=0.05)
    assert not stop()
    time.sleep(0.1)
    assert stop()


def test_lock_is_removed_when_the_updater_cant_start(monkeypatch, tmp_path):
    lock = tmp_path / "updating.lock"
    monkeypatch.setattr(components, "UPDATE_LOCK", lock)
    monkeypatch.setattr(components, "_pending_update", tmp_path / "new")

    def refuse(*_a, **_k):
        raise OSError(2, "pythonw.exe not found")  # quarantined by a virus scanner
    monkeypatch.setattr(components, "_popen", refuse)
    components.launch_pending_update()
    assert not lock.exists()  # else HyperLoader.exe waits up to 5 minutes on every start


def test_update_tools_only_replace_older_ones(monkeypatch, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setattr(components, "BIN_DIR", bin_dir)
    upd = tmp_path / "upd" / "System" / "bin"
    upd.mkdir(parents=True)
    versions = {"ffmpeg.exe": ("7.1", "6.0"), "yt-dlp.exe": ("2025.01.01", "2026.12.01"), "uv.exe": (None, "0.5"),
                "deno.exe": ("2.0", None), "new-tool.exe": ("1.0", None)}
    for name, (new_v, old_v) in versions.items():
        (upd / name).write_text("new")
        if name != "new-tool.exe":
            (bin_dir / name).write_text("old")

    def version_of(p: Path):
        new_v, old_v = versions[p.name]
        return new_v if p.parent == upd else old_v
    components.keep_newer_tools(tmp_path / "upd", version_of)
    left = sorted(p.name for p in upd.iterdir())
    # newer FFmpeg comes along; older yt-dlp and unreadable versions stay out; a tool we don't have is installed
    assert left == ["ffmpeg.exe", "new-tool.exe"]


def test_failed_update_is_reported_once(monkeypatch, tmp_path):
    monkeypatch.setattr(components, "LOG_DIR", tmp_path)
    store = {}
    monkeypatch.setattr(components.settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(components.settings, "set", lambda k, v: store.__setitem__(k, v))
    log = tmp_path / "update.log"
    log.write_text("x  Update: waiting for the app to exit (PID 1)\nx  Update: done\n"
                   "x  Update: waiting for the app to exit (PID 2)\nx  Update: aborted, the old version stays\n")
    assert components.last_update_failed()
    assert not components.last_update_failed()  # once
    log.write_text("x  Update: waiting for the app to exit (PID 3)\nx  Update: done\n")
    assert not components.last_update_failed()


# ---------------------------------------------------------------- the updater itself (workers/apply_update.py)
def _tree(root: Path, files: dict) -> None:
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)


@pytest.fixture
def install(tmp_path):
    _tree(tmp_path / "inst", {"HyperLoader.exe": "old", "System/app/hyperloader/__init__.py": "old",
                              "System/runtime/python.exe": "old", "System/updating.lock": ""})
    _tree(tmp_path / "new", {"HyperLoader.exe": "new", "System/app/hyperloader/__init__.py": "new",
                             "System/runtime/python.exe": "new"})
    return tmp_path / "inst"


def _run(monkeypatch, tmp_path, pid=None, restart=True):
    if pid is None:
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        pid = p.pid
    started = []
    monkeypatch.setattr(au, "_start_app", lambda exe, cwd: started.append(exe))
    monkeypatch.setattr(au, "WAIT_MS", 300)
    monkeypatch.setattr(sys, "argv", ["apply_update.py", str(pid), str(tmp_path / "new"), str(tmp_path / "inst"),
                                      str(tmp_path / "update.log"), *(["--restart"] if restart else [])])
    monkeypatch.setattr(au.time, "sleep", lambda _s: None)
    return au.run(), started


def test_restart_opens_the_new_version(monkeypatch, tmp_path, install):
    result, started = _run(monkeypatch, tmp_path)
    assert result == au.DONE and started == [str(install / "HyperLoader.exe")]


def test_restart_opens_the_old_version_when_the_update_is_aborted(monkeypatch, tmp_path, install):
    def broken(*_a, **_k):
        raise OSError(32, "being used by another process")
    monkeypatch.setattr(au, "stage", broken)
    result, started = _run(monkeypatch, tmp_path)
    assert result == au.ABORTED
    assert started == [str(install / "HyperLoader.exe")]  # never a closed app without a word
    assert (install / "System/app/hyperloader/__init__.py").read_text() == "old"
    assert not (install / "System/updating.lock").exists()


def test_restart_opens_the_app_even_after_a_crash_in_the_updater(monkeypatch, tmp_path, install):
    def crash(*_a, **_k):
        raise ValueError("unexpected")
    monkeypatch.setattr(au, "stage", crash)
    result, started = _run(monkeypatch, tmp_path)
    assert result == au.ABORTED and started


def test_no_second_app_when_the_old_one_never_exited(monkeypatch, tmp_path, install):
    result, started = _run(monkeypatch, tmp_path, pid=os.getpid())  # this process keeps running
    assert result == au.APP_RUNNING and started == []


def test_without_restart_nothing_is_opened(monkeypatch, tmp_path, install):
    result, started = _run(monkeypatch, tmp_path, restart=False)
    assert result == au.DONE and started == []


def test_heartbeat_keeps_the_lock_fresh(tmp_path, monkeypatch):
    import threading
    lock = tmp_path / "updating.lock"
    lock.write_text("")
    os.utime(lock, (1, 1))
    monkeypatch.setattr(au, "HEARTBEAT_S", 0.01)
    stop = threading.Event()
    t = threading.Thread(target=au._heartbeat, args=(str(lock), stop))
    t.start()
    time.sleep(0.1)
    stop.set()
    t.join()
    assert lock.stat().st_mtime > 1000
