"""Apple Music tab: songs, albums and playlists from Apple Music links (pipeline: ``music_base.py``)."""
from __future__ import annotations

from ..core.theme import ACCENT_APPLE_MUSIC
from ..music import apple_music
from ..music.model import Collection
from .music_base import MusicLinkModule


class AppleMusicModule(MusicLinkModule):
    id = "applemusic"
    title = "Apple Music"
    service = "Apple Music"
    icon = "applemusic"
    accent = ACCENT_APPLE_MUSIC
    description = "Download songs, albums and playlists from Apple Music links."
    url_re = apple_music.URL_RE

    def read_link(self, link: str) -> Collection:
        return apple_music.read(link)
