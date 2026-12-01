"""Spotify tab: songs, albums and playlists from Spotify links.

Spotify's own audio is DRM protected, so it is never touched. Only the song list
(title, artist, album, cover ...) comes from Spotify; every song is then looked up
on DRM-free sources (YouTube Music, YouTube, SoundCloud), the best match in the
best available quality is downloaded with yt-dlp and tagged with the Spotify info.
The shared pipeline lives in ``hyperloader/music``.
"""
from __future__ import annotations

import os
import re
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

from ..core import theme as T
from ..core.jobs import Job, JobAction, JobState, ThreadJob
from ..core.module import ToolModule
from ..core.paths import CACHE_DIR, OUTPUT_DIR, open_in_explorer
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..core.tasks import run_in_thread
from ..core.theme import ACCENT_GREEN
from ..music import enrich, spotify, tagging
from ..music.model import UA, Collection, TrackMeta, safe_name
from ..music.sources import GOOD_MATCH, SOURCE_LABELS, Candidate, SearchSettings, find
from ..ui.job_list import JobList
from ..ui.widgets import Banner, Card, button, hbox, label, page_container, page_header
from .ytdlp_base import friendly_error

FORMATS = [("Beste Qualität (Original, ohne Umwandlung)", "best"),
           ("M4A / AAC (läuft überall, meist ohne Umwandlung)", "m4a"),
           ("MP3 (umgewandelt, für alte Geräte)", "mp3")]
FILENAMES = [("Künstler - Titel", "{artist} - {title}"), ("Titel - Künstler", "{title} - {artist}"),
             ("Titel", "{title}")]
SOUNDCLOUD = [("Aus", "off"), ("Nur wenn YouTube nichts Passendes hat", "fallback"),
              ("Immer vergleichen (langsamer, findet verlustfreie Originale)", "always")]
AUDIO_EXTS = (".opus", ".m4a", ".mp3", ".ogg", ".flac", ".wav", ".webm", ".aac")


@dataclass
class MusicOptions:
    fmt: str = "best"
    search: SearchSettings = None  # type: ignore[assignment]

    def label(self) -> str:
        return {"best": "Beste Qualität", "m4a": "M4A", "mp3": "MP3"}.get(self.fmt, self.fmt)


