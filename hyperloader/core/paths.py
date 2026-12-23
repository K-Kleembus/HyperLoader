"""Central place for every filesystem location HyperLoader uses.

Everything lives inside the app folder, so the whole folder can be zipped,
moved or shared and keeps working (portable app).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

# Release layout (built by build.ps1) - the user only sees 4 entries:
#   HyperLoader/HyperLoader.exe   tiny launcher, sets HYPERLOADER_HOME
#   HyperLoader/README.txt
#   HyperLoader/Output/           everything produced
#   HyperLoader/System/           runtime/ (python + PySide6), app/ (this code), bin/, data/, engines/, models/
# In development the repo root is both the app folder and the system folder (no System/ subfolder).
_home = os.environ.get("HYPERLOADER_HOME")
PORTABLE = bool(_home) and Path(_home, "HyperLoader.exe").exists()  # running from a release build
FROZEN = PORTABLE  # kept for compatibility: "is this an installed release?"

if PORTABLE:
    APP_DIR = Path(_home).resolve()
    SYSTEM_DIR = APP_DIR / "System"
else:
    APP_DIR = Path(__file__).resolve().parents[2]
    SYSTEM_DIR = APP_DIR

PACKAGE_DIR = Path(__file__).resolve().parents[1]  # .../hyperloader
WORKERS_DIR = PACKAGE_DIR / "workers"
ASSETS_DIR = PACKAGE_DIR / "assets"
YTDLP_PLUGINS_DIR = PACKAGE_DIR / "ytdlp_plugins"  # loaded by yt-dlp.exe, see ytdlp_speed_args()

PERSONAL = ("data", "engines", "models")     # moved, never replaced
CODE = ("runtime", "app", "bin")             # shipped with every release
OBSOLETE = ("LIESMICH.txt",)                 # files older versions shipped
MIGRATION_LOG: list[str] = []                # written to the app log once logging runs
_BIN_TOOLS = ("yt-dlp", "ffmpeg", "ffprobe", "deno", "uv", "uvx")


def _old_ours(name: str, p: Path) -> bool:
    """Is APP_DIR/<name> really an old HyperLoader folder? Installed into a folder that had other things in it
    (D:\\Apps with someone else's bin/ or data/), those must never be moved or deleted."""
    try:
        if name == "data":
            return any((p / x).exists() for x in ("settings.json", "history.json", "logs"))
        if name == "engines":
            return any((p / x).is_dir() for x in ("ai-audio", "ai-speech"))
        if name == "models":
            return (p / "download_checks.json").exists() or (p / "whisper").is_dir() or any(p.glob("*.ckpt"))
        if name == "app":
            return (p / "hyperloader" / "__init__.py").is_file()
        if name == "runtime":
            return (p / "python.exe").is_file() and (p / "Lib" / "site-packages" / "PySide6").is_dir()
        if name == "bin":  # only our tools (and their .old/.new leftovers from updates)
            names = [x.name.lower() for x in p.iterdir()]
            return bool(names) and all(
                any(x.endswith(t) and x[:-len(t)] in _BIN_TOOLS for t in (".exe", ".old.exe", ".new.exe", ".exe.old"))
                for x in names)  # deno.old.exe (ours), yt-dlp.exe.old (yt-dlp -U)
    except OSError:
        return False
    return False


def migrate_old_layout() -> None:
    """Versions up to 1.1.x kept everything directly in the app folder. After updating (or extracting
    the new zip over such a folder) the app runs from System/: move the personal folders in there and
    delete the old code folders, which are no longer in use."""
    if not PORTABLE or not (SYSTEM_DIR / "runtime").is_dir():
        return
    for name in PERSONAL:
        old, new = APP_DIR / name, SYSTEM_DIR / name
        if not old.is_dir() or new.exists() or not _old_ours(name, old):
            continue
        for attempt in range(30):  # right after an update the updater may still be exiting (it runs from data/)
            try:
                os.replace(old, new)
                MIGRATION_LOG.append(f"moved {name} to System/{name}")
                break
            except OSError as e:
                if attempt == 29:
                    MIGRATION_LOG.append(f"could not move {name} (stays where it is for now): {e}")
                time.sleep(0.5)
    for name in CODE:
        old = APP_DIR / name
        if old.is_dir() and _old_ours(name, old):
            shutil.rmtree(old, ignore_errors=True)
            MIGRATION_LOG.append(f"removed old {name}")
    for name in OBSOLETE:
        old = APP_DIR / name
        if old.is_file():
            try:
                old.unlink()
                MIGRATION_LOG.append(f"removed old {name}")
            except OSError:
                pass


def write_atomic(path: Path, text: str) -> None:
    """Write a whole file so that a crash or power loss leaves either the old or the new content, never half."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def _personal(name: str) -> Path:
    """System/<name>, unless an old top-level folder couldn't be moved yet - then keep using that one."""
    old = APP_DIR / name
    if PORTABLE and old.is_dir() and not (SYSTEM_DIR / name).exists() and _old_ours(name, old):
        return old
    return SYSTEM_DIR / name


migrate_old_layout()

DATA_DIR = _personal("data")            # personal: settings, logs, history  (never shared)
LOG_DIR = DATA_DIR / "logs"
CACHE_DIR = DATA_DIR / "cache"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"
BIN_DIR = SYSTEM_DIR / "bin"            # yt-dlp, ffmpeg, deno, uv
ENGINES_DIR = _personal("engines")      # big optional runtimes (AI python)
MODELS_DIR = _personal("models")        # AI model files
# installed with HyperLoader-Setup.exe (tools/setup.cs) into %LOCALAPPDATA%\Programs: nobody would find an
# Output folder in there, so an installed copy saves to the user's Downloads folder instead
INSTALLED = PORTABLE and (SYSTEM_DIR / "installed").is_file()


def _downloads_dir() -> Path:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            value, _ = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")
        return Path(os.path.expandvars(value))
    except (OSError, ImportError):  # ImportError: not on Windows (tests, linting on Linux)
        return Path.home() / "Downloads"


# Where everything is saved: one folder, every tab has its subfolder in it (Settings › General › Folders).
# Installed copies: a folder of its own in the user folder (C:\Users\<name>\HyperLoader) – easy to find, unlike
# Downloads, which Explorer often groups by date. Portable copies keep everything together in Output\.
OUTPUT_KEY = "general.output_dir"
DEFAULT_OUTPUT_DIR = Path.home() / "HyperLoader" if INSTALLED else APP_DIR / "Output"
OLD_INSTALLED_OUTPUT = _downloads_dir() / "HyperLoader"  # installed copies up to 1.5.x saved here


def output_root() -> Path:
    """The output folder as set in the settings (default: ``DEFAULT_OUTPUT_DIR``)."""
    from .settings import settings  # late import: settings needs this module first
    return settings.get_path(OUTPUT_KEY) or DEFAULT_OUTPUT_DIR


def update_uninstall_entry(version: str) -> None:
    """Keeps the version shown in Settings › Apps current after in-app updates (installed copies only)."""
    if not INSTALLED:
        return
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\HyperLoader"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            if winreg.QueryValueEx(k, "DisplayVersion")[0] != version:
                winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, version)
    except OSError:
        pass

