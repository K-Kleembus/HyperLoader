"""Subtitle files: read SRT/VTT, clean them up and write SRT, VTT or plain text.

Subtitles from video sites are often messy: duplicated cues, zero-width spaces, styling tags and
"rolling" auto captions where every cue repeats the line of the previous one. ``convert_file``
turns such a file into a clean file in the requested format.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path

FORMATS = ("srt", "vtt", "txt")

_TIME_RE = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")
_TAG_RE = re.compile(r"<[^>]*>|\{\\[^}]*\}")       # <b>, <c.color>, <00:00:01.000>, {\an8}
_INVISIBLE_RE = re.compile("[​‌‍⁠﻿]")


@dataclass
class Cue:
    start: int                      # milliseconds
    end: int
    lines: list[str] = field(default_factory=list)


def _ms(h: str | None, m: str, s: str, frac: str) -> int:
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac.ljust(3, "0")[:3])


def clean_line(text: str) -> str:
    text = _TAG_RE.sub("", text)
    text = html.unescape(_INVISIBLE_RE.sub("", text)).replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


def parse(text: str) -> list[Cue]:
    """Reads SRT or WebVTT (cue numbers, headers, NOTE/STYLE blocks and cue settings are ignored)."""
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip("\n").split("\n")
        for i, line in enumerate(lines):
            m = _TIME_RE.search(line)
            if m:
                g = m.groups()
                body = [clean_line(x) for x in lines[i + 1:]]
                cues.append(Cue(_ms(*g[:4]), _ms(*g[4:]), [x for x in body if x]))
                break
    return cues


def tidy(cues: list[Cue]) -> list[Cue]:
    """Removes empty and duplicated cues and the repeated lines of rolling auto captions."""
    out: list[Cue] = []
    for c in sorted(cues, key=lambda c: (c.start, c.end)):
        lines = list(c.lines)
        prev = out[-1] if out else None
        if prev and c.start <= prev.end + 50:
            # rolling captions: the cue starts with the line(s) the previous cue ended with
            for k in range(min(len(prev.lines), len(lines)), 0, -1):
                if prev.lines[-k:] == lines[:k]:
                    lines = lines[k:]
                    break
        if not lines:
            if prev and c.end > prev.end and c.start <= prev.end + 50:
                prev.end = c.end
            continue
        if prev and lines == prev.lines and c.start <= prev.end + 50:
            prev.end = max(prev.end, c.end)
            continue
        out.append(Cue(c.start, max(c.end, c.start + 1), lines))
    for a, b in zip(out, out[1:]):  # leftover overlaps would show two cues at once
        if a.end > b.start:
            a.end = max(a.start + 1, b.start)
    return out


def _stamp(ms: int, sep: str) -> str:
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def to_srt(cues: list[Cue]) -> str:
    return "".join(f"{i}\n{_stamp(c.start, ',')} --> {_stamp(c.end, ',')}\n" + "\n".join(c.lines) + "\n\n"
                   for i, c in enumerate(cues, 1))


def to_vtt(cues: list[Cue]) -> str:
    return "WEBVTT\n\n" + "".join(f"{_stamp(c.start, '.')} --> {_stamp(c.end, '.')}\n" + "\n".join(c.lines) + "\n\n"
                                  for c in cues)


def to_text(cues: list[Cue]) -> str:
    """Flowing text: cues joined into sentences, a new paragraph after a pause or a long block."""
    paragraphs: list[str] = []
    cur: list[str] = []
    size, last_end, last_text = 0, None, ""
    for c in cues:
        text = " ".join(c.lines)
        if text == last_text:
            continue
        pause = last_end is not None and c.start - last_end >= 2000
        long_done = size >= 400 and re.search(r"[.!?…\"'»”)\]]$", cur[-1] if cur else "")
        if cur and (pause or long_done or size >= 1200):
            paragraphs.append(" ".join(cur))
            cur, size = [], 0
        cur.append(text)
        size += len(text) + 1
        last_end, last_text = c.end, text
    if cur:
        paragraphs.append(" ".join(cur))
    return "\n\n".join(paragraphs) + "\n"


def convert_file(src: Path, fmt: str, dst: Path | None = None) -> Path:
    """Cleans ``src`` (SRT or VTT) and writes it as ``fmt`` (to ``dst``, default: ``src`` with the new suffix).
    Returns the new path; the source is removed when the result has another name."""
    cues = tidy(parse(src.read_text(encoding="utf-8-sig", errors="replace")))
    text = {"srt": to_srt, "vtt": to_vtt, "txt": to_text}[fmt](cues)
    dst = dst or src.with_suffix("." + fmt)
    dst.write_text(text, encoding="utf-8", newline="\n")
    if dst != src:
        src.unlink(missing_ok=True)
    return dst
