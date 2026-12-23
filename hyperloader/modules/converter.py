"""Converter: convert, shrink or trim local video and audio files with FFmpeg."""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtWidgets import QGridLayout, QLineEdit, QWidget

from ..core import errors
from ..core import theme as T
from ..core.jobs import Job, JobState
from ..core.module import ToolModule
from ..core.paths import OUTPUT_KEY, open_in_explorer, output_root
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..ui.job_list import JobList
from ..ui.widgets import Card, button, hbox, label, page_container, page_header
from ..ui.drop_zone import DropZone
from ..ui.controls import ElidedCombo, Segmented
from .ytdlp_options import AUDIO_FORMATS, AUDIO_QUALITIES, parse_time

ACCENT = T.Accent("#7C5CFF", "#38BDF8")
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".wmv", ".flv", ".m4v", ".mpg", ".mpeg", ".ts", ".3gp", ".gif"}
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma", ".aif", ".aiff", ".ac3", ".mka"}
MEDIA_EXT = VIDEO_EXT | AUDIO_EXT

VIDEO_FORMATS = [
    ("MP4 – plays everywhere", "mp4"),
    ("MP4 – no re-encoding (fast)", "mp4copy"),
    ("WebM (VP9)", "webm"),
    ("MKV", "mkv"),
    ("GIF (animated)", "gif"),
]
RESOLUTIONS = [("Original size", 0), ("1080p", 1080), ("720p", 720), ("480p", 480), ("360p", 360)]
SIZES = [("8 MB", 8), ("10 MB – Discord", 10), ("25 MB – e-mail", 25), ("50 MB", 50), ("100 MB", 100)]
PART = ".hl-part"


@dataclass
class ConvOptions:
    mode: str = "video"          # video | audio | shrink
    vformat: str = "mp4"
    height: int = 0              # 0 = original
    aformat: str = "mp3"
    aquality: str = "0"
    size_mb: int = 10
    start: str = ""              # trim
    end: str = ""

    def summary(self) -> str:
        if self.mode == "video":
            s = next(t for t, v in VIDEO_FORMATS if v == self.vformat).split(" – ")[0]
            if self.height and self.vformat != "mp4copy":
                s += f" · {self.height}p"
        elif self.mode == "audio":
            s = next(t for t, v in AUDIO_FORMATS if v == self.aformat)
        else:
            s = f"Shrink to {self.size_mb} MB"
        if self.start or self.end:
            s += f" · {self.start or '0:00'}–{self.end or 'end'}"
        return s


def seconds(t: str) -> float:
    """'1:02:03.5' / '83' -> seconds."""
    total = 0.0
    for part in t.split(":"):
        total = total * 60 + float(part)
    return total


@dataclass
class MediaFacts:
    duration: float = 0.0
    has_video: bool = False
    has_audio: bool = False


def parse_probe(text: str) -> MediaFacts:
    """What ``ffmpeg -i file`` prints about the input."""
    f = MediaFacts()
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if m:
        f.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in text.splitlines():
        if re.search(r"Stream #\d+:\d+.*: Video:", line) and "attached pic" not in line:
            f.has_video = True
        if re.search(r"Stream #\d+:\d+.*: Audio:", line):
            f.has_audio = True
    return f


def output_ext(o: ConvOptions, facts: MediaFacts) -> str:
    if o.mode == "audio" or (o.mode == "shrink" and not facts.has_video):
        return "mp3" if o.mode == "shrink" else o.aformat
    if o.mode == "shrink":
        return "mp4"
    return "mp4" if o.vformat == "mp4copy" else o.vformat


AUDIO_MIN_KBPS = 32  # below that, speech already sounds broken


def shrink_audio_kbps(size_mb: int, duration: float) -> int | None:
    """MP3 bitrate so an audio file lands under ``size_mb``; None = impossible in listenable quality."""
    kbps = int(size_mb * 8_000 * 0.96 / max(duration, 0.1))
    return None if kbps < AUDIO_MIN_KBPS else min(320, kbps)


def check_trim(start: str, end: str) -> str:
    """'' if the trim times can be used, else what's wrong with them."""
    if (start and parse_time(start) is None) or (end and parse_time(end) is None):
        return "Enter times as 1:23 or 1:02:03."
    if start and end and seconds(end) <= seconds(start):
        return "The end must come after the start."
    return ""


