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
import threading
import time

SYSTEM = "System"
PERSONAL = ("data", "engines", "models")   # never touched here (the app moves them into System/)
CODE = ("runtime", "app", "bin")           # shipped with every release
REPLACE = ("runtime", "app")               # replaced completely (no stale files); bin/ is merged
TOP_FILES = ("HyperLoader.exe", "README.txt")
OBSOLETE = ("LIESMICH.txt",)               # files older versions shipped, removed on update
WAIT_MS = 120_000                          # for the old app to exit
TOOLS = ("yt-dlp", "ffmpeg", "ffprobe", "deno", "uv", "uvx")


def _tool_file(x: str) -> bool:
    """yt-dlp.exe, and what updates leave: deno.old.exe (ours), yt-dlp.exe.old (yt-dlp -U)."""
    x = x.lower()
    for tail in (".exe", ".old.exe", ".new.exe", ".exe.old", ".exe.new"):
        if x.endswith(tail) and x[:-len(tail)] in TOOLS:
            return True
    return False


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
            return bool(names) and all(_tool_file(x) for x in names)
    except OSError:
        return False
    return False


def stage(s: str, d: str) -> None:
    """Copy the new version next to the old one (d.new). The old d isn't touched; a failure here changes nothing."""
    old, new = d + ".old", d + ".new"
    if not os.path.isdir(d) and os.path.isdir(old):  # an earlier run stopped between its two renames
        os.replace(old, d)
    if os.path.isdir(new):
        shutil.rmtree(new)
    try:
        shutil.copytree(s, new)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise


def swap(d: str) -> None:
    """d.new becomes d, the old d becomes d.old (deleted later). Undone if the second rename fails."""
    old, new = d + ".old", d + ".new"
    if not os.path.isdir(d) and os.path.isdir(old):  # a try before stopped halfway: the old copy is the only one
        os.replace(old, d)
    if os.path.isdir(old):
        shutil.rmtree(old)
    if os.path.isdir(d):
        os.replace(d, old)
    try:
        os.replace(new, d)
    except BaseException:
        if os.path.isdir(old) and not os.path.isdir(d):
            os.replace(old, d)
        raise


def unswap(d: str) -> None:
    """Back to the old version of d (after another folder couldn't be swapped)."""
    old, new = d + ".old", d + ".new"
    if os.path.isdir(old):
        if os.path.isdir(d):
            os.replace(d, new)
        os.replace(old, d)


HEARTBEAT_S = 30                           # the launcher takes a lock older than 5 minutes for a crashed update

# how main() ended
DONE, ABORTED, APP_RUNNING = "done", "aborted", "app_running"


def _wait_for_exit(pid: int, ms: int) -> bool:
    """True once the process ``pid`` is gone (or never existed), False if it still runs after ``ms``."""
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return True
        still_running = k32.WaitForSingleObject(handle, ms) == 0x102  # WAIT_TIMEOUT
        k32.CloseHandle(handle)
        return not still_running
    end = time.monotonic() + ms / 1000
    while True:  # elsewhere (tests on Linux/macOS): poll
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def _start_app(exe: str, cwd: str) -> None:
    """Open HyperLoader.exe detached (no console, own process group)."""
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe], cwd=cwd, close_fds=True, creationflags=flags)


def _heartbeat(lock: str, stop: threading.Event) -> None:
    """Keep the lock fresh while files are copied: a slow disk with a virus scanner can take longer than the
    launcher's 5 minutes, and it would then start the old app in the middle of the update."""
    while not stop.wait(HEARTBEAT_S):
        try:
            os.utime(lock)
        except OSError:
            pass


