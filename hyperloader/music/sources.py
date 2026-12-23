"""Finds a song on DRM-free sources and picks the best match / quality.

Sources (all downloaded through yt-dlp afterwards):
  * YouTube Music songs   official audio, Opus ~130 kbit/s (256 kbit/s with Premium cookies)
  * YouTube videos        fallback when the song isn't on YouTube Music
  * SoundCloud            indie/remixes; major-label tracks there are DRM protected (skipped)

Every candidate gets a match score (title, artist, duration, unwanted versions like
live/remix/sped up) and a quality estimate. Among the good matches the best quality wins.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
import unicodedata
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from ..core.paths import CACHE_DIR, CREATE_NO_WINDOW
from ..core.process import UTF8_ENV
from .model import UA, TrackMeta

log = logging.getLogger("hyperloader.music")

GOOD_MATCH = 0.72


@dataclass
class Candidate:
    source: str                 # ytmusic | youtube | soundcloud | custom
    url: str
    title: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    duration: float = 0.0
    quality: int = 0            # rough "effective kbit/s" for ranking
    quality_label: str = ""
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)

    @property
    def format_selector(self) -> str:
        if self.source in ("ytmusic", "youtube"):
            # 774 = Opus 256k, 141 = AAC 256k (both Premium only), 251 = Opus ~130k, 140 = AAC ~130k
            return "774/141/251/140/bestaudio/best"
        return "bestaudio/best"

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Candidate":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


SOURCE_LABELS = {"ytmusic": "YouTube Music", "youtube": "YouTube", "soundcloud": "SoundCloud", "custom": "Custom link"}


# ====================================================================== text matching
VERSION_WORDS = ["live", "acoustic", "remix", "cover", "karaoke", "instrumental", "sped up", "speed up",
                 "slowed", "reverb", "nightcore", "8d", "mashup", "bass boosted", "tribute", "demo",
                 "piano version", "orchestral", "rework", "bootleg", "chopped", "screwed", "acapella",
                 "a cappella", "extended", "loop", "1 hour", "10 hours", "reaction", "tutorial", "parody",
                 "unplugged", "concert", "en directo", "en vivo", "ao vivo", "mix", "classic version",
                 "re recorded", "rerecorded", "remake", "new version", "taylor s version", "slowed down",
                 "daycore", "phonk", "clean version", "radio version"]
_NOISE = re.compile(
    r"[\(\[][^\)\]]*\b(feat|ft|with|prod|remaster(ed)?|radio edit|explicit|clean|official|video|audio|"
    r"lyrics?|visuali[sz]er|hd|hq|4k|mv|m/v|color coded)\b[^\)\]]*[\)\]]", re.I)
_SUFFIX = re.compile(r"\s+-\s+(\d{4}\s+)?(remaster(ed)?|radio edit|single version|mono|stereo)\b.*$", re.I)
_STOP = {"the", "and", "for", "from", "with", "you", "version", "original", "der", "die", "das", "und", "von"}
_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("&", " and ").replace("$", "s")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def core_title(t: str) -> str:
    t = _NOISE.sub(" ", t or "")
    t = _SUFFIX.sub("", t)
    t = _FEAT.sub("", t)
    return norm(t)


def _sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    if ta and ta <= tb and len(tb) - len(ta) <= 1:
        return 0.95
    return SequenceMatcher(None, a, b).ratio()


def score_candidate(meta: TrackMeta, c: Candidate) -> float:
    reasons = []
    want = core_title(meta.title)
    titles = [c.title]
    if " - " in c.title:  # "Artist - Title (Official Video)"
        titles.append(c.title.split(" - ", 1)[1])
    t_score = max(_sim(want, core_title(t)) for t in titles)
    # words of the wanted title that the candidate lacks ("Benny Benassi Remix" vs "Joe Maz Remix")
    have = set(norm(c.title).split())
    missing = [w for w in want.split() if len(w) >= 3 and w not in have and w not in _STOP]
    title_penalty = min(0.36, 0.12 * len(missing))

    cand_artists = [norm(re.sub(r"\s*-\s*topic$", "", a, flags=re.I)) for a in c.artists if a]
    hay = " ".join(cand_artists) + " " + norm(c.title)
    wanted = [norm(a) for a in meta.artists if a]
    if not wanted:
        a_score = 0.6
    elif wanted[0] and re.search(rf"\b{re.escape(wanted[0])}\b", hay):
        a_score = 1.0
    elif any(w and re.search(rf"\b{re.escape(w)}\b", hay) for w in wanted[1:]):
        a_score = 0.8
    else:
        a_score = max((SequenceMatcher(None, wanted[0], ca).ratio() for ca in cand_artists), default=0.0) * 0.8

    if meta.duration and c.duration:
        d = abs(meta.duration - c.duration)
        d_score = 1.0 if d <= 2 else 0.9 if d <= 5 else 0.7 if d <= 10 else 0.35 if d <= 20 else 0.0
        if d > 2:
            reasons.append(f"length differs by {d:.0f} s")
    else:
        d_score = 0.6

    penalty = title_penalty
    if missing:
        reasons.append("missing in title: " + " ".join(missing))
    full_want = norm(meta.title)
    full_cand = norm(c.title + " " + c.album).replace("original mix", "")
    for w in VERSION_WORDS:
        if re.search(rf"\b{w}\b", full_cand) and not re.search(rf"\b{w}\b", full_want):
            penalty += 0.3
            reasons.append(f"“{w}” version")
    bonus = 0.03 if c.source == "ytmusic" else -0.03 if c.source == "youtube" else 0.0
    if meta.duration and c.duration:
        d = abs(meta.duration - c.duration)
        penalty += 0.5 if d > 30 else 0.2 if d > 15 else 0.0
    if t_score < 0.6:
        reasons.append("title doesn't match")
    if a_score < 0.6:
        reasons.append("artist doesn't match")
    c.reasons = reasons
    score = 0.45 * t_score + 0.30 * a_score + 0.25 * d_score - penalty + bonus
    if a_score < 0.6:   # wrong artist is never a good match, however well the title fits
        score = min(score, 0.6)
    if t_score < 0.6:
        score = min(score, 0.5)
    c.score = max(0.0, min(1.0, score))
    return c.score


# ====================================================================== YouTube Music (public web search)
_YTM_PARAMS = {"songs": "EgWKAQIIAWoMEA4QChADEAQQCRAF", "videos": "EgWKAQIQAWoMEA4QChADEAQQCRAF"}


def _dur(text: str) -> float:
    if not re.fullmatch(r"\d+(:\d\d)+", text or ""):
        return 0.0
    return float(sum(int(v) * 60 ** i for i, v in enumerate(reversed(text.split(":")))))


def search_ytmusic(query: str, kind: str = "songs", limit: int = 8, premium: bool = False) -> list[Candidate]:
    body = {"context": {"client": {"clientName": "WEB_REMIX", "hl": "en",
                                   "clientVersion": "1." + time.strftime("%Y%m%d", time.gmtime()) + ".01.00"}},
            "query": query, "params": _YTM_PARAMS[kind]}
    req = urllib.request.Request(
        "https://music.youtube.com/youtubei/v1/search?alt=json", data=json.dumps(body).encode(),
        headers={"User-Agent": UA, "Content-Type": "application/json", "Origin": "https://music.youtube.com",
                 "Referer": "https://music.youtube.com/"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))

    items: list[dict] = []

    def walk(o) -> None:
        if isinstance(o, dict):
            if "musicResponsiveListItemRenderer" in o:
                items.append(o["musicResponsiveListItemRenderer"])
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)

    out = []
    for it in items:
        cols = it.get("flexColumns") or []

        def runs(i: int, cols=cols) -> list[dict]:
            try:
                return cols[i]["musicResponsiveListItemFlexColumnRenderer"]["text"]["runs"]
            except (KeyError, IndexError, TypeError):
                return []
        vid = (it.get("playlistItemData") or {}).get("videoId")
        if not vid:
            continue
        title = "".join(r.get("text", "") for r in runs(0))
        artists, album, dur = [], "", 0.0
        meta_runs = runs(1)
        for r in meta_runs:
            page = (r.get("navigationEndpoint", {}).get("browseEndpoint", {})
                    .get("browseEndpointContextSupportedConfigs", {})
                    .get("browseEndpointContextMusicConfig", {}).get("pageType", ""))
            if page.endswith(("ARTIST", "USER_CHANNEL")):
                artists.append(r["text"])
            elif page.endswith("ALBUM"):
                album = r["text"]
            elif _dur(r.get("text", "")):
                dur = _dur(r["text"])
        if not artists and kind == "videos" and meta_runs:  # plain channel name without link
            artists = [meta_runs[0].get("text", "")]
        src = "ytmusic" if kind == "songs" else "youtube"
        url = f"https://music.youtube.com/watch?v={vid}" if src == "ytmusic" else f"https://www.youtube.com/watch?v={vid}"
        out.append(Candidate(src, url, title, artists, album, dur,
                             quality=300 if premium else 170,
                             quality_label="Opus/AAC up to 256 kbit/s" if premium else "Opus ~130 kbit/s"))
        if len(out) >= limit:
            break
    return out


# ====================================================================== SoundCloud (via yt-dlp)
def _ytdlp_json(exe: Path, args: list[str], timeout: float = 60) -> dict | None:
    try:
        r = subprocess.run([str(exe), "--ignore-config", "--no-warnings", "--cache-dir", str(CACHE_DIR / "yt-dlp"),
                            "-J", *args], capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                           env={**os.environ, **UTF8_ENV})
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = (r.stdout or b"").decode("utf-8", "replace").strip()
    try:
        return json.loads(out) if out else None
    except ValueError:
        return None


def search_soundcloud(exe: Path, query: str, limit: int = 6) -> list[Candidate]:
    d = _ytdlp_json(exe, ["--flat-playlist", f"scsearch{limit}:{query}"])
    out = []
    for e in (d or {}).get("entries") or []:
        if not e or not e.get("url"):
            continue
        out.append(Candidate("soundcloud", e["url"], e.get("title") or "", [e.get("uploader") or ""], "",
                             float(e.get("duration") or 0), quality=150, quality_label="AAC/MP3 ~128–160 kbit/s"))
    return out


LOSSLESS = {"wav", "flac", "aiff", "aif", "alac"}


def probe_soundcloud(exe: Path, c: Candidate) -> bool:
    """Look at the real formats. Returns False if the track can't be downloaded (DRM / private)."""
    d = _ytdlp_json(exe, [c.url], timeout=60)
    if not d or not d.get("formats"):
        c.reasons.append("its formats couldn't be read: DRM, private or no connection")
        return False
    best = 0
    for f in d["formats"]:
        ext = (f.get("ext") or "").lower()
        if f.get("format_id") == "download" and ext in LOSSLESS:
            c.quality, c.quality_label = 1400, f"Original file ({ext.upper()}, lossless)"
            return True
        best = max(best, int(f.get("abr") or 0))
        if f.get("format_id") == "download" and ext == "mp3":
            best = max(best, 320)
    if best:
        c.quality, c.quality_label = best, f"~{best} kbit/s"
    if d.get("webpage_url"):
        c.url = d["webpage_url"]
    return True


