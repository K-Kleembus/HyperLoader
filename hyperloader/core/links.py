"""Finding links in text – one rule for every way in (link field, Ctrl+V, drag & drop, home page, browser)."""
from __future__ import annotations

import re

LINK_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
# a link typed without "https://" ("youtu.be/…", "www.tiktok.com/@…") still counts
BARE_LINK_RE = re.compile(r"(?<![\w/@.])((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S+)", re.I)


def find_links(text: str) -> list[str]:
    """Every link in the text, in order, without duplicates (trailing punctuation dropped)."""
    text = text or ""
    found = [m.group(0) for m in LINK_RE.finditer(text)]
    rest = LINK_RE.sub(" ", text)
    found += ["https://" + m.group(1) for m in BARE_LINK_RE.finditer(rest)]
    return list(dict.fromkeys(u.rstrip(".,;:!?)]}>'\"") for u in found))
