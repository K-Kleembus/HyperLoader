"""The music jobs: one song (find, download, tag, save), a link resolved to its songs, "Cover only", and the
run that ties a playlist's songs together."""
from __future__ import annotations

import hashlib
import os
import re
import time
import urllib.request
from dataclasses import dataclass
from types import SimpleNamespace
from pathlib import Path
from typing import TYPE_CHECKING


from ..core import errors, loudness
from ..core.components import ytdlp_speed_args
from ..core.jobs import Job, JobState, ThreadJob
from ..core.paths import CACHE_DIR
from ..core.process import ProcessRunner
from ..core.tasks import run_in_thread
from ..music import enrich, lyrics, tagging
from ..music.model import UA, Collection, TrackMeta, safe_name
from ..music.sources import GOOD_MATCH, Candidate, SearchSettings, find
from .ytdlp_options import friendly_error, split_args

if TYPE_CHECKING:  # only for the type: music_base imports this file
    from .music_base import MusicLinkModule


FORMATS = [("Best quality (original, no conversion)", "best"),
           ("M4A / AAC (plays everywhere, mostly no conversion)", "m4a"),
           ("MP3 (converted, for old devices)", "mp3"),
           ("Cover only (JPG)", "cover")]


FILENAMES = [("Artist - Title", "{artist} - {title}"), ("Title - Artist", "{title} - {artist}"),
             ("Title", "{title}")]


SOUNDCLOUD = [("Off", "off"), ("Only if YouTube has no good match", "fallback"),
              ("Always compare", "always")]


AUDIO_EXTS = (".opus", ".m4a", ".mp3", ".ogg", ".flac", ".wav", ".webm", ".aac")


# files that count as "already downloaded" for each format (an MP3 is never the original)
FORMAT_EXTS = {"m4a": (".m4a",), "mp3": (".mp3",),
               "best": tuple(e for e in AUDIO_EXTS if e not in (".mp3", ".wav"))}


def songs(n: int) -> str:
    return f"{n} song" + ("" if n == 1 else "s")


MAX_PATH = 250  # Windows' 260 characters, less room for the extension and " (2)"


