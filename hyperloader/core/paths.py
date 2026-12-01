"""Central place for every filesystem location HyperLoader uses.

Everything lives inside the app folder, so the whole folder can be zipped,
moved or shared and keeps working (portable app).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# Release layout (built by build.ps1):
#   HyperLoader/HyperLoader.exe   tiny launcher, sets HYPERLOADER_HOME
#   HyperLoader/runtime/          portable python + PySide6
#   HyperLoader/app/              this source code
# In development the repo root is the app folder.
_home = os.environ.get("HYPERLOADER_HOME")
PORTABLE = bool(_home) and Path(_home, "HyperLoader.exe").exists()  # running from a release build
FROZEN = PORTABLE  # kept for compatibility: "is this an installed release?"

if PORTABLE:
    APP_DIR = Path(_home).resolve()
else:
    APP_DIR = Path(__file__).resolve().parents[2]

PACKAGE_DIR = Path(__file__).resolve().parents[1]  # .../hyperloader (inside _internal when frozen)
WORKERS_DIR = PACKAGE_DIR / "workers"
ASSETS_DIR = PACKAGE_DIR / "assets"

DATA_DIR = APP_DIR / "data"          # personal: settings, logs, history  (never shared)
LOG_DIR = DATA_DIR / "logs"
CACHE_DIR = DATA_DIR / "cache"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "history.json"
BIN_DIR = APP_DIR / "bin"            # yt-dlp, ffmpeg, deno, uv
ENGINES_DIR = APP_DIR / "engines"    # big optional runtimes (AI python)
MODELS_DIR = APP_DIR / "models"      # AI model files
OUTPUT_DIR = APP_DIR / "Output"      # default target for everything produced

for _d in (DATA_DIR, LOG_DIR, CACHE_DIR, BIN_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Hide console windows of every child process we start.
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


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
    return p if p.is_absolute() else (APP_DIR / p)


def open_in_explorer(path: str | os.PathLike, select: bool = False) -> None:
    """Open a folder, or show a file selected in Explorer."""
    p = Path(path)
    if select and p.is_file():
        subprocess.Popen(["explorer", "/select,", str(p)])
        return
    target = p if p.is_dir() or not p.suffix else p.parent
    target.mkdir(parents=True, exist_ok=True)
    os.startfile(str(target))  # type: ignore[attr-defined]


def open_file(path: str | os.PathLike) -> None:
    if Path(path).exists():
        os.startfile(str(path))  # type: ignore[attr-defined]
