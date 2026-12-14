"""External components (tools, runtimes, the app itself) with version + update handling.

Each component knows how to find itself, read its version, check the latest
version online and update/install itself. The Settings > Components page and
the startup update check are built purely on this interface, so a new tool is
just a new ``Component`` subclass.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..version import APP_NAME, UPDATE_REPO, VERSION
from . import errors, net
from .paths import APP_DIR, BIN_DIR, CACHE_DIR, FROZEN, LOG_DIR, SYSTEM_DIR, YTDLP_PLUGINS_DIR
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
                    log.warning("update check of %s failed: %s", self.id, e)
                    err = f"Update check failed. {errors.friendly(e)}"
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
            log.warning("status check of %s failed: %s", self.id, e)
            self.error = errors.friendly(e)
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
    description = "Downloads video and audio from YouTube and 1000+ other sites."
    required = True
    auto_update_default = True  # YouTube changes often, old versions break quickly
    github_repo = "yt-dlp/yt-dlp"
    version_regex = r"(\d{4}\.\d{2}\.\d{2}(?:\.\d+)?)"

    def can_update(self) -> bool:
        return True

    def do_update(self, job) -> str:
        exe = self.locate()
        if not exe:
            raise RuntimeError("yt-dlp.exe not found")
        job.update_from_thread(None, "Updating yt-dlp …")
        code = run_streaming([exe, "-U"], job.log.write)
        if code != 0:
            raise RuntimeError("yt-dlp update failed (see log)")
        return f"yt-dlp is up to date ({self.read_version()})"


def ytdlp_speed_args() -> list[str]:
    """yt-dlp options for every download: HLS/DASH fragments over 8 connections, and YouTube's single files
    (throttled per connection) in pieces over 8 connections by our plugin (ytdlp_plugins/…/hl_parallel_http.py,
    falls back to yt-dlp's own download on any problem). Same files as before, only faster.
    --no-plugin-dirs first: plugins the user installed for their own yt-dlp stay out."""
    return ["--concurrent-fragments", "8", "--no-plugin-dirs", "--plugin-dirs", str(YTDLP_PLUGINS_DIR)]


class DenoTool(BinaryTool):
    id, name, exe = "deno", "Deno", "deno.exe"
    description = "JavaScript runtime that yt-dlp needs for YouTube."
    required = True
    github_repo = "denoland/deno"

    def can_update(self) -> bool:
        return True

    def do_update(self, job) -> str:
        exe = self.locate()
        if not exe:
            raise RuntimeError("deno.exe not found")
        job.update_from_thread(None, "Updating Deno …")
        code = run_streaming([exe, "upgrade"], job.log.write)
        if code != 0:
            raise RuntimeError("Deno update failed (see log)")
        return f"Deno is up to date ({self.read_version()})"


class FfmpegTool(BinaryTool):
    id, name, exe = "ffmpeg", "FFmpeg", "ffmpeg.exe"
    description = "Converts and merges audio and video."
    required = True
    version_args = ["-version"]
    version_regex = r"ffmpeg version (\S+)"


class UvTool(BinaryTool):
    id, name, exe = "uv", "uv", "uv.exe"
    description = "Installs Python runtimes for AI features."


# ====================================================================== the app itself
class AppComponent(Component):
    id, name = "app", APP_NAME
    description = ""

    @property
    def repo(self) -> str:
        return (settings.get("updates.repo") or UPDATE_REPO or "").strip()

    def locate(self) -> Path | None:
        return APP_DIR

    def read_version(self) -> str | None:
        return VERSION

    def can_update(self) -> bool:
        return bool(self.repo) and FROZEN

    @property
    def update_available(self) -> bool:
        # downloaded and waiting for a restart: nothing left to install
        return not has_pending_update() and Component.update_available.fget(self)

    @property
    def has_pending(self) -> bool:
        return has_pending_update()

    @property
    def ready_version(self) -> str | None:
        """Version that is downloaded and gets installed on the next restart."""
        return _pending_version if has_pending_update() else None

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
        # a release has the normal zip and one in the old layout for 1.1.x updaters ("...-legacy-update.zip")
        zips = [a for a in data.get("assets", []) if a["name"].lower().endswith(".zip")]
        asset = next((a for a in zips if "legacy" not in a["name"].lower()), zips[0] if zips else None)
        if not asset:
            raise RuntimeError("Release contains no .zip file")
        zpath = CACHE_DIR / "update" / asset["name"]
        # the API asset URL works for public and (with token) private repos
        net.download(asset["url"], zpath,
                     lambda p, t: job.update_from_thread(p, f"Downloading update … {t}"),
                     lambda: job.cancel_requested, token=token)
        want = self._expected_sha(data, asset, token)
        if want and sha256_of(zpath) != want:  # damaged on the way (or swapped): never install it
            zpath.unlink(missing_ok=True)
            raise RuntimeError("The update file arrived damaged. Try again.")
        job.update_from_thread(None, "Extracting …")
        extract = CACHE_DIR / "update" / "extracted"
        shutil.rmtree(extract, ignore_errors=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(extract)
        root = next((p.parent for p in extract.rglob("HyperLoader.exe")), None)
        if root is None:
            raise RuntimeError("HyperLoader.exe not found in the update")
        # never downgrade tools that updated themselves in the meantime
        for tool in [*(root / "System" / "bin").glob("*.exe"), *(root / "bin").glob("*.exe")]:
            if (BIN_DIR / tool.name).exists():
                tool.unlink()
        prepare_restart_update(root, (data.get("tag_name") or "").lstrip("v"))
        return "Restart required"


    @staticmethod
    def _expected_sha(data: dict, asset: dict, token: str | None) -> str | None:
        """The zip's SHA-256 as published: GitHub's own digest of the asset, else the .sha256 file next to it."""
        digest = str(asset.get("digest") or "")
        if digest.lower().startswith("sha256:"):
            return digest.split(":", 1)[1].strip().lower()
        side = next((a for a in data.get("assets", []) if a.get("name", "").lower() == asset["name"].lower() + ".sha256"),
                    None)
        if not side:
            return None  # older releases: nothing to compare with
        f = net.download(side["url"], CACHE_DIR / "update" / side["name"], token=token)
        word = (f.read_text(encoding="utf-8", errors="replace").split() or [""])[0].lower()
        return word if re.fullmatch(r"[0-9a-f]{64}", word) else None


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_pending_update: Path | None = None
_pending_version: str | None = None
_restart_after_update = False

# exists while an update is being applied; HyperLoader.exe waits for it to go away
# instead of starting a half-copied app (see tools/launcher.cs, workers/apply_update.py)
UPDATE_LOCK = SYSTEM_DIR / "updating.lock"


def prepare_restart_update(new_root: Path, version: str | None = None) -> None:
    global _pending_update, _pending_version
    _pending_update, _pending_version = new_root, version


def has_pending_update() -> bool:
    return _pending_update is not None


def set_restart_after_update(on: bool) -> None:
    """True: the app opens again once the update is installed ("Restart now").
    False (default): closing the app installs the update and it stays closed."""
    global _restart_after_update
    _restart_after_update = on


def launch_pending_update() -> None:
    """Called right before the app quits: copy the new files over (and restart if asked to)."""
    if _pending_update is None:
        return
    # Run the updater with the NEW version's python (the installed runtime must not be locked)
    # and the NEW version's updater script. No console tools involved - those hang without a console.
    new = _pending_update
    sys_dir = new / "System" if (new / "System").is_dir() else new
    pyw = sys_dir / "runtime" / "pythonw.exe"
    script = sys_dir / "app" / "hyperloader" / "workers" / "apply_update.py"
    args = [str(pyw), "-E", "-s", str(script), str(os.getpid()), str(new), str(APP_DIR), str(LOG_DIR / "update.log")]
    if _restart_after_update:
        args.append("--restart")
    try:  # from now on until the files are in place, HyperLoader.exe waits instead of starting
        UPDATE_LOCK.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        log.warning("could not write %s", UPDATE_LOCK)
    DETACHED_PROCESS, NEW_GROUP, BREAKAWAY = 0x00000008, 0x00000200, 0x01000000
    try:  # break away from job objects so it survives the app exiting
        subprocess.Popen(args, cwd=str(new), close_fds=True, creationflags=DETACHED_PROCESS | NEW_GROUP | BREAKAWAY)
    except OSError:  # job doesn't allow breakaway
        subprocess.Popen(args, cwd=str(new), close_fds=True, creationflags=DETACHED_PROCESS | NEW_GROUP)


def cleanup_old_update() -> None:
    """Remove leftovers of an applied update (called at startup)."""
    shutil.rmtree(CACHE_DIR / "update", ignore_errors=True)
    for name in ("runtime", "app"):  # the updater's swap leftovers, if a file was still locked then
        for tail in (".old", ".new"):
            shutil.rmtree(SYSTEM_DIR / f"{name}{tail}", ignore_errors=True)
    for leftover in (APP_DIR / "HyperLoader.exe.old", UPDATE_LOCK):
        try:
            leftover.unlink(missing_ok=True)
        except OSError:
            pass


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
            Field(f"components.{c.id}.auto_update", f"Update {c.name} automatically", "bool",
                  c.auto_update_default),
        ])
        if isinstance(c, BinaryTool):
            settings.register([Field(c.setting_key, f"{c.name} path", "exe", "",
                                     help="Leave empty to use the bundled program in the bin folder",
                                     file_filter="Programs (*.exe)")])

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