def shrink_bitrates(size_mb: int, duration: float, has_audio: bool) -> tuple[int, int, int] | None:
    """(video kbit/s, audio kbit/s, max height) so the file lands just under ``size_mb``; None = impossible."""
    total = size_mb * 8_000 * 0.94 / max(duration, 0.1)  # kbit/s, a bit of room for the container
    audio = 0 if not has_audio else (128 if total > 1200 else 96 if total > 500 else 64)
    video = int(total - audio)
    if video < 90:
        return None
    height = 1080 if video >= 2500 else 720 if video >= 1200 else 480 if video >= 500 else 360
    return video, audio, height


def build_args(src: Path, dst: Path, o: ConvOptions, facts: MediaFacts, factor: float = 1.0) -> list[str]:
    """FFmpeg command line (without the program). ``factor`` < 1 makes a shrink retry a bit smaller."""
    a = ["-hide_banner", "-nostdin", "-y", "-nostats", "-progress", "pipe:1"]
    if o.start:
        a += ["-ss", o.start]
    if o.end:
        a += ["-to", o.end]
    a += ["-i", str(src), "-map_metadata", "0"]
    scale = lambda h: f"scale=-2:'min(ih,{h})'"  # noqa: E731 - never upscales
    # H.264 in yuv420p needs even width and height (a 1080×721 screen recording made libx264 give up)
    even = lambda h: (f"scale=-2:'2*trunc(min(ih,{h})/2)'" if h  # noqa: E731
                      else "scale='2*trunc(iw/2)':'2*trunc(ih/2)'")

    if o.mode == "audio" or (o.mode == "shrink" and not facts.has_video):
        a += ["-vn", "-map", "0:a:0?"]
        if o.mode == "shrink":
            kbps = max(AUDIO_MIN_KBPS, min(320, int(o.size_mb * 8_000 * 0.96 / max(facts.duration, 0.1) * factor)))
            return a + ["-c:a", "libmp3lame", "-b:a", f"{kbps}k", str(dst)]
        fmt, q = o.aformat, o.aquality
        if fmt == "mp3":
            a += ["-c:a", "libmp3lame"] + (["-q:a", "0"] if q == "0" else ["-b:a", q.lower()])
        elif fmt == "m4a":
            a += ["-c:a", "aac", "-b:a", "256k" if q == "0" else q.lower()]
        elif fmt == "opus":
            a += ["-c:a", "libopus", "-b:a", "160k" if q == "0" else q.lower()]
        elif fmt == "flac":
            a += ["-c:a", "flac"]
        else:
            a += ["-c:a", "pcm_s16le"]
        return a + [str(dst)]

    if o.mode == "shrink":
        br = shrink_bitrates(o.size_mb, facts.duration, facts.has_audio)
        v, au, h = br if br else (90, 64, 360)
        v = int(v * factor)
        a += ["-map", "0:v:0", "-map", "0:a:0?", "-vf", even(h), "-c:v", "libx264", "-preset", "medium",
              "-b:v", f"{v}k", "-maxrate", f"{int(v * 1.25)}k", "-bufsize", f"{v * 2}k", "-pix_fmt", "yuv420p"]
        a += (["-c:a", "aac", "-b:a", f"{au}k"] if au else ["-an"])
        return a + ["-movflags", "+faststart", str(dst)]

    fmt = o.vformat
    if fmt == "mp4copy":
        return a + ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-movflags", "+faststart", str(dst)]
    if fmt == "gif":
        h = o.height or 480
        return a + ["-an", "-vf", f"fps=15,{scale(h)}:flags=lanczos,split[x][y];[x]palettegen[p];[y][p]paletteuse",
                    "-loop", "0", str(dst)]
    if fmt == "webm":
        vf = ["-vf", scale(o.height)] if o.height else []
    else:  # libx264
        vf = ["-vf", even(o.height)]
    a += ["-map", "0:v:0", "-map", "0:a?"] + vf
    if fmt == "webm":
        a += ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-row-mt", "1", "-deadline", "good", "-cpu-used", "4",
              "-c:a", "libopus", "-b:a", "128k"]
    else:  # mp4 / mkv: H.264 + AAC
        a += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
    if fmt == "mp4":
        a += ["-movflags", "+faststart"]
    return a + [str(dst)]


# targets of conversions still running: two "song.mp3" from different folders, converted at the same time, must
# not both write "Converted/song.mp3" (the file doesn't exist yet while they run, so exists() can't tell)
CLAIMED: set[str] = set()


def _key(p: Path) -> str:
    return os.path.normcase(os.path.abspath(p))


