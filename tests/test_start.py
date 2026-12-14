"""A start that can't work (read-only folder) says why instead of silently doing nothing."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ("import ctypes, runpy, sys; "
         "ctypes.windll.user32.MessageBoxW = lambda h, text, title, f: print('BOX:', text); "
         "sys.argv = ['main.py']; runpy.run_path(r'%s', run_name='__main__')" % (ROOT / "main.py"))


def _start(home: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "HYPERLOADER_HOME": str(home), "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    return subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, timeout=60)


def test_read_only_app_folder_shows_a_message(tmp_path):
    home = tmp_path / "HyperLoader"
    (home / "System").mkdir(parents=True)
    (home / "HyperLoader.exe").write_text("")
    user = os.environ.get("USERNAME", "")
    subprocess.run(["icacls", str(home / "System"), "/deny", f"{user}:(AD,WD)"], capture_output=True, check=True)
    try:
        r = _start(home)
    finally:
        subprocess.run(["icacls", str(home / "System"), "/remove:d", user], capture_output=True)
    assert r.returncode == 1, r.stderr[-500:]
    assert "BOX: HyperLoader can't write to its folder." in r.stdout


def test_two_quick_starts_open_one_app():
    """Double-click twice fast: the second start hands over to the first instead of opening a second app."""
    import time
    home = ROOT / "build" / "test-home"
    assert (home / "HyperLoader.exe").exists()  # made by conftest
    env = {**os.environ, "HYPERLOADER_HOME": str(home), "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT)}
    procs = [subprocess.Popen([sys.executable, str(ROOT / "main.py")], env=env, cwd=str(ROOT),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(2)]
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and all(p.poll() is None for p in procs):
            time.sleep(0.2)
        time.sleep(1)
        alive = [p for p in procs if p.poll() is None]
        assert len(alive) == 1, "two apps running"
        assert [p.returncode for p in procs if p.poll() is not None] == [0]
    finally:
        for p in procs:
            if p.poll() is None:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
