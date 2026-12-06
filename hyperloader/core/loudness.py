"""Normalize volume: every file ends up about equally loud (-14 LUFS, what the big streaming services use).

Two FFmpeg passes: the first measures the file, the second applies one fixed gain (``linear=true``), so the music
itself is not compressed. Files that are already at the target are left alone (no needless re-encoding).
Tags, cover and chapters are carried over from the original file. Blocking – call it from a worker thread.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Callable

TARGET_I, TARGET_TP, TARGET_LRA = -14.0, -1.5, 11.0
_TARGET = f"I={TARGET_I:g}:TP={TARGET_TP:g}:LRA={TARGET_LRA:g}"
_STREAM_RE = re.compile(r"Stream #0:\d+[^:]*: Audio: (\w+).*?(\d+) Hz(?:.*?(\d+) kb/s)?")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# extension -> (encoder, default quality, lowest/highest bitrate kept from the source)
_ENCODERS = {
    ".mp3": ("libmp3lame", ["-q:a", "0"], 128, 320),
    ".m4a": ("aac", ["-b:a", "256k"], 128, 320),
    ".aac": ("aac", ["-b:a", "256k"], 128, 320),
    ".opus": ("libopus", ["-b:a", "160k"], 96, 256),
    ".ogg": ("libvorbis", ["-q:a", "6"], 128, 320),
    ".flac": ("flac", [], 0, 0),
    ".wav": ("pcm_s16le", [], 0, 0),
}
SUPPORTED = tuple(_ENCODERS)


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW)


def measure(ffmpeg: Path, src: Path) -> tuple[dict, dict]:
    """(loudnorm measurement, source stream info {codec, rate, kbps})."""
    r = _run([str(ffmpeg), "-hide_banner", "-nostdin", "-i", str(src), "-map", "0:a:0",
              "-af", f"loudnorm={_TARGET}:print_format=json", "-f", "null", "-"])
    start = r.stderr.rfind("{")
    end = r.stderr.rfind("}")
    if r.returncode != 0 or start < 0 or end < start:
        lines = r.stderr.strip().splitlines()
        raise RuntimeError("FFmpeg could not measure the file" + (f": {lines[-1]}" if lines else ""))
    stats = json.loads(r.stderr[start:end + 1])
    m = _STREAM_RE.search(r.stderr)
    info = {"codec": m.group(1), "rate": int(m.group(2)), "kbps": int(m.group(3) or 0)} if m else {}
    return stats, info


def needs_change(stats: dict) -> bool:
    try:
        i, tp = float(stats["input_i"]), float(stats["input_tp"])
    except (KeyError, ValueError):
        return False  # silence ("-inf") or nothing measurable
    return abs(i - TARGET_I) > 0.5 or tp > TARGET_TP + 0.5


def encoder_args(ext: str, info: dict) -> list[str]:
    enc, default, low, high = _ENCODERS[ext]
    a = ["-c:a", enc]
    kbps = info.get("kbps") or 0
    if high and kbps:  # keep about the source bitrate instead of a fixed one
        a += ["-b:a", f"{min(high, max(low, kbps))}k"]
    else:
        a += default
    rate = 48000 if ext == ".opus" else (info.get("rate") or 48000)
    return a + ["-ar", str(rate)]


def normalize(ffmpeg: Path, src: Path, log: Callable[[str], None] = lambda s: None) -> bool:
    """Normalizes ``src`` in place. True if the file was changed."""
    ext = src.suffix.lower()
    if ext not in _ENCODERS:
        log(f"Volume: {ext} files are not supported – left as is")
        return False
    stats, info = measure(ffmpeg, src)
    if not needs_change(stats):
        log(f"Volume: already right ({stats.get('input_i')} LUFS) – left as is")
        return False
    filt = (f"loudnorm={_TARGET}:measured_I={stats['input_i']}:measured_TP={stats['input_tp']}"
            f":measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}"
            f":offset={stats['target_offset']}:linear=true")
    tmp = src.with_name(f"{src.stem}.hl-part{src.suffix}")
    try:
        r = _run([str(ffmpeg), "-hide_banner", "-nostdin", "-y", "-i", str(src), "-map", "0:a:0",
                  "-map_metadata", "0", "-map_chapters", "0", "-af", filt, *encoder_args(ext, info), str(tmp)])
        if r.returncode != 0 or not tmp.is_file():
            lines = r.stderr.strip().splitlines()
            raise RuntimeError("FFmpeg could not normalize the file" + (f": {lines[-1]}" if lines else ""))
        try:
            copy_tags(src, tmp)
        except Exception as e:  # noqa: BLE001 - tags are nice to have, the sound is what was asked for
            log(f"Volume: couldn't carry the tags over ({e})")
        os.replace(tmp, src)
    finally:
        tmp.unlink(missing_ok=True)
    log(f"Volume: {stats['input_i']} → {TARGET_I:g} LUFS")
    return True


def copy_tags(src: Path, dst: Path) -> None:
    """All tags incl. cover from ``src`` to ``dst`` (FFmpeg drops covers and some tags on the way)."""
    ext = src.suffix.lower()
    if ext == ".mp3":
        from mutagen.id3 import ID3, ID3NoHeaderError
        try:
            tags = ID3(src)
        except ID3NoHeaderError:
            return
        tags.save(dst, v2_version=3 if tags.version[1] == 3 else 4)
    elif ext in (".m4a", ".aac", ".mp4"):
        from mutagen.mp4 import MP4
        a, b = MP4(src), MP4(dst)
        if a.tags is None:
            return
        if b.tags is None:
            b.add_tags()
        b.tags.clear()
        b.tags.update(a.tags)
        b.save()
    elif ext in (".flac", ".ogg", ".opus"):
        import mutagen
        a, b = mutagen.File(src), mutagen.File(dst)
        if a is None or b is None or a.tags is None:
            return
        if b.tags is None:
            b.add_tags()
        b.tags.clear()
        for k, values in a.tags.as_dict().items():
            b.tags[k] = values
        if ext == ".flac":
            b.clear_pictures()
            for pic in a.pictures:
                b.add_picture(pic)
        b.save()