def main() -> str:
    """Applies the update; returns DONE, ABORTED (the old version stays) or APP_RUNNING (nothing was touched)."""
    pid, src, dst, log = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]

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
    if not _wait_for_exit(pid, WAIT_MS):  # replacing files under a running app would leave both halves broken
        write("Update: aborted, the app didn't exit (nothing was changed)")
        unlock(dst)
        return APP_RUNNING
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

    # 2. the code: runtime/ and app/ belong together (new app code on the old runtime may not even start), so both
    #    are copied first, then swapped in by renames; if either can't be swapped, both stay old and nothing else
    #    is touched
    lock = os.path.join(dst_sys, "updating.lock")

    def touch() -> None:  # the launcher takes a lock older than 5 minutes for a crashed update (also _heartbeat)
        try:
            os.utime(lock)
        except OSError:
            pass

    def attempt(what: str, fn) -> bool:
        for n in range(20):
            touch()
            try:
                fn()
                write(f"Update: {what}")
                return True
            except OSError as e:
                if n == 19:
                    write(f"Update: ERROR ({what}): {e}")
                time.sleep(0.5)
        return False

    pairs = [(os.path.join(src_sys, name), os.path.join(dst_sys, name)) for name in REPLACE]
    pairs = [(s, d) for s, d in pairs if os.path.isdir(s)]
    for s, d in pairs:
        if not attempt(f"copied new {os.path.basename(d)}", lambda s=s, d=d: stage(s, d)):
            for _s, d2 in pairs:
                shutil.rmtree(d2 + ".new", ignore_errors=True)
            write("Update: aborted, nothing was changed")
            unlock(dst)
            return ABORTED
    swapped = []
    for _s, d in pairs:
        if not attempt(f"replaced {SYSTEM}\\{os.path.basename(d)}", lambda d=d: swap(d)):
            stuck = set()
            for d2 in [*reversed(swapped), d]:  # d too: a failed try may have left it as d.old
                if not attempt(f"undid {os.path.basename(d2)}", lambda d2=d2: unswap(d2)):
                    stuck.add(d2)
            for _s2, d2 in pairs:
                if d2 not in stuck:  # else the new copy may be the only complete one left
                    shutil.rmtree(d2 + ".new", ignore_errors=True)
            write("Update: aborted, the old version stays (a file was in use)")
            unlock(dst)
            return ABORTED
        swapped.append(d)
    for d in swapped:
        shutil.rmtree(d + ".old", ignore_errors=True)  # a locked leftover is removed by the app on its next start
    for name in CODE:
        if name in REPLACE:
            continue
        s, d = os.path.join(src_sys, name), os.path.join(dst_sys, name)
        if os.path.isdir(s):
            retry(f"updated {SYSTEM}\\{name}", lambda s=s, d=d: shutil.copytree(s, d, dirs_exist_ok=True))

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
    write("Update: done")
    return DONE


def unlock(dst: str) -> None:
    try:
        os.remove(os.path.join(dst, SYSTEM, "updating.lock"))
    except OSError:
        pass


def run() -> str:
    """main() plus everything that must happen however it ends: the lock goes away, and with "Restart now" the
    app opens again - the new version, or the old one if the update was aborted (else the user is left with a
    closed app and no word why). Not when the old app never exited: it is still open."""
    restart = "--restart" in sys.argv[5:]
    stop = threading.Event()
    if len(sys.argv) > 3:
        threading.Thread(target=_heartbeat, args=(os.path.join(sys.argv[3], SYSTEM, "updating.lock"), stop),
                         daemon=True).start()
    result = ABORTED
    try:
        result = main()
    except Exception as e:  # noqa: BLE001
        try:
            with open(sys.argv[4], "a", encoding="utf-8") as fh:
                fh.write(f"Update: aborted: {e!r}\n")
        except Exception:  # noqa: BLE001
            pass
    finally:
        stop.set()
        if len(sys.argv) > 3:
            unlock(sys.argv[3])  # never leave HyperLoader.exe waiting for an update that is over
    if restart and result != APP_RUNNING and len(sys.argv) > 3:
        try:
            with open(sys.argv[4], "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + "Update: restarting HyperLoader\n")
        except OSError:
            pass
        try:
            _start_app(os.path.join(sys.argv[3], "HyperLoader.exe"), sys.argv[3])
        except OSError:
            pass
    return result


if __name__ == "__main__":
    run()
