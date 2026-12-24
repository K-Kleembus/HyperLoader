""""Keep in sync" for a new playlist or channel: download everything now, only the latest N, or only what comes
from today on (``modules/sync_start.py`` marks the rest as downloaded)."""
from __future__ import annotations

from PySide6.QtWidgets import QButtonGroup, QDialog, QRadioButton, QSpinBox, QWidget

from ..core import theme as T
from ..modules.sync_start import ALL, FROM_NOW, LATEST, SyncStart
from .widgets import button, hbox, label, vbox

KEY = "download.sync_start"  # the last choice: {"mode": ..., "count": ...}


class SyncStartDialog(QDialog):
    def __init__(self, n_links: int, channels: bool, last: SyncStart, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keep in sync")
        self.setFixedWidth(520)
        what = "this link" if n_links == 1 else f"these {n_links} links"
        lay = vbox(spacing=6, margins=(20, 18, 20, 18))
        self.setLayout(lay)
        head = label(f"What should be downloaded of {what} now?", "h3", wrap=True)
        lay.addWidget(head)
        lay.addSpacing(6)
        self.group = QButtonGroup(self)
        self.rb_all = QRadioButton("Everything")
        # channels and profiles list the newest first; a playlist keeps its own order (honestly: its first N)
        self.rb_latest = QRadioButton("Only the newest" if channels else "Only the first")
        self.rb_new = QRadioButton("Only new ones from today on")
        self.count = QSpinBox()
        self.count.setRange(1, 999)
        self.count.setValue(max(1, min(999, last.count)))
        self.count.setFixedWidth(80)
        self.count.setAccessibleName("How many")
        self.count.valueChanged.connect(lambda *_: self.rb_latest.setChecked(True))
        unit = label("videos" if channels else "in the list", "muted")
        rows = [
            (self.rb_all, None, "Downloads the whole list now, later only what's new."),
            (self.rb_latest, (self.count, unit),
             "The rest counts as downloaded and is never fetched." if channels else
             "Playlists keep their own order, so these are the first entries, not always the newest."
             " The rest counts as downloaded."),
            (self.rb_new, None, "Nothing now. What's added later is downloaded with the next sync."),
        ]
        for rb, extra, help_text in rows:
            self.group.addButton(rb)
            row = hbox(rb, *(extra or ()), "stretch", spacing=T.GAP)
            lay.addLayout(row)
            h = label(help_text, "faint", wrap=True)
            h.setContentsMargins(30, 0, 0, 6)  # under the text: indicator 20 + spacing 10
            lay.addWidget(h)
            rb.setAccessibleDescription(help_text)
        {ALL: self.rb_all, LATEST: self.rb_latest, FROM_NOW: self.rb_new}.get(last.mode, self.rb_all).setChecked(True)
        ok = button("Start syncing", "retry", "primary", on_click=self.accept)
        ok.setDefault(True)
        lay.addSpacing(8)
        lay.addLayout(hbox("stretch", button("Cancel", kind="ghost", on_click=self.reject), ok))
        self.group.checkedButton().setFocus()

    def choice(self) -> SyncStart:
        mode = LATEST if self.rb_latest.isChecked() else FROM_NOW if self.rb_new.isChecked() else ALL
        return SyncStart(mode, self.count.value())


def ask_sync_start(parent: QWidget | None, settings, n_links: int, channels: bool,
                   latest: int = 0) -> SyncStart | None:
    """Asks where new synced links start; None = canceled. The choice is remembered for next time.
    ``latest``: "Only the newest N" is ticked in the options – that is the suggestion."""
    raw = settings.get(KEY)
    try:
        last = SyncStart(str(raw.get("mode") or ALL), int(raw.get("count") or 10))
    except (AttributeError, TypeError, ValueError):  # nothing saved yet, or edited by hand
        last = SyncStart()
    if latest:
        last = SyncStart(LATEST, latest)
    dlg = SyncStartDialog(n_links, channels, last, parent)
    if dlg.exec() != QDialog.Accepted:
        return None
    c = dlg.choice()
    settings.set(KEY, {"mode": c.mode, "count": c.count})
    return c
