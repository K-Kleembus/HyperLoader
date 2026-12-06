"""Run blocking functions in a background thread and get the result back on the UI thread."""
from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

log = logging.getLogger("hyperloader.tasks")
_alive: set["_Signals"] = set()


class _Signals(QObject):
    done = Signal(object)
    error = Signal(object)


class _Runnable(QRunnable):
    def __init__(self, fn: Callable[[], Any], sig: _Signals) -> None:
        super().__init__()
        self.fn, self.sig = fn, sig

    def run(self) -> None:
        try:
            try:
                result = self.fn()
            except Exception as e:  # noqa: BLE001
                log.exception("background task failed")
                self.sig.error.emit(e)
            else:
                self.sig.done.emit(result)
        except RuntimeError:  # the app is closing: nobody is listening anymore
            pass


def run_in_thread(fn: Callable[[], Any], on_done: Callable[[Any], None] | None = None,
                  on_error: Callable[[Exception], None] | None = None) -> None:
    sig = _Signals()
    _alive.add(sig)

    def _finish(cb, value):
        _alive.discard(sig)
        if cb:
            cb(value)

    sig.done.connect(lambda r: _finish(on_done, r))
    sig.error.connect(lambda e: _finish(on_error, e))
    QThreadPool.globalInstance().start(_Runnable(fn, sig))
