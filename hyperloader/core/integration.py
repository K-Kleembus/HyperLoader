"""Windows integration (both opt-in, Settings › General):

- Links from the browser: registers the ``hyperloader:`` link type for the current user (HKCU, no admin rights).
  A bookmark with ``BOOKMARKLET`` as its address sends the open page. HyperLoader only fills the link into the right
  tab – it never starts a download by itself, because any website can open such links.
- "Send to" in Explorer: a shortcut in the user's SendTo folder; the files arrive as command-line arguments.

The app is portable, so both are written again on every start while switched on (the folder may have moved).
With several copies of HyperLoader, the last one started owns them; switching off only removes entries that
point to this copy.
"""
from __future__ import annotations

import logging
import os
import sys
import urllib.parse
from pathlib import Path

from .paths import APP_DIR, PORTABLE

log = logging.getLogger(__name__)

SCHEME = "hyperloader"
CLASS_KEY = rf"Software\Classes\{SCHEME}"
BOOKMARKLET = f"javascript:void(location.href='{SCHEME}:'+encodeURIComponent(location.href))"
PROTOCOL_KEY, SEND_TO_KEY = "general.browser_links", "general.send_to"


# ---------------------------------------------------------------- what starts HyperLoader
def launch_target() -> tuple[Path, list[str]]:
    """The program + leading arguments that start this copy (the launcher exe, or the dev setup)."""
    if PORTABLE:
        return APP_DIR / "HyperLoader.exe", []
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return (pythonw if pythonw.exists() else exe), [str(APP_DIR / "main.py")]


def _command() -> str:
    exe, lead = launch_target()
    return " ".join(f'"{a}"' for a in [str(exe), *lead, "%1"])


# ---------------------------------------------------------------- hyperloader: links
def link_from_arg(arg: str) -> str | None:
    """'hyperloader:https%3A%2F%2F…' (or 'hyperloader://…') -> the web link inside; None for anything else."""
    if not arg.lower().startswith(SCHEME + ":"):
        return None
    url = urllib.parse.unquote(arg[len(SCHEME) + 1:]).strip()
    if url.startswith("//"):
        url = url[2:]
    if not url.lower().startswith(("http://", "https://")) or any(c in url for c in "\r\n\t\"<>"):
        return None  # web links only – nothing else from a website gets through
    return url.replace(" ", "%20")


def protocol_command() -> str | None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\shell\open\command") as k:
            return winreg.QueryValueEx(k, "")[0]
    except OSError:
        return None


def protocol_is_ours() -> bool:
    return protocol_command() == _command()


def register_protocol() -> None:
    import winreg
    exe, _ = launch_target()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY) as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:HyperLoader link")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\DefaultIcon") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}",0')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + r"\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, _command())


def unregister_protocol() -> None:
    if not protocol_is_ours():  # another copy of HyperLoader owns it (or nothing is registered)
        return
    import winreg
    for sub in (r"\shell\open\command", r"\shell\open", r"\shell", r"\DefaultIcon", ""):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, CLASS_KEY + sub)
        except OSError:
            pass


# ---------------------------------------------------------------- Explorer "Send to"
def send_to_link() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "SendTo" / "HyperLoader.lnk"


def _shortcut_target() -> Path:
    # a shortcut can't carry arguments here, so the dev setup goes through its .bat (which passes them on)
    return APP_DIR / "HyperLoader.exe" if PORTABLE else APP_DIR / "HyperLoader (Dev).bat"


def send_to_is_ours() -> bool:
    from PySide6.QtCore import QFileInfo
    lnk = send_to_link()
    if not lnk.exists():
        return False
    target = QFileInfo(str(lnk)).symLinkTarget()
    return bool(target) and Path(target).resolve() == _shortcut_target().resolve()


def add_send_to() -> None:
    from PySide6.QtCore import QFile
    lnk = send_to_link()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    if lnk.exists():
        lnk.unlink()
    if not QFile.link(str(_shortcut_target()), str(lnk)):
        raise OSError(f"Couldn't create {lnk}")


def remove_send_to() -> None:
    if send_to_is_ours():
        send_to_link().unlink(missing_ok=True)


# ---------------------------------------------------------------- settings
def apply(key: str, on: bool) -> None:
    """Called when a switch changes and once at start (re-points everything at this copy)."""
    if key == PROTOCOL_KEY:
        register_protocol() if on else unregister_protocol()
    elif key == SEND_TO_KEY:
        add_send_to() if on else remove_send_to()


def refresh(settings) -> None:
    for key in (PROTOCOL_KEY, SEND_TO_KEY):
        if settings.get(key):
            try:
                apply(key, True)
            except OSError as e:
                log.warning("couldn't refresh %s: %s", key, e)