def free_name(folder: Path, stem: str, ext: str, avoid: Path) -> Path:
    """``stem.ext`` in ``folder`` - or ``stem (2).ext`` ... if that exists, is the source itself or is the target
    of another conversion that's still running."""
    p = folder / f"{stem}.{ext}"
    n = 2
    while p.exists() or _key(p) in CLAIMED or p.resolve() == avoid.resolve():
        p = folder / f"{stem} ({n}).{ext}"
        n += 1
    return p


# ====================================================================== job
class ConvertJob(Job):
    kind_icon = "convert"
    retryable = True

    def __init__(self, module: "ConverterModule", src: Path, opts: ConvOptions) -> None:
        super().__init__(module.id, src.name, opts.summary())
        self.module, self.src, self.opts = module, src, opts
        self.proc: ProcessRunner | None = None
        self.facts = MediaFacts()
        self.probe_out: list[str] = []
        self.part: Path | None = None
        self.dst: Path | None = None
        self.tail: list[str] = []
        self.factor = 1.0

    def clone(self) -> "Job":
        return ConvertJob(self.module, self.src, self.opts)

    def _ffmpeg(self) -> Path:
        c = self.module.ctx.components.get("ffmpeg")
        exe = c.locate() if c else None
        if not exe:
            raise RuntimeError("FFmpeg was not found (Settings › Updates).")
        return exe

    def _start(self) -> None:
        if not self.src.exists():
            self.fail("File not found")
            return
        self.log.section("Input")
        self.update(None, "Reading file …")
        self.proc = ProcessRunner(self._ffmpeg(), ["-hide_banner", "-nostdin", "-i", str(self.src)], parent=self)
        self.proc.line.connect(self.probe_out.append)
        self.proc.finished.connect(self.guarded(self._probed))
        self.proc.start()

    def _probed(self, _code: int) -> None:
        if self.state.finished:
            return
        text = "\n".join(self.probe_out)
        self.log.write(text)
        self.facts = f = parse_probe(text)
        o = self.opts
        if not f.has_video and not f.has_audio:
            self.fail("This isn't a video or audio file.")
            return
        if o.mode == "video" and not f.has_video:
            self.fail("This file has no picture. Choose “Audio”.")
            return
        if o.mode == "audio" and not f.has_audio:
            self.fail("This file has no sound.")
            return
        if f.duration and (o.start or o.end):
            f.duration = max(0.1, (seconds(o.end) if o.end else f.duration) - (seconds(o.start) if o.start else 0))
        if o.mode == "shrink":
            if self.src.stat().st_size <= o.size_mb * 1_000_000 and not (o.start or o.end):
                self.outputs = [self.src]
                self.succeed(f"Skipped, already under {o.size_mb} MB")
                return
            if f.has_video and not f.duration:
                self.fail("Can't shrink: the video length is unknown.")
                return
            if f.has_video and shrink_bitrates(o.size_mb, f.duration, f.has_audio) is None:
                self.fail(f"Too long to fit into {o.size_mb} MB in watchable quality. Trim it or pick a bigger size.")
                return
            if not f.has_video and f.duration and shrink_audio_kbps(o.size_mb, f.duration) is None:
                self.fail(f"Too long to fit into {o.size_mb} MB in listenable quality. Trim it or pick a bigger size.")
                return
        folder = self.src.parent if self.module.ctx.settings.get("converter.next_to_source") else \
            (self.module.ctx.settings.get_path("converter.output_dir") or output_root() / "Converted")
        folder.mkdir(parents=True, exist_ok=True)
        ext = output_ext(o, f)
        stem = self.src.stem + (" (small)" if o.mode == "shrink" else "") + (" (clip)" if o.start or o.end else "")
        self.dst = free_name(folder, stem, ext, self.src)
        CLAIMED.add(_key(self.dst))
        self.part = self.dst.with_name(f"{self.dst.stem}{PART}.{ext}")
        self._encode()

    def _encode(self) -> None:
        args = build_args(self.src, self.part, self.opts, self.facts, self.factor)
        self.log.section("Convert" if self.factor == 1 else "Convert again, a bit smaller")
        self.tail = []
        self.proc = ProcessRunner(self._ffmpeg(), args, parent=self)
        self.log.write(self.proc.command_line())
        self.proc.line.connect(self.guarded(self._on_line))
        self.proc.finished.connect(self.guarded(self._done, "Couldn't finish the file"))
        self.update(0 if self.facts.duration else None, "Converting …")
        self.proc.start()

    def _on_line(self, line: str) -> None:
        m = re.match(r"out_time_(?:us|ms)=(\d+)", line)
        if m:
            if self.facts.duration:
                pct = min(99.0, int(m.group(1)) / 1_000_000 / self.facts.duration * 100)
                self.update(pct, f"Converting … {pct:.0f}%")
            return
        if "=" in line and re.match(r"^[a-z_]+=", line):
            return  # the rest of the progress block
        self.tail = (self.tail + [line])[-12:]
        self.log.write(line)

    def _done(self, code: int) -> None:
        if self.state.finished:
            return
        if code != 0 or not self.part or not self.part.exists():
            self._cleanup()
            hint = next((t for t in reversed(self.tail) if t.strip()), "")
            if self.opts.mode == "video" and self.opts.vformat == "mp4copy":
                self.fail("This file can't go into MP4 without re-encoding. Choose “MP4 – plays everywhere”.")
            else:
                self.fail(errors.match("\n".join(self.tail))
                          or (errors.crash("FFmpeg", code, self.tail) if code != 1 else
                              f"FFmpeg failed{': ' + hint[:160] if hint else ''}"))
            return
        size = self.part.stat().st_size
        limit = self.opts.size_mb * 1_000_000
        if self.opts.mode == "shrink" and size > limit and self.factor == 1.0:
            self.log.write(f"{size / 1e6:.1f} MB is over {self.opts.size_mb} MB – one more try, smaller.")
            self.factor = limit / size * 0.95
            self._encode()
            return
        self.part.replace(self.dst)
        self.outputs = [self.dst]
        detail = f"Saved · {size / 1e6:.1f} MB" if size >= 1e6 else f"Saved · {size / 1e3:.0f} KB"
        if self.opts.mode == "shrink" and size > limit:  # still too big after the second try: say so
            self.succeed(detail, f"Still over {self.opts.size_mb} MB. Trim it or pick a bigger size.")
            return
        self.succeed(detail)

    def _end(self) -> None:
        if self.dst is not None and not (self.state == JobState.CANCELED and self.proc):
            CLAIMED.discard(_key(self.dst))  # canceled: FFmpeg may still write the part file, see _cleanup
        super()._end()

    def _cleanup(self) -> None:
        if self.dst is not None:
            CLAIMED.discard(_key(self.dst))
        if self.part and self.part.exists():
            try:
                self.part.unlink()
            except OSError:
                pass

    def _cancel(self) -> None:
        if self.proc:
            self.proc.kill(then=self._cleanup)  # the part file is locked until FFmpeg is gone
        else:
            self._cleanup()


