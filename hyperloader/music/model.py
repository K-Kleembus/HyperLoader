from __future__ import annotations

import re
from dataclasses import dataclass, field

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0"


@dataclass
class TrackMeta:
    title: str
    artists: list[str]
    duration: float = 0.0          # seconds (0 = unknown)
    album: str = ""
    album_artist: str = ""
    track_no: int = 0
    track_total: int = 0
    disc_no: int = 0
    date: str = ""                 # YYYY or YYYY-MM-DD
    isrc: str = ""
    genre: str = ""
    cover_url: str = ""
    explicit: bool = False
    source_id: str = ""            # e.g. spotify track id
    source_url: str = ""
    album_exact: bool = False      # album/track number come from the streaming service itself
    artists_exact: bool = True     # False: split from one "A, B" text ("Tyler, The Creator" would be two)

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)

    @property
    def main_artist(self) -> str:
        return self.artists[0] if self.artists else ""

    @property
    def display(self) -> str:
        return f"{self.artist} – {self.title}" if self.artists else self.title

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "TrackMeta":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Collection:
    kind: str                      # track | album | playlist | artist
    name: str
    owner: str = ""
    url: str = ""
    cover_url: str = ""
    tracks: list[TrackMeta] = field(default_factory=list)
    truncated: bool = False        # the source returned only part of the list
    total: int = 0                 # real number of tracks if known
    notice: str = ""               # something the user should know (e.g. "Your Spotify access failed: …")

    @property
    def kind_label(self) -> str:
        return {"track": "Song", "album": "Album", "playlist": "Playlist", "artist": "Artist"}.get(self.kind, "")


_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(text: str, limit: int = 120) -> str:
    """A string that is valid as a Windows file/folder name."""
    text = _BAD.sub("", text.replace("/", "-").replace(":", " -")).strip().rstrip(".")
    text = re.sub(r"\s+", " ", text)
    if text.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        text = "_" + text
    return text[:limit].rstrip(" .") or "Untitled"
