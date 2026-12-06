"""Base for music tabs that take links of a streaming service (Spotify, Apple Music).

The service's own audio is DRM protected, so it is never touched. Only the song list
(title, artist, album, cover ...) comes from the service; every song is then looked up
on DRM-free sources (YouTube Music, YouTube, SoundCloud), the best match in the
best available quality is downloaded with yt-dlp and tagged with the service's info.
The shared pipeline lives in ``hyperloader/music``.

A new service tab subclasses ``MusicLinkModule`` and sets ``service`` and ``url_re``
and implements ``read_link()`` (see ``modules/spotify.py``).
"""
from __future__ import annotations

import os
import re
import time
import shlex
import urllib.request
from dataclasses import dataclass
from types import SimpleNamespace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGridLayout, QHeaderView, QLineEdit, QMessageBox, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core import errors, loudness, sync
from ..core import theme as T
from ..core.jobs import Job, JobAction, JobState, ThreadJob
from ..core.module import ToolModule
from ..core.paths import CACHE_DIR, OUTPUT_KEY, open_in_explorer, output_root
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..core.tasks import run_in_thread
from ..music import enrich, lyrics, tagging
from ..music.model import UA, Collection, TrackMeta, safe_name
from ..music.sources import GOOD_MATCH, Candidate, SearchSettings, find
from ..ui.job_list import JobList
from ..ui.sync_bar import SyncBar
from ..ui.widgets import Banner, Card, button, hbox, label, page_container, page_header
from .ytdlp_base import friendly_error

FORMATS = [("Best quality (original, no conversion)", "best"),
           ("M4A / AAC (plays everywhere, mostly no conversion)", "m4a"),
           ("MP3 (converted, for old devices)", "mp3")]
FILENAMES = [("Artist - Title", "{artist} - {title}"), ("Title - Artist", "{title} - {artist}"),
             ("Title", "{title}")]
SOUNDCLOUD = [("Off", "off"), ("Only if YouTube has no good match", "fallback"),
              ("Always compare", "always")]
AUDIO_EXTS = (".opus", ".m4a", ".mp3", ".ogg", ".flac", ".wav", ".webm", ".aac")


def songs(n: int) -> str:
    return f"{n} song" + ("" if n == 1 else "s")


@dataclass
class MusicOptions:
    fmt: str = "best"
    search: SearchSettings = None  # type: ignore[assignment]

    def label(self) -> str:
        return {"best": "Best quality", "m4a": "M4A", "mp3": "MP3"}.get(self.fmt, self.fmt)


