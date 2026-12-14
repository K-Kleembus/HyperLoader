"""Applies a downloaded HyperLoader update.

Started (detached, without console) by the app right before it quits. It runs
with the python of the *new* version (inside the data cache), so the installed
runtime is not locked and can be replaced.

Target layout (since 1.2.0): HyperLoader.exe, README.txt, Output/ and System/ with
runtime/, app/, bin/ and the personal data/, engines/, models/.
Installs of 1.1.x still have everything at the top level; they are moved into System/ here.
The update itself comes either in the new layout (System/ inside) or - for 1.1.x updaters,
which expect runtime/ and app/ at the top - in the old one.

While it runs, System/updating.lock exists (written by the app before it quits);
HyperLoader.exe waits for it to go away instead of starting a half-copied app.
The app only opens again afterwards if it was closed with "Restart now" (--restart).

usage: pythonw apply_update.py <old_pid> <new_root> <app_dir> <log_file> [--restart]
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time

SYSTEM = "System"
PERSONAL = ("data", "engines", "models")   # never touched here (the app moves them into System/)
CODE = ("runtime", "app", "bin")           # shipped with every release
REPLACE = ("runtime", "app")               # replaced completely (no stale files); bin/ is merged
TOP_FILES = ("HyperLoader.exe", "README.txt")
OBSOLETE = ("LIESMICH.txt",)               # files older versions shipped, removed on update
WAIT_MS = 120_000                          # for the old app to exit
TOOLS = ("yt-dlp", "ffmpeg", "ffprobe", "deno", "uv", "uvx")


def ours(name: str, p: str) -> bool:
    """Is <app folder>/<name> an old HyperLoader folder (1.1 layout)? Installed into a folder that had other things
    in it, someone else's bin/ or app/ must never be moved or deleted."""
    try:
        if name == "app":
            return os.path.isfile(os.path.join(p, "hyperloader", "__init__.py"))
        if name == "runtime":
            return os.path.isfile(os.path.join(p, "python.exe")) and \
                os.path.isdir(os.path.join(p, "Lib", "site-packages", "PySide6"))
        if name == "bin":
            names = [x.lower() for x in os.listdir(p)]
            return bool(names) and all(
                x.endswith(".exe") and x[:-4].removesuffix(".old").removesuffix(".new") in TOOLS for x in names)
    except OSError:
        return False
    return False


def swap_in(s: str, d: str) -> None:
    """Replace folder d by a copy of s so that a failure at any point leaves the old d working: copy next to it
    first, then two renames (the old one is deleted last)."""
    new, old = d + ".new", d + ".old"
    for x in (new, old):
        if os.path.isdir(x):
            shutil.rmtree(x)
    try:
        shutil.copytree(s, new)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise
    if os.path.isdir(d):
        os.replace(d, old)
    try:
        os.replace(new, d)
    except BaseException:
        if os.path.isdir(old):
            os.replace(old, d)
        raise
    shutil.rmtree(old, ignore_errors=True)


def main() -> None:
    pid, src, dst, log = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    restart = "--restart" in sys.argv[5:]

    def write(msg: str) -> None:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")

    def retry(what: str, fn) -> None:
        for attempt in range(20):
            try:
                fn()
                write(f"Update: {what}")
                return
            except OSError as e:
                if attempt == 19:
                    write(f"Update: ERROR ({what}): {e}")
                time.sleep(0.5)

    write(f"Update: waiting for the app to exit (PID {pid})")
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        still_running = k32.WaitForSingleObject(handle, WAIT_MS) == 0x102  # WAIT_TIMEOUT
        k32.CloseHandle(handle)
        if still_running:  # replacing files under a running app would leave both halves broken
            write("Update: aborted, the app didn't exit (nothing was changed)")
            unlock(dst)
            return
    time.sleep(1.0)  # let Windows release file handles

    src_sys = os.path.join(src, SYSTEM) if os.path.isdir(os.path.join(src, SYSTEM)) else src  # new / old package
    dst_sys = os.path.join(dst, SYSTEM)
    os.makedirs(dst_sys, exist_ok=True)

    # 1. an old (1.1.x) install: move bin/ (may hold self-updated tools) into System/.
    #    data/, engines/ and models/ are moved by the new app on its first start (paths.migrate_old_layout):
    #    this script runs from a python inside data/, so data/ can't be moved from here.
    old, new = os.path.join(dst, "bin"), os.path.join(dst_sys, "bin")
    if os.path.isdir(old) and not os.path.exists(new) and ours("bin", old):
        retry(f"moved bin to {SYSTEM}\\bin", lambda: os.replace(old, new))

    # 2. the code
    for name in CODE:
        s, d = os.path.join(src_sys, name), os.path.join(dst_sys, name)
        if not os.path.isdir(s):
            continue

        def copy(s=s, d=d, name=name):
            if name in REPLACE:
                swap_in(s, d)
            else:
                shutil.copytree(s, d, dirs_exist_ok=True)
        retry(f"replaced {SYSTEM}\\{name}", copy)

    # 3. files at the top
    def put(s: str, d: str) -> None:
        try:
            shutil.copy2(s, d)
        except PermissionError:
            # HyperLoader.exe is running (someone opened it meanwhile and it waits for this update):
            # a running exe can't be overwritten, but it can be renamed; the app deletes the .old later
            old = d + ".old"
            if os.path.exists(old):
                os.remove(old)
            os.replace(d, old)
            shutil.copy2(s, d)

    for name in TOP_FILES:
        s = os.path.join(src, name)
        if os.path.isfile(s):
            retry(f"replaced {name}", lambda s=s, d=os.path.join(dst, name): put(s, d))
    if not os.path.isdir(os.path.join(dst, "Output")):
        os.makedirs(os.path.join(dst, "Output"), exist_ok=True)

    # 4. leftovers of the old layout
    if os.path.isdir(os.path.join(dst_sys, "runtime")):
        for name in CODE:
            old = os.path.join(dst, name)
            if os.path.isdir(old) and ours(name, old):
                retry(f"removed old {name}", lambda o=old: shutil.rmtree(o))
    for name in OBSOLETE:
        p = os.path.join(dst, name)
        if os.path.isfile(p):
            retry(f"removed obsolete {name}", lambda p=p: os.remove(p))

    unlock(dst)
    if restart:
        exe = os.path.join(dst, "HyperLoader.exe")
        write("Update: done, restarting HyperLoader")
        subprocess.Popen([exe], cwd=dst, close_fds=True, creationflags=0x00000008 | 0x00000200)
    else:
        write("Update: done")


def unlock(dst: str) -> None:
    try:
        os.remove(os.path.join(dst, SYSTEM, "updating.lock"))
    except OSError:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        try:
            with open(sys.argv[4], "a", encoding="utf-8") as fh:
                fh.write(f"Update: aborted: {e!r}\n")
        except Exception:  # noqa: BLE001
            pass
    finally:
        if len(sys.argv) > 3:
            unlock(sys.argv[3])  # never leave HyperLoader.exe waiting for an update that is over
