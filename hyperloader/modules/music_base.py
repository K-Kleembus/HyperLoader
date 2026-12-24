"""Base for music services whose links the Download tab takes (Spotify, Apple Music).

The service's own audio is DRM protected, so it is never touched. Only the song list
(title, artist, album, cover ...) comes from the service; every song is then looked up
on DRM-free sources (YouTube Music, YouTube, SoundCloud), the best match in the
best available quality is downloaded with yt-dlp and tagged with the service's info.
The shared pipeline lives in ``hyperloader/music``.

A new service subclasses ``MusicLinkModule`` and sets ``service`` and ``url_re``
and implements ``read_link()`` (see ``modules/spotify.py``).
The jobs are in ``music_jobs.py``, the "Choose another version" dialog in ``music_versions.py``.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from PySide6.QtWidgets import QDialog, QWidget

from ..core import sync
from ..core.jobs import Job, JobState
from ..core.module import ToolModule
from ..core.paths import output_root
from ..core.settings import Field
from ..music.model import Collection, TrackMeta, safe_name
from ..music.sources import SearchSettings
from .music_jobs import (
    CollectionRun, CoverJob, FILENAMES, FORMATS, MusicOptions, MusicTrackJob, ResolveJob, SOUNDCLOUD, songs,
)
from .music_versions import VersionDialog


# ====================================================================== module
class MusicLinkModule(ToolModule):
    """A streaming service whose links are read into song lists. The Download tab takes its links (``hub``);
    pinned, it has a tab of its own."""

    is_site = True
    view = None  # its own tab's page (DownloaderView), once opened
    icon = "album"
    service = "Music"                       # name shown in texts ("Paste a Spotify link")
    category = "music"
    url_re = re.compile(r"$^")              # finds the service's links in any text

    @property
    def a_service(self) -> str:
        """'a Spotify' / 'an Apple Music'."""
        return ("an " if self.service[:1].upper() in "AEIOU" else "a ") + self.service

    # ---------------------------------------------------------------- service hooks
    def read_link(self, link: str) -> Collection:
        """Link -> list of songs. Runs in a thread; raise an exception with a readable message on errors."""
        raise NotImplementedError

    def refine(self, meta: TrackMeta) -> None:
        """Optional: complete one song's info right before it is searched (runs in a thread)."""

    def access_fields(self) -> list[Field]:
        """Optional extra settings (e.g. API access), shown before "Advanced"."""
        return []

    def truncated_notice(self, col: Collection) -> tuple[str, str]:
        """Toast when the service listed only part of an album/playlist."""
        return (f"Only {songs(len(col.tracks))} were added",
                f"{self.service} didn't list the whole {col.kind_label.lower()}.")

    # ---------------------------------------------------------------- settings
    def settings_fields(self) -> list[Field]:
        p = self.id
        return [
            Field(f"{p}.dir", "Folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / self.title)),
            Field(f"{p}.subfolders", "Subfolder per album / playlist", "bool", True, section="Save locations"),
            Field(f"{p}.filename", "File name", "choice", "{artist} - {title}", choices=FILENAMES,
                  section="Save locations"),
            Field(f"{p}.m3u", "Create playlist file (.m3u8)", "bool", True, section="Save locations",
                  help="Usable by music players"),
            Field(f"{p}.lyrics", "Lyrics", "choice", "embed", section="Save locations",
                  choices=[("In the song file", "embed"), ("In the song file + synced .lrc file", "lrc"), ("Off", "off")],
                  help="A .lrc file lets players show the lyrics line by line."),
            Field(f"{p}.format", "Format", "choice", "best", choices=FORMATS, section="Sources & quality"),
            Field(f"{p}.cover_size", "Cover in the file", "choice", 0, section="Sources & quality",
                  choices=[("Original size (best quality)", 0), ("Smaller: 1400 px (for car radios and old players)",
                                                                  1400)],
                  help="The cover written into each song. “Cover only (JPG)” always saves the original."),
            Field(f"{p}.normalize", "Normalize volume", "bool", False, section="Sources & quality",
                  help="All songs play equally loud. Re-encodes songs that are too quiet or too loud."),
            Field(f"{p}.src_ytmusic", "Search YouTube Music", "bool", True, section="Sources & quality"),
            Field(f"{p}.src_youtube", "YouTube videos as fallback", "bool", True, section="Sources & quality"),
            Field(f"{p}.src_soundcloud", "SoundCloud", "choice", "fallback", choices=SOUNDCLOUD,
                  section="Sources & quality"),
            Field(f"{p}.premium", "Use YouTube Premium", "bool", False, section="Sources & quality",
                  help="With a Premium account up to 256 kbit/s instead of ~130. Uses your YouTube sign-in."),
            Field(f"{p}.parallel", "Max parallel downloads", "int", 3, minimum=1, maximum=6, section="Downloads"),
            Field(f"{p}.skip_existing", "Skip songs that already exist", "bool", True, section="Downloads"),
            Field(f"{p}.rate_limit", "Max. download speed", "text", "", section="Downloads",
                  help="Empty = unlimited. Example: 5M (5 MB/s) or 500K"),
            *self.access_fields(),
            Field(f"{p}.extra_args", "Extra yt-dlp arguments", "text", "", section="Advanced"),
        ]

    def s(self, name: str, default=None):
        return self.ctx.settings.get(f"{self.id}.{name}", default)

    # ---------------------------------------------------------------- routing
    @property
    def hub(self):
        """The Download tab: the queue every site shares."""
        return self.ctx.module("download")

    def build_page(self) -> QWidget:
        """This site's own tab (when pinned or opened under More): the Download page, just for this site."""
        from .download import DownloaderView
        self.hub.page()  # the shared queue
        self.view = DownloaderView(self, locked=self)
        return self.view.page

    def offer_link(self, url: str) -> bool:
        self.page()
        self.view.fill(url)
        return True

    def extract_urls(self, text: str) -> list[str]:
        return [u.rstrip(").,;\"'") for u in self.url_re.findall(text or "")]

    def claims_url(self, url: str) -> bool:
        return bool(self.url_re.search(url))

    def receive_text(self, text: str) -> bool:
        urls = self.extract_urls(text)
        if urls:
            self.add_links(urls)
            return True
        return False

    # ---------------------------------------------------------------- options
    def current_options(self) -> MusicOptions:
        return MusicOptions(
            fmt=self.s("format") or "best",
            search=SearchSettings(youtube_music=bool(self.s("src_ytmusic")), youtube_videos=bool(self.s("src_youtube")),
                                  soundcloud=self.s("src_soundcloud") or "fallback", premium=bool(self.s("premium"))))

    @property
    def base_dir(self) -> Path:
        return self.ctx.settings.get_path(f"{self.id}.dir") or output_root() / self.title

    # ---------------------------------------------------------------- queue (the Download tab's)
    def attach(self, queue) -> None:
        """Called by the Download tab once its queue exists: a read link becomes one job per song."""
        self.queue = queue
        queue.job_finished.connect(self._on_job_finished)

    # ---------------------------------------------------------------- synced links (existing songs are skipped)
    supports_sync = True

    def sync_item(self, item: dict) -> None:
        if any(getattr(j, "link", None) == item["url"] for j in self.lane_jobs()):
            return  # this link is still being read
        self.add_links([item["url"]], songs_only=True)
        sync.update(item["id"], last_sync=time.time())

    def add_links(self, urls: list[str], songs_only: bool = False) -> None:
        """``songs_only``: a synced link always gets its new songs, even while "Cover only" is chosen."""
        hub = self.hub
        hub.page()  # makes sure the queue exists
        o = self.current_options()
        if songs_only:
            o.sync = True
            if o.fmt == "cover":
                o.fmt = "best"
        for u in urls:
            hub.queue.add(ResolveJob(self, u, o))

    def _on_job_finished(self, job: Job) -> None:
        if (not isinstance(job, ResolveJob) or job.module is not self or job.state != JobState.DONE
                or not job.col):
            return
        col = job.col
        folder = self.base_dir
        if job.opts.fmt == "cover":  # the pictures only; several covers of a playlist get its folder
            if self.s("subfolders") and col.kind in ("playlist", "artist"):
                folder = folder / safe_name(col.name)
            self.queue.replace(job, CoverJob(self, col, folder))
            return
        if self.s("subfolders") and col.kind != "track":
            name = f"{col.owner} - {col.name}" if col.kind == "album" and col.owner else col.name
            folder = folder / safe_name(name)
        run = CollectionRun(self, col, folder, bool(self.s("m3u")))
        run.synced = bool(getattr(job.opts, "sync", False))
        idx = self.queue.jobs.index(job) if job in self.queue.jobs else None
        self.queue.remove(job)
        for i, meta in enumerate(col.tracks, 1):
            j = MusicTrackJob(self, meta, job.opts, folder, run, i)
            run.jobs[i - 1] = j
            self.queue.add(j, None if idx is None else idx + i - 1)
        if col.kind != "track" and not run.synced:  # a sync speaks only when something is new
            self.ctx.notify.emit(f"{col.kind_label}: {col.name}", f"{songs(len(col.tracks))} queued", "info")
        if col.notice:
            self.ctx.notify.emit(f"{self.service}: {col.name}", col.notice, "warning")
        if col.truncated:
            self.ctx.notify.emit(*self.truncated_notice(col), "warning")

    def choose_version(self, job: Job) -> None:
        if not isinstance(job, MusicTrackJob):
            return
        dlg = VersionDialog(self.ctx.window, job)
        if dlg.exec() == QDialog.Accepted and dlg.result_cand is not None:
            new = job.clone(forced=dlg.result_cand)
            new.candidates = [dlg.result_cand] + [c for c in job.candidates if c is not dlg.result_cand]
            self.queue.replace(job, new)
