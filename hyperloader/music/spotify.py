"""Reads song lists from Spotify links.

Without any login the public embed page is used (what Spotify shows when a song or
playlist is embedded on a website). It contains title, artists, duration and cover,
but at most 100 songs per playlist. With an own (free) Spotify developer app
(client id + secret in the settings) the official Web API is used instead: no
limit, plus album, track number and ISRC.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .model import UA, Collection, TrackMeta

log = logging.getLogger("hyperloader.spotify")

LINK_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[a-z]{2}(?:-[a-z]{2})?/|embed/)?|spotify:)(track|album|playlist|artist)[/:]([A-Za-z0-9]{22})",
    re.I)
SHORT_RE = re.compile(r"https?://(?:spotify\.link|spotify\.app\.link)/\S+", re.I)
URL_RE = re.compile(r"(?:https?://(?:open\.spotify\.com|spotify\.link|spotify\.app\.link)/\S+|spotify:(?:track|album|playlist|artist):[A-Za-z0-9]{22})", re.I)


class SpotifyError(RuntimeError):
    pass


def _get(url: str, headers: dict | None = None, data: bytes | None = None, timeout: float = 20) -> tuple[str, str]:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Language": "en", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read().decode("utf-8", "replace")


def parse_link(text: str) -> tuple[str, str] | None:
    """'https://open.spotify.com/playlist/<id>?si=..' -> ('playlist', '<id>')."""
    m = LINK_RE.search(text)
    if m:
        return m.group(1).lower(), m.group(2)
    if SHORT_RE.search(text):  # share links redirect to open.spotify.com
        try:
            final, body = _get(SHORT_RE.search(text).group(0), timeout=15)
        except (urllib.error.URLError, OSError) as e:
            raise SpotifyError(f"Kurzlink konnte nicht geöffnet werden: {e}") from None
        m = LINK_RE.search(final) or LINK_RE.search(body)
        if m:
            return m.group(1).lower(), m.group(2)
    return None


# ====================================================================== public embed page
def _embed_entity(kind: str, sid: str) -> dict:
    try:
        _, html = _get(f"https://open.spotify.com/embed/{kind}/{sid}")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            raise SpotifyError("Nicht gefunden – ist die Playlist privat oder der Link falsch?") from None
        raise SpotifyError(f"Spotify antwortet nicht (HTTP {e.code})") from None
    except (urllib.error.URLError, OSError) as e:
        raise SpotifyError(f"Spotify nicht erreichbar: {getattr(e, 'reason', e)}") from None
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise SpotifyError("Spotify-Seite hat ein unerwartetes Format (Spotify hat evtl. etwas geändert).")
    try:
        ent = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, ValueError):
        raise SpotifyError("Nicht gefunden – ist die Playlist privat oder der Link falsch?") from None
    return ent


def _best_image(ent: dict) -> str:
    imgs = (ent.get("visualIdentity") or {}).get("image") or []
    imgs = [i for i in imgs if i.get("url")]
    if imgs:
        return max(imgs, key=lambda i: i.get("maxWidth") or 0)["url"]
    srcs = ((ent.get("coverArt") or {}).get("sources")) or []
    return srcs[0]["url"] if srcs else ""


def _split_artists(subtitle: str) -> list[str]:
    parts = [p.replace("\xa0", " ").strip() for p in (subtitle or "").split(",")]
    return [p for p in parts if p]


def _date(ent: dict) -> str:
    iso = ((ent.get("releaseDate") or {}).get("isoString")) or ""
    return iso[:10]


def track_details(sid: str) -> TrackMeta:
    """Single song from the embed page (exact artist list, cover, release date)."""
    ent = _embed_entity("track", sid)
    return TrackMeta(
        title=ent.get("title") or ent.get("name") or "",
        artists=[a["name"] for a in ent.get("artists") or [] if a.get("name")],
        duration=(ent.get("duration") or 0) / 1000,
        date=_date(ent), cover_url=_best_image(ent), explicit=bool(ent.get("isExplicit")),
        source_id=sid, source_url=f"https://open.spotify.com/track/{sid}")


def _embed_collection(kind: str, sid: str) -> Collection:
    if kind == "track":
        t = track_details(sid)
        return Collection("track", t.display, url=t.source_url, cover_url=t.cover_url, tracks=[t], total=1)
    ent = _embed_entity(kind, sid)
    name = ent.get("title") or ent.get("name") or kind
    cover = _best_image(ent)
    tracks = []
    tl = ent.get("trackList") or []
    for i, it in enumerate(tl, 1):
        uri = it.get("uri") or ""
        if not uri.startswith("spotify:track:"):
            continue  # podcast episodes etc.
        tid = uri.rsplit(":", 1)[-1]
        t = TrackMeta(title=it.get("title") or "", artists=_split_artists(it.get("subtitle")),
                      duration=(it.get("duration") or 0) / 1000, explicit=bool(it.get("isExplicit")),
                      source_id=tid, source_url=f"https://open.spotify.com/track/{tid}")
        if kind == "album":
            t.album, t.album_artist = name, ent.get("subtitle") or ""
            t.track_no, t.track_total, t.album_exact = i, len(tl), True
            t.cover_url = cover
        tracks.append(t)
    owner = ent.get("subtitle") or ""
    col = Collection(kind, name if kind != "artist" else f"{name} – Top-Songs", owner=owner,
                     url=f"https://open.spotify.com/{kind}/{sid}", cover_url=cover, tracks=tracks, total=len(tracks))
    col.truncated = kind in ("playlist", "album") and len(tl) >= 100
    return col


# ====================================================================== official Web API (optional)
class SpotifyApi:
    """Official Web API with the client-credentials flow (own developer app, no user login)."""

    def __init__(self, client_id: str, client_secret: str) -> None:
        self.cid, self.secret = client_id.strip(), client_secret.strip()
        self._token, self._exp = "", 0.0

    def _auth(self) -> str:
        if self._token and time.time() < self._exp - 60:
            return self._token
        basic = base64.b64encode(f"{self.cid}:{self.secret}".encode()).decode()
        try:
            _, body = _get("https://accounts.spotify.com/api/token", {"Authorization": f"Basic {basic}",
                           "Content-Type": "application/x-www-form-urlencoded"}, b"grant_type=client_credentials")
        except urllib.error.HTTPError as e:
            raise SpotifyError("Spotify-Zugang (Client-ID/Secret) wurde abgelehnt – Einstellungen prüfen.") from None
        d = json.loads(body)
        self._token, self._exp = d["access_token"], time.time() + d.get("expires_in", 3600)
        return self._token

    def get(self, path: str) -> dict:
        url = path if path.startswith("http") else "https://api.spotify.com/v1/" + path
        for attempt in range(4):
            try:
                _, body = _get(url, {"Authorization": f"Bearer {self._auth()}"})
                return json.loads(body)
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(min(10, int(e.headers.get("Retry-After") or 2)))
                    continue
                raise SpotifyError(f"Spotify-API: HTTP {e.code}") from None
        raise SpotifyError("Spotify-API: zu viele Anfragen")

    @staticmethod
    def _track(t: dict, album: dict | None = None) -> TrackMeta:
        album = album or t.get("album") or {}
        imgs = sorted(album.get("images") or [], key=lambda i: i.get("width") or 0)
        return TrackMeta(
            title=t.get("name") or "", artists=[a["name"] for a in t.get("artists") or []],
            duration=(t.get("duration_ms") or 0) / 1000, album=album.get("name") or "",
            album_artist=", ".join(a["name"] for a in album.get("artists") or []),
            track_no=t.get("track_number") or 0, track_total=album.get("total_tracks") or 0,
            disc_no=t.get("disc_number") or 0, date=album.get("release_date") or "",
            isrc=(t.get("external_ids") or {}).get("isrc") or "", cover_url=imgs[-1]["url"] if imgs else "",
            explicit=bool(t.get("explicit")), source_id=t.get("id") or "",
            source_url=f"https://open.spotify.com/track/{t.get('id')}", album_exact=True)

    def collection(self, kind: str, sid: str) -> Collection:
        if kind == "track":
            t = self._track(self.get(f"tracks/{sid}"))
            return Collection("track", t.display, url=t.source_url, cover_url=t.cover_url, tracks=[t], total=1)
        if kind == "album":
            a = self.get(f"albums/{sid}")
            tracks, page = [], a.get("tracks") or {}
            while True:
                tracks += [t for t in page.get("items") or [] if t]
                if not page.get("next"):
                    break
                page = self.get(page["next"])
            full = [self._track(t, a) for t in tracks]
            # album track lists lack ISRCs: fetch them in batches of 50
            for i in range(0, len(full), 50):
                ids = ",".join(t.source_id for t in full[i:i + 50])
                for t, d in zip(full[i:i + 50], self.get(f"tracks?ids={ids}").get("tracks") or []):
                    if d:
                        t.isrc = (d.get("external_ids") or {}).get("isrc") or ""
            imgs = sorted(a.get("images") or [], key=lambda i: i.get("width") or 0)
            return Collection("album", a.get("name") or "Album", ", ".join(x["name"] for x in a.get("artists") or []),
                              f"https://open.spotify.com/album/{sid}", imgs[-1]["url"] if imgs else "", full, total=len(full))
        if kind == "playlist":
            p = self.get(f"playlists/{sid}?fields=name,owner(display_name),images,tracks(total)")
            items, url = [], f"playlists/{sid}/tracks?limit=100&additional_types=track"
            while url:
                page = self.get(url)
                items += [it.get("track") for it in page.get("items") or []]
                url = page.get("next")
            full = [self._track(t) for t in items if t and t.get("type", "track") == "track" and t.get("id")]
            imgs = sorted(p.get("images") or [], key=lambda i: i.get("width") or 0)
            return Collection("playlist", p.get("name") or "Playlist", (p.get("owner") or {}).get("display_name") or "",
                              f"https://open.spotify.com/playlist/{sid}", imgs[-1]["url"] if imgs else "", full,
                              total=(p.get("tracks") or {}).get("total") or len(full))
        if kind == "artist":
            a = self.get(f"artists/{sid}")
            top = self.get(f"artists/{sid}/top-tracks?market=DE").get("tracks") or []
            imgs = sorted(a.get("images") or [], key=lambda i: i.get("width") or 0)
            return Collection("artist", f"{a.get('name')} – Top-Songs", a.get("name") or "",
                              f"https://open.spotify.com/artist/{sid}", imgs[-1]["url"] if imgs else "",
                              [self._track(t) for t in top], total=len(top))
        raise SpotifyError(f"Link-Typ '{kind}' wird nicht unterstützt")


def read(link: str, client_id: str = "", client_secret: str = "") -> Collection:
    """Spotify link -> Collection. Uses the official API if credentials are set, else the embed page."""
    parsed = parse_link(link)
    if not parsed:
        raise SpotifyError("Das ist kein Spotify-Link für einen Song, ein Album, eine Playlist oder einen Künstler.")
    kind, sid = parsed
    if client_id and client_secret:
        try:
            return SpotifyApi(client_id, client_secret).collection(kind, sid)
        except SpotifyError as e:
            log.warning("Spotify API failed (%s), falling back to the embed page", e)
    return _embed_collection(kind, sid)
