"""Shared base for every yt-dlp powered downloader tab.

A new downloader (SoundCloud, Twitch, Instagram ...) is a ~15 line subclass:

    class SoundCloudModule(YtDlpModule):
        id = "soundcloud"; title = "SoundCloud"; accent = Accent("#FF5500", "#FF8800")
        url_regex = r"soundcloud\\.com/"
        supports_video = False

Everything else - UI, options, queue, cookies, logs, error messages - is shared.
Options that make no sense for a site are listed in ``hidden_options``.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QLocale, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QLineEdit, QWidget,
)

from ..core import subtitles
from ..core import theme as T
from ..core.icons import icon
from ..core.jobs import Job, JobAction
from ..core.module import ToolModule
from ..core.paths import CACHE_DIR, OUTPUT_DIR, APP_DIR, open_in_explorer
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..core.tasks import run_in_thread
from ..ui.job_list import JobList
from ..ui.widgets import (
    Banner, Card, Segmented, button, hbox, label, page_container, page_header,
)
from .ytdlp_info import MediaInfo, base_lang, language_name, pick_subtitle, probe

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
     "Sign-in required (age restriction/bot check). Set a current cookies.txt in the settings."),
    (r"Private video", "The video is private."),
    (r"Video unavailable|This video is not available|removed by the uploader", "The video is not available anymore."),
    (r"not available in your country|geo.?restrict", "The video is blocked in your country."),
    (r"members-only|Join this channel", "Channel members only."),
    (r"Unsupported URL", "This link is not supported."),
    (r"is not a valid URL", "Invalid link."),
    (r"HTTP Error 403|Requested format is not available|nsig extraction failed|Signature extraction failed",
     "{site} changed something. Update yt-dlp (Settings › Updates) and try again."),
    (r"Unable to download webpage|getaddrinfo failed|timed out|Connection reset", "Network error. Check your internet connection."),
    (r"No space left on device|Errno 28", "No space left on the target drive."),
    (r"ffmpeg not found|ffprobe and ffmpeg not found", "FFmpeg was not found (Settings › Updates)."),
    (r"Live event will begin|is upcoming", "The live stream hasn't started yet."),
]


def friendly_error(raw: str, site: str = "YouTube") -> str:
    for pattern, msg in FRIENDLY_ERRORS:
        if re.search(pattern, raw, re.I):
            return msg.replace("{site}", site)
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
# offered as subtitle languages while no video is analyzed (e.g. for several links at once)
COMMON_LANGS = ["en", "de", "fr", "es", "it", "pt", "nl", "pl", "tr", "ru", "uk", "ja", "ko", "zh", "ar", "hi"]


def system_lang() -> str:
    return base_lang(QLocale.system().name()) or "en"


@dataclass
class DownloadOptions:
    mode: str = "video"            # video | audio | subtitles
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

    def summary(self) -> str:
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
        if self.playlist:
            s += " · Playlist"
        return s


# ====================================================================== job
class YtDlpJob(Job):
    kind_icon = "download"
    retryable = True

    def __init__(self, module: "YtDlpModule", url: str, opts: DownloadOptions) -> None:
        super().__init__(module.id, url, opts.summary())
        self.module, self.url, self.opts = module, url, opts
        self.kind_icon = {"audio": "audio", "subtitles": "subtitles"}.get(opts.mode, "video")
        self.runner: ProcessRunner | None = None
        self.used_cookies = False
        self.last_error = ""
        self.item_idx, self.item_total = 1, 1
        self.stream_idx, self.stream_total = 0, 1
        self.sub_files: list[Path] = []  # raw subtitle files written by yt-dlp
        self.part_tag = f"{SUB_PART}-{os.urandom(3).hex()}"  # own raw file name, jobs may run in parallel

    def clone(self) -> "Job":
        return YtDlpJob(self.module, self.url, self.opts)

    @property
    def out_dir(self) -> Path:
        return self.module.ctx.settings.get_path(f"{self.module.id}.{dir_key(self.opts.mode)}") or OUTPUT_DIR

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
        self.runner.line.connect(self._on_line)
        self.runner.finished.connect(self._on_finished)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.update(None, "Loading video info …")
        self.runner.start()

    def _cancel(self) -> None:
        if self.runner:
            self.runner.kill()
        for raw in self.sub_files:  # half-written raw subtitles
            for p in (raw, raw.with_suffix(".srt")):
                if self.part_tag in p.name:
                    p.unlink(missing_ok=True)

    # ---------------------------------------------------------------- output parsing
    def _on_line(self, line: str) -> None:
        if line.startswith("[HL:P]"):
            self._on_progress(line[6:])
            return
        self.log.write(line)
        if line.startswith("[HL:T]"):
            idx, total, fmt, pl_title, title = (line[6:].split("|", 4) + [""] * 5)[:5]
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
            p = Path(line[6:].strip())
            if p not in self.outputs:
                self.outputs.append(p)
        elif line.startswith("[info] Writing video subtitles to:"):
            self.sub_files.append(Path(line.split(":", 1)[1].strip()))
            self.update(None, "Downloading subtitles …" + self._item_suffix())
        elif line.startswith("[SubtitlesConvertor]"):
            self.update(None, "Converting subtitles …" + self._item_suffix())
        elif line.startswith("[download] Destination:"):
            self.stream_idx += 1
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
        if code == 0:
            n = len([o for o in self.outputs if o.exists()])
            self.succeed(f"Saved to {self.out_dir.name}" + (f" ({n} files)" if n > 1 else ""))
            return
        # automatic second try with cookies (age restriction, bot check ...)
        if not self.used_cookies and self.module.cookies_on_error():
            self.log.write("Download failed – retrying with cookies …")
            self.last_error = ""
            self._run(self.module.cookie_args(force=True))
            return
        self.fail(friendly_error(self.last_error or "yt-dlp exited with an error", self.module.title))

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


def dir_key(mode: str) -> str:
    return {"audio": "audio_dir", "subtitles": "subs_dir"}.get(mode, "video_dir")


# ====================================================================== module
class YtDlpModule(ToolModule):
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
                      default_factory=lambda: str(OUTPUT_DIR / f"{self.title} Subtitles"))
                ] if self.supports_subtitles else []
        return [
            Field(f"{p}.video_dir", "Video folder", "folder", section="Save locations",
                  default_factory=lambda: str(OUTPUT_DIR / f"{self.title} Video")),
            Field(f"{p}.audio_dir", "Audio folder", "folder", section="Save locations",
                  default_factory=lambda: str(OUTPUT_DIR / f"{self.title} Audio")),
            *subs,
            Field(f"{p}.filename", "File name", "text", self.default_filename, section="Save locations",
                  help="yt-dlp output template"),
            Field(f"{p}.parallel", "Max. parallel downloads", "int", 2, minimum=1, maximum=6, section="Downloads"),
            Field(f"{p}.rate_limit", "Max. download speed", "text", "", section="Downloads",
                  help="Empty = unlimited. Example: 5M (5 MB/s) or 500K"),
            Field(f"{p}.sub_langs", "Subtitle languages", "text", "de.*,en.*", section="Downloads",
                  help="Used by “Embed subtitles” in video downloads"),
            Field(f"{p}.clipboard", "Suggest links from clipboard", "bool", True, section="Downloads"),
            Field(f"{p}.cookies_mode", "Use cookies", "choice", "on_error", section="Cookies",
                  choices=[("Never", "never"), ("Only when a download fails", "on_error"),
                           ("Always (cookies.txt)", "always"), ("Always (read from browser)", "browser")],
                  help="Only needed for age-restricted/private videos. Firefox works most reliably."),
            Field(f"{p}.cookies_file", "cookies.txt", "file", section="Cookies",
                  default_factory=lambda: str(APP_DIR / "cookies.txt"), file_filter="Cookies (*.txt)",
                  help="Export it with the browser extension “Get cookies.txt LOCALLY”."),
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
        collection = bool(self.collection_regex and re.search(self.collection_regex, url, re.I))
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
             "--print", "before_dl:[HL:T]%(playlist_index|)s|%(n_entries|)s|%(format_id|)s|%(playlist_title|)s|%(title)s",
             "--print", "after_move:[HL:F]%(filepath)s",
             "--progress-template", "download:[HL:P]%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
             "-P", str(out_dir), "-o", template,
             "--yes-playlist" if o.playlist or collection else "--no-playlist"]
        ff = comps.get("ffmpeg").locate()
        if ff:
            a += ["--ffmpeg-location", str(ff)]
        deno = comps.get("deno").locate()
        if deno:
            a += ["--js-runtimes", f"deno:{deno}"]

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
        if o.sponsorblock:
            a += ["--sponsorblock-remove", "sponsor,selfpromo,interaction"]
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

    # ---------------------------------------------------------------- routing
    def receive_text(self, text: str) -> bool:
        if re.search(self.url_regex, text, re.I):
            self.add_urls([text])
            return True
        return False

    def extract_urls(self, text: str) -> list[str]:
        return [u.rstrip(").,;\"'") for u in URL_RE.findall(text or "") if re.search(self.url_regex, u, re.I)]

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        self.make_queue(lambda: self.s("parallel") or 2)
        for m in self.ctx.modules:
            if m is not self and m.file_extensions():
                self.queue.actions.append(JobAction(
                    f"Send to {m.title}", m.icon,
                    lambda j, m=m: self.ctx.send_files(m.id, [o for o in j.outputs if o.exists()]),
                    lambda j, m=m: any(o.suffix.lower() in m.file_extensions() for o in j.outputs)))
        self._seen_clipboard: set[str] = set()

        page, lay = page_container()
        lay.addLayout(page_header(self.icon, self.page_title, self.page_subtitle, accent=self.accent))

        # ---- input card
        card = Card(padding=18, spacing=14)
        self.url_edit = QLineEdit()
        self.url_edit.setProperty("size", "big")
        self.url_edit.setPlaceholderText(self.url_placeholder)
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._submit)
        paste = button("Paste", "paste", on_click=self._paste, tooltip="Paste links from clipboard", big=True)
        self.go = button("Download", "download", "primary", on_click=self._submit, big=True)
        card.add(hbox(self.url_edit, paste, self.go))

        # mode / quality row
        modes = [("Video", "video", "video"), ("Audio", "audio", "audio")]
        if self.supports_subtitles:
            modes.append(("Subtitles", "subtitles", "subtitles"))
        self.mode = Segmented(modes)
        if not self.supports_video:  # never setVisible(True) before it sits in a layout: it would flash as its own window
            self.mode.hide()
        self.mode.changed.connect(lambda *_: self._sync_mode())
        self.vq = QComboBox()
        for t, v in VIDEO_QUALITIES:
            self.vq.addItem(t, v)
        self.vq.setMinimumWidth(170)
        self.af = QComboBox()
        for t, v in AUDIO_FORMATS:
            self.af.addItem(t, v)
        self.af.setMinimumWidth(190)
        self.aq = QComboBox()
        for t, v in AUDIO_QUALITIES:
            self.aq.addItem(t, v)
        self.aq.setMinimumWidth(150)
        self.af.currentIndexChanged.connect(lambda *_: self._sync_mode())
        # subtitles: format + language
        self.sf = QComboBox()
        for t, v in SUBTITLE_FORMATS:
            self.sf.addItem(t, v)
        self.sf.setItemData(0, "Subtitles with timing, plays in every video player", Qt.ToolTipRole)
        self.sf.setItemData(1, "Subtitles with timing, for web players", Qt.ToolTipRole)
        self.sf.setItemData(2, "Only the spoken text, as a readable transcript", Qt.ToolTipRole)
        self.sf.setMinimumWidth(150)
        self.sl = QComboBox()
        self.sl.setToolTip("Subtitle language")
        self.sl.setMinimumWidth(250)
        self.sl.setMaxVisibleItems(18)
        self.sl.activated.connect(self._sub_picked)
        # audio track: only shown when the pasted video has several languages
        self.al = QComboBox()
        self.al.setToolTip("Audio track (language)")
        self.al.setMinimumWidth(200)
        self.al.setMaxVisibleItems(18)
        self.al.activated.connect(self._audio_picked)
        self.al.hide()
        for c in (self.sl, self.al):
            c.setIconSize(QSize(16, 16))
        self.more_btn = button("Options", "sliders")
        self.more_btn.setCheckable(True)
        self.more_btn.setFixedWidth(T.OPTIONS_BTN_W)
        self.more_btn.toggled.connect(lambda on: self.more.setVisible(on))
        self.target = button("", "folder", kind="ghost", on_click=self._open_target, tooltip="Open target folder")
        # options button at the right edge (same spot on every download page, also in audio mode)
        card.add(hbox(self.mode, self.vq, self.af, self.aq, self.sf, self.sl, self.al,
                      "stretch", self.target, self.more_btn))

        # advanced options (only the ones that matter for the current mode are shown)
        self.more = QWidget()
        self.more.setObjectName("Transparent")
        self.more_grid = g = QGridLayout(self.more)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        g.setVerticalSpacing(2)
        self.cb_thumb = QCheckBox("Embed thumbnail")
        self.cb_meta = QCheckBox("Embed metadata")
        self.cb_chap = QCheckBox("Embed chapters")
        self.cb_subs = QCheckBox("Embed subtitles")
        self.cb_compat = QCheckBox("Maximum compatibility (H.264)")
        self.cb_compat.setToolTip("Plays everywhere (Windows, phones, video editors). Off = sometimes higher quality (VP9/AV1).")
        self.cb_playlist = QCheckBox("Download whole playlist")
        self.cb_sponsor = QCheckBox("Remove sponsor segments")
        self.cb_sponsor.setToolTip("Removes sponsors, self-promotion and “subscribe” reminders through SponsorBlock.")
        self.clip_from = QLineEdit()
        self.clip_from.setPlaceholderText("from  0:00")
        self.clip_to = QLineEdit()
        self.clip_to.setPlaceholderText("to  end")
        for e in (self.clip_from, self.clip_to):
            e.setFixedWidth(120)
        self.clip_lbl = label("Clip only", "formlabel")
        self.clip_fields = QWidget()
        self.clip_fields.setObjectName("Transparent")
        cl = hbox(self.clip_from, label("–", "muted"), self.clip_to, "stretch")
        cl.setContentsMargins(0, 0, 0, 0)
        self.clip_fields.setLayout(cl)
        # name -> (checkbox, modes it applies to)
        self._opt_boxes = [
            ("thumb", self.cb_thumb, ("video", "audio")), ("meta", self.cb_meta, ("video", "audio")),
            ("chapters", self.cb_chap, ("video", "audio")), ("compat", self.cb_compat, ("video",)),
            ("subs", self.cb_subs, ("video",)), ("playlist", self.cb_playlist, ("video", "audio", "subtitles")),
            ("sponsor", self.cb_sponsor, ("video", "audio")),
        ]
        boxes = [b for _, b, _ in self._opt_boxes]
        for col in range(3):
            g.setColumnStretch(col, 1)
        self.more.setVisible(False)
        card.add(self.more)
        lay.addWidget(card)

        # clipboard suggestion
        self.clip_banner = Banner("", "info")
        self.clip_banner.setVisible(False)
        lay.addWidget(self.clip_banner)

        # ---- queue
        self.count_lbl = label("", "muted")
        lay.addLayout(hbox(label("Queue", "h2"), self.count_lbl, "stretch"))
        lay.addWidget(JobList(self.queue, "download", "Nothing downloaded yet", ""), 1)
        self.queue.activity_changed.connect(lambda *_: self._update_count())
        self.queue.job_removed.connect(lambda *_: self._update_count())
        self._update_count()

        # languages of the pasted link are read in the background (never blocks the Download button)
        self._info: MediaInfo | None = None
        self._info_url = ""
        self._probing = ""
        self._info_cache: dict[str, MediaInfo | None] = {}
        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.setInterval(450)
        self._probe_timer.timeout.connect(self._probe_url)
        self.url_edit.textChanged.connect(lambda *_: self._probe_timer.start())

        self._load_options()
        for w in (self.vq, self.af, self.aq, self.sf):
            w.currentIndexChanged.connect(lambda *_: self._save_options())
        for b in boxes:
            b.toggled.connect(lambda *_: self._save_options())
        self.mode.changed.connect(lambda *_: self._save_options())
        self.ctx.settings.changed.connect(lambda k, v: k.endswith(("_dir",)) and self._sync_mode())
        QGuiApplication.clipboard().dataChanged.connect(self._check_clipboard)
        return page

    # ---------------------------------------------------------------- options persistence
    def _opts_key(self) -> str:
        return f"{self.id}.last_options"

    def _load_options(self) -> None:
        raw = self.ctx.settings.get(self._opts_key()) or {}
        o = DownloadOptions(**{k: v for k, v in raw.items() if k in DownloadOptions.__dataclass_fields__})
        if not self.supports_video:
            o.mode = "audio"
        elif o.mode == "subtitles" and not self.supports_subtitles:
            o.mode = "video"
        # preferred languages: the last ones picked by hand
        self._audio_pref = raw.get("audio_pref") or ""
        self._sub_pref = raw.get("sub_pref") or system_lang()
        self.mode.set_value(o.mode)
        self.vq.setCurrentIndex(max(0, self.vq.findData(o.video_quality)))
        self.af.setCurrentIndex(max(0, self.af.findData(o.audio_format)))
        self.aq.setCurrentIndex(max(0, self.aq.findData(o.audio_quality)))
        self.sf.setCurrentIndex(max(0, self.sf.findData(o.sub_format)))
        for cb, n, v in ((self.cb_thumb, "thumb", o.embed_thumbnail), (self.cb_meta, "meta", o.embed_metadata),
                         (self.cb_chap, "chapters", o.embed_chapters), (self.cb_subs, "subs", o.embed_subs),
                         (self.cb_compat, "compat", o.compat), (self.cb_playlist, "playlist", o.playlist),
                         (self.cb_sponsor, "sponsor", o.sponsorblock)):
            cb.setChecked(v and n not in self.hidden_options)
        self._fill_languages()
        self._sync_mode()

    def current_options(self, url: str | None = None) -> DownloadOptions:
        """The options as shown. Track choices only count for the analyzed link (``url``);
        other links get the original audio and the preferred subtitle language."""
        mode = self.mode.value() or "audio"
        o = DownloadOptions(
            mode=mode, video_quality=self.vq.currentData(), compat=self.cb_compat.isChecked(),
            audio_format=self.af.currentData(), audio_quality=self.aq.currentData(),
            embed_thumbnail=self.cb_thumb.isChecked(), embed_metadata=self.cb_meta.isChecked(),
            embed_chapters=self.cb_chap.isChecked(), embed_subs=self.cb_subs.isChecked(),
            playlist=self.cb_playlist.isChecked(), sponsorblock=self.cb_sponsor.isChecked(),
            clip_start=self.clip_from.text().strip(), clip_end=self.clip_to.text().strip(),
            sub_format=self.sf.currentData() or "srt")
        analyzed = url is not None and url == self._info_url and self._info is not None
        if analyzed and mode != "subtitles" and not self.al.isHidden():
            code, original, name = self.al.currentData() or ("", True, "")
            if not original:
                o.audio_lang, o.audio_name = code, name
        if mode == "subtitles":
            data = self.sl.currentData() if analyzed else None
            if data:
                o.sub_lang, o.sub_kind, o.sub_name = data
            else:
                o.sub_lang, o.sub_name = self._sub_pref, language_name(self._sub_pref)
        return o

    def _save_options(self) -> None:
        o = asdict(self.current_options())
        for k in ("clip_start", "clip_end", "audio_lang", "audio_name", "sub_lang", "sub_kind", "sub_name"):
            o.pop(k)  # per download, not remembered
        o["audio_pref"], o["sub_pref"] = self._audio_pref, self._sub_pref
        self.ctx.settings.set(self._opts_key(), o)

    def _sync_mode(self) -> None:
        mode = self.mode.value() or "audio"
        self.vq.setVisible(mode == "video")
        self.af.setVisible(mode == "audio")
        self.aq.setVisible(mode == "audio" and self.af.currentData() in ("mp3", "m4a", "opus"))
        self.sf.setVisible(mode == "subtitles")
        self.sl.setVisible(mode == "subtitles")
        self.al.setVisible(mode != "subtitles" and self.al.count() > 1)
        self._layout_options(mode)
        d = self.ctx.settings.get_path(f"{self.id}.{dir_key(mode)}")
        self.target.setText(d.name if d else "")

    def _layout_options(self, mode: str) -> None:
        """Lays out the checkboxes that matter in this mode without gaps."""
        g = self.more_grid
        for _, w, _ in self._opt_boxes:
            g.removeWidget(w)
        g.removeWidget(self.clip_lbl)
        g.removeWidget(self.clip_fields)
        shown = [w for n, w, modes in self._opt_boxes if mode in modes and n not in self.hidden_options]
        for i, w in enumerate(shown):
            g.addWidget(w, i // 3, i % 3)
        for n, w, modes in self._opt_boxes:
            w.setVisible(w in shown)
        clip = mode != "subtitles" and "clip" not in self.hidden_options
        if clip:
            row = (len(shown) + 2) // 3
            g.addWidget(self.clip_lbl, row, 0)
            g.addWidget(self.clip_fields, row, 1, 1, 2)
        self.clip_lbl.setVisible(clip)
        self.clip_fields.setVisible(clip)

    def _open_target(self) -> None:
        d = self.ctx.settings.get_path(f"{self.id}.{dir_key(self.mode.value() or 'audio')}")
        if d:
            open_in_explorer(d)

    # ---------------------------------------------------------------- languages of the pasted link
    def _probe_url(self) -> None:
        urls = self.extract_urls(self.url_edit.text())
        url = urls[0] if len(urls) == 1 else ""
        if url == self._info_url and (self._info is not None or url == self._probing):
            return
        if not url:
            self._set_info("", None)
            return
        if url in self._info_cache:
            self._set_info(url, self._info_cache[url])
            return
        exe = self.ctx.components.get("ytdlp").locate()
        if not exe:
            return
        extra = []
        deno = self.ctx.components.get("deno").locate()
        if deno:
            extra += ["--js-runtimes", f"deno:{deno}"]
        extra += self.cookie_args(force=False)
        self._probing = url
        self._set_info(url, None)
        run_in_thread(lambda: probe(exe, url, extra),
                      lambda info: self._probed(url, info), lambda e: self._probed(url, None, e))

    def _probed(self, url: str, info: MediaInfo | None, error: Exception | None = None) -> None:
        if error:
            log.info("could not read the languages of %s: %s", url, error)
        if len(self._info_cache) > 30:
            self._info_cache.pop(next(iter(self._info_cache)))
        self._info_cache[url] = info
        if url == self._probing:
            self._probing = ""
        if url == self._info_url:
            self._set_info(url, info)

    def _set_info(self, url: str, info: MediaInfo | None) -> None:
        self._info_url, self._info = url, info
        self._fill_languages()
        self._sync_mode()

    def _fill_languages(self) -> None:
        info, loading = self._info, bool(self._info_url) and self._probing == self._info_url
        sub_icon = icon("subtitles", T.TEXT_MUTED, 32)
        # ---- audio tracks
        self.al.clear()
        if info and len(info.audio) > 1:
            spk = icon("speaker", T.TEXT_MUTED, 32)
            for t in info.audio:
                self.al.addItem(spk, f"{t.name} (original)" if t.original else t.name, (t.code, t.original, t.name))
            pref = [i for i, t in enumerate(info.audio) if self._audio_pref and base_lang(t.code) == self._audio_pref]
            self.al.setCurrentIndex(pref[0] if pref else 0)
        # ---- subtitle languages
        self.sl.clear()
        self.sl.setEnabled(True)
        if loading:
            self.sl.addItem(sub_icon, "Checking languages …")
            self.sl.setEnabled(False)
        elif info is not None and not info.subtitles:
            self.sl.addItem(sub_icon, "No subtitles available")
            self.sl.setEnabled(False)
        elif info is not None:
            translated = False
            for s in info.subtitles:
                if s.kind == "translated" and not translated:
                    translated = True
                    self.sl.insertSeparator(self.sl.count())
                self.sl.addItem(sub_icon, s.label, (s.key, s.kind, s.label))
            best = pick_subtitle(info.subtitles, self._sub_pref, info.language)
            for i in range(self.sl.count()):
                if best and (self.sl.itemData(i) or ("",))[0] == best.key and self.sl.itemData(i)[1] == best.kind:
                    self.sl.setCurrentIndex(i)
                    break
        else:  # nothing analyzed (no link, several links, or it failed): languages to prefer
            codes = sorted({self._sub_pref, system_lang(), *COMMON_LANGS}, key=lambda c: language_name(c).lower())
            for c in codes:
                self.sl.addItem(sub_icon, language_name(c), None)
                self.sl.setItemData(self.sl.count() - 1, c, Qt.UserRole + 1)
            self.sl.setCurrentIndex(max(0, codes.index(self._sub_pref) if self._sub_pref in codes else 0))

    def _sub_picked(self, index: int) -> None:
        data = self.sl.itemData(index)
        code = data[0] if data else self.sl.itemData(index, Qt.UserRole + 1)
        if code:
            self._sub_pref = base_lang(code)
            self._save_options()

    def _audio_picked(self, index: int) -> None:
        code, original, _ = self.al.itemData(index) or ("", True, "")
        self._audio_pref = "" if original else base_lang(code)
        self._save_options()

    def _update_count(self) -> None:
        active = len(self.queue.active)
        self.count_lbl.setText(f"{active} active" if active else "")

    # ---------------------------------------------------------------- actions
    def _paste(self) -> None:
        text = QGuiApplication.clipboard().text()
        urls = self.extract_urls(text)
        if urls:
            self.url_edit.setText(" ".join(urls))
            self.url_edit.setFocus()
        else:
            self.ctx.notify.emit("No matching link in clipboard", "", "warning")

    def _submit(self) -> None:
        urls = self.extract_urls(self.url_edit.text())
        if not urls:
            self.ctx.notify.emit(f"Not a valid {self.title} link", "", "warning")
            return
        o = self.current_options(urls[0] if len(urls) == 1 else None)
        if (o.mode == "subtitles" and len(urls) == 1 and urls[0] == self._info_url and self._info is not None
                and not self._info.subtitles and not o.playlist):
            self.ctx.notify.emit("This video has no subtitles", "", "warning")
            return
        for t in (o.clip_start, o.clip_end):
            if parse_time(t) is None:
                self.ctx.notify.emit("Enter clip times as 1:23 or 1:02:03", "", "warning")
                return
        self.add_urls(urls, o)
        self.url_edit.clear()
        self.clip_from.clear()
        self.clip_to.clear()

    def add_urls(self, urls: list[str], opts: DownloadOptions | None = None) -> None:
        self.page()  # make sure the queue exists
        opts = opts or self.current_options()
        for u in urls:
            self._seen_clipboard.add(u)
            self.queue.add(YtDlpJob(self, u, opts))
        self.clip_banner.setVisible(False)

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
        b.set(f"Link in clipboard: {short}" + (f"  (+{len(urls) - 1} more)" if len(urls) > 1 else ""), "info")
        b.clear_actions()
        b.add_action("Download", lambda: self.add_urls(urls), kind="primary")
        b.add_action("✕", lambda: b.setVisible(False), kind="ghost")
        b.setVisible(True)
