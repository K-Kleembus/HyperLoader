"""What a yt-dlp download can be set to (DownloadOptions), the choices offered, and small helpers around them."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QLocale

from ..core import errors
from .ytdlp_info import base_lang


VIDEO_QUALITIES = [("Best quality", 0), ("2160p (4K)", 2160), ("1440p", 1440), ("1080p", 1080),
                   ("720p", 720), ("480p", 480), ("360p", 360)]


AUDIO_FORMATS = [("MP3", "mp3"), ("M4A (AAC)", "m4a"), ("Opus", "opus"), ("FLAC (lossless)", "flac"),
                 ("WAV (lossless)", "wav")]


AUDIO_QUALITIES = [("Best (VBR)", "0"), ("320 kbit/s", "320K"), ("192 kbit/s", "192K"), ("128 kbit/s", "128K")]




FRIENDLY_ERRORS = [
    (r"Sign in to confirm (your age|you.re not a bot)|age-restricted|inappropriate for some users",
     "Sign-in required (age restriction/bot check). Sign in or set up cookies under Settings › Download › {site}."),
    (r"Account authentication is required|only works when logged.in|empty media response|login required"
     r"|requires? (?:a )?(?:login|sign.?in)|Use --cookies",
     "{site} only shows this when you're signed in. Set up cookies under Settings › Download › {site} › Cookies."),
    (r"Private video", "The video is private."),
    (r"Video unavailable|This video is not available|removed by the uploader", "The video is not available anymore."),
    (r"not available in your country|geo.?restrict", "The video is blocked in your country."),
    (r"members-only|Join this channel", "Channel members only."),
    (r"Unsupported URL", "This link is not supported."),
    (r"is not a valid URL", "Invalid link."),
    (r"HTTP Error 403|Requested format is not available|nsig extraction failed|Signature extraction failed",
     "{site} changed something. Update yt-dlp (Settings › Updates) and try again."),
    (r"ffmpeg not found|ffprobe and ffmpeg not found", "FFmpeg was not found (Settings › Updates)."),
    (r"Live event will begin|is upcoming", "The live stream hasn't started yet."),
]


def split_args(text: str) -> list[str]:
    r""""Extra yt-dlp arguments" as typed in Windows style: quotes group words and are then removed
    (``--user-agent "Mozilla 5.0"``, ``-o "C:\My Videos\%(title)s.%(ext)s"``), backslashes stay as they are."""
    out, cur, quote, has = [], [], "", False
    for ch in text or "":
        if quote:
            if ch == quote:
                quote = ""
            else:
                cur.append(ch)
        elif ch in "\"'":
            quote, has = ch, True
        elif ch.isspace():
            if cur or has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(ch)
    if cur or has:
        out.append("".join(cur))
    return out


def needs_sign_in(raw: str) -> bool:
    """Is this yt-dlp error one that cookies (signing in) can fix? The first two FRIENDLY_ERRORS."""
    return any(re.search(pattern, raw, re.I) for pattern, _msg in FRIENDLY_ERRORS[:2])


def friendly_error(raw: str, site: str = "YouTube") -> str:
    for pattern, msg in FRIENDLY_ERRORS:
        if re.search(pattern, raw, re.I):
            return msg.replace("{site}", site)
    general = errors.match(raw)  # disk full, file in use, no permission, network …
    if general:
        return general
    raw = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?(\S+:\s*)?", "", raw).strip()
    return raw[:220] or "Unknown error (see log)"


def parse_time(text: str) -> str | None:
    """'1:23' / '01:02:03' / '83' -> normalized 'H:MM:SS' string, '' for empty, None for invalid."""
    text = text.strip()
    if not text:
        return ""
    if not re.fullmatch(r"\d+(:\d{1,2}){0,2}(\.\d+)?", text):
        return None
    return text


# SponsorBlock: what happens to sponsors, self-promotion and "subscribe" reminders
SPONSORBLOCK = [("Off", ""), ("Mark as chapters", "mark"), ("Cut out", "remove")]
SPONSORBLOCK_VALUES = {v for _, v in SPONSORBLOCK}
SPONSOR_CATEGORIES = "sponsor,selfpromo,interaction"

SUBTITLE_FORMATS = [("SRT file", "srt"), ("VTT file", "vtt"), ("Plain text", "txt")]


SUB_PART = ".hl-part"  # marks yt-dlp's raw subtitle file until it is cleaned and converted


THUMB_EXTS = (".webp", ".jpg", ".jpeg", ".png")


# "Title.f137.mp4", "Title.fhls-1080p.mp4": one stream, before video and audio are merged
UNMERGED_RE = re.compile(r"\.f(?:\d+|hls|dash|http)[\w-]*\.\w+$")


# offered as subtitle languages while no video is analyzed (e.g. for several links at once)
COMMON_LANGS = ["en", "de", "fr", "es", "it", "pt", "nl", "pl", "tr", "ru", "uk", "ja", "ko", "zh", "ar", "hi"]


def system_lang() -> str:
    return base_lang(QLocale.system().name()) or "en"


@dataclass
class DownloadOptions:
    mode: str = "video"            # video | audio | subtitles | thumbnail (the picture only, as a .jpg)
    video_quality: int = 0
    compat: bool = True            # H.264/AAC MP4 that plays everywhere
    audio_format: str = "mp3"
    audio_quality: str = "0"
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    embed_chapters: bool = True
    embed_subs: bool = False
    playlist: bool = False
    sponsorblock: str = ""         # SponsorBlock: "" off | "mark" (as chapters) | "remove" (cut out)
    clip_start: str = ""
    clip_end: str = ""
    audio_lang: str = ""           # audio track language ("" = the original)
    audio_name: str = ""
    sub_format: str = "srt"        # srt | vtt | txt
    sub_lang: str = ""             # yt-dlp subtitle key ("de", "en-orig") or a preferred language
    sub_kind: str = ""             # manual | auto | translated; "" = real subtitles, else auto captions
    sub_name: str = ""
    sync_id: str = ""              # a synced link: yt-dlp keeps an archive, only new items are downloaded
    normalize: bool = False        # audio: even out the volume afterwards (core/loudness.py)
    split_chapters: bool = False   # one file per chapter (in a folder named after the video)
    save_thumbnail: bool = False   # the thumbnail as a .jpg next to the file
    latest: int = 0                # playlists/channels: only the first N in the list (channels: the newest), 0 = all
    live_from_start: bool = True   # a running live stream: from its beginning, not from now (--live-from-start)
    live_wait: bool = True         # a scheduled stream: wait until it starts (--wait-for-video)

    def __post_init__(self) -> None:
        # up to 1.10 a checkbox ("Remove sponsor segments"): saved options and synced links keep their choice
        if isinstance(self.sponsorblock, bool) or self.sponsorblock not in SPONSORBLOCK_VALUES:
            self.sponsorblock = "remove" if self.sponsorblock is True else ""

    def summary(self) -> str:
        if self.mode == "thumbnail":
            return "Thumbnail · JPG" + (" · Playlist" if self.playlist else "")
        if self.mode == "subtitles":
            fmt = {v: t for t, v in SUBTITLE_FORMATS}.get(self.sub_format, self.sub_format)
            s = "Subtitles · " + fmt.replace(" file", "")
            if self.sub_name:
                s += f" · {self.sub_name}"
            return s + (" · Playlist" if self.playlist else "")
        if self.mode == "audio":
            s = dict(AUDIO_FORMATS).get(self.audio_format, self.audio_format).split(" ")[0]
            q = dict((v, k) for k, v in AUDIO_QUALITIES).get(self.audio_quality, "")
            if self.audio_format in ("mp3", "m4a", "opus") and self.audio_quality != "0":
                s += f" {q.split(' ')[0]}k"
        else:
            s = "MP4 " + (f"{self.video_quality}p" if self.video_quality else "best quality")
        if self.audio_lang:
            s += f" · {self.audio_name or self.audio_lang} audio"
        if self.clip_start or self.clip_end:
            s += f" · clip {self.clip_start or '0'}–{self.clip_end or 'end'}"
        elif self.split_chapters:
            s += " · by chapters"
        if self.normalize and self.mode == "audio":
            s += " · normalized"
        if self.playlist:
            s += " · Playlist"
        if self.latest and self.playlist:
            s += f" · only {self.latest}"
        return s


_PATH_TYPES = ("home", "temp", "chapter", "subtitle", "thumbnail", "description", "infojson", "link",
               "pl_thumbnail", "pl_description", "pl_infojson", "pl_video", "annotation")


def output_roots(args: list[str], root: Path) -> list[Path]:
    """Folders the user's own settings send files to besides ``root``: an absolute "File name" template, or
    -P / -o in "Extra yt-dlp arguments". Files there are the download's own, so they count as ours."""
    found: list[Path] = []
    for flag, value in zip(args, args[1:]):
        if flag not in ("-P", "--paths", "-o", "--output"):
            continue
        m = re.match(r"^([a-z_]+):(?![\\/])", value)
        if m and m.group(1) in _PATH_TYPES:
            value = value[m.end():]
        if flag in ("-o", "--output"):
            value = os.path.dirname(value.split("%(", 1)[0])
        if not value:
            continue
        p = Path(value)
        p = Path(os.path.normpath(p if p.is_absolute() else root / p))
        if p == Path(p.anchor):  # "D:\Vids-%(uploader)s\…": a whole drive would count as the download's own
            continue
        found.append(p)
    return found


