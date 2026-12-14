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
