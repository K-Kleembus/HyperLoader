"""Finding links in text – one rule for every way in (link field, Ctrl+V, drag & drop, home page, browser)."""
from __future__ import annotations

import re

# a link ends at white space, quotes, angle brackets and full-width punctuation (Chinese/Japanese text: "。，、")
_END = "\\s<>\"'\u3000-\u303f\uff01-\uff0f\uff1a-\uff1f"
LINK_RE = re.compile(rf"https?://[^{_END}]+", re.I)
# a link typed without "https://" ("youtu.be/…", "www.tiktok.com/@…") still counts
BARE_LINK_RE = re.compile(rf"(?<![\w/@.])((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{{2,}}/[^{_END}]+)", re.I)
# the app's own "Copy Spotify URI" gives spotify:track:<id>: the same as its open.spotify.com link
SPOTIFY_URI_RE = re.compile(r"spotify:(track|album|playlist|artist):([A-Za-z0-9]{22})\b")
# "https://a,https://b": two links glued together by a comma
_GLUED = re.compile(r",(?=https?://)", re.I)


def _trim(u: str) -> str:
    """Trailing punctuation off - but a ")" only when it has no "(" in the link ("…/Foo_(bar)" stays whole)."""
    while u:
        last = u[-1]
        if last in ".,;:!?]}>'\"":
            u = u[:-1]
        elif last == ")" and u.count("(") < u.count(")"):
            u = u[:-1]
        else:
            break
    return u


def find_links(text: str) -> list[str]:
    """Every link in the text, in order, without duplicates (trailing punctuation dropped)."""
    text = text or ""
    found = [m.group(0) for m in LINK_RE.finditer(text)]
    rest = LINK_RE.sub(" ", text)
    found += ["https://" + m.group(1) for m in BARE_LINK_RE.finditer(rest)]
    found += [f"https://open.spotify.com/{m.group(1)}/{m.group(2)}" for m in SPOTIFY_URI_RE.finditer(rest)]
    out = [_trim(part) for u in found for part in _GLUED.split(u)]
    return list(dict.fromkeys(u for u in out if u))
