"""Instrumentler: removes vocals from songs with an AI model (audio-separator)."""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QWidget

from ..core import audio_fx, errors
from ..core import theme as T
from ..core.engines import PythonEngine, engine_env
from ..core.jobs import Job
from ..core.module import ToolModule
from ..core.paths import MODELS_DIR, OUTPUT_KEY, WORKERS_DIR, open_in_explorer, output_root
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..core.tasks import run_in_thread
from ..core.theme import ACCENT_PINK_YELLOW
from ..ui.job_list import JobList
from ..ui.widgets import Banner, Card, button, hbox, label, page_container, page_header
from ..ui.drop_zone import DropZone
from ..ui.controls import ElidedCombo, Segmented

log = logging.getLogger("hyperloader.instrumentler")

AUDIO_EXT = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".wma", ".aif", ".aiff",
             ".webm", ".mp4", ".mkv"}

MODELS = [
    ("BS-RoFormer – best quality (recommended)", "model_bs_roformer_ep_317_sdr_12.9755.ckpt"),
    ("MelBand RoFormer Instrumental (becruily)", "mel_band_roformer_instrumental_becruily.ckpt"),
    ("Karaoke – keeps backing vocals (becruily)", "mel_band_roformer_karaoke_becruily.ckpt"),
    ("MDX-Net Inst HQ5 – fast, good without a GPU", "UVR-MDX-NET-Inst_HQ_5.onnx"),
]
FORMATS = [("WAV (lossless)", "WAV"), ("FLAC (lossless, smaller than WAV)", "FLAC"), ("MP3 320k", "MP3")]


def _semitone_text(n: int) -> str:
    if not n:
        return "Original key"
    unit = "semitone" if abs(n) == 1 else "semitones"
    return f"{'+' if n > 0 else '−'}{abs(n)} {unit} ({'higher' if n > 0 else 'lower'})"


KEYS = [(_semitone_text(n), n) for n in range(-6, 7)]
TEMPOS = [("Original tempo" if t == 100 else f"{t}% ({'faster' if t > 100 else 'slower'})", t)
          for t in (75, 80, 85, 90, 95, 100, 105, 110, 115, 120, 125)]


class AudioSeparatorEngine(PythonEngine):
    id = "ai-audio"
    name = "AI engine (audio)"
    description = "Python, PyTorch & audio-separator for Instrumentler."
    main_package = "audio-separator"
    # audioread: needed by audio-separator but not declared as dependency
    packages_gpu = ["audio-separator[gpu]", "audioread"]
    packages_cpu = ["audio-separator[cpu]", "audioread"]
    # diffq-fixed can't be built on Windows and is only needed by old Demucs models
    overrides = ["diffq-fixed ; sys_platform == 'never'", "diffq ; sys_platform == 'never'"]
    custom_python_key = "instrumentler.python"
    device_key = "instrumentler.device"


@dataclass
class SepOptions:
    stems: str = "instrumental"  # instrumental | vocals | both
    model: str = MODELS[0][1]
    format: str = "WAV"
    semitones: int = 0       # key change, done afterwards with FFmpeg (Rubber Band)
    tempo: int = 100         # percent
    analyze: bool = True     # detect tempo (BPM) and key

    def changes(self) -> str:
        """"+2 st · 90%" – empty when key and tempo stay as they are."""
        return audio_fx.change_suffix(self.semitones, self.tempo).strip(" []")


