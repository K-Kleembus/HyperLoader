"""Progress of a component's install/update, shown right next to the component.

Used in Settings › Updates (full: step text, bar, cancel - in the component's header row)
and on the home page (compact: percentage and a short bar). Text and bar have fixed widths,
so the bar sits at the same place for every component and never shifts.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QProgressBar, QWidget

from ..core.jobs import Job
from .widgets import hbox, icon_button, label


class ComponentProgress(QWidget):
    TEXT_W, BAR_W = 230, 180            # Settings › Updates
    COMPACT_TEXT_W, COMPACT_BAR_W = 38, 110  # home page

    def __init__(self, job: Job, compact: bool = False) -> None:
        super().__init__()
        self.setObjectName("Transparent")
        self.job, self.compact = job, compact
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.text = label("", "faint")
        if compact:
            self.text.setFixedWidth(self.COMPACT_TEXT_W)
            self.text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.bar.setFixedWidth(self.COMPACT_BAR_W)
            lay = hbox(self.text, self.bar, spacing=10)
        else:
            self.text.setFixedWidth(self.TEXT_W)
            self.text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)  # sits right next to the bar
            self.bar.setFixedWidth(self.BAR_W)
            lay = hbox(self.text, self.bar, icon_button("cancel", "Cancel", job.cancel), spacing=12)
        lay.setAlignment(self.bar, Qt.AlignVCenter)
        self.setLayout(lay)
        job.changed.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        j = self.job
        if j.progress is None:
            self.bar.setRange(0, 0)  # busy animation
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(j.progress * 10))
        if self.compact:
            self.text.setText(f"{j.progress:.0f}%" if j.progress else "…")
        else:
            self.text.setText(self.text.fontMetrics().elidedText(j.detail or "", Qt.ElideRight, self.TEXT_W))
            self.text.setToolTip(j.detail or "")
