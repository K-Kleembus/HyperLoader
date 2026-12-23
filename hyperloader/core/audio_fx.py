"""Key and tempo changes (FFmpeg's Rubber Band filter) and BPM/key tags – used by Instrumentler.

Rubber Band changes the pitch without changing the speed and the other way round, in good quality. Vocals keep
their formants (``formant=preserved``) so a transposed voice still sounds like the same person.
Blocking – call it from a worker thread.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Callable

from .loudness import copy_tags

NOTES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"]
_ASCII = {"♯": "#", "♭": "b"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CODEC_RE = re.compile(r"Stream #0:\d+[^:]*: Audio: (\w+)")
_ENCODERS = {".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"], ".flac": ["-c:a", "flac"]}


# ---------------------------------------------------------------- names
def transpose_key(key: str, semitones: int) -> str:
    """"A minor" + 2 -> "B minor"."""
    root, _, mode = key.partition(" ")
    if root not in NOTES or not semitones:
        return key
    return f"{NOTES[(NOTES.index(root) + semitones) % 12]} {mode}".strip()


def id3_key(key: str) -> str:
    """"B♭ minor" -> "Bbm" (the short form TKEY / INITIALKEY use)."""
    root, _, mode = key.partition(" ")
    root = "".join(_ASCII.get(c, c) for c in root)
    return root + ("m" if mode == "minor" else "")


def free_path(p: Path) -> Path:
    """``p`` if it doesn't exist yet, else "name (2).ext" …: an earlier result is never replaced."""
    n, out = 2, p
    while out.exists():
        out = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return out


def change_suffix(semitones: int, tempo_pct: int) -> str:
    parts = ([f"{semitones:+d} st"] if semitones else []) + ([f"{tempo_pct}%"] if tempo_pct != 100 else [])
    return f" [{' · '.join(parts)}]" if parts else ""


# ---------------------------------------------------------------- processing
def change(ffmpeg: Path, src: Path, semitones: int, tempo_pct: int, log: Callable[[str], None] = lambda s: None) -> Path:
    """Writes "<name> [+2 st · 90%].<ext>" next to ``src`` and deletes ``src``. Returns the new file."""
    if not semitones and tempo_pct == 100:
        return src
    dst = free_path(src.with_name(src.stem + change_suffix(semitones, tempo_pct) + src.suffix))
    tmp = src.with_name(f"{src.stem}.hl-part{src.suffix}")
    vocals = "(Vocals)" in src.name
    filt = (f"rubberband=pitch={2 ** (semitones / 12):.6f}:tempo={tempo_pct / 100:.4f}:pitchq=quality"
            f":channels=together" + (":formant=preserved" if vocals else ""))
    args = [str(ffmpeg), "-hide_banner", "-nostdin", "-y", "-i", str(src), "-map", "0:a:0", "-map_metadata", "0",
            "-af", filt, *_encoder(ffmpeg, src), str(tmp)]
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=_NO_WINDOW)
        if r.returncode != 0 or not tmp.is_file():
            lines = r.stderr.strip().splitlines()
            raise RuntimeError("FFmpeg couldn't change key/tempo" + (f": {lines[-1]}" if lines else ""))
        try:
            copy_tags(src, tmp)
        except Exception:  # noqa: BLE001 - separated stems rarely have tags anyway
            pass
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    if dst != src:
        src.unlink(missing_ok=True)
    log(f"Key/tempo: {src.name} -> {dst.name}")
    return dst


def _encoder(ffmpeg: Path, src: Path) -> list[str]:
    ext = src.suffix.lower()
    if ext in _ENCODERS:
        return _ENCODERS[ext]
    # WAV: keep the sample format of the separated file (16/24-bit or float)
    r = subprocess.run([str(ffmpeg), "-hide_banner", "-nostdin", "-i", str(src)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    m = _CODEC_RE.search(r.stderr)
    codec = m.group(1) if m and m.group(1).startswith("pcm_") else "pcm_s16le"
    return ["-c:a", codec]


# ---------------------------------------------------------------- tags
def write_bpm_key(path: Path, bpm: float, key: str) -> None:
    """BPM + key tags that DJ software and music players read (MP3, WAV, FLAC)."""
    ext = path.suffix.lower()
    tempo, k = str(round(bpm)) if bpm else "", id3_key(key) if key else ""
    if ext in (".mp3", ".wav"):
        from mutagen.id3 import ID3, ID3NoHeaderError, TBPM, TKEY
        if ext == ".wav":
            from mutagen.wave import WAVE
            f = WAVE(path)
            if f.tags is None:
                f.add_tags()
            tags = f.tags
        else:
            try:
                tags = ID3(path)
            except ID3NoHeaderError:
                tags = ID3()
        if tempo:
            tags.add(TBPM(encoding=3, text=tempo))
        if k:
            tags.add(TKEY(encoding=3, text=k))
        if ext == ".wav":
            f.save()
        else:
            tags.update_to_v23()  # Windows can't read ID3v2.4 (no cover in Explorer)
            tags.save(path, v2_version=3)
    elif ext == ".flac":
        from mutagen.flac import FLAC
        f = FLAC(path)
        if tempo:
            f["BPM"] = tempo
        if k:
            f["INITIALKEY"] = k
        f.save()
