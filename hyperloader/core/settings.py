"""JSON-backed settings store plus a small declarative schema.

Every module declares its settings as a list of ``Field`` objects. The settings
page renders them automatically, so adding a setting is a one-liner.
Keys are namespaced: ``"<module_id>.<name>"``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from pathlib import Path

from .paths import SETTINGS_FILE, from_portable, to_portable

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
        self._load()

    # ---------------------------------------------------------------- schema
    def register(self, fields: list[Field]) -> None:
        for f in fields:
            self._fields[f.key] = f

    def field(self, key: str) -> Field | None:
        return self._fields.get(key)

    # ---------------------------------------------------------------- values
    def get(self, key: str, default: Any = None) -> Any:
        if key in self._data:
            return self._data[key]
        f = self._fields.get(key)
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
        try:
            if SETTINGS_FILE.exists():
                self._data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            log.exception("Could not read settings, starting fresh (old file kept as settings.broken.json)")
            try:
                SETTINGS_FILE.replace(SETTINGS_FILE.with_name("settings.broken.json"))
            except OSError:
                pass
            self._data = {}

    def _save(self) -> None:
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)


settings = Settings()
