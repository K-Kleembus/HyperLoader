"""Persistent history of finished jobs (shown on the home page)."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field

from PySide6.QtCore import QObject, Signal

from .paths import HISTORY_FILE, from_portable, to_portable, write_atomic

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
    source: str = ""   # normalized link (url_key) of what was downloaded, "" for local files
    variant: str = ""  # e.g. "video" / "audio": the same link as audio is something new

    def output_paths(self):
        return [p for p in (from_portable(o) for o in self.outputs) if p]


class History(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[HistoryEntry] = []
        try:
            raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8")) if HISTORY_FILE.exists() else []
        except (OSError, ValueError):
            log.exception("history unreadable, starting fresh (old file kept as history.broken.json)")
            try:
                HISTORY_FILE.replace(HISTORY_FILE.with_name("history.broken.json"))
            except OSError:
                pass
            raw = []
        known = HistoryEntry.__dataclass_fields__
        for e in raw if isinstance(raw, list) else []:
            try:  # one odd entry (e.g. written by a newer version) costs that entry, not the whole history
                self.entries.append(HistoryEntry(**{k: v for k, v in e.items() if k in known}))
            except (TypeError, AttributeError):
                log.warning("history entry skipped: %r", e)

    def record_job(self, job) -> None:
        self.entries.insert(0, HistoryEntry(
            module_id=job.module_id, title=job.title, state=job.state.value, detail=job.detail,
            outputs=[to_portable(o) for o in job.outputs], log=to_portable(job.log.path), time=time.time(),
            source=getattr(job, "source", ""), variant=getattr(job, "variant", ""),
        ))
        del self.entries[MAX_ENTRIES:]
        self._save()

    def find(self, source: str, variant: str) -> HistoryEntry | None:
        """The last successful download of this link (same variant) whose files still exist."""
        if not source:
            return None
        for e in self.entries:
            if (e.source == source and e.variant == variant and e.state == "done"
                    and any(p.exists() for p in e.output_paths())):
                return e
        return None

    def clear(self) -> list:
        """Empties the history; returns the entries for ``restore`` (Undo)."""
        old = list(self.entries)
        self.entries.clear()
        self._save()
        return old

    def restore(self, entries: list) -> None:
        self.entries = list(entries) + [e for e in self.entries if e not in entries]
        del self.entries[MAX_ENTRIES:]
        self._save()

    def _save(self) -> None:
        try:
            write_atomic(HISTORY_FILE, json.dumps([asdict(e) for e in self.entries], ensure_ascii=False, indent=1))
        except OSError:
            log.exception("could not save history")
        self.changed.emit()


history = History()

_YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([\w-]{11})", re.I)
_TRACKING = re.compile(r"^(utm_\w+|si|feature|igsh|igshid|fbclid|gclid|ref|ref_src|s|t|pp|is_from_webapp|sender_device)$", re.I)


def url_key(url: str) -> str:
    """Same thing, same key: drops tracking parameters, "www.", "m." and trailing slashes;
    every way of writing a YouTube video link becomes "youtube:<id>"."""
    url = url.strip()
    m = _YT_ID.search(url)
    if m and "list=" not in url:
        return "youtube:" + m.group(1)
    try:
        u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
    except ValueError:
        return url
    host = re.sub(r"^(www|m|mobile)\.", "", u.hostname or "")
    query = urllib.parse.urlencode(sorted((k, v) for k, v in urllib.parse.parse_qsl(u.query) if not _TRACKING.match(k)))
    return f"{host}{u.path.rstrip('/')}" + (f"?{query}" if query else "")


def ago(ts: float) -> str:
    d = time.time() - ts
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return time.strftime("%d %b %Y", time.localtime(ts))  # "14 Dec 2026": the app is English, and unambiguous