# ====================================================================== module
class ConverterModule(ToolModule):
    id = "converter"
    title = "Converter"
    icon = "convert"
    accent = ACCENT
    category = "tools"
    description = "Convert, shrink or trim video and audio files."

    def file_extensions(self) -> set[str]:
        return MEDIA_EXT

    def settings_fields(self) -> list[Field]:
        return [
            Field("converter.output_dir", "Output folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / "Converted")),
            Field("converter.next_to_source", "Save next to the original", "bool", False, section="Save locations",
                  help="The original file is never changed."),
            Field("converter.parallel", "Max parallel conversions", "int", 1, minimum=1, maximum=4, section="Converting",
                  help="More than one only pays off on fast PCs."),
        ]

    def receive_files(self, paths: list[Path]) -> None:
        self.page()
        o = self.current_options()
        problem = check_trim(o.start, o.end)
        if problem:
            self.ctx.notify.emit("Check the trim times", problem, "warning")
            return
        for p in paths:
            if p.suffix.lower() in MEDIA_EXT:
                self.queue.add(ConvertJob(self, p, o))

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        q = self.make_queue(lambda: self.ctx.settings.get("converter.parallel") or 1)
        page, lay = page_container()
        lay.addLayout(page_header(self.icon, "Converter", "Convert, shrink or trim video and audio files",
                                  accent=self.accent))
        card = Card(padding=18, spacing=12)
        self.mode = Segmented([("Video", "video", "video"), ("Audio", "audio", "audio"), ("Shrink", "shrink", "shrink")])
        self.vf, self.vr, self.af, self.aq, self.sz = (ElidedCombo(9) for _ in range(5))  # give way in tight rows
        for combo, items in ((self.vf, VIDEO_FORMATS), (self.vr, RESOLUTIONS), (self.af, AUDIO_FORMATS),
                             (self.aq, AUDIO_QUALITIES), (self.sz, SIZES)):
            for t, v in items:
                combo.addItem(t, v)
        self.sz.setToolTip("Longer videos get a lower resolution.")
        self.target = button("", "folder", kind="ghost", tooltip="Open output folder", on_click=self._open_target)
        self.more_btn = button("Options", "sliders")
        self.more_btn.setCheckable(True)
        self.more_btn.setFixedWidth(T.OPTIONS_BTN_W)
        self.more_btn.toggled.connect(lambda on: self.more.setVisible(on))
        card.add(hbox(self.mode, self.vf, self.vr, self.af, self.aq, self.sz, "stretch", self.target, self.more_btn))

        # options: trim
        self.more = QWidget()
        self.more.setObjectName("Transparent")
        g = QGridLayout(self.more)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        self.t_from, self.t_to = QLineEdit(), QLineEdit()
        self.t_from.setPlaceholderText("from  0:00")
        self.t_to.setPlaceholderText("to  end")
        for e in (self.t_from, self.t_to):
            e.setFixedWidth(120)
        g.addWidget(label("Only a part", "formlabel"), 0, 0)
        g.addLayout(hbox(self.t_from, label("–", "muted"), self.t_to,
                         label("Empty = whole file. “No re-encoding” cuts at the nearest keyframe.", "faint"),
                         "stretch"), 0, 1)
        g.setColumnStretch(1, 1)
        self.more.setVisible(False)
        card.add(self.more)

        self.drop = DropZone("Drop video or audio files here", "", MEDIA_EXT, "convert",
                             filter_name="Video and audio")
        self.drop.files_dropped.connect(self.receive_files)
        card.add(self.drop)
        lay.addWidget(card)
        lay.addWidget(label("Queue", "h2"))
        lay.addWidget(JobList(q, "convert", "Nothing converted yet", ""), 1)

        self._load_options()
        self.mode.changed.connect(lambda *_: self._sync())
        for c in (self.vf, self.vr, self.af, self.aq, self.sz):
            c.currentIndexChanged.connect(lambda *_: self._sync())
        self.ctx.settings.changed.connect(
            lambda k, _v: self._update_target() if k.startswith("converter.") or k == OUTPUT_KEY else None)
        self._sync()
        return page

    def _sync(self) -> None:
        mode = self.mode.value() or "video"
        self.vf.setVisible(mode == "video")
        self.vr.setVisible(mode == "video" and self.vf.currentData() != "mp4copy")
        self.af.setVisible(mode == "audio")
        self.aq.setVisible(mode == "audio" and self.af.currentData() in ("mp3", "m4a", "opus"))
        self.sz.setVisible(mode == "shrink")
        self._update_target()
        self.ctx.settings.set("converter.last_options", self._opts_dict())

    def _update_target(self) -> None:
        if self.ctx.settings.get("converter.next_to_source"):
            self.target.setText("Next to the original")
            self.target.setEnabled(False)
        else:
            d = self.ctx.settings.get_path("converter.output_dir")
            self.target.setText("Folder")  # the name alone ("Converted") read like an option
            self.target.setToolTip(f"Open output folder\n{d}" if d else "Open output folder")
            self.target.setEnabled(True)

    def _open_target(self) -> None:
        d = self.ctx.settings.get_path("converter.output_dir") or output_root() / "Converted"
        d.mkdir(parents=True, exist_ok=True)
        open_in_explorer(d)

    def _opts_dict(self) -> dict:
        o = asdict(self.current_options())
        o.pop("start")
        o.pop("end")  # per file, not remembered
        return o

    def current_options(self) -> ConvOptions:
        if self._page is None:
            raw = self.ctx.settings.get("converter.last_options") or {}
            return ConvOptions(**{k: v for k, v in raw.items() if k in ConvOptions.__dataclass_fields__})
        trim = self.more_btn.isChecked()  # "Only a part" counts while it can be seen: a closed panel = whole file
        return ConvOptions(mode=self.mode.value() or "video", vformat=self.vf.currentData(), height=self.vr.currentData(),
                           aformat=self.af.currentData(), aquality=self.aq.currentData(), size_mb=self.sz.currentData(),
                           start=self.t_from.text().strip() if trim else "", end=self.t_to.text().strip() if trim else "")

    def _load_options(self) -> None:
        raw = self.ctx.settings.get("converter.last_options") or {}
        o = ConvOptions(**{k: v for k, v in raw.items() if k in ConvOptions.__dataclass_fields__})
        self.mode.set_value(o.mode)
        for combo, v in ((self.vf, o.vformat), (self.vr, o.height), (self.af, o.aformat), (self.aq, o.aquality),
                         (self.sz, o.size_mb)):
            combo.setCurrentIndex(max(0, combo.findData(v)))
