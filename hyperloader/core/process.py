"""Running external programs without console windows.

``ProcessRunner`` streams output line by line (Qt signals, non-blocking);
``run_capture`` is a blocking helper for short calls inside worker threads.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from .paths import CREATE_NO_WINDOW, SYSTEM32

log = logging.getLogger("hyperloader.process")

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")  # terminal color codes
UTF8_ENV = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}


class ProcessRunner(QObject):
    line = Signal(str)          # one line of combined stdout/stderr (\r updates count as lines)
    finished = Signal(int)      # exit code; -1 if it crashed, was killed or could not start
    _tree_gone = Signal()       # from the taskkill thread: the process and its children are gone

    def __init__(self, program: str | Path, args: Sequence[str], cwd: str | Path | None = None,
                 env: dict[str, str] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.program = str(program)
        self.args = [str(a) for a in args]
        self._proc = QProcess(self)
        self._proc.setProcessChannelMode(QProcess.MergedChannels)
        if cwd:
            self._proc.setWorkingDirectory(str(cwd))
        e = QProcessEnvironment.systemEnvironment()
        for k, v in {**UTF8_ENV, **(env or {})}.items():
            e.insert(k, v)
        self._proc.setProcessEnvironment(e)
        self._buf = b""
        self._killed = False
        self._done = False
        self._proc.readyReadStandardOutput.connect(self._read)
        self._proc.finished.connect(self._on_finished)
        self._proc.errorOccurred.connect(self._on_error)
        self._after_kill: list = []
        self._tree_gone.connect(self._run_after_kill)

    @property
    def running(self) -> bool:
        return self._proc.state() != QProcess.NotRunning

    def command_line(self) -> str:
        return subprocess.list2cmdline([self.program, *self.args])

    def start(self) -> None:
        log.info("start: %s", self.command_line())
        self._proc.start(self.program, self.args)

    def write(self, text: str) -> None:
        self._proc.write(text.encode("utf-8"))

    def kill(self, then=None) -> None:
        """Kill the process *and* its children (ffmpeg, deno, ...). taskkill takes ~100 ms, so it runs in a thread
        and the UI never waits for it ("Cancel all" with many jobs); ``then`` is called on the UI thread once the
        whole tree is gone – the place to delete half-written files, which are locked until then."""
        if then is not None:
            self._after_kill.append(then)
        if not self.running:
            self._run_after_kill()
            return
        self._killed = True
        pid = self._proc.processId()
        if not pid:
            self._proc.kill()
        # the tree first: killing the parent first would orphan its children (yt-dlp.exe runs its work in a child
        # process, which then keeps the file it was writing locked)

        def taskkill() -> None:
            if pid:
                subprocess.run([str(SYSTEM32 / "taskkill.exe"), "/PID", str(pid), "/T", "/F"], capture_output=True,
                               creationflags=CREATE_NO_WINDOW)
            try:
                self._tree_gone.emit()
            except RuntimeError:  # runner already deleted
                pass

        threading.Thread(target=taskkill, name="taskkill", daemon=True).start()

    def _run_after_kill(self) -> None:
        if self.running:
            self._proc.kill()
        callbacks, self._after_kill = self._after_kill, []
        for cb in callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001
                log.exception("cleanup after kill failed")

    # ---------------------------------------------------------------- internals
    def _read(self) -> None:
        self._buf += bytes(self._proc.readAllStandardOutput())
        self._buf = self._buf.replace(b"\r\n", b"\n")
        while True:
            idx = min((i for i in (self._buf.find(b"\n"), self._buf.find(b"\r")) if i >= 0), default=-1)
            if idx < 0:
                break
            raw, self._buf = self._buf[:idx], self._buf[idx + 1:]
            text = ANSI_RE.sub("", raw.decode("utf-8", errors="replace")).rstrip()
            if text:
                self.line.emit(text)

    def _flush(self) -> None:
        self._read()
        if self._buf.strip():
            self.line.emit(self._buf.decode("utf-8", errors="replace").rstrip())
        self._buf = b""

    def _on_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        if self._done:
            return
        self._done = True
        self._flush()
        if self._killed or status == QProcess.CrashExit:
            code = -1
        self.finished.emit(code)

    def _on_error(self, err: QProcess.ProcessError) -> None:
        if err == QProcess.FailedToStart and not self._done:
            self._done = True
            self.line.emit(f"Could not start program: {self.program}")
            self.finished.emit(-1)


def run_capture(args: Sequence[str | Path], timeout: float = 60, env: dict[str, str] | None = None,
                cwd: str | Path | None = None) -> tuple[int, str]:
    """Blocking run (use from worker threads only). Returns (exit_code, combined_output).

    On timeout the whole process tree goes: subprocess.run would kill only the direct child, and a grandchild
    still holding the output pipe (yt-dlp's ffmpeg, uv's python) kept running and made the wait hang for good."""
    try:
        proc = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=CREATE_NO_WINDOW, cwd=cwd,
                                env={**os.environ, **UTF8_ENV, **(env or {})})
    except FileNotFoundError:
        return -1, f"not found: {args[0]}"
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        return -1, "Timed out"
    out = (stdout or b"").decode("utf-8", "replace") + (stderr or b"").decode("utf-8", "replace")
    return proc.returncode, out.strip()


def _kill_tree(pid: int) -> None:
    subprocess.run([str(SYSTEM32 / "taskkill.exe"), "/PID", str(pid), "/T", "/F"], capture_output=True,
                   creationflags=CREATE_NO_WINDOW)


def run_streaming(args: Sequence[str | Path], on_line, env: dict[str, str] | None = None,
                  cwd: str | Path | None = None, should_cancel=None) -> int:
    """Blocking run that reports each output line (use from worker threads only)."""
    proc = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=CREATE_NO_WINDOW, cwd=cwd,
                            env={**os.environ, **UTF8_ENV, **(env or {})})
    assert proc.stdout is not None
    canceled = threading.Event()
    if should_cancel:  # also while the tool prints nothing (uv resolving, a big download): checked 4x a second
        def watch() -> None:
            while proc.poll() is None:
                if should_cancel():
                    canceled.set()
                    _kill_tree(proc.pid)
                    return
                time.sleep(0.25)
        threading.Thread(target=watch, name="cancel-watch", daemon=True).start()
    for raw in iter(proc.stdout.readline, b""):
        if canceled.is_set():
            break
        on_line(ANSI_RE.sub("", raw.decode("utf-8", "replace")).rstrip())
    code = proc.wait()
    return -1 if canceled.is_set() else code
