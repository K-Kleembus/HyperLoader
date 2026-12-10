"""Which tools sit in the tab bar (and on the home page), in which order.

Home, "More" and Settings are always there. Every other tool can be pinned or unpinned;
unpinned tools are still one click away under "More".
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .settings import Field, settings

if TYPE_CHECKING:
    from .module import ToolModule

KEY = "general.tabs"
DEFAULT = ["download", "instrumentler", "converter", "transcribe"]
FIXED = ("home", "more", "settings")

FIELD = Field(KEY, "Tab bar", "list", default_factory=lambda: list(DEFAULT), section="App")


MIGRATED_KEY = "general.download_tab_added"


def tools(modules: list["ToolModule"]) -> list["ToolModule"]:
    """Every tool (and site) that can be pinned, in catalog order."""
    return [m for m in modules if m.show_in_tabs and m.id not in FIXED]


def migrate() -> None:
    """Once: a tab bar saved before the Download tab existed gets it in front of its first site tab
    (the site tabs stay - they were pinned on purpose)."""
    if settings.get(MIGRATED_KEY):
        return
    raw = settings.get(KEY)
    if isinstance(raw, list) and raw and "download" not in raw:
        sites = ("youtube", "tiktok", "instagram", "x", "twitch", "reddit", "facebook", "spotify", "applemusic",
                 "soundcloud", "bandcamp", "web")
        at = next((i for i, mid in enumerate(raw) if mid in sites), 0)
        settings.set(KEY, raw[:at] + ["download"] + raw[at:])
    settings.set(MIGRATED_KEY, True)


def pinned_ids(modules: list["ToolModule"]) -> list[str]:
    known = {m.id for m in tools(modules)}
    raw = settings.get(KEY)
    if not isinstance(raw, list):
        raw = DEFAULT
    out: list[str] = []
    for mid in raw:
        if mid in known and mid not in out:
            out.append(mid)
    return out


def pinned(modules: list["ToolModule"]) -> list["ToolModule"]:
    by_id = {m.id: m for m in modules}
    return [by_id[mid] for mid in pinned_ids(modules)]


def is_pinned(modules: list["ToolModule"], mid: str) -> bool:
    return mid in FIXED or mid in pinned_ids(modules)


def set_pinned(ids: list[str]) -> None:
    settings.set(KEY, list(ids))


def toggle(modules: list["ToolModule"], mid: str) -> None:
    """Pin (at the end of the bar) or unpin a tool."""
    ids = pinned_ids(modules)
    set_pinned([i for i in ids if i != mid] if mid in ids else ids + [mid])