# ====================================================================== engine process
class EngineWorker(QObject):
    """Keeps one python process with the loaded model alive and feeds it jobs one by one."""

    event = Signal(dict)

    def __init__(self, module: "InstrumentlerModule") -> None:
        super().__init__()
        self.module = module
        self.proc: ProcessRunner | None = None
        self.ready = False
        self.device = ""
        self.current: "SeparationJob | None" = None
        self.pending_cmd: dict | None = None
        self.tail: list[str] = []

    def submit(self, job: "SeparationJob", cmd: dict) -> None:
        self.current = job
        if self.proc is None:
            self._start_process(job)
            self.pending_cmd = cmd
        elif not self.ready:
            self.pending_cmd = cmd
        else:
            self._send(cmd)

    def _start_process(self, job: "SeparationJob") -> None:
        py = self.module.engine.locate()
        if not py:
            raise RuntimeError("AI engine is not installed.")
        env = engine_env()
        if self.module.ctx.settings.get("instrumentler.device") == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""
        self.ready = False
        self.tail = []
        self.proc = ProcessRunner(py, ["-u", str(WORKERS_DIR / "separate.py")], env=env, parent=self)
        self.proc.line.connect(self._on_line)
        self.proc.finished.connect(self._on_exit)
        job.update(None, "Starting AI engine …")
        job.log.write("Engine: " + self.proc.command_line())
        self.proc.start()

    def _send(self, cmd: dict) -> None:
        if self.proc:
            self.proc.write(json.dumps(cmd, ensure_ascii=False) + "\n")

    def _on_line(self, line: str) -> None:
        if line.startswith("@@HL "):
            try:
                ev = json.loads(line[5:])
            except ValueError:
                return
            if ev["event"] == "ready":
                self.ready = True
                self.device = ev.get("device", "")
                if self.current:
                    self.current.log.write(f"Engine ready – device: {self.device}")
                if self.pending_cmd:
                    self._send(self.pending_cmd)
                    self.pending_cmd = None
            elif self.current and ev.get("id") in (None, getattr(self.current, "id", None)):  # not a canceled task's
                self.current.on_event(ev)
            return
        self.tail = (self.tail + [line])[-15:]
        if self.current:
            self.current.log.write(line)
            if "Downloading" in line or "download" in line.lower() and "model" in line.lower():
                self.current.update(None, "Downloading AI model …")

    def _on_exit(self, code: int) -> None:
        self.proc = None
        self.ready = False
        job, self.current = self.current, None
        if job and not job.state.finished:
            job.fail(errors.crash("The AI engine", code, self.tail))

    def kill(self) -> None:
        """Cancel: the dying process is cut loose at once, so the next task gets a fresh one instead of being
        sent to it (and failing with "crashed") or receiving its last results."""
        old, self.proc = self.proc, None
        self.ready, self.current, self.pending_cmd = False, None, None
        if old:
            old.line.disconnect(self._on_line)
            old.finished.disconnect(self._on_exit)
            old.finished.connect(old.deleteLater)
            old.kill()

    def stop(self) -> None:
        if self.proc and self.ready:
            self._send({"cmd": "quit"})
        elif self.proc:
            self.proc.kill()

    def job_finished(self, job: "SeparationJob") -> None:
        if self.current is job:
            self.current = None


