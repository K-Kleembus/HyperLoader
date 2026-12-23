"""Transcribe: speech in audio/video files -> subtitles (SRT/VTT) or plain text, offline with Whisper."""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QGridLayout, QWidget

from ..core import errors, subtitles
from ..core import theme as T
from ..core.engines import PythonEngine, engine_env
from ..core.jobs import Job
from ..core.module import ToolModule
from ..core.paths import CACHE_DIR, MODELS_DIR, OUTPUT_KEY, WORKERS_DIR, open_in_explorer, output_root
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..ui.job_list import JobList
from ..ui.widgets import Banner, Card, button, hbox, label, page_container, page_header
from ..ui.drop_zone import DropZone
from ..ui.controls import ElidedCombo, Segmented
from .converter import MEDIA_EXT
from .ytdlp_options import SUBTITLE_FORMATS
from .ytdlp_info import language_name

ACCENT = T.Accent("#E8590C", "#F5B83D", on_accent="#1C1C1C")
MODELS = [
    ("Automatic – best for this PC", "auto"),
    ("Turbo – best quality (1.6 GB)", "large-v3-turbo"),
    ("Small – fast (0.5 GB)", "small"),
    ("Base – fastest, rough (0.15 GB)", "base"),
]
# languages Whisper knows well; "" = detect it
LANGS = ["en", "de", "fr", "es", "it", "pt", "nl", "pl", "tr", "ru", "uk", "cs", "sv", "da", "no", "fi", "el", "hu",
         "ro", "ar", "he", "hi", "ja", "ko", "zh", "id", "vi", "th"]
LINE = 42          # characters per subtitle line (two lines per cue)
CUE_SECONDS = 6.0  # longest a cue stays on screen


class SpeechEngine(PythonEngine):
    id = "ai-speech"
    name = "AI engine (speech)"
    description = "Python & faster-whisper for Transcribe."
    main_package = "faster-whisper"
    torch = False
    packages_cpu = ["faster-whisper"]
    # CTranslate2 needs the CUDA 12 / cuDNN 9 libraries, which come as pip packages
    packages_gpu = ["faster-whisper", "nvidia-cublas-cu12", "nvidia-cudnn-cu12==9.*"]
    device_key = "transcribe.device"
    gpu_min_driver = 525  # CUDA 12 (CTranslate2) …
    gpu_min_cc = 5.0      # … runs on older cards than PyTorch's build
    size_gpu, size_cpu = "approx. 1.3 GB", "approx. 250 MB"
    space_gpu_gb, space_cpu_gb = 3.0, 1.0


@dataclass
class TrOptions:
    task: str = "transcribe"     # transcribe | translate (to English)
    language: str = ""           # "" = detect
    format: str = "srt"
    model: str = "auto"


# ====================================================================== words -> cues
def _split_lines(text: str) -> list[str]:
    """One or two balanced lines."""
    if len(text) <= LINE:
        return [text]
    mid = len(text) // 2
    spaces = [i for i, c in enumerate(text) if c == " "]
    if not spaces:
        return [text]
    cut = min(spaces, key=lambda i: abs(i - mid))
    return [text[:cut].strip(), text[cut:].strip()]


def build_cues(segments: list[dict]) -> list[subtitles.Cue]:
    """Whisper segments (with word timings) -> readable subtitle cues: at most two lines of ~42 characters,
    at most ~6 s, new cue after a sentence end or a pause."""
    cues: list[subtitles.Cue] = []

    def flush(words: list) -> None:
        text = "".join(w[2] for w in words).strip()
        text = re.sub(r"\s+", " ", text)
        if text:
            cues.append(subtitles.Cue(int(words[0][0] * 1000), int(words[-1][1] * 1000), _split_lines(text)))

    for seg in segments:
        words = seg.get("words") or [[seg["start"], seg["end"], " " + seg["text"]]]
        cur: list = []
        for w in words:
            if cur:
                text = "".join(x[2] for x in cur).strip()
                too_long = len(text) + len(w[2]) > 2 * LINE
                too_slow = w[1] - cur[0][0] > CUE_SECONDS
                pause = w[0] - cur[-1][1] > 1.0
                sentence = text.endswith((".", "?", "!", "…")) and len(text) > LINE * 0.6
                if too_long or too_slow or pause or sentence:
                    flush(cur)
                    cur = []
            cur.append(w)
        if cur:
            flush(cur)
    # never overlap, never flash by
    for a, b in zip(cues, cues[1:]):
        a.end = min(max(a.end, a.start + 700), b.start)
    return cues


