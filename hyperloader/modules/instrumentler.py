"""Instrumentler: removes vocals from songs with an AI model (audio-separator)."""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QComboBox, QMessageBox, QWidget

from ..core.engines import PythonEngine, engine_env
from ..core.jobs import Job, JobState
from ..core.module import ToolModule
from ..core.paths import MODELS_DIR, OUTPUT_DIR, WORKERS_DIR, open_in_explorer
from ..core.process import ProcessRunner
from ..core.settings import Field
from ..core.theme import ACCENT_PINK_YELLOW
from ..ui.job_list import JobList
from ..ui.widgets import Banner, Card, DropZone, Segmented, button, hbox, label, page_container, page_header

log = logging.getLogger("hyperloader.instrumentler")

AUDIO_EXT = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".wma", ".aif", ".aiff",
             ".webm", ".mp4", ".mkv"}

MODELS = [
    ("BS-RoFormer – beste Qualität (empfohlen)", "model_bs_roformer_ep_317_sdr_12.9755.ckpt"),
    ("MelBand RoFormer Instrumental (becruily)", "mel_band_roformer_instrumental_becruily.ckpt"),
    ("Karaoke – Backing-Vocals bleiben (becruily)", "mel_band_roformer_karaoke_becruily.ckpt"),
    ("MDX-Net Inst HQ5 – schnell, gut ohne GPU", "UVR-MDX-NET-Inst_HQ_5.onnx"),
]
FORMATS = [("WAV (verlustfrei)", "WAV"), ("FLAC (verlustfrei, kleiner)", "FLAC"), ("MP3 320k", "MP3")]


class AudioSeparatorEngine(PythonEngine):
    id = "ai-audio"
    name = "KI-Engine (Audio)"
    description = "Python + PyTorch + audio-separator für den Instrumentler."
    main_package = "audio-separator"
    # audioread: needed by audio-separator but not declared as dependency
    packages_gpu = ["audio-separator[gpu]", "audioread"]
    packages_cpu = ["audio-separator[cpu]", "audioread"]
    # diffq-fixed can't be built on Windows and is only needed by old Demucs models
    overrides = ["diffq-fixed ; sys_platform == 'never'", "diffq ; sys_platform == 'never'"]
    custom_python_key = "instrumentler.python"


@dataclass
class SepOptions:
    stems: str = "instrumental"  # instrumental | vocals | both
    model: str = MODELS[0][1]
    format: str = "WAV"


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
            raise RuntimeError("KI-Engine ist nicht installiert.")
        env = engine_env()
        if self.module.ctx.settings.get("instrumentler.device") == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""
        self.ready = False
        self.tail = []
        self.proc = ProcessRunner(py, ["-u", str(WORKERS_DIR / "separate.py")], env=env, parent=self)
        self.proc.line.connect(self._on_line)
        self.proc.finished.connect(self._on_exit)
        job.update(None, "Starte KI-Engine …")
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
                    self.current.log.write(f"Engine bereit – Gerät: {self.device}")
                if self.pending_cmd:
                    self._send(self.pending_cmd)
                    self.pending_cmd = None
            elif self.current:
                self.current.on_event(ev)
            return
        self.tail = (self.tail + [line])[-15:]
        if self.current:
            self.current.log.write(line)
            if "Downloading" in line or "download" in line.lower() and "model" in line.lower():
                self.current.update(None, "Lade KI-Modell herunter (nur beim ersten Mal) …")

    def _on_exit(self, code: int) -> None:
        self.proc = None
        self.ready = False
        job, self.current = self.current, None
        if job and not job.state.finished:
            hint = next((t for t in reversed(self.tail) if "Error" in t or "error" in t), "")
            job.fail(f"KI-Engine wurde unerwartet beendet{': ' + hint[:160] if hint else ''}")

    def kill(self) -> None:
        if self.proc:
            self.proc.kill()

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
        stem_txt = {"instrumental": "Instrumental", "vocals": "Gesang", "both": "Instrumental + Gesang"}[opts.stems]
        model_txt = next((t for t, v in MODELS if v == opts.model), opts.model).split(" – ")[0]
        super().__init__(module.id, file.stem, f"{stem_txt} · {opts.format} · {model_txt}")
        self.module, self.file, self.opts = module, file, opts
        self.id = uuid.uuid4().hex

    def clone(self) -> "Job":
        return SeparationJob(self.module, self.file, self.opts)

    def _start(self) -> None:
        if not self.file.exists():
            self.fail("Datei nicht gefunden")
            return
        out_dir = self.module.ctx.settings.get_path("instrumentler.output_dir") or OUTPUT_DIR
        model_dir = self.module.ctx.settings.get_path("instrumentler.model_dir") or MODELS_DIR
        cmd = {"cmd": "separate", "id": self.id, "file": str(self.file), "out_dir": str(out_dir),
               "model": self.opts.model, "model_dir": str(model_dir), "format": self.opts.format,
               "stems": self.opts.stems}
        self.log.section("Trennung")
        self.log.write(f"Datei: {self.file}")
        self.log.write(f"Modell: {self.opts.model}  Format: {self.opts.format}  Ergebnis: {self.opts.stems}")
        self.module.worker.submit(self, cmd)

    def on_event(self, ev: dict) -> None:
        kind = ev["event"]
        if kind == "status":
            self.update(None, ev.get("text", ""))
        elif kind == "progress":
            self.update(float(ev["pct"]), f"Verarbeite … {ev['pct']} %")
        elif kind == "done":
            self.outputs = [Path(p) for p in ev.get("outputs", [])]
            self.module.worker.job_finished(self)
            self.succeed(f"Fertig · {len(self.outputs)} Datei(en)")
        elif kind == "error":
            self.module.worker.job_finished(self)
            self.fail(ev.get("message", "Fehler"))

    def _cancel(self) -> None:
        # the model can't be interrupted mid-song -> restart the engine
        self.module.worker.kill()