def _plain(o: DownloadOptions) -> DownloadOptions:
    """Without the bookkeeping that doesn't change what gets downloaded (display names, sync id)."""
    return replace(o, sync_id="", sub_name="", audio_name="")


def download_variant(o: DownloadOptions) -> str:
    """What exactly was downloaded: the same link as audio, a clip or other subtitles is something new."""
    v = o.mode + (f"-{o.sub_lang}" if o.mode == "subtitles" else "")
    if o.mode == "audio":  # an MP3 and a FLAC of the same video are two different files
        v += f"-{o.audio_format}-{o.audio_quality}"
    elif o.mode == "video" and o.video_quality:
        v += f"-{o.video_quality}p"
    if o.mode in ("video", "audio") and o.audio_lang:  # another audio track is another file
        v += f"-lang {o.audio_lang}"
    if o.clip_start or o.clip_end:
        v += f"-clip {o.clip_start}-{o.clip_end}"
    return v


def dir_key(mode: str) -> str:
    return {"audio": "audio_dir", "subtitles": "subs_dir"}.get(mode, "video_dir")


# ---------------------------------------------------------------- "File name" preview (offline, a fixed example video)
EXAMPLE_VIDEO = {
    "title": "Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film", "fulltitle": "Big Buck Bunny",
    "id": "aqz-KE-bpKQ", "uploader": "Blender", "channel": "Blender", "uploader_id": "@BlenderOfficial",
    "creator": "Blender", "artist": "Blender", "track": "Big Buck Bunny", "album": "Open Movies",
    "upload_date": "20140110", "release_date": "20140110", "timestamp": 1389312000, "duration": 635,
    "duration_string": "10:35", "view_count": 18000000, "like_count": 120000, "resolution": "3840x2160",
    "width": 3840, "height": 2160, "fps": 60, "vcodec": "avc1", "acodec": "mp4a", "format_id": "137+140",
    "playlist_title": "Open Movies", "playlist": "Open Movies", "playlist_index": 1, "playlist_count": 12,
    "playlist_id": "PLa1F2ddGya_-UvuAqHAksYnB0qL9yWDO6", "n_entries": 12, "channel_id": "UCSMOQeBJ2RAnuFungnQOxLg",
    "extractor": "youtube", "extractor_key": "Youtube", "webpage_url_domain": "youtube.com", "description": "",
}
_FIELD_RE = re.compile(r"%\((?P<key>[^)]*)\)(?P<fmt>[-#0+ ]*\d*(?:\.\d+)?)(?P<conv>[diouxXeEfFgGcrsaBjlqDSU])")
NA = "NA"  # what yt-dlp writes for a field the video doesn't have


