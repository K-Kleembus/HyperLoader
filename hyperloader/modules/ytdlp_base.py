"""Shared base for every site yt-dlp downloads from.

Sites have no page of their own: the Download tab (``download.py``) recognizes the link, shows the options and
hands the link to the site. A new site (SoundCloud, Twitch, Instagram ...) is a ~15 line subclass:

    class SoundCloudModule(YtDlpModule):
        id = "soundcloud"; title = "SoundCloud"; accent = Accent("#FF5500", "#FF8800")
        url_regex = r"soundcloud\\.com/"
        supports_video = False

Everything else - options, queue, cookies, logs, error messages - is shared.
Options that make no sense for a site are listed in ``hidden_options``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass, replace
from glob import escape as glob_escape
from pathlib import Path

from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QWidget

from ..core import errors, loudness, subtitles, sync
from ..core.components import ytdlp_speed_args
from ..core.history import url_key
from ..core.jobs import Job
from ..core.module import ToolModule
from ..core.paths import APP_DIR, CACHE_DIR, output_root
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..core.tasks import run_in_thread
from .ytdlp_info import base_lang, language_name

log = logging.getLogger("hyperloader.ytdlp")
URL_RE = re.compile(r"https?://\S+", re.I)

VIDEO_QUALITIES = [("Best quality", 0), ("2160p (4K)", 2160), ("1440p", 1440), ("1080p", 1080),
                   ("720p", 720), ("480p", 480), ("360p", 360)]
AUDIO_FORMATS = [("MP3", "mp3"), ("M4A (AAC)", "m4a"), ("Opus", "opus"), ("FLAC (lossless)", "flac"),
                 ("WAV (lossless)", "wav")]
AUDIO_QUALITIES = [("Best (VBR)", "0"), ("320 kbit/s", "320K"), ("192 kbit/s", "192K"), ("128 kbit/s", "128K")]
BROWSERS = [("Firefox", "firefox"), ("Chrome", "chrome"), ("Edge", "edge"), ("Brave", "brave"),
            ("Opera", "opera"), ("Vivaldi", "vivaldi")]

FRIENDLY_ERRORS = [
    (r"Sign in to confirm (your age|you.re not a bot)|age-restricted|inappropriate for some users",
     "Sign-in required (age restriction/bot check). Sign in or set a current cookies.txt "
     "(Settings › Download › {site})."),
    (r"Account authentication is required|only works when logged.in|empty media response|login required"
     r"|requires? (?:a )?(?:login|sign.?in)|Use --cookies",
     "{site} only shows this when you're signed in. Sign in to {site} in your browser and set "
     "“Use cookies” to “Always (read from browser)” (Settings › Download › {site})."),
    (r"Private video", "The video is private."),
    (r"Video unavailable|This video is not available|removed by the uploader", "The video is not available anymore."),
    (r"not available in your country|geo.?restrict", "The video is blocked in your country."),
    (r"members-only|Join this channel", "Channel members only."),
    (r"Unsupported URL", "This link is not supported."),
    (r"is not a valid URL", "Invalid link."),
    (r"HTTP Error 403|Requested format is not available|nsig extraction failed|Signature extraction failed",
     "{site} changed something. Update yt-dlp (Settings › Updates) and try again."),
    (r"ffmpeg not found|ffprobe and ffmpeg not found", "FFmpeg was not found (Settings › Updates)."),
    (r"Live event will begin|is upcoming", "The live stream hasn't started yet."),
]


def friendly_error(raw: str, site: str = "YouTube") -> str:
    for pattern, msg in FRIENDLY_ERRORS:
        if re.search(pattern, raw, re.I):
            return msg.replace("{site}", site)
    general = errors.match(raw)  # disk full, file in use, no permission, network …
    if general:
        return general
    raw = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?(\S+:\s*)?", "", raw).strip()
    return raw[:220] or "Unknown error (see log)"


def parse_time(text: str) -> str | None:
    """'1:23' / '01:02:03' / '83' -> normalized 'H:MM:SS' string, '' for empty, None for invalid."""
    text = text.strip()
    if not text:
        return ""
    if not re.fullmatch(r"\d+(:\d{1,2}){0,2}(\.\d+)?", text):
        return None
    return text


SUBTITLE_FORMATS = [("SRT file", "srt"), ("VTT file", "vtt"), ("Plain text", "txt")]
SUB_PART = ".hl-part"  # marks yt-dlp's raw subtitle file until it is cleaned and converted
THUMB_EXTS = (".webp", ".jpg", ".jpeg", ".png")
# "Title.f137.mp4", "Title.fhls-1080p.mp4": one stream, before video and audio are merged
UNMERGED_RE = re.compile(r"\.f(?:\d+|hls|dash|http)[\w-]*\.\w+$")
# offered as subtitle languages while no video is analyzed (e.g. for several links at once)
COMMON_LANGS = ["en", "de", "fr", "es", "it", "pt", "nl", "pl", "tr", "ru", "uk", "ja", "ko", "zh", "ar", "hi"]


def system_lang() -> str:
    return base_lang(QLocale.system().name()) or "en"


@dataclass
class DownloadOptions:
    mode: str = "video"            # video | audio | subtitles | thumbnail (the picture only, as a .jpg)
    video_quality: int = 0
    compat: bool = True            # H.264/AAC MP4 that plays everywhere
    audio_format: str = "mp3"
    audio_quality: str = "0"
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    embed_chapters: bool = True
    embed_subs: bool = False
    playlist: bool = False
    sponsorblock: bool = False
    clip_start: str = ""
    clip_end: str = ""
    audio_lang: str = ""           # audio track language ("" = the original)
    audio_name: str = ""
    sub_format: str = "srt"        # srt | vtt | txt
    sub_lang: str = ""             # yt-dlp subtitle key ("de", "en-orig") or a preferred language
    sub_kind: str = ""             # manual | auto | translated; "" = real subtitles, else auto captions
    sub_name: str = ""
    sync_id: str = ""              # a synced link: yt-dlp keeps an archive, only new items are downloaded
    normalize: bool = False        # audio: even out the volume afterwards (core/loudness.py)
    split_chapters: bool = False   # one file per chapter (in a folder named after the video)
    save_thumbnail: bool = False   # the thumbnail as a .jpg next to the file

    def summary(self) -> str:
        if self.mode == "thumbnail":
            return "Thumbnail · JPG" + (" · Playlist" if self.playlist else "")
        if self.mode == "subtitles":
            fmt = {v: t for t, v in SUBTITLE_FORMATS}.get(self.sub_format, self.sub_format)
            s = "Subtitles · " + fmt.replace(" file", "")
            if self.sub_name:
                s += f" · {self.sub_name}"
            return s + (" · Playlist" if self.playlist else "")
        if self.mode == "audio":
            s = dict(AUDIO_FORMATS).get(self.audio_format, self.audio_format).split(" ")[0]
            q = dict((v, k) for k, v in AUDIO_QUALITIES).get(self.audio_quality, "")
            if self.audio_format in ("mp3", "m4a", "opus") and self.audio_quality != "0":
                s += f" {q.split(' ')[0]}k"
        else:
            s = "MP4 " + (f"{self.video_quality}p" if self.video_quality else "best quality")
        if self.audio_lang:
            s += f" · {self.audio_name or self.audio_lang} audio"
        if self.clip_start or self.clip_end:
            s += f" · clip {self.clip_start or '0'}–{self.clip_end or 'end'}"
        elif self.split_chapters:
            s += " · by chapters"
        if self.normalize and self.mode == "audio":
            s += " · normalized"
        if self.playlist:
            s += " · Playlist"
        return s


_PATH_TYPES = ("home", "temp", "chapter", "subtitle", "thumbnail", "description", "infojson", "link",
               "pl_thumbnail", "pl_description", "pl_infojson", "pl_video", "annotation")


def output_roots(args: list[str], root: Path) -> list[Path]:
    """Folders the user's own settings send files to besides ``root``: an absolute "File name" template, or
    -P / -o in "Extra yt-dlp arguments". Files there are the download's own, so they count as ours."""
    found: list[Path] = []
    for flag, value in zip(args, args[1:]):
        if flag not in ("-P", "--paths", "-o", "--output"):
            continue
        m = re.match(r"^([a-z_]+):(?![\\/])", value)
        if m and m.group(1) in _PATH_TYPES:
            value = value[m.end():]
        if flag in ("-o", "--output"):
            value = os.path.dirname(value.split("%(", 1)[0])
        if not value:
            continue
        p = Path(value)
        p = Path(os.path.normpath(p if p.is_absolute() else root / p))
        if p == Path(p.anchor):  # "D:\Vids-%(uploader)s\…": a whole drive would count as the download's own
            continue
        found.append(p)
    return found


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
        self.item_idx, self.item_total = 1, 1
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
        self.log.write(line)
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
            self.item_idx = int(idx) if idx.isdigit() else 1
            self.item_total = int(total) if total.isdigit() else 1
            self.stream_idx, self.stream_total = 0, fmt.count("+") + 1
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
            self.stream_idx += 1
            p = self._ours(line.split("Destination:", 1)[1])
            if p is not None:
                self.streams.append(p)
        elif "has already been downloaded" in line:
            self.update(self._overall(100), "Already exists")
        elif line.startswith("ERROR:"):
            self.last_error = line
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

    def _on_progress(self, data: str) -> None:
        pct, speed, eta = (data.split("|") + ["", "", ""])[:3]
        try:
            p = float(pct.strip().rstrip("%"))
        except ValueError:
            return
        what = "Downloading"
        if self.stream_total > 1:
            what = "Downloading video" if self.stream_idx <= 1 else "Downloading audio"
        parts = [f"{what} · {p:.0f}%"]
        if speed.strip() and "Unknown" not in speed and speed.strip() != "NA":
            parts.append(speed.strip())
        if eta.strip() and "Unknown" not in eta and eta.strip() != "NA":
            parts.append(f"{eta.strip()} left")
        self.update(self._overall(p), " · ".join(parts) + self._item_suffix())

    def _on_finished(self, code: int) -> None:
        if self.state.finished:  # canceled
            return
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
        # automatic second try with cookies (age restriction, bot check ...)
        if not self.used_cookies and self.module.cookies_on_error():
            self.log.write("Retrying with cookies …")
            self.last_error = ""
            self._run(self.module.cookie_args(force=True))
            return
        self.fail(friendly_error(self.last_error or "yt-dlp exited with an error", self.module.title))

    def _normalize(self, ffmpeg: Path, files: list[Path]) -> None:
        """Worker thread: one file after the other; stops when the task is canceled."""
        for i, f in enumerate(files, 1):
            if self.state.finished:
                return
            if len(files) > 1:
                self.update_from_thread(i / len(files) * 100, f"Normalizing volume … ({i}/{len(files)})")
            self.log.write(f"{f.name}:")
            loudness.normalize(ffmpeg, f, self.log.write)

    def _complete(self) -> None:
        if self.state.finished:  # canceled while normalizing
            return
        n = len([o for o in self.outputs if o.exists()])
        if self.opts.sync_id:
            changes = {"last_sync": time.time()}
            if self.title != self.url:
                changes["title"] = self.title
            sync.update(self.opts.sync_id, **changes)
            if not n:  # nothing new: no toast, no history entry
                self.quiet = self.no_history = True
                self.succeed("Nothing new")
                return
            self.succeed(f"{n} new · saved to {self.out_dir.name}")
            return
        self.succeed(f"Saved to {self.out_dir.name}" + (f" ({n} files)" if n > 1 else ""))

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
        self.succeed(f"Saved to {self.out_dir.name}" + (f" ({n} files)" if n > 1 else ""))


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
        self.succeed(f"Saved to {self.out_dir.name}" + (f" ({n} files)" if n > 1 else ""))


