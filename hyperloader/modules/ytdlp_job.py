"""One yt-dlp download as a job: runs yt-dlp, reads its progress, finds the files it wrote, cleans up."""
from __future__ import annotations

import json
import os
import re
import time
from glob import escape as glob_escape
from pathlib import Path
from typing import TYPE_CHECKING

from ..core import loudness, subtitles, sync
from ..core.history import url_key
from ..core.jobs import Job
from ..core.paths import CACHE_DIR, output_root
from ..core.process import ProcessRunner
from ..core.tasks import run_in_thread
from .ytdlp_info import base_lang, human_size, language_name
from .ytdlp_options import (
    DownloadOptions, SUB_PART, THUMB_EXTS, UNMERGED_RE, download_variant, friendly_error, needs_sign_in,
    output_roots,
)

if TYPE_CHECKING:  # only for the type: ytdlp_base imports this file
    from .ytdlp_base import YtDlpModule


SIDE_EXTS = {".vtt", ".srt", ".ass", ".ssa", ".ttml", ".srv1", ".srv2", ".srv3", ".json3", ".lrc"}
MAX_DOWNLOADS_REACHED = 101  # yt-dlp's exit code when --max-downloads stopped it
PARALLEL_PROGRESS = re.compile(r"(\d+): \[HL:P\]")  # a progress line of one of several streams at once
MERGE_EXTS = (".mp4", ".mkv", ".webm", ".m4a", ".mp3", ".opus", ".ogg", ".flac")  # what a merge/convert may write


def _number(text: str) -> float:
    try:
        return max(0.0, float(text.strip()))
    except ValueError:  # "NA"
        return 0.0


def _clock(secs: float) -> str:
    """1:02:03 / 4:05 - how long a live recording runs."""
    s = int(secs)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def new_items_toast(n: int, mode: str, title: str, warning: str = "") -> tuple[str, str]:
    """The message after a sync that found something: "3 new videos from <channel>"."""
    noun = ("video" if n == 1 else "videos") if mode == "video" else ("track" if n == 1 else "tracks")
    return f"{n} new {noun} from {title}", "Saved" + (f" · {warning}" if warning else "")


