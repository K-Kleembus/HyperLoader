"""Reads the audio languages and subtitles of a link (``yt-dlp -J``) before it is downloaded.

``probe()`` is blocking (run it in a thread), ``parse_info()`` is pure and turns yt-dlp's JSON into
the few things the download page shows: audio tracks and subtitle languages.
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


@dataclass
class MediaInfo:
    title: str = ""
    language: str = ""                              # language of the video, if known
    audio: list[AudioTrack] = field(default_factory=list)
    subtitles: list[SubtitleTrack] = field(default_factory=list)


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
            return MediaInfo(title=d.get("title") or "")
        d = entries[0]
    info = MediaInfo(title=d.get("title") or "", language=d.get("language") or "")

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