def render(cues: list[subtitles.Cue], fmt: str) -> str:
    return {"srt": subtitles.to_srt, "vtt": subtitles.to_vtt}.get(fmt, subtitles.to_text)(cues)


# ====================================================================== job
class TranscribeJob(Job):
    kind_icon = "subtitles"
    retryable = True

    def __init__(self, module: "TranscribeModule", src: Path, opts: TrOptions) -> None:
        what = "Translate to English" if opts.task == "translate" else "Transcribe"
        lang = language_name(opts.language) if opts.language else "language detected"
        fmt = next(t for t, v in SUBTITLE_FORMATS if v == opts.format)
        super().__init__(module.id, src.name, f"{what} · {lang} · {fmt}")
        self.module, self.src, self.opts = module, src, opts
        self.proc: ProcessRunner | None = None
        self.tail: list[str] = []
        work = CACHE_DIR / "transcribe"
        work.mkdir(parents=True, exist_ok=True)
        jid = uuid.uuid4().hex
        self.job_file, self.seg_file = work / f"{jid}.json", work / f"{jid}.segments.json"

    def clone(self) -> "Job":
        return TranscribeJob(self.module, self.src, self.opts)

    def _start(self) -> None:
        if not self.src.exists():
            self.fail("File not found")
            return
        py = self.module.engine.locate()
        if not py:
            self.fail("Install the AI engine first.")
            return
        s = self.module.ctx.settings
        model_dir = s.get_path("transcribe.model_dir") or MODELS_DIR / "whisper"
        model_dir.mkdir(parents=True, exist_ok=True)
        ff = self.module.ctx.components.get("ffmpeg").locate()
        self.job_file.write_text(json.dumps({
            "file": str(self.src), "ffmpeg": str(ff) if ff else "", "model":self.opts.model, "model_dir": str(model_dir),
            "language": self.opts.language, "task": self.opts.task, "device": s.get("transcribe.device"),
            "out": str(self.seg_file)}, ensure_ascii=False), encoding="utf-8")
        self.log.section("Transcribe")
        self.log.write(f"File: {self.src}")
        self.proc = ProcessRunner(py, ["-u", str(WORKERS_DIR / "transcribe.py"), str(self.job_file)],
                                  env=engine_env(), parent=self)
        self.log.write(self.proc.command_line())
        self.proc.line.connect(self.guarded(self._on_line))
        self.proc.finished.connect(self.guarded(self._on_exit))
        self.update(None, "Starting AI engine …")
        self.proc.start()

    def _on_line(self, line: str) -> None:
        if not line.startswith("@@HL "):
            self.tail = (self.tail + [line])[-15:]
            self.log.write(line)
            return
        try:
            ev = json.loads(line[5:])
        except ValueError:
            return
        kind = ev["event"]
        if kind == "status":
            self.update(None, ev["text"])
        elif kind == "download":
            self.update(None, f"Downloading speech model … {ev['pct']}%")
        elif kind == "info":
            self.log.write(f"Language: {ev['language']} ({ev['probability']:.0%}) · {ev['duration']:.0f} s · "
                           f"{ev['model']} on {ev['device']}")
            self.update(0, f"Listening … ({ev['device']})")
        elif kind == "progress":
            text = ev.get("text", "")
            self.update(float(ev["pct"]), f"{ev['pct']}% · “{text}”" if text else f"{ev['pct']}%")
        elif kind == "done":
            self.guarded(self._write_result, "Couldn't save the transcript")()
        elif kind == "error":
            self.fail(errors.friendly(ev.get("message", "")))

    def _write_result(self) -> None:
        try:
            data = json.loads(self.seg_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            self.log.write(f"Result file unreadable: {e}")
            self.fail("The AI engine gave no result. Try again.")
            return
        cues = build_cues(data["segments"])
        if not cues:
            self.fail("No speech found in this file.")
            return
        lang = "en" if self.opts.task == "translate" else (data.get("language") or self.opts.language or "")
        s = self.module.ctx.settings
        folder = self.src.parent if s.get("transcribe.next_to_source") else \
            (s.get_path("transcribe.output_dir") or output_root() / "Transcripts")
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:  # drive gone, no write access: an hour of listening must not be lost
            self.log.write(f"Can't write to {folder} ({e}), saving to the standard folder instead")
            folder = output_root() / "Transcripts"
            folder.mkdir(parents=True, exist_ok=True)
        name = f"{self.src.stem}.{lang}" if lang else self.src.stem
        dst = folder / f"{name}.{self.opts.format}"
        n = 2
        while dst.exists():
            dst = folder / f"{name} ({n}).{self.opts.format}"
            n += 1
        dst.write_text(render(cues, self.opts.format), encoding="utf-8")
        self.outputs = [dst]
        self.succeed(f"{len(cues)} lines · {language_name(lang) if lang else ''}".rstrip(" ·"))

    def _on_exit(self, code: int) -> None:
        for f in (self.job_file, self.seg_file):
            f.unlink(missing_ok=True)
        if not self.state.finished:
            self.fail(errors.crash("The AI engine", code, self.tail))

    def _cancel(self) -> None:
        if self.proc:
            self.proc.kill()


# ====================================================================== module
class TranscribeModule(ToolModule):
    id = "transcribe"
    title = "Transcribe"
    icon = "subtitles"
    accent = ACCENT
    category = "tools"
    description = "Turn speech into subtitles or text with AI. Works offline."

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.engine = SpeechEngine()

    def components(self):
        return [self.engine]

    def file_extensions(self) -> set[str]:
        return MEDIA_EXT

    def settings_fields(self) -> list[Field]:
        return [
            Field("transcribe.output_dir", "Output folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / "Transcripts")),
            Field("transcribe.next_to_source", "Save next to the original", "bool", False, section="Save locations",
                  help="Video players then load the subtitles by themselves."),
            Field("transcribe.model_dir", "Speech model folder", "folder", section="Save locations",
                  default_factory=lambda: str(MODELS_DIR / "whisper")),
            Field("transcribe.device", "Compute on", "choice", "auto", section="AI engine",
                  choices=[("Automatic (GPU if available)", "auto"), ("CPU only", "cpu")],
                  help="“CPU only” also installs the much smaller CPU version of the AI engine."),
        ]

    def receive_files(self, paths: list[Path]) -> None:
        self.page()
        if not self.engine.installed:
            self.ctx.notify.emit("Install the AI engine first", "", "warning")
            return
        o = self.current_options()
        for p in paths:
            if p.suffix.lower() in MEDIA_EXT:
                self.queue.add(TranscribeJob(self, p, o))

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        q = self.make_queue(lambda: 1)
        page, lay = page_container()
        lay.addLayout(page_header(self.icon, "Transcribe", "Speech to subtitles or text with AI",
                                  accent=self.accent))
        self.engine_banner = Banner("", "warning")
        lay.addWidget(self.engine_banner)

        card = Card(padding=18, spacing=12)
        self.task = Segmented([("Transcribe", "transcribe", "subtitles"), ("Translate to English", "translate", "globe")])
        self.lang = ElidedCombo(10)
        self.lang.setToolTip("Language that is spoken")
        self.lang.addItem("Detect language", "")
        for code in sorted(LANGS, key=language_name):
            self.lang.addItem(language_name(code), code)
        self.lang.setMaxVisibleItems(18)
        self.fmt = ElidedCombo(7)
        for t, v in SUBTITLE_FORMATS:
            self.fmt.addItem(t, v)
        self.fmt.setItemData(0, "Subtitles for every video player", Qt.ToolTipRole)
        self.fmt.setItemData(1, "Subtitles for web players", Qt.ToolTipRole)
        self.fmt.setItemData(2, "Spoken text only, as a transcript", Qt.ToolTipRole)
        self.target = button("", "folder", kind="ghost", tooltip="Open output folder", on_click=self._open_target)
        self.more_btn = button("Options", "sliders")
        self.more_btn.setCheckable(True)
        self.more_btn.setFixedWidth(T.OPTIONS_BTN_W)
        self.more_btn.toggled.connect(lambda on: self.more.setVisible(on))
        card.add(hbox(self.task, self.lang, self.fmt, "stretch", self.target, self.more_btn))

        self.more = QWidget()
        self.more.setObjectName("Transparent")
        g = QGridLayout(self.more)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        self.model = QComboBox()
        for t, v in MODELS:
            self.model.addItem(t, v)
        self.model.setMinimumWidth(260)
        g.addWidget(label("Speech model", "formlabel"), 0, 0)
        g.addLayout(hbox(self.model, label("Automatic: Turbo with an NVIDIA graphics card, otherwise Small.", "faint"),
                         "stretch"), 0, 1)
        g.setColumnStretch(1, 1)
        self.more.setVisible(False)
        card.add(self.more)

        self.drop = DropZone("Drop video or audio files here", "", MEDIA_EXT, "subtitles",
                             filter_name="Video and audio")
        self.drop.files_dropped.connect(self.receive_files)
        card.add(self.drop)
        lay.addWidget(card)
        lay.addWidget(label("Queue", "h2"))
        lay.addWidget(JobList(q, "subtitles", "Nothing transcribed yet", ""), 1)

        self._load_options()
        self.task.changed.connect(lambda *_: self._save_options())
        for c in (self.lang, self.fmt, self.model):
            c.currentIndexChanged.connect(lambda *_: self._save_options())
        self.ctx.settings.changed.connect(
            lambda k, _v: self._update_target() if k.startswith("transcribe.") or k == OUTPUT_KEY else None)
        self.engine.status_changed.connect(lambda: self._update_engine_banner())
        self._update_engine_banner()
        self._update_target()
        return page

    def _update_target(self) -> None:
        if self.ctx.settings.get("transcribe.next_to_source"):
            self.target.setText("Next to the original")
            self.target.setEnabled(False)
        else:
            d = self.ctx.settings.get_path("transcribe.output_dir")
            self.target.setText("Folder")
            self.target.setToolTip(f"Open output folder\n{d}" if d else "Open output folder")
            self.target.setEnabled(True)

    def _open_target(self) -> None:
        d = self.ctx.settings.get_path("transcribe.output_dir") or output_root() / "Transcripts"
        d.mkdir(parents=True, exist_ok=True)
        open_in_explorer(d)

    def current_options(self) -> TrOptions:
        if self._page is None:
            raw = self.ctx.settings.get("transcribe.last_options") or {}
            return TrOptions(**{k: v for k, v in raw.items() if k in TrOptions.__dataclass_fields__})
        return TrOptions(task=self.task.value() or "transcribe", language=self.lang.currentData(),
                         format=self.fmt.currentData(), model=self.model.currentData())

    def _load_options(self) -> None:
        raw = self.ctx.settings.get("transcribe.last_options") or {}
        o = TrOptions(**{k: v for k, v in raw.items() if k in TrOptions.__dataclass_fields__})
        self.task.set_value(o.task)
        for combo, v in ((self.lang, o.language), (self.fmt, o.format), (self.model, o.model)):
            combo.setCurrentIndex(max(0, combo.findData(v)))

    def _save_options(self) -> None:
        self.ctx.settings.set("transcribe.last_options", asdict(self.current_options()))

    def _update_engine_banner(self, error: str = "") -> None:
        """``error``: why the last install failed - said here, else the banner just asked to install again."""
        if error:
            self._engine_error = error
        b = self.engine_banner
        b.clear_actions()
        if self.engine.installed:
            b.setVisible(False)
            return
        err = getattr(self, "_engine_error", "")
        b.set(f"Installing the AI engine failed: {err}" if err else
              f"AI engine isn't installed. Download size: {self.engine.install_size_hint()}.", "warning")
        b.add_action("Install now", self._install_engine, kind="primary")
        b.setVisible(True)

    def _install_engine(self) -> None:
        if any(getattr(j, "is_maintenance", False) and not j.state.finished for j in self.queue.jobs):
            return
        self._engine_error = ""
        self.ctx.run_component_job(self.engine, install=True, queue=self.queue,
                                   on_done=lambda j: self._update_engine_banner(j.error))
        self.engine_banner.set("Installing the AI engine.", "info")
        self.engine_banner.clear_actions()
