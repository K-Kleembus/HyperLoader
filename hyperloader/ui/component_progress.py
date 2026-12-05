"""Progress of a component's install/update, shown right next to the component.

Used in Settings › Updates (full: bar, step text, cancel) and on the home page
(compact: a short bar with the percentage).
"""
from __future__ import annotations

from PySide6.QtWidgets import QProgressBar, QWidget

from ..core.jobs import Job
from .widgets import hbox, icon_button, label, vbox


class ComponentProgress(QWidget):
    def __init__(self, job: Job, compact: bool = False) -> None:
        super().__init__()
        self.setObjectName("Transparent")
        self.job, self.compact = job, compact
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.text = label("", "faint")
        if compact:
            self.bar.setFixedWidth(110)
            self.setLayout(hbox(self.text, self.bar, spacing=10))
        else:
            cancel = icon_button("cancel", "Cancel", job.cancel)
            self.setLayout(vbox(hbox(self.bar, cancel, spacing=8), self.text, spacing=2))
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
            self.text.setText(j.detail or "")