# shipped with every release in System\app (build.ps1), so updates bring the newest; missing in development
UNINSTALLER = SYSTEM_DIR / "app" / "Uninstall.exe"


def refresh_uninstaller() -> None:
    """Settings › Apps runs System/Uninstall.exe, which the installer copied there once: keep it as new as the
    app's own (older ones deleted everything in the folder except Output)."""
    if not INSTALLED or not UNINSTALLER.is_file():
        return
    dst = SYSTEM_DIR / "Uninstall.exe"
    try:
        if not dst.is_file() or dst.read_bytes() != UNINSTALLER.read_bytes():
            shutil.copyfile(UNINSTALLER, dst)
    except OSError:
        pass


for _d in (DATA_DIR, LOG_DIR, CACHE_DIR, BIN_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Hide console windows of every child process we start.
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
# Windows' own programs by their full path: a bare "taskkill" is looked for in the current folder first
WINDIR = Path(os.environ.get("SystemRoot") or r"C:\Windows")
SYSTEM32 = WINDIR / "System32"


def to_portable(path: str | os.PathLike | None) -> str:
    """Store paths inside the app folder relative to it, so settings survive moving the folder."""
    if not path:
        return ""
    p = Path(path)
    try:
        return str(p.resolve().relative_to(APP_DIR)).replace("\\", "/")
    except ValueError:
        return str(p)


def from_portable(path: str | os.PathLike | None) -> Path | None:
    if not path:
        return None
    p = Path(path)
    if p.is_absolute():
        return p
    full = APP_DIR / p
    # stored by an older version as "data/..." / "models/...": that now lives in System/
    if not full.exists() and p.parts and p.parts[0] in PERSONAL and (SYSTEM_DIR / p).exists():
        return SYSTEM_DIR / p
    return full


def open_in_explorer(path: str | os.PathLike, select: bool = False) -> None:
    """Open a folder, or show a file selected in Explorer."""
    p = Path(path)
    if select and p.is_file():
        subprocess.Popen([str(WINDIR / "explorer.exe"), "/select,", str(p)])
        return
    target = p if p.is_dir() or not p.suffix else p.parent
    target.mkdir(parents=True, exist_ok=True)
    os.startfile(str(target))  # type: ignore[attr-defined]


def open_file(path: str | os.PathLike) -> None:
    if Path(path).exists():
        os.startfile(str(path))  # type: ignore[attr-defined]
