"""Reads song lists from Apple Music links.

No login needed: the public web page of an album, playlist, song or artist carries the
song list (titles, separate artist names, durations) as embedded JSON, and Apple's
public iTunes lookup API adds album, track/disc number, release date, genre and the
cover for every song.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request

from .model import UA, Collection, TrackMeta

log = logging.getLogger("hyperloader.apple_music")

LINK_RE = re.compile(
    r"(?:music|itunes)\.apple\.com/(?:([a-z]{2})/)?(album|song|playlist|artist)/(?:[^/?#\s]+/)?(pl\.[\w-]+|\d+)"
    r"(?:\?(?:[^\s#]*&)?i=(\d+))?", re.I)
# with or without a country, also from the embed player (embed.music.apple.com)
URL_RE = re.compile(r"https?://(?:geo\.|embed\.)?(?:music|itunes)\.apple\.com/(?:[a-z]{2}/)?"
                    r"(?:album|song|playlist|artist)/\S+", re.I)
COVER_SIZE = 1200


class AppleMusicError(RuntimeError):
    pass


def _get(url: str, timeout: float = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def parse_link(text: str) -> tuple[str, str, str] | None:
    """'https://music.apple.com/de/album/x/123?i=456' -> ('song', '456', 'de')."""
    m = LINK_RE.search(text)
    if not m:
        return None
    cc, kind, aid, song = (m.group(1) or "us").lower(), m.group(2).lower(), m.group(3), m.group(4)
    if kind == "album" and song:
        return "song", song, cc
    return kind, aid, cc


# ====================================================================== web page
def _page(kind: str, aid: str, cc: str) -> list[dict]:
    """Sections of the public page (the data the web player starts with)."""
    try:
        html = _get(f"https://music.apple.com/{cc}/{kind}/{aid}")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404, 410):
            raise AppleMusicError("Nothing found at this link.") from None
        raise AppleMusicError(f"Apple Music isn't responding (HTTP {e.code})") from None
    except (urllib.error.URLError, OSError) as e:
        raise AppleMusicError(f"Can't reach Apple Music: {getattr(e, 'reason', e)}") from None
    m = re.search(r'<script type="application/json" id="serialized-server-data">(.*?)</script>', html, re.S)
    try:
        return json.loads(m.group(1))["data"][0]["data"]["sections"]  # type: ignore[union-attr]
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        raise AppleMusicError("Apple Music page has an unexpected format (Apple may have changed something).") from None


def _section(sections: list[dict], kind: str, id_part: str = "") -> dict | None:
    return next((s for s in sections if s.get("itemKind") == kind and id_part in (s.get("id") or "")), None)


def _cover(art: dict | None) -> str:
    url = ((art or {}).get("dictionary") or {}).get("url") or ""
    return (url.replace("{w}", str(COVER_SIZE)).replace("{h}", str(COVER_SIZE))
            .replace("{c}", "bb").replace("{f}", "jpg"))


def _links(links) -> list[str]:
    return [t for t in (str((x or {}).get("title") or "").strip() for x in links or []) if t]


def _song_id(item: dict) -> str:
    cd = item.get("contentDescriptor") or {}
    return str(((cd.get("identifiers") or {}).get("storeAdamID")) or "") if cd.get("kind") == "song" else ""


def _split(name: str, known: set[str]) -> list[str]:
    """'A, B & C' -> ['A', 'B', 'C'], unless the full name is a known artist ('Simon & Garfunkel')."""
    name = name.strip()
    if not name or name in known:
        return [name] if name else []
    parts = [p.strip() for p in re.split(r",\s+|\s+&\s+", name)]
    return parts if all(parts) else [name]


# ====================================================================== iTunes lookup API
def _lookup(ids: list[str], cc: str, entity: str = "") -> list[dict]:
    out: list[dict] = []
    for i in range(0, len(ids), 100):
        url = f"https://itunes.apple.com/lookup?id={','.join(ids[i:i + 100])}&country={cc}&lang=en_us&limit=200"
        if entity:
            url += f"&entity={entity}"
        try:
            out += json.loads(_get(url)).get("results") or []
        except (urllib.error.URLError, OSError, ValueError) as e:
            log.warning("iTunes lookup failed: %s", e)  # the page data is enough to go on
    return out


def _song_url(cc: str, sid: str) -> str:
    return f"https://music.apple.com/{cc}/song/{sid}"


_VARIOUS = re.compile(r"^(various artists|verschiedene interpret|varios artistas|artistes divers|artisti vari)", re.I)


def _from_lookup(r: dict, cc: str, artists: list[str]) -> TrackMeta:
    art = r.get("artworkUrl100") or ""
    if _VARIOUS.match(r.get("collectionArtistName") or ""):  # localized in some countries
        r = {**r, "collectionArtistName": "Various Artists"}
    return TrackMeta(
        title=r.get("trackName") or "", artists=artists or [r.get("artistName") or ""],
        duration=(r.get("trackTimeMillis") or 0) / 1000, album=r.get("collectionName") or "",
        album_artist=r.get("collectionArtistName") or r.get("artistName") or "", track_no=r.get("trackNumber") or 0,
        track_total=r.get("trackCount") or 0, disc_no=r.get("discNumber") or 0,
        date=(r.get("releaseDate") or "")[:10], genre=r.get("primaryGenreName") or "",
        cover_url=art.replace("100x100bb", f"{COVER_SIZE}x{COVER_SIZE}bb"),
        explicit=r.get("trackExplicitness") == "explicit", source_id=str(r.get("trackId") or ""),
        source_url=_song_url(cc, str(r.get("trackId") or "")), album_exact=bool(r.get("collectionName")))


def _tracks(items: list[dict], cc: str, known: set[str], album_info: dict | None = None,
            artist_links: bool = True) -> list[TrackMeta]:
    """Page track items -> TrackMeta, completed with the lookup API.

    ``artist_links``: the items' subtitle links are the artists (not on artist pages: there they
    show "album · year")."""
    rows = [(it, _song_id(it)) for it in items]
    rows = [(it, sid) for it, sid in rows if sid]
    found = {str(r.get("trackId")): r for r in _lookup([sid for _, sid in rows], cc)
             if r.get("wrapperType") == "track"}
    tracks = []
    for it, sid in rows:
        names = _links(it.get("subtitleLinks")) if artist_links else []
        if album_info is not None and not names:  # album page: artist only as one string
            names = _split(it.get("artistName") or album_info.get("artist") or "", known)
        r = found.get(sid)
        if r:
            t = _from_lookup(r, cc, names or _split(r.get("artistName") or "", known))
            if album_info and album_info.get("artist") and not r.get("collectionArtistName"):
                t.album_artist = album_info["artist"]
        else:  # not in the lookup (rare): what the page shows
            album = (_links(it.get("tertiaryLinks")) or [""])[0]
            t = TrackMeta(title=it.get("title") or "", artists=names, duration=(it.get("duration") or 0) / 1000,
                          album=album_info.get("name", "") if album_info else album,
                          album_artist=(album_info or {}).get("artist", ""),
                          track_no=it.get("trackNumber") or 0, disc_no=it.get("discNumber") or 0,
                          cover_url=_cover(it.get("artwork")) or (album_info or {}).get("cover", ""),
                          explicit=bool(it.get("showExplicitBadge")), source_id=sid,
                          source_url=_song_url(cc, sid), album_exact=album_info is not None)
            if album_info:
                t.track_total = len(rows)
        tracks.append(t)
    return tracks


# ====================================================================== link types
def _album(aid: str, cc: str) -> Collection:
    secs = _page("album", aid, cc)
    head = ((_section(secs, "containerDetailHeaderLockup") or {}).get("items") or [{}])[0]
    artists = _links(head.get("subtitleLinks"))
    info = {"name": head.get("title") or "Album", "artist": ", ".join(artists), "cover": _cover(head.get("artwork"))}
    items = (_section(secs, "trackLockup", "track-list") or {}).get("items") or []
    tracks = _tracks(items, cc, set(artists), info)
    return Collection("album", info["name"], info["artist"], f"https://music.apple.com/{cc}/album/{aid}",
                      info["cover"], tracks, total=head.get("trackCount") or len(tracks))


def _playlist(pid: str, cc: str) -> Collection:
    secs = _page("playlist", pid, cc)
    head = ((_section(secs, "containerDetailHeaderLockup") or {}).get("items") or [{}])[0]
    items = (_section(secs, "trackLockup", "track-list") or {}).get("items") or []
    tracks = _tracks(items, cc, set())
    total = head.get("trackCount") or len(tracks)
    col = Collection("playlist", head.get("title") or "Playlist", ", ".join(_links(head.get("subtitleLinks"))),
                     f"https://music.apple.com/{cc}/playlist/{pid}", _cover(head.get("artwork")), tracks, total=total)
    col.truncated = len(items) < total
    return col


def _song(sid: str, cc: str) -> Collection:
    found = [r for r in _lookup([sid], cc) if r.get("wrapperType") == "track"]
    names: list[str] = []
    try:  # the song page names every artist separately
        head = ((_section(_page("song", sid, cc), "songDetailHeader") or {}).get("items") or [{}])[0]
        names = _links(head.get("artistLinks"))
    except AppleMusicError as e:
        if not found:
            raise
        log.info("song page unavailable: %s", e)
    if not found:
        raise AppleMusicError("This song isn't available in this country's Apple Music.")
    t = _from_lookup(found[0], cc, names or _split(found[0].get("artistName") or "", set()))
    return Collection("track", t.display, url=t.source_url, cover_url=t.cover_url, tracks=[t], total=1)


def _artist(aid: str, cc: str) -> Collection:
    secs = _page("artist", aid, cc)
    head = ((_section(secs, "artistDetailHeader") or {}).get("items") or [{}])[0]
    name = head.get("title") or "Artist"
    items = (_section(secs, "trackLockup", "TopSongs") or {}).get("items") or []
    tracks = _tracks(items, cc, {name}, artist_links=False)
    return Collection("artist", f"{name} – top songs", name, f"https://music.apple.com/{cc}/artist/{aid}",
                      _cover(head.get("artwork")), tracks, total=len(tracks))


def read(link: str) -> Collection:
    """Apple Music link -> Collection."""
    parsed = parse_link(link)
    if not parsed:
        raise AppleMusicError("That's not an Apple Music link to a song, album, playlist or artist.")
    kind, aid, cc = parsed
    return {"album": _album, "playlist": _playlist, "song": _song, "artist": _artist}[kind](aid, cc)