def shrink_cover(data: bytes, max_px: int) -> bytes:
    """The picture at most ``max_px`` wide/high as a JPEG (quality 92); unchanged if it is smaller already or
    can't be read. Only when asked for (setting "Cover size"): the original is the default."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage
    img = QImage()
    if not img.loadFromData(data) or max(img.width(), img.height()) <= max_px:
        return data
    img = img.scaled(max_px, max_px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    buf = QByteArray()
    dev = QBuffer(buf)
    dev.open(QIODevice.WriteOnly)
    img.save(dev, "JPG", 92)
    dev.close()
    return bytes(buf) or data


def name_limit(folder: Path, longest: int = 150) -> int:
    """How long a file name in ``folder`` may be so the whole path stays under Windows' limit (a deep folder and
    a long album name made os.replace fail with a puzzling "Couldn't finish the file")."""
    return max(40, min(longest, MAX_PATH - len(str(folder)) - 1))


@dataclass
class MusicOptions:
    fmt: str = "best"
    search: SearchSettings = None  # type: ignore[assignment]
    sync: bool = False  # a synced link: songs that exist are always skipped (else every sync loads it all again)

    def label(self) -> str:
        return {"best": "Best quality", "m4a": "M4A", "mp3": "MP3", "cover": "Cover"}.get(self.fmt, self.fmt)


class CollectionRun:
    """All jobs of one link (album/playlist): folder + writing the .m3u8 at the end."""

    def __init__(self, module: "MusicLinkModule", col: Collection, folder: Path, write_m3u: bool) -> None:
        self.module, self.col, self.folder, self.write_m3u = module, col, folder, write_m3u
        self.jobs: list[Job | None] = [None] * len(col.tracks)
        self.reported = False
        self.synced = False  # a synced link's run (set by the module): only new songs are reported
        self.started = time.time()  # files written since then belong to this run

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
        if self.synced:  # a sync: only what's new counts, and nothing new says nothing
            new = [j for j in done if not getattr(j, "existed", False)]
            if not new and not failed:
                return
            text = ("Saved" if new else "Nothing new") + (
                f" · {len(failed)} failed" if failed else "")
            title = f"{songs(len(new)).replace('song', 'new song', 1)} from {self.col.name}" if new \
                else f"{self.col.kind_label}: {self.col.name}"
            self.module.ctx.notify.emit(title, text, "warning" if failed else "success")
            done = new
        else:
            text = f"{len(done)} of {songs(len(self.jobs))} downloaded" + (f", {len(failed)} failed" if failed else "")
            self.module.ctx.notify.emit(f"{self.col.kind_label} done: {self.col.name}", text,
                                        "warning" if failed else "success")
        self.module.ctx.history.record_job(SimpleNamespace(
            module_id=self.module.id, title=f"{self.col.kind_label}: {self.col.name}",
            state=JobState.DONE if done else JobState.FAILED, detail=text,
            outputs=[self.folder], log=(failed or done)[0].log))

    def _write_m3u(self, files: list[Path]) -> None:
        def one_line(t: str) -> str:  # names come from the service: a line break would add an entry
            return re.sub(r"[\x00-\x1f\x7f]+", " ", t or "")
        lines = ["#EXTM3U", f"#PLAYLIST:{one_line(self.col.name)}"]
        for j, f in ((j, j.main_output) for j in self.jobs if j and j.main_output in files):
            lines.append(f"#EXTINF:{int(j.meta.duration)},{one_line(j.meta.artist)} - {one_line(j.meta.title)}")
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
        self.accent = module.accent  # the card in the Download tab's list takes its service's color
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
        self._fid = ""  # format yt-dlp picked in this attempt
        self._skip_formats: set[str] = set()  # formats of the chosen version whose server couldn't be reached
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

    def _usable(self, c: Candidate) -> bool:
        """A good match, a link of the user's own, or the version they picked themselves."""
        return c.score >= GOOD_MATCH or c.source == "custom" or c is self.forced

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
        return safe_name(name, name_limit(self.folder))

    def existing(self) -> Path | None:
        """The file of this song in the chosen format – another format doesn't count."""
        base = self.folder / self.final_name()
        for ext in FORMAT_EXTS.get(self.opts.fmt, AUDIO_EXTS):
            p = base.with_name(base.name + ext)
            if p.exists():
                return p
        return None

    # ---------------------------------------------------------------- phase 1: find + infos (thread)
    def _start(self) -> None:
        self.update(None, "Reading song info …")
        run_in_thread(self._prepare, self.guarded(self._prepared), self.fail_error)

    def _site(self) -> str:
        """The source the last error came from, for its message ("SoundCloud changed something …")."""
        c = self.chosen
        return "SoundCloud" if c is not None and c.source == "soundcloud" else "YouTube"

    def skips_existing(self) -> bool:
        """Is a song that already exists skipped? Per the setting, and always for a synced link."""
        return (bool(self.module.s("skip_existing")) or bool(getattr(self.opts, "sync", False))) \
            and not self.forced and not self.replaces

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
        if self.skips_existing():
            ex = self.existing()
            if ex:
                self.outputs.append(ex)
                self.existed = True  # a sync reports only what's new
                return "exists"

        if not self.candidates:
            self.update_from_thread(None, "Searching for matching version …")
            self.log.section("Search")
            ytdlp = self.module.ctx.components.get("ytdlp").locate()
            self.candidates = find(m, ytdlp, self.opts.search, log, lambda: self.cancel_requested)
        if self.cancel_requested:
            return "canceled"

        good = [c for c in self.candidates if self._usable(c)]
        if not good:
            return "nomatch"
        self.log.section("Info")
        self.update_from_thread(None, "Fetching album info …")
        hint = good[0].album if good[0].source == "ytmusic" else ""
        enrich.enrich(m, hint, log)
        for url in full_size(m.cover_url) if m.cover_url else []:  # the original size, else the one given
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    self.cover = r.read()
                break
            except Exception as e:  # noqa: BLE001
                log(f"Cover not loaded ({url}): {e}")
        limit = int(self.module.s("cover_size") or 0)  # 0 = the original, as the service has it (the default)
        if self.cover and limit:
            smaller = shrink_cover(self.cover, limit)
            if smaller is not self.cover:
                log(f"Cover made smaller: {len(self.cover) // 1024} KB -> {len(smaller) // 1024} KB")
                self.cover = smaller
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
        good = [c for c in self.candidates if self._usable(c) and c not in self.attempts]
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
                try:
                    return find(self.meta, ytdlp, wider, self.log.write, lambda: self.cancel_requested,
                                exhaustive=True, skip=failed | {c.url for c in self.candidates})
                except Exception as e:  # noqa: BLE001 - the download error that got us here is the one to show
                    self.log.write(f"Wider search failed: {e}")
                    return []

            def done(found):
                if self.state.finished:
                    return
                self.candidates += found
                self._next_candidate()
            run_in_thread(work, done, self.fail_error)
            return
        if not good or len(self.attempts) >= limit:
            self.fail(friendly_error(self.last_error, self._site()) if self.last_error else "Download failed")
            return
        c = good[0]
        self.attempts.append(c)
        self.chosen = c
        self._skip_formats = set()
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
        # own per task: the same song twice in a list (or two lists at once) must not share a temp file
        tag = re.sub(r"\W", "", self.meta.source_id or "")[:24] + "-" + os.urandom(3).hex()
        self._tag = tag
        fmt = self.opts.fmt
        sel = c.format_selector
        if fmt == "m4a" and c.source in ("ytmusic", "youtube"):
            sel = "141/140/bestaudio[ext=m4a]/bestaudio/best"
        sel = without_formats(sel, self._skip_formats)
        args = ["--ignore-config", "--newline", "--no-colors", "--encoding", "utf-8", "--no-playlist",
                "--no-quiet", "--progress", "--force-overwrites", "--cache-dir", str(CACHE_DIR / "yt-dlp"),
                "--print", "before_dl:[HL:Q]%(format_id)s|%(acodec)s|%(abr)s",
                "--print", "after_move:[HL:F]%(filepath)s", "--no-mtime",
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
        args += ytdlp_speed_args()
        if c.source in ("ytmusic", "youtube") and (self.opts.search.premium or with_cookies):
            cookies = self._youtube_cookies()
            args += cookies
            self.used_cookies = bool(cookies)
        if mod.s("rate_limit"):
            args += ["--limit-rate", mod.s("rate_limit")]
        extra = (mod.s("extra_args") or "").strip()
        if extra:
            args += split_args(extra)
        args += ["--", c.url]

        self.log.section(f"Download from {c.source_label}")
        self.log.write(f"Chosen: {c.title} | {', '.join(c.artists)} | {c.duration:.0f} s | match {c.score:.0%} | {c.url}")
        self.runner = ProcessRunner(exe, args, cwd=self.folder, env={"DENO_DIR": str(CACHE_DIR / "deno")}, parent=self)
        self.log.write("Command: " + self.runner.command_line())
        self.runner.line.connect(self.guarded(self._on_line))
        self.runner.finished.connect(self.guarded(self._on_finished))
        self._tmp = None
        self.last_error = ""
        self._fid = ""
        self.update(0, f"Downloading from {c.source_label} …")
        self.runner.start()

    def _cancel(self) -> None:
        if self.runner:
            self.runner.kill(then=self._delete_temp)  # the half file is locked until yt-dlp is gone

    def _delete_temp(self) -> None:
        """".hl-<tag>.webm.part" & co.: hidden-looking names aren't hidden on Windows, players would list them."""
        tag = getattr(self, "_tag", "")
        if not tag:
            return
        for p in self.folder.glob(f".hl-{tag}.*"):
            try:
                p.unlink()
            except OSError:
                pass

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
        if self.last_error.strip() == "ERROR:":  # yt-dlp put the message on the next line
            self.last_error = "ERROR: " + line
        if line.startswith("[HL:Q]"):
            fid, acodec, abr = (line[6:].split("|") + ["", ""])[:3]
            self._fid = fid.strip()
            codec = {"opus": "Opus", "mp4a.40.2": "AAC", "mp4a.40.5": "AAC", "mp3": "MP3", "flac": "FLAC",
                     "vorbis": "Vorbis"}.get(acodec, acodec.split(".")[0].upper() if acodec not in ("", "NA", "none") else "")
            try:
                kb = f"{float(abr):.0f} kbit/s"
            except ValueError:
                kb = ""
            self.got_format = " ".join(x for x in (codec, kb) if x)
        elif line.startswith("[HL:F]"):
            p = Path(line[6:].strip())
            # only our own temp file: it gets moved, nothing else may be. Its name carries this attempt's random
            # tag, which no title can predict (so -P/-o in the extra arguments may put it elsewhere)
            if p.name.startswith(f".hl-{self._tag}."):
                self._tmp = p
        elif line.startswith("[ExtractAudio]"):
            self.update(92, "Preparing audio file …")
        elif line.startswith("ERROR:"):
            self.last_error = line

    def _on_finished(self, code: int) -> None:
        if self.state.finished:
            return
        if code != 0 or not self._tmp or not self._tmp.exists():
            self.log.write(f"Source failed: {self.chosen.source_label} – {self.last_error or code}")
            self._delete_temp()  # this attempt's ".hl-….part" (yt-dlp has exited): the next one gets a new name
            # age-restricted (often "explicit" songs): same version again with the YouTube cookies
            if (not self.used_cookies and self.chosen.source in ("ytmusic", "youtube")
                    and re.search(r"confirm your age|age-restricted|not a bot", self.last_error, re.I)
                    and self._youtube_cookies()):
                self.log.write("Age-restricted. Retrying with your YouTube sign-in …")
                self._download(self.chosen, with_cookies=True)
                return
            # the page loaded, but the server of this one format can't be found (YouTube sometimes hands out a
            # server name that doesn't exist): the same version in another format usually lives elsewhere
            if (self._fid and self._fid not in self._skip_formats and len(self._skip_formats) < 3
                    and re.search(r"Failed to resolve|getaddrinfo failed|Errno 1100[14]", self.last_error)):
                self._skip_formats.add(self._fid)
                self.log.write(f"The server for format {self._fid} can't be reached. Trying another format …")
                self._download(self.chosen, with_cookies=self.used_cookies)
                return
            self._next_candidate()
            return
        self._ffmpeg = self.module.ctx.components.get("ffmpeg").locate() if self.module.s("normalize") else None
        self.update(95, "Normalizing volume …" if self._ffmpeg else "Writing cover & tags …")
        run_in_thread(self._finish_file, self.guarded(self._done), lambda e: self.fail_error(e, "Couldn't finish the file"))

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
        n = 2
        while final.exists() and final not in self.replaces and self._written_now(final) \
                and not (self.meta.source_id and WRITTEN.get(_key(final)) == self.meta.source_id):
            # another song of this very run got the same name ("Artist - Title" twice): keep both. The same song
            # again (clicked twice, twice in a playlist) just replaces its copy, as before
            final = self.folder / f"{self.final_name()} ({n}){tmp.suffix.lower()}"
            n += 1
        lrc = final.with_suffix(".lrc")
        if self.module.s("lyrics") == "lrc" and self.lyrics[1]:
            try:
                lrc.write_text(self.lyrics[1] + "\n", encoding="utf-8")
                self.log.write(f"Synced lyrics: {lrc}")
            except OSError as e:
                self.log.write(f"Couldn't save the .lrc file: {e}")
        os.replace(tmp, final)  # first: if this fails, the old version must still be there
        WRITTEN[_key(final)] = self.meta.source_id
        for old in self.replaces:
            if old.exists() and old.resolve() != final.resolve():
                try:
                    old.unlink()
                    self.log.write(f"Old version deleted: {old}")
                except OSError:
                    pass
        return final

    def _written_now(self, p: Path) -> bool:
        """Written by this run (another song of the same list) – not a download from before."""
        since = self.run.started if self.run is not None else (self.started_at or 0)
        try:
            return p.stat().st_mtime >= since - 2
        except OSError:
            return False

    def _done(self, final: Path) -> None:
        if self.state.finished:
            return
        self.outputs = [final]
        c = self.chosen
        q = self.got_format or c.quality_label
        self.succeed(f"{c.source_label} · {q}" + (f" · {c.score:.0%} match" if c.source != "custom" else ""))

    def _end(self) -> None:
        self.cover = None  # the original-size picture (MBs): a 1000-song list must not keep 1000 of them
        super()._end()


def without_formats(sel: str, skip: set[str]) -> str:
    """A yt-dlp format selector that leaves out the given format ids: "774/251/140/bestaudio" without 251 is
    "774/140/bestaudio[format_id!=251]"."""
    if not skip:
        return sel
    no = "".join(f"[format_id!={f}]" for f in sorted(skip))
    parts = [p for p in sel.split("/") if p not in skip]
    return "/".join(p if p.isdigit() else p + no for p in parts)


# final file -> the song (source id) that wrote it in this session: same name, other song = keep both
WRITTEN: dict[str, str] = {}


def _key(p: Path) -> str:
    return os.path.normcase(os.path.abspath(p))


# ====================================================================== link -> list of songs
class ResolveJob(ThreadJob):
    def __init__(self, module: "MusicLinkModule", link: str, opts: MusicOptions) -> None:
        self.link, self.opts, self.module = link, opts, module
        super().__init__(module.id, f"Reading {module.service} link …", self._work, subtitle=link, icon="link")
        self.accent = module.accent
        self.is_maintenance = True
        self.col: Collection | None = None

    def _work(self, job) -> str:
        self.col = self.module.read_link(self.link)
        if not self.col.tracks:
            raise RuntimeError("No songs found.")
        self.quiet = True  # success: the songs themselves show up instead
        return songs(len(self.col.tracks))

    def clone(self) -> "Job | None":
        return ResolveJob(self.module, self.link, self.opts)


# ====================================================================== "Cover only"
def full_size(url: str) -> list[str]:
    """The cover in its original size first, the given one as the fallback. Web addresses only: the link comes
    from the service, and urllib would also open file:// and the like."""
    if not re.match(r"https?://", url or "", re.I):
        return []
    big = re.sub(r"/\d+x\d+bb\.(jpg|png|webp)$", "/3000x3000bb.jpg", url)  # Apple: up to the original size
    big = re.sub(r"/ab67616d0000(b273|1e02|4851)", "/ab67616d000082c1", big)  # Spotify: the original upload
    return [big, url] if big != url else [url]


class CoverJob(ThreadJob):
    """A link set to "Cover only": one .jpg per album instead of the songs (an album: just its cover)."""

    def __init__(self, module: "MusicLinkModule", col: Collection, folder: Path) -> None:
        self.module, self.col, self.folder = module, col, folder
        sub = f"Cover · {col.kind_label}" + (f" · {songs(len(col.tracks))}" if col.kind != "track" else "")
        super().__init__(module.id, col.name, self._work, subtitle=sub, icon="image")
        self.accent = module.accent

    def clone(self) -> "Job | None":
        return CoverJob(self.module, self.col, self.folder)

    def _covers(self) -> list[tuple[str, str]]:
        """(url, file name) per cover; songs of the same album share one."""
        col = self.col
        if col.kind == "album" and col.cover_url:
            return [(col.cover_url, f"{col.owner} - {col.name}" if col.owner else col.name)]
        missing = [t for t in col.tracks if not t.cover_url]
        if missing:  # e.g. Spotify playlists without own access: the cover comes with each song's details
            self.update_from_thread(None, "Reading song info …")
            from concurrent.futures import ThreadPoolExecutor

            def refine(t: TrackMeta) -> None:
                if not self.cancel_requested:
                    try:
                        self.module.refine(t)
                    except Exception as e:  # noqa: BLE001 - one song without cover never stops the others
                        self.log.write(f"{t.display}: {e}")
            with ThreadPoolExecutor(8) as pool:
                list(pool.map(refine, missing))
        out: dict[str, str] = {}
        for t in col.tracks:
            if t.cover_url and t.cover_url not in out:
                name = (f"{t.album_artist or t.main_artist} - {t.album}" if t.album and col.kind != "track"
                        else f"{t.main_artist} - {t.title}" if t.artists else t.title)
                out[t.cover_url] = name
        if not out and col.cover_url:
            out[col.cover_url] = col.name
        return list(out.items())

    def _work(self, job) -> str:
        covers = self._covers()
        if not covers:
            raise RuntimeError(f"{self.module.service} has no cover for this link.")
        self.folder.mkdir(parents=True, exist_ok=True)
        used: set[str] = set()
        seen: set[bytes] = set()  # the same picture under another address (Spotify: one per song)
        for i, (url, name) in enumerate(covers, 1):
            if self.cancel_requested:
                return "Canceled"
            self.update_from_thread(i / len(covers) * 100, "Saving cover …" + (f"  ({i}/{len(covers)})" if len(covers) > 1 else ""))
            data = b""
            for u in full_size(url):
                try:
                    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}), timeout=30) as r:
                        data = r.read()
                    self.log.write(f"{name}: {u}")
                    break
                except Exception as e:  # noqa: BLE001 - next size
                    self.log.write(f"{u}: {e}")
            if not data or hashlib.sha1(data).digest() in seen:
                continue
            seen.add(hashlib.sha1(data).digest())
            ext = ".png" if data[:4] == b"\x89PNG" else ".jpg"
            base = safe_name(name, 150) or "Cover"
            stem, n = base, 2
            while stem.lower() in used:  # two albums with the same name in one playlist
                stem, n = f"{base} ({n})", n + 1
            used.add(stem.lower())
            p = self.folder / (stem + ext)
            p.write_bytes(data)
            self.outputs.append(p)
        if not self.outputs:
            raise RuntimeError("Couldn't load the cover. Check the connection and try again.")
        n = len(self.outputs)
        return "Saved" + (f" ({n} files)" if n > 1 else "")
