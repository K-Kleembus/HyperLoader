"""External components (tools, runtimes, the app itself) with version + update handling.

Each component knows how to find itself, read its version, check the latest
version online and update/install itself. The Settings > Komponenten page and
the startup update check are built purely on this interface, so a new tool is
just a new ``Component`` subclass.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..version import APP_NAME, UPDATE_REPO, VERSION
from . import net
from .paths import APP_DIR, BIN_DIR, CACHE_DIR, CREATE_NO_WINDOW, FROZEN, LOG_DIR
from .process import run_capture, run_streaming
from .settings import Field, settings
from .tasks import run_in_thread

log = logging.getLogger("hyperloader.components")


class Component(QObject):
    status_changed = Signal()

    id = ""
    name = ""
    description = ""
    required = False          # app can't do its main job without it
    auto_update_default = False

    def __init__(self) -> None:
        super().__init__()
        self.installed_version: str | None = None
        self.latest_version: str | None = None
        self.checked = False
        self.checking = False
        self.error = ""

    # ---------------------------------------------------------------- override
    def locate(self) -> Path | None:
        return None

    def read_version(self) -> str | None:
        return None

    def fetch_latest(self) -> str | None:
        return None

    def can_update(self) -> bool:
        return False

    def can_install(self) -> bool:
        return False

    def install_size_hint(self) -> str:
        return ""

    def do_update(self, job) -> str:  # blocking, inside ThreadJob
        raise NotImplementedError

    def do_install(self, job) -> str:  # blocking, inside ThreadJob
        return self.do_update(job)

    # ---------------------------------------------------------------- common
    @property
    def installed(self) -> bool:
        return self.locate() is not None

    @property
    def update_available(self) -> bool:
        return self.can_update() and net.is_newer(self.latest_version, self.installed_version)

    @property
    def auto_update(self) -> bool:
        return bool(settings.get(f"components.{self.id}.auto_update", self.auto_update_default))

    def refresh(self, online: bool = True, done=None) -> None:
        if self.checking:
            if done:
                done(self)
            return
        self.checking = True
        self.status_changed.emit()

        def work():
            installed = self.read_version() if self.installed else None
            latest, err = None, ""
            if online and self.can_update():
                try:
                    latest = self.fetch_latest()
                except Exception as e:  # noqa: BLE001
                    err = f"Update-Prüfung fehlgeschlagen: {e}"
            return installed, latest, err

        def finish(res):
            self.installed_version, latest, self.error = res
            if latest:
                self.latest_version = latest
            self.checked = True
            self.checking = False
            self.status_changed.emit()
            if done:
                done(self)

        def fail(e):
            self.checking = False
            self.error = str(e)
            self.status_changed.emit()

        run_in_thread(work, finish, fail)


# ====================================================================== binary tools
class BinaryTool(Component):
    exe = ""
    version_args: list[str] = ["--version"]
    version_regex = r"(\d+(?:\.\d+)+)"
    github_repo = ""

    @property
    def setting_key(self) -> str:
        return f"tools.{self.id}_path"

    def locate(self) -> Path | None:
        custom = settings.get_path(self.setting_key)
        if custom and custom.is_file():
            return custom
        local = BIN_DIR / self.exe
        if local.is_file():
            return local
        found = shutil.which(self.exe)
        return Path(found) if found else None

    def read_version(self) -> str | None:
        exe = self.locate()
        if not exe:
            return None
        code, out = run_capture([exe, *self.version_args], timeout=30)
        m = re.search(self.version_regex, out)
        return m.group(1) if m else (out.splitlines()[0] if out else None)

    def fetch_latest(self) -> str | None:
        if not self.github_repo:
            return None
        tag = net.github_latest(self.github_repo).get("tag_name", "")
        return tag.lstrip("v") or None


class YtDlpTool(BinaryTool):
    id, name, exe = "ytdlp", "yt-dlp", "yt-dlp.exe"
    description = "Lädt Videos & Audio von YouTube und ~1800 anderen Seiten."
    required = True
    auto_update_default = True  # YouTube changes often, old versions break quickly
    github_repo = "yt-dlp/yt-dlp"
    version_regex = r"(\d{4}\.\d{2}\.\d{2}(?:\.\d+)?)"

    def can_update(self) -> bool:
        return True

    def do_update(self, job) -> str:
        exe = self.locate()
        if not exe:
            raise RuntimeError("yt-dlp.exe nicht gefunden")
        job.update_from_thread(None, "Aktualisiere yt-dlp …")
        code = run_streaming([exe, "-U"], job.log.write)
        if code != 0:
            raise RuntimeError("yt-dlp-Update fehlgeschlagen (siehe Log)")
        return f"yt-dlp ist aktuell ({self.read_version()})"


class DenoTool(BinaryTool):
    id, name, exe = "deno", "Deno", "deno.exe"
    description = "JavaScript-Laufzeit, die yt-dlp für YouTube braucht."
    required = True
    github_repo = "denoland/deno"

    def can_update(self) -> bool:
        return True

    def do_update(self, job) -> str:
        exe = self.locate()
        if not exe:
            raise RuntimeError("deno.exe nicht gefunden")
        job.update_from_thread(None, "Aktualisiere Deno …")
        code = run_streaming([exe, "upgrade"], job.log.write)
        if code != 0:
            raise RuntimeError("Deno-Update fehlgeschlagen (siehe Log)")
        return f"Deno ist aktuell ({self.read_version()})"


class FfmpegTool(BinaryTool):
    id, name, exe = "ffmpeg", "FFmpeg", "ffmpeg.exe"
    description = "Wandelt Audio/Video um (MP3, MP4, Zusammenfügen, Ausschnitte)."
    required = True
    version_args = ["-version"]
    version_regex = r"ffmpeg version (\S+)"


class UvTool(BinaryTool):
    id, name, exe = "uv", "uv", "uv.exe"
    description = "Installiert Python-Laufzeiten für KI-Funktionen (z.B. Instrumentler)."


# ====================================================================== the app itself
class AppComponent(Component):
    id, name = "app", APP_NAME
    description = "Das Programm selbst."

    @property
    def repo(self) -> str:
        return (settings.get("updates.repo") or UPDATE_REPO or "").strip()

    def locate(self) -> Path | None:
        return APP_DIR

    def read_version(self) -> str | None:
        return VERSION

    def can_update(self) -> bool:
        return bool(self.repo) and FROZEN

    def token(self) -> str | None:
        """Access token for a private update repo: from the settings, else from a logged-in GitHub CLI."""
        t = (settings.get("updates.token") or "").strip()
        if t:
            return t
        gh = shutil.which("gh")
        if gh:
            code, out = run_capture([gh, "auth", "token"], timeout=10)
            if code == 0 and out.strip():
                return out.strip().splitlines()[-1]
        return None

    def fetch_latest(self) -> str | None:
        data = net.github_latest(self.repo, self.token())
        self._release = data
        return (data.get("tag_name") or "").lstrip("v") or None

    def do_update(self, job) -> str:
        token = self.token()
        data = getattr(self, "_release", None) or net.github_latest(self.repo, token)
        asset = next((a for a in data.get("assets", []) if a["name"].lower().endswith(".zip")), None)
        if not asset:
            raise RuntimeError("Release enthält keine .zip-Datei")
        zpath = CACHE_DIR / "update" / asset["name"]
        # the API asset URL works for public and (with token) private repos
        net.download(asset["url"], zpath,
                     lambda p, t: job.update_from_thread(p, f"Lade Update … {t}"),
                     lambda: job.cancel_requested, token=token)
        job.update_from_thread(None, "Entpacke …")
        extract = CACHE_DIR / "update" / "extracted"
        shutil.rmtree(extract, ignore_errors=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(extract)
        root = next((p.parent for p in extract.rglob("HyperLoader.exe")), None)
        if root is None:
            raise RuntimeError("HyperLoader.exe nicht im Update gefunden")
        # never downgrade tools that updated themselves in the meantime
        for tool in (root / "bin").glob("*.exe"):
            if (BIN_DIR / tool.name).exists():
                tool.unlink()
        prepare_restart_update(root)
        return f"Update auf {self.latest_version} bereit – wird beim Neustart installiert"


_pending_update: Path | None = None


def prepare_restart_update(new_root: Path) -> None:
    global _pending_update
    _pending_update = new_root


def has_pending_update() -> bool:
    return _pending_update is not None


def launch_pending_update() -> None:
    """Called right before the app quits: copy the new files over and restart."""
    if _pending_update is None:
        return
    # The script lives outside the update folder (it deletes that folder at the end).
    bat = CACHE_DIR / "apply_update.bat"
    log = LOG_DIR / "update.log"
    bat.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"  # paths may contain umlauts
        f"set PID={os.getpid()}\r\n"
        f'echo %date% %time% warte auf Programmende (PID %PID%) >> "{log}"\r\n'
        ":wait\r\n"
        # ping instead of timeout: timeout needs a console, which this hidden script doesn't have
        'tasklist /FI "PID eq %PID%" /NH | find " %PID% " >nul && (ping -n 2 127.0.0.1 >nul & goto wait)\r\n'
        f'echo %date% %time% kopiere neue Dateien >> "{log}"\r\n'
        f'robocopy "{_pending_update}" "{APP_DIR}" /E /XD data engines models Output /R:5 /W:1 /NP /NFL /NDL >> "{log}"\r\n'
        f'echo %date% %time% robocopy fertig (Code %errorlevel%), starte neu >> "{log}"\r\n'
        f'start "" "{APP_DIR / "HyperLoader.exe"}"\r\n'
        f'rmdir /s /q "{CACHE_DIR / "update"}"\r\n',
        encoding="utf-8",
    )
    # Fully detached: survives the app exiting (also when the app runs inside a Windows job object).
    DETACHED_PROCESS, NEW_GROUP, BREAKAWAY = 0x00000008, 0x00000200, 0x01000000
    try:
        subprocess.Popen(["cmd", "/c", str(bat)], close_fds=True,
                         creationflags=DETACHED_PROCESS | NEW_GROUP | BREAKAWAY | CREATE_NO_WINDOW)
    except OSError:  # job doesn't allow breakaway
        subprocess.Popen(["cmd", "/c", str(bat)], close_fds=True,
                         creationflags=DETACHED_PROCESS | NEW_GROUP | CREATE_NO_WINDOW)


# ====================================================================== registry
class ComponentRegistry(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.items: list[Component] = []

    def add(self, c: Component) -> None:
        self.items.append(c)
        c.status_changed.connect(self.changed)
        settings.register([
            Field(f"components.{c.id}.auto_update", f"{c.name} automatisch aktualisieren", "bool",
                  c.auto_update_default),
        ])
        if isinstance(c, BinaryTool):
            settings.register([Field(c.setting_key, f"{c.name} Pfad", "exe", "",
                                     help="Leer lassen = mitgeliefertes Programm im bin-Ordner verwenden",
                                     file_filter="Programme (*.exe)")])

    def get(self, cid: str) -> Component | None:
        return next((c for c in self.items if c.id == cid), None)

    def refresh_all(self, online: bool = True, done=None) -> None:
        pending = {c.id for c in self.items}

        def one_done(c):
            pending.discard(c.id)
            if not pending and done:
                done()

        for c in self.items:
            c.refresh(online, one_done)

    @property
    def updates(self) -> list[Component]:
        return [c for c in self.items if c.update_available]


components = ComponentRegistry()
for _c in (AppComponent(), YtDlpTool(), DenoTool(), FfmpegTool(), UvTool()):
    components.add(_c)