# ====================================================================== job
class SeparationJob(Job):
    kind_icon = "music"
    retryable = True

    def __init__(self, module: "InstrumentlerModule", file: Path, opts: SepOptions) -> None:
        stem_txt = {"instrumental": "Instrumental", "vocals": "Vocals", "both": "Instrumental + vocals"}[opts.stems]
        model_txt = next((t for t, v in MODELS if v == opts.model), opts.model).split(" – ")[0]
        sub = f"{stem_txt} · {opts.format} · {model_txt}" + (f" · {opts.changes()}" if opts.changes() else "")
        super().__init__(module.id, file.stem, sub)
        self.module, self.file, self.opts = module, file, opts
        self.id = uuid.uuid4().hex
        self.analysis: dict = {}

    def clone(self) -> "Job":
        return SeparationJob(self.module, self.file, self.opts)

    def _start(self) -> None:
        if not self.file.exists():
            self.fail("File not found")
            return
        out_dir = self.module.ctx.settings.get_path("instrumentler.output_dir") or output_root()
        model_dir = self.module.ctx.settings.get_path("instrumentler.model_dir") or MODELS_DIR
        cmd = {"cmd": "separate", "id": self.id, "file": str(self.file), "out_dir": str(out_dir),
               "model": self.opts.model, "model_dir": str(model_dir), "format": self.opts.format,
               "stems": self.opts.stems, "analyze": self.opts.analyze}
        self.log.section("Separation")
        self.log.write(f"File: {self.file}")
        self.log.write(f"Model: {self.opts.model}  Format: {self.opts.format}  Result: {self.opts.stems}")
        self.module.worker.submit(self, cmd)

    def on_event(self, ev: dict) -> None:
        kind = ev["event"]
        if kind == "status":
            self.update(None, ev.get("text", ""))
        elif kind == "progress":
            self.update(float(ev["pct"]), f"Processing … {ev['pct']}%")
        elif kind == "done":
            self.outputs = [Path(p) for p in ev.get("outputs", [])]
            self.module.worker.job_finished(self)
            problem = self.result_problem(self.outputs)
            if problem:
                self.fail(problem)
                return
            self.analysis = ev.get("analysis") or {}
            if self.analysis:
                self.log.write(f"Tempo: {self.analysis.get('bpm')} BPM · Key: {self.analysis.get('key')} "
                               f"(confidence {self.analysis.get('key_confidence')})")
            if not (self.opts.changes() or self.analysis):
                self._finish()
                return
            ff = self.module.ctx.components.get("ffmpeg").locate()
            self.update(None, "Changing key and tempo …" if self.opts.changes() else "Saving tempo and key …")
            run_in_thread(lambda: self._post(ff), lambda _: self._finish(),
                          lambda e: self.fail_error(e, "Couldn't change key/tempo"))
        elif kind == "error":
            self.module.worker.job_finished(self)
            self.fail(errors.friendly(ev.get("message", "")))

    def _post(self, ffmpeg: Path | None) -> None:
        """Worker thread: key/tempo change, then BPM + key tags (as they are after the change)."""
        o = self.opts
        if o.changes():
            if ffmpeg is None:
                raise RuntimeError("FFmpeg was not found (Settings › Updates).")
            self.outputs = [audio_fx.change(ffmpeg, f, o.semitones, o.tempo, self.log.write) for f in self.outputs]
        bpm, key = self.result_tempo_key()
        for f in self.outputs:
            try:
                audio_fx.write_bpm_key(f, bpm, key)
            except Exception as e:  # noqa: BLE001 - tags are a bonus
                self.log.write(f"Couldn't write BPM/key tags to {f.name}: {e}")

    @staticmethod
    def result_problem(outputs: list[Path]) -> str:
        """Why a separation that "finished" has no result (e.g. a model whose parts aren't called
        Instrumental/Vocals), or "" when there are files."""
        if outputs:
            return ""
        return "The model wrote no file. Try another model (Options › Model)."

    def result_tempo_key(self) -> tuple[float, str]:
        """Tempo and key of the result (a key/tempo change moves them too)."""
        bpm = float(self.analysis.get("bpm") or 0) * self.opts.tempo / 100
        key = audio_fx.transpose_key(self.analysis.get("key") or "", self.opts.semitones)
        return bpm, key

    def _finish(self) -> None:
        if self.state.finished:  # canceled meanwhile
            return
        bpm, key = self.result_tempo_key()
        extra = (f" · {round(bpm)} BPM" if bpm else "") + (f" · {key}" if key else "")
        self.succeed(f"Done · {len(self.outputs)} file(s){extra}")

    def _cancel(self) -> None:
        # the model can't be interrupted mid-song -> restart the engine
        self.module.worker.kill()


