"""The area tool pages take files on: drop or click to choose; folders are searched in a thread."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QFrame

from ..core import theme as T
from ..core.settings import settings
from ..core.tasks import run_in_thread
from .widgets import AccentGlyph, label, vbox


class DropZone(QFrame):
    """Dashed drop area for files/folders."""

    files_dropped = Signal(list)

    def __init__(self, title: str, subtitle: str, extensions: Iterable[str], icon_name: str = "add",
                 filter_name: str = "Audio") -> None:
        super().__init__()
        self.extensions = {e.lower() for e in extensions}
        self.filter_name = filter_name
        self.setAcceptDrops(True)
        self._hover = False
        self.setMinimumHeight(150)
        self.setCursor(Qt.PointingHandCursor)
        g = AccentGlyph(icon_name, 30)
        t = label(title, "h3")
        s = label(subtitle, "muted")
        self._sub, self._sub_text = s, subtitle
        if not subtitle:
            s.hide()
        for w in (t, s):
            w.setAlignment(Qt.AlignCenter)
        lay = vbox("stretch", g, t, s, "stretch", spacing=6)
        lay.setAlignment(g, Qt.AlignHCenter)
        self.setLayout(lay)
        T.theme.accent_changed.connect(lambda *_: self.update())

    LIMIT = 5000  # a dropped drive or whole music library: the first ones, not minutes of waiting

    def collect(self, paths: list[Path]) -> list[Path]:
        """The usable files among the dropped ones; folders are searched (in a thread, see ``dropEvent``)."""
        out: list[Path] = []
        for p in paths:
            if p.is_dir():
                found = []
                for root, _dirs, names in os.walk(p):
                    found += [Path(root, n) for n in names if os.path.splitext(n)[1].lower() in self.extensions]
                    if len(out) + len(found) > self.LIMIT:
                        break
                out += sorted(found)
            elif p.suffix.lower() in self.extensions:
                out.append(p)
            if len(out) > self.LIMIT:  # one more than allowed: so we know there really were more
                break
        self.capped = len(out) > self.LIMIT
        return out[:self.LIMIT]

    def _say(self, text: str, ms: int = 0) -> None:
        """A short note in the zone ("Reading folder …"); back to its own subtitle after ``ms``."""
        if not hasattr(self, "_say_timer"):
            self._say_timer = QTimer(self, singleShot=True, timeout=self._said)
        self._say_timer.stop()  # a newer note wins over an older one's timeout
        self._sub.setText(text or self._sub_text)
        self._sub.setVisible(bool(text or self._sub_text))
        if ms:
            self._say_timer.start(ms)

    def _said(self) -> None:
        self._say("Reading folder …" if getattr(self, "_scans", 0) else "")  # another folder is still being read

    def _dropped(self, files: list[Path]) -> None:
        self._scans = max(0, getattr(self, "_scans", 0) - 1)
        if files:
            if getattr(self, "capped", False):
                self._say(f"First {self.LIMIT} files added", 4000)
            elif not self._scans:
                self._say("")
            self.files_dropped.emit(files)
        elif not self._scans:
            self._say(f"No {self.filter_name.lower().replace(' and ', ' or ')} files in there", 3000)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._hover = True
            self.update()

    def dragLeaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def dropEvent(self, e) -> None:  # noqa: N802
        self._hover = False
        self.update()
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if any(p.is_dir() for p in paths):  # may take a while: the window stays responsive meanwhile
            self._say("Reading folder …")
            self._scans = getattr(self, "_scans", 0) + 1  # the note stays until the last folder is read
            run_in_thread(lambda: self.collect(paths), self._dropped, lambda _e: self._dropped([]))
        else:
            self._scans = getattr(self, "_scans", 0) + 1
            self._dropped(self.collect(paths))

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            exts = " ".join(f"*{x}" for x in sorted(self.extensions))
            key = "general.last_file_folder"  # the folder of the last files picked, in every tab
            start = settings.get(key) or ""
            paths, _ = QFileDialog.getOpenFileNames(self, "Choose files", start if Path(start).is_dir() else "",
                                                    f"{self.filter_name} ({exts})")
            if paths:
                settings.set(key, str(Path(paths[0]).parent))
                self.files_dropped.emit([Path(p) for p in paths])

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        a = T.theme.accent
        r = self.rect().adjusted(1, 1, -1, -1)
        fill = QColor(a.start)
        fill.setAlpha(28 if self._hover else 10)
        p.setBrush(fill)
        pen = QPen()
        pen.setBrush(a.gradient(0, 0, self.width(), self.height()) if self._hover else QColor(T.BORDER_STRONG))
        pen.setWidthF(1.6)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(r, T.RADIUS_CARD, T.RADIUS_CARD)
        super().paintEvent(e)
