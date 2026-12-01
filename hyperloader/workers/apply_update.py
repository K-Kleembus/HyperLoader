"""Applies a downloaded HyperLoader update.

Started (detached, without console) by the app right before it quits. It runs
with the python of the *new* version (inside data/cache/update/...), so the
installed runtime is not locked and can be replaced.

usage: pythonw apply_update.py <old_pid> <new_root> <app_dir> <log_file>
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time

KEEP = {"data", "engines", "models", "Output"}   # personal / big folders: never touched
REPLACE = {"app", "runtime"}                       # replaced completely (no stale files)


def main() -> None:
    pid, src, dst, log = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]

    def write(msg: str) -> None:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")

    write(f"Update: warte auf Programmende (PID {pid})")
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        k32.WaitForSingleObject(handle, 120_000)
        k32.CloseHandle(handle)
    time.sleep(1.0)  # let Windows release file handles

    for name in os.listdir(src):
        if name in KEEP:
            continue
        s, d = os.path.join(src, name), os.path.join(dst, name)
        for attempt in range(20):
            try:
                if os.path.isdir(s):
                    if name in REPLACE and os.path.isdir(d):
                        shutil.rmtree(d)
                    shutil.copytree(s, d, dirs_exist_ok=True)
                else:
                    shutil.copy2(s, d)
                write(f"Update: {name} ersetzt")
                break
            except OSError as e:
                if attempt == 19:
                    write(f"Update: FEHLER bei {name}: {e}")
                time.sleep(0.5)

    exe = os.path.join(dst, "HyperLoader.exe")
    write("Update: fertig, starte HyperLoader neu")
    subprocess.Popen([exe], cwd=dst, close_fds=True, creationflags=0x00000008 | 0x00000200)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        try:
            with open(sys.argv[4], "a", encoding="utf-8") as fh:
                fh.write(f"Update: abgebrochen: {e!r}\n")
        except Exception:  # noqa: BLE001
            pass