# ====================================================================== job
class YtDlpJob(Job):
    kind_icon = "download"
    retryable = True

    def __init__(self, module: "YtDlpModule", url: str, opts: DownloadOptions) -> None:
        summary = opts.summary()
        if opts.mode == "thumbnail" and not module.supports_video:
            summary = summary.replace("Thumbnail", "Cover", 1)
        super().__init__(module.id, url, summary)
        self.module, self.url, self.opts = module, url, opts
        self.accent = module.accent  # the card in the Download tab's list takes its site's color
        self.kind_icon = {"audio": "audio", "subtitles": "subtitles", "thumbnail": "image"}.get(opts.mode, "video")
        self.runner: ProcessRunner | None = None
        self.used_cookies = False
        self.last_error = ""
        self.item_errors: list[str] = []  # one "ERROR:" line per item yt-dlp skipped (private, removed ...)
        self.item_idx, self.item_total = 1, 1
        self.items_seen = 0  # "only the newest N": items started so far
        self.items_saved = 0  # videos (or songs) finished - a video split by chapters is still one
        self.live = False  # recording a live stream (no percent: time and size instead)
        self._parallel: dict[str, tuple[float, float]] = {}  # stream number -> (bytes, seconds), see _on_progress
        self.keep_partials = False  # stopped because the app closes: half-loaded files stay for "Continue"
        self.stream_idx, self.stream_total = 0, 1
        self.sub_files: list[Path] = []  # raw subtitle files written by yt-dlp
        self.thumb_files: list[Path] = []  # "thumbnail" mode: pictures written by yt-dlp (before the .jpg conversion)
        self.streams: list[Path] = []  # "[download] Destination:" files (cleaned up when canceled)
        self.chapter_files: list[Path] = []  # "split by chapters": parts of the item being processed
        self.split_sources: list[Path] = []  # full files that were split (deleted at the end)
        self.part_tag = f"{SUB_PART}-{os.urandom(3).hex()}"  # own raw file name, jobs may run in parallel
        self.source, self.variant = url_key(url), download_variant(opts)  # "already downloaded?" (history)

    def clone(self) -> "Job":
        return YtDlpJob(self.module, self.url, self.opts)

    @property
    def out_dir(self) -> Path:
        return self.module.ctx.settings.get_path(self.module.folder_key(self.opts.mode)) or output_root()

    def _start(self) -> None:
        cookies = self.module.cookie_args(force=False)
        self._run(cookies)

    def _run(self, cookie_args: list[str]) -> None:
        exe = self.module.ctx.components.get("ytdlp").locate()
        if not exe:
            self.fail("yt-dlp was not found (Settings › Updates).")
            return
        args = self.module.build_args(self.url, self.opts, self.out_dir, self.part_tag)
        args[-2:-2] = cookie_args  # options must come before "-- <url>"
        self.used_cookies = bool(cookie_args)
        self.item_errors = []
        self.log.section(f"Download {'with cookies' if cookie_args else ''}".strip())
        self.log.write(f"URL: {self.url}")
        self.log.write(f"Target: {self.out_dir}")
        self.runner = ProcessRunner(exe, args, cwd=self.out_dir,
                                    env={"DENO_DIR": str(CACHE_DIR / "deno")}, parent=self)
        self.log.write("Command: " + self.runner.command_line())
        self.runner.line.connect(self.guarded(self._on_line))
        self.runner.finished.connect(self.guarded(self._on_finished))
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._root = Path(os.path.normpath(self.out_dir.absolute()))  # fixed for this run (see _ours)
        self._roots = [self._root, *output_roots(args, self._root)]
        self.update(None, "Loading video info …")
        self.runner.start()

    def _cancel(self) -> None:
        if self.keep_partials:  # the app closes: yt-dlp continues the .part files after a restart (modules/resume.py)
            if self.runner:
                self.runner.kill()
            return
        if self.runner:
            self.runner.kill(then=self._delete_partials)  # locked until yt-dlp and its FFmpeg are gone
        else:
            self._delete_partials()

    def _delete_partials(self) -> None:
        """What a canceled download leaves behind: half-written raw subtitles, yt-dlp's .part/.ytdl files and
        streams that were never merged ("Title.f137.mp4"). Only files this job announced; finished items stay."""
        junk: list[Path] = []
        for raw in self.sub_files:
            junk += [p for p in (raw, raw.with_suffix(".srt")) if self.part_tag in p.name]
        junk += [p for p in self.thumb_files if p.suffix.lower() != ".jpg"]  # not converted yet
        for dest in self.streams:
            unmerged = bool(UNMERGED_RE.search(dest.name))
            stem = UNMERGED_RE.sub("", dest.name) if unmerged else dest.stem  # "Title.f137.mp4" -> "Title"
            # a merge / embed / metadata step that was cut off writes "Title.temp.mp4" - never a result
            junk += [dest.with_name(f"{stem}.temp{ext}") for ext in {dest.suffix, *MERGE_EXTS}]
            junk.append(Path(f"{dest}.part.hlparallel"))  # our yt-dlp plugin's marker (hl_parallel_http.py)
            if not (unmerged or Path(f"{dest}.part").exists()):
                continue  # a finished file (e.g. an earlier video of the playlist)
            junk += [Path(f"{dest}.part"), Path(f"{dest}.ytdl")]
            if unmerged:
                junk.append(dest)
            junk += list(dest.parent.glob(glob_escape(dest.name) + ".part-Frag*"))
            base = UNMERGED_RE.sub("", dest.name) if unmerged else dest.stem
            junk += [dest.with_name(base + ext) for ext in THUMB_EXTS]  # fetched for embedding, never used
        for p in junk:
            if not self._written_now(p):
                continue  # e.g. the user's own "Title.jpg" saved earlier: never touched
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    def _written_now(self, p: Path) -> bool:
        """Was this file written while this task ran? Only those are ever cleaned up."""
        try:
            return p.stat().st_mtime >= (self.started_at or 0) - 2
        except OSError:
            return False

    # ---------------------------------------------------------------- output parsing
    def _on_line(self, line: str) -> None:
        if line.startswith("[HL:P]"):
            self._on_progress(line[6:])
            return
        m = PARALLEL_PROGRESS.match(line)
        if m:  # --live-from-start loads video and audio at once: "1: [HL:P]…", "2: [HL:P]…"
            self._on_progress(line[m.end():], m.group(1))
            return
        self.log.write(line)
        if self.last_error.strip() == "ERROR:":  # yt-dlp put the message on the next line
            self.last_error = "ERROR: " + line
            if self.item_errors and self.item_errors[-1].strip() == "ERROR:":
                self.item_errors[-1] = self.last_error
        if "cookies are no longer valid" in line and hasattr(self.module, "cookies_rejected"):
            self.module.cookies_rejected()  # YouTube rotated or revoked the sign-in
        if line.startswith("[HL:T]"):
            try:
                info = json.loads(line[6:])
            except ValueError:
                return
            idx, total, fmt = str(info.get("playlist_index") or ""), str(info.get("n_entries") or ""), \
                str(info.get("format_id") or "")
            pl_title, title = str(info.get("playlist_title") or ""), str(info.get("title") or "")
            self.live = info.get("live_status") in ("is_live", "is_upcoming")  # a recording: no percent, no end
            self.item_idx = int(idx) if idx.isdigit() else 1
            self.item_total = int(total) if total.isdigit() else 1
            if self.opts.latest and self.item_total > 1:  # "only N": count what is fetched, not the list
                self.items_seen += 1
                self.item_total = min(self.item_total, self.opts.latest)
                self.item_idx = min(self.items_seen, self.item_total)
            self.stream_idx, self.stream_total = 0, fmt.count("+") + 1
            self._parallel = {}
            if self.opts.mode == "subtitles":
                self.stream_total = 1
            if self.opts.playlist and pl_title:
                self.title = pl_title
                self.subtitle = f"{self.opts.summary()} · {title}"
            else:
                self.title = title or self.title
            self.update(self._overall(0), "Starting download …")
        elif line.startswith("[HL:F]"):
            if self.opts.mode == "thumbnail":
                return  # the video's path (never written); the pictures are collected below
            p = self._ours(line[6:])
            if p is None:
                return
            if self.chapter_files:  # split: the parts are the result, the full file goes away
                self.split_sources.append(p)
                self.outputs += [c for c in self.chapter_files if c not in self.outputs]
                self.chapter_files = []
            elif p not in self.outputs:
                self.outputs.append(p)
            self.items_saved += 1
        elif line.startswith("[SplitChapters] Chapter") and "Destination:" in line:
            p = self._ours(line.split("Destination:", 1)[1])
            if p is not None:
                self.chapter_files.append(p)
            self.update(None, f"Splitting chapters … {len(self.chapter_files)}" + self._item_suffix())
        elif line.startswith("[info] Writing video subtitles to:"):
            p = self._ours(line.split(":", 1)[1])
            if p is not None:
                self.sub_files.append(p)
            self.update(None, "Downloading subtitles …" + self._item_suffix())
        elif line.startswith("[info] Writing video thumbnail") and " to: " in line:
            p = self._ours(line.split(" to: ", 1)[1])
            if p is not None:
                self.thumb_files.append(p)
            self.update(self._overall(100), ("Saving thumbnail …" if self.module.supports_video else "Saving cover …")
                        + self._item_suffix())
        elif line.startswith("[SubtitlesConvertor]"):
            self.update(None, "Converting subtitles …" + self._item_suffix())
        elif line.startswith("[download] Destination:"):
            p = self._ours(line.split("Destination:", 1)[1])
            if p is not None and p.suffix.lower() in SIDE_EXTS:
                return  # a subtitle (embedded later) is no video/audio stream: the bar would start at 50 %
            self.stream_idx += 1
            if p is not None:
                self.streams.append(p)
        elif line.startswith("[wait]"):  # a scheduled stream: "Waiting for 01:23:45", "Remaining time …: 00:04:59"
            m = re.search(r"\d+:\d\d(?::\d\d)?", line)
            self.update(None, "Waiting for the live stream to start" + (f" · {m.group(0)} left" if m else " …"))
        elif "has already been downloaded" in line:
            self.update(self._overall(100), "Already exists")
        elif line.startswith("ERROR:"):
            self.last_error = line
            self.item_errors.append(line)
        else:
            for tag, text in (("[Merger]", "Merging video and audio …"),
                              ("[ExtractAudio]", "Converting audio …"),
                              ("[VideoConvertor]", "Converting video …"),
                              ("[EmbedThumbnail]", "Embedding thumbnail …"),
                              ("[Metadata]", "Writing metadata …"),
                              ("[ModifyChapters]", "Removing segments …"),
                              ("[SponsorBlock]", "Querying SponsorBlock …"),
                              ("[EmbedSubtitle]", "Embedding subtitles …"),
                              ("[FixupM3u8]", "Repairing container …"),
                              ("[download] Downloading item", None)):
                if line.startswith(tag):
                    if text:
                        self.update(None, text + self._item_suffix())
                    break

    def _ours(self, raw: str) -> Path | None:
        """A path from yt-dlp's output, accepted only inside this job's folder: these paths get deleted,
        converted and opened, so nothing may point them elsewhere. Checked as text – touching a network path
        to resolve it would already connect to it."""
        p = Path(raw.strip())
        if not raw.strip():
            return None
        p = Path(os.path.normpath(p if p.is_absolute() else self._root / p))
        if any(p.is_relative_to(r) for r in getattr(self, "_roots", [self._root])):
            return p
        self.log.write(f"Ignored, not in the target folder: {p}")
        return None

    def _item_suffix(self) -> str:
        return f"  ({self.item_idx}/{self.item_total})" if self.item_total > 1 else ""

    def _overall(self, stream_pct: float) -> float:
        s_idx = max(0, min(self.stream_idx, self.stream_total) - 1)
        item_frac = (s_idx + stream_pct / 100) / self.stream_total
        return min(100.0, ((self.item_idx - 1) + item_frac) / self.item_total * 100)

    def _on_progress(self, data: str, stream: str = "") -> None:
        pct, speed, eta, done, elapsed = (data.split("|") + [""] * 5)[:5]
        if stream:  # streams loaded side by side: the card shows them together
            self._parallel[stream] = (_number(done) or 0, _number(elapsed) or 0)
            done = str(sum(d for d, _ in self._parallel.values()))
            elapsed = str(max(e for _, e in self._parallel.values()))
            speed = ""  # one stream's speed would read as the whole
        speed = speed.strip() if speed.strip() and "Unknown" not in speed and speed.strip() != "NA" else ""
        try:
            p = float(pct.strip().rstrip("%"))
        except ValueError:
            p = None
        if self.live or p is None:  # a live stream (or a size the site doesn't tell): what is there so far
            parts = ["Recording live" if self.live else "Downloading"]
            secs = _number(elapsed)
            if self.live and secs:
                parts.append(_clock(secs))
            size = _number(done)
            if size:
                parts.append(human_size(size))
            if speed:
                parts.append(speed)
            self.update(None, " · ".join(parts) + self._item_suffix())
            return
        what = "Downloading"
        if self.stream_total > 1:
            what = "Downloading video" if self.stream_idx <= 1 else "Downloading audio"
        parts = [f"{what} · {p:.0f}%"]
        if speed:
            parts.append(speed)
        if eta.strip() and "Unknown" not in eta and eta.strip() != "NA":
            parts.append(f"{eta.strip()} left")
        self.update(self._overall(p), " · ".join(parts) + self._item_suffix())

    def _on_finished(self, code: int) -> None:
        if self.state.finished:  # canceled
            return
        if code == MAX_DOWNLOADS_REACHED and self.opts.latest:  # stopped after the N asked for: done
            self.log.write(f"Stopped after {self.opts.latest} as asked.")
            code = 1 if self.item_errors else 0  # unavailable items before that: done with a warning
        if code == 0 and self.opts.mode == "subtitles":
            self._finish_subtitles()
            return
        if code == 0 and self.opts.mode == "thumbnail":
            self._finish_thumbnails()
            return
        if code == 0:
            for full in self.split_sources:
                if full not in self.outputs and self._written_now(full):  # not a download from before
                    full.unlink(missing_ok=True)
            ff = self.module.ctx.components.get("ffmpeg").locate()
            files = [o for o in self.outputs if o.exists()]
            if self.opts.normalize and self.opts.mode == "audio" and ff and files:
                self.update(None, "Normalizing volume …")
                run_in_thread(lambda: self._normalize(ff, files), self.guarded(lambda _: self._complete()),
                              lambda e: self.fail_error(e, "Couldn't normalize the volume"))
                return
            self._complete()
            return
        partial = self._is_collection() and any(o.exists() for o in self.outputs)
        # automatic second try with cookies (age restriction, bot check ...). After a partial playlist only when
        # an item needed a sign-in: else it would just run the whole list again for the same private videos.
        if not self.used_cookies and self.module.cookies_on_error() and (
                not partial or any(needs_sign_in(e) for e in self.item_errors)):
            self.log.write("Retrying with cookies …")
            self.last_error = ""
            self._run(self.module.cookie_args(force=True))
            return
        if partial:  # a playlist with a few unavailable videos: what could be saved is saved
            self._complete(skipped=max(1, len(self.item_errors)))
            return
        self.fail(friendly_error(self.last_error or "yt-dlp exited with an error", self.module.title))

    def _is_collection(self) -> bool:
        """A playlist, channel or profile (several items), as opposed to one video."""
        return bool(self.opts.playlist or self.opts.sync_id or self.item_total > 1)

    def _normalize(self, ffmpeg: Path, files: list[Path]) -> None:
        """Worker thread: one file after the other; stops when the task is canceled."""
        for i, f in enumerate(files, 1):
            if self.state.finished:
                return
            if len(files) > 1:
                self.update_from_thread(i / len(files) * 100, f"Normalizing volume … ({i}/{len(files)})")
            self.log.write(f"{f.name}:")
            loudness.normalize(ffmpeg, f, self.log.write)

    def _complete(self, skipped: int = 0) -> None:
        """Done. ``skipped``: items yt-dlp couldn't get (private, removed ...) - done with a warning, and a synced
        link still counts as up to date (the next sync doesn't try them again and again)."""
        if self.state.finished:  # canceled while normalizing
            return
        n = len([o for o in self.outputs if o.exists()])
        warning = ""
        if skipped:
            reasons = sorted({friendly_error(e, self.module.title) for e in self.item_errors})
            warning = (f"{skipped} not available" if skipped > 1 else "1 not available") + (
                f" ({'; '.join(reasons[:2])})" if reasons else "")
            for e in self.item_errors:
                self.log.write(f"Skipped: {e}")
        if self.opts.sync_id:
            changes = {"last_sync": time.time()}
            if self.title != self.url:
                changes["title"] = self.title
            sync.update(self.opts.sync_id, **changes)
            if not n:  # nothing new: no toast, no history entry
                self.quiet = self.no_history = True
                self.succeed("Nothing new")
                return
            self.toast = new_items_toast(self.items_saved or n, self.opts.mode, self.title, warning)
            self.succeed(f"{n} new · saved to {self.out_dir.name}" + (f" · {warning}" if warning else ""), warning)
            return
        self.succeed("Saved" + (f" ({n} files)" if n > 1 else "") + (f" · {warning}" if warning else ""), warning)

    def _finish_subtitles(self) -> None:
        """yt-dlp wrote 'name.hl-part.<lang>.srt': clean it and save it as 'name.<lang>.<format>'."""
        for raw in self.sub_files:
            src = next((p for p in (raw, raw.with_suffix(".srt")) if p.is_file()), None)
            if src is None:
                continue
            name = src.name.replace(self.part_tag + ".", ".", 1)
            dst = src.with_name(name).with_suffix("." + self.opts.sub_format)
            try:
                out = subtitles.convert_file(src, self.opts.sub_format, dst)
            except (OSError, ValueError) as e:
                self.log.write(f"Could not convert {src.name}: {e}")
                continue
            self.log.write(f"Saved: {out}")
            if out not in self.outputs:
                self.outputs.append(out)
        n = len([o for o in self.outputs if o.exists()])
        if not n:
            lang = language_name(base_lang(self.opts.sub_lang)) if self.opts.sub_lang else ""
            self.fail(f"No {lang} subtitles for this video." if lang else "This video has no subtitles.")
            return
        self.succeed("Saved" + (f" ({n} files)" if n > 1 else ""))


    def _finish_thumbnails(self) -> None:
        """yt-dlp wrote 'name.webp' (or .jpg/.png) and converted it to 'name.jpg'."""
        for raw in self.thumb_files:
            jpg = raw.with_suffix(".jpg")
            out = jpg if jpg.is_file() else raw if raw.is_file() else None
            if out is not None and out not in self.outputs:
                self.outputs.append(out)
        n = len(self.outputs)
        if not n:
            self.fail("This video has no thumbnail." if self.module.supports_video else "This link has no cover.")
            return
        self.succeed("Saved" + (f" ({n} files)" if n > 1 else ""))
