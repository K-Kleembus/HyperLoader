"""Synced playlists, channels and profiles: links HyperLoader checks again for new videos/songs.

yt-dlp tabs keep a download archive per synced link (``data/sync/<id>.txt``), so a sync only fetches what is new.
Music tabs skip songs that already exist anyway, so re-reading the link is enough there.
"""
from __future__ import annotations

import copy
import time
import uuid
from pathlib import Path

from .history import url_key
from .paths import DATA_DIR
from .settings import Field, settings

KEY = "sync.items"
FIELD = Field(KEY, "Synced links", "list", default_factory=list)
SYNC_DIR = DATA_DIR / "sync"


def items(module_id: str | None = None) -> list[dict]:
    raw = settings.get(KEY)
    # copies: changed in place, the stored list would compare equal and settings.set() would skip the save
    out = [copy.deepcopy(i) for i in raw if isinstance(i, dict) and i.get("id")] if isinstance(raw, list) else []
    return [i for i in out if module_id is None or i.get("module_id") == module_id]


def _save(all_items: list[dict]) -> None:
    settings.set(KEY, all_items)


def add(module_id: str, url: str, title: str = "", options: dict | None = None) -> dict:
    """Remember a link (again): an existing entry for the same link keeps its archive, gets the new options."""
    key = url_key(url)
    all_items = items()
    for it in all_items:
        if it["module_id"] == module_id and it["key"] == key:
            it.update(url=url, options=options or {})
            _save(all_items)
            return it
    it = {"id": uuid.uuid4().hex[:12], "module_id": module_id, "url": url, "key": key, "title": title or url,
          "options": options or {}, "added": time.time(), "last_sync": 0.0}
    _save(all_items + [it])
    return it


def get(item_id: str) -> dict | None:
    return next((i for i in items() if i["id"] == item_id), None)


def update(item_id: str, **changes) -> None:
    all_items = items()
    for it in all_items:
        if it["id"] == item_id:
            it.update(changes)
    _save(all_items)


def remove(item_id: str) -> None:
    _save([i for i in items() if i["id"] != item_id])
    archive(item_id).unlink(missing_ok=True)


def archive(item_id: str) -> Path:
    """yt-dlp's list of what was already downloaded for this link."""
    SYNC_DIR.mkdir(parents=True, exist_ok=True)
    return SYNC_DIR / f"{item_id}.txt"
