"""Fills in album, track number, ISRC, genre ... from Deezer's public API (no login).

Only used for what the streaming link didn't already provide. Compilations
("Best of the 80s") are avoided so the song ends up with its real album.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from difflib import SequenceMatcher

from .model import UA, TrackMeta
from .sources import core_title, norm

log = logging.getLogger("hyperloader.music")

_COMPILATION = re.compile(r"\b(hits|best of|greatest|collection|compilation|now that|party|the very best|"
                          r"essentials|anthology|decades|classics|top \d+|summer|workout|various)\b", re.I)
_VARIOUS = {"various artists", "verschiedene interpreten", "multi interpretes", "artistes divers", "varios artistas"}


def _get(path: str) -> dict:
    req = urllib.request.Request("https://api.deezer.com/" + path, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read().decode("utf-8"))
    if isinstance(d, dict) and d.get("error"):
        raise RuntimeError(str(d["error"].get("message") or d["error"]))
    return d


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _fill_from(meta: TrackMeta, tr: dict, al: dict, log_fn) -> None:
    album_artist = (al.get("artist") or {}).get("name") or ""
    if not meta.album_exact:
        meta.album = al.get("title") or meta.album
        meta.album_artist = album_artist or meta.album_artist
        meta.track_no = tr.get("track_position") or 0
        meta.disc_no = tr.get("disk_number") or 0
        meta.track_total = al.get("nb_tracks") or 0
    meta.isrc = meta.isrc or tr.get("isrc") or ""
    meta.date = meta.date or tr.get("release_date") or al.get("release_date") or ""
    genres = [g["name"] for g in (al.get("genres") or {}).get("data") or []]
    meta.genre = meta.genre or (genres[0] if genres else "")
    if not meta.cover_url:
        meta.cover_url = al.get("cover_xl") or al.get("cover_big") or ""
    log_fn(f"Deezer: {meta.album} #{meta.track_no} · ISRC {meta.isrc or '-'} · {meta.genre or '-'}")


def enrich(meta: TrackMeta, album_hint: str = "", log_fn=lambda s: None) -> None:
    """Best effort - never raises."""
    try:
        _enrich(meta, album_hint, log_fn)
    except Exception as e:  # noqa: BLE001
        log_fn(f"Deezer-Infos nicht verfügbar: {e}")


def _enrich(meta: TrackMeta, album_hint: str, log_fn) -> None:
    if meta.album_exact and meta.isrc and meta.genre:
        return
    if meta.isrc:
        try:
            tr = _get(f"track/isrc:{urllib.parse.quote(meta.isrc)}")
            if tr.get("id"):
                _fill_from(meta, tr, _get(f"album/{tr['album']['id']}"), log_fn)
                return
        except Exception:  # noqa: BLE001
            pass

    want_t, want_a = core_title(meta.title), norm(meta.main_artist)
    q = f'artist:"{meta.main_artist}" track:"{core_title(meta.title) or meta.title}"'
    res = _get("search?limit=15&q=" + urllib.parse.quote(q)).get("data") or []
    if not res:
        res = _get("search?limit=15&q=" + urllib.parse.quote(f"{meta.main_artist} {meta.title}")).get("data") or []
    hint = norm(album_hint or meta.album)

    scored = []
    for r in res:
        t = _sim(want_t, core_title(r.get("title") or ""))
        a = _sim(want_a, norm((r.get("artist") or {}).get("name") or ""))
        if t < 0.75 or a < 0.7:
            continue
        if meta.duration and r.get("duration") and abs(meta.duration - r["duration"]) > 8:
            continue
        album_title = (r.get("album") or {}).get("title") or ""
        s = t + a
        if hint:
            s += 1.5 * _sim(hint, norm(album_title))
        if _COMPILATION.search(album_title):
            s -= 0.8
        if meta.duration and r.get("duration"):
            s -= abs(meta.duration - r["duration"]) * 0.02
        scored.append((s, r))
    scored.sort(key=lambda x: x[0], reverse=True)

    top = [r for _, r in scored[:3]]
    for i, r in enumerate(top):
        al = _get(f"album/{r['album']['id']}")
        artist = ((al.get("artist") or {}).get("name") or "").lower()
        if (al.get("record_type") == "compile" or artist in _VARIOUS) and i < len(top) - 1:
            continue  # try the next one, compilations are a last resort
        _fill_from(meta, _get(f"track/{r['id']}"), al, log_fn)
        return
    if album_hint and not meta.album:
        meta.album = album_hint
        meta.album_artist = meta.album_artist or meta.main_artist
        log_fn(f"Album (von YouTube Music): {album_hint}")