class CollectionRun:
    """All jobs of one link (album/playlist): folder + writing the .m3u8 at the end."""

    def __init__(self, module: "MusicLinkModule", col: Collection, folder: Path, write_m3u: bool) -> None:
        self.module, self.col, self.folder, self.write_m3u = module, col, folder, write_m3u
        self.jobs: list[Job | None] = [None] * len(col.tracks)
        self.reported = False

    def replace(self, old: Job, new: Job) -> None:
        if old in self.jobs:
            self.jobs[self.jobs.index(old)] = new

    @property
    def is_group(self) -> bool:
        return self.col.kind != "track"

    def job_finished(self) -> None:
        if not self.is_group or any(j is None or not j.state.finished for j in self.jobs):
            return
        done = [j for j in self.jobs if j.state == JobState.DONE]
        failed = [j for j in self.jobs if j.state == JobState.FAILED]
        files = [f for f in (j.main_output for j in done) if f and f.exists()]
        if self.write_m3u and files:
            try:
                self._write_m3u(files)
            except OSError as e:
                self.module.ctx.notify.emit("Couldn't write playlist file (.m3u8)", errors.friendly(e), "warning")
        if self.reported or not (done or failed):  # later single retries / all canceled: no summary
            return
        self.reported = True
        text = f"{len(done)} of {songs(len(self.jobs))} downloaded" + (f", {len(failed)} failed" if failed else "")
        self.module.ctx.notify.emit(f"{self.col.kind_label} done: {self.col.name}", text,
                                    "warning" if failed else "success")
        self.module.ctx.history.record_job(SimpleNamespace(
            module_id=self.module.id, title=f"{self.col.kind_label}: {self.col.name}",
            state=JobState.DONE if done else JobState.FAILED, detail=text,
            outputs=[self.folder], log=(failed or done)[0].log))

    def _write_m3u(self, files: list[Path]) -> None:
        lines = ["#EXTM3U", f"#PLAYLIST:{self.col.name}"]
        for j, f in ((j, j.main_output) for j in self.jobs if j and j.main_output in files):
            lines.append(f"#EXTINF:{int(j.meta.duration)},{j.meta.artist} - {j.meta.title}")
            try:
                lines.append(os.path.relpath(f, self.folder))
            except ValueError:  # other drive
                lines.append(str(f))
        (self.folder / f"{safe_name(self.col.name)}.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ====================================================================== one song
class MusicTrackJob(Job):
    kind_icon = "album"
    retryable = True

    def __init__(self, module: "MusicLinkModule", meta: TrackMeta, opts: MusicOptions, folder: Path,
                 run: CollectionRun | None = None, index: int = 0, forced: Candidate | None = None,
                 replaces: list[Path] | None = None) -> None:
        sub = f"{run.col.name} · {index}/{len(run.col.tracks)}" if run and run.col.kind != "track" else opts.label()
        super().__init__(module.id, meta.display, sub)
        self.module, self.meta, self.opts, self.folder = module, meta, opts, folder
        self.run, self.index, self.forced, self.replaces = run, index, forced, replaces or []
        self.candidates: list[Candidate] = [forced] if forced else []
        self.attempts: list[Candidate] = []
        self.extended = False
        self.used_cookies = False
        self.chosen: Candidate | None = None
        self.cover: bytes | None = None
        self.lyrics: tuple[str, str] = ("", "")  # plain, synced (LRC)
        self.runner: ProcessRunner | None = None
        self.last_error = ""
        self.got_format = ""
        self.no_match = False  # failed because no source had a good match -> offer "Choose version"
        self._tmp: Path | None = None
        self._ffmpeg: Path | None = None  # set when the volume gets normalized
        if run and run.is_group:
            self.group, self.quiet, self.no_history = run, True, True
        self.finished.connect(lambda: self.run and self.run.job_finished())

    def clone(self, forced: Candidate | None = None) -> "MusicTrackJob":
        meta = TrackMeta.from_dict(self.meta.to_dict())
        old = [o for o in self.outputs if o.exists()]
        j = MusicTrackJob(self.module, meta, self.opts, self.folder, self.run, self.index, forced or self.forced, old)
        if self.candidates and not forced:
            j.candidates = list(self.candidates)
        if self.run:
            self.run.replace(self, j)
        return j

    @property
    def cancel_requested(self) -> bool:
        return self.state.finished

    # ---------------------------------------------------------------- naming
    def final_name(self) -> str:
        m = self.meta
        tpl = self.module.s("filename") or "{artist} - {title}"
        # guests already named in the title ("... (feat. X)") are not repeated in front
        artists = [a for i, a in enumerate(m.artists) if i == 0 or a.lower() not in m.title.lower()]
        artist = ", ".join(artists)
        name = tpl.format(artist=m.main_artist if len(artist) > 80 else artist, title=m.title)
        if self.run and self.run.col.kind == "album" and m.track_no:
            name = f"{m.track_no:02d} - {name}"
        return safe_name(name, 150)

    def existing(self) -> Path | None:
        base = self.folder / self.final_name()
        for ext in AUDIO_EXTS:
            p = base.with_name(base.name + ext)
            if p.exists():
                return p
        return None

    # ---------------------------------------------------------------- phase 1: find + infos (thread)
    def _start(self) -> None:
        self.update(None, "Reading song info …")
        run_in_thread(self._prepare, self._prepared, self.fail_error)

    def _prepare(self) -> str:
        m, log = self.meta, self.log.write
        self.log.section("Song")
        service = self.module.service
        log(f"{service}: {m.display} ({m.duration:.0f} s) {m.source_url}")
        try:
            self.module.refine(m)
            self.title = m.display
        except Exception as e:  # noqa: BLE001
            log(f"{service} details unavailable: {e}")
        if self.module.s("skip_existing") and not self.forced and not self.replaces:
            ex = self.existing()
            if ex:
                self.outputs.append(ex)
                return "exists"

        if not self.candidates:
            self.update_from_thread(None, "Searching for matching version …")
            self.log.section("Search")
            ytdlp = self.module.ctx.components.get("ytdlp").locate()
            self.candidates = find(m, ytdlp, self.opts.search, log, lambda: self.cancel_requested)
        if self.cancel_requested:
            return "canceled"

        good = [c for c in self.candidates if c.score >= GOOD_MATCH or c.source == "custom"]
        if not good:
            return "nomatch"
        self.log.section("Info")
        self.update_from_thread(None, "Fetching album info …")
        hint = good[0].album if good[0].source == "ytmusic" else ""
        enrich.enrich(m, hint, log)
        if m.cover_url:
            try:
                req = urllib.request.Request(m.cover_url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=20) as r:
                    self.cover = r.read()
            except Exception as e:  # noqa: BLE001
                log(f"Cover not loaded: {e}")
        if (self.module.s("lyrics") or "off") != "off":
            self.update_from_thread(None, "Looking for lyrics …")
            try:
                self.lyrics = lyrics.fetch(m, log)
            except Exception as e:  # noqa: BLE001 - lyrics are a bonus, never a reason to fail
                log(f"Lyrics not loaded: {e}")
        return "ok"

    def _prepared(self, res: str) -> None:
        if self.state.finished:
            return
        if res == "exists":
            self.succeed("Skipped, already exists")
        elif res == "nomatch":
            self.no_match = True
            self.fail("No matching version found")
        elif res == "ok":
            self._next_candidate()

    # ---------------------------------------------------------------- phase 2: download (yt-dlp)
    def _next_candidate(self) -> None:
        good = [c for c in self.candidates if (c.score >= GOOD_MATCH or c.source == "custom") and c not in self.attempts]
        limit = 6 if self.extended else 3  # tries before / after the wider search
        if (not good or len(self.attempts) >= limit) and not self.extended and not self.forced:
            # the good versions failed (age restriction, DRM ...): look on the other sources too
            self.extended = True
            self.update(None, "Searching other sources for a replacement …")
            self.log.section("Search on more sources")
            cfg = self.opts.search
            wider = SearchSettings(False, True, cfg.soundcloud if cfg.soundcloud != "off" else "off", cfg.premium)
            ytdlp = self.module.ctx.components.get("ytdlp").locate()
            failed = {c.url for c in self.attempts}

            def work():
                return find(self.meta, ytdlp, wider, self.log.write, lambda: self.cancel_requested,
                            exhaustive=True, skip=failed | {c.url for c in self.candidates})

            def done(found):
                if self.state.finished:
                    return
                self.candidates += found
                self._next_candidate()
            run_in_thread(work, done, self.fail_error)
            return
        if not good or len(self.attempts) >= limit:
            self.fail(friendly_error(self.last_error) if self.last_error else "Download failed")
            return
        c = good[0]
        self.attempts.append(c)
        self.chosen = c
        self._download(c)

    def _youtube_cookies(self) -> list[str]:
        yt = self.module.ctx.module("youtube")
        return yt.cookie_args(force=True) if yt is not None and hasattr(yt, "cookie_args") else []

    def _download(self, c: Candidate, with_cookies: bool = False) -> None:
        mod = self.module
        self.used_cookies = False
        exe = mod.ctx.components.get("ytdlp").locate()
        if not exe:
            self.fail("yt-dlp was not found (Settings › Updates).")
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        tag = re.sub(r"\W", "", self.meta.source_id or str(id(self)))[:24]
        fmt = self.opts.fmt
        sel = c.format_selector
        if fmt == "m4a" and c.source in ("ytmusic", "youtube"):
            sel = "141/140/bestaudio[ext=m4a]/bestaudio/best"
        args = ["--ignore-config", "--newline", "--no-colors", "--encoding", "utf-8", "--no-playlist",
                "--no-quiet", "--progress", "--force-overwrites", "--cache-dir", str(CACHE_DIR / "yt-dlp"),
                "--print", "before_dl:[HL:Q]%(format_id)s|%(acodec)s|%(abr)s",
                "--print", "after_move:[HL:F]%(filepath)s",
                "--progress-template", "download:[HL:P]%(progress._percent_str)s|%(progress._speed_str)s",
                "-P", str(self.folder), "-o", f".hl-{tag}.%(ext)s", "-f", sel,
                "-x", "--audio-format", {"best": "best", "m4a": "m4a", "mp3": "mp3"}[fmt]]
        if fmt == "mp3":
            args += ["--audio-quality", "0"]
        ff = mod.ctx.components.get("ffmpeg").locate()
        if ff:
            args += ["--ffmpeg-location", str(ff)]
        deno = mod.ctx.components.get("deno").locate()
        if deno:
            args += ["--js-runtimes", f"deno:{deno}"]
        if c.source in ("ytmusic", "youtube") and (self.opts.search.premium or with_cookies):
            cookies = self._youtube_cookies()
            args += cookies
            self.used_cookies = bool(cookies)
        if mod.s("rate_limit"):
            args += ["--limit-rate", mod.s("rate_limit")]
        extra = (mod.s("extra_args") or "").strip()
        if extra:
            args += shlex.split(extra, posix=False)
        args += ["--", c.url]

        self.log.section(f"Download from {c.source_label}")
        self.log.write(f"Chosen: {c.title} | {', '.join(c.artists)} | {c.duration:.0f} s | match {c.score:.0%} | {c.url}")
        self.runner = ProcessRunner(exe, args, cwd=self.folder, env={"DENO_DIR": str(CACHE_DIR / "deno")}, parent=self)
        self.log.write("Command: " + self.runner.command_line())
        self.runner.line.connect(self._on_line)
        self.runner.finished.connect(self._on_finished)
        self._tmp = None
        self.last_error = ""
        self.update(0, f"Downloading from {c.source_label} …")
        self.runner.start()

    def _cancel(self) -> None:
        if self.runner:
            self.runner.kill()

    def _on_line(self, line: str) -> None:
        if line.startswith("[HL:P]"):
            pct, speed = (line[6:].split("|") + [""])[:2]
            try:
                p = float(pct.strip().rstrip("%"))
            except ValueError:
                return
            sp = speed.strip()
            txt = f"Downloading from {self.chosen.source_label} · {p:.0f}%" + (f" · {sp}" if sp and "Unknown" not in sp and sp != "NA" else "")
            self.update(p * 0.9, txt)
            return
        self.log.write(line)
        if line.startswith("[HL:Q]"):
            fid, acodec, abr = (line[6:].split("|") + ["", ""])[:3]
            codec = {"opus": "Opus", "mp4a.40.2": "AAC", "mp4a.40.5": "AAC", "mp3": "MP3", "flac": "FLAC",
                     "vorbis": "Vorbis"}.get(acodec, acodec.split(".")[0].upper() if acodec not in ("", "NA", "none") else "")
            try:
                kb = f"{float(abr):.0f} kbit/s"
            except ValueError:
                kb = ""
            self.got_format = " ".join(x for x in (codec, kb) if x)
        elif line.startswith("[HL:F]"):
            self._tmp = Path(line[6:].strip())
        elif line.startswith("[ExtractAudio]"):
            self.update(92, "Preparing audio file …")
        elif line.startswith("ERROR:"):
            self.last_error = line

    def _on_finished(self, code: int) -> None:
        if self.state.finished:
            return
        if code != 0 or not self._tmp or not self._tmp.exists():
            self.log.write(f"Source failed: {self.chosen.source_label} – {self.last_error or code}")
            # age-restricted (often "explicit" songs): same version again with the YouTube cookies
            if (not self.used_cookies and self.chosen.source in ("ytmusic", "youtube")
                    and re.search(r"confirm your age|age-restricted|not a bot", self.last_error, re.I)
                    and self._youtube_cookies()):
                self.log.write("Age-restricted – retrying with the YouTube cookies …")
                self._download(self.chosen, with_cookies=True)
                return
            self._next_candidate()
            return
        self._ffmpeg = self.module.ctx.components.get("ffmpeg").locate() if self.module.s("normalize") else None
        self.update(95, "Normalizing volume …" if self._ffmpeg else "Writing cover & tags …")
        run_in_thread(self._finish_file, self._done, lambda e: self.fail_error(e, "Couldn't finish the file"))

    # ---------------------------------------------------------------- phase 3: tags + final name (thread)
    def _finish_file(self) -> Path:
        tmp = self._tmp
        assert tmp is not None
        if self._ffmpeg:
            try:
                loudness.normalize(self._ffmpeg, tmp, self.log.write)
            except Exception as e:  # noqa: BLE001 - the song is still fine, just not evened out
                self.log.write(f"Couldn't normalize the volume: {e}")
        try:
            tagging.tag_file(tmp, self.meta, self.cover, self.lyrics[0])
        except Exception as e:  # noqa: BLE001
            self.log.write(f"Couldn't write tags: {e}")
        final = self.folder / (self.final_name() + tmp.suffix.lower())
        lrc = final.with_suffix(".lrc")
        if self.module.s("lyrics") == "lrc" and self.lyrics[1]:
            try:
                lrc.write_text(self.lyrics[1] + "\n", encoding="utf-8")
                self.log.write(f"Synced lyrics: {lrc}")
            except OSError as e:
                self.log.write(f"Couldn't save the .lrc file: {e}")
        for old in self.replaces:
            if old.exists() and old.resolve() != final.resolve():
                try:
                    old.unlink()
                    self.log.write(f"Old version deleted: {old}")
                except OSError:
                    pass
        os.replace(tmp, final)
        return final

    def _done(self, final: Path) -> None:
        if self.state.finished:
            return
        self.outputs = [final]
        c = self.chosen
        q = self.got_format or c.quality_label
        self.succeed(f"{c.source_label} · {q}" + (f" · {c.score:.0%} match" if c.source != "custom" else ""))


# ====================================================================== link -> list of songs
class ResolveJob(ThreadJob):
    def __init__(self, module: "MusicLinkModule", link: str, opts: MusicOptions) -> None:
        self.link, self.opts, self.module = link, opts, module
        super().__init__(module.id, f"Reading {module.service} link …", self._work, subtitle=link, icon="link")
        self.is_maintenance = True
        self.col: Collection | None = None

    def _work(self, job) -> str:
        self.col = self.module.read_link(self.link)
        if not self.col.tracks:
            raise RuntimeError("No songs found (empty, private or podcasts only).")
        self.quiet = True  # success: the songs themselves show up instead
        return songs(len(self.col.tracks))

    def clone(self) -> "Job | None":
        return ResolveJob(self.module, self.link, self.opts)


# ====================================================================== "choose another version"
class VersionDialog(QDialog):
    def __init__(self, parent: QWidget, job: MusicTrackJob) -> None:
        super().__init__(parent)
        self.job, self.result_cand = job, None
        self.setWindowTitle("Choose another version")
        self.resize(900, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(label(job.meta.display, "h2"))
        if job.meta.duration:
            lay.addWidget(label(f"Length on {job.module.service}: {int(job.meta.duration // 60)}:{int(job.meta.duration % 60):02d}",
                                "muted"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Source", "Title", "Artist", "Length", "Quality", "Match"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(False)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(lambda *_: self._accept())
        lay.addWidget(self.tree, 1)
        self.status = label("", "faint")
        self.status.setVisible(False)
        lay.addWidget(self.status)
        self._closed = False
        self.finished.connect(lambda *_: setattr(self, "_closed", True))
        if job.candidates:
            self._fill(job.candidates)
        else:
            self._search()
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("Or paste your own link: YouTube, SoundCloud, Bandcamp …")
        self.custom.setClearButtonEnabled(True)
        lay.addWidget(self.custom)
        lay.addLayout(hbox("stretch", button("Cancel", on_click=self.reject),
                           button("Download this version", "download", "primary", on_click=self._accept)))
        T.theme.style_page(self, job.module.accent)

    def _fill(self, cands: list[Candidate]) -> None:
        job = self.job
        self.tree.clear()
        for c in sorted(cands, key=lambda c: (c is not job.chosen, -c.score)):
            d = f"{int(c.duration // 60)}:{int(c.duration % 60):02d}" if c.duration else "–"
            it = QTreeWidgetItem([c.source_label, c.title, ", ".join(c.artists), d, c.quality_label,
                                  f"{c.score:.0%}" + (" · current" if c is job.chosen else "")])
            it.setToolTip(1, c.url + ("\n" + ", ".join(c.reasons) if c.reasons else ""))
            it.setData(0, Qt.UserRole, c)
            self.tree.addTopLevelItem(it)
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _search(self) -> None:
        """The song was never searched (e.g. skipped as existing): search now instead of showing an empty list."""
        job = self.job
        self.status.setText("Searching for versions …")
        self.status.setVisible(True)
        ytdlp = job.module.ctx.components.get("ytdlp").locate()

        def done(found: list[Candidate]) -> None:
            if found and not job.candidates:
                job.candidates = found
            if self._closed:
                return
            self._fill(found)
            self.status.setText("" if found else "No versions found. Paste your own link below.")
            self.status.setVisible(not found)

        def failed(e: Exception) -> None:
            if not self._closed:
                self.status.setText(f"Search failed: {e}. Paste your own link below.")

        run_in_thread(lambda: find(job.meta, ytdlp, job.opts.search, job.log.write, lambda: self._closed),
                      done, failed)

    def _accept(self) -> None:
        url = self.custom.text().strip()
        if url:
            if not re.match(r"https?://", url):
                QMessageBox.warning(self, "Invalid link", "Please paste a complete link (https://…).")
                return
            self.result_cand = Candidate("custom", url, url, [], "", 0, quality_label="as source", score=1.0)
        else:
            it = self.tree.currentItem()
            if it is None:
                return
            self.result_cand = it.data(0, Qt.UserRole)
        self.accept()


# ====================================================================== module
class MusicLinkModule(ToolModule):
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
                  help="Lets music players keep the playlist order"),
            Field(f"{p}.lyrics", "Lyrics", "choice", "embed", section="Save locations",
                  choices=[("In the song file", "embed"), ("In the song file + synced .lrc file", "lrc"), ("Off", "off")],
                  help="From LRCLIB, a free lyrics database. A .lrc file next to the song lets players show "
                       "the lyrics line by line."),
            Field(f"{p}.format", "Format", "choice", "best", choices=FORMATS, section="Sources & quality"),
            Field(f"{p}.normalize", "Normalize volume", "bool", False, section="Sources & quality",
                  help="All songs play about equally loud (-14 LUFS, like the streaming services). "
                       "Re-encodes songs that are too quiet or too loud."),
            Field(f"{p}.src_ytmusic", "Search YouTube Music", "bool", True, section="Sources & quality"),
            Field(f"{p}.src_youtube", "YouTube videos as fallback", "bool", True, section="Sources & quality"),
            Field(f"{p}.src_soundcloud", "SoundCloud", "choice", "fallback", choices=SOUNDCLOUD,
                  section="Sources & quality"),
            Field(f"{p}.premium", "Use YouTube Premium", "bool", False, section="Sources & quality",
                  help="With a Premium account up to 256 kbit/s instead of ~130. Uses the cookies from the YouTube settings."),
            Field(f"{p}.parallel", "Max. parallel downloads", "int", 3, minimum=1, maximum=6, section="Downloads"),
            Field(f"{p}.skip_existing", "Skip songs that already exist", "bool", True, section="Downloads"),
            Field(f"{p}.clipboard", "Suggest links from clipboard", "bool", True, section="Downloads"),
            Field(f"{p}.rate_limit", "Max. download speed", "text", "", section="Downloads",
                  help="Empty = unlimited. Example: 5M (5 MB/s) or 500K"),
            *self.access_fields(),
            Field(f"{p}.extra_args", "Extra yt-dlp arguments", "text", "", section="Advanced"),
        ]

    def s(self, name: str, default=None):
        return self.ctx.settings.get(f"{self.id}.{name}", default)

    # ---------------------------------------------------------------- routing
    def extract_urls(self, text: str) -> list[str]:
        return [u.rstrip(").,;\"'") for u in self.url_re.findall(text or "")]

    def claims_url(self, url: str) -> bool:
        return bool(self.url_re.search(url))

    def offer_link(self, url: str) -> bool:
        if not self.claims_url(url):
            return False
        self.page()
        self.url_edit.setText(url)
        self.url_edit.setFocus()
        return True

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

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        q = self.make_queue(lambda: self.s("parallel") or 3)
        q.actions.append(JobAction("Choose another version …", "list", self._choose_version,
                                   lambda j: isinstance(j, MusicTrackJob) and j.state.finished
                                   and j.state != JobState.CANCELED,
                                   inline=lambda j: getattr(j, "no_match", False) and j.state == JobState.FAILED,
                                   inline_label="Choose version"))
        q.job_finished.connect(self._on_job_finished)
        self._seen_clipboard: set[str] = set()

        page, lay = page_container()
        lay.addLayout(page_header(self.icon, f"{self.service} Downloader",
                                  "Songs, albums & playlists", accent=self.accent))

        card = Card(padding=18, spacing=14)
        self.url_edit = QLineEdit()
        self.url_edit.setProperty("size", "big")
        self.url_edit.setPlaceholderText(f"Paste {self.a_service} link")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._submit)
        paste = button("Paste", "paste", on_click=self._paste, tooltip="Paste links from clipboard", big=True)
        go = button("Download", "download", "primary", on_click=self._submit, big=True)
        card.add(hbox(self.url_edit, paste, go))

        self.fmt = QComboBox()
        for t, v in FORMATS:
            self.fmt.addItem(t, v)
        self.fmt.setMinimumWidth(330)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(self.s("format"))))
        self.fmt.currentIndexChanged.connect(lambda *_: self.ctx.settings.set(f"{self.id}.format", self.fmt.currentData()))
        self.src_btn = button("Options", "sliders", tooltip="Where songs are searched")
        self.src_btn.setCheckable(True)
        self.src_btn.setFixedWidth(T.OPTIONS_BTN_W)
        self.src_btn.toggled.connect(lambda on: self.src_panel.setVisible(on))
        self.target = button("", "folder", kind="ghost", on_click=lambda: open_in_explorer(self.base_dir),
                             tooltip="Open target folder")
        # same spot as on the yt-dlp pages: options button at the right edge, folder left of it
        card.add(hbox(self.fmt, "stretch", self.target, self.src_btn))

        # sources panel (bound to the same settings as the settings page)
        self.src_panel = QWidget()
        self.src_panel.setObjectName("Transparent")
        g = QGridLayout(self.src_panel)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        g.setVerticalSpacing(2)
        self._bool_boxes = {}
        for i, (key, text, tip) in enumerate([
                ("src_ytmusic", "YouTube Music", "Official audio tracks (Opus, ~130 kbit/s)"),
                ("src_youtube", "YouTube videos (fallback)", "When a song isn't on YouTube Music"),
                ("premium", "YouTube Premium cookies (up to 256 kbit/s)",
                 "Premium account only. Uses cookies.txt from YouTube settings."),
                ("skip_existing", "Skip existing", "Don't download songs that are already saved")]):
            cb = QCheckBox(text)
            cb.setToolTip(tip)
            cb.setChecked(bool(self.s(key)))
            cb.toggled.connect(lambda v, k=key: self.ctx.settings.set(f"{self.id}.{k}", v))
            self._bool_boxes[key] = cb
            g.addWidget(cb, i // 2, i % 2)
        self.sc = QComboBox()
        for t, v in SOUNDCLOUD:
            self.sc.addItem(t, v)
        self.sc.setCurrentIndex(max(0, self.sc.findData(self.s("src_soundcloud"))))
        self.sc.currentIndexChanged.connect(lambda *_: self.ctx.settings.set(f"{self.id}.src_soundcloud", self.sc.currentData()))
        g.addWidget(label("SoundCloud", "formlabel"), 2, 0)
        g.addLayout(hbox(self.sc, "stretch"), 2, 1)
        self.cb_sync = QCheckBox("Keep in sync")
        self.cb_sync.setToolTip("For playlists and artists: downloads everything now, and later only new songs – "
                                "when HyperLoader starts or with “Sync now”.")
        g.addWidget(self.cb_sync, 3, 0)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        self.src_panel.setVisible(False)
        card.add(self.src_panel)
        lay.addWidget(card)

        self.sync_bar = SyncBar(self)
        lay.addWidget(self.sync_bar)
        self.clip_banner = Banner("", "info")
        self.clip_banner.setVisible(False)
        lay.addWidget(self.clip_banner)

        self.count_lbl = label("", "muted")
        lay.addLayout(hbox(label("Queue", "h2"), self.count_lbl, "stretch"))
        lay.addWidget(JobList(q, self.icon, "Nothing downloaded yet",
                              f"Paste {self.a_service} link above."), 1)
        q.activity_changed.connect(lambda *_: self._update_count())
        q.job_removed.connect(lambda *_: self._update_count())
        self._update_count()
        self._sync_target()
        self.ctx.settings.changed.connect(self._on_setting)
        QGuiApplication.clipboard().dataChanged.connect(self._check_clipboard)
        return page

    def _on_setting(self, key: str, value) -> None:
        if key == OUTPUT_KEY and self._page is not None:
            self._sync_target()
            return
        if not key.startswith(f"{self.id}.") or self._page is None:
            return
        k = key.split(".", 1)[1]
        if k in self._bool_boxes and self._bool_boxes[k].isChecked() != bool(value):
            self._bool_boxes[k].setChecked(bool(value))
        elif k == "src_soundcloud":
            self.sc.setCurrentIndex(max(0, self.sc.findData(value)))
        elif k == "format":
            self.fmt.setCurrentIndex(max(0, self.fmt.findData(value)))
        elif k == "dir":
            self._sync_target()

    def _sync_target(self) -> None:
        self.target.setText(self.base_dir.name)

    def _update_count(self) -> None:
        n = len([j for j in self.queue.active if isinstance(j, MusicTrackJob)])
        self.count_lbl.setText(f"{n} active" if n else "")

    # ---------------------------------------------------------------- actions
    def _paste(self) -> None:
        urls = self.extract_urls(QGuiApplication.clipboard().text())
        if urls:
            self.url_edit.setText(" ".join(urls))
            self.url_edit.setFocus()
        else:
            self.ctx.notify.emit(f"No {self.service} link in clipboard", "", "warning")

    def _submit(self) -> None:
        urls = self.extract_urls(self.url_edit.text())
        if not urls:
            self.ctx.notify.emit(f"Not a valid {self.service} link", "", "warning")
            return
        if self.cb_sync.isChecked():
            for u in urls:
                sync.add(self.id, u)
            self.cb_sync.setChecked(False)  # per link, not remembered
        self.add_links(urls)
        self.url_edit.clear()

    # ---------------------------------------------------------------- synced links (existing songs are skipped)
    supports_sync = True

    def sync_item(self, item: dict) -> None:
        self.add_links([item["url"]])
        sync.update(item["id"], last_sync=time.time())

    def add_links(self, urls: list[str]) -> None:
        self.page()
        for u in urls:
            self._seen_clipboard.add(u)
            self.queue.add(ResolveJob(self, u, self.current_options()))
        self.clip_banner.setVisible(False)

    def _on_job_finished(self, job: Job) -> None:
        if not isinstance(job, ResolveJob) or job.state != JobState.DONE or not job.col:
            return
        col = job.col
        folder = self.base_dir
        if self.s("subfolders") and col.kind != "track":
            name = f"{col.owner} - {col.name}" if col.kind == "album" and col.owner else col.name
            folder = folder / safe_name(name)
        run = CollectionRun(self, col, folder, bool(self.s("m3u")))
        idx = self.queue.jobs.index(job) if job in self.queue.jobs else None
        self.queue.remove(job)
        for i, meta in enumerate(col.tracks, 1):
            j = MusicTrackJob(self, meta, job.opts, folder, run, i)
            run.jobs[i - 1] = j
            self.queue.add(j, None if idx is None else idx + i - 1)
        if col.kind != "track":
            self.ctx.notify.emit(f"{col.kind_label}: {col.name}", f"{songs(len(col.tracks))} queued", "info")
        if col.truncated:
            self.ctx.notify.emit(*self.truncated_notice(col), "warning")

    def _choose_version(self, job: Job) -> None:
        if not isinstance(job, MusicTrackJob):
            return
        dlg = VersionDialog(self.page(), job)
        if dlg.exec() == QDialog.Accepted and dlg.result_cand is not None:
            new = job.clone(forced=dlg.result_cand)
            new.candidates = [dlg.result_cand] + [c for c in job.candidates if c is not dlg.result_cand]
            self.queue.replace(job, new)

    # ---------------------------------------------------------------- clipboard suggestion
    def on_app_activated(self) -> None:
        self._check_clipboard()

    def on_activated(self) -> None:
        self._check_clipboard()

    def _check_clipboard(self) -> None:
        if self._page is None or not self.s("clipboard") or not self._page.isVisible():
            return
        urls = [u for u in self.extract_urls(QGuiApplication.clipboard().text()) if u not in self._seen_clipboard]
        if not urls:
            return
        self._seen_clipboard.update(urls)
        b = self.clip_banner
        short = urls[0] if len(urls[0]) < 70 else urls[0][:67] + "…"
        b.set(f"{self.service} link in clipboard: {short}" + (f"  (+{len(urls) - 1} more)" if len(urls) > 1 else ""), "info")
        b.clear_actions()
        b.add_action("Download", lambda: self.add_links(urls), kind="primary")
        b.add_action("✕", lambda: b.setVisible(False), kind="ghost")
        b.setVisible(True)
