"""Spotify tab: songs, albums and playlists from Spotify links (pipeline: ``music_base.py``)."""
from __future__ import annotations

from ..core.settings import Field
from ..core.theme import ACCENT_GREEN
from ..music import spotify
from ..music.model import Collection, TrackMeta
from .music_base import MusicLinkModule


class SpotifyModule(MusicLinkModule):
    id = "spotify"
    title = "Spotify"
    service = "Spotify"
    icon = "spotify"
    accent = ACCENT_GREEN
    description = "Download songs, albums and playlists from Spotify links."
    url_re = spotify.URL_RE

    def read_link(self, link: str) -> Collection:
        return spotify.read(link, self.s("client_id") or "", self.s("client_secret") or "")

    def refine(self, meta: TrackMeta) -> None:
        if not meta.source_id or (meta.album_exact and meta.date):
            return
        d = spotify.track_details(meta.source_id)
        if not meta.album_exact:  # exact artist list and cover of this very song
            meta.artists = d.artists or meta.artists
            meta.cover_url = meta.cover_url or d.cover_url
        meta.date = meta.date or d.date

    def access_fields(self) -> list[Field]:
        return [
            Field("spotify.client_id", "Client ID", "text", "", section="Spotify access (optional)",
                  help="Only needed for playlists with more than 100 songs. Get one for free by creating an app on developer.spotify.com."),
            Field("spotify.client_secret", "Client secret", "secret", "", section="Spotify access (optional)"),
        ]

    def truncated_notice(self, col: Collection) -> tuple[str, str]:
        return ("Only the first 100 songs were added",
                "Longer playlists need your own Spotify access (client ID and secret). Add it under Settings › Download › Spotify.")