# ====================================================================== module
class InstrumentlerModule(ToolModule):
    id = "instrumentler"
    title = "Instrumentler"
    icon = "music"
    accent = ACCENT_PINK_YELLOW
    description = "Entfernt mit KI den Gesang aus Songs – oder holt nur den Gesang heraus."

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
            Field("instrumentler.output_dir", "Ausgabeordner", "folder", section="Speicherorte",
                  default_factory=lambda: str(OUTPUT_DIR / "Instrumentals")),
            Field("instrumentler.model_dir", "Modell-Ordner", "folder", section="Speicherorte",
                  default_factory=lambda: str(MODELS_DIR),
                  help="KI-Modelle werden beim ersten Benutzen automatisch hierhin geladen (je 0,2–1 GB)."),
            Field("instrumentler.device", "Rechnen auf", "choice", "auto", section="KI-Engine",
                  choices=[("Automatisch (GPU wenn vorhanden)", "auto"), ("Nur CPU", "cpu")]),
            Field("instrumentler.keep_loaded", "Modell zwischen Aufträgen geladen lassen", "bool", True,
                  section="KI-Engine", help="Schneller bei mehreren Songs, belegt aber Grafikspeicher."),
            Field("instrumentler.python", "Eigenes Python verwenden", "exe", "", section="KI-Engine",
                  file_filter="Python (python.exe)",
                  help="Optional: python.exe einer Umgebung mit audio-separator, statt der KI-Engine von HyperLoader."),
            Field("instrumentler.custom_model", "Eigenes Modell (Dateiname)", "text", "", section="KI-Engine",
                  help="Beliebiger Modellname aus audio-separator --list_models. Erscheint dann in der Auswahl."),
        ]

    def receive_files(self, paths: list[Path]) -> None:
        self.page()
        if not self.engine.installed:
            self.ctx.notify.emit("KI-Engine fehlt", "Bitte zuerst die KI-Engine installieren.", "warning")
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
        lay.addLayout(page_header(self.icon, "Instrumentler", "Gesang entfernen mit KI – in Studioqualität"))

        self.engine_banner = Banner("", "warning")
        lay.addWidget(self.engine_banner)

        card = Card(padding=18, spacing=12)
        self.stems = Segmented([("Instrumental", "instrumental", "music"), ("Nur Gesang", "vocals", "mic"),
                                ("Beides", "both", None)])
        self.model = QComboBox()
        self.fmt = QComboBox()
        for t, v in FORMATS:
            self.fmt.addItem(t, v)
        self.target = button("", "folder", kind="ghost", tooltip="Ausgabeordner öffnen",
                             on_click=lambda: open_in_explorer(
                                 self.ctx.settings.get_path("instrumentler.output_dir") or OUTPUT_DIR))
        card.add(hbox(self.stems, self.model, self.fmt, "stretch", self.target))
        self.drop = DropZone("Songs hierher ziehen", "oder klicken zum Auswählen · auch ganze Ordner · MP3, WAV, FLAC, M4A …",
                             AUDIO_EXT, "music")
        self.drop.files_dropped.connect(self.receive_files)
        card.add(self.drop)
        lay.addWidget(card)

        lay.addLayout(hbox(label("Warteschlange", "h2"), "stretch",
                           button("Fertige entfernen", "clear", on_click=q.clear_finished),
                           button("Alle abbrechen", "cancel", on_click=self._cancel_all)))
        lay.addWidget(JobList(q, "music", "Noch keine Songs",
                              "Zieh Audio-Dateien in das Feld oben. Das Ergebnis landet im Ausgabeordner."), 1)

        self._fill_models()
        self._load_options()
        for sig in (self.stems.changed, self.model.currentIndexChanged, self.fmt.currentIndexChanged):
            sig.connect(lambda *_: self._save_options())
        self.ctx.settings.changed.connect(self._on_setting)
        self.engine.status_changed.connect(self._update_engine_banner)
        self._update_engine_banner()
        return page

    def _on_setting(self, key: str, _v) -> None:
        if key == "instrumentler.custom_model":
            self._fill_models()
        if key in ("instrumentler.python", "instrumentler.device"):
            self.worker.stop()
            self.engine.refresh(online=False)
        if key == "instrumentler.output_dir":
            self._update_target()

    def _fill_models(self) -> None:
        cur = self.model.currentData()
        self.model.blockSignals(True)
        self.model.clear()
        for t, v in MODELS:
            self.model.addItem(t, v)
        custom = (self.ctx.settings.get("instrumentler.custom_model") or "").strip()
        if custom:
            self.model.addItem(f"Eigenes: {custom}", custom)
        i = self.model.findData(cur)
        self.model.setCurrentIndex(max(0, i))
        self.model.blockSignals(False)

    def _update_target(self) -> None:
        d = self.ctx.settings.get_path("instrumentler.output_dir")
        self.target.setText(d.name if d else "")

    def current_options(self) -> SepOptions:
        if self._page is None:
            raw = self.ctx.settings.get("instrumentler.last_options") or {}
            return SepOptions(**{k: v for k, v in raw.items() if k in SepOptions.__dataclass_fields__})
        return SepOptions(stems=self.stems.value() or "instrumental", model=self.model.currentData(),
                          format=self.fmt.currentData())

    def _load_options(self) -> None:
        raw = self.ctx.settings.get("instrumentler.last_options") or {}
        o = SepOptions(**{k: v for k, v in raw.items() if k in SepOptions.__dataclass_fields__})
        self.stems.set_value(o.stems)
        self.model.setCurrentIndex(max(0, self.model.findData(o.model)))
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(o.format)))
        self._update_target()

    def _save_options(self) -> None:
        self.ctx.settings.set("instrumentler.last_options", asdict(self.current_options()))

    def _update_engine_banner(self) -> None:
        b = self.engine_banner
        b.clear_actions()
        if self.engine.installed:
            b.setVisible(False)
            self.drop.setEnabled(True)
            return
        b.set("Die KI-Engine ist noch nicht installiert. Sie wird einmalig heruntergeladen "
              f"({self.engine.install_size_hint()}) und liegt danach im HyperLoader-Ordner.", "warning")
        b.add_action("Jetzt installieren", self._install_engine, kind="primary")
        b.add_action("Eigenes Python …", lambda: self.ctx.navigate.emit("settings:instrumentler"))
        b.setVisible(True)

    def _install_engine(self) -> None:
        if any(getattr(j, "is_maintenance", False) and not j.state.finished for j in self.queue.jobs):
            return
        self.ctx.run_component_job(self.engine, install=True, queue=self.queue,
                                   on_done=lambda j: self._update_engine_banner())
        self.engine_banner.set("KI-Engine wird installiert – den Fortschritt siehst du unten. "
                               "Du kannst HyperLoader währenddessen normal benutzen.", "info")
        self.engine_banner.clear_actions()

    def _cancel_all(self) -> None:
        if self.queue.active and QMessageBox.question(
                self.page(), "Alle abbrechen", "Alle Aufträge abbrechen?") == QMessageBox.Yes:
            self.queue.cancel_all()

    def _maybe_unload(self, active: int) -> None:
        if active == 0 and not self.ctx.settings.get("instrumentler.keep_loaded"):
            self.worker.stop()

    def shutdown(self) -> None:
        super().shutdown()
        self.worker.stop()