# ====================================================================== module
class InstrumentlerModule(ToolModule):
    id = "instrumentler"
    title = "Instrumentler"
    icon = "music"
    accent = ACCENT_PINK_YELLOW
    description = "Isolate or remove the vocals of songs with AI."

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.engine = AudioSeparatorEngine()
        self.worker = EngineWorker(self)

    def components(self):
        return [self.engine]

    def file_extensions(self) -> set[str]:
        return AUDIO_EXT

    def settings_fields(self) -> list[Field]:
        return [
            Field("instrumentler.output_dir", "Output folder", "folder", section="Save locations",
                  default_factory=lambda: str(output_root() / "Instrumentals")),
            Field("instrumentler.model_dir", "AI model folder", "folder", section="Save locations",
                  default_factory=lambda: str(MODELS_DIR)),
            Field("instrumentler.device", "Compute on", "choice", "auto", section="AI engine",
                  choices=[("Automatic (GPU if available)", "auto"), ("CPU only", "cpu")],
                  help="“CPU only” also installs the much smaller CPU version of the AI engine."),
            Field("instrumentler.keep_loaded", "Keep model loaded between jobs", "bool", True,
                  section="AI engine", help="Faster for several songs, uses more graphics memory."),
            Field("instrumentler.python", "Use your own Python", "exe", "", section="AI engine",
                  file_filter="Python (python.exe)",
                  help="Optional: python.exe of an environment with audio-separator, instead of HyperLoader's AI engine."),
            Field("instrumentler.custom_model", "Custom model (file name)", "text", "", section="AI engine"),
        ]

    def receive_files(self, paths: list[Path]) -> None:
        self.page()
        if not self.engine.installed:
            self.ctx.notify.emit("Install the AI engine first", "", "warning")
            return
        opts = self.current_options()
        for p in paths:
            if p.suffix.lower() in AUDIO_EXT:
                self.queue.add(SeparationJob(self, p, opts))

    # ---------------------------------------------------------------- page
    def build_page(self) -> QWidget:
        q = self.make_queue(lambda: 1)
        q.activity_changed.connect(self._maybe_unload)
        page, lay = page_container()
        lay.addLayout(page_header(self.icon, "Instrumentler", "Remove vocals with AI", accent=self.accent))

        self.engine_banner = Banner("", "warning")
        lay.addWidget(self.engine_banner)

        card = Card(padding=18, spacing=12)
        self.stems = Segmented([("Instrumental", "instrumental", "music"), ("Vocals only", "vocals", "mic"),
                                ("Both", "both", None)])
        self.model = ElidedCombo(9)  # the choices on the left never get cut off; these two give way instead
        self.fmt = ElidedCombo(6)
        for t, v in FORMATS:
            self.fmt.addItem(t, v)
        self.target = button("", "folder", kind="ghost", tooltip="Open output folder",
                             on_click=lambda: open_in_explorer(
                                 self.ctx.settings.get_path("instrumentler.output_dir") or output_root()))
        self.fx_note = label("", "muted")  # "+2 st · 90%" – a reminder while the options are closed
        self.more_btn = button("Options", "sliders")
        self.more_btn.setCheckable(True)
        self.more_btn.setFixedWidth(T.OPTIONS_BTN_W)
        self.more_btn.toggled.connect(lambda on: self.more.setVisible(on))
        card.add(hbox(self.stems, self.model, self.fmt, "stretch", self.fx_note, self.target, self.more_btn))

        self.more = QWidget()
        self.more.setObjectName("Transparent")
        g = QGridLayout(self.more)
        g.setContentsMargins(2, 4, 0, 0)
        g.setHorizontalSpacing(32)
        g.setVerticalSpacing(8)
        self.key = QComboBox()
        for t, v in KEYS:
            self.key.addItem(t, v)
        self.tempo = QComboBox()
        for t, v in TEMPOS:
            self.tempo.addItem(t, v)
        for c in (self.key, self.tempo):
            c.setMinimumWidth(240)
        self.cb_analyze = QCheckBox("Detect tempo and key")
        rows = [("Key", self.key, "Higher or lower, same speed."),
                ("Tempo", self.tempo, "Faster or slower, same key."),
                ("Analysis", self.cb_analyze, "Shown in the list and saved in the file.")]
        for r, (name, w, hint) in enumerate(rows):
            g.addWidget(label(name, "formlabel"), r, 0)
            g.addLayout(hbox(w, label(hint, "faint"), "stretch"), r, 1)
        g.setColumnStretch(1, 1)
        self.more.setVisible(False)
        card.add(self.more)
        self.drop = DropZone("Drop songs here", "", AUDIO_EXT, "music")
        self.drop.files_dropped.connect(self.receive_files)
        card.add(self.drop)
        lay.addWidget(card)

        lay.addWidget(label("Queue", "h2"))
        lay.addWidget(JobList(q, "music", "No songs yet", ""), 1)

        self._fill_models()
        self._load_options()
        for sig in (self.stems.changed, self.model.currentIndexChanged, self.fmt.currentIndexChanged,
                    self.key.currentIndexChanged, self.tempo.currentIndexChanged, self.cb_analyze.toggled):
            sig.connect(lambda *_: self._save_options())
        self.ctx.settings.changed.connect(self._on_setting)
        self.engine.status_changed.connect(lambda: self._update_engine_banner())
        self._update_engine_banner()
        return page

    def _on_setting(self, key: str, _v) -> None:
        if key == "instrumentler.custom_model":
            self._fill_models()
        if key in ("instrumentler.python", "instrumentler.device"):
            self.worker.stop()
            self.engine.refresh(online=False)
        if key in ("instrumentler.output_dir", OUTPUT_KEY):
            self._update_target()

    def _fill_models(self) -> None:
        cur = self.model.currentData()
        self.model.blockSignals(True)
        self.model.clear()
        for t, v in MODELS:
            self.model.addItem(t, v)
        custom = (self.ctx.settings.get("instrumentler.custom_model") or "").strip()
        if custom:
            self.model.addItem(f"Custom: {custom}", custom)
        i = self.model.findData(cur)
        self.model.setCurrentIndex(max(0, i))
        self.model.blockSignals(False)

    def _update_target(self) -> None:
        d = self.ctx.settings.get_path("instrumentler.output_dir")
        self.target.setText("Folder")
        self.target.setToolTip(f"Open output folder\n{d}" if d else "Open output folder")

    def current_options(self) -> SepOptions:
        if self._page is None:
            raw = self.ctx.settings.get("instrumentler.last_options") or {}
            return SepOptions(**{k: v for k, v in raw.items() if k in SepOptions.__dataclass_fields__})
        return SepOptions(stems=self.stems.value() or "instrumental", model=self.model.currentData(),
                          format=self.fmt.currentData(), semitones=self.key.currentData(),
                          tempo=self.tempo.currentData(), analyze=self.cb_analyze.isChecked())

    def _load_options(self) -> None:
        raw = self.ctx.settings.get("instrumentler.last_options") or {}
        o = SepOptions(**{k: v for k, v in raw.items() if k in SepOptions.__dataclass_fields__})
        self.stems.set_value(o.stems)
        self.model.setCurrentIndex(max(0, self.model.findData(o.model)))
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(o.format)))
        self.key.setCurrentIndex(max(0, self.key.findData(o.semitones)))
        self.tempo.setCurrentIndex(max(0, self.tempo.findData(o.tempo)))
        self.cb_analyze.setChecked(o.analyze)
        self._update_target()
        self._update_fx_note()

    def _save_options(self) -> None:
        self.ctx.settings.set("instrumentler.last_options", asdict(self.current_options()))
        self._update_fx_note()

    def _update_fx_note(self) -> None:
        ch = self.current_options().changes()
        self.fx_note.setText(ch)
        self.fx_note.setToolTip("Applies to the next songs" if ch else "")
        self.fx_note.setVisible(bool(ch))

    def _update_engine_banner(self, error: str = "") -> None:
        """``error``: why the last install failed - said here, else the banner just asked to install again."""
        if error:
            self._engine_error = error
        b = self.engine_banner
        b.clear_actions()
        if self.engine.installed:
            b.setVisible(False)
            self.drop.setEnabled(True)
            return
        err = getattr(self, "_engine_error", "")
        b.set(f"Installing the AI engine failed: {err}" if err else
              f"AI engine isn't installed. Download size: {self.engine.install_size_hint()}.", "warning")
        b.add_action("Install now", self._install_engine, kind="primary")
        b.add_action("Use own Python …", lambda: self.ctx.navigate.emit("settings:instrumentler"))
        b.setVisible(True)

    def _install_engine(self) -> None:
        if any(getattr(j, "is_maintenance", False) and not j.state.finished for j in self.queue.jobs):
            return
        self._engine_error = ""
        self.ctx.run_component_job(self.engine, install=True, queue=self.queue,
                                   on_done=lambda j: self._update_engine_banner(j.error))
        self.engine_banner.set("Installing the AI engine.", "info")
        self.engine_banner.clear_actions()

    def _maybe_unload(self, active: int) -> None:
        if active == 0 and not self.ctx.settings.get("instrumentler.keep_loaded"):
            self.worker.stop()

    def shutdown(self) -> None:
        super().shutdown()
        self.worker.stop()
