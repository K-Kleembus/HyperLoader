"""Reads the audio languages, subtitles and formats of a link (``yt-dlp -J``) before it is downloaded.

``probe()`` is blocking (run it in a thread), ``parse_info()`` is pure and turns yt-dlp's JSON into
the few things the download page shows: audio tracks, subtitle languages and (``estimate``) the size and
resolution the chosen options will give.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QLocale

from ..core.paths import CACHE_DIR, CREATE_NO_WINDOW


@dataclass(frozen=True)
class AudioTrack:
    code: str          # yt-dlp language code, e.g. "en-US", "de"
    name: str          # "English (US)"
    original: bool


@dataclass(frozen=True)
class SubtitleTrack:
    key: str           # yt-dlp subtitle key, e.g. "de", "en-orig"
    name: str          # "German"
    kind: str          # "manual" | "auto" (auto-generated in the video's language) | "translated"

    @property
    def base(self) -> str:
        return base_lang(self.key)

    @property
    def label(self) -> str:
        return {"manual": self.name, "auto": f"{self.name} (auto-generated)",
                "translated": f"{self.name} (auto-translated)"}[self.kind]


@dataclass(frozen=True)
class Format:
    """One format the site offers, as far as the size estimate needs it."""
    id: str = ""
    height: int = 0                 # 0 = no video
    fps: float = 0
    vcodec: str = ""                # "" = no video
    acodec: str = ""                # "" = no audio
    size: int = 0                   # bytes, 0 = unknown
    approx: bool = False            # the site only gave an estimate (filesize_approx)
    tbr: float = 0                  # kbit/s
    abr: float = 0
    asr: int = 0
    language: str = ""
    lang_pref: int = 0              # yt-dlp's language_preference (the original track is the highest)


@dataclass
class MediaInfo:
    title: str = ""
    language: str = ""                              # language of the video, if known
    audio: list[AudioTrack] = field(default_factory=list)
    subtitles: list[SubtitleTrack] = field(default_factory=list)
    duration: float = 0                             # seconds, 0 = unknown
    formats: list[Format] = field(default_factory=list)
    is_playlist: bool = False                       # the link is a playlist/channel (only its first video is read)
    live_status: str = ""                           # "is_live", "is_upcoming", "was_live", "not_live" ... ("" = unknown)
    release_ts: float = 0                           # an upcoming stream: when it starts (Unix time), 0 = unknown

    @property
    def live(self) -> bool:
        """A stream that is running or about to start (a recording, not a file of known length)."""
        return self.live_status in ("is_live", "is_upcoming")


def base_lang(code: str) -> str:
    """'en-US' -> 'en', 'en-orig' -> 'en', 'zh-Hans' -> 'zh'."""
    return re.split(r"[-_]", code or "", maxsplit=1)[0].lower()


def language_name(code: str) -> str:
    loc = QLocale(code.replace("_", "-"))
    if loc.language() in (QLocale.C, QLocale.AnyLanguage) or base_lang(code) != base_lang(loc.name()):
        return code
    return QLocale.languageToString(loc.language())


def _audio_name(note: str, code: str) -> str:
    # format_note looks like "English (US) original (default), low" or "German, medium"
    name = (note or "").split(",")[0]
    name = re.sub(r"\s*\b(original|default)\b|\s*\((original|default)\)", "", name, flags=re.I).strip()
    return name or language_name(code)


def parse_info(d: dict) -> MediaInfo:
    if d.get("_type") == "playlist":
        entries = [e for e in d.get("entries") or [] if isinstance(e, dict)]
        if not entries:
            return MediaInfo(title=d.get("title") or "", is_playlist=True)
        d = entries[0]
        info = parse_info(d)
        info.is_playlist = True
        return info
    info = MediaInfo(title=d.get("title") or "", language=d.get("language") or "",
                     duration=_num(d.get("duration")), formats=_formats(d),
                     live_status=str(d.get("live_status") or ("is_live" if d.get("is_live") else "")),
                     release_ts=_num(d.get("release_timestamp")))

    tracks: dict[str, AudioTrack] = {}
    formats = [f for f in d.get("formats") or [] if f.get("acodec") not in (None, "none")]
    audio_only = [f for f in formats if f.get("vcodec") in (None, "none")]
    for f in audio_only or formats:  # muxed formats carry the language too, but their note is the resolution
        code = f.get("language")
        if not code or code in tracks:
            continue
        note = f.get("format_note") or ""
        original = "original" in note.lower() or (f.get("language_preference") or 0) >= 10
        tracks[code] = AudioTrack(code, _audio_name(note, code), original)
    if len(tracks) > 1:
        audio = sorted(tracks.values(), key=lambda t: (not t.original, t.name.lower()))
        if not audio[0].original:  # no track marked: the video's own language counts as original
            lang = base_lang(info.language)
            audio = sorted(audio, key=lambda t: (base_lang(t.code) != lang, t.name.lower()))
            audio[0] = AudioTrack(audio[0].code, audio[0].name, base_lang(audio[0].code) == lang)
        info.audio = audio
    elif tracks:
        info.audio = list(tracks.values())

    def name_of(entries, key):
        for e in entries or []:
            if e.get("name"):
                return re.sub(r"\s*\((Original|auto-generated)\)$", "", e["name"], flags=re.I)
        return language_name(key)

    manual = d.get("subtitles") or {}
    subs = [SubtitleTrack(k, name_of(v, k), "manual") for k, v in manual.items() if k != "live_chat"]
    subs.sort(key=lambda s: s.name.lower())
    auto = d.get("automatic_captions") or {}
    # YouTube: "<lang>-orig" is the speech recognition in the video's language, everything else a translation
    origs = [k for k in auto if k.endswith("-orig")]
    if origs:
        auto_main = origs
    else:
        lang = base_lang(info.language)
        auto_main = [k for k in auto if base_lang(k) == lang][:1] if lang else []
    for k in auto_main:
        subs.append(SubtitleTrack(k, name_of(auto[k], k), "auto"))
    have = {s.base for s in subs}
    translated = [SubtitleTrack(k, name_of(v, k), "translated") for k, v in auto.items()
                  if k not in auto_main and base_lang(k) not in have]
    subs += sorted(translated, key=lambda s: s.name.lower())
    info.subtitles = subs
    return info


def _num(v) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def _codec(v) -> str:
    v = str(v or "")
    return "" if v in ("none", "None") else v


def _formats(d: dict) -> list[Format]:
    out = []
    for f in d.get("formats") or []:
        if not isinstance(f, dict):
            continue
        exact, approx = int(_num(f.get("filesize"))), int(_num(f.get("filesize_approx")))
        vcodec, acodec = _codec(f.get("vcodec")), _codec(f.get("acodec"))
        if not vcodec and not acodec:  # storyboards, images
            continue
        out.append(Format(
            id=str(f.get("format_id") or ""), height=int(_num(f.get("height"))) if vcodec else 0,
            fps=_num(f.get("fps")), vcodec=vcodec, acodec=acodec, size=exact or approx, approx=not exact,
            tbr=_num(f.get("tbr")), abr=_num(f.get("abr")), asr=int(_num(f.get("asr"))),
            language=str(f.get("language") or ""), lang_pref=int(_num(f.get("language_preference")))))
    return out


# ---------------------------------------------------------------- size and resolution before the download
# a rough rank of video codecs as yt-dlp prefers them (av1 > vp9 > h265 > h264 > vp8)
_VCODEC_RANK = (("av01", 5), ("vp09", 4), ("vp9", 4), ("hev", 3), ("hvc", 3), ("h265", 3), ("avc", 2), ("h264", 2),
                ("vp8", 1))
_ACODEC_RANK = (("opus", 3), ("vorbis", 2), ("mp4a", 1), ("aac", 1))
# what an audio conversion writes, in kbit/s ("0" = best VBR: about 245 for MP3)
_TARGET_KBPS = {"0": 245, "320K": 320, "192K": 192, "128K": 128}


def _rank(codec: str, table) -> int:
    c = codec.lower()
    return next((r for name, r in table if c.startswith(name)), 0)


def _is_h264(f: Format) -> bool:
    return f.vcodec.lower().startswith(("avc", "h264"))


def _bytes(f: Format, duration: float) -> tuple[float, bool]:
    """(size, is an estimate); size 0 = unknown."""
    if f.size:
        return float(f.size), f.approx
    if f.tbr and duration:
        return f.tbr * 1000 / 8 * duration, True
    return 0.0, True


def _pick_video(formats: list[Format], quality: int, compat: bool, compat_first: bool) -> Format | None:
    """The video format ``-S res:<q>[,vcodec:h264]`` picks: the highest resolution up to the limit (none that low:
    the lowest there is), then H.264 when "maximum compatibility" is on, then frame rate and codec."""
    videos = [f for f in formats if f.vcodec and f.height]
    if compat and compat_first and any(_is_h264(f) for f in videos):
        videos = [f for f in videos if _is_h264(f)]
    if not videos:
        return None
    if quality:
        under = [f for f in videos if f.height <= quality]
        height = max(f.height for f in under) if under else min(f.height for f in videos)
    else:
        height = max(f.height for f in videos)
    pool = [f for f in videos if f.height == height]
    if compat:
        return max(pool, key=lambda f: (_is_h264(f), f.fps, f.tbr or f.size))
    return max(pool, key=lambda f: (f.fps, _rank(f.vcodec, _VCODEC_RANK), f.tbr or f.size))


def _pick_audio(formats: list[Format], lang: str, prefer_m4a: bool) -> Format | None:
    """The audio track ``ba`` picks: the chosen language (else the original track), then the codec, then bitrate."""
    audios = [f for f in formats if f.acodec and not f.vcodec]
    if lang:
        same = [f for f in audios if f.language == lang] or [f for f in audios
                                                              if base_lang(f.language) == base_lang(lang)]
        audios = same or audios
    if not audios:
        return None
    top = max(f.lang_pref for f in audios)
    audios = [f for f in audios if f.lang_pref == top]
    if prefer_m4a:
        return max(audios, key=lambda f: (_rank(f.acodec, _ACODEC_RANK) == 1, f.abr or f.tbr))
    return max(audios, key=lambda f: (_rank(f.acodec, _ACODEC_RANK), f.abr or f.tbr))


def live_text(info: MediaInfo, now: float | None = None) -> str:
    """"Live stream" / "Live stream, starts today 18:00" / "… starts 24.12. 18:00" for the line under the link."""
    if info.live_status == "is_live":
        return "Live stream · recorded until it ends"
    if not info.release_ts:
        return "Live stream, not started yet"
    import time
    from datetime import datetime
    start = datetime.fromtimestamp(info.release_ts)
    today = datetime.fromtimestamp(time.time() if now is None else now).date()
    when = QLocale.system().toString(start.time(), QLocale.ShortFormat)
    if start.date() != today:
        when = QLocale.system().toString(start.date(), QLocale.ShortFormat) + " " + when
    return f"Live stream, starts {when}"


def human_size(n: float) -> str:
    """Bytes as Explorer shows them: "8.1 MB", "245 MB", "1.2 GB"."""
    mb = n / 1024 ** 2
    if mb >= 1000:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.1f} MB" if mb < 10 else f"{mb:.0f} MB"


def _clip_seconds(start: str, end: str, duration: float) -> float:
    def secs(t: str) -> float | None:
        try:
            parts = [float(p) for p in t.split(":")]
        except ValueError:
            return None
        v = 0.0
        for p in parts:
            v = v * 60 + p
        return v
    a = secs(start) if start else 0.0
    b = secs(end) if end else duration
    if a is None or b is None:
        return duration
    return max(0.0, min(b, duration) - a)


def estimate(info: MediaInfo | None, o, compat_first: bool = False) -> str:
    """What the download will be, from the formats the site listed: "1080p · 245 MB", "1080p · approx. 245 MB" (the
    site gave only an estimate, or a conversion/clip changes it), only "1080p" (the site names no size), "" for
    nothing known. ``o`` is a DownloadOptions (not imported: ytdlp_options imports this file)."""
    if info is not None and info.live and o.mode in ("video", "audio"):  # no size: it is still going on
        return live_text(info)
    if info is None or info.is_playlist or not info.formats or o.mode not in ("video", "audio"):
        return ""
    duration = info.duration
    clipped = bool(o.clip_start or o.clip_end) and duration > 0
    factor = _clip_seconds(o.clip_start, o.clip_end, duration) / duration if clipped else 1.0
    size, approx, res = 0.0, clipped, ""
    if o.mode == "video":
        v = _pick_video(info.formats, o.video_quality, o.compat, compat_first)
        if v is None:  # one muxed format without a known resolution
            return ""
        res = f"{v.height}p"
        size, approx_v = _bytes(v, duration)
        approx = approx or approx_v
        if not v.acodec:
            a = _pick_audio(info.formats, o.audio_lang, o.compat)
            if a is not None:
                a_size, approx_a = _bytes(a, duration)
                size = size + a_size if size and a_size else 0
                approx = approx or approx_a
    else:
        src = _pick_audio(info.formats, o.audio_lang, False)
        if src is None:
            return ""
        fmt, q = o.audio_format, o.audio_quality
        same = (fmt == "opus" and src.acodec.lower().startswith("opus")) or (
            fmt == "m4a" and src.acodec.lower().startswith(("mp4a", "aac")))
        if same and q == "0":  # the track is kept as it is
            size, approx_s = _bytes(src, duration)
            approx = approx or approx_s
        elif fmt == "wav" and duration:
            size, approx = (src.asr or 48000) * 2 * 2 * duration, True  # 16 bit, stereo
        elif fmt in ("mp3", "m4a", "opus") and duration:
            kbps = _TARGET_KBPS.get(q, 0) if fmt == "mp3" or q != "0" else (src.abr or src.tbr or 160)
            size, approx = kbps * 1000 / 8 * duration, True
        else:  # FLAC: how well it packs can't be told in advance
            size = 0
    size *= factor
    text = "approx. " + human_size(size) if size and approx else human_size(size) if size else ""
    return " · ".join(x for x in (res, text) if x)


def pick_subtitle(subs: list[SubtitleTrack], preferred: str, video_lang: str = "") -> SubtitleTrack | None:
    """Best track for a preferred language: real subtitles, then auto-generated, then translated;
    without any in that language the subtitles in the video's own language."""
    for want in (base_lang(preferred), base_lang(video_lang)):
        if not want:
            continue
        for kind in ("manual", "auto", "translated"):
            for s in subs:
                if s.kind == kind and s.base == want:
                    return s
    for kind in ("auto", "manual"):
        for s in subs:
            if s.kind == kind:
                return s
    return subs[0] if subs else None


def probe(ytdlp: Path, url: str, extra_args: list[str], timeout: float = 45) -> MediaInfo:
    """Runs ``yt-dlp -J`` for the link (first video of a playlist). Raises RuntimeError on failure."""
    args = [str(ytdlp), "--ignore-config", "--no-warnings", "--encoding", "utf-8",
            "--cache-dir", str(CACHE_DIR / "yt-dlp"), "-J", "--no-playlist", "--playlist-items", "1",
            *extra_args, "--", url]
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                           env=_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(str(e)) from e
    if r.returncode != 0 or not r.stdout.strip():
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(err[-1] if err else f"yt-dlp exited with {r.returncode}")
    return parse_info(json.loads(r.stdout.decode("utf-8", "replace")))


def _env() -> dict[str, str]:
    import os
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "DENO_DIR": str(CACHE_DIR / "deno")}