def _plain(o: DownloadOptions) -> DownloadOptions:
    """Without the bookkeeping that doesn't change what gets downloaded (display names, sync id)."""
    return replace(o, sync_id="", sub_name="", audio_name="")


def download_variant(o: DownloadOptions) -> str:
    """What exactly was downloaded: the same link as audio, a clip or other subtitles is something new."""
    v = o.mode + (f"-{o.sub_lang}" if o.mode == "subtitles" else "")
    if o.clip_start or o.clip_end:
        v += f"-clip {o.clip_start}-{o.clip_end}"
    return v


def dir_key(mode: str) -> str:
    return {"audio": "audio_dir", "subtitles": "subs_dir"}.get(mode, "video_dir")


# ====================================================================== module
# option name on the Download tab -> field of DownloadOptions (see YtDlpModule.restrict)
OPTION_ATTRS = {"thumb": "embed_thumbnail", "thumbfile": "save_thumbnail", "meta": "embed_metadata",
                "chapters": "embed_chapters", "split": "split_chapters", "sponsor": "sponsorblock",
                "compat": "compat", "subs": "embed_subs", "normalize": "normalize", "playlist": "playlist"}


class YtDlpModule(ToolModule):
    """One site yt-dlp downloads from. The Download tab takes its links (``hub``); pinned, it has a tab of its own."""

    is_site = True
    view = None  # its own tab's page (DownloaderView), once opened
    icon = "download"
    url_regex = r"https?://"
    url_placeholder = "Paste a link …"
    supports_video = True
    page_title = "Downloader"
    page_subtitle = "Download video & audio"
    default_filename = "%(title)s.%(ext)s"
    # options hidden on this tab: thumb, meta, chapters, subs, compat, playlist, sponsor, clip
    hidden_options: tuple[str, ...] = ()
    # links matching this (e.g. a profile) always download all of it, into a subfolder
    collection_regex = ""
    # "maximum compatibility" wins over resolution (sites whose top resolution is only HEVC)
    compat_before_res = False

    @property
    def supports_subtitles(self) -> bool:
        return self.supports_video and "subs" not in self.hidden_options

    # ---------------------------------------------------------------- settings
    def settings_fields(self) -> list[Field]:
        p = self.id
        subs = [Field(f"{p}.subs_dir", "Subtitle folder", "folder", section="Save locations",
                      default_factory=lambda: str(output_root() / f"{self.title} Subtitles"))
                ] if self.supports_subtitles else []
        return [
            Field(f"{p}.video_dir", "Video folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / f"{self.title} Video")),
            Field(f"{p}.audio_dir", "Audio folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / f"{self.title} Audio")),
            *subs,
            Field(f"{p}.filename", "File name", "text", self.default_filename, section="Save locations",
                  help="yt-dlp output template"),
            Field(f"{p}.parallel", "Max parallel downloads", "int", 2, minimum=1, maximum=6, section="Downloads"),
            Field(f"{p}.rate_limit", "Max. download speed", "text", "", section="Downloads",
                  help="Empty = unlimited. Example: 5M (5 MB/s) or 500K"),
            Field(f"{p}.sub_langs", "Subtitle languages", "text", "de.*,en.*", section="Downloads",
                  help="Used by “Embed subtitles” in video downloads"),
            Field(f"{p}.cookies_mode", "Use cookies", "choice", "on_error", section="Cookies",
                  choices=[("Never", "never"), ("Only when a download fails", "on_error"),
                           ("Always (cookies.txt)", "always"), ("Always (read from browser)", "browser")],
                  help="Only needed for age-restricted/private videos. Firefox works most reliably."),
            Field(f"{p}.cookies_file", "cookies.txt", "file", section="Cookies",
                  default_factory=lambda: str(APP_DIR / "cookies.txt"), file_filter="Cookies (*.txt)"),
            Field(f"{p}.cookies_browser", "Browser for cookies", "choice", "firefox", choices=BROWSERS, section="Cookies"),
            Field(f"{p}.extra_args", "Extra yt-dlp arguments", "text", "", section="Advanced"),
        ]

    def s(self, name: str, default=None):
        return self.ctx.settings.get(f"{self.id}.{name}", default)

    # ---------------------------------------------------------------- cookies
    def _cookie_file(self) -> Path | None:
        p = self.ctx.settings.get_path(f"{self.id}.cookies_file")
        return p if p and p.is_file() else None

    def cookies_on_error(self) -> bool:
        mode = self.s("cookies_mode")
        return mode == "on_error" and self._cookie_file() is not None

    def cookie_args(self, force: bool) -> list[str]:
        mode = self.s("cookies_mode")
        if mode == "browser":
            return ["--cookies-from-browser", self.s("cookies_browser") or "firefox"]
        if mode == "always" or (force and mode == "on_error"):
            f = self._cookie_file()
            return ["--cookies", str(f)] if f else []
        return []

    # ---------------------------------------------------------------- command line
    def build_args(self, url: str, o: DownloadOptions, out_dir: Path, part_tag: str = SUB_PART) -> list[str]:
        comps = self.ctx.components
        template = self.s("filename") or self.default_filename
        collection = self.is_collection(url)
        if collection:
            template = "%(playlist_title)s/" + template
        elif o.playlist:
            template = "%(playlist_title|Playlist)s/%(playlist_index|0)02d - " + template
        subs_only = o.mode == "subtitles"
        if subs_only:  # raw file first, cleaned + converted when yt-dlp is done (see _finish_subtitles)
            template = (template.replace(".%(ext)s", part_tag + ".%(ext)s") if ".%(ext)s" in template
                        else template + part_tag)
        elif o.clip_start or o.clip_end:
            stamp = f"{o.clip_start or '0'}-{o.clip_end or 'end'}".replace(":", ".")
            template = template.replace(".%(ext)s", f" [{stamp}].%(ext)s")
        a = ["--ignore-config", "--newline", "--no-colors", "--encoding", "utf-8",
             "--no-quiet", "--progress", "--no-simulate",
             "--cache-dir", str(CACHE_DIR / "yt-dlp"),
             # JSON (j): a title is text from the site – escaped, a line break in it can't forge our own lines
             "--print", "before_dl:[HL:T]%(.{playlist_index,n_entries,format_id,playlist_title,title})j",
             "--print", "after_move:[HL:F]%(filepath)s",
             "--progress-template", "download:[HL:P]%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
             "-P", str(out_dir), "-o", template,
             "--no-mtime",  # files dated now: "written by this download" (cleanup, chapters) relies on it
             "--yes-playlist" if o.playlist or collection else "--no-playlist"]
        ff = comps.get("ffmpeg").locate()
        if ff:
            a += ["--ffmpeg-location", str(ff)]
        deno = comps.get("deno").locate()
        if deno:
            a += ["--js-runtimes", f"deno:{deno}"]
        a += ytdlp_speed_args()

        if o.mode == "thumbnail":  # the picture only: the best one the site has, as a .jpg
            a += ["--skip-download", "--write-thumbnail", "--convert-thumbnails", "jpg", "--force-overwrites",
                  "--no-write-playlist-metafiles"]
            a += self._extra_args()
            return a + ["--", url]

        # audio track: the chosen language, else the same language in another region, else the original
        langs = []
        if o.audio_lang:
            langs = [f"[language={o.audio_lang}]"]
            if base_lang(o.audio_lang) != o.audio_lang:
                langs.append(f"[language^={base_lang(o.audio_lang)}]")
        if subs_only:
            if o.sub_kind == "manual":
                a += ["--write-subs"]
            elif o.sub_kind:
                a += ["--write-auto-subs"]
            else:  # a preferred language: real subtitles if there are any, else auto captions
                a += ["--write-subs", "--write-auto-subs"]
            a += ["--skip-download", "--force-overwrites", "--sub-langs", o.sub_lang or system_lang(),
                  "--sub-format", "srt/vtt/best", "--convert-subs", "srt"]
            a += self._extra_args()
            return a + ["--", url]
        if o.mode == "audio":
            a += ["-f", "/".join([f"ba{x}" for x in langs] + ["bestaudio/best"]),
                  "-x", "--audio-format", o.audio_format]
            if o.audio_format in ("mp3", "m4a", "opus"):
                a += ["--audio-quality", o.audio_quality]
        else:
            sort = [f"res:{o.video_quality}"] if o.video_quality else ["res"]
            if o.compat:
                sort = ["vcodec:h264", *sort] if self.compat_before_res else sort + ["vcodec:h264"]
                sort += ["acodec:m4a"]
            a += ["-f", "/".join([f"bv*+ba{x}" for x in langs] + ["bv*+ba/b"]), "-S", ",".join(sort),
                  "--merge-output-format", "mp4"]
            if o.embed_subs:
                a += ["--embed-subs", "--sub-langs", self.s("sub_langs") or "de.*,en.*"]
        if o.embed_thumbnail and not (o.mode == "audio" and o.audio_format == "wav"):
            a += ["--embed-thumbnail"]
        if o.embed_metadata:
            a += ["--embed-metadata"]
        if o.embed_chapters:
            a += ["--embed-chapters"]
        if o.split_chapters and not (o.clip_start or o.clip_end):
            folder = template.rsplit("/", 1)[0] + "/" if "/" in template else ""
            a += ["--split-chapters", "-o", f"chapter:{folder}%(title)s/%(section_number)02d - %(section_title)s.%(ext)s"]
        if o.save_thumbnail:
            a += ["--write-thumbnail", "--convert-thumbnails", "jpg"]
        if o.sponsorblock:
            a += ["--sponsorblock-remove", "sponsor,selfpromo,interaction"]
        if o.sync_id:
            a += ["--download-archive", str(sync.archive(o.sync_id))]
        if o.clip_start or o.clip_end:
            a += ["--download-sections", f"*{o.clip_start or '0'}-{o.clip_end or 'inf'}", "--force-keyframes-at-cuts"]
        a += self._extra_args()
        return a + ["--", url]

    def _extra_args(self) -> list[str]:
        a = ["--limit-rate", self.s("rate_limit")] if self.s("rate_limit") else []
        extra = (self.s("extra_args") or "").strip()
        if extra:
            import shlex
            a += shlex.split(extra, posix=False)
        return a

    # ---------------------------------------------------------------- options for this site
    def option_hidden(self, name: str) -> bool:
        """Hidden for this site – "split" goes with "chapters", "thumbfile" with "thumb"."""
        parent = {"split": "chapters", "thumbfile": "thumb"}.get(name, name)
        return name in self.hidden_options or parent in self.hidden_options

    def modes(self) -> list[str]:
        if not self.supports_video:
            return ["audio", "thumbnail"]
        return ["video", "audio"] + (["subtitles"] if self.supports_subtitles else []) + ["thumbnail"]

    def folder_key(self, mode: str) -> str:
        """Where a mode saves: the picture goes with the videos (audio-only sites: with the audio)."""
        if mode == "thumbnail" and not self.supports_video:
            mode = "audio"
        return f"{self.id}.{dir_key(mode)}"

    def restrict(self, o: DownloadOptions) -> DownloadOptions:
        """The options as this site can use them: what it can't do is switched off (the choice itself is kept on
        the Download tab, so the next link of another site gets it again)."""
        o = replace(o)
        if o.mode not in self.modes():
            o.mode = self.modes()[0]
        for name, attr in OPTION_ATTRS.items():
            if self.option_hidden(name):
                setattr(o, attr, False)
        if self.option_hidden("clip") or o.mode in ("subtitles", "thumbnail"):
            o.clip_start = o.clip_end = ""
        return o

    def is_collection(self, url: str) -> bool:
        return bool(self.collection_regex and re.search(self.collection_regex, url, re.I))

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

    def receive_text(self, text: str) -> bool:
        urls = self.extract_urls(text)
        if urls:
            self.add_urls(urls)
            return True
        return False

    def extract_urls(self, text: str) -> list[str]:
        return [u.rstrip(").,;\"'") for u in URL_RE.findall(text or "") if re.search(self.url_regex, u, re.I)]

    def claims_url(self, url: str) -> bool:
        return bool(re.search(self.url_regex, url, re.I))

    # ---------------------------------------------------------------- synced links
    @property
    def supports_sync(self) -> bool:  # playlists/channels/profiles exist on this site
        return "playlist" not in self.hidden_options or bool(self.collection_regex)

    def keep_in_sync(self, url: str, o: DownloadOptions, title: str = "") -> None:
        """Remember the link and download it now; later syncs only fetch what's new."""
        keep = {k: v for k, v in asdict(o).items() if k not in ("clip_start", "clip_end", "sync_id", "sub_lang",
                                                                 "sub_kind", "sub_name", "audio_lang", "audio_name")}
        item = sync.add(self.id, url, title or url, keep)
        self.sync_item(item)

    def sync_item(self, item: dict) -> None:
        if any(getattr(getattr(j, "opts", None), "sync_id", "") == item["id"] for j in self.lane_jobs()):
            return  # still running (e.g. "Sync now" during the sync on start): two runs would write the same files
        raw = item.get("options") or {}
        o = DownloadOptions(**{k: v for k, v in raw.items() if k in DownloadOptions.__dataclass_fields__})
        o = replace(o, playlist=True, sync_id=item["id"], clip_start="", clip_end="")
        self.add_urls([item["url"]], o)

    def in_queue(self, url: str, o: DownloadOptions) -> bool:
        """The same link, downloaded the same way, is already waiting or running (double click, Enter + click):
        a second run would write the very same files at the same time."""
        key = url_key(url)  # same options in every respect (playlist, format, quality, …): else it's another file

        def same(a) -> bool:  # a sync run counts whatever its options: it writes into the same folder
            return a is not None and (bool(a.sync_id) or _plain(a) == _plain(o))
        return any(getattr(j, "source", None) == key and same(getattr(j, "opts", None)) and not j.state.finished
                   for j in self.lane_jobs())

    def downloaded_before(self, urls: list[str], o: DownloadOptions) -> dict[str, object]:
        """Single videos that were downloaded the same way before and whose files still exist."""
        if o.playlist or not self.ctx.settings.get("general.warn_duplicates"):
            return {}
        out = {}
        for u in urls:
            if self.is_collection(u):
                continue
            e = self.ctx.history.find(url_key(u), download_variant(o))
            if e is not None:
                out[u] = e
        return out

    def add_urls(self, urls: list[str], opts: DownloadOptions | None = None) -> None:
        """Queue downloads (``opts`` None: the options shown on the Download tab, as this site can use them)."""
        hub = self.hub
        hub.page()  # makes sure the queue exists
        o = self.restrict(opts if opts is not None else hub.video_options(self))
        for u in urls:
            hub.queue.add(YtDlpJob(self, u, o))
