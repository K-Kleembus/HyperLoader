"""Synced playlists, channels and profiles: links HyperLoader checks again for new videos/songs.

yt-dlp tabs keep a download archive per synced link and kind of download (``data/sync/<id>.txt``), so a sync
only fetches what is new: the same playlist synced as video and as MP3 are two entries with an archive each
(one archive for both said "nothing new" to the MP3s, because the videos were in it).
Music tabs skip songs that already exist anyway, so re-reading the link is enough there.
"""
from __future__ import annotations

import copy
import json
import shutil
import time
import uuid
from pathlib import Path

from .history import url_key
from .paths import DATA_DIR
from .settings import Field, settings

KEY = "sync.items"
FIELD = Field(KEY, "Synced links", "list", default_factory=list)
SYNC_DIR = DATA_DIR / "sync"


def variant(options: dict | None) -> str:
    """What kind of download a synced link makes: "video", "audio mp3", "subtitles de" ... Entries of one link
    with another variant are separate entries with their own archive. Quality and the like don't count: a
    better quality setting later still means the same videos."""
    o = options or {}
    mode = str(o.get("mode") or "")
    if mode == "audio":
        return f"audio {o.get('audio_format') or ''}".strip()
    if mode == "subtitles":
        return f"subtitles {o.get('sub_lang') or ''}".strip()
    return mode


def variant_label(kind: str) -> str:
    """"audio mp3" -> "Audio · MP3" (for the Manage menu, where one link may be synced twice)."""
    mode, _, rest = kind.partition(" ")
    if not mode:
        return ""
    rest = rest.upper() if mode == "audio" else rest
    return mode.capitalize() + (f" · {rest}" if rest else "")


def items(module_id: str | None = None) -> list[dict]:
    raw = settings.get(KEY)
    # copies: changed in place, the stored list would compare equal and settings.set() would skip the save
    out = [copy.deepcopy(i) for i in raw if isinstance(i, dict) and i.get("id")] if isinstance(raw, list) else []
    for i in out:  # entries saved before variants existed (up to 1.9.x): their variant is that of their options
        if "variant" not in i:
            i["variant"] = variant(i.get("options"))
    return [i for i in out if module_id is None or i.get("module_id") == module_id]


def migrate() -> None:
    """Entries saved before variants existed get theirs written down, once. Nothing else changes: same id, same
    archive. A copy of the list and the archives is kept in data/sync/backup-1.9 first, just in case."""
    raw = settings.get(KEY)
    if not isinstance(raw, list) or all(not isinstance(i, dict) or "variant" in i for i in raw):
        return
    backup = SYNC_DIR / "backup-1.9"
    try:
        if not backup.exists():
            backup.mkdir(parents=True)
            (backup / "sync.items.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
            for f in SYNC_DIR.glob("*.txt"):
                shutil.copy2(f, backup / f.name)
    except OSError:
        return  # no backup, no change: the entries still work as they are (items() fills the variant in)
    _save(items())


def _save(all_items: list[dict]) -> None:
    settings.set(KEY, all_items)


def add(module_id: str, url: str, title: str = "", options: dict | None = None) -> dict:
    """Remember a link (again): an existing entry for the same link and variant keeps its archive and gets the
    new options; another variant (the same playlist as MP3 now) is a new entry with an archive of its own."""
    key, kind = url_key(url), variant(options)
    all_items = items()
    for it in all_items:
        if it.get("module_id") == module_id and it.get("key") == key and it.get("variant") == kind:
            it.update(url=url, options=options or {})
            _save(all_items)
            return it
    it = {"id": uuid.uuid4().hex[:12], "module_id": module_id, "url": url, "key": key, "title": title or url,
          "options": options or {}, "variant": kind, "added": time.time(), "last_sync": 0.0}
    _save(all_items + [it])
    return it


def get(item_id: str) -> dict | None:
    return next((i for i in items() if i.get("id") == item_id), None)


def update(item_id: str, **changes) -> None:
    all_items = items()
    for it in all_items:
        if it.get("id") == item_id:
            it.update(changes)
    _save(all_items)


def remove(item_id: str):
    """Stops syncing a link. Returns what ``restore`` needs to undo it (the entry and its archive)."""
    gone = get(item_id)
    f = archive(item_id)
    try:
        kept = f.read_text(encoding="utf-8") if f.exists() else ""
    except OSError:
        kept = ""
    _save([i for i in items() if i["id"] != item_id])
    f.unlink(missing_ok=True)
    return gone, kept


def restore(removed) -> None:
    """Undo of ``remove``: the entry and its archive come back."""
    item, kept = removed
    if not item or get(item["id"]):
        return
    _save(items() + [item])
    if kept:
        archive(item["id"]).write_text(kept, encoding="utf-8")


def find(module_id: str, url: str, options: dict | None = None) -> dict | None:
    """The entry ``add`` would update for this link and kind of download, if there is one."""
    key, kind = url_key(url), variant(options)
    return next((i for i in items(module_id) if i.get("key") == key and i.get("variant") == kind), None)


def mark_downloaded(item_id: str, lines: list[str]) -> None:
    """Adds yt-dlp archive lines ("youtube <id>") to a synced link's archive: those videos count as downloaded and
    are never fetched (where a new synced link starts, see modules/sync_start.py)."""
    f = archive(item_id)
    have = set(f.read_text(encoding="utf-8").splitlines()) if f.exists() else set()
    new = [ln for ln in dict.fromkeys(lines) if ln not in have]
    if new:
        with f.open("a", encoding="utf-8") as out:
            out.write("".join(ln + "\n" for ln in new))


def archive(item_id: str) -> Path:
    """yt-dlp's list of what was already downloaded for this link."""
    SYNC_DIR.mkdir(parents=True, exist_ok=True)
    return SYNC_DIR / f"{item_id}.txt"
