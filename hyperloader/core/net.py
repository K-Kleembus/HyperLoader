"""Tiny HTTP helpers (stdlib only) for update checks and downloads."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from ..version import APP_NAME, VERSION

UA = f"{APP_NAME}/{VERSION}"


def _headers(token: str | None, accept: str) -> dict[str, str]:
    h = {"User-Agent": UA, "Accept": accept}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def http_json(url: str, timeout: float = 15, token: str | None = None) -> dict:
    req = urllib.request.Request(url, headers=_headers(token, "application/vnd.github+json"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def http_text(url: str, timeout: float = 30) -> str:
    req = urllib.request.Request(url, headers=_headers(None, "text/html"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def github_latest(repo: str, token: str | None = None) -> dict:
    """Latest release of a GitHub repo. A token is needed for private repos."""
    try:
        return http_json(f"https://api.github.com/repos/{repo}/releases/latest", token=token)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RuntimeError("No access to the update channel (private or no release yet)") from None
        raise


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """GitHub redirects asset downloads to a pre-signed storage URL, which rejects a second auth header."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.remove_header("Authorization")
        return new


def download(url: str, dest: Path, progress: Callable[[float | None, str], None] | None = None,
             cancelled: Callable[[], bool] | None = None, token: str | None = None,
             accept: str = "application/octet-stream") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=_headers(token, accept))
    tmp = dest.with_suffix(dest.suffix + ".part")
    opener = urllib.request.build_opener(_DropAuthOnRedirect())
    with opener.open(req, timeout=30) as r, open(tmp, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        done, shown = 0, 0.0
        while True:
            if cancelled and cancelled():
                raise RuntimeError("Canceled")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            now = time.monotonic()
            if progress and (now - shown >= 0.2 or done == total):  # 5 per second, not one per 64 KB
                shown = now
                pct = done * 100 / total if total else None
                progress(pct, f"{done / 1e6:.1f} / {total / 1e6:.1f} MB" if total else f"{done / 1e6:.1f} MB")
    if total and done != total:  # connection dropped mid-way: a cut-off file must never count as downloaded
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Download incomplete ({done / 1e6:.1f} of {total / 1e6:.1f} MB). Try again.")
    tmp.replace(dest)
    return dest


def version_tuple(v: str | None) -> tuple[int, ...]:
    if not v:
        return ()
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


def is_newer(latest: str | None, current: str | None) -> bool:
    lt, ct = version_tuple(latest), version_tuple(current)
    if not (lt and ct):
        return False
    n = max(len(lt), len(ct))  # "1.10" and "1.10.0" are the same version
    return tuple(lt) + (0,) * (n - len(lt)) > tuple(ct) + (0,) * (n - len(ct))