class CollectionRun:
    """All jobs of one link (album/playlist): folder + writing the .m3u8 at the end."""

    def __init__(self, module: "SpotifyModule", col: Collection, folder: Path, write_m3u: bool) -> None:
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
                self.module.ctx.notify.emit("Playlist-Datei", f"Konnte .m3u8 nicht schreiben: {e}", "warning")
        if self.reported or not (done or failed):  # later single retries / all canceled: no summary
            return
        self.reported = True
        text = f"{len(done)} von {len(self.jobs)} Songs geladen" + (f", {len(failed)} fehlgeschlagen" if failed else "")
        self.module.ctx.notify.emit(f"{self.col.kind_label} fertig: {self.col.name}", text,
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

    def __init__(self, module: "SpotifyModule", meta: TrackMeta, opts: MusicOptions, folder: Path,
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
        self.runner: ProcessRunner | None = None
        self.last_error = ""
        self.got_format = ""
        self._tmp: Path | None = None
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
        self.update(None, "Lese Song-Infos …")
        run_in_thread(self._prepare, self._prepared, lambda e: self.fail(str(e) or e.__class__.__name__))

    def _prepare(self) -> str:
        m, log = self.meta, self.log.write
        self.log.section("Song")
        log(f"Spotify: {m.display} ({m.duration:.0f} s) {m.source_url}")
        if m.source_id and not m.album_exact:
            try:  # exact artist list, cover and release date of this very song
                d = spotify.track_details(m.source_id)
                m.artists = d.artists or m.artists
                m.cover_url = m.cover_url or d.cover_url
                m.date = m.date or d.date
                self.title = m.display
            except Exception as e:  # noqa: BLE001
                log(f"Spotify-Details nicht verfügbar: {e}")
        elif m.source_id and not m.date:
            try:
                d = spotify.track_details(m.source_id)
                m.date = d.date
            except Exception:  # noqa: BLE001
                pass
        if self.module.s("skip_existing") and not self.forced and not self.replaces:
            ex = self.existing()
            if ex:
                self.outputs.append(ex)
                return "exists"

        if not self.candidates:
            self.update_from_thread(None, "Suche passende Version …")
            self.log.section("Suche")
            ytdlp = self.module.ctx.components.get("ytdlp").locate()
            self.candidates = find(m, ytdlp, self.opts.search, log, lambda: self.cancel_requested)
        if self.cancel_requested:
            return "canceled"

        good = [c for c in self.candidates if c.score >= GOOD_MATCH or c.source == "custom"]
        if not good:
            return "nomatch"
        self.log.section("Infos")
        self.update_from_thread(None, "Hole Album-Infos …")
        hint = good[0].album if good[0].source == "ytmusic" else ""
        enrich.enrich(m, hint, log)
        if m.cover_url:
            try:
                req = urllib.request.Request(m.cover_url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=20) as r:
                    self.cover = r.read()
            except Exception as e:  # noqa: BLE001
                log(f"Cover nicht geladen: {e}")
        return "ok"

    def _prepared(self, res: str) -> None:
        if self.state.finished:
            return
        if res == "exists":
            self.succeed("Bereits vorhanden – übersprungen")
        elif res == "nomatch":
            self.fail("Keine passende Version gefunden – über „Andere Version wählen …“ selbst aussuchen")
        elif res == "ok":
            self._next_candidate()

    # ---------------------------------------------------------------- phase 2: download (yt-dlp)
    def _next_candidate(self) -> None:
        good = [c for c in self.candidates if (c.score >= GOOD_MATCH or c.source == "custom") and c not in self.attempts]
        limit = 6 if self.extended else 3  # tries before / after the wider search
        if (not good or len(self.attempts) >= limit) and not self.extended and not self.forced:
            # the good versions failed (age restriction, DRM ...): look on the other sources too
            self.extended = True
            self.update(None, "Suche Ersatz auf anderen Quellen …")
            self.log.section("Suche auf weiteren Quellen")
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
            run_in_thread(work, done, lambda e: self.fail(str(e)))
            return
        if not good or len(self.attempts) >= limit:
            self.fail(friendly_error(self.last_error) if self.last_error else "Download fehlgeschlagen")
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
            self.fail("yt-dlp wurde nicht gefunden (Einstellungen › Komponenten).")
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

        self.log.section(f"Download von {c.source_label}")
        self.log.write(f"Gewählt: {c.title} | {', '.join(c.artists)} | {c.duration:.0f} s | Treffer {c.score:.0%} | {c.url}")
        self.runner = ProcessRunner(exe, args, cwd=self.folder, env={"DENO_DIR": str(CACHE_DIR / "deno")}, parent=self)
        self.log.write("Befehl: " + self.runner.command_line())
        self.runner.line.connect(self._on_line)
        self.runner.finished.connect(self._on_finished)
        self._tmp = None
        self.last_error = ""
        self.update(0, f"Lädt von {c.source_label} …")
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
            txt = f"Lädt von {self.chosen.source_label} · {p:.0f} %" + (f" · {sp}" if sp and "Unknown" not in sp and sp != "NA" else "")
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
            self.update(92, "Bereite Audiodatei vor …")
        elif line.startswith("ERROR:"):
            self.last_error = line

    def _on_finished(self, code: int) -> None:
        if self.state.finished:
            return
        if code != 0 or not self._tmp or not self._tmp.exists():
            self.log.write(f"Quelle fehlgeschlagen: {self.chosen.source_label} – {self.last_error or code}")
            # age-restricted (often "explicit" songs): same version again with the YouTube cookies
            if (not self.used_cookies and self.chosen.source in ("ytmusic", "youtube")
                    and re.search(r"confirm your age|age-restricted|not a bot", self.last_error, re.I)
                    and self._youtube_cookies()):
                self.log.write("Altersbeschränkt – neuer Versuch mit den YouTube-Cookies …")
                self._download(self.chosen, with_cookies=True)
                return
            self._next_candidate()
            return
        self.update(95, "Schreibe Cover & Infos …")
        run_in_thread(self._finish_file, self._done, lambda e: self.fail(f"Konnte Datei nicht fertigstellen: {e}"))

    # ---------------------------------------------------------------- phase 3: tags + final name (thread)
    def _finish_file(self) -> Path:
        tmp = self._tmp
        assert tmp is not None
        try:
            tagging.tag_file(tmp, self.meta, self.cover)
        except Exception as e:  # noqa: BLE001
            self.log.write(f"Tags konnten nicht geschrieben werden: {e}")
        final = self.folder / (self.final_name() + tmp.suffix.lower())
        for old in self.replaces:
            if old.exists() and old.resolve() != final.resolve():
                try:
                    old.unlink()
                    self.log.write(f"Alte Version gelöscht: {old}")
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
        self.succeed(f"{c.source_label} · {q}" + (f" · {c.score:.0%} Treffer" if c.source != "custom" else ""))


# ====================================================================== link -> list of songs
class ResolveJob(ThreadJob):
    def __init__(self, module: "SpotifyModule", link: str, opts: MusicOptions) -> None:
        self.link, self.opts, self.module = link, opts, module
        super().__init__(module.id, "Spotify-Link wird gelesen …", self._work, subtitle=link, icon="link")
        self.is_maintenance = True
        self.col: Collection | None = None

    def _work(self, job) -> str:
        self.col = spotify.read(self.link, self.module.s("client_id") or "", self.module.s("client_secret") or "")
        if not self.col.tracks:
            raise RuntimeError("Keine Songs gefunden (leer, privat oder nur Podcasts).")
        self.quiet = True  # success: the songs themselves show up instead
        return f"{len(self.col.tracks)} Songs"

    def clone(self) -> "Job | None":
        return ResolveJob(self.module, self.link, self.opts)


# ====================================================================== "choose another version"
class VersionDialog(QDialog):
    def __init__(self, parent: QWidget, job: MusicTrackJob) -> None:
        super().__init__(parent)
        self.job, self.result_cand = job, None
        self.setWindowTitle("Andere Version wählen")
        self.resize(900, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lay.addWidget(label(job.meta.display, "h2"))
        lay.addWidget(label(f"Spotify-Länge {int(job.meta.duration // 60)}:{int(job.meta.duration % 60):02d} · "
                            "Doppelklick lädt die Version. Bereits geladene Datei wird ersetzt.", "muted"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Quelle", "Titel", "Künstler", "Länge", "Qualität", "Treffer"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(False)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        cands = sorted(job.candidates, key=lambda c: (c is not job.chosen, -c.score))
        for c in cands:
            d = f"{int(c.duration // 60)}:{int(c.duration % 60):02d}" if c.duration else "–"
            it = QTreeWidgetItem([c.source_label, c.title, ", ".join(c.artists), d, c.quality_label,
                                  f"{c.score:.0%}" + (" · aktuell" if c is job.chosen else "")])
            it.setToolTip(1, c.url + ("\n" + ", ".join(c.reasons) if c.reasons else ""))
            it.setData(0, Qt.UserRole, c)
            self.tree.addTopLevelItem(it)
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.tree.itemDoubleClicked.connect(lambda *_: self._accept())
        lay.addWidget(self.tree, 1)
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("Oder eigenen Link einfügen: YouTube, SoundCloud, Bandcamp … (alles, was yt-dlp kann)")
        self.custom.setClearButtonEnabled(True)
        lay.addWidget(self.custom)
        lay.addLayout(hbox("stretch", button("Abbrechen", on_click=self.reject),
                           button("Diese Version laden", "download", "primary", on_click=self._accept)))
        T.theme.style_page(self, job.module.accent)

    def _accept(self) -> None:
        url = self.custom.text().strip()
        if url:
            if not re.match(r"https?://", url):
                QMessageBox.warning(self, "Ungültiger Link", "Bitte einen vollständigen Link (https://…) einfügen.")
                return
            self.result_cand = Candidate("custom", url, url, [], "", 0, quality_label="wie Quelle", score=1.0)
        else:
            it = self.tree.currentItem()
            if it is None:
                return
            self.result_cand = it.data(0, Qt.UserRole)
        self.accept()


# ====================================================================== module
class SpotifyModule(ToolModule):
    id = "spotify"
    title = "Spotify"
    icon = "album"
    accent = ACCENT_GREEN
    description = "Songs, Alben und Playlists von Spotify-Links – automatisch in bester verfügbarer Qualität."

    def settings_fields(self) -> list[Field]:
        return [
            Field("spotify.dir", "Ordner", "folder", section="Speicherorte",
                  default_factory=lambda: str(OUTPUT_DIR / "Spotify")),
            Field("spotify.subfolders", "Unterordner pro Album / Playlist", "bool", True, section="Speicherorte"),
            Field("spotify.filename", "Dateiname", "choice", "{artist} - {title}", choices=FILENAMES,
                  section="Speicherorte", help="Bei Alben kommt die Tracknummer davor."),
            Field("spotify.m3u", "Playlist-Datei (.m3u8) anlegen", "bool", True, section="Speicherorte",
                  help="Damit Musik-Player die Reihenfolge der Playlist kennen."),
            Field("spotify.format", "Format", "choice", "best", choices=FORMATS, section="Quellen & Qualität"),
            Field("spotify.src_ytmusic", "YouTube Music durchsuchen", "bool", True, section="Quellen & Qualität"),
            Field("spotify.src_youtube", "YouTube-Videos als Ausweichquelle", "bool", True, section="Quellen & Qualität"),
            Field("spotify.src_soundcloud", "SoundCloud", "choice", "fallback", choices=SOUNDCLOUD,
                  section="Quellen & Qualität"),
            Field("spotify.premium", "YouTube Premium nutzen", "bool", False, section="Quellen & Qualität",
                  help="Mit Premium-Konto bis 256 kbit/s statt ~130. Nutzt die Cookies aus den YouTube-Einstellungen."),
            Field("spotify.parallel", "Gleichzeitige Downloads", "int", 3, minimum=1, maximum=6, section="Downloads"),
            Field("spotify.skip_existing", "Bereits vorhandene Songs überspringen", "bool", True, section="Downloads",
                  help="Praktisch, um eine Playlist später nur um neue Songs zu ergänzen."),
            Field("spotify.clipboard", "Links aus der Zwischenablage vorschlagen", "bool", True, section="Downloads"),
            Field("spotify.rate_limit", "Max. Geschwindigkeit", "text", "", section="Downloads",
                  help="Leer = unbegrenzt. Beispiel: 5M (5 MB/s) oder 500K"),
            Field("spotify.client_id", "Client-ID", "text", "", section="Spotify-Zugang (optional)",
                  help="Nur für Playlists mit mehr als 100 Songs nötig: kostenlose App auf developer.spotify.com anlegen."),
            Field("spotify.client_secret", "Client-Secret", "secret", "", section="Spotify-Zugang (optional)"),
            Field("spotify.extra_args", "Zusätzliche yt-dlp-Argumente", "text", "", section="Erweitert"),
        ]

    def s(self, name: str, default=None):
        return self.ctx.settings.get(f"{self.id}.{name}", default)

    # ---------------------------------------------------------------- routing
    def extract_urls(self, text: str) -> list[str]:
        return [u.rstrip(").,;\"'") for u in spotify.URL_RE.findall(text or "")]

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
        return self.ctx.settings.get_path("spotify.dir") or OUTPUT_DIR / "Spotify"

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        q = self.make_queue(lambda: self.s("parallel") or 3)
        q.actions.append(JobAction("Andere Version wählen …", "list", self._choose_version,
                                   lambda j: isinstance(j, MusicTrackJob) and j.state.finished
                                   and j.state != JobState.CANCELED))
        q.job_finished.connect(self._on_job_finished)
        self._seen_clipboard: set[str] = set()

        page, lay = page_container()
        lay.addLayout(page_header(self.icon, "Spotify Downloader",
                                  "Songs, Alben & Playlists – automatisch in der besten verfügbaren Qualität"))

        card = Card(padding=18, spacing=14)
        self.url_edit = QLineEdit()
        self.url_edit.setProperty("size", "big")
        self.url_edit.setPlaceholderText("Spotify-Link einfügen: Song, Album, Playlist oder Künstler")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._submit)
        paste = button("Einfügen", "paste", on_click=self._paste, tooltip="Links aus der Zwischenablage einfügen", big=True)
        go = button("Herunterladen", "download", "primary", on_click=self._submit, big=True)
        card.add(hbox(self.url_edit, paste, go))

        self.fmt = QComboBox()
        for t, v in FORMATS:
            self.fmt.addItem(t, v)
        self.fmt.setMinimumWidth(330)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(self.s("format"))))
        self.fmt.currentIndexChanged.connect(lambda *_: self.ctx.settings.set("spotify.format", self.fmt.currentData()))
        self.src_btn = button("Quellen", "sliders")
        self.src_btn.setCheckable(True)
        self.src_btn.toggled.connect(lambda on: self.src_panel.setVisible(on))
        self.target = button("", "folder", kind="ghost", on_click=lambda: open_in_explorer(self.base_dir),
                             tooltip="Zielordner öffnen")
        card.add(hbox(self.fmt, self.src_btn, "stretch", self.target))

        # sources panel (bound to the same settings as the settings page)
        self.src_panel = QWidget()
        self.src_panel.setObjectName("Transparent")
        g = QGridLayout(self.src_panel)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        g.setVerticalSpacing(2)
        self._bool_boxes = {}
        for i, (key, text, tip) in enumerate([
                ("src_ytmusic", "YouTube Music", "Offizielle Audiospuren – fast alles da, Opus ~130 kbit/s"),
                ("src_youtube", "YouTube-Videos (Ausweichquelle)", "Wenn ein Song nicht auf YouTube Music ist"),
                ("premium", "YouTube-Premium-Cookies (bis 256 kbit/s)",
                 "Nur mit Premium-Konto. Nutzt die cookies.txt aus den YouTube-Einstellungen."),
                ("skip_existing", "Vorhandene überspringen", "Songs, die schon im Ordner liegen, nicht neu laden")]):
            cb = QCheckBox(text)
            cb.setToolTip(tip)
            cb.setChecked(bool(self.s(key)))
            cb.toggled.connect(lambda v, k=key: self.ctx.settings.set(f"spotify.{k}", v))
            self._bool_boxes[key] = cb
            g.addWidget(cb, i // 2, i % 2)
        self.sc = QComboBox()
        for t, v in SOUNDCLOUD:
            self.sc.addItem(t, v)
        self.sc.setCurrentIndex(max(0, self.sc.findData(self.s("src_soundcloud"))))
        self.sc.currentIndexChanged.connect(lambda *_: self.ctx.settings.set("spotify.src_soundcloud", self.sc.currentData()))
        g.addWidget(label("SoundCloud", "formlabel"), 2, 0)
        g.addLayout(hbox(self.sc, "stretch"), 2, 1)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        self.src_panel.setVisible(False)
        card.add(self.src_panel)
        lay.addWidget(card)

        self.clip_banner = Banner("", "info")
        self.clip_banner.setVisible(False)
        lay.addWidget(self.clip_banner)

        self.count_lbl = label("", "muted")
        lay.addLayout(hbox(label("Warteschlange", "h2"), self.count_lbl, "stretch",
                           button("Fertige entfernen", "clear", on_click=q.clear_finished),
                           button("Alle abbrechen", "cancel", on_click=self._cancel_all)))
        lay.addWidget(JobList(q, "album", "Noch nichts heruntergeladen",
                              "Füge oben einen Spotify-Link ein – Song, Album oder ganze Playlist."), 1)
        q.activity_changed.connect(lambda *_: self._update_count())
        q.job_removed.connect(lambda *_: self._update_count())
        self._update_count()
        self._sync_target()
        self.ctx.settings.changed.connect(self._on_setting)
        QGuiApplication.clipboard().dataChanged.connect(self._check_clipboard)
        return page

    def _on_setting(self, key: str, value) -> None:
        if not key.startswith("spotify.") or self._page is None:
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
        self.count_lbl.setText(f"{n} aktiv" if n else "")

    def _cancel_all(self) -> None:
        if self.queue.active and QMessageBox.question(
                self.page(), "Alle abbrechen", "Alle laufenden und wartenden Downloads abbrechen?") == QMessageBox.Yes:
            self.queue.cancel_all()

    # ---------------------------------------------------------------- actions
    def _paste(self) -> None:
        urls = self.extract_urls(QGuiApplication.clipboard().text())
        if urls:
            self.url_edit.setText(" ".join(urls))
            self.url_edit.setFocus()
        else:
            self.ctx.notify.emit("Kein Link gefunden", "In der Zwischenablage ist kein Spotify-Link.", "warning")

    def _submit(self) -> None:
        urls = self.extract_urls(self.url_edit.text())
        if not urls:
            self.ctx.notify.emit("Kein gültiger Link", "Bitte einen Spotify-Link einfügen (open.spotify.com/…).", "warning")
            return
        self.add_links(urls)
        self.url_edit.clear()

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
            self.ctx.notify.emit(f"{col.kind_label}: {col.name}", f"{len(col.tracks)} Songs in der Warteschlange", "info")
        if col.truncated:
            self.ctx.notify.emit(
                "Nur die ersten 100 Songs",
                "Ohne Spotify-Zugang liefert Spotify höchstens 100 Songs. Für längere Playlists Client-ID und "
                "Secret unter Einstellungen › Spotify eintragen.", "warning")

    def _choose_version(self, job: Job) -> None:
        if not isinstance(job, MusicTrackJob):
            return
        if not job.candidates:
            self.ctx.notify.emit("Keine Alternativen", "Für diesen Song wurde noch nicht gesucht.", "warning")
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
        b.set(f"Spotify-Link in der Zwischenablage: {short}" + (f"  (+{len(urls) - 1} weitere)" if len(urls) > 1 else ""), "info")
        b.clear_actions()
        b.add_action("Herunterladen", lambda: self.add_links(urls), kind="primary")
        b.add_action("Ins Feld", lambda: (self.url_edit.setText(" ".join(urls)), b.setVisible(False)))
        b.add_action("✕", lambda: b.setVisible(False), kind="ghost")
        b.setVisible(True)