def _field_value(key: str, ext: str):
    """``title``, ``a,b`` (the first that exists), ``upload_date>%Y-%m-%d`` (a date), ``x|default``."""
    default = None
    if "|" in key:
        key, default = key.split("|", 1)
    date_fmt = ""
    if ">" in key:
        key, date_fmt = key.split(">", 1)
    values = {**EXAMPLE_VIDEO, "ext": ext}
    value = next((values[k.strip()] for k in key.split(",") if values.get(k.strip()) not in (None, "")), None)
    if value is not None and date_fmt:
        from datetime import datetime, timezone
        try:
            d = (datetime.fromtimestamp(value, timezone.utc) if isinstance(value, (int, float))
                 else datetime.strptime(str(value), "%Y%m%d"))
            value = d.strftime(date_fmt)
        except (ValueError, OSError):
            value = None
    return value if value is not None else default


def preview_filename(template: str, ext: str = "mp4") -> str:
    """What yt-dlp would name the example video with this "File name" template – offline, the common fields only
    (unknown ones become "NA", as yt-dlp writes them). Folders in the template are shown with a backslash."""
    def one(m: re.Match) -> str:
        value = _field_value(m.group("key"), ext)
        if value is None:
            return NA
        fmt, conv = m.group("fmt"), m.group("conv")
        if conv == "B":  # at most N bytes (UTF-8)
            n = re.search(r"\.(\d+)", fmt)
            text = str(value)
            return text.encode("utf-8")[:int(n.group(1))].decode("utf-8", "ignore") if n else text
        if conv in "diouxX" and not isinstance(value, (int, float)):
            return str(value)
        try:
            return ("%" + fmt + conv) % (value if conv not in "sraj" else str(value))
        except (TypeError, ValueError):
            return str(value)
    name = _FIELD_RE.sub(one, template or "").replace("%%", "%")
    return name.replace("/", "\\")
