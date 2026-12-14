"""User-facing texts: never a raw Python error (DEVELOPMENT.md: errors go through core/errors.friendly)."""
import re
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "hyperloader"
# fail(...), notify.emit(...), setText(...) or self.error = ... with an exception put in as it is
RAW = re.compile(r"""(?:\.fail\(|notify\.emit\(|\.setText\(|\bself\.error = )[^\n]*(?:\{e\}|\{exc\}|\{err\}|str\(e\))""")


def test_no_raw_exception_text_for_the_user():
    hits = []
    for f in PKG.rglob("*.py"):
        if "ytdlp_plugins" in f.parts or "workers" in f.parts:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if RAW.search(line):
                hits.append(f"{f.relative_to(PKG)}:{n}: {line.strip()}")
    assert not hits, "\n".join(hits)


def test_links_are_found_the_same_way_everywhere(hl):
    from hyperloader.core.links import find_links
    text = "look: youtu.be/dQw4w9WgXcQ, and https://www.tiktok.com/@a/video/1."
    assert find_links(text) == ["https://www.tiktok.com/@a/video/1", "https://youtu.be/dQw4w9WgXcQ"]
    hl.go("home")
    got = hl.ctx.route_text("youtu.be/dQw4w9WgXcQ")  # home link field, Ctrl+V, a dropped text
    assert got, "a link without https:// was not taken"
    view = hl.module("download").view
    assert "youtu.be/dQw4w9WgXcQ" in view.url_edit.text()
    view.url_edit.clear()
