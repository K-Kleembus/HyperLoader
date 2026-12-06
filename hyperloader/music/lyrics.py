"""Song lyrics from LRCLIB (https://lrclib.net) – a free, open lyrics database, no account needed.

Returns plain lyrics (for the tags) and, when available, time-synced lyrics in LRC format (for a .lrc file
next to the song, which many players show line by line).
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from ..version import APP_NAME, UPDATE_REPO, VERSION
from .model import TrackMeta

API = "https://lrclib.net/api"
UA = f"{APP_NAME}/{VERSION} (https://github.com/{UPDATE_REPO})"  # LRCLIB asks apps to name themselves
_STAMP = re.compile(r"^\[\d+:\d+(?:[.:]\d+)?\]\s?", re.M)


def _call(path: str, params: dict) -> object | None:
    url = f"{API}/{path}?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in ("", None, 0)})
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def plain_from_synced(synced: str) -> str:
    return _STAMP.sub("", synced).strip()


def fetch(m: TrackMeta, log=lambda s: None) -> tuple[str, str]:
    """(plain, synced) – empty strings when nothing is found. Instrumentals come back empty too."""
    hit = _call("get", {"artist_name": m.main_artist, "track_name": m.title, "album_name": m.album,
                        "duration": round(m.duration) if m.duration else None})
    if not hit:  # the exact lookup needs album + length to match; search is more forgiving
        found = _call("search", {"artist_name": m.main_artist, "track_name": m.title}) or []
        if m.duration:
            found = [f for f in found if f.get("duration") and abs(f["duration"] - m.duration) <= 4]
        hit = next((f for f in found if f.get("syncedLyrics")), None) or next(
            (f for f in found if f.get("plainLyrics")), None)
    if not hit or hit.get("instrumental"):
        log("Lyrics: none found" if not hit else "Lyrics: instrumental")
        return "", ""
    synced = (hit.get("syncedLyrics") or "").strip()
    plain = (hit.get("plainLyrics") or "").strip() or plain_from_synced(synced)
    log(f"Lyrics: found ({'synced' if synced else 'plain'}) – LRCLIB #{hit.get('id')}")
    return plain, synced
