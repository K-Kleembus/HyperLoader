"""JSON-backed settings store plus a small declarative schema.

Every module declares its settings as a list of ``Field`` objects. The settings
page renders them automatically, so adding a setting is a one-liner.
Keys are namespaced: ``"<module_id>.<name>"``.
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from pathlib import Path

from .paths import SETTINGS_FILE, from_portable, to_portable, write_atomic

log = logging.getLogger("hyperloader.settings")


@dataclass
class Field:
    key: str
    label: str
    kind: str  # "bool" | "text" | "secret" | "int" | "choice" | "folder" | "file" | "exe"
    default: Any = None
    help: str = ""
    choices: list[tuple[str, Any]] = field(default_factory=list)  # (label, value)
    minimum: int = 0
    maximum: int = 100
    file_filter: str = "All files (*.*)"
    # Optional callable that computes the default lazily (e.g. auto-detected paths)
    default_factory: Callable[[], Any] | None = None
    section: str = ""  # sub-heading inside the module's settings page
    unit: str = ""  # int fields: shown after the number ("day" -> "1 day" / "30 days")
    # text fields: a grey "Example: …" line under the field, from what is typed (e.g. a file name template)
    preview: Callable[[str], str] | None = None

    def resolve_default(self) -> Any:
        if self.default_factory is not None:
            try:
                return self.default_factory()
            except Exception:  # noqa: BLE001
                log.exception("default_factory for %s failed", self.key)
        return self.default


class Settings(QObject):
    changed = Signal(str, object)  # key, new value

    def __init__(self) -> None:
        super().__init__()
        self._fields: dict[str, Field] = {}
        self._data: dict[str, Any] = {}
        self.restored = ""  # "backup" / "reset" when settings.json couldn't be read (the app says so once)
        self._timer: QTimer | None = None
        self._dirty = False
        self._load()

    # ---------------------------------------------------------------- schema
    def register(self, fields: list[Field]) -> None:
        for f in fields:
            self._fields[f.key] = f

    def field(self, key: str) -> Field | None:
        return self._fields.get(key)

    # ---------------------------------------------------------------- values
    def get(self, key: str, default: Any = None) -> Any:
        f = self._fields.get(key)
        if key in self._data:
            v = self._data[key]
            return v if f is None else _checked(f, v)
        if f is not None:
            return f.resolve_default()
        return default

    def get_path(self, key: str) -> Path | None:
        """Path-typed setting, resolved against the app folder (portable)."""
        return from_portable(self.get(key))

    def set(self, key: str, value: Any) -> None:
        f = self._fields.get(key)
        if f is not None and f.kind in ("folder", "file", "exe") and value:
            value = to_portable(value)
        if f is not None and self._equals_default(f, value):
            # set back to the default by hand: store nothing, so it counts as default again
            # (the reset button disappears and a future default change applies)
            self.reset(key)
            return
        if self._data.get(key, object()) == value:
            return
        self._data[key] = value
        self._save()
        self.changed.emit(key, value)

    @staticmethod
    def _equals_default(f: Field, value: Any) -> bool:
        d = f.resolve_default()
        if f.kind in ("folder", "file", "exe"):
            a, b = from_portable(value), from_portable(d) if d else None
            if a is None or b is None:
                return not value and not d
            try:
                return a.resolve() == b.resolve()
            except OSError:
                return a == b
        return value == d

    def reset(self, key: str) -> None:
        if key in self._data:
            del self._data[key]
            self._save()
            self.changed.emit(key, self.get(key))

    def is_default(self, key: str) -> bool:
        return key not in self._data

    # ---------------------------------------------------------------- io
    def _load(self) -> None:
        backup = SETTINGS_FILE.with_name("settings.backup.json")  # the last copy that could be read
        broken = False
        if not SETTINGS_FILE.exists():  # deleted on purpose to start fresh (or a first start): no backup
            self._data = {}
            return
        for f in (SETTINGS_FILE, backup):
            if not f.exists():
                continue
            try:
                data = read_json_retrying(f)
                if not isinstance(data, dict):
                    raise ValueError("not a settings object")
            except (OSError, ValueError):
                log.exception("Could not read %s", f.name)
                if f is SETTINGS_FILE:
                    broken = True
                    try:  # kept for a look, never overwritten by the next save
                        SETTINGS_FILE.replace(SETTINGS_FILE.with_name("settings.broken.json"))
                    except OSError:
                        pass
                continue
            self._data = data
            if f is backup:
                self.restored = "backup"
                log.warning("Settings restored from settings.backup.json")
                try:  # at once: else the next start finds no settings.json and starts from standard
                    write_atomic(SETTINGS_FILE, json.dumps(data, indent=2, ensure_ascii=False))
                except OSError:
                    pass
            else:
                try:
                    shutil.copyfile(SETTINGS_FILE, backup)
                except OSError:
                    pass
            return
        if broken:
            self.restored = "reset"
        self._data = {}

    def _save(self) -> None:
        """Written shortly after the last change (a tab switch, a spin box held down: one write, not dozens);
        right away while no event loop runs yet, and at the latest when the app quits (``flush``)."""
        app = QCoreApplication.instance()
        if app is None:
            self.flush(force=True)
            return
        if self._timer is None:
            self._timer = QTimer(self, singleShot=True, interval=400, timeout=self.flush)
            app.aboutToQuit.connect(self.flush)
        self._dirty = True
        self._timer.start()

    def flush(self, force: bool = False) -> None:
        if not (self._dirty or force):
            return
        text = json.dumps(self._data, indent=2, ensure_ascii=False)
        for attempt in range(SAVE_TRIES):
            try:
                write_atomic(SETTINGS_FILE, text)
                self._dirty = False  # only now: a failed save is tried again with the next change or on quit
                return
            except OSError:  # locked by a virus scanner/OneDrive a moment, disk full …: the value still applies
                if attempt == SAVE_TRIES - 1:
                    log.exception("Could not save settings")
                else:
                    time.sleep(0.1)


SAVE_TRIES = 3
READ_TRIES = 5


def read_json_retrying(f: Path) -> Any:
    """The file's JSON. A file that is only locked for a moment (OneDrive, a virus scanner) is read again a few
    times: taken for broken, it was moved aside and the backup from the start of the last session was loaded -
    with every change of that session lost. Invalid JSON (ValueError) is not retried."""
    for attempt in range(READ_TRIES):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise
        except OSError:
            if attempt == READ_TRIES - 1:
                raise
            time.sleep(0.2 * (attempt + 1))


def _checked(f: Field, v: Any) -> Any:
    """A stored value that doesn't fit its field (settings.json edited by hand) counts as the default."""
    k = f.kind
    if k == "bool":
        ok = isinstance(v, bool)
    elif k == "int":
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return f.resolve_default()
        try:
            return min(max(int(v), f.minimum), f.maximum)
        except (ValueError, OverflowError):  # OverflowError: Infinity typed into settings.json
            return f.resolve_default()
    elif k == "choice":
        ok = not f.choices or any(v == c[1] for c in f.choices)
    elif k == "list":
        ok = isinstance(v, list)
    else:  # text, secret, folder, file, exe
        ok = v is None or isinstance(v, str)
    return v if ok else f.resolve_default()


settings = Settings()
