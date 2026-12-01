"""Persistent history of finished jobs (shown on the home page)."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field

from PySide6.QtCore import QObject, Signal

from .paths import HISTORY_FILE, from_portable, to_portable

log = logging.getLogger("hyperloader.history")
MAX_ENTRIES = 300


@dataclass
class HistoryEntry:
    module_id: str
    title: str
    state: str
    detail: str
    outputs: list[str] = field(default_factory=list)  # portable paths
    log: str = ""
    time: float = 0.0

    def output_paths(self):
        return [p for p in (from_portable(o) for o in self.outputs) if p]


class History(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[HistoryEntry] = []
        try:
            if HISTORY_FILE.exists():
                raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                self.entries = [HistoryEntry(**e) for e in raw]
        except Exception:  # noqa: BLE001
            log.exception("history unreadable, starting fresh")

    def record_job(self, job) -> None:
        self.entries.insert(0, HistoryEntry(
            module_id=job.module_id, title=job.title, state=job.state.value, detail=job.detail,
            outputs=[to_portable(o) for o in job.outputs], log=to_portable(job.log.path), time=time.time(),
        ))
        del self.entries[MAX_ENTRIES:]
        self._save()

    def clear(self) -> None:
        self.entries.clear()
        self._save()

    def _save(self) -> None:
        try:
            HISTORY_FILE.write_text(json.dumps([asdict(e) for e in self.entries], ensure_ascii=False, indent=1),
                                    encoding="utf-8")
        except OSError:
            log.exception("could not save history")
        self.changed.emit()


history = History()
