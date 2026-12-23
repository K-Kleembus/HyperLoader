"""Sign in to YouTube in a small Edge (WebView2) window and save the session as cookies.txt for yt-dlp.

usage: pythonw youtube_signin.py <cookies.txt> [--probe]

Runs as its own process (WebView2 brings its own message loop) and imports nothing from the app.
The window is a private session, like the incognito window yt-dlp recommends: nothing else ever uses
these cookies, so the browser never rotates them away, and only yt-dlp keeps them fresh from then on.
As soon as YouTube shows you as signed in, the cookies are written and the window closes.

Exit codes: 0 saved · 1 window closed before signing in · 2 error (message on stderr).
--probe: no sign-in, just open YouTube, save what it set and close (tests the window works).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

SIGNIN_URL = ("https://accounts.google.com/ServiceLogin?service=youtube&passive=true&hl=en"
              "&continue=https%3A%2F%2Fwww.youtube.com%2Fsignin%3Faction_handle_signin%3Dtrue"
              "%26app%3Ddesktop%26hl%3Den%26next%3Dhttps%253A%252F%252Fwww.youtube.com%252F")
PROBE_URL = "https://www.youtube.com/"
QUIET_URL = "https://www.youtube.com/robots.txt"  # runs no scripts: nothing rotates the cookies any more
SIGNED_IN = {"LOGIN_INFO"}                         # set by YouTube once the account is linked
SESSION = {"SAPISID", "__Secure-3PAPISID"}         # what yt-dlp signs its requests with


def cookie_rows(cookies) -> list[dict]:
    """pywebview's cookies (one SimpleCookie each) as plain rows."""
    rows = []
    for c in cookies:
        for name, m in c.items():
            try:
                exp = int(parsedate_to_datetime(m["expires"]).timestamp()) if m["expires"] else 0
            except (TypeError, ValueError, OverflowError):
                exp = 0
            # the cookie store hands out no expired cookies: a date in the past marks a session cookie (0)
            rows.append({"name": name, "value": m.value, "domain": m["domain"] or ".youtube.com",
                         "path": m["path"] or "/", "secure": bool(m["secure"]),
                         "expires": exp if exp > time.time() else 0})
    return rows


def write_netscape(rows: list[dict], out: Path) -> None:
    lines = ["# Netscape HTTP Cookie File", "# Saved by HyperLoader (Sign in to YouTube). Don't share this file.", ""]
    for r in rows:
        d = r["domain"]
        lines.append("\t".join([d, "TRUE" if d.startswith(".") else "FALSE", r["path"],
                                "TRUE" if r["secure"] else "FALSE", str(r["expires"]), r["name"], r["value"]]))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    owner_only(tmp)
    tmp.replace(out)


def owner_only(path: Path) -> None:
    """Only the signed-in Windows user may read the file: a portable folder often sits on a shared or USB
    drive, and these cookies are a logged-in Google session. Best effort - the file works either way."""
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return
    user = os.environ.get("USERNAME")
    if not user:
        return
    try:
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"], capture_output=True,
                       timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    probe = "--probe" in sys.argv
    try:
        import webview
    except Exception as e:  # noqa: BLE001
        print(f"The sign-in window is missing ({e}).", file=sys.stderr)
        return 2

    state = {"code": 1, "closed": False}
    window = webview.create_window("Sign in to YouTube – HyperLoader", PROBE_URL if probe else SIGNIN_URL,
                                   width=520, height=760, min_size=(420, 560), background_color="#121218")
    window.events.closed += lambda: state.update(closed=True)

    def on_youtube() -> bool:
        h = (urlparse(window.get_current_url() or "").hostname or "").lower()
        return h == "youtube.com" or h.endswith(".youtube.com")  # not "notyoutube.com"

    def watch() -> None:
        try:
            if probe:
                time.sleep(4)
            while not state["closed"]:
                if on_youtube():
                    rows = cookie_rows(window.get_cookies())
                    names = {r["name"] for r in rows}
                    if probe or (SIGNED_IN <= names and names & SESSION):
                        if not probe:  # a page that runs no scripts (yt-dlp's advice), then read once more
                            window.load_url(QUIET_URL)
                            time.sleep(2)
                            rows = cookie_rows(window.get_cookies()) or rows
                        write_netscape(rows, out)
                        state["code"] = 0
                        window.destroy()
                        return
                time.sleep(1)
        except Exception as e:  # noqa: BLE001 - window closed while reading, or WebView2 failed
            if not state["closed"]:
                print(f"Sign-in failed: {e}", file=sys.stderr)
                state["code"] = 2
                try:
                    window.destroy()
                except Exception:  # noqa: BLE001
                    pass

    storage = tempfile.mkdtemp(prefix="hl-signin-")
    try:
        # private_mode: a fresh session, deleted when the window closes
        webview.start(watch, gui="edgechromium", private_mode=True, storage_path=storage)
    except Exception as e:  # noqa: BLE001 - mostly: no WebView2 runtime
        print(f"Couldn't open the sign-in window ({e}). It needs the Microsoft Edge WebView2 Runtime.",
              file=sys.stderr)
        return 2
    finally:  # nothing of the Google session may stay in %TEMP%
        shutil.rmtree(storage, ignore_errors=True)
    return state["code"]


if __name__ == "__main__":
    sys.exit(main())
