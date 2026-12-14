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
