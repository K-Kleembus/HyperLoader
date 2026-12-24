"""Where a newly synced playlist or channel starts: everything, only the latest N, or only what comes from today on.

"Only the latest N" and "from today on" never download the older videos: ``SyncStartJob`` lists the link with
``yt-dlp --flat-playlist`` (one quick page per 100 or so videos, no video is opened) and writes them into the synced
link's download archive (``data/sync/<id>.txt``) as if they had been downloaded – all of them, or all but the first N.
The normal sync then only fetches what is not in the archive: the N newest now, new uploads later.
A channel link without a tab (youtube.com/@name) lists its tabs (Videos, Shorts, Live): each is listed in turn.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ..core import sync
from ..core.jobs import Job
from ..core.paths import CACHE_DIR
from ..core.process import ProcessRunner
from .ytdlp_options import DownloadOptions, friendly_error, needs_sign_in

if TYPE_CHECKING:
    from .ytdlp_base import YtDlpModule

ALL, LATEST, FROM_NOW = "all", "latest", "new"
ENTRY_TAG = "[HL:E]"


@dataclass(frozen=True)
class SyncStart:
    """What a new synced link downloads right away."""
    mode: str = ALL      # ALL | LATEST | FROM_NOW
    count: int = 10      # LATEST: how many of the newest (the first in the list)


@dataclass(frozen=True)
class Entry:
    id: str
    extractor: str       # yt-dlp's extractor key ("Youtube", "TikTok") - archive lines are "<key lowercase> <id>"
    url: str
    nested: bool         # a list inside the list (a channel's "Videos" tab, a playlist in "Playlists")


def parse_entry(line: str) -> Entry | None:
    """One ``[HL:E]{json}`` line of the flat listing."""
    if not line.startswith(ENTRY_TAG):
        return None
    try:
        d = json.loads(line[len(ENTRY_TAG):])
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    key = str(d.get("extractor_key") or d.get("ie_key") or "")
    url = str(d.get("url") or d.get("webpage_url") or "")
    nested = key.endswith(("Tab", "Playlist", "Set", "Channel", "User"))
    return Entry(str(d.get("id") or ""), key, url, nested)


def archive_lines(entries: list[Entry], keep: int) -> tuple[list[str], int]:
    """The archive lines for every listed video except the first ``keep`` (they are downloaded now), and how many
    could not be marked (no id or extractor: they are downloaded like new ones)."""
    lines, unknown = [], 0
    for e in entries[keep:]:
        if e.id and e.extractor:
            lines.append(f"{e.extractor.lower()} {e.id}")
        else:
            unknown += 1
    return lines, unknown


class SyncStartJob(Job):
    """Marks what a new synced link already has as downloaded, then (LATEST) starts its first sync."""

    kind_icon = "retry"
    no_history = True
    retryable = True
    MAX_LISTS = 30  # nested lists followed at most (a channel's tabs, a few playlists)

    def __init__(self, module: "YtDlpModule", item: dict, start: SyncStart) -> None:
        what = f"the {start.count} newest" if start.mode == LATEST else "only new ones from today on"
        super().__init__(module.id, item.get("title") or item["url"], f"Keep in sync · {what}")
        self.module, self.item, self.start_with = module, item, start
        self.accent = module.accent
        self.url = item["url"]
        # sync_item() and in_queue() see a run of this synced link: no second sync while the archive is written
        self.opts = replace(DownloadOptions(), playlist=True, sync_id=item["id"])
        self.runner: ProcessRunner | None = None
        self.entries: list[Entry] = []
        self.pending: list[str] = []   # nested lists still to list
        self.lists = 0
        self.used_cookies = False
        self.last_error = ""

    def _start(self) -> None:
        self.pending = [self.url]
        self._next(self.module.cookie_args(force=False))

    def _next(self, cookies: list[str]) -> None:
        if not self.pending:
            self._write()
            return
        exe = self.module.ctx.components.get("ytdlp").locate()
        if not exe:
            self._give_up("yt-dlp was not found (Settings › Updates).")
            return
        url = self.pending.pop(0)
        args = ["--ignore-config", "--no-warnings", "--encoding", "utf-8", "--newline", "--no-colors",
                "--cache-dir", str(CACHE_DIR / "yt-dlp"), "--flat-playlist", "--yes-playlist",
                "--print", ENTRY_TAG + "%(.{id,ie_key,extractor_key,url,webpage_url})j"]
        deno = self.module.ctx.components.get("deno").locate()
        if deno:
            args += ["--js-runtimes", f"deno:{deno}"]
        args += cookies + ["--", url]
        self.used_cookies = bool(cookies)
        self._cookies = cookies
        self.log.write(f"Listing {url}")
        self.runner = ProcessRunner(exe, args, env={"DENO_DIR": str(CACHE_DIR / "deno")}, parent=self)
        self.log.write("Command: " + self.runner.command_line())
        self.runner.line.connect(self.guarded(self._on_line))
        self.runner.finished.connect(self.guarded(lambda code, u=url: self._on_finished(u, code)))
        self.update(None, f"Reading the list … {len(self.entries)} found" if self.entries else "Reading the list …")
        self.runner.start()

    def _on_line(self, line: str) -> None:
        e = parse_entry(line)
        if e is None:
            self.log.write(line)
            if line.startswith("ERROR:"):
                self.last_error = line
            return
        if e.nested and e.url:
            self.lists += 1
            if self.lists <= self.MAX_LISTS:
                self.pending.append(e.url)
            return
        self.entries.append(e)
        if len(self.entries) % 50 == 0:
            self.update(None, f"Reading the list … {len(self.entries)} found")

    def _on_finished(self, url: str, code: int) -> None:
        if self.state.finished:
            return
        if code != 0 and not self.entries:
            if not self.used_cookies and self.module.cookies_on_error() and needs_sign_in(self.last_error):
                self.log.write("Retrying with cookies …")
                self.pending.insert(0, url)
                self._next(self.module.cookie_args(force=True))
                return
            self._give_up(friendly_error(self.last_error or "yt-dlp exited with an error", self.module.title))
            return
        self._next(self._cookies)

    def _write(self) -> None:
        keep = self.start_with.count if self.start_with.mode == LATEST else 0
        lines, unknown = archive_lines(self.entries, keep)
        try:
            sync.mark_downloaded(self.item["id"], lines)
        except OSError as e:
            self._give_up(f"Couldn't write the list of downloaded videos: {e.strerror or e}")
            return
        self.log.write(f"Marked {len(lines)} of {len(self.entries)} as already downloaded"
                       + (f", {unknown} without an id" if unknown else ""))
        skipped = f"{len(lines)} older skipped" if lines else "nothing older"
        if self.start_with.mode == LATEST:
            self.quiet = True  # the sync that follows has the result
            self.succeed(f"{skipped} · downloading the newest {min(keep, len(self.entries))}")
            self.module.sync_item(sync.get(self.item["id"]) or self.item)
            return
        sync.update(self.item["id"], last_sync=time.time())
        self.succeed(f"Synced from now on · {skipped}")

    def _give_up(self, message: str) -> None:
        """Couldn't list it: the link is not kept in sync (a first sync would download everything)."""
        sync.remove(self.item["id"])
        self.fail(f"{message} The link is not kept in sync.")

    def cancel(self) -> None:
        """Canceled, waiting or running: without its archive a first sync would download everything, so the link
        is not kept in sync."""
        if not self.state.finished:
            sync.remove(self.item["id"])
        super().cancel()

    def _cancel(self) -> None:
        if self.runner:
            self.runner.kill()

    def clone(self) -> "Job":
        item = sync.add(self.module.id, self.url, self.item.get("title") or "", self.item.get("options") or {})
        return SyncStartJob(self.module, item, self.start_with)