# ====================================================================== orchestration
@dataclass
class SearchSettings:
    youtube_music: bool = True
    youtube_videos: bool = True
    soundcloud: str = "fallback"     # off | fallback | always
    premium: bool = False


def clean_title(t: str) -> str:
    """Title without (feat. X), '- 2009 Remaster' ... - for search queries."""
    t = _FEAT.sub("", _SUFFIX.sub("", _NOISE.sub(" ", t or "")))
    return re.sub(r"\s+", " ", t).strip() or (t or "")


def _queries(meta: TrackMeta) -> list[str]:
    title = clean_title(meta.title)
    qs = [f"{meta.main_artist} {title}".strip()]
    if len(meta.artists) > 1 or title != meta.title:
        qs.append(f"{title} {' '.join(meta.artists)}".strip())
    return qs


def find(meta: TrackMeta, ytdlp: Path | None, cfg: SearchSettings, log_fn=lambda s: None,
         cancelled=lambda: False, exhaustive: bool = False, skip: set[str] | None = None) -> list[Candidate]:
    """All candidates, best first. The first one is the pick (if its score is >= GOOD_MATCH).

    exhaustive: also ask the fallback sources although a good match exists (used when the
    good matches couldn't be downloaded). skip: URLs to leave out (already failed).
    """
    queries = _queries(meta)
    q = queries[0]
    cands: list[Candidate] = []
    seen: set[str] = set(skip or ())
    errs: list[Exception] = []  # network errors only (offline); a search that ran but failed otherwise isn't one
    answered = False

    def add(found: list[Candidate], label: str) -> None:
        found = [c for c in found if c.url not in seen]
        seen.update(c.url for c in found)
        for c in found:
            score_candidate(meta, c)
        found.sort(key=lambda c: c.score, reverse=True)
        log_fn(f"{label}: {len(found)} results" + "".join(
            f"\n    {c.score:.2f}  {c.title} | {', '.join(c.artists)} | {c.duration:.0f}s | {c.url}" for c in found[:4]))
        cands.extend(found)

    def has_good() -> bool:
        return not exhaustive and any(c.score >= GOOD_MATCH for c in cands)

    if cfg.youtube_music and not exhaustive:
        for i, qq in enumerate(queries):
            if i and (has_good() or cancelled()):
                break
            try:
                add(search_ytmusic(qq, "songs", premium=cfg.premium), f"YouTube Music “{qq}”")
                answered = True
            except Exception as e:  # noqa: BLE001
                if _offline(e):
                    errs.append(e)
                log_fn(f"YouTube Music search failed: {e}")
    if cfg.youtube_videos and not has_good() and not cancelled():
        try:
            add(search_ytmusic(q, "videos", premium=cfg.premium), "YouTube (Videos)")
            answered = True
        except Exception as e:  # noqa: BLE001
            if _offline(e):
                errs.append(e)
            log_fn(f"YouTube search failed: {e}")
    if ytdlp and not cancelled() and (cfg.soundcloud == "always" or (cfg.soundcloud == "fallback" and not has_good())):
        sc = search_soundcloud(ytdlp, q)
        add(sc, "SoundCloud")
        # only the real formats tell if a SoundCloud upload beats YouTube (e.g. lossless original)
        for c in [c for c in sc if c.score >= GOOD_MATCH][:2]:
            if cancelled():
                break
            if not probe_soundcloud(ytdlp, c):
                c.score = 0.0
                log_fn(f"SoundCloud: “{c.title}” can't be downloaded ({c.reasons[-1]})")
            else:
                log_fn(f"SoundCloud formats: {c.title} -> {c.quality_label}")
    if not cands and errs and not answered:  # nobody could be asked (offline): say that, not "no match"
        raise errs[-1]
    return rank(cands)


def _offline(e: BaseException) -> bool:
    import urllib.error
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError))


def rank(cands: list[Candidate]) -> list[Candidate]:
    """Best first: among good matches (close to the best score) the highest quality wins."""
    if not cands:
        return []
    cands = sorted(cands, key=lambda c: c.score, reverse=True)
    top = cands[0].score
    if top < GOOD_MATCH:
        return cands
    close = [c for c in cands if c.score >= max(GOOD_MATCH, top - 0.1)]
    best = max(close, key=lambda c: (c.quality, c.score))
    return [best] + [c for c in cands if c is not best]
